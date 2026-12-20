"""What a catalog record says of people, subjects and publishers, read
from the MARC fields that hold them.

The fields are as the Library of Congress, the National Library of Israel
and the Deutsche Nationalbibliothek write them. The first two put the
punctuation between the parts of a heading in the data, for the most
part, and the last leaves it to be supplied.
"""

import pytest
from django.contrib.auth.models import User

from catalog.models import Author, Publisher, Series, Subject
from catalog.search import ensure_fts_table, index_record, search
from catalog.utils import strip_marc_punctuation
from ingest.authority import resolve_author
from ingest.views import _create_record_from_candidate
from sources.marc import parse_record
from tests.candidates import marc_record, named, published_by

TITLE = ("245", "$aSefer")


def _parsed(*fields):
    return parse_record(marc_record(TITLE, *fields))


def _names(*fields):
    return [author["name"] for author in _parsed(*fields)["authors"]]


class TestNamesInFull:
    @pytest.mark.parametrize(
        "field, name",
        [
            (
                "$aMenaḥem Mendel,$cof Kotsk,$d1787-1859.",
                "Menaḥem Mendel, of Kotsk, 1787-1859",
            ),
            (
                "$aLewis, C. S.$q(Clive Staples),$d1898-1963,$eauthor.",
                "Lewis, C. S. (Clive Staples), 1898-1963",
            ),
            (
                "$aPius$bXII,$cPope,$d1876-1958$9lat",
                "Pius XII, Pope, 1876-1958",
            ),
            ("$aJob$c(Biblical figure)", "Job (Biblical figure)"),
            ("$aBaneth, D. H.$d1893-1973$0(DE-588)1", None),
            ("$aAbraham$cBiblische Person$2gnd", "Abraham, Biblische Person"),
            ("$aHochhuth, Rolf$d1931-$eVerfasser", "Hochhuth, Rolf, 1931-"),
            ("$aGross, W. L.,$etranslator", "Gross, W. L."),
        ],
    )
    def test_a_person(self, field, name):
        assert _names(("100", field)) == [name or "Baneth, D. H., 1893-1973"]

    @pytest.mark.parametrize(
        "tag, field, name",
        [
            (
                "110",
                "$aIsrael.$bMiśrad ha-ḥinukh.",
                "Israel. Miśrad ha-ḥinukh",
            ),
            (
                "710",
                "$aEberhard Karls Universität Tübingen$bInstitutum Iudaicum",
                "Eberhard Karls Universität Tübingen. Institutum Iudaicum",
            ),
            ("710", "$aHabima$gMoskau", "Habima (Moskau)"),
            (
                "711",
                "$aVatican Council$n(2nd :$d1962-1965 :$cVatican City)",
                "Vatican Council (2nd : 1962-1965 : Vatican City)",
            ),
            (
                "111",
                "$aWorld Congress of Jewish Studies$n12$d1997$cJerusalem",
                "World Congress of Jewish Studies (12 : 1997 : Jerusalem)",
            ),
            (
                "710",
                (
                    "$aBritish Association for Jewish Studies."
                    "$bConference$d(2003 :$cDurham, England)"
                ),
                (
                    "British Association for Jewish Studies. Conference "
                    "(2003 : Durham, England)"
                ),
            ),
            # A code of the library's own, where the place of a meeting
            # goes.
            ("110", "$aארכיון היסטורי$cREI-KS$9heb", "ארכיון היסטורי"),
        ],
    )
    def test_an_organization_or_a_meeting(self, tag, field, name):
        assert _names((tag, field)) == [name]

    def test_the_title_of_a_work_is_not_part_of_the_name(self):
        assert _names(
            (
                "700",
                "$aMaimonides, Moses,$d1135-1204.$tMoreh nevukhim.$lHebrew",
            ),
            ("710", "$aBodleian Library.$kManuscript.$n2340"),
        ) == ["Maimonides, Moses, 1135-1204", "Bodleian Library"]

    def test_a_direction_mark_is_not_part_of_the_name(self):
        assert _names(
            ("100", "$a\u200fאבן עזרא, משה,\u200f$d\u200f1055-1140.")
        ) == ["אבן עזרא, משה, 1055-1140"]

    def test_an_accent_is_part_of_its_letter(self):
        assert _names(("100", "$aLu\u0308scher, Erich$d1937-")) == [
            "L\u00fcscher, Erich, 1937-"
        ]


