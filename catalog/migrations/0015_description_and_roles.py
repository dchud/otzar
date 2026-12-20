"""Store the edition, description, summary, notes and roles of a record.

The import kept these in a record's source MARC and nowhere else. They
become fields, filled for the records already here by the importer's own
reading of that MARC. The link between a record and a person becomes a
model so that it can hold what the person did.

A name the catalog lists only for owning a library's copy was filed
among the authors. It is taken off the record, and out of the catalog if
no other record names it.

The search index gains the publication statement. Rebuild it afterwards
with ``manage.py reindex``.
"""

import unicodedata

import django.db.models.deletion
from django.db import migrations, models

import catalog.fields

TEXT_FIELDS = (
    "publication_statement",
    "edition",
    "physical_description",
    "summary",
    "catalog_notes",
)


def copy_links(apps, schema_editor):
    Record = apps.get_model("catalog", "Record")
    Contribution = apps.get_model("catalog", "Contribution")
    links = Record.authors.through.objects.order_by("pk")
    Contribution.objects.bulk_create(
        [
            Contribution(record_id=link.record_id, author_id=link.author_id)
            for link in links.iterator()
        ],
        batch_size=500,
    )


def names_with_roles(marc, tag):
    """Each name in the fields with *tag*, as $a alone, and its roles."""
    from catalog.relators import read_roles
    from sources.marc import strip_control_characters

    names = {}
    for field in marc.get_fields(tag):
        name = strip_control_characters(
            next(iter(field.get_subfields("a")), None)
        )
        if name:
            names[name] = [
                *names.get(name, []),
                *read_roles(
                    field.get_subfields("e"), field.get_subfields("4")
                ),
            ]
    return list(names.items())


def names_of(author):
    return {author.name, author.name_romanized, *author.variant_names} - {""}


def read_source_marc(apps, schema_editor):
    Record = apps.get_model("catalog", "Record")
    Contribution = apps.get_model("catalog", "Contribution")
    Author = apps.get_model("catalog", "Author")
    records = Record.objects.exclude(source_marc__isnull=True)
    if not records.exists():
        return

    from catalog.relators import OWNERS
    from catalog.utils import description_text, strip_marc_punctuation
    from sources.marc import parse_record, record_from_marcjson

    def stored(name):
        return unicodedata.normalize("NFC", strip_marc_punctuation(name))

    filled, with_roles, owners = [], [], []
    for record in records.prefetch_related("contributions__author").iterator(
        chunk_size=500
    ):
        if not isinstance(record.source_marc, dict):
            continue
        marc = record_from_marcjson(record.source_marc)
        values = description_text(parse_record(marc))
        for field in TEXT_FIELDS:
            setattr(record, field, values[field])
        filled.append(record)

        main, added = (
            [(stored(name), roles) for name, roles in names]
            for names in (
                names_with_roles(marc, "100"),
                names_with_roles(marc, "700"),
            )
        )
        for link in record.contributions.all():
            known = names_of(link.author)
            roles = [
                role
                for name, given in main + added
                if name in known
                for role in given
            ]
            if not roles:
                continue
            link.roles = [
                role for role in dict.fromkeys(roles) if role not in OWNERS
            ]
            if link.roles:
                with_roles.append(link)
            elif not any(name in known for name, _ in main):
                owners.append(link)

    Record.objects.bulk_update(filled, TEXT_FIELDS, batch_size=200)
    Contribution.objects.bulk_update(with_roles, ["roles"], batch_size=500)
    Contribution.objects.filter(pk__in=[link.pk for link in owners]).delete()
    Author.objects.filter(
        pk__in=[link.author_id for link in owners], contributions=None
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0014_title_by_script"),
    ]

    operations = [
        migrations.AddField(
            model_name="record",
            name="publication_statement",
            field=catalog.fields.NFCTextField(
                blank=True,
                default="",
                help_text="Place, publisher and date as printed, when the fields above romanize them.",
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="record",
            name="edition",
            field=catalog.fields.NFCTextField(
                blank=True,
                default="",
                help_text="The edition, as the item states it.",
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="record",
            name="physical_description",
            field=catalog.fields.NFCTextField(
                blank=True,
                default="",
                help_text='Extent, illustrations and size: "xv, 323 pages ; 24 cm".',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="record",
            name="summary",
            field=catalog.fields.NFCTextField(
                blank=True,
                default="",
                help_text="What the book is about, in a paragraph or so.",
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="record",
            name="catalog_notes",
            field=catalog.fields.NFCTextField(
                blank=True,
                default="",
                help_text="Notes about the edition, one per line: a bibliography, the languages of the text, an earlier title.",
            ),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="record",
            name="notes",
            field=catalog.fields.NFCTextField(
                blank=True, help_text="Your own notes about this copy."
            ),
        ),
        migrations.CreateModel(
            name="Contribution",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("roles", models.JSONField(blank=True, default=list)),
                (
                    "author",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="contributions",
                        to="catalog.author",
                    ),
                ),
                (
                    "record",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="contributions",
                        to="catalog.record",
                    ),
                ),
            ],
            options={"ordering": ["pk"]},
        ),
        migrations.AddConstraint(
            model_name="contribution",
            constraint=models.UniqueConstraint(
                fields=("record", "author"), name="one_contribution_each"
            ),
        ),
        migrations.RunPython(copy_links, migrations.RunPython.noop),
        migrations.RemoveField(model_name="record", name="authors"),
        migrations.AddField(
            model_name="record",
            name="authors",
            field=models.ManyToManyField(
                blank=True,
                related_name="records",
                through="catalog.Contribution",
                to="catalog.author",
            ),
        ),
        migrations.RunPython(read_source_marc, migrations.RunPython.noop),
    ]
