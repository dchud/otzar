from collections.abc import Callable
from typing import ClassVar

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.db.models import Count
from django.template.response import TemplateResponse
from django.utils.html import format_html, format_html_join

from catalog import letters, sounds
from catalog.forms import (
    MergeShelvesForm,
    RolesField,
    SpellingGroupForm,
    refuse_unlisted_language,
    refuse_unlisted_roles,
)
from catalog.language_codes import language_name
from catalog.models import (
    Author,
    Contribution,
    ExternalIdentifier,
    Location,
    Publisher,
    Record,
    Series,
    SeriesVolume,
    SpellingGroup,
    Subject,
    TitlePageImage,
)
from catalog.search import reindex_records
from catalog.templatetags.bidi import bdi


@admin.action(
    description="Delete selected items with no linked records",
    permissions=["delete"],
)
def delete_orphans(modeladmin, request, queryset):
    """Delete selected items that have no linked records.

    It deletes, so it is offered only to an account that may delete
    them, as Django's own "Delete selected" is.

    Nothing here touches the search index: an orphan is an object no
    record links to, so no record's indexed text changes.
    """
    deleted = 0
    for obj in queryset:
        if obj.records.count() == 0:
            obj.delete()
            deleted += 1
    modeladmin.message_user(request, f"Deleted {deleted} orphaned item(s).")


class OrphanFilter(admin.SimpleListFilter):
    title = "record links"
    parameter_name = "orphan"

    def lookups(self, request, model_admin):
        return [
            ("orphan", "No linked records"),
            ("linked", "Has linked records"),
        ]

    def queryset(self, request, queryset):
        qs = queryset.annotate(_record_count=Count("records"))
        if self.value() == "orphan":
            return qs.filter(_record_count=0)
        if self.value() == "linked":
            return qs.filter(_record_count__gt=0)
        return queryset


class LanguageFilter(admin.SimpleListFilter):
    """Filter records by language, listing names rather than codes."""

    title = "language"
    parameter_name = "language"

    def lookups(self, request, model_admin):
        codes = (
            model_admin.get_queryset(request)
            .values_list("language", flat=True)
            .distinct()
        )
        return sorted(
            ((code, language_name(code)) for code in codes if code.strip()),
            key=lambda pair: pair[1].lower(),
        )

    def queryset(self, request, queryset):
        value = self.value()
        return queryset.filter(language=value) if value else queryset


class IndexedAdmin(admin.ModelAdmin):
    """Admin for a model the search index reads text from.

    The index denormalizes a record's own text together with the names
    of the authors, subjects, publishers and series it links to, so a
    write through the admin has to reindex every record that draws on
    the object saved or deleted -- otherwise a record edited here keeps its
    old text in search, a deleted one keeps an orphaned entry, and a
    renamed author leaves every one of their records stale.

    The default covers the models a record links to. `Record` itself
    overrides it. A model the index holds no text from, such as
    `Location`, does not need this at all.
    """

    def indexed_record_ids(self, obj):
        """Return the ids of records whose indexed text draws on `obj`."""
        return list(obj.records.values_list("record_id", flat=True))

    def save_related(self, request, form, formsets, change):
        # Runs after the many-to-many fields and inlines are saved, so
        # the record is whole by the time it is indexed.
        super().save_related(request, form, formsets, change)
        reindex_records(self.indexed_record_ids(form.instance))

    def delete_model(self, request, obj):
        record_ids = self.indexed_record_ids(obj)
        super().delete_model(request, obj)
        reindex_records(record_ids)

    def delete_queryset(self, request, queryset):
        record_ids = [
            record_id
            for obj in queryset
            for record_id in self.indexed_record_ids(obj)
        ]
        super().delete_queryset(request, queryset)
        reindex_records(record_ids)


class ContributionForm(forms.ModelForm):
    roles = RolesField(
        widget=forms.TextInput(attrs={"aria-label": "Roles", "size": 40})
    )

    def clean_roles(self):
        roles = self.cleaned_data["roles"]
        refuse_unlisted_roles(roles, self.instance.roles)
        return roles


class ContributionInline(admin.TabularInline):
    model = Contribution
    form = ContributionForm
    autocomplete_fields: ClassVar[list[str]] = ["author"]
    extra = 1