class TestNamesOnARecord:
    def test_the_main_entry_comes_first_and_the_rest_in_order(self):
        assert _names(
            ("710", "$aMosad Byaliḳ."),
            ("700", "$aBaneth, D. H."),
            ("110", "$aIsrael."),
            ("700", "$aGold, Avie."),
        ) == ["Israel", "Mosad Byaliḳ", "Baneth, D. H.", "Gold, Avie"]

    def test_each_has_its_roles(self):
        parsed = _parsed(
            ("100", "$aHalevi, Judah,$eauthor."),
            ("700", "$aSlonimsky, Henry,$ewriter of introduction."),
            ("700", "$aHirschfeld, Hartwig,$4trl$4edt"),
            ("700", "$aBaneth, D. H."),
            ("710", "$aבית התפוצות$eגוף מנפיק"),
            ("711", "$aKongress.$eAusschuss.$jHerausgebendes Organ$4isb"),
        )
        assert parsed["authors"] == [
            named("Halevi, Judah", "", "aut"),
            named("Slonimsky, Henry", "", "win"),
            named("Hirschfeld, Hartwig", "", "trl", "edt"),
            named("Baneth, D. H."),
            named("בית התפוצות", "", "isb"),
            named("Kongress. Ausschuss", "", "isb"),
        ]

    def test_a_name_given_twice_has_both_roles(self):
        parsed = _parsed(
            ("700", "$aPick, S.,$eeditor."), ("700", "$aPick, S.,$eauthor.")
        )
        assert parsed["authors"] == [named("Pick, S.", "", "edt", "aut")]

    @pytest.mark.parametrize(
        "field",
        [
            "$aGross, William L.,$ecurrent owner",
            "$aGross, William L.,$eformer owner",
            "$aGross, William L.,$eבעלים נוכחיים",
            "$aHebraic Section Copy (Library of Congress)$5DLC",
            "$aMosad Byaliḳ,$epublisher.",
        ],
    )
    def test_owners_copies_and_publishers_are_left_out(self, field):
        assert _names(("700", field), ("710", field)) == []

    def test_an_owner_or_publisher_who_did_something_else_is_not(self):
        parsed = _parsed(
            ("700", "$aGross, W.,$eeditor,$ecurrent owner"),
            ("710", "$aYad Vashem,$4isb$4pbl"),
        )
        assert parsed["authors"] == [
            named("Gross, W.", "", "edt"),
            named("Yad Vashem", "", "isb", "pbl"),
        ]


class TestNamesInTwoScripts:
    LATIN = "$aShneur Zalman,$cof Lyady,$d1745-1812."
    HEBREW = "$aשניאור זלמן,$cמליאדי,$d1745-1812."
    BOTH = named(
        "שניאור זלמן, מליאדי, 1745-1812",
        "Shneur Zalman, of Lyady, 1745-1812",
    )

    @pytest.mark.parametrize(
        "first, other", [(LATIN, HEBREW), (HEBREW, LATIN)]
    )
    def test_its_own_script_is_the_name(self, first, other):
        parsed = _parsed(
            ("100", f"$6880-01{first}"), ("880", f"$6100-01/(2/r{other}")
        )
        assert parsed["authors"] == [self.BOTH]

    def test_an_880_belongs_to_the_field_it_numbers(self):
        parsed = _parsed(
            ("700", "$aBaneth, D. H."),
            ("700", "$6880-03$aLevin, Anat."),
            ("700", "$6880-02$aBachrach, Uriel."),
            ("880", "$6700-02/(2/r$aבכרך, אוריאל."),
            ("880", "$6700-03/(2/r$aלוין, ענת."),
        )
        assert parsed["authors"] == [
            named("Baneth, D. H."),
            named("לוין, ענת", "Levin, Anat"),
            named("בכרך, אוריאל", "Bachrach, Uriel"),
        ]

    def test_an_880_of_no_field_is_a_name_of_its_own(self):
        parsed = _parsed(
            ("700", "$aBaneth, D. H."), ("880", "$6700-00/(2/r$aלוין, ענת.")
        )
        assert parsed["authors"] == [
            named("Baneth, D. H."),
            named("לוין, ענת"),
        ]


