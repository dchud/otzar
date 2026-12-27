"""Tests for the search cascade engine and ISBN lookup.

All tests mock network calls -- no live server requests.
"""

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sources import catalogs
from sources.cascade import (
    NOT_ASKED_FOR,
    CascadeResult,
    _format_query,
    isbn_lookup,
    run_cascade,
    search_catalog,
    title_search,
)
from sources.normalize import normalize_publisher
from sources.openlibrary import OpenLibraryResult
from sources.sru import SRUClient, SRUResult

# --- Helpers ---

CATALOGS = {catalog.code: catalog for catalog in catalogs.CATALOGS}
NLI_STEPS = CATALOGS["NLI"].title_steps

K10PLUS_ANSWER = (
    Path(__file__).parent / "fixtures" / "sru" / "new_ideas_k10plus.xml"
).read_text()

# Minimal valid SRU+MARCXML response with one record.
_SRU_XML_ONE_RECORD = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>1</numberOfRecords>
  <records>
    <record>
      <recordData>
        <record xmlns="http://www.loc.gov/MARC21/slim">
          <leader>00000nam a2200000 a 4500</leader>
          <controlfield tag="001">test001</controlfield>
          <controlfield tag="008">200101s2020    is            000 0 heb d</controlfield>
          <datafield tag="245" ind1="1" ind2="0">
            <subfield code="a">Test Title</subfield>
          </datafield>
        </record>
      </recordData>
    </record>
  </records>
</searchRetrieveResponse>"""

_SRU_XML_EMPTY = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>0</numberOfRecords>
  <records/>
</searchRetrieveResponse>"""


def _make_client(**kwargs) -> SRUClient:
    defaults = {
        "base_url": "https://example.com/sru",
        "request_delay": 0,
    }
    defaults.update(kwargs)
    return SRUClient(**defaults)


# --- Cascade step skipping ---


class TestCascadeSkipping:
    """Steps are skipped when required metadata fields are missing."""

    def test_skip_step_missing_place(self):
        """A step requiring {place} is skipped when place is absent."""
        metadata = {"title": "Talmud", "date": "1900"}
        # The first NLI step needs title+publisher+date.
        query = _format_query(NLI_STEPS[0][1], metadata)
        assert query is None

    def test_skip_step_missing_date(self):
        metadata = {"title": "Talmud", "place": "Jerusalem"}
        query = _format_query(NLI_STEPS[0][1], metadata)
        assert query is None

    def test_skip_step_empty_value(self):
        """Empty string values are treated as missing."""
        metadata = {"title": "Talmud", "place": "", "date": "1900"}
        query = _format_query(NLI_STEPS[0][1], metadata)
        assert query is None

    def test_every_value_is_quoted(self):
        query = _format_query(
            NLI_STEPS[0][1],
            {"title": 'שו"ת?', "publisher": "Am Oved", "date": "757 1997"},
        )
        assert query == (
            'alma.title="שו ת" AND '
            'alma.publisher all "Am Oved" AND '
            'alma.main_pub_date="1997"'
        )

    def test_a_date_with_no_year_in_it_is_sent_as_it_is(self):
        query = _format_query("dc.date={date}", {"date": "[18--?]"})
        assert query == 'dc.date="[18-- ]"'

    @pytest.mark.parametrize(
        "date, asked_for", [("1135?", '"1135"'), ("[985]", '"985"')]
    )
    def test_an_early_year_is_asked_for_as_a_year(self, date, asked_for):
        query = _format_query("dc.date={date}", {"date": date})
        assert query == f"dc.date={asked_for}"

    def test_a_hebrew_year_in_digits_is_not_asked_for(self):
        query = _format_query("dc.date={date}", {"date": "744 [1984]"})
        assert query == 'dc.date="1984"'

    def test_the_publisher_is_asked_for_before_the_place(self):
        steps = [step for step, _ in NLI_STEPS]
        assert steps.index("title+publisher") < steps.index("title+place")

    def test_skip_step_with_nothing_but_punctuation(self):
        assert _format_query("alma.title={title}", {"title": '"?"'}) is None

    def test_format_succeeds_with_all_fields(self):
        metadata = {"title": "Talmud", "place": "Jerusalem", "date": "1900"}
        query = _format_query(dict(NLI_STEPS)["title+place+date"], metadata)
        assert query is not None
        assert "Talmud" in query
        assert "Jerusalem" in query
        assert "1900" in query


