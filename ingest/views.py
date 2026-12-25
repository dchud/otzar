import io
import logging
import os
from datetime import timedelta

import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max, Q
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from catalog import sets
from catalog.credits import given
from catalog.isbn import both_forms, compact, has_check_digit
from catalog.models import (
    ExternalIdentifier,
    Location,
    Publisher,
    Record,
    RecordCover,
    Series,
    Subject,
    TitlePageImage,
)
from catalog.results import list_opened_from, record_url, series_url
from catalog.search import ensure_fts_table, index_record
from catalog.utils import filed_under
from ingest import phone
from ingest.authority import (
    find_author_matches,
    resolve_author,
    single_strong_match,
)
from ingest.candidates import as_record, find_candidate, held_under_isbn
from ingest.cards import lay_out, sources
from ingest.filling import Filled
from ingest.forms import CopyForm, RecordForm
from ingest.models import (
    OCR_LEASE_TIMEOUT,
    APIUsageLog,
    HandEntry,
    PhoneLink,
    ScanResult,
)
from ingest.ocr import (
    OCR_FIELDS,
    OCRUnavailable,
    extract_metadata_from_image,
)
from ingest.photographs import PhotographRefused, checked
from ingest.progress import SearchProgress, heard
from ingest.series_workflow import (
    MOST_VOLUMES_ADDED,
    VolumeSpecRefused,
    create_series_volumes,
    detect_series_from_marc,
    link_record_to_series,
)
from ingest.suggestions import KINDS, suggest
from otzar.staff import is_phone_session
from sources.cascade import isbn_lookup, title_search
from sources.covers import fetch_cover
from sources.normalize import in_gregorian
from sources.score import rank_candidates, score_candidate

logger = logging.getLogger(__name__)


def _attach_title_page_image(scan, record):
    """Promote a confirmed OCR scan's photo to a permanent TitlePageImage.

    The photo is what identified this particular copy, so it moves with
    the record it produced rather than staying behind as a staging
    artifact. Moved through the storage API -- read the staged file,
    save the bytes under the new field's own upload path, then delete
    the staged one -- rather than through the filesystem, so this needs
    no change when media moves to S3.

    Only an OCR (title-page) scan carries a title-page photo; an ISBN
    scan's image field, when set, is a barcode, not a title page, and is
    left alone. A storage failure here is logged and swallowed rather
    than raised: the record it would illustrate already exists, and
    losing the photo must not cost the user the record too. If the read
    of the staged file fails, nothing has been written yet and the
    staged copy is untouched; if the write of the permanent copy fails,
    the exception is caught before the staged file is deleted, so the
    photo is not lost either way -- only the promotion is.

    Returns whether the photo moved, which leaves ``scan.image`` to save.
    """
    if scan.scan_type != "ocr" or not scan.image:
        return False
    try:
        basename = os.path.basename(scan.image.name)
        with scan.image.open("rb") as fh:
            data = fh.read()
        title_page_image = TitlePageImage(record=record, staged=False)
        title_page_image.image.save(basename, ContentFile(data), save=True)
        scan.image.delete(save=False)
        scan.image = None
        return True
    except Exception:
        logger.exception(
            "Title page image promotion failed for scan %s", scan.pk
        )
        return False


def _store_cover(record):
    """Look up and keep a cover. A book without one is still cataloged,
    so nothing that goes wrong here is raised."""
    try:
        result = fetch_cover(record)
        if result:
            RecordCover.store(record, result.url, result.content)
    except Exception:
        logger.exception("Cover fetch failed for record %s", record.record_id)


def _add_from_scan(scan, index, candidate, user, **choices):
    """Make a record of one of *scan*'s candidates and close the scan.

    Returns None, having done nothing, when the scan is already added or
    discarded. The conditional update decides that, so of two presses of
    one button, or two people with one queue, only the first makes a
    record. It comes first in the transaction that writes the record:
    either all of it is saved or none, and a scan whose record failed is
    still open.

    The photograph and the cover follow the save. They move files and
    wait on another site, and losing one must not lose the record.
    """
    ensure_fts_table()
    with transaction.atomic():
        claimed = ScanResult.objects.filter(
            pk=scan.pk, status__in=ScanResult.OPEN
        ).update(status="confirmed", updated_at=timezone.now())
        if not claimed:
            return None
        record = _create_record_from_candidate(candidate, user, **choices)
        scan.status = "confirmed"
        scan.selected_candidate_index = index
        scan.created_record = record
        scan.save(
            update_fields=[
                "selected_candidate_index",
                "created_record",
                "updated_at",
            ]
        )

    if _attach_title_page_image(scan, record):
        scan.save(update_fields=["image", "updated_at"])
    _store_cover(record)
    return record


def _title_page_list(request):
    """What the list of photos on the title page screen shows: the photos,
    and which of them has its reading open above the list, as the page
    says in ``open``."""
    return {
        "scans": _in_progress_title_scans(),
        "open": _parse_int(
            request.POST.get("open") or request.GET.get("open")
        ),
    }


def _in_progress_title_scans():
    """Title-page scans the poll pane should be showing.

    Both the poll and the upload response render from this, so an
    upload cannot momentarily drop a card the next poll puts back --
    which is what happened when the upload response listed only the
    uploader's awaiting_ocr rows while the poll listed those plus
    pending-with-output. Every cataloger sees every in-progress scan,
    matching review_queue.
    """
    return ScanResult.objects.filter(scan_type="ocr").filter(
        Q(status="awaiting_ocr")
        | Q(status="pending", ocr_output__isnull=False)
    )


