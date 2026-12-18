"""The year a record sorts and files by: read from MARC 008 Date 1, with
how much of it is known, while the date as printed is kept for display.
"""

import importlib
from unittest.mock import patch

import mrrc
import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.test import Client, RequestFactory

from catalog import results
from catalog.models import Record
from catalog.search import ensure_fts_table, index_record
from sources.marc import (
    CENTURY,
    DECADE,
    YEAR,
    coded_year,
    parse_record,
    stored_control_field,
)


def _f008(date_1, type_of_date="s"):
    return f"160524{type_of_date}{date_1}    is            000 0 heb d"


def _marc(f008, date=None, tag="264"):
    """MARC-in-JSON with an 008 and, if given, a 260/264 $c."""
    fields = [{"001": "1"}]
    if f008 is not None:
        fields.append({"008": f008})
    if date is not None:
        fields.append(
            {tag: {"ind1": " ", "ind2": "1", "subfields": [{"c": date}]}}
        )
    return {"leader": "00000nam a2200000 i 4500", "fields": fields}


class TestCodedYear:
    @pytest.mark.parametrize(
        ("date_1", "expected"),
        [
            ("2015", (2015, YEAR)),
            ("195u", (1950, DECADE)),
            ("19uu", (1900, CENTURY)),
            ("0950", (950, YEAR)),
            ("095u", (950, DECADE)),
            ("09uu", (900, CENTURY)),
        ],
    )
    def test_reads_the_four_positions(self, date_1, expected):
        assert coded_year(_f008(date_1)) == expected

    def test_a_year_and_a_decade_with_the_same_digits_stay_apart(self):
        """195u is the 1950s; 0195 is the year 195."""
        assert coded_year(_f008("195u")) == (1950, DECADE)
        assert coded_year(_f008("0195")) == (195, YEAR)

    @pytest.mark.parametrize(
        "date_1", ["uuuu", "1uuu", "    ", "||||", "[201", "19-?"]
    )
    def test_anything_else_gives_no_year(self, date_1):
        assert coded_year(_f008(date_1)) == (None, YEAR)

    def test_a_bc_date_leaves_date_1_blank_and_gives_no_year(self):
        assert coded_year(_f008("    ", type_of_date="b")) == (None, YEAR)

    @pytest.mark.parametrize("f008", [None, "", "160524s20"])
    def test_a_missing_or_short_008_gives_no_year(self, f008):
        assert coded_year(f008) == (None, YEAR)

    def test_no_range_limits_the_year(self):
        assert coded_year(_f008("2999")) == (2999, YEAR)
        assert coded_year(_f008("0001")) == (1, YEAR)


class TestStoredControlField:
    def test_reads_a_control_field_from_stored_marc(self):
        assert stored_control_field(_marc("abc"), "008") == "abc"

    def test_missing_record_or_field(self):
        assert stored_control_field(None, "008") is None
        assert stored_control_field(_marc(None), "008") is None


def _mrrc_record(f008, c=None):
    date = (
        '  <datafield tag="264" ind1=" " ind2="1">\n'
        f'    <subfield code="c">{c}</subfield>\n  </datafield>\n'
        if c
        else ""
    )
    xml = (
        '<record xmlns="http://www.loc.gov/MARC21/slim">\n'
        "  <leader>00000nam a2200000 i 4500</leader>\n"
        f'  <controlfield tag="008">{f008}</controlfield>\n'
        '  <datafield tag="245" ind1="1" ind2="0">\n'
        '    <subfield code="a">A volume</subfield>\n'
        "  </datafield>\n" + date + "</record>"
    )
    return mrrc.xml_to_record(xml)


class TestPrintedDate:
    def test_the_date_is_260_or_264_c_as_printed(self):
        parsed = parse_record(_mrrc_record(_f008("2015"), "776=2015."))
        assert parsed["date"] == "776=2015."

    def test_with_no_c_there_is_no_printed_date(self):
        """Date 1 is not a printed date: ``uuuu`` would show as one."""
        parsed = parse_record(_mrrc_record(_f008("uuuu", "n")))
        assert parsed["date"] is None