# --- Cascade stops at first successful step ---


class TestCascadeStopsAtFirstHit:
    def test_stops_at_first_match(self):
        """Cascade returns after the first step that yields records."""
        client = _make_client()

        # First call: empty result. Second call: one record.
        client.search = MagicMock(
            side_effect=[
                SRUResult(success=True, data=_SRU_XML_EMPTY),
                SRUResult(success=True, data=_SRU_XML_ONE_RECORD),
            ]
        )

        # Use a two-step cascade where both steps have the required field.
        cascade = [
            ("step_a", "alma.title={title}"),
            ("step_b", "alma.all_for_ui={title}"),
        ]
        metadata = {"title": "Talmud"}

        result = run_cascade(client, cascade, metadata)

        assert result.step == "step_b"
        assert result.total_hits == 1
        assert len(result.records) == 1
        assert result.records[0]["title"] == "Test Title"
        # Client should have been called exactly twice.
        assert client.search.call_count == 2

    def test_first_step_succeeds(self):
        """If the first step matches, later steps are never called."""
        client = _make_client()
        client.search = MagicMock(
            return_value=SRUResult(success=True, data=_SRU_XML_ONE_RECORD)
        )

        cascade = [
            ("step_a", "alma.title={title}"),
            ("step_b", "alma.all_for_ui={title}"),
        ]
        metadata = {"title": "Talmud"}

        result = run_cascade(client, cascade, metadata)

        assert result.step == "step_a"
        assert client.search.call_count == 1


# A record from the same answer with no 245, so no title.
_SRU_XML_ONE_WITHOUT_A_TITLE = _SRU_XML_ONE_RECORD.replace(
    "<numberOfRecords>1</numberOfRecords>",
    "<numberOfRecords>2</numberOfRecords>",
).replace(
    "    </record>\n  </records>",
    """    </record>
    <record>
      <recordData>
        <record xmlns="http://www.loc.gov/MARC21/slim">
          <leader>00000nam a2200000 a 4500</leader>
          <controlfield tag="001">test002</controlfield>
          <datafield tag="100" ind1="1" ind2=" ">
            <subfield code="a">Someone.</subfield>
          </datafield>
        </record>
      </recordData>
    </record>
  </records>""",
)


class TestARecordWithNoTitle:
    def test_is_left_out(self):
        client = _make_client()
        client.search = MagicMock(
            return_value=SRUResult(
                success=True, data=_SRU_XML_ONE_WITHOUT_A_TITLE
            )
        )

        result = run_cascade(client, [("step", "{title}")], {"title": "T"})

        assert [r["title"] for r in result.records] == ["Test Title"]

    def test_alone_is_no_record_found(self):
        """The next step is tried, as for an answer with no records."""
        without = _SRU_XML_ONE_WITHOUT_A_TITLE.replace(
            "<numberOfRecords>2</numberOfRecords>",
            "<numberOfRecords>1</numberOfRecords>",
        )
        start = without.index("    <record>\n      <recordData>")
        second = without.index("    <record>\n      <recordData>", start + 1)
        without = without[:start] + without[second:]
        client = _make_client()
        client.search = MagicMock(
            side_effect=[
                SRUResult(success=True, data=without),
                SRUResult(success=True, data=_SRU_XML_ONE_RECORD),
            ]
        )

        result = run_cascade(
            client,
            [("first", "{title}"), ("second", "{title}")],
            {"title": "T"},
        )

        assert result.step == "second"
        assert [r["title"] for r in result.records] == ["Test Title"]


# --- Cascade returns empty when nothing matches ---