def _take_ocr_lease(scan):
    """Claim the OCR lease for this scan. True if we got it.

    One conditional UPDATE, so the database arbitrates. Reading
    ocr_started_at and then writing it leaves a window wide enough for
    two polling devices to pass the check together and bill two vision
    calls -- the exact thing the lease exists to stop.

    The same statement reclaims a lease left behind by a run that died
    without releasing it.
    """
    now = timezone.now()
    rows = (
        ScanResult.objects.filter(pk=scan.pk)
        .filter(
            Q(ocr_started_at__isnull=True)
            | Q(ocr_started_at__lt=now - OCR_LEASE_TIMEOUT)
        )
        .update(ocr_started_at=now, updated_at=now)
    )
    return rows == 1


def _record_usage(call, usage, produced_reading):
    """Write down what a call cost. The call is already counted, and a
    failure here must not lose the reading it made, so it is logged
    rather than raised."""
    try:
        call.record_usage(usage, produced_reading)
    except Exception:
        logger.exception("Failed to record the usage of call %s", call.pk)


def _notice(request, message, status=200):
    """Render a message htmx will actually put on screen."""
    return render(
        request,
        "ingest/_notice.html",
        {"message": message},
        status=status,
    )


def _scan_for_repeat_search(scan_id):
    """The pending scan a repeated search should write its results into.

    A search launched from a queue row belongs to the scan already
    sitting in that row. Starting a fresh one would leave the original
    behind with its empty candidate list, so a user who retried twice
    would end up with three rows for one book.

    Returns None when there is no such scan to reuse -- no id given, or
    the scan is gone or already resolved -- and the caller creates one
    instead, unless another scan of the ISBN is waiting in the queue:
    see ``_waiting_scan``.
    """
    if not scan_id:
        return None
    return ScanResult.objects.filter(pk=scan_id, status="pending").first()


def _searching_again(request):
    """Whether *request* is a search again, from a scan's row. The row's
    Search again button sends the list the row is in, as ``from``.

    A search again asks every catalog, even one that did not answer in
    the last five minutes, and what it finds is shown in the row.
    """
    return "from" in request.POST


def _found(scan, answers):
    """What a search of the catalogs found for *scan*: the candidates,
    each marked with the catalog it is from, the codes of the catalogs
    that could not be searched, and the codes of those among them that
    were not asked.

    A catalog's records are kept whenever it gave any. One that gave
    none and could not be searched keeps what it gave this scan before.
    """
    candidates, unanswered, not_asked = [], [], []
    for code, answer in answers.items():
        records = answer.records
        if not records and answer.error:
            unanswered.append(code)
            if answer.not_asked:
                not_asked.append(code)
            records = [
                candidate
                for candidate in scan.candidate_records
                if candidate.get("source_catalog") == code
            ]
        candidates += [
            {**record, "source_catalog": code} for record in records
        ]
    return candidates, unanswered, not_asked


def _lay_out(scan):
    """What *scan* found, as cards. Those found from a title page are
    compared with what was read off it."""
    candidates = scan.candidate_records or []
    matches = None
    if scan.ocr_output:
        matches = [score_candidate(scan.ocr_output, c) for c in candidates]
    return lay_out(candidates, matches, isbn=scan.isbn)


def _create_record_from_candidate(
    candidate, user, copy=None, author_choice=None, others=()
):
    """Build and save a Record from a catalog candidate.

    ``others`` are other catalogs' candidates for the same book, to fill
    what this one leaves out: see :mod:`ingest.filling`.

    ``copy`` is a valid :class:`ingest.forms.CopyForm`: what the person
    adding it says of their own copy.

    Being the one place a candidate becomes a record, it is also the one
    place its names are reconciled against the authors the catalog
    already holds. ``author_choice`` carries what the cataloguer said of
    the first of them on the confirm page; without one, the reconciler
    reuses an unambiguous match and otherwise creates a row.

    It is likewise the one place a candidate's series statement becomes
    membership in a series, so volumes catalogued one at a time end up
    on one Series rather than one apiece -- and the one place that
    statement is read as a work in parts or as a publisher's line, since
    only the first of those has positions to hand out.

    Writes several tables, so call it inside a transaction.
    """
    filled = Filled(candidate, others)
    record = filled.record()
    record.created_by = user
    record.save()
    if copy:
        copy.save_to(record)

    for person in filled.people():
        author = resolve_author(
            person["name"], person["name_romanized"], author_choice
        )
        record.add_contributor(author, person["roles"])
        author_choice = None

    for publisher in filled.giver("publisher").get("publishers") or []:
        record.publishers.add(
            filed_under(
                Publisher,
                {"place": publisher["place"]},
                name=publisher["name"],
            )
        )

    with_subjects = filled.giver("subjects")
    for heading in with_subjects.get("subjects") or []:
        record.subjects.add(
            filed_under(
                Subject,
                {"source": with_subjects.get("source_catalog", "")},
                heading=heading,
            )
        )

    # One record can stand for a whole set and carry one ISBN per volume,
    # so every one is kept. Which volume each is for is not: an
    # ExternalIdentifier holds a type and a value, and says nothing about
    # parts.
    for kind, value in filled.numbers:
        ExternalIdentifier.objects.get_or_create(
            record=record, identifier_type=kind, value=value
        )

    series_info = detect_series_from_marc(filled.giver("series"))
    if series_info:
        link_record_to_series(
            record,
            series_info["series_title"],
            series_info["series_volume"],
            series_info["kind"],
        )

    for adds in filled.additions:
        record.other_sources.create(
            catalog=adds.candidate["source_catalog"],
            marc=adds.candidate.get("source_marc"),
            gave=given(
                record, adds.details, adds.names.values(), adds.main_numbers
            ),
        )

    index_record(record)
    return record


