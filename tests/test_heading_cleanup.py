"""Taking out of records already in the catalog what names nothing, as
the parser leaves it out of a record it reads from MARC."""

import re
from io import StringIO

import pytest
from django.core.management import call_command

from catalog.models import (
    Publisher,
    Record,
    Series,
    SeriesVolume,
    Subject,
)
from catalog.search import ensure_fts_table, index_record, search_records
from sources.marc import record_to_marcjson
from tests.candidates import marc_record

# A record whose MARC gives no place, no publisher, a number for a
# series, a period for a subject and no language code in 008, stored with
# each of them kept as though it named something. Its 041 codes the
# language.
MARC = record_to_marcjson(
    marc_record(
        ("008", "840120s1950    xx            000 0 |||  "),
        ("041", "$ager"),
        ("245", "$aSefer"),
        ("260", "$a[S.l.] :$b[s.n.] ;$bMagnes,$c1950."),
        ("490 0", "$a#$v296"),
        ("830 0", "$aJudaica."),
        ("650 7", "$aJüdisches Recht$2gnd"),
        ("650 7", "$a:z Geschichte$2gnd"),
    )
)


def run(*args):
    out = StringIO()
    call_command("clean_headings_naming_nothing", *args, stdout=out)
    return out.getvalue()


def _stored(source_marc=MARC, title="Sefer"):
    """A record holding what its MARC names nothing with."""
    record = Record.objects.create(
        title=title,
        place_of_publication="[S.l.]",
        language="|||",
        source_marc=source_marc,
    )
    record.publishers.add(
        Publisher.objects.get_or_create(name="[s.n.]", place="[S.l.]")[0],
        Publisher.objects.get_or_create(name="Magnes", place="[S.l.]")[0],
    )
    record.subjects.add(
        Subject.objects.get_or_create(heading="Jüdisches Recht")[0],
        Subject.objects.get_or_create(heading=":z Geschichte")[0],
    )
    number = Series.objects.get_or_create(title="#")[0]
    record.series.add(number, Series.objects.get_or_create(title="Judaica")[0])
    SeriesVolume.objects.create(
        series=number, record=record, volume_number="296"
    )
    return record


def _left(output):
    """The headings the report says are left with no records."""
    if "no record under them" not in output:
        return ""
    start = output.index("no record under them")
    return output[start : output.index("--- Summary ---")]


def _names(record, relation, column):
    return sorted(getattr(record, relation).values_list(column, flat=True))


@pytest.fixture
def record(db):
    return _stored()


@pytest.mark.django_db
class TestReport:
    def test_says_what_it_would_change(self, record):
        output = run()
        assert "REPORT ONLY" in output
        for line in (
            "place of publication: '[S.l.]' -> ''",
            "language: '|||' -> 'ger'",
            "publication statement: '' -> '[S.l.] : [s.n.] : Magnes, 1950'",
            "publisher '[s.n.]': taken off",
            "series '#': taken off",
            "subject ':z Geschichte': taken off",
        ):
            assert f"Record {record.record_id} {line}" in output
        magnes = Publisher.objects.get(name="Magnes")
        assert f"Publisher pk={magnes.pk} place: '[S.l.]' -> ''" in output
        assert "Re-run with --apply" in output

    def test_changes_nothing(self, record):
        run()
        record.refresh_from_db()
        assert record.place_of_publication == "[S.l.]"
        assert record.language == "|||"
        assert _names(record, "publishers", "name") == ["Magnes", "[s.n.]"]
        assert Publisher.objects.get(name="Magnes").place == "[S.l.]"
        assert SeriesVolume.objects.exists()


@pytest.mark.django_db(transaction=True)
class TestApply:
    def test_takes_out_what_names_nothing(self, record):
        run("--apply")
        record.refresh_from_db()
        assert record.place_of_publication == ""
        assert record.publication_statement == (
            "[S.l.] : [s.n.] : Magnes, 1950"
        )
        assert _names(record, "publishers", "name") == ["Magnes"]
        assert _names(record, "series", "title") == ["Judaica"]
        assert _names(record, "subjects", "heading") == ["Jüdisches Recht"]
        assert not SeriesVolume.objects.exists()

    def test_reads_the_language_again(self, record):
        run("--apply")
        record.refresh_from_db()
        assert record.language == "ger"

    def test_a_language_the_marc_does_not_give_is_none(self, db):
        fields = [
            field for field in MARC["fields"] if next(iter(field)) != "041"
        ]
        record = _stored({**MARC, "fields": fields})
        run("--apply")
        record.refresh_from_db()
        assert record.language == ""

    def test_a_publishers_place_that_names_nothing_is_cleared(self, record):
        run("--apply")
        assert Publisher.objects.get(name="Magnes").place == ""

    def test_a_statement_already_there_is_kept(self, record):
        record.publication_statement = "Jerusalem : Magnes, 1950"
        record.save()
        run("--apply")
        record.refresh_from_db()
        assert record.publication_statement == "Jerusalem : Magnes, 1950"

    def test_the_search_index_follows(self, record):
        ensure_fts_table()
        index_record(record)
        assert list(search_records("Geschichte")) == [record]
        run("--apply")
        assert list(search_records("Geschichte")) == []
        assert list(search_records("Recht")) == [record]

    def test_twice_is_once(self, record):
        run("--apply")
        output = run()
        assert "Records changed:" in output
        assert "Re-run with --apply" not in output

    def test_headings_left_with_no_records_are_named_and_kept(self, record):
        left = _left(run("--apply"))
        for heading in ("Publisher pk=", "'[s.n.]'", "'#'", "':z Geschichte'"):
            assert heading in left
        assert "Magnes" not in left
        assert Publisher.objects.filter(name="[s.n.]").exists()
        assert Series.objects.filter(title="#").exists()
        assert Subject.objects.filter(heading=":z Geschichte").exists()

    def test_one_still_on_another_record_is_not_left(self, record, db):
        other = Record.objects.create(title="By hand")
        other.publishers.add(Publisher.objects.get(name="[s.n.]"))
        left = _left(run("--apply"))
        assert "'#'" in left
        assert "'[s.n.]'" not in left


@pytest.mark.django_db
class TestWhatIsLeftAlone:
    def test_a_record_with_no_marc(self, db):
        record = _stored(source_marc=None)
        output = run("--apply")
        record.refresh_from_db()
        assert record.place_of_publication == "[S.l.]"
        assert record.language == "|||"
        assert _names(record, "publishers", "name") == ["Magnes", "[s.n.]"]
        assert Publisher.objects.get(name="Magnes").place == "[S.l.]"
        assert re.search(r"Records without MARC, left alone: +1\n", output)

    @pytest.mark.parametrize(
        ("relation", "model", "column", "value"),
        [
            ("publishers", Publisher, "name", "S.N. Adler"),
            ("series", Series, "title", "1650-1850"),
            ("subjects", Subject, "heading", "Geschichte"),
        ],
    )
    def test_a_heading_the_parser_keeps(
        self, db, relation, model, column, value
    ):
        record = Record.objects.create(title="Sefer", source_marc=MARC)
        getattr(record, relation).add(model.objects.create(**{column: value}))
        run("--apply")
        assert _names(record, relation, column) == [value]

    def test_a_place_and_a_language_the_parser_keeps(self, db):
        record = Record.objects.create(
            title="Sefer",
            place_of_publication="Haifa",
            language="heb",
            source_marc=MARC,
        )
        run("--apply")
        record.refresh_from_db()
        assert (record.place_of_publication, record.language) == (
            "Haifa",
            "heb",
        )