class TestSubjects:
    @pytest.mark.parametrize(
        "tag, field, heading",
        [
            (
                "600",
                (
                    "$aMaimonides, Moses,$d1135-1204.$tMoreh nevukhim"
                    "$vCommentaries."
                ),
                "Maimonides, Moses, 1135-1204. Moreh nevukhim -- Commentaries",
            ),
            (
                "600",
                "$aWagner, Richard$d1813-1883$tDas Judentum in der Musik$2gnd",
                "Wagner, Richard, 1813-1883. Das Judentum in der Musik",
            ),
            (
                "610",
                "$aIsrael.$bTseva haganah le-Yiśraʼel$xOfficers$vBiography.",
                "Israel. Tseva haganah le-Yiśraʼel -- Officers -- Biography",
            ),
            (
                "611",
                "$aOlympic Games$n(20th :$d1972 :$cMunich, Germany)",
                "Olympic Games (20th : 1972 : Munich, Germany)",
            ),
            (
                "630",
                (
                    "$aBible.$pSamuel, 2nd$nXIII, 1-20$xCriticism, "
                    "interpretation, etc.$9lat$2nli"
                ),
                (
                    "Bible. Samuel, 2nd. XIII, 1-20 -- Criticism, "
                    "interpretation, etc."
                ),
            ),
            ("630", "$aBibel$pSamuel$n1-2$2gnd", "Bibel. Samuel. 1-2"),
            (
                "650",
                "$aAssimilation$gSoziologie$2gnd",
                "Assimilation (Soziologie)",
            ),
            (
                "651",
                "$aJerusalem$xHistory$ySiege, 1948.",
                "Jerusalem -- History -- Siege, 1948",
            ),
        ],
    )
    def test_each_kind_of_heading(self, tag, field, heading):
        assert _parsed((tag, field))["subjects"] == [heading]

    @pytest.mark.parametrize(
        "period",
        [
            ":z Geschichte",
            ":z Geschichte 1870 - 1938",
            ":z Geschichte 1985-1995",
        ],
    )
    def test_a_period_from_a_chain_of_subjects_is_not_one(self, period):
        assert _parsed(
            ("650 7", "$86\\p$0(DE-588)4061963-1$aUnternehmen$2gnd"),
            ("650 7", f"$818\\p$a{period}$2gnd"),
            ("650 7", "$aGeschichte$2gnd"),
        )["subjects"] == ["Unternehmen", "Geschichte"]

    def test_they_keep_the_catalogs_order(self):
        assert _parsed(
            ("650", "$aJewish law."),
            ("600", "$aMaimonides, Moses,$d1135-1204."),
            ("650", "$aJewish law$2fast"),
        )["subjects"] == ["Jewish law", "Maimonides, Moses, 1135-1204"]