class TestYearDisplay:
    @pytest.mark.parametrize(
        ("year", "precision", "label"),
        [
            (1950, YEAR, "1950"),
            (1950, DECADE, "1950s"),
            (1900, CENTURY, "20th century"),
            (950, YEAR, "950"),
            (950, DECADE, "950s"),
            (900, CENTURY, "10th century"),
            (1000, CENTURY, "11th century"),
            (2000, CENTURY, "21st century"),
            (1100, CENTURY, "12th century"),
            (100, CENTURY, "2nd century"),
            (200, CENTURY, "3rd century"),
        ],
    )
    def test_lists_show_how_much_is_known(self, year, precision, label):
        record = Record(
            date_of_publication=year, date_of_publication_precision=precision
        )
        assert record.year_display == label

    def test_no_year_shows_nothing(self):
        assert Record().year_display == ""

    def test_a_record_shows_the_date_as_printed(self):
        record = Record(
            date_of_publication=2015,
            date_of_publication_display="תשע״ו 2015",
        )
        assert record.get_date_display() == "תשע״ו 2015"

    def test_without_a_printed_date_a_record_shows_the_year(self):
        record = Record(
            date_of_publication=1950,
            date_of_publication_precision=DECADE,
        )
        assert record.get_date_display() == "1950s"


@pytest.mark.django_db
class TestSavedSpan:
    @pytest.mark.parametrize(
        ("year", "precision", "stored"),
        [
            (1957, DECADE, 1950),
            (1957, CENTURY, 1900),
            (957, DECADE, 950),
            (1957, YEAR, 1957),
        ],
    )
    def test_a_span_is_stored_as_its_first_year(self, year, precision, stored):
        record = Record.objects.create(
            title="t",
            date_of_publication=year,
            date_of_publication_precision=precision,
        )
        record.refresh_from_db()
        assert record.date_of_publication == stored


@pytest.fixture
def cataloger(db):
    user = User.objects.create_user(username="cataloger", password="x")
    client = Client()
    client.force_login(user)
    return client


def _candidate(f008, date):
    return {
        "title": "Tse tame",
        "date": date,
        "language": "heb",
        "source_catalog": "LC",
        "source_marc": _marc(f008, date),
    }


@pytest.mark.django_db
class TestImportedYear:
    @pytest.mark.parametrize(
        ("date_1", "printed", "year", "precision"),
        [
            # A short Hebrew year then the Gregorian: digits ran together
            # into 7762.
            ("2015", "776=2015.", 2015, YEAR),
            # A Hebrew-calendar year in digits beside the Gregorian.
            ("1900", "5660, 1900", 1900, YEAR),
            # A date in Hebrew letters has no digits at all.
            ("1964", 'תשכ"ד', 1964, YEAR),
            # An uncertain decade became a three-digit year.
            ("195u", "[195-]", 1950, DECADE),
            ("19uu", "[19--?]", 1900, CENTURY),
            ("0950", "[950]", 950, YEAR),
        ],
    )
    @patch("ingest.views.fetch_cover", return_value=None)
    def test_the_year_comes_from_date_1(
        self, _cover, cataloger, date_1, printed, year, precision
    ):
        session = cataloger.session
        session["candidate"] = _candidate(_f008(date_1), printed)
        session.save()
        cataloger.post("/ingest/confirm/")

        record = Record.objects.get()
        assert record.date_of_publication == year
        assert record.date_of_publication_precision == precision

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_the_printed_date_is_kept_as_printed(self, _cover, cataloger):
        session = cataloger.session
        session["candidate"] = _candidate(_f008("2015"), "776=2015.")
        session.save()
        cataloger.post("/ingest/confirm/")

        assert Record.objects.get().date_of_publication_display == "776=2015"

    @patch("ingest.views.fetch_cover", return_value=None)
    def test_no_usable_date_1_gives_no_year(self, _cover, cataloger):
        session = cataloger.session
        session["candidate"] = _candidate(_f008("uuuu", "n"), None)
        session.save()
        cataloger.post("/ingest/confirm/")

        record = Record.objects.get()
        assert record.date_of_publication is None
        assert record.date_of_publication_display == ""

    def test_manual_entry_starts_from_the_candidates_year(self, cataloger):
        session = cataloger.session
        session["candidate"] = _candidate(_f008("195u"), "[195-]")
        session.save()

        form = cataloger.get("/ingest/new/").context["form"]
        assert form.initial["date_of_publication"] == 1950
        assert form.initial["date_of_publication_precision"] == DECADE
        assert form.initial["date_of_publication_display"] == "[195-]"

    def test_a_cataloger_can_say_only_the_decade_is_known(self, cataloger):
        cataloger.post(
            "/ingest/new/",
            {
                "title": "Bukh",
                "date_of_publication": "1957",
                "date_of_publication_precision": DECADE,
                "date_of_publication_display": "[195-?]",
            },
        )
        record = Record.objects.get()
        assert record.date_of_publication == 1950
        assert record.year_display == "1950s"
        assert record.get_date_display() == "[195-?]"

    def test_a_form_without_the_select_means_the_year(self, cataloger):
        cataloger.post(
            "/ingest/new/", {"title": "Bukh", "date_of_publication": "1957"}
        )
        record = Record.objects.get()
        assert record.date_of_publication_precision == YEAR
        assert record.year_display == "1957"