class TestCascadeEmptyResult:
    def test_no_results(self):
        client = _make_client()
        client.search = MagicMock(
            return_value=SRUResult(success=True, data=_SRU_XML_EMPTY)
        )

        cascade = [("only_step", "alma.title={title}")]
        metadata = {"title": "Nonexistent"}

        result = run_cascade(client, cascade, metadata)

        assert result == CascadeResult()
        assert result.step == ""
        assert result.query_used == ""
        assert result.records == []
        assert result.total_hits == 0

    def test_all_steps_skipped(self):
        """If every step requires a missing field, result is empty."""
        client = _make_client()
        client.search = MagicMock()

        cascade = [
            (
                "needs_date",
                "alma.title={title} AND alma.main_pub_date={date}",
            )
        ]
        metadata = {"title": "Talmud"}  # no date

        result = run_cascade(client, cascade, metadata)

        assert result == CascadeResult()
        # Search should never have been called.
        client.search.assert_not_called()

    STEPS = (
        ("step_a", "alma.title={title}"),
        ("step_b", "alma.all_for_ui={title}"),
    )

    def test_a_refused_query_does_not_stop_the_cascade(self):
        client = _make_client()
        client.search = MagicMock(
            side_effect=[
                SRUResult(success=False, error="bad query", refused=True),
                SRUResult(success=True, data=_SRU_XML_ONE_RECORD),
            ]
        )
        result = run_cascade(client, self.STEPS, {"title": "Talmud"})
        assert result.step == "step_b"
        assert result.error == ""

    def test_a_refused_query_is_reported_when_nothing_is_found(self):
        client = _make_client()
        client.search = MagicMock(
            side_effect=[
                SRUResult(success=False, error="bad query", refused=True),
                SRUResult(success=True, data=_SRU_XML_EMPTY),
            ]
        )
        result = run_cascade(client, self.STEPS, {"title": "Talmud"})
        assert result == CascadeResult(error="bad query")

    @pytest.mark.parametrize(
        "failure",
        [
            [SRUResult(success=False, error="timed out")],
            RuntimeError("unexpected"),
        ],
    )
    def test_an_unreachable_catalog_is_asked_once(self, failure):
        client = _make_client()
        client.search = MagicMock(side_effect=failure)
        result = run_cascade(client, self.STEPS, {"title": "Talmud"})
        assert result.error
        assert result.unreachable
        assert result.records == []
        assert client.search.call_count == 1


# --- What the Library of Congress can read ---


class TestSearchLC:
    """Its server answers Hebrew script with unrelated books, and finds
    nothing for a letter with a diacritic."""

    def queries(self, **metadata):
        client = MagicMock()
        client.search.return_value = SRUResult(
            success=True, data=_SRU_XML_EMPTY
        )
        with patch("sources.cascade.client_for", return_value=client):
            search_catalog(CATALOGS["LC"], metadata)
        return [call.args[0] for call in client.search.call_args_list]

    def test_a_hebrew_title_is_looked_up_by_its_romanized_form(self):
        assert self.queries(
            title="הקשב! : אנתולוגיה",
            title_romanized="Haḳshev! : antologyah shel ʻOlam ha-Tsava",
            date="2005",
        ) == [
            (
                'dc.title="hakshev antologyah shel olam ha tsava" '
                'AND dc.date="2005"'
            ),
            'dc.title="hakshev antologyah shel olam ha tsava"',
        ]

    def test_a_hebrew_title_alone_is_not_sent(self):
        assert self.queries(title="הקשב", date="2005") == []

    def test_a_title_in_latin_letters_is_looked_up_as_it_is(self):
        assert self.queries(title="Das Tübinger Straßenbuch?") == [
            'dc.title="das tubinger strassenbuch"'
        ]


# --- ISBN lookup ---


@pytest.fixture
def clients(monkeypatch):
    """A stand-in for each catalog's client, by its code. Each has one
    record for every query."""
    clients = {code: MagicMock() for code in CATALOGS}
    for client in clients.values():
        client.search.return_value = SRUResult(
            success=True, data=_SRU_XML_ONE_RECORD
        )
    monkeypatch.setattr(
        "sources.cascade.client_for", lambda catalog: clients[catalog.code]
    )
    return clients


def _have_nothing(clients, *codes):
    for code in codes:
        clients[code].search.return_value = SRUResult(
            success=True, data=_SRU_XML_EMPTY
        )