# The pages that list a scan's records. Their links and buttons say which
# one they are on in ``from``, so that adding or discarding a scan leads
# back there. "old" is the queue narrowed to scans long pending.
_LISTS = {
    "scan": "isbn_scan",
    "title": "title_page_scan",
    "queue": "review_queue",
    "old": "review_queue",
}


def _list_url(came_from, scan=None):
    """The page named *came_from*, or the queue, with *scan* open in it
    if given."""
    query = {"age": "old"} if came_from == "old" else {}
    if scan is None:
        name = _LISTS.get(came_from, "review_queue")
        return reverse(name, query=query)
    # The title page screen does not keep what a search found, and the
    # queue does.
    name = "isbn_scan" if came_from == "scan" else "review_queue"
    return reverse(
        name, query={**query, "open": scan.pk}, fragment=f"scan-{scan.pk}"
    )


def _after_scan_action(request, record=None):
    """Where to go once a scan is added or discarded: back to the list it
    was in, which says what was added, or to the new record when the page
    was not opened from a list."""
    came_from = request.POST.get("from")
    if record is None:
        return redirect(_list_url(came_from))
    if came_from not in _LISTS:
        return redirect(record_url(record))
    return _say_added(request, record, _list_url(came_from))


def _say_added(request, record, url):
    """Go to *url*, the page *record* was added from, and say there that
    it was."""
    messages.success(
        request, render_to_string("ingest/_added.html", {"record": record})
    )
    return redirect(url)


def _cannot_add(request, scan):
    """Say why this scan's candidate cannot be added."""
    return render(
        request, "ingest/cannot_add.html", {"scan": scan}, status=409
    )


@login_required
def confirm_candidate(request, scan_id, key):
    """Look over one of a scan's candidates, and add it to the catalog.

    The page sets the candidate out as the record it would become, and
    asks for what only the person holding the book knows: its shelf, and
    notes on this copy. It offers the authors the catalog already holds
    under any of the candidate's headings, so a person catalogued once
    from each source ends up as one Author row rather than one per
    source.

    Pressing Add twice leads to the record the first press made.
    """
    scan = get_object_or_404(ScanResult, pk=scan_id)
    if scan.created_record:
        return _after_scan_action(request, scan.created_record)
    index, candidate = find_candidate(scan, key)
    if candidate is None or scan.status not in ScanResult.OPEN:
        return _cannot_add(request, scan)

    card = next(card for card in _lay_out(scan).cards if card.key == key)
    # There is nothing beside it here for a mark to point to.
    card.differs = []
    offers = card.offers
    wanted = set(request.POST.getlist("include"))
    included = [offer for offer in offers if offer.key in wanted]

    copy = CopyForm(request.POST if request.method == "POST" else None)
    # One that was chosen can be gone: the scan has been searched again
    # since the page was opened.
    gone = len(included) < len(wanted)
    if copy.is_valid() and not gone:
        record = _add_from_scan(
            scan,
            index,
            candidate,
            request.user,
            copy=copy,
            author_choice=request.POST.get("author_choice"),
            others=[offer.candidate for offer in included],
        )
        if record is None:
            scan.refresh_from_db()
            if scan.created_record is None:
                return _cannot_add(request, scan)
            record = scan.created_record
        return _after_scan_action(request, record)

    # The first name is the one the book is entered under, and the one
    # asked about. The rest are matched without asking.
    first = next(iter(candidate.get("authors") or []), None)
    author_matches = (
        find_author_matches(first["name"], first["name_romanized"])
        if first
        else []
    )
    default = single_strong_match(author_matches)

    came_from = request.POST.get("from") or request.GET.get("from", "")
    return render(
        request,
        "ingest/confirm_candidate.html",
        {
            "card": card,
            "offers": offers,
            "included": wanted,
            "gone": gone,
            "form": copy,
            "came_from": came_from,
            "back_url": _list_url(came_from, scan),
            "shelves_last_used": _shelves_last_used(request.user),
            "author_matches": author_matches,
            "author_match_default": default.pk if default else None,
            "candidate_author": first and first["name"],
        },
    )


# How many shelves to offer before anything is typed.
SHELVES_LAST_USED = 3


def _shelves_last_used(user):
    """The shelves *user* put books on last. Books are often added a
    shelf at a time."""
    return (
        Location.objects.filter(records__created_by=user)
        .annotate(last_used=Max("records__created_at"))
        .order_by("-last_used")[:SHELVES_LAST_USED]
    )


@login_required
def candidate_source(request, scan_id, key):
    """The rest of a candidate: its notes and its MARC. A card asks for
    them when they are opened, so that a list of cards is not mostly
    MARC that nobody looks at."""
    scan = get_object_or_404(ScanResult, pk=scan_id)
    _, candidate = find_candidate(scan, key)
    if candidate is None:
        return _notice(request, "This scan has been searched again.")
    return render(
        request,
        "ingest/_candidate_source.html",
        {"card": lay_out([candidate]).cards[0]},
    )


