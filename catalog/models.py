from typing import ClassVar

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import models
from django.db.models import Value
from django.db.models.functions import Cast, NullIf
from django.utils.text import slugify

from catalog import credits
from catalog.fields import NFCCharField, NFCTextField
from catalog.id_generation import generate_record_id
from catalog.relators import role_names, unique
from sources.catalogs import CATALOGS, OWN_NUMBERS, SOURCES

# Choices that come from the table of catalogs are functions, so that adding
# a catalog to it needs no migration.


def source_catalogs() -> list[tuple[str, str]]:
    """The catalogs a record can come from, and Open Library, by code."""
    return [(source.code, source.name) for source in SOURCES]


def subject_sources() -> list[tuple[str, str]]:
    """Where a subject heading can come from."""
    return [
        *((catalog.code, catalog.short) for catalog in CATALOGS),
        ("local", "Local"),
    ]


def identifier_types() -> list[tuple[str, str]]:
    """The numbers a record can have."""
    return [
        ("ISBN", "ISBN"),
        ("LCCN", "LCCN"),
        ("LCC", "LC Classification"),
        ("DDC", "Dewey Decimal"),
        ("VIAF", "VIAF ID"),
        ("OCLC", "OCLC Number"),
        *(
            (code, f"{catalog.short} Control Number")
            for code, catalog in OWN_NUMBERS.items()
        ),
    ]