class TestISBNLookup:
    FIRST = ("NLI", "LC", "DNB")
    LAST_RESORT = ("K10PLUS", "PENN", "UMN")

    def _asked(self, clients):
        """What each catalog that was asked was asked for."""
        return {
            code: [call.args[0] for call in client.search.call_args_list]
            for code, client in clients.items()
            if client.search.called
        }

    def test_each_is_asked_by_its_own_index(self, clients):
        found = isbn_lookup("9780123456786")

        assert tuple(found) == self.FIRST
        for answer in found.values():
            assert [r["title"] for r in answer.records] == ["Test Title"]
            assert answer.error == ""
        assert self._asked(clients) == {
            "NLI": ['alma.isbn="9780123456786"'],
            "LC": ['bath.isbn="9780123456786"'],
            "DNB": ['dnb.num="9780123456786"'],
        }

    def test_the_last_resort_is_asked_when_the_rest_have_nothing(
        self, clients
    ):
        _have_nothing(clients, *self.FIRST)
        found = isbn_lookup("9780123456786")

        assert tuple(found) == self.FIRST + self.LAST_RESORT
        assert (
            tuple(c for c, a in found.items() if a.records) == self.LAST_RESORT
        )
        asked = self._asked(clients)
        assert asked["K10PLUS"] == ['pica.isb="9780123456786"']
        assert asked["PENN"] == ['alma.isbn="9780123456786"']
        assert asked["UMN"] == ['alma.isbn="9780123456786"']

    def test_one_record_is_enough_to_leave_the_last_resort_alone(
        self, clients
    ):
        _have_nothing(clients, "NLI", "LC")
        assert tuple(isbn_lookup("9780123456786")) == self.FIRST

    def test_a_catalog_that_is_not_in_use_is_not_asked(
        self, clients, monkeypatch
    ):
        monkeypatch.setattr(
            catalogs, "CATALOGS", [CATALOGS["LC"], CATALOGS["UMN"]]
        )
        _have_nothing(clients, "LC")
        assert list(isbn_lookup("9780123456786")) == ["LC", "UMN"]
        assert list(title_search({"title": "Talmud"})) == ["LC"]

    def test_a_record_that_leaves_its_lengths_blank_is_read(self, clients):
        _have_nothing(clients, *self.FIRST, "PENN", "UMN")
        clients["K10PLUS"].search.return_value = SRUResult(
            success=True, data=K10PLUS_ANSWER
        )
        (record,) = isbn_lookup("9780452265332")["K10PLUS"].records
        assert record["title"] == (
            "New ideas from dead economists : an introduction to modern "
            "economic thought"
        )

    @pytest.mark.parametrize("down", ["NLI", "LC", "DNB"])
    def test_one_that_fails_says_so_and_the_rest_still_count(
        self, clients, down
    ):
        clients[down].search.return_value = SRUResult(
            success=False, error="timed out"
        )
        found = isbn_lookup("9780123456786")
        assert {c: a.error for c, a in found.items() if a.error} == {
            down: "timed out"
        }
        assert [c for c, a in found.items() if not a.records] == [down]

    def test_an_unexpected_error_is_a_failure_too(
        self, clients, open_library_has_nothing
    ):
        for client in clients.values():
            client.search.side_effect = RuntimeError("unexpected")
        open_library_has_nothing.side_effect = RuntimeError("unexpected")
        found = isbn_lookup("9780123456786")
        assert "OPENLIB" in found
        assert all(answer.error for answer in found.values())
        assert all(answer.unreachable for answer in found.values())

    def test_nothing_found_is_not_an_error(self, clients):
        for client in clients.values():
            client.search.return_value = SRUResult(
                success=True, data=_SRU_XML_EMPTY
            )
        assert set(map(str, isbn_lookup("0000000000").values())) == {
            str(CascadeResult())
        }

    def test_a_record_that_cannot_be_read_does_not_lose_the_rest(
        self, clients
    ):
        with (
            patch(
                "sources.cascade.extract_marc_records",
                return_value=(2, ["bad", "good"]),
            ),
            patch(
                "sources.cascade.parse_record",
                side_effect=[ValueError("bad"), {"title": "Good"}] * 3,
            ),
        ):
            found = isbn_lookup("9780123456786")
        assert found["NLI"].records == [{"title": "Good"}]


# --- A catalog that could not be reached ---

TIMED_OUT = SRUResult(success=False, error="Request timed out after 30s")
NO_CONNECTION = SRUResult(success=False, error="No connection within 5s")
ISBN = "9780123456786"