def _record_form(request, record=None):
    """The form for a new record, or for changing *record*. Adding one
    leads back to an empty form, for the next.

    A form for a new record adds one. It carries a token, and sent again
    it leads to the record it added: see ``HandEntry``.
    """
    adding = record is None
    entry = (
        (request.POST.get("entry") or HandEntry.new_token())
        if adding
        else None
    )
    form = RecordForm(request.POST or None, instance=record)
    if request.method == "POST" and form.is_valid():
        if adding:
            form.instance.created_by = request.user
        ensure_fts_table()
        with transaction.atomic():
            added = HandEntry.record_for(entry) if adding else None
            if added is None:
                record = form.save()
                index_record(record)
                if adding:
                    HandEntry.objects.create(token=entry, record=record)
        if added is not None:
            return redirect(record_url(added))
        if adding:
            return _say_added(request, record, reverse("manual_entry"))
        return redirect(record_url(record, list_opened_from(request)))
    context = {"form": form, "record": record, "entry": entry}
    if record is not None:
        context["record_url"] = record_url(record, list_opened_from(request))
    return render(request, "ingest/manual_entry.html", context)


@login_required
def manual_entry(request):
    """Enter a record by hand, starting from an empty form."""
    return _record_form(request)


@login_required
def isbn_scan(request):
    """Render the ISBN/barcode scanning page."""
    return render(
        request,
        "ingest/isbn_scan.html",
        {
            "phone_scanner": is_phone_session(request),
            "opened": _parse_int(request.GET.get("open")),
            "staging_retention_days": settings.STAGING_RETENTION_DAYS,
        },
    )


@login_required
def scan_poll(request):
    """The current user's barcode scans still to be decided, as an HTMX
    partial. Title pages are on a page of their own.

    The page asks again and again, saying which scans it shows already
    in ``seen``; only the others come back, to be added at the top, so a
    scan that is open stays open. With nothing new it gets no content.
    Either way the ``X-Scans-Pending`` header lists every scan still to
    be decided, so the page can drop one added or discarded elsewhere.
    """
    seen = {
        int(part)
        for part in request.GET.get("seen", "").split(",")
        if part.isdigit()
    }
    pending = ScanResult.objects.filter(
        status="pending", scan_type="isbn", scanned_by=request.user
    ).exclude(
        # Its records are on the page already, from looking it up there.
        pk=_parse_int(request.GET.get("shown"))
    )
    still = list(pending.values_list("pk", flat=True))
    scans = pending.exclude(pk__in=seen)
    if scans:
        # The first answer opens one of them; later ones arrive closed.
        opened = _parse_int(request.GET.get("open"))
        response = render(
            request,
            "ingest/_scan_poll.html",
            {
                "scans": _for_queue(scans, opened, open_one=not seen),
                "came_from": "scan",
            },
        )
    else:
        response = HttpResponse(status=204)
    response["X-Scans-Pending"] = ",".join(str(pk) for pk in still)
    return response


@login_required
def isbn_lookup_view(request):
    """Look up an ISBN and return candidate records as an HTMX partial.

    An ISBN already waiting in the sender's queue is not looked up
    again: the answer is the scan there. See ``_waiting_scan``.
    """
    if request.method != "POST":
        return HttpResponse("Method not allowed", status=405)

    typed = request.POST.get("isbn", "").strip()
    isbn = compact(typed)
    if not typed:
        return _notice(request, "Enter an ISBN.")
    if not isbn:
        return _notice(
            request,
            f"{typed} is not an ISBN. An ISBN has 10 or 13 digits, and a "
            "10-digit one can end in X.",
        )
    if not has_check_digit(isbn):
        return _notice(
            request,
            f"{typed} is not a valid ISBN: its last digit does not go with "
            "the others, so one of them is probably wrong. If the book has "
            "it this way, search by its title page instead.",
        )

    # A search again from a queue row writes into that row's scan. Any
    # other makes a scan for the queue, unless the ISBN is waiting there
    # already: then the catalogs are not asked again.
    repeat = _scan_for_repeat_search(_parse_int(request.POST.get("scan_id")))
    if repeat is None and (waiting := _waiting_scan(request.user, isbn)):
        return _isbn_sent(request, isbn, waiting, already_waiting=True)

    answers = isbn_lookup(
        isbn,
        progress=SearchProgress.for_request(request),
        again=_searching_again(request),
    )
    with transaction.atomic():
        # The same ISBN, sent from another screen while the catalogs
        # were asked, can have made a scan meanwhile.
        waiting = repeat is None and _waiting_scan(request.user, isbn)
        scan = (
            waiting
            or repeat
            or ScanResult(scan_type="isbn", isbn=isbn, scanned_by=request.user)
        )
        if not waiting:
            (
                scan.candidate_records,
                scan.unanswered,
                scan.not_asked,
            ) = _found(scan, answers)
            scan.save(
                update_fields=[
                    "candidate_records",
                    "unanswered",
                    "not_asked",
                    "updated_at",
                ]
                if scan.pk
                else None
            )
    return _isbn_sent(request, isbn, scan, already_waiting=bool(waiting))


def _waiting_scan(user, isbn):
    """The scan of *isbn*, in either of its forms, waiting in *user*'s
    queue, or None.

    A book waits in one person's queue once. Sent again -- typed a
    second time, or read again from a barcode left in front of the
    camera -- it leads to the scan already there. A phone signed in by
    the code is signed in as the person who showed it, so what it sends
    counts with what they send from the computer. Once that scan is
    added or discarded the ISBN makes a new one, for another copy.
    """
    return ScanResult.objects.filter(
        scan_type="isbn",
        status="pending",
        scanned_by=user,
        isbn__in=both_forms(isbn),
    ).first()