class TestPublication:
    def test_a_copyright_date_ahead_of_it_is_passed_over(self):
        parsed = _parsed(
            ("264 4", "$c©2015"),
            ("264 3", "$aLeck :$bCPI,$c2016"),
            ("264 1", "$aMainz$aBerlin$bSchott$c[2015]"),
        )
        assert parsed["publishers"] == [
            published_by("Schott", "Mainz ; Berlin")
        ]
        assert (parsed["place"], parsed["date"]) == (
            "Mainz ; Berlin",
            "[2015]",
        )

    def test_it_comes_before_an_older_fields_shorter_version(self):
        parsed = _parsed(
            ("260", "$bCambridge University Press"),
            ("264 1", "$aCambridge :$bCambridge University Press,$c2005."),
        )
        assert parsed["place"] == "Cambridge :"
        assert parsed["date"] == "2005."

    def test_a_distributor_stands_where_there_is_nothing_else(self):
        parsed = _parsed(
            ("264 4", "$c©1998"), ("264 2", "$aBrooklyn, N.Y. :$bHaMafitz")
        )
        assert parsed["publishers"] == [
            published_by("HaMafitz", "Brooklyn, N.Y.")
        ]

    @pytest.mark.parametrize(
        "field, publishers",
        [
            (
                "$aYerushalayim :$bMiśrad ha-biṭaḥon :$bKarmel,$c1995.",
                [
                    published_by("Miśrad ha-biṭaḥon", "Yerushalayim"),
                    published_by("Karmel", "Yerushalayim"),
                ],
            ),
            (
                "$aNew York ;$aLondon :$bSchocken ;$aJerusalem :$bMagnes,",
                [
                    published_by("Schocken", "New York ; London"),
                    published_by("Magnes", "Jerusalem"),
                ],
            ),
            (
                "$bBehrman House, Inc.;$bBehrman House, Inc.",
                [published_by("Behrman House, Inc.")],
            ),
        ],
    )
    def test_each_publisher_has_its_place(self, field, publishers):
        assert _parsed(("260", field))["publishers"] == publishers

    def test_the_printed_statement_is_of_the_same_field(self):
        parsed = _parsed(
            ("264 2", "$6880-01$aBene Beraḳ :$bYefeh nof"),
            ("264 1", "$6880-02$aYerushalayim :$bKarmel,$c2005."),
            ("880 2", "$6264-01$aבני ברק :$bיפה נוף"),
            ("880 1", "$6264-02$aירושלים :$bכרמל,$c2005."),
        )
        assert parsed["publishers"] == [published_by("Karmel", "Yerushalayim")]
        assert parsed["publication_statement"] == "ירושלים : כרמל, 2005."

    def test_nothing_is_said_where_there_is_no_statement(self):
        parsed = _parsed()
        assert parsed["publishers"] == []
        assert parsed["place"] is parsed["date"] is None


