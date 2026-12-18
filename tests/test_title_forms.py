"""Which form of a title a record leads with: the one in the item's own
script, with the one in Latin letters kept as its romanization.
"""

import importlib
from xml.sax.saxutils import escape

import mrrc
import pytest
from django.apps import apps

from catalog.models import Record
from sources.marc import parse_record

HEBREW = "ספר הכוזרי"
ROMANIZED = "Sefer ha-Kuzari"


def _record(*fields):
    """A MARC record of (tag, "$a..$b..") data fields."""
    datafields = "".join(
        f'<datafield tag="{tag}" ind1="1" ind2="0">'
        + "".join(
            f'<subfield code="{part[0]}">{escape(part[1:])}</subfield>'
            for part in content.split("$")[1:]
        )
        + "</datafield>"
        for tag, content in fields
    )
    return mrrc.xml_to_record(
        '<record xmlns="http://www.loc.gov/MARC21/slim">'
        "<leader>00000nam a2200000 i 4500</leader>"
        f"{datafields}</record>"
    )


def _titles(*fields):
    parsed = parse_record(_record(*fields))
    return parsed["title"], parsed["title_romanized"]


class TestLinked880:
    def test_the_880_is_the_title_where_the_245_is_romanized(self):
        assert _titles(
            ("245", f"$6880-01$a{ROMANIZED}"),
            ("880", f"$6245-01/(2/r$a{HEBREW}"),
        ) == (HEBREW, ROMANIZED)

    def test_the_245_is_the_title_where_the_880_is_romanized(self):
        assert _titles(
            ("245", f"$6880-01$a{HEBREW}"),
            ("880", f"$6245-01/(B$a{ROMANIZED}"),
        ) == (HEBREW, ROMANIZED)

    @pytest.mark.parametrize(
        ("original", "romanized"),
        [
            ("Война и мир", "Voĭna i mir"),
            ("廣州大典", "Guangzhou da dian"),
            ("ألف ليلة وليلة", "Alf laylah wa-laylah"),
        ],
    )
    def test_every_script_follows_the_same_rule(self, original, romanized):
        assert _titles(
            ("245", f"$6880-01$a{romanized}"),
            ("880", f"$6245-01$a{original}"),
        ) == (original, romanized)

    def test_a_parallel_title_in_both_forms_does_not_change_which_is_which(
        self,
    ):
        assert _titles(
            ("245", f"$6880-01$a{ROMANIZED} =$bThe Kuzari"),
            ("880", f"$6245-01$a{HEBREW} =$bThe Kuzari"),
        ) == (f"{HEBREW} = The Kuzari", f"{ROMANIZED} = The Kuzari")

    def test_a_greek_letter_in_a_romanized_title_does_not_outweigh_it(self):
        assert _titles(
            ("245", "$6880-01$aTeorii\ufe20a\ufe21 β-raspada"),
            ("880", "$6245-01$aТеория β-распада"),
        ) == ("Теория β-распада", "Teorii\ufe20a\ufe21 β-raspada")

    def test_two_forms_with_no_difference_in_script_give_no_romanization(
        self,
    ):
        assert _titles(
            ("245", "$6880-01$a2007 /"), ("880", "$6245-01$a2007 /")
        ) == ("2007 /", None)

    @pytest.mark.parametrize("holder", ["245", "880"])
    def test_a_part_only_one_field_has_is_kept(self, holder):
        """An English $c needs no second script, so one field has it."""
        c = "$cby Teacher Toby."
        parsed = parse_record(
            _record(
                ("245", f"$6880-01$a{ROMANIZED}{c * (holder == '245')}"),
                ("880", f"$6245-01$a{HEBREW}{c * (holder == '880')}"),
            )
        )
        assert parsed["title"] == HEBREW
        assert parsed["statement_of_responsibility"] == "by Teacher Toby."

    def test_the_title_statement_is_in_the_titles_script(self):
        parsed = parse_record(
            _record(
                ("245", "$6880-01$aMikraʼot$n1,$pBereshit /$cRashi."),
                ("880", "$6245-01$aמקראות$nא,$pבראשית /$cרש״י."),
            )
        )
        assert parsed["volume_part_number"] == "א,"
        assert parsed["volume_part_title"] == "בראשית /"
        assert parsed["statement_of_responsibility"] == "רש״י."