def _isbn_sent(request, isbn, scan, already_waiting=False):
    """What the page *isbn* was sent from shows of *scan*: on a phone
    signed in by the code, that it is in the queue and how much it
    found, and elsewhere its records. *already_waiting* says the scan
    was in the queue before this send."""
    held = held_under_isbn(isbn)
    if is_phone_session(request):
        return render(
            request,
            "ingest/_phone_scan_sent.html",
            {
                "isbn": isbn,
                "count": len(scan.candidate_records),
                "held": held,
                "unanswered": scan.unanswered_catalogs,
                "already_waiting": already_waiting,
            },
        )
    return _results(
        request,
        scan,
        came_from="scan",
        held=held,
        isbn=isbn,
        already_waiting=already_waiting,
    )


@login_required
@require_GET
@never_cache
def search_progress(request):
    """What the search named by ``progress`` has heard from each
    catalog so far, for the page that started it to show while it
    waits. With nothing recorded yet it gets no content."""
    lines = heard(request.user, request.GET.get("progress"))
    if lines is None:
        return HttpResponse(status=204)
    return render(request, "ingest/_search_progress.html", {"lines": lines})


@login_required
def edit_record(request, record_id):
    """Change an existing record."""
    return _record_form(
        request, get_object_or_404(Record, record_id=record_id)
    )


@login_required
def title_page_scan(request):
    """Render the title page capture/upload page.

    Two render modes:
    - Desktop (default): direct upload form, QR sidebar to hand off to a
      phone, and a poll pane showing photos arriving from the phone.
    - Phone (when the ``phone_scanner`` session key is set): a
      streamlined capture-only view that polls for shared review state.

    Keyed off ``phone_scanner`` rather than ``phone_scan_target``, which
    only ever meant "where to send this phone after authenticating".
    Reading the target here served the desktop layout -- QR sidebar and
    all -- to a phone that authenticated for barcodes and then switched
    to the title-page route.
    """
    phone_mode = is_phone_session(request)
    return render(
        request,
        "ingest/title_page_scan.html",
        {"phone_mode": phone_mode},
    )


def _results(request, scan, came_from, **context):
    """What a search has just found for *scan*: under the search box, or
    in the scan's own row when it was searched again from there."""
    if _searching_again(request):
        (row,) = _for_queue([scan], opened=scan.pk)
        return render(
            request,
            "ingest/_queue_item.html",
            {"scan": row, "came_from": request.POST["from"]},
        )
    return render(
        request,
        "ingest/_results.html",
        {
            "scan": scan,
            "found": _lay_out(scan),
            "reading": _reading(scan),
            "came_from": came_from,
            **context,
        },
    )


# How many records a title page search keeps: the ones most like it.
MOST_FOUND = 20


@login_required
def title_page_years(request):
    """The date typed for a title page, in Gregorian years: the line
    under its box."""
    return HttpResponse(
        in_gregorian(request.GET.get("date")), content_type="text/plain"
    )


@login_required
def title_page_upload(request):
    """Receive a title page image; defer OCR until the user confirms.

    HTMX POST endpoint with two phases:

    - Image upload: saves the photo to ``ScanResult.image`` with
      ``status=awaiting_ocr`` and returns a card partial showing the
      uploaded image. OCR is NOT run here; the user (or a peer device)
      triggers it via ``run_ocr`` after reviewing the photo. A file that
      is not a usable JPEG is answered with 422 and the reason as plain
      text, which the form shows beside its button.
    - Cascade search (``action=search``): runs the catalog search using
      the edited metadata fields and returns candidates.
    """
    if request.method != "POST":
        return HttpResponse("Method not allowed", status=405)

    # --- Cascade search phase (user confirmed/edited metadata) ---
    if request.POST.get("action") == "search":
        scan = ScanResult.objects.filter(
            pk=_parse_int(request.POST.get("scan_id")),
            status__in=ScanResult.OPEN,
        ).first()
        if scan is None:
            return _notice(
                request, "This photo has been added or discarded.", status=409
            )
        metadata = {
            field: request.POST.get(field, "").strip() for field in OCR_FIELDS
        }
        answers = title_search(
            metadata,
            progress=SearchProgress.for_request(request),
            again=_searching_again(request),
        )
        candidates, scan.unanswered, scan.not_asked = _found(scan, answers)
        # cascade_info carries which step matched (or didn't) for each
        # catalog, so the template can tell a precise match from a
        # broad title-only fallback -- the two look identical in the
        # candidate list itself.
        cascade_info = [
            {
                "source": code,
                "step": search.step,
                "query_used": search.query_used,
                "failed": bool(search.error),
                "not_asked": search.not_asked,
                "given": len(search.records),
                "total": search.total_hits,
            }
            for code, answer in answers.items()
            for search in (answer, *answer.also)
        ]

        # Order by agreement with what was read off the page, across
        # catalogs. Each cascade returns its rows in that catalog's own
        # relevance order, which knows nothing about the photograph, and
        # a title-only fallback query returns every edition of a work
        # in no useful order at all.
        compared = len(candidates)
        ranked = rank_candidates(metadata, candidates)[:MOST_FOUND]
        candidates = [candidate for candidate, _ in ranked]

        # Store what the search found, in the order it was shown, and
        # the details it searched with, which may have been corrected
        # since the photo was read.
        scan.candidate_records = candidates
        if any(metadata.values()):
            scan.ocr_output = metadata
        ScanResult.objects.filter(
            pk=scan.pk, status__in=ScanResult.OPEN
        ).update(
            candidate_records=scan.candidate_records,
            unanswered=scan.unanswered,
            not_asked=scan.not_asked,
            ocr_output=scan.ocr_output,
            updated_at=timezone.now(),
        )
        return _results(
            request,
            scan,
            came_from="title",
            cascade_info=cascade_info,
            compared=compared,
        )

    # --- Image upload phase (OCR deferred) ---
    upload = request.FILES.get("image")
    try:
        if not upload:
            raise PhotographRefused("No image uploaded.")
        photograph = checked(upload)
    except PhotographRefused as refusal:
        return HttpResponse(
            str(refusal), status=422, content_type="text/plain"
        )

    ScanResult.objects.create(
        scan_type="ocr",
        status="awaiting_ocr",
        image=photograph,
        scanned_by=request.user,
    )

    # Return the full poll partial so both upload and poll responses are
    # interchangeable. This avoids a race where the poll cycle would
    # overwrite a single just-uploaded card with the full list.
    return render(
        request,
        "ingest/_title_page_poll.html",
        _title_page_list(request),
    )