class ExternalIdentifierInline(admin.TabularInline):
    model = ExternalIdentifier
    extra = 1


class SeriesVolumeInline(admin.TabularInline):
    model = SeriesVolume
    extra = 1


class TitlePageImageInline(admin.TabularInline):
    model = TitlePageImage
    extra = 0


class RecordAdminForm(forms.ModelForm):
    class Meta:
        help_texts: ClassVar[dict[str, str]] = {
            "language": "A code from the MARC list: heb, yid, eng.",
        }

    def clean_language(self):
        code = self.cleaned_data["language"]
        refuse_unlisted_language(code, self.initial.get("language"))
        return code


@admin.register(Record)
class RecordAdmin(IndexedAdmin):
    form = RecordAdminForm
    list_display: ClassVar[list[str]] = [
        "record_id",
        "title",
        "date_of_publication",
        "source_catalog",
        "created_at",
    ]
    list_filter: ClassVar[list[str | type[admin.SimpleListFilter]]] = [
        "source_catalog",
        LanguageFilter,
    ]
    search_fields: ClassVar[list[str]] = [
        "title",
        "title_romanized",
        "record_id",
        "provenance",
        "bookplate_text",
        "dedication_text",
        "stamp_text",
    ]
    readonly_fields: ClassVar[list[str]] = [
        "record_id",
        "created_at",
        "updated_at",
    ]
    filter_horizontal: ClassVar[list[str]] = [
        "subjects",
        "publishers",
        "locations",
    ]
    inlines: ClassVar[list[type[admin.TabularInline]]] = [
        ContributionInline,
        ExternalIdentifierInline,
        TitlePageImageInline,
    ]

    def indexed_record_ids(self, obj):
        return [obj.record_id]


@admin.register(Author)
class AuthorAdmin(IndexedAdmin):
    list_display: ClassVar[list[str]] = [
        "name",
        "name_romanized",
        "viaf_id",
        "record_count",
    ]
    search_fields: ClassVar[list[str]] = [
        "name",
        "name_romanized",
        "viaf_id",
    ]
    list_filter: ClassVar[list[type[admin.SimpleListFilter]]] = [OrphanFilter]
    actions: ClassVar[list[Callable[..., None]]] = [delete_orphans]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(_record_count=Count("records"))
        )

    @admin.display(ordering="_record_count", description="Records")
    def record_count(self, obj):
        return obj._record_count


@admin.register(Subject)
class SubjectAdmin(IndexedAdmin):
    list_display: ClassVar[list[str]] = [
        "heading",
        "heading_romanized",
        "source",
        "record_count",
    ]
    list_filter: ClassVar[list[str | type[admin.SimpleListFilter]]] = [
        "source",
        OrphanFilter,
    ]
    search_fields: ClassVar[list[str]] = ["heading", "heading_romanized"]
    actions: ClassVar[list[Callable[..., None]]] = [delete_orphans]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(_record_count=Count("records"))
        )

    @admin.display(ordering="_record_count", description="Records")
    def record_count(self, obj):
        return obj._record_count


@admin.register(Publisher)
class PublisherAdmin(IndexedAdmin):
    list_display: ClassVar[list[str]] = [
        "name",
        "name_romanized",
        "place",
        "record_count",
    ]
    search_fields: ClassVar[list[str]] = [
        "name",
        "name_romanized",
        "place",
    ]
    list_filter: ClassVar[list[type[admin.SimpleListFilter]]] = [OrphanFilter]
    actions: ClassVar[list[Callable[..., None]]] = [delete_orphans]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(_record_count=Count("records"))
        )

    @admin.display(ordering="_record_count", description="Records")
    def record_count(self, obj):
        return obj._record_count