class Record(models.Model):
    """A bibliographic record in the catalog."""

    record_id = models.CharField(
        max_length=50, unique=True, editable=False, db_index=True
    )
    slug = models.SlugField(max_length=255, allow_unicode=True, blank=True)
    title = NFCCharField(max_length=500)
    title_romanized = NFCCharField(max_length=500, blank=True)
    subtitle = NFCCharField(max_length=500, blank=True)
    volume_part_number = NFCCharField(
        max_length=255,
        blank=True,
        help_text=(
            "Designation of the part of a multi-part title this record "
            'describes, from MARC 245 $n: "Volume 2", "Bd. 4, T. 2".'
        ),
    )
    volume_part_title = NFCCharField(
        max_length=500,
        blank=True,
        help_text=(
            'Name of that part, from MARC 245 $p: "Sefer Mishpatim". '
            "A part title, so it is as long as any other title."
        ),
    )
    statement_of_responsibility = NFCTextField(
        blank=True,
        help_text=(
            "Responsibility for the work as transcribed from the item, "
            "from MARC 245 $c. Where the added entries carry no relator "
            "term, this is the only record of which contributor did "
            "what."
        ),
    )
    # The year a record sorts and files by, and how much of it is known.
    # For a decade or a century the year is the first of the span, so
    # 1950 with DECADE is the 1950s. Any year is valid, one before 1000
    # included: manuscripts are cataloged here too.
    YEAR, DECADE, CENTURY = "year", "decade", "century"
    DATE_PRECISIONS: ClassVar[list[tuple[str, str]]] = [
        (YEAR, "Year"),
        (DECADE, "Decade"),
        (CENTURY, "Century"),
    ]
    date_of_publication = models.IntegerField(
        null=True, blank=True, db_index=True
    )
    date_of_publication_precision = models.CharField(
        max_length=10,
        choices=DATE_PRECISIONS,
        default=YEAR,
        help_text="How much of the year is known.",
    )
    # The date as printed: MARC 260/264 $c, or what a cataloger typed.
    date_of_publication_display = NFCCharField(max_length=100, blank=True)
    place_of_publication = NFCCharField(max_length=255, blank=True)
    publication_statement = NFCTextField(
        blank=True,
        help_text=(
            "Place, publisher and date as printed, when the fields above "
            "romanize them or leave out one that is not known."
        ),
    )
    # One statement to a line in each of these: a catalog can give
    # several, and a second edition statement is not part of the first.
    edition = NFCTextField(
        blank=True, help_text="The edition, as the item states it."
    )
    physical_description = NFCTextField(
        blank=True,
        help_text='Extent, illustrations and size: "xv, 323 pages ; 24 cm".',
    )
    summary = NFCTextField(
        blank=True, help_text="What the book is about, in a paragraph or so."
    )
    catalog_notes = NFCTextField(
        blank=True,
        help_text=(
            "Notes about the edition, one per line: a bibliography, the "
            "languages of the text, an earlier title."
        ),
    )
    language = models.CharField(max_length=50, blank=True)
    source_marc = models.JSONField(null=True, blank=True)
    source_catalog = models.CharField(
        max_length=10, choices=source_catalogs, blank=True
    )
    notes = NFCTextField(
        blank=True, help_text="Your own notes about this copy."
    )
    provenance = NFCTextField(
        blank=True,
        help_text=(
            "Ownership history of this copy in prose: former owners, how "
            "it was acquired, where it has been. Transcribe a bookplate, "
            "a dedication or a stamp in its own field instead."
        ),
    )
    # The marks of ownership the copy carries, transcribed as they
    # read. Provenance says who owned the item; these say what the item
    # itself shows for it. They are text rather than CharFields because
    # a transcription has no width worth picking: a bookplate can carry
    # a motto and a donor line, a dedication runs to a paragraph, and a
    # copy can bear several stamps, each on its own line.
    bookplate_text = NFCTextField(
        blank=True,
        help_text=(
            "Text of any bookplate pasted into this copy, including the "
            "owner's name and any motto."
        ),
    )
    dedication_text = NFCTextField(
        blank=True,
        help_text=(
            "Text of any handwritten dedication or presentation "
            "inscription, with who wrote it for whom, if the "
            "inscription says."
        ),
    )
    stamp_text = NFCTextField(
        blank=True,
        help_text=(
            "Text of any stamp on this copy — a library, a "
            "bookseller, a private collection. One stamp per line."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="records",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    authors = models.ManyToManyField(
        "Author", through="Contribution", blank=True, related_name="records"
    )
    subjects = models.ManyToManyField(
        "Subject", blank=True, related_name="records"
    )
    publishers = models.ManyToManyField(
        "Publisher", blank=True, related_name="records"
    )
    locations = models.ManyToManyField(
        "Location", blank=True, related_name="records"
    )
    # Which series this record belongs to, whatever kind they are. A
    # record's other groupings are all plain many-to-many, and series
    # membership is the same fact: this book is one of those. Where it
    # sits within one, when the series is a work-set with positions, is
    # SeriesVolume.
    series = models.ManyToManyField(
        "Series", blank=True, related_name="records"
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]

    def __str__(self):
        return f"{self.record_id}: {self.title}"

    def save(self, *args, **kwargs):
        if not self.record_id:
            if not self.pk:
                super().save(*args, **kwargs)
                self.record_id = generate_record_id(self.pk)
                kwargs["force_update"] = True
                kwargs.pop("force_insert", None)
            else:
                self.record_id = generate_record_id(self.pk)
        if not self.slug:
            source = self.title_romanized or self.title
            self.slug = slugify(source, allow_unicode=True)[:255]
        # A decade or a century is stored as the first year of its span,
        # whichever path the year came in by.
        span = {self.DECADE: 10, self.CENTURY: 100}.get(
            self.date_of_publication_precision
        )
        if span and self.date_of_publication is not None:
            self.date_of_publication -= self.date_of_publication % span
        super().save(*args, **kwargs)

    def add_contributor(self, author, roles=()):
        """Name *author* on this record, adding to any roles they have."""
        contribution, _ = self.contributions.get_or_create(author=author)
        contribution.roles = unique([*contribution.roles, *(roles or [])])
        contribution.save()

    def set_contributors(self, people):
        """Make *people* the ones on this record, as (author, roles), in
        the order given. Somebody listed twice has the roles of both."""
        wanted = {}
        for author, roles in people:
            wanted[author.pk] = unique([*wanted.get(author.pk, []), *roles])
        now = list(self.contributions.values_list("author_id", "roles"))
        if now == list(wanted.items()):
            return
        self.contributions.all().delete()
        # Their order is the order they are added in.
        Contribution.objects.bulk_create(
            [
                Contribution(record=self, author_id=pk, roles=roles)
                for pk, roles in wanted.items()
            ]
        )

    @property
    def year_display(self):
        """The year as lists show it: 1950, 1950s or 20th century."""
        year = self.date_of_publication
        if year is None:
            return ""
        if self.date_of_publication_precision == self.DECADE:
            return f"{year}s"
        if self.date_of_publication_precision == self.CENTURY:
            return f"{ordinal(year // 100 + 1)} century"
        return str(year)

    @property
    def source_line(self):
        """Where the record came from, to follow "Record from"."""
        return credits.line(self)

    def get_date_display(self):
        """The date as a record shows it: as printed, or else the year."""
        return self.date_of_publication_display or self.year_display


def ordinal(n):
    """1st, 2nd, 3rd, 4th, 11th, 21st."""
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# Records that belong to a decade: a year is known to the year or the
# decade. One known only to the century has no decade to file under.
IN_A_DECADE = models.Q(date_of_publication__isnull=False) & ~models.Q(
    date_of_publication_precision=Record.CENTURY
)


class Author(models.Model):
    name = NFCCharField(max_length=500)
    name_romanized = NFCCharField(max_length=500, blank=True)
    viaf_id = models.CharField(max_length=50, blank=True, db_index=True)
    variant_names = models.JSONField(default=list, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self):
        if self.name_romanized:
            return f"{self.name} / {self.name_romanized}"
        return self.name


class Contribution(models.Model):
    """One person's part in one book.

    What somebody did belongs here and not on the person: the same
    person edits one book and writes another. A catalog often gives no
    role, and then there is none to show.
    """

    record = models.ForeignKey(
        Record, on_delete=models.CASCADE, related_name="contributions"
    )
    author = models.ForeignKey(
        Author, on_delete=models.CASCADE, related_name="contributions"
    )
    # MARC relator codes ("edt"), or the catalog's own word for a role
    # that has no code. See catalog.relators.
    roles = models.JSONField(default=list, blank=True)

    class Meta:
        # The order they were added in, which for an imported record is
        # the catalog's: the main author and then the rest.
        ordering: ClassVar[list[str]] = ["pk"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["record", "author"], name="one_contribution_each"
            )
        ]

    def __str__(self):
        roles = role_names(self.roles)
        return f"{self.author}, {roles}" if roles else str(self.author)


class Subject(models.Model):
    heading = NFCCharField(max_length=500)
    heading_romanized = NFCCharField(max_length=500, blank=True)
    source = models.CharField(
        max_length=10,
        choices=subject_sources,
        blank=True,
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["heading"]

    def __str__(self):
        return self.heading


class Publisher(models.Model):
    name = NFCCharField(max_length=500)
    name_romanized = NFCCharField(max_length=500, blank=True)
    place = NFCCharField(max_length=255, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self):
        if self.place:
            return f"{self.name} ({self.place})"
        return self.name


class Series(models.Model):
    """A series title, and otzar's opinion of what kind of thing it is.

    A 490 or 830 series statement carries two different things under one
    field. Some name a work issued in parts -- Talmud Bavli, Miqraot
    Gedolot -- which somebody sets out to complete and can be missing a
    volume of. Others name a publisher's line -- ArtScroll, Studia
    Judaica -- whose books share nothing but their publisher, where
    volume 3 is not something anyone holds or lacks.

    ``kind`` is which of the two this row is. Only a work-set has
    positions and gaps; a publisher's series has members and nothing
    else, because a gap placeholder asserts that a volume exists and is
    not held, and that is false of a line no one completes.

    A numbered monographic series -- ``Schriften des Institutum Judaicum
    in Berlin ; Nr. 38`` -- is a publisher's series whose books are
    counted. It is not a third kind here: the number says the publisher
    keeps a running count, not that the books are one work, and nothing
    downstream would branch on it. Whether a number is present is a
    fact about a record, and naming a kind for it would put in a
    category what the data already says.
    """

    KIND_WORK = "work"
    KIND_IMPRINT = "imprint"
    KIND_CHOICES: ClassVar[list[tuple[str, str]]] = [
        (KIND_WORK, "Multi-volume work"),
        (KIND_IMPRINT, "Publisher's series"),
    ]

    # Where the kind came from. An imported kind was inferred from a
    # record; an asserted one is what a person said, and no incoming
    # record may overwrite it. The vocabulary is the one the rest of
    # the set work uses for the same distinction.
    SOURCE_IMPORTED = "imported"
    SOURCE_ASSERTED = "asserted"
    KIND_SOURCE_CHOICES: ClassVar[list[tuple[str, str]]] = [
        (SOURCE_IMPORTED, "Read from a record"),
        (SOURCE_ASSERTED, "Set by hand"),
    ]

    title = NFCCharField(max_length=500)
    title_romanized = NFCCharField(max_length=500, blank=True)
    total_volumes = models.IntegerField(null=True, blank=True)
    kind = models.CharField(
        max_length=10,
        choices=KIND_CHOICES,
        default=KIND_IMPRINT,
        help_text=(
            "Whether this is a work issued in parts, which can be "
            "completed and can have gaps, or a publisher's line, which "
            "cannot."
        ),
    )
    kind_source = models.CharField(
        max_length=10,
        choices=KIND_SOURCE_CHOICES,
        default=SOURCE_IMPORTED,
        help_text=(
            "Set by hand once a person has decided the kind. Incoming "
            "records stop changing it from then on."
        ),
    )
    publisher = models.ForeignKey(
        Publisher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="series_set",
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["title"]
        verbose_name_plural = "series"

    def __str__(self):
        return self.title

    @property
    def is_work_set(self) -> bool:
        """Whether this series has volumes somebody can complete."""
        return self.kind == self.KIND_WORK

    def unnumbered(self):
        """The records in this set that have no place in its order."""
        return self.records.exclude(
            pk__in=self.volumes.filter(record__isnull=False).values("record")
        ).order_by("title", "volume_part_title", "pk")


# Volume 10 after volume 2, and a volume called "Index" after both:
# text that does not begin with a number reads as 0, which is no volume.
_BY_VOLUME_NUMBER = NullIf(
    Cast("volume_number", models.IntegerField()), Value(0)
).asc(nulls_last=True)


class SeriesVolume(models.Model):
    """One position in a work-set, held or waiting to be.

    Membership in a series is ``Record.series``; this says where in the
    set a record sits, which only a work-set has. A row with no record
    is a gap: a volume the set is known to contain and the collection
    does not hold.

    A place is a number, so a record whose number is not known belongs
    to the set and has no row here. Any count of records can be in that
    state, where two claims to one number are a conflict.
    """

    series = models.ForeignKey(
        Series, on_delete=models.CASCADE, related_name="volumes"
    )
    record = models.ForeignKey(
        Record,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="series_volumes",
    )
    volume_number = NFCCharField(max_length=50)
    held = models.BooleanField(default=True)

    class Meta:
        ordering: ClassVar[list] = [_BY_VOLUME_NUMBER, "volume_number"]
        unique_together: ClassVar[list[tuple[str, str]]] = [
            ("series", "volume_number")
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=~models.Q(volume_number=""),
                name="seriesvolume_has_a_number",
            )
        ]

    def __str__(self):
        status = "" if self.held else " (not held)"
        return f"{self.series.title} vol. {self.volume_number}{status}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.record is not None:
            self.record.series.add(self.series)


class Location(models.Model):
    """A shelf, as the pages call it: somewhere a copy is kept."""

    label = NFCCharField(
        "name",
        max_length=255,
        unique=True,
        help_text="As it is to be written: “Floor 1, Room B, Shelf 4a”.",
    )

    class Meta:
        verbose_name = "shelf"
        verbose_name_plural = "shelves"
        ordering: ClassVar[list[str]] = ["label"]

    def __str__(self):
        return self.label


class ExternalIdentifier(models.Model):
    record = models.ForeignKey(
        Record, on_delete=models.CASCADE, related_name="external_identifiers"
    )
    identifier_type = models.CharField(max_length=10, choices=identifier_types)
    value = models.CharField(max_length=100)

    class Meta:
        unique_together: ClassVar[list[tuple[str, str, str]]] = [
            ("record", "identifier_type", "value")
        ]
        ordering: ClassVar[list[str]] = ["identifier_type", "value"]

    def __str__(self):
        return f"{self.identifier_type}: {self.value}"


class OtherSource(models.Model):
    """Another catalog's record for the same book, which filled in what
    the one this record was made from leaves out.

    ``Record.source_marc`` and ``source_catalog`` are the record a person
    picked, which describes the book. This is one they included with it.
    Its MARC is kept whole, so that what it gives can be read again, and
    ``gave`` has the values that were taken from it, by detail: see
    ``catalog.credits``.
    """

    record = models.ForeignKey(
        Record, on_delete=models.CASCADE, related_name="other_sources"
    )
    catalog = models.CharField(max_length=10, choices=source_catalogs)
    marc = models.JSONField(null=True, blank=True)
    gave = models.JSONField(default=dict, blank=True)

    class Meta:
        # The order they were included in: the first to give a detail is
        # the one it was taken from.
        ordering: ClassVar[list[str]] = ["pk"]

    def __str__(self):
        return f"{self.get_catalog_display()} for {self.record.record_id}"


class TitlePageImage(models.Model):
    record = models.ForeignKey(
        Record,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="title_page_images",
    )
    image = models.ImageField(upload_to="title-pages/%Y/%m/%d/")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    staged = models.BooleanField(default=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-uploaded_at"]

    def __str__(self):
        if self.record:
            return f"Title page for {self.record.record_id}"
        return f"Staged image ({self.uploaded_at:%Y-%m-%d})"


class RecordCover(models.Model):
    """An edition cover image fetched from a third-party source and
    cached locally.

    Kept under its own prefix (``covers/``) rather than sharing
    ``title-pages/``: a cover belongs to Open Library, not to this
    collection, and can be re-fetched at will if it is lost. A
    photograph of a title page cannot be retaken once the book is sold,
    so the two need different backup and retention rules -- one tree
    cannot express both.

    One record has at most one cover, hence a one-to-one rather than
    the foreign key ``TitlePageImage`` uses: a record can carry several
    photographs of the copy it holds, but Open Library offers a single
    edition image.
    """

    record = models.OneToOneField(
        Record, on_delete=models.CASCADE, related_name="cover"
    )
    image = models.ImageField(upload_to="covers/%Y/%m/%d/")
    source_url = models.URLField(
        max_length=500,
        help_text=(
            "Where the image was fetched from, kept for attribution "
            "and for re-fetching if the stored file is lost."
        ),
    )
    fetched_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Cover for {self.record.record_id}"

    @classmethod
    def store(cls, record, source_url, content):
        """Save cover bytes a lookup already retrieved.

        Takes the URL and bytes an :mod:`sources.covers` lookup already
        holds, so nothing is fetched twice. Replaces any cover already
        stored for this record. A lookup returns nothing but JPEG.

        The file is written before the row. A request cut off between
        the two leaves a file no row names, and the record without a
        cover, which ``fetch_covers`` looks for again; the other order
        would leave a row naming no file, which the record's page
        cannot show.
        """
        image = cls(record=record).image
        image.save(f"{record.record_id}.jpg", ContentFile(content), save=False)
        cover, _ = cls.objects.update_or_create(
            record=record,
            defaults={"source_url": source_url, "image": image.name},
        )
        return cover


class SeriesClaim(models.Model):
    """One person's in-progress attempt to catalog a run of volumes.

    A claim holds transient search and review state: which volumes were
    asked for, what each lookup turned up, and what the cataloger chose.
    ``Series`` and ``SeriesVolume`` hold what the collection actually
    contains. Keeping the two apart means an abandoned claim leaves no
    trace in the catalog, and a committed one adds only finished rows.

    Every foreign key out of a claim nulls on delete. A claim records
    work someone did, so removing the series it targeted, the account
    that made it, or the scan it started from must not take that record
    with it.
    """

    STATUS_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("pending", "Pending"),
        ("committed", "Committed"),
        ("cancelled", "Cancelled"),
    ]

    series = models.ForeignKey(
        Series,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="claims",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="series_claims",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    volume_spec = NFCCharField(max_length=200)
    originating_scan = models.ForeignKey(
        "ingest.ScanResult",
        on_delete=models.SET_NULL,
        null=True,
        related_name="series_claims",
    )
    originating_volume_number = NFCCharField(max_length=50, blank=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="pending"
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at"]

    def __str__(self):
        title = self.series.title if self.series else "unassigned series"
        return f"{title} vols. {self.volume_spec} ({self.status})"


class SeriesClaimRow(models.Model):
    """One volume within a claim, and what searching for it produced.

    ``search_status`` covers both what a lookup found and what the
    cataloger decided about it, because a row has one outcome and a
    single field keeps the two from contradicting each other.
    """

    SEARCH_STATUS_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("pending", "Pending"),
        ("searching", "Searching"),
        ("found", "Found"),
        ("no_match", "No match"),
        ("multiple", "Multiple matches"),
        ("manual_skip", "Skip"),
        ("manual_held", "Mark held"),
    ]

    claim = models.ForeignKey(
        SeriesClaim, on_delete=models.CASCADE, related_name="rows"
    )
    volume_number = NFCCharField(max_length=50)
    search_status = models.CharField(
        max_length=20, choices=SEARCH_STATUS_CHOICES, default="pending"
    )
    candidate_records = models.JSONField(default=list, blank=True)
    selected_candidate_index = models.IntegerField(null=True, blank=True)
    created_record = models.ForeignKey(
        "catalog.Record",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="series_claim_rows",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["volume_number"]
        unique_together: ClassVar[list[tuple[str, str]]] = [
            ("claim", "volume_number")
        ]

    def __str__(self):
        return f"vol. {self.volume_number} ({self.search_status})"


class SpellingGroup(models.Model):
    """Spellings of one word that a search joins because they are listed.

    The rule in `catalog.sounds` joins the spellings that can be told
    from their letters. A difference of vowel, or of s for t, cannot be,
    so those words are listed here, and whoever runs the catalog can
    change the list. A search for any spelling in a group finds them all
    (see `catalog.spellings`), and the groups it finds are read from
    here each time, so a change holds from the next search on.
    """

    SPELLING, TRANSLATION, LAST_NAME = "spelling", "translation", "last-name"
    KINDS: ClassVar[list[tuple[str, str]]] = [
        (SPELLING, "Spelling"),
        (TRANSLATION, "Translation"),
        (LAST_NAME, "Last name"),
    ]

    spellings = NFCTextField()
    kind = models.CharField(max_length=20, choices=KINDS, default=SPELLING)
    is_on = models.BooleanField("on", default=True)
    note = NFCCharField(max_length=255, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["spellings"]
        verbose_name = "group of spellings"
        verbose_name_plural = "other spellings"

    def __str__(self):
        return ", ".join(self.lines)

    @property
    def lines(self):
        """The spellings, one to a line of the field."""
        return [line.strip() for line in self.spellings.splitlines() if line]


class ReplicationProbe(models.Model):
    """One row that ``snapshot_db`` rewrites to test replication.

    Litestream uploads only when the database changes, so on a day with
    no cataloging the newest object in the replica is old even though
    Litestream is running. The snapshot command writes this row and
    then waits for a new object to appear under the replica path: a
    change made just now either reaches the bucket or replication has
    stopped. The row carries no catalog data.
    """

    written_at = models.DateTimeField()

    def __str__(self):
        return f"replication probe at {self.written_at:%Y-%m-%d %H:%M:%S}"