@login_required
@require_POST
def run_ocr(request, scan_id):
    """Run (or re-run) OCR on a previously-uploaded title-page image.

    Reads the photo of an open scan (``ScanResult.OPEN``): one
    ``awaiting_ocr`` (first run), or ``pending`` (re-run after the user
    found the previous extraction unusable). Returns 409 for a scan
    whose book has been added -- which keeps its photo when the photo
    could not be moved to the record -- or that has been discarded, or
    that has no photo, or if another device already has a run in flight
    on this scan. Returns 429 if today's OCR call cap has already been
    reached.

    The lease is taken before the vision call and released in a
    ``finally``, so the poll pane on every device showing this scan
    reports the run while it lasts. See ``ScanResult`` on why this is a
    timestamp and not a status.

    The call is counted against the cap before it is made, so calls
    under way on other scans are counted too (see
    ``APIUsageLog.reserve``). The cap covers every OCR call today across
    every user, so a retry loop against one bad photo counts against the
    same budget as everyone else's cataloging that day.
    """
    scan = get_object_or_404(ScanResult, pk=scan_id)
    if scan.status == "confirmed":
        return _notice(
            request, "This book has been added to the catalog.", status=409
        )
    if scan.status not in ScanResult.OPEN or not scan.image:
        return _notice(request, "This photo has been discarded.", status=409)

    if not _take_ocr_lease(scan):
        return _notice(
            request, "This photo is already being read.", status=409
        )

    metadata, problem = None, None
    try:
        with scan.image.open("rb") as fh:
            image_bytes = fh.read()
        call = APIUsageLog.reserve(request.user)
        if call is None:
            # The day ends at the site's midnight, which is not the
            # reader's when they catalog from another zone; naming the
            # zone keeps the message true for them too.
            zone = timezone.get_current_timezone_name()
            return _notice(
                request,
                f"Today's limit of {APIUsageLog.daily_cap()} title page "
                f"readings has been reached. Try again after midnight, "
                f"{zone} time.",
                status=429,
            )
        metadata, usage = extract_metadata_from_image(image_bytes)
        _record_usage(call, usage, metadata is not None)
    except OCRUnavailable as error:
        problem = str(error)
        if not error.may_be_charged:
            call.delete()
    finally:
        ScanResult.objects.filter(pk=scan.pk).update(ocr_started_at=None)

    # The row was read before a call that runs 5-9 seconds. A discard
    # or an add from the other device lands in that gap, and writing the
    # result back would put the scan in the queue again.
    scan.refresh_from_db()
    if scan.status == "confirmed":
        return _notice(
            request,
            "This book was added to the catalog while its photo was "
            "being read.",
        )
    if scan.status not in ScanResult.OPEN or not scan.image:
        return _notice(
            request, "This photo was discarded while it was being read."
        )

    # Extraction separates a call that produced no reading (None) from a
    # reading with nothing in it (every field null). Both leave the user
    # with no metadata, so both take this path, and the empty reading is
    # dropped rather than stored: keeping it would put the scan in
    # pending with ocr_output set, which the poll pane offers to continue
    # editing — a form of eight empty boxes over an unreadable photo.
    if metadata is None or not any(metadata.values()):
        if scan.ocr_output:
            # This scan already had a usable reading on screen. A
            # transient failure on a re-run must not discard it, so
            # neither ocr_output nor status is touched here — only a
            # success overwrites them. The metadata form is shown
            # again with the prior reading, plus a notice about this
            # attempt.
            return _details_read(
                request, scan, ocr_failed=True, problem=problem
            )
        # Never had a reading to protect. Reset to awaiting state so
        # the card in the poll pane keeps its Run OCR button. The
        # response is a notice rather than a card: the card is
        # already on screen, and rendering a second one put the same
        # photo up twice under a duplicated element id.
        scan.status = "awaiting_ocr"
        scan.ocr_output = None
        scan.save(update_fields=["status", "ocr_output", "updated_at"])
        return render(
            request,
            "ingest/_ocr_error.html",
            {"scan": scan, "problem": problem},
        )

    scan.status = "pending"
    scan.ocr_output = metadata
    scan.save(update_fields=["status", "ocr_output", "updated_at"])

    return _details_read(request, scan)


def _details_read(request, scan, **context):
    """What was read from a title page, to correct and search with."""
    return render(
        request,
        "ingest/_ocr_results.html",
        {
            "metadata": scan.ocr_output,
            "scan": scan,
            **context,
        },
    )


