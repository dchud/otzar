"""Management command to take out of stored records what names nothing.

A catalog record can say that its place or its publisher is not known,
give a number where a series title goes, end a chain of subjects with a
period, or code no language. The parser leaves each of these out of what
it reads, and finds the language in 041 where 008 codes none (see
``sources.marc``). A stored record that holds one anyway puts "[s.n.]",
"[S.l.]", "#" or ":z Geschichte" in the browse lists as a heading of its
own, or "|||" in the filter as a language.

This reads each record's MARC again with the parser, and changes what
the parser leaves out. The parser's own rules decide which stored values
those are, and its reading of the MARC gives what takes their place, so
a value is changed only where the record's MARC is there to read. A
record without it, entered by hand or from Open Library, is left alone,
and so is anything else in a record that differs from its MARC: a
person may have changed it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from django.core.management.base import BaseCommand
from django.db import models, transaction

from catalog.models import Publisher, Record, Series, SeriesVolume, Subject
from catalog.search import reindex_records
from catalog.utils import description_text, strip_marc_punctuation
from sources.marc import (
    is_chain_period,
    is_language_code,
    names_no_place,
    names_no_publisher,
    names_no_series,
    parse_record,
    record_from_marcjson,
)


@dataclass(frozen=True)
class Heading:
    """A kind of heading a record links to: the relation on the record,
    the model, what the report calls one, the column that names it, and
    the parser's rule for one that names nothing."""

    relation: str
    model: type[models.Model]
    called: str
    column: str
    names_nothing: Callable[[str], bool]

    def name(self, heading):
        return getattr(heading, self.column)


HEADINGS = (
    Heading("publishers", Publisher, "publisher", "name", names_no_publisher),
    Heading("series", Series, "series", "title", names_no_series),
    Heading("subjects", Subject, "subject", "heading", is_chain_period),
)


@dataclass
class Repair:
    """What to change in one record: its columns, as {name: (stored,
    new)}, and the headings to take off it, as {relation: [heading]}."""

    record: Record
    columns: dict = field(default_factory=dict)
    taken_off: dict = field(default_factory=dict)

    def __bool__(self):
        return bool(self.columns or self.taken_off)


def repair(record, parsed):
    """What *record* holds that names nothing, by *parsed*, what the
    parser reads from its MARC."""
    found = Repair(record)
    for kind in HEADINGS:
        headings = [
            heading
            for heading in getattr(record, kind.relation).all()
            if kind.names_nothing(kind.name(heading))
        ]
        if headings:
            found.taken_off[kind.relation] = headings

    columns = {}
    place = record.place_of_publication
    if place and names_no_place(place):
        columns["place_of_publication"] = (
            place,
            strip_marc_punctuation(parsed["place"]),
        )
    if record.language and not is_language_code(record.language):
        columns["language"] = (record.language, parsed["language"] or "")

    # The parser keeps the publication statement where it leaves a place
    # or a publisher out, so that the page still says so in the
    # catalog's words.
    imprint_changed = (
        "place_of_publication" in columns or "publishers" in found.taken_off
    )
    if imprint_changed and not record.publication_statement:
        statement = description_text(parsed)["publication_statement"]
        columns["publication_statement"] = ("", statement)

    found.columns = {
        name: (stored, new)
        for name, (stored, new) in columns.items()
        if stored != new
    }
    return found


def places_naming_nothing(record_pks):
    """The publishers on the records with *record_pks*, named, whose
    place names nothing.

    A publisher's place is shown for a record that has none of its own,
    so one that says the place is not known would come back there.
    """
    return [
        publisher
        for publisher in Publisher.objects.filter(records__in=record_pks)
        .exclude(place="")
        .distinct()
        .order_by("pk")
        if names_no_place(publisher.place)
        and not names_no_publisher(publisher.name)
    ]


def left_with_none(repairs, applied):
    """The headings that name nothing and have no record under them, or
    will have none once *repairs* are applied, as (kind, heading)."""
    taking = {}
    for found in repairs:
        for relation, headings in found.taken_off.items():
            for heading in headings:
                taking.setdefault((relation, heading.pk), set()).add(
                    found.record.pk
                )
    left = []
    for kind in HEADINGS:
        for heading in kind.model.objects.order_by("pk"):
            if not kind.names_nothing(kind.name(heading)):
                continue
            still = heading.records.all()
            if not applied:
                still = still.exclude(
                    pk__in=taking.get((kind.relation, heading.pk), ())
                )
            if not still.exists():
                left.append((kind, heading))
    return left