class TestNo880:
    def test_a_hebrew_title_is_not_its_own_romanization(self):
        assert _titles(("245", f"$a{HEBREW}")) == (HEBREW, None)

    def test_a_latin_title_has_no_romanization(self):
        assert _titles(("245", "$aDer Zauberberg")) == (
            "Der Zauberberg",
            None,
        )

    @pytest.mark.parametrize(
        "label",
        [
            "Transliterated title:",
            "Machine transliterated title:",
            "Title in Transliteration:",
        ],
    )
    def test_a_246_labelled_a_transliteration_is_the_romanization(self, label):
        assert _titles(
            ("245", f"$a{HEBREW}"), ("246", f"$i{label}$a{ROMANIZED}")
        ) == (HEBREW, ROMANIZED)

    @pytest.mark.parametrize("label", ["", "$iAdded title page:"])
    def test_any_other_246_is_not(self, label):
        assert _titles(
            ("245", f"$a{HEBREW}"), ("246", f"{label}$aThe Kuzari")
        ) == (HEBREW, None)

    def test_a_latin_title_takes_nothing_from_a_transliteration(self):
        """The label there is about the Hebrew title, held elsewhere."""
        assert _titles(
            ("245", "$aThe Kuzari"),
            ("246", f"$iTransliteration of Hebrew title:$a{ROMANIZED}"),
        ) == ("The Kuzari", None)

    def test_no_245_at_all(self):
        parsed = parse_record(_record(("500", "$aA note.")))
        assert parsed["title"] is None
        assert parsed["title_romanized"] is None


_migration = importlib.import_module("catalog.migrations.0014_title_by_script")


def _marc(*fields):
    """The same data fields as MARC-in-JSON, as a record stores them."""
    return {
        "leader": "00000nam a2200000 i 4500",
        "fields": [
            {
                tag: {
                    "ind1": "1",
                    "ind2": "0",
                    "subfields": [
                        {part[0]: part[1:]} for part in content.split("$")[1:]
                    ],
                }
            }
            for tag, content in fields
        ],
    }


LC_FIELDS = (
    ("245", f"$6880-01$a{ROMANIZED} /$cYehudah ha-Leṿi."),
    ("880", f"$6245-01/(2/r$a{HEBREW} /\u200f$cיהודה הלוי."),
)


@pytest.mark.django_db
class TestReadingStoredTitlesAgain:
    def _read_again(self, **values):
        record = Record.objects.create(**values)
        _migration.read_titles_by_script(apps, None)
        record.refresh_from_db()
        return record

    def test_a_romanized_title_changes_places_with_the_880(self):
        record = self._read_again(
            title=ROMANIZED,
            title_romanized=f"{HEBREW} /\u200f",
            statement_of_responsibility="Yehudah ha-Leṿi",
            source_marc=_marc(*LC_FIELDS),
        )
        assert record.title == HEBREW
        assert record.title_romanized == ROMANIZED
        assert record.statement_of_responsibility == "יהודה הלוי"
        assert record.slug == "sefer-ha-kuzari"

    def test_a_responsibility_only_the_245_has_is_kept(self):
        record = self._read_again(
            title=ROMANIZED,
            title_romanized=HEBREW,
            statement_of_responsibility="by Teacher Toby",
            source_marc=_marc(
                ("245", f"$6880-01$a{ROMANIZED} /$cby Teacher Toby."),
                ("880", f"$6245-01$a{HEBREW}."),
            ),
        )
        assert record.title == HEBREW
        assert record.statement_of_responsibility == "by Teacher Toby"

    def test_a_repeated_title_is_dropped(self):
        record = self._read_again(
            title=HEBREW,
            title_romanized=HEBREW,
            source_marc=_marc(("245", f"$a{HEBREW}.")),
        )
        assert record.title == HEBREW
        assert record.title_romanized == ""

    def test_a_labelled_246_takes_the_repeated_titles_place(self):
        record = self._read_again(
            title=HEBREW,
            title_romanized=HEBREW,
            source_marc=_marc(
                ("245", f"$a{HEBREW}"),
                ("246", f"$iTransliterated title:$a{ROMANIZED}"),
            ),
        )
        assert record.title_romanized == ROMANIZED

    def test_a_title_a_cataloger_changed_is_left_alone(self):
        record = self._read_again(
            title="The Kuzari",
            title_romanized=HEBREW,
            statement_of_responsibility="Yehudah ha-Leṿi",
            source_marc=_marc(*LC_FIELDS),
        )
        assert record.title == "The Kuzari"
        assert record.title_romanized == HEBREW
        assert record.statement_of_responsibility == "Yehudah ha-Leṿi"

    def test_a_slug_set_by_hand_is_left_alone(self):
        record = self._read_again(
            title=ROMANIZED,
            title_romanized=HEBREW,
            statement_of_responsibility="Yehudah ha-Leṿi",
            slug="kuzari",
            source_marc=_marc(*LC_FIELDS),
        )
        assert record.title == HEBREW
        assert record.slug == "kuzari"

    def test_a_record_entered_by_hand_is_left_alone(self):
        record = self._read_again(title=HEBREW, title_romanized=HEBREW)
        assert record.title_romanized == HEBREW