@login_required
def title_page_poll(request):
    """Return image cards for the user's in-progress title-page scans.

    Includes both freshly-uploaded scans (``awaiting_ocr``) and scans
    that have OCR output but haven't been confirmed into a Record yet
    (``pending`` with ``ocr_output``). Without the latter, scans where
    OCR succeeded but the user navigated away would silently disappear
    from the UI even though their image and metadata are still saved.

    Every cataloger sees the same set, matching review_queue.
    """
    return render(
        request,
        "ingest/_title_page_poll.html",
        _title_page_list(request),
    )


@login_required
@require_POST
def edit_title_metadata(request, scan_id):
    """Re-render the metadata edit form for a pending scan.

    Lets the user resume editing OCR output after navigating away. The
    scan must already have ocr_output (status=pending); otherwise 409.
    """
    scan = get_object_or_404(ScanResult, pk=scan_id)
    if scan.status != "pending" or not scan.ocr_output:
        return _notice(
            request, "Nothing has been read from this photo.", status=409
        )
    return _details_read(request, scan)


@login_required
@require_POST
def discard_title_scan(request, scan_id):
    """Discard a title-page scan from its card, and its photo with it.

    The empty answer takes the card off the page whether or not somebody
    else got there first. A photo that somebody has added is the record's,
    so only the press that discards the scan deletes it.
    """
    scan = get_object_or_404(ScanResult, pk=scan_id)
    if _discard(scan) and scan.image:
        scan.image.delete(save=False)
        ScanResult.objects.filter(pk=scan.pk).update(image="")
    return HttpResponse("")


@login_required
def suggestions(request, kind):
    """What to offer in a picker on the record form, as JSON."""
    if kind not in KINDS:
        raise Http404("No such picker")
    return JsonResponse(suggest(kind, request.GET.get("q", "")))


def _set_series_kind(series, kind):
    """Record a person's decision about what kind of series this is.

    The decision is marked as asserted, which is what keeps it: the
    confirm path declines to change a kind a person set, so the next
    record arriving with evidence for the other reading leaves it alone.
    """
    series.kind = kind
    series.kind_source = Series.SOURCE_ASSERTED
    series.save(update_fields=["kind", "kind_source"])
    return f"Recorded as a {series.get_kind_display().lower()}."


@login_required
def series_manage(request, series_id):
    """Change an existing Series: its kind, and the volumes of a set.

    GET: show what kind of series it is, with the volumes of a work-set
    laid out as on the set's own page.
    POST: set the kind, or add volume positions from a volume spec.

    A publisher's line gets no add-volumes form, because a gap
    placeholder would assert that a volume of it exists and is missing.
    Correcting the kind is offered on the same page, so a series filed
    wrongly is fixed where it is noticed.
    """
    series = get_object_or_404(Series, pk=series_id)
    message = refused = ""
    volume_spec = ""

    if request.method == "POST":
        kind = request.POST.get("kind", "")
        volume_spec = request.POST.get("volume_spec", "").strip()
        if kind in dict(Series.KIND_CHOICES):
            message = _set_series_kind(series, kind)
        elif volume_spec:
            try:
                created = create_series_volumes(series, volume_spec)
            except VolumeSpecRefused as error:
                refused = f"Nothing was added. {error}"
            else:
                volume_spec = ""
                message = (
                    f"Added {len(created)} volume(s)."
                    if created
                    else "No new volumes added (already exist)."
                )

    return render(
        request,
        "ingest/series_manage.html",
        {
            "series": series,
            "series_url": series_url(series),
            "volumes": sets.volumes(series) if series.is_work_set else None,
            "record_count": series.records.count(),
            "kind_choices": Series.KIND_CHOICES,
            "message": message,
            "refused": refused,
            "volume_spec": volume_spec,
            "most_volumes_added": MOST_VOLUMES_ADDED,
        },
        status=422 if refused else 200,
    )


# ---------------------------------------------------------------------------
# Review queue & QR handoff
# ---------------------------------------------------------------------------

# How long a pending scan can sit unconfirmed before the queue marks it
# long-pending. A display threshold, not a deletion one: nothing about
# the scan changes, it only becomes easier to find and act on
# deliberately. Kept in the same range as cleanup_staging.py's own
# --days default (30) for discarded scans, so a scan crossing into
# "long pending" here is roughly the age that command would already be
# willing to delete once somebody discards it -- the two numbers are
# about the same kind of "nobody's coming back to this soon" judgment,
# not independent guesses.
LONG_PENDING_DAYS = 30


def _is_long_pending(scan):
    """True once a pending scan has sat unconfirmed long enough that
    whoever took it has plainly moved on.

    Read off ``created_at`` rather than ``updated_at``: a repeated
    search (see ``_scan_for_repeat_search``) touches ``updated_at``
    without anyone having looked at the scan since, and a scan that
    keeps re-searching itself into looking fresh defeats the point.
    """
    cutoff = timezone.now() - timedelta(days=LONG_PENDING_DAYS)
    return scan.created_at < cutoff


# What is read off a title page, as the form that corrects it names it.
_READINGS = (
    ("title", "Title"),
    ("title_romanized", "Title (romanized)"),
    ("subtitle", "Subtitle"),
    ("author", "Author"),
    ("author_romanized", "Author (romanized)"),
    ("edition", "Edition"),
    ("publisher", "Publisher"),
    ("place", "Place"),
    ("date", "Date"),
)