class TestACatalogThatCouldNotBeReached:
    """It is not asked again for five minutes, except by a search again."""

    @pytest.mark.parametrize("failure", [TIMED_OUT, NO_CONNECTION])
    def test_the_next_lookup_does_not_ask_it(self, clients, failure):
        clients["DNB"].search.return_value = failure
        isbn_lookup(ISBN)
        found = isbn_lookup(ISBN)

        assert clients["DNB"].search.call_count == 1
        assert found["DNB"].not_asked
        assert found["DNB"].unreachable
        assert found["DNB"].error
        assert found["DNB"].records == []
        assert [r["title"] for r in found["NLI"].records] == ["Test Title"]

    def test_the_page_hears_at_once_that_it_was_not_asked(self, clients):
        clients["DNB"].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)
        told = []
        isbn_lookup(
            ISBN,
            progress=lambda catalog, answer: told.append(
                (catalog.code, answer and answer.not_asked)
            ),
        )
        assert told[:3] == [("NLI", None), ("LC", None), ("DNB", True)]
        assert sorted(told[3:]) == [("LC", False), ("NLI", False)]

    def test_a_refused_query_does_not_count(self, clients):
        clients["DNB"].search.return_value = SRUResult(
            success=False, error="Invalid query", refused=True
        )
        isbn_lookup(ISBN)
        found = isbn_lookup(ISBN)
        assert clients["DNB"].search.call_count == 2
        assert not found["DNB"].not_asked

    def test_a_search_again_asks_it(self, clients):
        clients["DNB"].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)
        found = isbn_lookup(ISBN, again=True)
        assert clients["DNB"].search.call_count == 2
        assert found["DNB"].unreachable
        assert not found["DNB"].not_asked

    def test_once_it_answers_a_search_again_every_lookup_asks_it(
        self, clients
    ):
        clients["DNB"].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)
        clients["DNB"].search.return_value = SRUResult(
            success=True, data=_SRU_XML_ONE_RECORD
        )
        isbn_lookup(ISBN, again=True)
        found = isbn_lookup(ISBN)
        assert clients["DNB"].search.call_count == 3
        assert found["DNB"].records

    def test_it_is_asked_again_after_five_minutes(self, clients, monkeypatch):
        now = 1_000_000.0
        monkeypatch.setattr(time, "time", lambda: now)
        clients["DNB"].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)

        now += NOT_ASKED_FOR - 1
        isbn_lookup(ISBN)
        assert clients["DNB"].search.call_count == 1

        now += 2
        isbn_lookup(ISBN)
        assert clients["DNB"].search.call_count == 2
        assert NOT_ASKED_FOR == 5 * 60

    def test_the_other_catalogs_of_last_resort_are_still_asked(self, clients):
        _have_nothing(clients, "NLI", "LC", "DNB")
        clients["K10PLUS"].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)
        found = isbn_lookup(ISBN)
        assert clients["K10PLUS"].search.call_count == 1
        assert found["K10PLUS"].not_asked
        assert found["PENN"].records
        assert found["UMN"].records

    def test_with_none_to_ask_the_last_resort_is_asked(self, clients):
        for code in ("NLI", "LC", "DNB"):
            clients[code].search.return_value = TIMED_OUT
        isbn_lookup(ISBN)
        found = isbn_lookup(ISBN)
        assert all(found[code].not_asked for code in ("NLI", "LC", "DNB"))
        assert found["K10PLUS"].records
        assert clients["K10PLUS"].search.call_count == 2

    def test_one_that_found_the_book_was_reached(self, clients):
        """The catalog found the volume of the Talmud and gave no answer
        when asked for its set: it was reached, and is asked next time."""
        found_it = SRUResult(success=True, data=_SRU_XML_ONE_RECORD)
        clients["NLI"].search.side_effect = lambda query, **_: (
            TIMED_OUT if 'alma.title="תלמוד בבלי"' in query else found_it
        )
        volume = {
            "title": "מסכת בבא מציעא מן תלמוד בבלי",
            "publisher": "ח. וגשל",
        }
        first = title_search(volume)["NLI"]
        assert first.records and first.unreachable
        asked = clients["NLI"].search.call_count

        assert not title_search(volume)["NLI"].not_asked
        assert clients["NLI"].search.call_count > asked

    def test_a_title_search_and_an_isbn_lookup_go_by_the_same(self, clients):
        clients["LC"].search.return_value = TIMED_OUT
        title_search({"title": "Talmud"})
        assert isbn_lookup(ISBN)["LC"].not_asked
        assert title_search({"title": "Talmud"})["LC"].not_asked
        assert title_search({"title": "Talmud"}, again=True)["LC"].unreachable
        assert clients["LC"].search.call_count == 2


