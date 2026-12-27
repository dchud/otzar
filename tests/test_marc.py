"""Tests for sources.marc -- MARC record parsing from SRU responses."""

import json

import mrrc
import pytest

from sources.marc import (
    extract_marc_records,
    get_field_value,
    has_hebrew,
    parse_record,
    record_to_marcjson,
    strip_control_characters,
)
from tests.candidates import marc_record, named

# ---------------------------------------------------------------------------
# Fixtures: minimal SRU XML envelopes with embedded MARCXML
# ---------------------------------------------------------------------------

# LC-style record: romanised primary fields with 880 alternate-script
# linkage (Hebrew title and author in 880 fields).
LC_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>42</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>marcxml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>01500cam a2200300 a 4500</leader>
  <controlfield tag="001">12345678</controlfield>
  <controlfield tag="008">090213s2007    is       b    000 0 heb  </controlfield>
  <datafield tag="020" ind1=" " ind2=" ">
    <subfield code="a">9789650716745</subfield>
  </datafield>
  <datafield tag="100" ind1="1" ind2=" ">
    <subfield code="6">880-02</subfield>
    <subfield code="a">Soloveitchik, Joseph Dov,</subfield>
  </datafield>
  <datafield tag="245" ind1="1" ind2="0">
    <subfield code="6">880-01</subfield>
    <subfield code="a">Halakhic man /</subfield>
    <subfield code="b">a philosophical essay.</subfield>
  </datafield>
  <datafield tag="260" ind1=" " ind2=" ">
    <subfield code="a">Jerusalem :</subfield>
    <subfield code="b">Sefer Press,</subfield>
    <subfield code="c">2007.</subfield>
  </datafield>
  <datafield tag="490" ind1="1" ind2=" ">
    <subfield code="a">Library of Jewish thought ;</subfield>
    <subfield code="v">vol. 3</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Jewish law.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Jewish philosophy.</subfield>
  </datafield>
  <datafield tag="880" ind1="1" ind2="0">
    <subfield code="6">245-01/(2</subfield>
    <subfield code="a">\u05d0\u05d9\u05e9 \u05d4\u05d4\u05dc\u05db\u05d4 /</subfield>
    <subfield code="b">\u05de\u05e1\u05d4 \u05e4\u05d9\u05dc\u05d5\u05e1\u05d5\u05e4\u05d9.</subfield>
  </datafield>
  <datafield tag="880" ind1="1" ind2=" ">
    <subfield code="6">100-02/(2</subfield>
    <subfield code="a">\u05e1\u05d5\u05dc\u05d5\u05d1\u05d9\u05d9\u05e6'\u05d9\u05e7, \u05d9\u05d5\u05e1\u05e3 \u05d3\u05d1,</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""

# NLI-style record: Hebrew directly in primary 245 and 100 fields,
# no 880 linkage needed.
NLI_SRU_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <version>1.2</version>
  <numberOfRecords>1</numberOfRecords>
  <records>
    <record>
      <recordSchema>marcxml</recordSchema>
      <recordPacking>xml</recordPacking>
      <recordData>
        <record xmlns="http://www.loc.gov/MARC21/slim">
          <leader>02232nam a2200313 i 4500</leader>
          <controlfield tag="001">990012230280205171</controlfield>
          <controlfield tag="008">191104s1887    un            000 0 heb d</controlfield>
          <datafield ind1="1" ind2=" " tag="100">
            <subfield code="a">\u05d4\u05d5\u05e8\u05d5\u05d5\u05d9\u05e5, \u05d9\u05e6\u05d7\u05e7,</subfield>
          </datafield>
          <datafield ind1="1" ind2="4" tag="245">
            <subfield code="a">\u05e1\u05e4\u05e8 \u05de\u05d0\u05d4 \u05e9\u05e2\u05e8\u05d9\u05dd :</subfield>
            <subfield code="b">\u05db\u05d5\u05dc\u05dc \u05de\u05d0\u05d4 \u05e1\u05d5\u05d2\u05d9\u05d5\u05ea /</subfield>
          </datafield>
          <datafield ind1=" " ind2=" " tag="260">
            <subfield code="a">\u05dc\u05e2\u05de\u05d1\u05e2\u05e8\u05d2 :</subfield>
            <subfield code="b">\u05d3\u05e4\u05d5\u05e1 \u05d0.\u05d6. \u05d5\u05d5. \u05e1\u05d0\u05dc\u05d0\u05d8,</subfield>
            <subfield code="c">\u05ea\u05e8\u05de"\u05d6.</subfield>
          </datafield>
        </record>
      </recordData>
      <recordIdentifier>990012230280205171</recordIdentifier>
      <recordPosition>1</recordPosition>
    </record>
  </records>
</searchRetrieveResponse>
"""

# SRU response with zero records.
EMPTY_SRU_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <version>1.2</version>
  <numberOfRecords>0</numberOfRecords>
  <records/>
</searchRetrieveResponse>
"""

# LC record with 264 instead of 260 (RDA cataloging).
LC_264_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>marcxml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>00900cam a2200200 i 4500</leader>
  <controlfield tag="001">99999999</controlfield>
  <controlfield tag="008">200101s2020    nyu           000 0 eng  </controlfield>
  <datafield tag="245" ind1="0" ind2="0">
    <subfield code="a">Modern cataloging /</subfield>
    <subfield code="b">an introduction.</subfield>
  </datafield>
  <datafield tag="264" ind1=" " ind2="1">
    <subfield code="a">New York :</subfield>
    <subfield code="b">Library Press,</subfield>
    <subfield code="c">2020.</subfield>
  </datafield>
  <datafield tag="830" ind1=" " ind2="0">
    <subfield code="a">LIS foundations ;</subfield>
    <subfield code="v">no. 7</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""

# German cataloging practice marks a leading article for non-filing with
# a delimiter pair around it -- NSB and NSE, which convert to U+0098 and
# U+009C -- and leaves the second indicator at 0, where LC and NLI
# instead count the characters to skip in that indicator. The delimiters
# turn up wherever a title-like string can start with an article: 245,
# the 490 series statement, and a topical subject heading.
DNB_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>MARC21-xml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>01000cam a2200265 c 4500</leader>
  <controlfield tag="001">1043327834</controlfield>
  <controlfield tag="008">180101s2018    gw            000 0 ger  </controlfield>
  <datafield tag="100" ind1="1" ind2=" ">
    <subfield code="a">Hausen, Anna von,</subfield>
  </datafield>
  <datafield tag="245" ind1="1" ind2="0">
    <subfield code="a">\u0098The\u009c Complete Piano Etudes /</subfield>
    <subfield code="b">a performer's guide.</subfield>
  </datafield>
  <datafield tag="264" ind1=" " ind2="1">
    <subfield code="a">Leipzig :</subfield>
    <subfield code="b">Verlag Beispiel,</subfield>
    <subfield code="c">2018.</subfield>
  </datafield>
  <datafield tag="490" ind1="1" ind2=" ">
    <subfield code="a">\u0098Die\u009c Klavierbibliothek ;</subfield>
    <subfield code="v">Band 4</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">\u0098The\u009c piano</subfield>
    <subfield code="x">Studies and exercises.</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""

# LC record whose subject access shows both ways a 650 list goes wrong
# when only the first $a survives: headings that differ solely in their
# subdivisions, and one heading carried in two vocabularies at once
# (LCSH with terminal punctuation, FAST without).
# Subjects and notes under different tags, interleaved: the order of
# the record is the order the cataloger gave them, tag by tag.
LC_INTERLEAVED_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>marcxml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>01100cam a2200289 i 4500</leader>
  <controlfield tag="001">2020012345</controlfield>
  <controlfield tag="008">200101s2020    nyu           000 0 eng  </controlfield>
  <datafield tag="245" ind1="1" ind2="0">
    <subfield code="a">The guide and its readers.</subfield>
  </datafield>
  <datafield tag="500" ind1=" " ind2=" ">
    <subfield code="a">Translated from the Arabic.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Jewish philosophy</subfield>
    <subfield code="x">History.</subfield>
  </datafield>
  <datafield tag="600" ind1="0" ind2="0">
    <subfield code="a">Maimonides, Moses,</subfield>
    <subfield code="d">1135-1204.</subfield>
  </datafield>
  <datafield tag="504" ind1=" " ind2=" ">
    <subfield code="a">Includes bibliographical references.</subfield>
  </datafield>
  <datafield tag="651" ind1=" " ind2="0">
    <subfield code="a">Egypt</subfield>
    <subfield code="x">Intellectual life.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Judaism.</subfield>
  </datafield>
  <datafield tag="500" ind1=" " ind2=" ">
    <subfield code="a">Index of names.</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""


LC_SUBJECTS_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>marcxml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>01100cam a2200289 i 4500</leader>
  <controlfield tag="001">2019012345</controlfield>
  <controlfield tag="008">190101s2019    nyu           000 0 eng  </controlfield>
  <datafield tag="245" ind1="1" ind2="0">
    <subfield code="a">Jewish life in Israel /</subfield>
    <subfield code="b">an introduction.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Jews</subfield>
    <subfield code="z">Israel</subfield>
    <subfield code="x">History.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Jews</subfield>
    <subfield code="x">Social life and customs.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Judaism.</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="7">
    <subfield code="a">Judaism</subfield>
    <subfield code="2">fast</subfield>
    <subfield code="0">(OCoLC)fst00984378</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="7">
    <subfield code="a">Jews</subfield>
    <subfield code="2">fast</subfield>
  </datafield>
  <datafield tag="650" ind1=" " ind2="0">
    <subfield code="a">Passover</subfield>
    <subfield code="v">Juvenile literature.</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""


# ---------------------------------------------------------------------------
# Tests: extract_marc_records
# ---------------------------------------------------------------------------


class TestExtractMarcRecords:
    def test_lc_envelope(self):
        count, records = extract_marc_records(LC_SRU_XML)
        assert count == 42
        assert len(records) == 1
        assert isinstance(records[0], mrrc.Record)

    def test_nli_envelope(self):
        count, records = extract_marc_records(NLI_SRU_XML)
        assert count == 1
        assert len(records) == 1

    def test_empty_response(self):
        count, records = extract_marc_records(EMPTY_SRU_XML)
        assert count == 0
        assert records == []


# ---------------------------------------------------------------------------
# Tests: has_hebrew
# ---------------------------------------------------------------------------


class TestHasHebrew:
    def test_hebrew_text(self):
        assert has_hebrew("\u05e9\u05dc\u05d5\u05dd") is True

    def test_latin_text(self):
        assert has_hebrew("Hello world") is False

    def test_mixed_text(self):
        assert has_hebrew("Title: \u05e9\u05dc\u05d5\u05dd") is True

    def test_empty_string(self):
        assert has_hebrew("") is False

    def test_none(self):
        assert has_hebrew(None) is False


# ---------------------------------------------------------------------------
# Tests: get_field_value
# ---------------------------------------------------------------------------


class TestGetFieldValue:
    @pytest.fixture()
    def lc_record(self):
        _, records = extract_marc_records(LC_SRU_XML)
        return records[0]

    def test_control_field(self, lc_record):
        val = get_field_value(lc_record, "008")
        assert val is not None
        assert "heb" in val

    def test_subfield_extraction(self, lc_record):
        val = get_field_value(lc_record, "245", ["a", "b"])
        assert "Halakhic man" in val
        assert "philosophical essay" in val

    def test_missing_field(self, lc_record):
        val = get_field_value(lc_record, "999", ["a"])
        assert val is None

    def test_no_subfield_codes(self, lc_record):
        val = get_field_value(lc_record, "245")
        assert val is not None


# ---------------------------------------------------------------------------
# Tests: parse_record (LC pattern with 880 linkage)
# ---------------------------------------------------------------------------


class TestParseRecordLC:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(LC_SRU_XML)
        return parse_record(records[0])

    def test_title(self, parsed):
        assert parsed["title"] == "איש ההלכה / מסה פילוסופי."

    def test_title_romanized_is_the_245(self, parsed):
        assert parsed["title_romanized"] == (
            "Halakhic man / a philosophical essay."
        )

    def test_author(self, parsed):
        (author,) = parsed["authors"]
        assert has_hebrew(author["name"])
        assert "Soloveitchik" in author["name_romanized"]

    def test_publisher(self, parsed):
        (publisher,) = parsed["publishers"]
        assert "Sefer Press" in publisher["name"]

    def test_place(self, parsed):
        assert "Jerusalem" in parsed["place"]

    def test_date(self, parsed):
        assert "2007" in parsed["date"]

    def test_language(self, parsed):
        assert parsed["language"] == "heb"

    def test_isbn(self, parsed):
        assert parsed["isbn"] == "9789650716745"

    def test_subjects(self, parsed):
        assert "Jewish law" in parsed["subjects"]
        assert "Jewish philosophy" in parsed["subjects"]

    def test_series_title(self, parsed):
        assert "Library of Jewish thought" in parsed["series_title"]

    def test_series_volume(self, parsed):
        assert "vol. 3" in parsed["series_volume"]


# ---------------------------------------------------------------------------
# Tests: parse_record (NLI pattern -- Hebrew directly in primary fields)
# ---------------------------------------------------------------------------


class TestParseRecordNLI:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(NLI_SRU_XML)
        return parse_record(records[0])

    def test_title_is_hebrew(self, parsed):
        assert has_hebrew(parsed["title"])

    def test_a_title_with_no_romanization_has_none(self, parsed):
        assert parsed["title_romanized"] is None

    def test_author_is_hebrew(self, parsed):
        (author,) = parsed["authors"]
        assert has_hebrew(author["name"])
        assert author["name_romanized"] == ""

    def test_publisher_hebrew(self, parsed):
        (publisher,) = parsed["publishers"]
        assert has_hebrew(publisher["name"])

    def test_place_hebrew(self, parsed):
        assert has_hebrew(parsed["place"])

    def test_language(self, parsed):
        assert parsed["language"] == "heb"


# ---------------------------------------------------------------------------
# Tests: parse_record with 264 (RDA) fields and 830 series
# ---------------------------------------------------------------------------


class TestParseRecord264:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(LC_264_SRU_XML)
        return parse_record(records[0])

    def test_publisher_from_264(self, parsed):
        (publisher,) = parsed["publishers"]
        assert "Library Press" in publisher["name"]

    def test_place_from_264(self, parsed):
        assert "New York" in parsed["place"]

    def test_date_from_264(self, parsed):
        assert "2020" in parsed["date"]

    def test_series_title_from_830(self, parsed):
        assert "LIS foundations" in parsed["series_title"]

    def test_series_volume_from_830(self, parsed):
        assert "no. 7" in parsed["series_volume"]


# ---------------------------------------------------------------------------
# Tests: parse_record carries the source record
# ---------------------------------------------------------------------------


class TestParseRecordSourceMarc:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(LC_SRU_XML)
        return parse_record(records[0])

    def test_key_present(self, parsed):
        assert parsed["source_marc"] is not None

    def test_leader_and_fields(self, parsed):
        source = parsed["source_marc"]
        assert source["leader"] == "01500cam a2200300 a 4500"
        assert isinstance(source["fields"], list)

    def test_control_field_carried(self, parsed):
        values = [
            entry["001"]
            for entry in parsed["source_marc"]["fields"]
            if "001" in entry
        ]
        assert values == ["12345678"]

    def test_data_field_carried_with_indicators(self, parsed):
        entries = [
            entry["245"]
            for entry in parsed["source_marc"]["fields"]
            if "245" in entry
        ]
        assert len(entries) == 1
        assert entries[0]["ind1"] == "1"
        assert entries[0]["ind2"] == "0"
        assert {"a": "Halakhic man /"} in entries[0]["subfields"]

    def test_repeated_tag_stays_repeated(self):
        _, records = extract_marc_records(LC_SUBJECTS_SRU_XML)
        parsed = parse_record(records[0])
        entries = [
            entry
            for entry in parsed["source_marc"]["fields"]
            if "650" in entry
        ]
        assert len(entries) == len(records[0].get_fields("650"))

    def test_survives_json_round_trip(self, parsed):
        source = parsed["source_marc"]
        assert json.loads(json.dumps(source)) == source

    def test_whole_candidate_survives_json_round_trip(self, parsed):
        assert json.loads(json.dumps(parsed, ensure_ascii=False)) == parsed

    def test_hebrew_survives_json_round_trip(self):
        _, records = extract_marc_records(NLI_SRU_XML)
        parsed = parse_record(records[0])
        restored = json.loads(json.dumps(parsed, ensure_ascii=False))
        assert restored["source_marc"] == parsed["source_marc"]
        assert has_hebrew(
            json.dumps(restored["source_marc"], ensure_ascii=False)
        )

    def test_reads_back_as_a_marc_record(self, parsed):
        record = mrrc.json_to_record(
            json.dumps(parsed["source_marc"], ensure_ascii=False)
        )
        assert "Halakhic man" in str(record.get_field("245"))


# ---------------------------------------------------------------------------
# Tests: record_to_marcjson round-trip
# ---------------------------------------------------------------------------


class TestRecordToMarcjson:
    def test_structure_and_content(self):
        _, records = extract_marc_records(LC_SRU_XML)
        rec = records[0]
        marcjson = record_to_marcjson(rec)

        # Basic structure: leader as a string, fields as a list.
        assert marcjson["leader"] == "01500cam a2200300 a 4500"
        assert isinstance(marcjson["fields"], list)
        assert not any("leader" in e for e in marcjson["fields"])

        # Find 245 entry and verify subfield content.
        entries_245 = [e for e in marcjson["fields"] if "245" in e]
        assert len(entries_245) == 1
        subfields = entries_245[0]["245"]["subfields"]
        subfield_a = [sf["a"] for sf in subfields if "a" in sf]
        assert any("Halakhic man" in v for v in subfield_a)

    def test_control_fields_preserved(self):
        _, records = extract_marc_records(LC_SRU_XML)
        marcjson = record_to_marcjson(records[0])

        # Find 008 in the fields list.
        control_008 = [e for e in marcjson["fields"] if "008" in e]
        assert len(control_008) == 1
        assert "heb" in control_008[0]["008"]

    def test_nli_hebrew_preserved(self):
        _, records = extract_marc_records(NLI_SRU_XML)
        marcjson = record_to_marcjson(records[0])

        json_str = json.dumps(marcjson, ensure_ascii=False)
        assert has_hebrew(json_str)

    def test_fields_keep_the_order_of_the_record(self):
        _, records = extract_marc_records(LC_INTERLEAVED_SRU_XML)
        marcjson = record_to_marcjson(records[0])

        tags = [next(iter(entry)) for entry in marcjson["fields"]]
        assert tags == [
            "001", "008", "245", "500", "650", "600", "504", "651", "650",
            "500",
        ]  # fmt: skip


class TestCatalogersOrder:
    """Subjects and notes come in the order the record gives them,
    across tags: what the cataloger put first comes first."""

    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(LC_INTERLEAVED_SRU_XML)
        return parse_record(records[0])

    def test_subjects(self, parsed):
        assert parsed["subjects"] == [
            "Jewish philosophy -- History",
            "Maimonides, Moses, 1135-1204",
            "Egypt -- Intellectual life",
            "Judaism",
        ]

    def test_notes(self, parsed):
        assert parsed["catalog_notes"] == [
            "Translated from the Arabic.",
            "Includes bibliographical references.",
            "Index of names.",
        ]


# ---------------------------------------------------------------------------
# Tests: strip_control_characters
# ---------------------------------------------------------------------------


class TestStripControlCharacters:
    def test_removes_non_sorting_delimiters(self):
        assert (
            strip_control_characters("\u0098The\u009c Complete Piano Etudes")
            == "The Complete Piano Etudes"
        )

    def test_removes_whole_c1_range(self):
        c1 = "".join(chr(code) for code in range(0x80, 0xA0))
        assert strip_control_characters(f"before{c1}after") == "beforeafter"

    def test_leaves_ordinary_text_alone(self):
        assert strip_control_characters("Halakhic man /") == "Halakhic man /"

    def test_leaves_hebrew_alone(self):
        hebrew = "\u05e1\u05e4\u05e8 \u05de\u05d0\u05d4"
        assert strip_control_characters(hebrew) == hebrew

    def test_empty_string(self):
        assert strip_control_characters("") == ""

    def test_none(self):
        assert strip_control_characters(None) is None


# ---------------------------------------------------------------------------
# Tests: parse_record with non-sorting delimiters (DNB pattern)
# ---------------------------------------------------------------------------


class TestParseRecordNonSorting:
    @pytest.fixture()
    def record(self):
        _, records = extract_marc_records(DNB_SRU_XML)
        return records[0]

    @pytest.fixture()
    def parsed(self, record):
        return parse_record(record)

    def test_get_field_value_strips_delimiters(self, record):
        val = get_field_value(record, "245", ["a"])
        assert val == "The Complete Piano Etudes /"

    def test_title(self, parsed):
        assert (
            parsed["title"]
            == "The Complete Piano Etudes / a performer's guide."
        )

    def test_series_title(self, parsed):
        assert parsed["series_title"] == "Die Klavierbibliothek ;"

    def test_subject(self, parsed):
        assert parsed["subjects"] == ["The piano -- Studies and exercises"]

    def test_no_c1_characters_survive_in_extracted_fields(self, parsed):
        extracted = {k: v for k, v in parsed.items() if k != "source_marc"}
        flattened = json.dumps(extracted, ensure_ascii=False)
        assert not any("\u0080" <= ch <= "\u009f" for ch in flattened)

    def test_source_marc_keeps_the_delimiters(self, parsed):
        # The extracted fields are cleaned; the source record is not.
        # It is the only copy of what the catalog sent, and a repair
        # that needs the delimiters has nothing else to read them from.
        entry = next(
            entry["245"]
            for entry in parsed["source_marc"]["fields"]
            if "245" in entry
        )
        value = next(sf["a"] for sf in entry["subfields"] if "a" in sf)
        assert value == "\u0098The\u009c Complete Piano Etudes /"

    def test_control_field_positions_intact(self, parsed):
        # 008 is fixed-length and read by position, so it is left as-is.
        assert parsed["language"] == "ger"
        assert parsed["date"] == "2018."


# ---------------------------------------------------------------------------
# Tests: subject headings -- subdivisions and deduplication
# ---------------------------------------------------------------------------


class TestSubjectHeadings:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(LC_SUBJECTS_SRU_XML)
        return parse_record(records[0])

    def test_subdivisions_joined(self, parsed):
        assert "Jews -- Israel -- History" in parsed["subjects"]

    def test_subdivisions_follow_field_order(self, parsed):
        # $z precedes $x in the field, so it precedes it in the heading.
        assert "Jews -- History. -- Israel" not in parsed["subjects"]

    def test_headings_differing_only_by_subdivision_stay_apart(self, parsed):
        assert "Jews -- Social life and customs" in parsed["subjects"]
        assert "Jews -- Israel -- History" in parsed["subjects"]

    def test_form_subdivision_kept(self, parsed):
        assert "Passover -- Juvenile literature" in parsed["subjects"]

    def test_parallel_vocabulary_deduped(self, parsed):
        judaism = [h for h in parsed["subjects"] if h.startswith("Judaism")]
        assert judaism == ["Judaism"]

    def test_vocabulary_and_control_subfields_excluded(self, parsed):
        assert not any("fast" in h for h in parsed["subjects"])
        assert not any("OCoLC" in h for h in parsed["subjects"])

    def test_full_heading_list(self, parsed):
        assert parsed["subjects"] == [
            "Jews -- Israel -- History",
            "Jews -- Social life and customs",
            "Judaism",
            "Jews",
            "Passover -- Juvenile literature",
        ]


# ---------------------------------------------------------------------------
# Tests: the rest of the 245 -- part designation and responsibility
# ---------------------------------------------------------------------------


def _record_with_245(subfields: str) -> mrrc.Record:
    """Parse a one-record SRU envelope whose 245 holds *subfields*.

    *subfields* is the MARCXML ``<subfield>`` run to put in the field, so
    a test can vary one part of the 245 without restating a record.
    """
    xml = f"""\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>01000cam a2200265 i 4500</leader>
  <controlfield tag="001">2001531851</controlfield>
  <datafield tag="245" ind1="1" ind2="0">
{subfields}
  </datafield>
</record>
</zs:recordData>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""
    _, records = extract_marc_records(xml)
    return records[0]


# A multi-volume set as LC catalogues one. The part is designated in
# 245 $n and named in $p, and every contributor's role is written out in
# $c because the 700 fields carry neither a $e relator term nor a $4
# relator code -- so $c is the only place those roles exist.
MULTIVOLUME_SRU_XML = """\
<?xml version="1.0"?>
<zs:searchRetrieveResponse xmlns:zs="http://www.loc.gov/zing/srw/">
<zs:version>1.1</zs:version>
<zs:numberOfRecords>1</zs:numberOfRecords>
<zs:records>
<zs:record>
<zs:recordSchema>marcxml</zs:recordSchema>
<zs:recordPacking>xml</zs:recordPacking>
<zs:recordData>
<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>02100cam a2200421 a 4500</leader>
  <controlfield tag="001">2001531851</controlfield>
  <controlfield tag="008">010801s1999    nyu           000 0 eng  </controlfield>
  <datafield tag="245" ind1="1" ind2="0">
    <subfield code="a">Rashi :</subfield>
    <subfield code="b">the Torah, with Rashi's commentary /</subfield>
    <subfield code="n">Volume 2,</subfield>
    <subfield code="p">Sefer Mishpatim /</subfield>
    <subfield code="c">translated, annotated, and elucidated by Yisrael Isser Zvi Herczeg ; in collaboration with Yaakov Petroff and Yoseph Kamenetsky ; contributing editor, Avie Gold.</subfield>
  </datafield>
  <datafield tag="490" ind1="1" ind2=" ">
    <subfield code="a">ArtScroll series ;</subfield>
    <subfield code="v">v. 2</subfield>
  </datafield>
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Herczeg, Yisrael Isser Zvi.</subfield>
  </datafield>
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Petroff, Yaakov.</subfield>
  </datafield>
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Kamenetzky, Yosef.</subfield>
  </datafield>
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Gold, Avie.</subfield>
  </datafield>
</record>
</zs:recordData>
<zs:recordPosition>1</zs:recordPosition>
</zs:record>
</zs:records>
</zs:searchRetrieveResponse>
"""


class TestParseRecordVolumePart:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(MULTIVOLUME_SRU_XML)
        return parse_record(records[0])

    def test_part_number(self, parsed):
        assert parsed["volume_part_number"] == "Volume 2,"

    def test_part_title(self, parsed):
        assert parsed["volume_part_title"] == "Sefer Mishpatim /"

    def test_title_keeps_only_a_and_b(self, parsed):
        assert (
            parsed["title"] == "Rashi : the Torah, with Rashi's commentary /"
        )

    def test_series_statement_still_read(self, parsed):
        # 245 $n numbers the part within this title; 490 $v numbers the
        # item within a set. Both are read, because they can disagree.
        assert parsed["series_title"] == "ArtScroll series ;"
        assert parsed["series_volume"] == "v. 2"

    def test_number_without_name(self):
        record = _record_with_245(
            '    <subfield code="a">Collected works /</subfield>\n'
            '    <subfield code="n">Volume 3.</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["volume_part_number"] == "Volume 3."
        assert parsed["volume_part_title"] is None

    def test_name_without_number(self):
        record = _record_with_245(
            '    <subfield code="a">Collected works.</subfield>\n'
            '    <subfield code="p">Letters /</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["volume_part_number"] is None
        assert parsed["volume_part_title"] == "Letters /"

    def test_neither_present(self):
        record = _record_with_245(
            '    <subfield code="a">Collected works /</subfield>\n'
            '    <subfield code="b">an anthology.</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["volume_part_number"] is None
        assert parsed["volume_part_title"] is None
        assert parsed["title"] == "Collected works / an anthology."

    def test_repeated_subfields_joined(self):
        record = _record_with_245(
            '    <subfield code="a">Talmud Bavli.</subfield>\n'
            '    <subfield code="n">Seder 1,</subfield>\n'
            '    <subfield code="p">Zeraim.</subfield>\n'
            '    <subfield code="n">Masekhet 2,</subfield>\n'
            '    <subfield code="p">Peah.</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["volume_part_number"] == "Seder 1, Masekhet 2,"
        assert parsed["volume_part_title"] == "Zeraim. Peah."

    def test_hebrew_part_name(self):
        record = _record_with_245(
            '    <subfield code="a">Mishneh Torah.</subfield>\n'
            '    <subfield code="p">\u05e1\u05e4\u05e8 \u05d4\u05de\u05d3\u05e2</subfield>'
        )
        parsed = parse_record(record)
        assert has_hebrew(parsed["volume_part_title"])

    def test_non_sorting_delimiters_stripped(self):
        # Every path that reads a data field goes through the same
        # cleaning, so a DNB record's delimiters cannot leak in here.
        record = _record_with_245(
            '    <subfield code="a">Gesammelte Werke.</subfield>\n'
            '    <subfield code="n">\u0098Der\u009c zweite Band,</subfield>\n'
            '    <subfield code="p">\u0098Die\u009c Briefe</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["volume_part_number"] == "Der zweite Band,"
        assert parsed["volume_part_title"] == "Die Briefe"


class TestParseRecordStatementOfResponsibility:
    @pytest.fixture()
    def parsed(self):
        _, records = extract_marc_records(MULTIVOLUME_SRU_XML)
        return parse_record(records[0])

    def test_transcribed_whole(self, parsed):
        assert parsed["statement_of_responsibility"] == (
            "translated, annotated, and elucidated by "
            "Yisrael Isser Zvi Herczeg ; in collaboration with "
            "Yaakov Petroff and Yoseph Kamenetsky ; "
            "contributing editor, Avie Gold."
        )

    def test_the_added_entries_carry_no_role(self, parsed):
        # The 700 fields have neither $e nor $4, so the added entries
        # have none and what each person did survives only as prose.
        assert parsed["authors"][-4:] == [
            named("Herczeg, Yisrael Isser Zvi"),
            named("Petroff, Yaakov"),
            named("Kamenetzky, Yosef"),
            named("Gold, Avie"),
        ]

    def test_absent_when_the_field_has_no_c(self):
        record = _record_with_245(
            '    <subfield code="a">Anonymous treatise.</subfield>'
        )
        parsed = parse_record(record)
        assert parsed["statement_of_responsibility"] is None

    def test_non_sorting_delimiters_stripped(self):
        record = _record_with_245(
            '    <subfield code="a">Klavieretuden /</subfield>\n'
            '    <subfield code="c">herausgegeben von \u0098der\u009c Redaktion.</subfield>'
        )
        parsed = parse_record(record)
        assert (
            parsed["statement_of_responsibility"]
            == "herausgegeben von der Redaktion."
        )

    def test_absent_from_a_record_that_carries_no_c(self):
        _, records = extract_marc_records(LC_SRU_XML)
        parsed = parse_record(records[0])
        assert parsed["statement_of_responsibility"] is None
        assert "Halakhic man" in parsed["title_romanized"]


def _record_with_020s(fields: list[str]) -> mrrc.Record:
    """Build a record whose only content is the given 020 fields.

    Each entry is a raw MARC subfield string such as
    ``$a9780827609426 (v. [1])``.
    """
    datafields = "\n".join(
        '  <datafield tag="020" ind1=" " ind2=" ">\n'
        + "\n".join(
            f'    <subfield code="{part[0]}">{part[1:]}</subfield>'
            for part in f.split("$")
            if part
        )
        + "\n  </datafield>"
        for f in fields
    )
    xml = (
        '<record xmlns="http://www.loc.gov/MARC21/slim">\n'
        "  <leader>00000nam a2200000 i 4500</leader>\n"
        '  <datafield tag="245" ind1="1" ind2="0">\n'
        '    <subfield code="a">A book</subfield>\n'
        "  </datafield>\n" + datafields + "\n</record>"
    )
    return mrrc.xml_to_record(xml)


class TestIsbnQualifiers:
    """The two catalogs put the volume in different subfields.

    LC writes ``$a`` clean and puts the qualifier in ``$q``. NLI writes
    both into ``$a``. Reading ``$a`` whole yields an ISBN from one and a
    string that is not one from the other, for the same book.
    """

    def test_a_qualifier_written_into_subfield_a_is_separated(self):
        record = _record_with_020s(["$a9780827609426 (v. [1])"])
        parsed = parse_record(record)

        assert parsed["isbn"] == "9780827609426"
        assert parsed["isbns"] == [
            {"value": "9780827609426", "qualifier": "v. [1]"}
        ]

    def test_a_qualifier_in_subfield_q_reaches_the_same_place(self):
        record = _record_with_020s(["$a9780827609426$qv. 1"])
        parsed = parse_record(record)

        assert parsed["isbn"] == "9780827609426"
        assert parsed["isbns"][0]["qualifier"] == "v. 1"

    @pytest.mark.parametrize(
        "field,qualifier",
        [
            ("$a0827608128 :$c$8.95", ""),
            ("$a0827608128 (pbk.) :$c$8.95", "pbk."),
            ("$a0827608128$qpbk. :$c$8.95", "pbk."),
        ],
    )
    def test_the_colon_before_a_price_is_no_qualifier(self, field, qualifier):
        parsed = parse_record(_record_with_020s([field]))
        assert parsed["isbns"] == [
            {"value": "0827608128", "qualifier": qualifier}
        ]

    def test_both_forms_of_one_book_agree_on_the_number(self):
        inline = parse_record(_record_with_020s(["$a0827608128 (v. [2])"]))
        explicit = parse_record(_record_with_020s(["$a0827608128$qv. 2"]))

        assert inline["isbn"] == explicit["isbn"] == "0827608128"

    def test_hyphenation_is_removed(self):
        parsed = parse_record(_record_with_020s(["$a0-8276-0812-8"]))

        assert parsed["isbn"] == "0827608128"

    def test_a_terminal_check_character_survives(self):
        parsed = parse_record(_record_with_020s(["$a082760812X"]))

        assert parsed["isbn"] == "082760812X"

    def test_every_volume_of_a_set_record_is_read(self):
        record = _record_with_020s(
            [
                "$a9780827609426 (v. [1])",
                "$a0827608128 (v. [2])",
                "$a9780827608979 (v. [3])",
            ]
        )
        parsed = parse_record(record)

        assert [e["value"] for e in parsed["isbns"]] == [
            "9780827609426",
            "0827608128",
            "9780827608979",
        ]
        assert [e["qualifier"] for e in parsed["isbns"]] == [
            "v. [1]",
            "v. [2]",
            "v. [3]",
        ]

    def test_a_cancelled_isbn_is_kept_apart_from_the_matchable_ones(self):
        record = _record_with_020s(
            ["$z0827608979 (v. [3])", "$a9780827608979 (v. [3])"]
        )
        parsed = parse_record(record)

        assert [e["value"] for e in parsed["isbns"]] == ["9780827608979"]
        assert parsed["invalid_isbns"] == ["0827608979"]

    def test_something_that_is_not_an_isbn_is_dropped_rather_than_kept(
        self,
    ):
        """A value that cannot be matched is worse than no value.

        It looks like an identifier to everything downstream and finds
        nothing, so the record silently fails to deduplicate instead of
        visibly lacking an ISBN.
        """
        parsed = parse_record(_record_with_020s(["$aunbound edition"]))

        assert parsed["isbn"] is None
        assert parsed["isbns"] == []

    def test_a_record_with_no_020_has_no_isbn(self):
        parsed = parse_record(_record_with_020s([]))

        assert parsed["isbn"] is None
        assert parsed["isbns"] == []
        assert parsed["invalid_isbns"] == []


def _record_with_series(fields: list[tuple[str, str, str]]) -> mrrc.Record:
    """Build a record carrying the given series fields.

    Each entry is ``(tag, indicator1, subfield string)``, e.g.
    ``("490", "1", "$aTalmud Bavli$vv. 3")``.
    """
    parts = []
    for tag, ind1, subs in fields:
        ind2 = "0" if tag == "830" else " "
        body = "\n".join(
            f'    <subfield code="{sub[0]}">{sub[1:]}</subfield>'
            for sub in subs.split("$")
            if sub
        )
        parts.append(
            f'  <datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">\n'
            f"{body}\n  </datafield>"
        )
    xml = (
        '<record xmlns="http://www.loc.gov/MARC21/slim">\n'
        "  <leader>00000nam a2200000 i 4500</leader>\n"
        '  <datafield tag="245" ind1="1" ind2="0">\n'
        '    <subfield code="a">A volume</subfield>\n'
        "  </datafield>\n" + "\n".join(parts) + "\n</record>"
    )
    return mrrc.xml_to_record(xml)


class TestSeriesFormPreference:
    """830 decides identity; 490 is kept because it is what was printed.

    490 is transcribed from the piece in hand, with that volume's
    punctuation and spelling. 830 is the authorized form, established so
    that variant transcriptions of one set collocate. Reading 490 first
    means two records of one set can disagree about which set they are
    in, which is the thing the authorized form exists to prevent.
    """

    def test_the_authorized_title_decides_identity(self):
        record = _record_with_series(
            [("490", "1", "$aTalmud Bavli"), ("830", " ", "$aTalmud Bavli.")]
        )
        parsed = parse_record(record)

        assert parsed["series_title"] == "Talmud Bavli."

    def test_the_transcribed_title_is_kept_alongside(self):
        record = _record_with_series(
            [("490", "1", "$aTalmud Bavli"), ("830", " ", "$aTalmud Bavli.")]
        )
        parsed = parse_record(record)

        assert parsed["series_title_transcribed"] == "Talmud Bavli"

    def test_the_authorized_volume_decides_identity(self):
        record = _record_with_series(
            [
                ("490", "1", "$aTalmud Bavli$vhelek 3"),
                ("830", " ", "$aTalmud Bavli.$vv. 3"),
            ]
        )
        parsed = parse_record(record)

        assert parsed["series_volume"] == "v. 3"
        assert parsed["series_volume_transcribed"] == "helek 3"

    def test_an_untraced_series_falls_back_to_what_was_printed(self):
        """Indicator 0 means no 8XX exists, so 490 is all there is."""
        record = _record_with_series([("490", "0", "$aA local series")])
        parsed = parse_record(record)

        assert parsed["series_title"] == "A local series"
        assert parsed["series_title_transcribed"] == "A local series"
        assert parsed["series_traced"] is False

    def test_an_830_without_a_490_still_gives_identity(self):
        record = _record_with_series([("830", " ", "$aTalmud Bavli.")])
        parsed = parse_record(record)

        assert parsed["series_title"] == "Talmud Bavli."
        assert parsed["series_title_transcribed"] is None
        assert parsed["series_traced"] is None

    def test_a_record_with_no_series_says_nothing_about_tracing(self):
        record = _record_with_series([])
        parsed = parse_record(record)

        assert parsed["series_title"] is None
        assert parsed["series_traced"] is None


class TestSeriesTitle:
    @pytest.mark.parametrize("statement", ["$a#$v296", "$a ; 134", "$a ;$v7"])
    def test_a_number_alone_names_no_series(self, statement):
        parsed = parse_record(_record_with_series([("490", "0", statement)]))

        assert parsed["series_title"] is None
        assert parsed["series_title_transcribed"] is None

    def test_a_number_alone_does_not_hide_the_authorized_title(self):
        record = _record_with_series(
            [("490", "1", "$a ; 134"), ("830", " ", "$aStudia Judaica")]
        )

        assert parse_record(record)["series_title"] == "Studia Judaica"

    @pytest.mark.parametrize(
        "title", ["1650-1850 ;", "10/18 ;", "dtv ; 134", "... Jahre"]
    )
    def test_a_title_with_numbers_or_marks_is_kept(self, title):
        parsed = parse_record(
            _record_with_series([("490", "1", f"$a{title}$v27")])
        )

        assert parsed["series_title"] == title

    def test_brackets_around_title_and_number_are_whole_in_each(self):
        record = _record_with_series(
            [("440", "0", "$a[Thèses religieuses ;$vno 186]")]
        )
        parsed = parse_record(record)

        assert parsed["series_title"] == "[Thèses religieuses] ;"
        assert parsed["series_volume"] == "[no 186]"


class TestLanguage:
    """008/35-37 is read by position, and 041 where it holds no code."""

    @staticmethod
    def _language(f008, *fields):
        return parse_record(
            marc_record(("008", f008), ("245", "$aA volume"), *fields)
        )["language"]

    def test_the_code_in_008_is_the_one_used(self):
        f008 = "930210s1925    gw       s    000 0 yid  "

        assert self._language(f008, ("041", "$aheb")) == "yid"

    @pytest.mark.parametrize(
        "f008",
        [
            "840120s1950    xx            000 0 |||  ",
            "210617k19601964xx                      d",
            "160524s20",
        ],
        ids=["no attempt to code", "blank", "cut short"],
    )
    def test_no_code_is_no_language(self, f008):
        assert self._language(f008) is None

    # This one's 008 has seven characters for the four of a year, which
    # moves its language code past the positions that hold one.
    SHIFTED = "170412s[2015?]    sz ||||| |||| 00||||ger  "

    def test_041_gives_the_language_where_008_has_none(self):
        assert self._language(self.SHIFTED, ("041", "$ager")) == "ger"

    @pytest.mark.parametrize(
        "fields",
        [
            [("041", "$aeng$aheb")],
            [("041", "$aeng"), ("041", "$aheb")],
            [("041", "$aengheb")],
            [("041 7", "$adeu$2iso639-3")],
            [("041", "$hger")],
        ],
        ids=[
            "several",
            "in several fields",
            "run together",
            "from another list",
            "of the original",
        ],
    )
    def test_041_gives_none_unless_it_is_one_marc_code(self, fields):
        assert self._language(self.SHIFTED, *fields) is None


class TestSeriesTracingIndicator:
    """The 490 first indicator is read, not inferred from an 830.

    The two can disagree, and the disagreement is information: a record
    tracing a series it carries no 8XX for has its authorized form in an
    authority file it did not bring.
    """

    def test_indicator_one_means_traced(self):
        record = _record_with_series([("490", "1", "$aSome series")])

        assert parse_record(record)["series_traced"] is True

    def test_indicator_zero_means_not_traced(self):
        record = _record_with_series([("490", "0", "$aSome series")])

        assert parse_record(record)["series_traced"] is False

    def test_a_blank_indicator_is_not_guessed_at(self):
        """Blank indicators appear on older records.

        Reading one as either value would invent a claim the cataloger
        did not make.
        """
        record = _record_with_series([("490", " ", "$aSome series")])

        assert parse_record(record)["series_traced"] is None

    def test_tracing_is_reported_even_when_no_830_is_present(self):
        record = _record_with_series([("490", "1", "$aSome series")])
        parsed = parse_record(record)

        assert parsed["series_traced"] is True
        assert parsed["series_title"] == "Some series"


def _record_with(fields: list[tuple[str, str, str]]) -> mrrc.Record:
    """Build a record from ``(tag, indicator1, subfield string)`` triples."""
    parts = []
    for tag, ind1, subs in fields:
        body = "\n".join(
            f'    <subfield code="{sub[0]}">{sub[1:]}</subfield>'
            for sub in subs.split("$")
            if sub
        )
        parts.append(
            f'  <datafield tag="{tag}" ind1="{ind1}" ind2=" ">\n'
            f"{body}\n  </datafield>"
        )
    xml = (
        '<record xmlns="http://www.loc.gov/MARC21/slim">\n'
        "  <leader>00000nam a2200000 i 4500</leader>\n"
        '  <datafield tag="245" ind1="1" ind2="0">\n'
        '    <subfield code="a">A volume</subfield>\n'
        "  </datafield>\n" + "\n".join(parts) + "\n</record>"
    )
    return mrrc.xml_to_record(xml)


class TestUniformTitle:
    """The work a record is a manifestation of.

    For rabbinic and liturgical texts this is authority-controlled and
    exists to collocate a work across varying transcriptions, which is
    why it is the most reliable set signal in the surveyed corpus and
    more reliable the older the record is.
    """

    def test_130_names_the_work_and_its_part(self):
        record = _record_with(
            [("130", "0", "$aTalmud Bavli.$pPesahim.$lEnglish.")]
        )
        parsed = parse_record(record)

        assert parsed["uniform_title"] == {
            "work": "Talmud Bavli",
            "part_name": "Pesahim",
            "language": "English",
            "source": "130",
        }

    def test_the_part_can_be_a_number_as_well_as_a_name(self):
        record = _record_with([("130", "0", "$aTalmud Bavli.$nHelek 1.")])

        assert parse_record(record)["uniform_title"]["part_number"] == (
            "Helek 1"
        )

    def test_240_is_read_when_a_1XX_made_130_unavailable(self):
        record = _record_with([("240", "1", "$aMishnah berurah.")])
        parsed = parse_record(record)

        assert parsed["uniform_title"]["work"] == "Mishnah berurah"
        assert parsed["uniform_title"]["source"] == "240"

    def test_130_wins_when_a_record_somehow_carries_both(self):
        record = _record_with(
            [("130", "0", "$aFrom 130."), ("240", "1", "$aFrom 240.")]
        )

        assert parse_record(record)["uniform_title"]["source"] == "130"

    def test_a_record_without_one_says_so(self):
        assert parse_record(_record_with([]))["uniform_title"] is None


class TestRelatedWorks:
    """Works a record names besides the one it is.

    730 was the survey's biggest surprise: the most common set-bearing
    field after the title itself, and the way a compilation says what is
    inside it.
    """

    def test_730_carries_the_same_structure_as_130(self):
        record = _record_with(
            [("730", "0", "$aTalmud Bavli.$pSukkah.$kSelections.")]
        )
        works = parse_record(record)["related_works"]

        assert works == [
            {
                "work": "Talmud Bavli",
                "part_name": "Sukkah",
                "form": "Selections",
                "source": "730",
            }
        ]

    def test_every_730_is_read_not_only_the_first(self):
        record = _record_with(
            [
                ("730", "0", "$aMishnah.$pSanhedrin."),
                ("730", "0", "$aMishnah.$pMakkot."),
            ]
        )
        works = parse_record(record)["related_works"]

        assert [w["part_name"] for w in works] == ["Sanhedrin", "Makkot"]

    def test_a_name_title_entry_records_who_it_is_entered_under(self):
        record = _record_with([("700", "1", "$aRashi,$tPerush ʻal ha-Torah.")])
        works = parse_record(record)["related_works"]

        assert works == [
            {
                "work": "Perush ʻal ha-Torah",
                "entered_under": "Rashi",
                "source": "700$t",
            }
        ]

    def test_a_700_without_a_title_is_an_author_not_a_work(self):
        record = _record_with([("700", "1", "$aHerczeg, Yisrael Isser Zvi.")])

        assert parse_record(record)["related_works"] == []


class TestTitleAndSubtitle:
    """One catalog writes the mark between them and another leaves it out."""

    @pytest.mark.parametrize(
        "statement, title",
        [
            ("$aThe agent$ba novel /", "The agent : a novel /"),
            ("$aThe agent :$ba novel /", "The agent : a novel /"),
            ("$aThe agent$b: a novel", "The agent : a novel"),
            ("$aDer Agent =$bThe agent", "Der Agent = The agent"),
            ("$aSukkah ;$bBetsah", "Sukkah ; Betsah"),
            ("$aהסוכן :\u200f$bרומן", "הסוכן : רומן"),
            ("$aThe agent", "The agent"),
        ],
    )
    def test_a_mark_is_put_in_only_where_there_is_none(self, statement, title):
        assert parse_record(marc_record(("245", statement)))["title"] == title


class TestDirectionMarks:
    """The marks that steer text direction are invisible, and are read
    out of the title statement as they are out of headings."""

    @pytest.mark.parametrize(
        "statement, title",
        [
            # An embedding at the end, twice, and never closed.
            ('$a2 ניגוני חב"ד\u202a\u202a', '2 ניגוני חב"ד'),
            ("$aזכרון :\u200f$b\u200fהיעדר", "זכרון : היעדר"),
            ("$a\u2067ספר\u2069 התפילה", "ספר התפילה"),
            ("$a\u202eכתר\u202c", "כתר"),
        ],
    )
    def test_none_is_left_in_the_title(self, statement, title):
        assert parse_record(marc_record(("245", statement)))["title"] == title

    def test_none_is_left_in_the_statement_of_responsibility(self):
        parsed = parse_record(
            marc_record(("245", "$aשירים /$c\u202bיעקב צ' מאיר"))
        )
        assert parsed["statement_of_responsibility"] == "יעקב צ' מאיר"

    def test_none_is_left_in_the_part(self):
        parsed = parse_record(
            marc_record(("245", "$aתלמוד בבלי.$n\u200fחלק א\u200f,$pברכות"))
        )
        assert parsed["volume_part_number"] == "חלק א,"
        assert parsed["volume_part_title"] == "ברכות"

    def test_none_is_left_in_the_romanized_title(self):
        parsed = parse_record(
            marc_record(
                ("245", "$6880-01$aSefer ha-tefilah\u200e"),
                ("880", "$6245-01$aספר התפילה"),
            )
        )
        assert parsed["title"] == "ספר התפילה"
        assert parsed["title_romanized"] == "Sefer ha-tefilah"


class TestVariantTitles:
    """246, where NLI carries the other script.

    On more than half of NLI's records and a seventh of LC's. A reader
    looking only at 245 concludes the record has one script.
    """

    def test_the_variant_and_the_phrase_introducing_it_are_both_kept(self):
        record = _record_with([("246", "1", "$iבשער גם:$aערוך השלחן")])
        variants = parse_record(record)["variant_titles"]

        # The colon stays. $i is a phrase written to introduce the title
        # that follows it -- "on the title page also:" -- so the
        # punctuation is part of how it reads rather than ISBD
        # decoration on a value.
        assert variants == [{"title": "ערוך השלחן", "note": "בשער גם:"}]

    def test_a_variant_without_a_note_is_still_a_variant(self):
        record = _record_with([("246", "3", "$aArukh ha-shulhan")])

        assert parse_record(record)["variant_titles"] == [
            {"title": "Arukh ha-shulhan"}
        ]


class TestHostItem:
    """773, the analytic's pointer at the record it is part of."""

    def test_a_host_with_a_title_and_a_part(self):
        record = _record_with([("773", "0", "$tTalmud Bavli.$gv. 3")])

        assert parse_record(record)["host_item"] == {
            "title": "Talmud Bavli",
            "part": "v. 3",
        }

    def test_a_host_named_only_by_control_number(self):
        """Older analytics point at a catalog, not at a title.

        Eleven of the fifteen such entries in the surveyed corpus are on
        books published before 1970. The record says it belongs to
        something without saying what, and that is still evidence.
        """
        record = _record_with([("773", "1", "$w990010551080205171")])

        assert parse_record(record)["host_item"] == {
            "control_number": "990010551080205171"
        }

    def test_no_773_means_no_host(self):
        assert parse_record(_record_with([]))["host_item"] is None


class TestObsoleteSeriesStatementAndIssn:
    def test_440_stands_in_when_neither_490_nor_830_is_present(self):
        """440 generated its own added entry, so it stands with 830.

        One record in the surveyed corpus and none published before
        1970 -- it was valid from the late 1960s until 2008, so it
        belongs to a generation of catalogers rather than of books.
        """
        record = _record_with([("440", "0", "$aArtScroll series$vv. 2")])
        parsed = parse_record(record)

        assert parsed["series_title"] == "ArtScroll series"
        assert parsed["series_volume"] == "v. 2"

    def test_a_present_830_is_not_displaced_by_a_440(self):
        record = _record_with(
            [("830", " ", "$aAuthorized form."), ("440", "0", "$aOld form")]
        )

        assert parse_record(record)["series_title"] == "Authorized form."

    def test_the_series_issn_is_read_from_either_field(self):
        record = _record_with([("830", " ", "$aA series$x0075-4269")])

        assert parse_record(record)["series_issn"] == "0075-4269"

    def test_the_authorized_issn_is_preferred(self):
        record = _record_with(
            [
                ("490", "1", "$aA series$x1111-1111"),
                ("830", " ", "$aA series$x0075-4269"),
            ]
        )

        assert parse_record(record)["series_issn"] == "0075-4269"

    def test_no_issn_is_the_normal_case(self):
        record = _record_with([("490", "1", "$aA series")])

        assert parse_record(record)["series_issn"] is None


class TestOclcNumber:
    """035 $a, as WorldCat writes the number: its digits alone."""

    @pytest.mark.parametrize(
        "value",
        [
            "(OCoLC)1291697920",
            "(OCoLC)on1291697920",
            "on1291697920",
            " (OCoLC) on1291697920 ",
        ],
    )
    def test_a_long_number_loses_its_prefix(self, value):
        record = marc_record(("035", f"$a{value}"))
        assert parse_record(record)["oclc"] == "1291697920"

    @pytest.mark.parametrize(
        "value, number",
        [
            ("(OCoLC)ocm00012345", "12345"),
            ("ocm00012345", "12345"),
            ("(OCoLC)ocn123456789", "123456789"),
            ("ocn123456789", "123456789"),
            ("(OCoLC)00012345", "12345"),
        ],
    )
    def test_a_shorter_number_loses_its_padding_too(self, value, number):
        record = marc_record(("035", f"$a{value}"))
        assert parse_record(record)["oclc"] == number

    def test_another_systems_number_is_not_an_oclc_number(self):
        record = marc_record(
            ("035", "$a(DE-599)DNB840117906"),
            ("035", "$a(OCoLC)ocm00012345"),
        )
        assert parse_record(record)["oclc"] == "12345"

    @pytest.mark.parametrize(
        "value", ["(DE-599)DNB840117906", "(OCoLC)", "(OCoLC)M-ESTCN"]
    )
    def test_without_one_there_is_none(self, value):
        assert parse_record(marc_record(("035", f"$a{value}")))["oclc"] is None