def _reading(scan):
    """What was read off *scan*'s title page: (label, value) pairs."""
    read = dict(scan.ocr_output or {})
    if years := in_gregorian(read.get("date")):
        read["date"] = f"{read['date']} ({years})"
    return [(label, read[key]) for key, label in _READINGS if read.get(key)]


def _for_queue(scans, opened=None, *, open_one=True):
    """*scans* with what a row of the queue shows. The one whose id is
    *opened* starts open, or else the first; with *open_one* false, only
    the one whose id is *opened*.

    Only the open row's records are laid out. Laying them out compares
    each with the others, and with the title page, so the cost grows
    with the square of how many a scan found; a closed row says how
    many there are and where from, and fetches its cards from
    ``scan_records`` when it is opened.
    """
    scans = list(scans)
    if open_one and scans and opened not in {scan.pk for scan in scans}:
        opened = scans[0].pk
    for scan in scans:
        candidates = scan.candidate_records or []
        scan.is_open = scan.pk == opened
        scan.found = _lay_out(scan) if scan.is_open else None
        scan.record_count = len(candidates)
        scan.sources = sources(candidates)
        scan.reading = _reading(scan)
        scan.is_long_pending = _is_long_pending(scan)
        # The first record found heads the first group.
        scan.heading = (scan.ocr_output or {}).get("title") or (
            as_record(candidates[0]).title if candidates else ""
        )
    return scans


@login_required
@require_GET
def scan_records(request, scan_id):
    """The records of a scan in the queue, as its row shows them open:
    a closed row asks for them when it is opened."""
    scan = get_object_or_404(ScanResult, pk=scan_id)
    if scan.status != "pending":
        return _notice(request, "This scan has been added or discarded.")
    return render(
        request,
        "ingest/_cards.html",
        {
            "found": _lay_out(scan),
            "scan": scan,
            "came_from": request.GET.get("from", "queue"),
        },
    )


@login_required
def review_queue(request):
    """Show every pending ScanResult, reachable at /ingest/ and
    /ingest/queue/ alike.

    Every logged-in cataloger sees and can act on the whole queue --
    several people scan while one reviews, and that only works if the
    reviewer isn't limited to what they scanned themselves.

    Each scan is a row that opens to its records, as the same cards a
    search shows. ``?open=`` names the one to open first.

    ``?age=old`` narrows the list to scans past ``LONG_PENDING_DAYS``,
    so the queue can be worked down deliberately rather than only from
    the top. Filtering only removes rows; it never reorders what is
    left, which stays newest-first exactly as the unfiltered queue
    does.
    """
    show_old_only = request.GET.get("age") == "old"

    scans = list(ScanResult.objects.filter(status="pending"))
    long_pending = [scan for scan in scans if _is_long_pending(scan)]
    shown = _for_queue(
        long_pending if show_old_only else scans,
        opened=_parse_int(request.GET.get("open")),
    )

    return render(
        request,
        "ingest/review_queue.html",
        {
            "scans": shown,
            "came_from": "old" if show_old_only else "queue",
            "show_old_only": show_old_only,
            "long_pending_count": len(long_pending),
            "staging_retention_days": settings.STAGING_RETENTION_DAYS,
        },
    )


def _discard(scan):
    """Mark *scan* discarded, if nobody has added or discarded it.

    Returns whether it was this call that did.
    """
    return bool(
        ScanResult.objects.filter(
            pk=scan.pk, status__in=ScanResult.OPEN
        ).update(status="discarded", updated_at=timezone.now())
    )


@login_required
@require_POST
def discard_scan(request, scan_id):
    """Discard a scan from the queue or the barcode page."""
    _discard(get_object_or_404(ScanResult, pk=scan_id))
    return _after_scan_action(request)


@login_required
@never_cache
def qr_code_view(request):
    """A QR code, as a PNG, that signs a phone in as the current user.

    Each one drawn holds a new link: see ``PhoneLink`` for how long it
    works. The optional ``target`` query param ("isbn" or "title",
    default "isbn") selects the scan page the phone lands on. A phone
    signed in this way cannot show a code for another.
    """
    target = request.GET.get("target", "isbn")
    if target not in phone.TARGETS:
        return HttpResponseBadRequest("Unknown target.")
    if is_phone_session(request):
        return HttpResponseForbidden("Show the code on a computer.")

    link = PhoneLink.make(request, target)

    # Build the full URL for the phone auth endpoint.
    # request.is_secure() may be False behind runserver_plus with SSL,
    # so also check CSRF_TRUSTED_ORIGINS for an https:// entry.
    trusted = getattr(settings, "CSRF_TRUSTED_ORIGINS", [])
    has_https_origin = any(o.startswith("https://") for o in trusted)
    scheme = "https" if request.is_secure() or has_https_origin else "http"
    host = request.get_host()
    path = reverse("phone_scan_auth", args=[link.token])
    url = f"{scheme}://{host}{path}"

    # Generate QR code image.
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return HttpResponse(buf.getvalue(), content_type="image/png")


# GET only: a HEAD request, which some apps send to preview a link, must
# not use it up.
@require_GET
@never_cache
def phone_scan_auth(request, token):
    """Sign a phone in from the link in a QR code."""
    link = PhoneLink.take(token)
    if link is not None:
        phone.sign_in(request, link)
    page = phone.page_for(request)
    if page is None:
        return render(request, "ingest/phone_link_refused.html", status=410)
    # A link that no longer works still leads a phone that is signed in
    # to its page: a browser may open one link twice.
    return redirect(page)


def _parse_int(value):
    """Try to parse an integer from a string, returning None on failure."""
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None