class TestPlaceOrPublisherNotKnown:
    @pytest.mark.parametrize(
        "publisher",
        [
            "[s.n.],",
            "s.n.,",
            "s.n.],",
            ": s.n.],",
            "[S. n],",
            "[s. n.] @",
            "[s.n.?],",
            "[publisher not identified],",
            "Publisher not identified,",
            "[Name of publisher not identified],",
            "[publisher unknown],",
            "Unknown.",
            "[Verlag nicht ermittelbar]",
            "[o.V.]",
            "ohne Verlagsangabe",
            "[מוציא לאור לא ידוע],",
            "[חסר מוציא לאור].",
            "חסר.",
            "[חמו״ל],",
            'חמו"ל,',
            "[חמו/ל],",
            "\u200f[חמו״ל], \u200f",
            "[ḥ. mo. l.],",
            "[Ḥ. mo. l.],",
            "בלי שם המדפיס,",
            "[אפ״ג],",
            "[o. fg.],",
            "[S.l.]",
        ],
    )
    def test_no_publisher_is_read(self, publisher):
        parsed = _parsed(("260", f"$aHaifa :$b{publisher}$c1965."))
        assert parsed["publishers"] == []
        assert parsed["place"] == "Haifa :"

    @pytest.mark.parametrize(
        "place",
        [
            "[S.l.] :",
            "s.l.",
            "[s. l.] @",
            "[S.l. :",
            "[Place of publication not identified] :",
            "[place of production unknown],",
            "[Erscheinungsort nicht ermittelbar]",
            "[Entstehungsort nicht ermittelbar]",
            "ohne Ortsangabe",
            "[o.O.]",
            "[מקום ההוצאה לא ידוע] :",
            "[חסר מקום] :",
            'ח"מ :',
            "[ח.מ.],",
        ],
    )
    def test_no_place_is_read(self, place):
        parsed = _parsed(("264 1", f"$a{place}$bAMACOM$c1995"))
        assert parsed["place"] is None
        assert parsed["publishers"] == [published_by("AMACOM")]

    @pytest.mark.parametrize(
        "publisher",
        [
            "S.N. Adler",
            "T.S.N",
            "S.N.E.D",
            "O.V. Böhmert",
            "SN",
            "Memorial to the Unknown Jewish Martyr",
            "Orient & Okzident",
            "חמול",
            'שרון מו"ל למוסיקה',
            '[המו"ל]',
            "ח. מ. רבינוביץ",
            '[ח"מ]',
            "הוצאת ללא מילים",
            "[Yidish-bukh]",
        ],
    )
    def test_a_name_with_some_of_the_same_letters_is_kept(self, publisher):
        assert _parsed(("260", f"$aHaifa :$b{publisher},$c1965."))[
            "publishers"
        ] == [published_by(publisher, "Haifa")]

    @pytest.mark.parametrize(
        "place",
        [
            '[חמ"ד]',
            "[Israel?]",
            "San Luis Potosí, S.L.P.",
            "Oslo",
            "[New York]",
        ],
    )
    def test_a_place_with_some_of_the_same_letters_is_kept(self, place):
        assert _parsed(("260", f"$a{place} :$bKtav"))["publishers"] == [
            published_by("Ktav", place)
        ]

    def test_none_is_taken_from_the_manufacturer(self):
        parsed = _parsed(
            ("264 1", "$a[s. l.] @$b[s. n.] @$c1950"),
            ("264 3", "$aHeidelberg$bSchnellpressenfabrik"),
        )
        assert parsed["publishers"] == []
        assert parsed["place"] is None
        assert parsed["date"] == "1950"

    def test_the_rest_of_the_field_keeps_its_places(self):
        parsed = _parsed(
            (
                "260",
                (
                    "$aDimashq :$bDār al-Nibrās ;$a[S.l.] :$bDār Quṭaybah ;"
                    "$aParis :$b[s.n.] ;$aLondon :$bKtav,$c1980."
                ),
            )
        )
        assert parsed["place"] == "Dimashq ; Paris ; London :"
        assert parsed["publishers"] == [
            published_by("Dār al-Nibrās", "Dimashq"),
            published_by("Dār Quṭaybah"),
            published_by("Ktav", "London"),
        ]

    @pytest.mark.parametrize(
        "fields, statement",
        [
            (
                [("260", "$a[S.l. :$bs.n.],$c1980$e(Bogotá :$fColombia)")],
                "[S.l. : s.n.], 1980",
            ),
            (
                [("264 1", "$a[ישראל] :$b[מוציא לאור לא ידוע],$c2022.")],
                "[ישראל] : [מוציא לאור לא ידוע], 2022.",
            ),
            (
                [
                    ("260", "$6880-03$aBerlin :$b[ḥ. mo. l.],$c1925."),
                    ("880", "$6260-03/(2/r$aבערלין :$b[חמו״ל],$c1925."),
                ],
                "בערלין : [חמו״ל], 1925.",
            ),
        ],
        ids=["latin", "hebrew", "in both scripts"],
    )
    def test_the_statement_is_kept_as_the_catalog_gives_it(
        self, fields, statement
    ):
        assert _parsed(*fields)["publication_statement"] == statement