@admin.register(Series)
class SeriesAdmin(IndexedAdmin):
    """Admin for series, including which kind each one is.

    Changing the kind here is a person deciding, so it is marked as
    asserted and incoming records stop changing it. Saving without
    touching the kind is not, because most edits here are to a title.

    ``kind_source`` is read-only for the same reason: it records how the
    kind was arrived at, and typing a value into it would claim
    something the save did not do.
    """

    list_display: ClassVar[list[str]] = [
        "title",
        "title_romanized",
        "kind",
        "kind_source",
        "total_volumes",
        "publisher",
    ]
    list_filter: ClassVar[list[str | type[admin.SimpleListFilter]]] = [
        "kind",
        "kind_source",
        OrphanFilter,
    ]
    search_fields: ClassVar[list[str]] = ["title", "title_romanized"]
    readonly_fields: ClassVar[list[str]] = ["kind_source"]
    inlines: ClassVar[list[type[admin.TabularInline]]] = [SeriesVolumeInline]
    actions: ClassVar[list[Callable[..., None]]] = [delete_orphans]

    def save_model(self, request, obj, form, change):
        if "kind" in form.changed_data:
            obj.kind_source = Series.SOURCE_ASSERTED
        super().save_model(request, obj, form, change)


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display: ClassVar[list[str]] = ["label", "record_count"]
    search_fields: ClassVar[list[str]] = ["label"]
    list_filter: ClassVar[list[type[admin.SimpleListFilter]]] = [OrphanFilter]
    actions: ClassVar[list[str | Callable[..., None]]] = [
        "merge",
        delete_orphans,
    ]

    @admin.action(
        description="Merge selected shelves into one", permissions=["delete"]
    )
    def merge(self, request, queryset):
        """Ask which name to keep, then put every record of the selected
        shelves on that one and remove the others."""
        shelves = queryset.order_by("-_record_count", "label")
        if len(shelves) < 2:
            self.message_user(
                request, "Select two shelves or more.", messages.WARNING
            )
            return None
        form = MergeShelvesForm(
            request.POST if "keep" in request.POST else None, shelves=shelves
        )
        if form.is_valid():
            names = ", ".join(f"“{shelf}”" for shelf in shelves)
            kept = form.merge()
            self.log_change(request, kept, f"Merged from {names}.")
            count = kept.records.count()
            self.message_user(
                request,
                f"Merged {names}. “{kept}” has {count} "
                f"record{'' if count == 1 else 's'}.",
                messages.SUCCESS,
            )
            return None
        return TemplateResponse(
            request,
            "admin/catalog/location/merge.html",
            {
                **self.admin_site.each_context(request),
                "title": "Merge shelves",
                "opts": self.opts,
                "shelves": shelves,
                "form": form,
                "action_checkbox_name": ACTION_CHECKBOX_NAME,
            },
        )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(_record_count=Count("records"))
        )

    @admin.display(ordering="_record_count", description="Records")
    def record_count(self, obj):
        return obj._record_count


# What the form says the search joins without a group: the letters, and
# spellings that show it.
ALREADY_JOINED = (
    ("ch, kh, ḥ, h", ("Chaim", "Khayim", "Ḥayim", "Haim")),
    ("ts, tz, z", ("Tsion", "Tzion", "Zion")),
    ("sh, sch", ("Shalom", "Schalom")),
    ("y, j and f, ph", ("Yosef", "Joseph")),
    ("t, th and v, w", ("Nativ", "Nathiw")),
    ("k, q, ck, a hard c", ("Kabala", "Cabala")),
    ("one letter or two", ("Kabala", "Kabbala")),
    ("a silent h at the end", ("Tora", "Torah")),
    ("y, i after a vowel", ("Leyb", "Leib")),
    ("-sky, -ski, -skii", ("Twersky", "Twerski", "Twerskii")),
    ("one vav or yod, or two", ("ספריה", "ספרייה")),
    ("accents and vowel points", ("Śimḥah", "Simchah")),
    ("a hyphen", ("ha-Leṿi", "Halevi")),
)


def _quoted(words):
    return ", ".join(f"“{word}”" for word in words)