class Command(BaseCommand):
    help = (
        "Take out of records read from MARC the places, publishers, "
        "series, subjects and languages that name nothing, by the rules "
        "the parser reads MARC with. Reports what it would change; pass "
        "--apply to write."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes. Without it nothing is saved.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        if not apply_changes:
            self.stdout.write("REPORT ONLY — nothing will be written.\n")

        with transaction.atomic():
            totals = self._run(apply_changes)

        self.stdout.write("\n--- Summary ---")
        for label, count in totals.items():
            self.stdout.write(f"{label + ':':<38}{count}")
        if not apply_changes and totals["Records changed"]:
            self.stdout.write("\nRe-run with --apply to write the changes.")

    def _run(self, apply_changes):
        records = Record.objects.order_by("pk").prefetch_related(
            *(kind.relation for kind in HEADINGS)
        )
        repairs, read = [], []
        without = unread = 0
        for record in records.iterator(chunk_size=500):
            if not record.source_marc:
                without += 1
                continue
            try:
                parsed = parse_record(record_from_marcjson(record.source_marc))
            except Exception as error:  # noqa: BLE001 - see below
                # A stored record that cannot be read again is reported
                # and left as it is, rather than stopping every other.
                unread += 1
                self.stdout.write(
                    f"  Record {record.record_id}: its MARC could not be "
                    f"read ({error})"
                )
                continue
            read.append(record.pk)
            if found := repair(record, parsed):
                repairs.append(found)

        for found in repairs:
            self._report(found)
            if apply_changes:
                self._apply(found)

        places = places_naming_nothing(read)
        for publisher in places:
            self.stdout.write(
                f"  Publisher pk={publisher.pk} place: "
                f"{publisher.place!r} -> ''"
            )
            if apply_changes:
                publisher.place = ""
                publisher.save(update_fields=["place"])

        left = left_with_none(repairs, apply_changes)
        if left:
            self.stdout.write(
                "\nHeadings that name nothing, with no record under them. "
                'In the admin, choose "No linked records" beside the list '
                'and run "Delete selected items with no linked records":'
            )
            for kind, heading in left:
                self.stdout.write(
                    f"  {kind.called.capitalize()} pk={heading.pk} "
                    f"{kind.name(heading)!r}"
                )

        record_ids = [found.record.record_id for found in repairs]
        if apply_changes:
            reindex_records(record_ids)

        def taken_off(relation):
            return sum(
                len(found.taken_off.get(relation, ())) for found in repairs
            )

        def changed(column):
            return sum(column in found.columns for found in repairs)

        reindexed = "re-indexed" if apply_changes else "to re-index"
        return {
            "Records read": len(read),
            "Records without MARC, left alone": without,
            "Records whose MARC could not be read": unread,
            "Records changed": len(repairs),
            "Places changed": changed("place_of_publication"),
            "Publication statements added": changed("publication_statement"),
            "Languages changed": changed("language"),
            "Publishers taken off records": taken_off("publishers"),
            "Series taken off records": taken_off("series"),
            "Subjects taken off records": taken_off("subjects"),
            "Publishers' places cleared": len(places),
            "Headings left with no records": len(left),
            f"Records {reindexed}": len(record_ids),
        }

    def _report(self, found):
        record_id = found.record.record_id
        for name, (stored, new) in found.columns.items():
            label = name.replace("_", " ")
            self.stdout.write(
                f"  Record {record_id} {label}: {stored!r} -> {new!r}"
            )
        for kind in HEADINGS:
            for heading in found.taken_off.get(kind.relation, ()):
                self.stdout.write(
                    f"  Record {record_id} {kind.called} "
                    f"{kind.name(heading)!r}: taken off"
                )

    def _apply(self, found):
        record = found.record
        for name, (_, new) in found.columns.items():
            setattr(record, name, new)
        if found.columns:
            record.save()
        for relation, headings in found.taken_off.items():
            getattr(record, relation).remove(*headings)
        if series := found.taken_off.get("series"):
            SeriesVolume.objects.filter(
                record=record, series__in=series
            ).delete()