class TestBracketsAroundSeveralSubfields:
    @pytest.mark.parametrize(
        "field, place, publisher",
        [
            (
                "$a[London,$bBritons Pub. Co.]$c1965.",
                "[London]",
                "[Britons Pub. Co.]",
            ),
            (
                "$aCharlottenburg [Leipzig,$bDruck von C.W. Vollrath]$c1900.",
                "Charlottenburg [Leipzig]",
                "[Druck von C.W. Vollrath]",
            ),
            (
                "$a[Brooklyn, N.Y. :$bHaMafitz],$c1965.",
                "[Brooklyn, N.Y.]",
                "[HaMafitz]",
            ),
            (
                "$a(ירושלים :$bהמוסד לביטוח לאומי),$c[1980].",
                "ירושלים",
                "המוסד לביטוח לאומי",
            ),
            (
                "$aירושלים ; (תל אביב :$bדפוס עבודה),$c1925.",
                "ירושלים ; (תל אביב)",
                "דפוס עבודה",
            ),
            ("$a[תל-אביב] :$b(ראולי,$c1965).", "[תל-אביב]", "ראולי"),
            (
                "$aScranton (Pa.) :$bTemple [Israel],$c1965.",
                "Scranton (Pa.)",
                "Temple [Israel]",
            ),
        ],
    )
    def test_each_value_has_both_halves_or_neither(
        self, field, place, publisher
    ):
        parsed = _parsed(("260", field))
        assert parsed["publishers"] == [published_by(publisher, place)]
        assert strip_marc_punctuation(parsed["place"]) == place


@pytest.mark.django_db
class TestOnARecord:
    @pytest.fixture(autouse=True)
    def _index(self):
        ensure_fts_table()

    def _added(self, *fields):
        return _create_record_from_candidate(
            _parsed(*fields), User.objects.create_user("cataloger")
        )

    def test_everyone_and_every_publisher_is_kept(self):
        record = self._added(
            ("111", "$aWorld Congress of Jewish Studies$n12$d1997"),
            ("700", "$6880-01$aLevin, Anat,$eeditor."),
            ("880", "$6700-01/(2/r$aלוין, ענת."),
            ("260", "$aJerusalem :$bMagnes :$bWorld Union,$c2000."),
        )
        assert [
            (c.author.name, c.author.name_romanized, c.roles)
            for c in record.contributions.all()
        ] == [
            ("World Congress of Jewish Studies (12 : 1997)", "", []),
            ("לוין, ענת", "Levin, Anat", ["edt"]),
        ]
        assert [(p.name, p.place) for p in record.publishers.all()] == [
            ("Magnes", "Jerusalem"),
            ("World Union", "Jerusalem"),
        ]

    def test_what_is_not_known_is_no_heading(self):
        record = self._added(
            ("260", "$a[S.l. :$bs.n.],$c1980"),
            ("490 0", "$a ; 134"),
            ("650 7", "$a:z Geschichte$2gnd"),
        )
        assert record.place_of_publication == ""
        assert record.publication_statement == "[S.l. : s.n.], 1980"
        for model in (Publisher, Series, Subject):
            assert not model.objects.exists()

    def test_an_added_name_is_found_by_its_other_script(self):
        levin = Author.objects.create(
            name="לוין, ענת", name_romanized="Levin, Anat"
        )
        record = self._added(
            ("100", "$aBaneth, D. H."), ("700", "$aLevin, Anat.")
        )
        assert record.authors.last() == levin

    def test_two_people_of_one_name_are_two_authors(self):
        self._added(
            ("100", "$aMenaḥem Mendel,$cof Kotsk,$d1787-1859."),
            ("700", "$aMenaḥem Mendel,$cof Vitebsk,$d1730?-1788."),
        )
        assert Author.objects.count() == 2

    def test_a_book_is_found_under_a_variant_of_its_authors_name(self):
        author = Author.objects.create(name="Levin, Anat")
        record = self._added(("100", "$aLevin, Anat."))
        index_record(record)
        resolve_author("לוין, ענת", "Levin, Anat")
        author.refresh_from_db()
        assert author.variant_names == ["לוין, ענת"]
        assert [found for found, _ in search("לוין")] == [record.record_id]