# --- Publisher normalization ---


class TestNormalizePublisher:
    """Corporate suffixes and MARC punctuation are stripped."""

    def test_comma_suffix_with_period(self):
        assert (
            normalize_publisher("Mesorah Publications, Ltd.")
            == "Mesorah Publications"
        )

    def test_suffix_without_comma_or_period(self):
        assert (
            normalize_publisher("Mesorah Publications Ltd")
            == "Mesorah Publications"
        )

    def test_ampersand_name_keeps_its_words(self):
        assert (
            normalize_publisher("W. W. Norton & Company, Inc.")
            == "W. W. Norton & Company"
        )

    def test_llc(self):
        assert normalize_publisher("Random House, LLC") == "Random House"

    def test_gmbh(self):
        assert normalize_publisher("Springer-Verlag GmbH") == "Springer-Verlag"

    def test_suffix_match_is_case_insensitive(self):
        assert normalize_publisher("Feldheim, LTD.") == "Feldheim"
        assert normalize_publisher("Feldheim, inc") == "Feldheim"

    def test_two_stacked_suffixes(self):
        assert (
            normalize_publisher("Soncino Press Ltd., Inc.") == "Soncino Press"
        )

    def test_trailing_marc_comma(self):
        assert normalize_publisher("Schocken Books,") == "Schocken Books"

    def test_trailing_marc_semicolon(self):
        assert (
            normalize_publisher("Yale University Press ;")
            == "Yale University Press"
        )

    def test_trailing_marc_colon_after_suffix(self):
        assert (
            normalize_publisher("Mesorah Publications, Ltd. :")
            == "Mesorah Publications"
        )

    def test_name_needing_no_change(self):
        assert (
            normalize_publisher("Mesorah Publications")
            == "Mesorah Publications"
        )
        assert normalize_publisher("ArtScroll") == "ArtScroll"

    def test_word_ending_in_a_suffix_is_not_truncated(self):
        """A suffix's letters inside a longer word are not a suffix.

        "Zinc" ends in the letters of "Inc"; only the word boundary in
        the suffix pattern keeps it from being reduced to "Z".
        """
        assert normalize_publisher("Zinc") == "Zinc"
        assert normalize_publisher("Editorial Zinc") == "Editorial Zinc"
        assert normalize_publisher("Sinclair") == "Sinclair"

    def test_hebrew_name_passes_through(self):
        assert normalize_publisher("מוסד הרב קוק") == "מוסד הרב קוק"

    def test_hebrew_name_loses_only_marc_punctuation(self):
        assert normalize_publisher("מוסד הרב קוק,") == "מוסד הרב קוק"

    def test_none(self):
        assert normalize_publisher(None) == ""

    def test_empty(self):
        assert normalize_publisher("") == ""

    def test_whitespace_only(self):
        assert normalize_publisher("   ") == ""

    def test_suffix_alone_normalizes_to_empty(self):
        assert normalize_publisher("Ltd.") == ""