class OnForm(forms.ModelForm):
    """The box in a row of the list, which says whose it is: the heading
    of its column is not read out with it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["is_on"].widget.attrs["aria-label"] = (
            f"On: {self.instance}"
        )


class OnOffFilter(admin.SimpleListFilter):
    title = "on or off"
    parameter_name = "on"

    def lookups(self, request, model_admin):
        return [("yes", "On"), ("no", "Off")]

    def queryset(self, request, queryset):
        if self.value() in ("yes", "no"):
            return queryset.filter(is_on=self.value() == "yes")
        return queryset


@admin.register(SpellingGroup)
class SpellingGroupAdmin(admin.ModelAdmin):
    """The list of other spellings, kept by whoever runs the catalog.

    A search reads the groups from the database each time, so nothing
    here has to be reindexed.
    """

    form = SpellingGroupForm
    list_display: ClassVar[list[str]] = ["group", "kind", "is_on", "note"]
    list_editable: ClassVar[list[str]] = ["is_on"]
    list_filter: ClassVar[list] = ["kind", OnOffFilter]
    list_per_page = 200
    search_fields: ClassVar[list[str]] = ["spellings"]
    search_help_text = (
        "Finds a group by any spelling in it. A search of the catalog for "
        "one spelling in a group finds them all."
    )
    actions: ClassVar[list[str]] = ["turn_on", "turn_off"]
    fieldsets = (
        (
            None,
            {
                "description": (
                    "A search for any of these finds all of them. A change "
                    "holds from the next search on."
                ),
                "fields": ("spellings", "kind", "is_on", "note"),
            },
        ),
        (
            "Already joined",
            {
                "description": format_html(
                    "<p>The search joins these by itself, in words of four "
                    "letters or more. They need no line.</p>"
                    '<ul class="already-joined">{}</ul>'
                    "<p>These do need one: other vowels (Moshe, Moyshe), s "
                    "and t (Shabbos, Shabbat), and h for ch at the end of a "
                    "word (Noah, Noach).</p>",
                    format_html_join(
                        "",
                        "<li><b>{}:</b> {}</li>",
                        (
                            (what, ", ".join(spellings))
                            for what, spellings in ALREADY_JOINED
                        ),
                    ),
                ),
                "fields": (),
            },
        ),
    )

    class Media:
        # The "Already joined" list's columns. A style attribute would do
        # it in the markup, and the Content-Security-Policy refuses one.
        css: ClassVar[dict[str, list[str]]] = {
            "all": ["css/spelling-groups-admin.css"]
        }

    @admin.display(ordering="spellings", description="Spellings")
    def group(self, obj):
        return format_html_join(", ", "{}", ((bdi(x),) for x in obj.lines))

    def changelist_view(self, request, extra_context=None):
        context = {"title": "Other spellings", **(extra_context or {})}
        return super().changelist_view(request, context)

    def get_changelist_form(self, request, **kwargs):
        return super().get_changelist_form(request, form=OnForm, **kwargs)

    def get_search_results(self, request, queryset, search_term):
        """The groups with a spelling that has the words typed in it, or
        that the search joins to them."""
        wanted = letters.spellings(search_term)
        if not wanted:
            return queryset, False
        place = sounds.place(search_term)
        found = [
            group.pk
            for group in queryset
            if any(
                (place and sounds.place(line) == place)
                or any(
                    each in reading
                    for each in wanted
                    for reading in letters.spellings(line)
                )
                for line in group.lines
            )
        ]
        return queryset.filter(pk__in=found), False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "spellings" in form.changed_data:
            self._say_what_adds_nothing(request, obj)
            self._say_what_is_in_another_group(request, obj)

    def _say_what_adds_nothing(self, request, obj):
        first = {}
        for line in obj.lines:
            joined_to = first.setdefault(sounds.place(line), line)
            if joined_to != line:
                self.message_user(
                    request,
                    f"“{line}” adds nothing: the search already joins it to "
                    f"“{joined_to}”. You can take it out.",
                    messages.WARNING,
                )

    def _say_what_is_in_another_group(self, request, obj):
        here = {sounds.place(line): line for line in obj.lines}
        for group in SpellingGroup.objects.exclude(pk=obj.pk):
            there = {sounds.place(line) for line in group.lines}
            both = [line for place, line in here.items() if place in there]
            if both:
                are = "is" if len(both) == 1 else "are"
                also = (
                    ". A search finds both groups."
                    if group.is_on
                    else ", which is off."
                )
                self.message_user(
                    request,
                    f"{_quoted(both)} {are} also in the group {group}{also}",
                    messages.WARNING,
                )

    def _turn(self, request, queryset, is_on):
        count = queryset.update(is_on=is_on)
        groups = "group" if count == 1 else "groups"
        self.message_user(
            request, f"Turned {'on' if is_on else 'off'} {count} {groups}."
        )

    @admin.action(description="Turn on", permissions=["change"])
    def turn_on(self, request, queryset):
        self._turn(request, queryset, True)

    @admin.action(description="Turn off", permissions=["change"])
    def turn_off(self, request, queryset):
        self._turn(request, queryset, False)
