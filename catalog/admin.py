from collections.abc import Callable
from typing import ClassVar

from django import forms
from django.contrib import admin
from django.db.models import Count

from catalog.forms import (
    RolesField,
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
    Subject,
    TitlePageImage,
)
from catalog.search import reindex_records


def delete_orphans(modeladmin, request, queryset):
    """Delete selected items that have no linked records.

    Nothing here touches the search index: an orphan is an object no
    record links to, so no record's indexed text changes.
    """
    deleted = 0
    for obj in queryset:
        if obj.records.count() == 0:
            obj.delete()
            deleted += 1
    modeladmin.message_user(request, f"Deleted {deleted} orphaned item(s).")


delete_orphans.short_description = (
    "Delete selected items with no linked records"
)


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
            .exclude(language="")
            .values_list("language", flat=True)
            .distinct()
        )
        return sorted(
            ((code, language_name(code)) for code in codes),
            key=lambda pair: pair[1].lower(),
        )

    def queryset(self, request, queryset):
        value = self.value()
        return queryset.filter(language=value) if value else queryset


class IndexedAdmin(admin.ModelAdmin):
    """Admin for a model the search index reads text from.

    The index denormalizes a record's own text together with the names
    of the authors, subjects and publishers it links to, so a write
    through the admin has to reindex every record that draws on the
    object saved or deleted -- otherwise a record edited here keeps its
    old text in search, a deleted one keeps an orphaned entry, and a
    renamed author leaves every one of their records stale.

    The default covers the models a record links to. `Record` itself
    overrides it. Models the index holds no text from, such as
    `Location` and `Series`, do not need this at all.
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
class SeriesAdmin(admin.ModelAdmin):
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
    list_filter: ClassVar[list[str]] = ["kind", "kind_source"]
    search_fields: ClassVar[list[str]] = ["title", "title_romanized"]
    readonly_fields: ClassVar[list[str]] = ["kind_source"]
    inlines: ClassVar[list[type[admin.TabularInline]]] = [SeriesVolumeInline]

    def save_model(self, request, obj, form, change):
        if "kind" in form.changed_data:
            obj.kind_source = Series.SOURCE_ASSERTED
        super().save_model(request, obj, form, change)


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display: ClassVar[list[str]] = ["label", "record_count"]
    search_fields: ClassVar[list[str]] = ["label"]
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