class TestPublisherStepsUseNormalizedValue:
    """Cascade steps carrying {publisher} query the normalized form."""

    def _publisher_template(self) -> str:
        return dict(NLI_STEPS)["title+publisher"]

    def test_query_drops_the_suffix(self):
        metadata = {
            "title": "ויקרא",
            "publisher": "Mesorah Publications, Ltd.",
        }
        query = _format_query(self._publisher_template(), metadata)
        assert query == ('alma.title="ויקרא" AND alma.publisher all "Mesorah"')

    def test_other_fields_are_untouched(self):
        """Only the publisher is normalized; a title keeps its punctuation."""
        metadata = {
            "title": "Rashi : the Torah",
            "publisher": "Mesorah Publications, Ltd.",
        }
        query = _format_query(self._publisher_template(), metadata)
        assert 'alma.title="Rashi : the Torah"' in query

    def test_metadata_is_not_mutated(self):
        metadata = {
            "title": "ויקרא",
            "publisher": "Mesorah Publications, Ltd.",
        }
        _format_query(self._publisher_template(), metadata)
        assert metadata["publisher"] == "Mesorah Publications, Ltd."

    def test_publisher_normalizing_to_empty_skips_the_step(self):
        metadata = {"title": "ויקרא", "publisher": ", Ltd."}
        assert _format_query(self._publisher_template(), metadata) is None

    def test_cascade_falls_through_when_publisher_normalizes_to_empty(self):
        """An empty normalized publisher skips its step, it does not error."""
        client = _make_client()
        client.search = MagicMock(
            return_value=SRUResult(success=True, data=_SRU_XML_ONE_RECORD)
        )

        cascade = [
            ("title+publisher", self._publisher_template()),
            ("title", "alma.title={title}"),
        ]
        metadata = {"title": "ויקרא", "publisher": "Ltd."}

        result = run_cascade(client, cascade, metadata)

        assert result.step == "title"
        assert client.search.call_count == 1
        assert "publisher" not in result.query_used


# --- Open Library ---

LIVE_ALBOM = {"title": "Live Albom II", "source_marc": None}


class TestOpenLibrary:
    """It is asked for an ISBN only when no catalog has a record for it,
    and otherwise as a catalog is."""

    def test_not_when_a_catalog_has_the_isbn(
        self, clients, open_library_has_nothing
    ):
        _have_nothing(clients, "NLI", "LC")
        assert "OPENLIB" not in isbn_lookup(ISBN)
        open_library_has_nothing.assert_not_called()

    def test_not_when_a_catalog_of_last_resort_has_it(
        self, clients, open_library_has_nothing
    ):
        _have_nothing(clients, "NLI", "LC", "DNB", "K10PLUS", "PENN")
        found = isbn_lookup(ISBN)
        assert found["UMN"].records
        assert "OPENLIB" not in found
        open_library_has_nothing.assert_not_called()

    def test_when_no_catalog_has_it(self, clients, open_library_has_nothing):
        _have_nothing(clients, *CATALOGS)
        open_library_has_nothing.return_value = OpenLibraryResult(
            success=True, records=[LIVE_ALBOM]
        )
        found = isbn_lookup(ISBN)
        assert list(found) == [*CATALOGS, "OPENLIB"]
        assert found["OPENLIB"].records == [LIVE_ALBOM]
        assert found["OPENLIB"].error == ""
        open_library_has_nothing.assert_called_once_with(ISBN)

    def test_when_a_catalog_that_found_nothing_could_not_be_searched(
        self, clients, open_library_has_nothing
    ):
        _have_nothing(clients, *CATALOGS)
        clients["DNB"].search.return_value = TIMED_OUT
        assert "OPENLIB" in isbn_lookup(ISBN)

    def test_it_is_told_of_after_the_last_resort(self, clients):
        _have_nothing(clients, *CATALOGS)
        told = []
        isbn_lookup(
            ISBN,
            progress=lambda source, answer: told.append(
                (source.code, answer is not None)
            ),
        )
        assert told[-2:] == [("OPENLIB", False), ("OPENLIB", True)]
        assert told.index(("OPENLIB", False)) > told.index(("UMN", True))

    def test_one_that_did_not_answer_is_not_asked_for_five_minutes(
        self, clients, open_library_has_nothing
    ):
        _have_nothing(clients, *CATALOGS)
        open_library_has_nothing.return_value = OpenLibraryResult(
            success=False, error="Request timed out after 30s"
        )
        first = isbn_lookup(ISBN)["OPENLIB"]
        assert first.unreachable
        assert first.error == "Request timed out after 30s"

        later = isbn_lookup(ISBN)["OPENLIB"]
        assert later.not_asked
        assert open_library_has_nothing.call_count == 1

        isbn_lookup(ISBN, again=True)
        assert open_library_has_nothing.call_count == 2

    def test_an_answer_with_nothing_is_an_answer(
        self, clients, open_library_has_nothing
    ):
        _have_nothing(clients, *CATALOGS)
        isbn_lookup(ISBN)
        assert not isbn_lookup(ISBN)["OPENLIB"].not_asked
        assert open_library_has_nothing.call_count == 2