def _selection(**params):
    return results.Selection.from_request(RequestFactory().get("/", params))


@pytest.fixture
def dated(db):
    ensure_fts_table()
    made = {}
    for key, year, precision in [
        ("exact", 1953, YEAR),
        ("decade", 1950, DECADE),
        ("century", 1900, CENTURY),
        ("early", 950, YEAR),
    ]:
        made[key] = Record.objects.create(
            title=key,
            date_of_publication=year,
            date_of_publication_precision=precision,
        )
        index_record(made[key])
    return made


class TestDecades:
    def test_a_record_known_to_the_decade_files_under_it(self, dated):
        found = results.find(_selection(decade="1950"))
        assert sorted(row.record.title for row in found.rows) == [
            "decade",
            "exact",
        ]

    def test_a_record_known_only_to_the_century_is_in_no_decade(self, dated):
        assert results.decade_counts(Record.objects.all()) == [
            (1950, 2),
            (950, 1),
        ]
        found = results.find(_selection(decade="1900"))
        assert found.count == 0

    def test_it_still_sorts_by_its_first_year(self, dated):
        found = results.find(_selection(sort="year-asc"))
        assert [row.record.title for row in found.rows] == [
            "early",
            "century",
            "decade",
            "exact",
        ]

    def test_the_decades_list_runs_oldest_first_by_number(self, client, dated):
        page = client.get("/browse/dates/")
        assert list(page.context["page_obj"]) == [(950, 1), (1950, 2)]

    def test_each_decade_links_to_the_catalog_filtered_to_it(
        self, client, dated
    ):
        html = client.get("/browse/dates/").content.decode()
        assert 'href="/?decade=950"' in html
        assert ">950s</a>" in html


_migration = importlib.import_module(
    "catalog.migrations.0013_record_date_precision"
)


@pytest.mark.django_db
class TestReadingStoredYearsAgain:
    def _imported(self, f008, printed, year, display=""):
        return Record.objects.create(
            title="t",
            date_of_publication=year,
            date_of_publication_display=display,
            source_marc=_marc(f008, printed),
        )

    def test_a_year_the_old_reading_gave_is_read_from_date_1(self):
        record = self._imported(_f008("2015"), "776=2015.", 7762)
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication == 2015
        assert record.date_of_publication_display == "776=2015"

    def test_a_decade_is_read_with_its_precision(self):
        record = self._imported(_f008("195u"), "[195-]", 195)
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication == 1950
        assert record.date_of_publication_precision == DECADE

    def test_a_date_with_no_digits_had_only_its_display(self):
        record = self._imported(_f008("1964"), 'תשכ"ד', None, 'תשכ"ד')
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication == 1964
        assert record.date_of_publication_display == 'תשכ"ד'

    def test_raw_date_1_no_longer_stands_in_for_a_printed_date(self):
        record = self._imported(_f008("uuuu", "n"), None, None, "uuuu")
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication is None
        assert record.date_of_publication_display == ""

    def test_a_year_a_cataloger_changed_is_left_alone(self):
        record = self._imported(_f008("2015"), "776=2015.", 2016)
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication == 2016
        assert record.date_of_publication_display == ""

    def test_a_record_entered_by_hand_is_left_alone(self):
        record = Record.objects.create(title="t", date_of_publication=1957)
        _migration.read_years_from_008(apps, None)

        record.refresh_from_db()
        assert record.date_of_publication == 1957
