"""Searching by a word's other spellings: those the rule joins, those on
the list, and the nearest ones when a search finds nothing."""

import pytest
from django.db import connection

from catalog import nearby, sounds, spellings
from catalog.models import Author, Publisher, Record, SpellingGroup
from catalog.search import (
    FTS_COLUMNS,
    FTS_TABLE,
    MAX_QUERY_WORDS,
    ensure_fts_table,
    find,
    index_record,
    other_spellings,
    read_query,
    reindex_records,
    search,
    search_records,
)


@pytest.fixture(autouse=True)
def index(db):
    ensure_fts_table()


@pytest.fixture
def only():
    """Puts these groups on the list, each a string of spellings, and
    takes off the ones a catalog starts with."""

    def put(*groups):
        SpellingGroup.objects.all().delete()
        return [
            SpellingGroup.objects.create(spellings="\n".join(group.split()))
            for group in groups
        ]

    return put


def _add(title, **fields):
    record = Record.objects.create(title=title, **fields)
    index_record(record)
    return record


def _titles(text):
    """The titles found with the words as typed, and those found by
    another spelling."""
    query = read_query(text)
    found = find(query)
    titles = dict(Record.objects.values_list("record_id", "title"))
    return (
        {titles[record_id] for record_id, _ in found.typed},
        {titles[record_id] for record_id, _ in found.others},
    )


class TestTheRule:
    def test_the_typed_word_is_found_before_its_other_spellings(self, only):
        only()
        # The second has the name many times over, which ranks it above
        # the first by weight alone.
        _add("A long title that has the name of Chaim in it once only")
        _add("Ḥayim Ḥayim Ḥayim")
        _add("Filler")
        assert [each.title for each in search_records("Chaim")] == [
            "A long title that has the name of Chaim in it once only",
            "Ḥayim Ḥayim Ḥayim",
        ]
        assert len(search("Chaim", limit=1)) == 1

    def test_a_word_is_still_found_by_its_first_letters(self):
        _add("Mishneh Torah")
        assert _titles("Mishn") == ({"Mishneh Torah"}, set())

    def test_several_words_each_in_any_spelling(self, only):
        only()
        for title in (
            "Chaim Soloveitchik",
            "Ḥayim Soloveitchik",
            "Haim Soloveytchik",
            "Chaim Grade",
        ):
            _add(title)
        assert _titles("Chaim Soloveitchik") == (
            {"Chaim Soloveitchik"},
            {"Ḥayim Soloveitchik", "Haim Soloveytchik"},
        )

    def test_words_in_quotation_marks_are_read_as_without_them(self):
        _add("Chaim Grade")
        _add("Grade, Ḥayim")
        assert _titles('"Chaim Grade"') == _titles("Chaim Grade")
        assert _titles("“Chaim Grade”") == (
            {"Chaim Grade"},
            {"Grade, Ḥayim"},
        )

    def test_tied_words_typed_tied_stay_next_to_each_other(self, only):
        only()
        for title in ("Yitsḥaḳ Ben-Tsevi", "Ben, son of Tsevi"):
            _add(title)
        assert _titles("Ben-Tzevi") == (set(), {"Yitsḥaḳ Ben-Tsevi"})

    @pytest.mark.parametrize(
        "typed, title",
        [
            ("An-ski", "The Dybbuk, by Ansky"),
            ("Ansky", "The Dybbuk, by An-ski"),
            ("Haschanah", "Rosh ha-Shanah"),
        ],
    )
    def test_tied_words_are_found_closed_up(self, only, typed, title):
        only()
        _add(title)
        assert _titles(typed) == (set(), {title})

    def test_a_number_has_no_other_spelling(self):
        record = Record.objects.create(title="The commentators' Bible")
        record.external_identifiers.create(
            identifier_type="ISBN", value="9780827609426"
        )
        index_record(record)
        for typed in ("978-0-8276-0942-6", "978 0 8276 0942 6"):
            assert _titles(typed) == ({"The commentators' Bible"}, set())


class TestHebrew:
    def test_a_doubled_letter_is_single(self, only):
        only()
        _add("ספריה")
        _add("ספרייה")
        assert _titles("ספריה") == ({"ספריה"}, {"ספרייה"})

    def test_the_list_applies_without_the_particle(self, only):
        only("חכמה חוכמה")
        _add("ספר החכמה")
        _add("חוכמה")
        assert _titles("חוכמה") == ({"חוכמה"}, {"ספר החכמה"})
        assert _titles("החוכמה")[1] >= {"ספר החכמה"}

    def test_one_script_does_not_find_the_other(self):
        _add("חיים")
        _add("Chaim")
        assert _titles("Chaim") == ({"Chaim"}, set())
        assert _titles("חיים") == ({"חיים"}, set())


class TestTheList:
    def test_any_spelling_in_a_group_finds_them_all(self, only):
        only("Shabbat Shabbos Sabbath")
        titles = {"Shabbat", "Shabbos", "Sabbath"}
        for title in titles:
            _add(title)
        for typed in titles:
            assert _titles(typed) == ({typed}, titles - {typed})

    def test_the_rule_applies_to_the_words_on_it(self, only):
        only("Mitzvot Mitzvos")
        _add("Sefer ha-Mitsṿes")
        _add("The book of mizvos")
        assert _titles("Mitzvot") == (set(), {"The book of mizvos"})

    def test_a_short_word_is_found_only_as_it_is_listed(self, only):
        only("Zvi Tsevi")
        for title in ("Zvi", "Tsevi", "Tzevi", "Tzvi"):
            _add(title)
        assert _titles("Zvi") == ({"Zvi"}, {"Tsevi", "Tzevi"})

    def test_a_group_holds_and_stops_at_the_next_search(self, only):
        _add("Shabbos")
        (group,) = only("Shabbat Shabbos")
        assert _titles("Shabbat") == (set(), {"Shabbos"})
        group.is_on = False
        group.save()
        assert _titles("Shabbat") == (set(), set())
        group.is_on = True
        group.spellings = "Shabbat\nSabbath"
        group.save()
        assert _titles("Shabbat") == (set(), set())

    def test_a_word_in_two_groups_is_searched_by_both(self, only):
        only("Moshe Moyshe", "Moshe Moses")
        for title in ("Moshe", "Moyshe", "Moses"):
            _add(title)
        assert _titles("Moshe") == ({"Moshe"}, {"Moyshe", "Moses"})
        assert _titles("Moses") == ({"Moses"}, {"Moshe"})

    def test_the_longest_search_there_is_with_every_word_listed(self, only):
        words = [
            f"Word{chr(97 + n % 26)}{chr(97 + n // 26)}" for n in range(64)
        ]
        only(*(" ".join(words[at : at + 8]) for at in range(0, 64, 8)))
        _add(" ".join(words))
        query = " ".join(words[:MAX_QUERY_WORDS])
        assert len(search(query)) == 1

    def test_spaces_and_empty_lines_do_no_harm(self):
        SpellingGroup.objects.all().delete()
        SpellingGroup.objects.create(spellings=" Shabbat \r\n\r\n?\nShabbos")
        assert spellings.listed() == {
            sounds.place("Shabbat"): {sounds.place("Shabbos"): None},
            sounds.place("Shabbos"): {sounds.place("Shabbat"): None},
        }


class TestTheGroupsACatalogStartsWith:
    def test_names_in_english_and_last_names_start_off(self):
        on = SpellingGroup.objects.filter(is_on=True)
        off = SpellingGroup.objects.filter(is_on=False)
        assert {group.kind for group in on} == {SpellingGroup.SPELLING}
        assert {group.kind for group in off} == {
            SpellingGroup.TRANSLATION,
            SpellingGroup.LAST_NAME,
        }

    def test_every_line_is_one_word_that_the_rule_does_not_join(self):
        groups = SpellingGroup.objects.all()
        assert groups
        for group in groups:
            places = [sounds.place(line) for line in group.lines]
            assert "" not in places, group
            assert len(set(places)) == len(places) > 1, group

    @pytest.mark.parametrize(
        "typed, title",
        [
            ("Shabbos", "Hilkhot Shabat"),
            ("Moshe", "Moyshe Kulbak"),
            ("Knesset", "Keneset Yiśraʼel"),
            ("Tanakh", "Tenakh"),
            ("Yisroel", "Erets Yiśraʼel"),
            ("Pesach", "Hagadah shel Pesah"),
            ("Bnei", "Bene Beraḳ"),
            ("Bris", "Berit milah"),
            ("Tisha B'Av", "Tishʻah be-Av"),
            ("Beis", "Bet"),
        ],
    )
    def test_what_they_find(self, typed, title):
        _add(title)
        expected = set() if title == "Bet" else {title}
        assert _titles(typed)[1] == expected

    def test_moses_is_not_moshe_until_its_group_is_on(self):
        _add("Moses")
        assert _titles("Moshe") == (set(), set())
        SpellingGroup.objects.filter(spellings="Moshe\nMoses").update(
            is_on=True
        )
        assert _titles("Moshe") == (set(), {"Moses"})


class TestWhatIsIndexed:
    def test_the_statement_of_responsibility_is_searched(self, only):
        only()
        _add("One", statement_of_responsibility="by Rabbi Chaim Levine")
        _add("Two", statement_of_responsibility="me-et Ḥayim Leṿin")
        assert _titles("Chaim") == ({"One"}, {"Two"})

    def test_a_name_an_author_is_also_known_by_is_as_good_as_the_name(
        self, only
    ):
        only()
        for name, variants in (
            ("Ḥayim ben Yitsḥaḳ", ["Chaim Volozhiner"]),
            ("Grade, Ḥayim", ["Grade, Khayim"]),
        ):
            record = _add(name)
            record.authors.add(
                Author.objects.create(name=name, variant_names=variants)
            )
            index_record(record)
        assert _titles("Chaim") == (
            {"Ḥayim ben Yitsḥaḳ"},
            {"Grade, Ḥayim"},
        )

    def test_an_edited_record_is_found_by_its_new_words_alone(self, only):
        only()
        record = _add("Ḥayim")
        assert _titles("Chaim") == (set(), {"Ḥayim"})
        record.title = "Yitsḥaḳ"
        record.save()
        index_record(record)
        assert _titles("Chaim") == (set(), set())
        assert _titles("Yitzchak") == (set(), {"Yitsḥaḳ"})

    def test_a_renamed_publisher_is_reindexed_on_its_records(self, only):
        only()
        publisher = Publisher.objects.create(name="Schocken")
        record = _add("Essays")
        record.publishers.add(publisher)
        publisher.name = "Mosad ha-Rav Ḳuḳ, Yitsḥaḳ"
        publisher.save()
        reindex_records([record.record_id])
        assert _titles("Yitzchak") == (set(), {"Essays"})

    def test_every_word_keeps_its_place_beside_it_as_written(self):
        record = _add("Ḥayim of 1923, ha-Leṿi")
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT sounds, written FROM {FTS_TABLE} "
                "WHERE record_id = %s",
                [record.record_id],
            )
            heard, written = cursor.fetchone()
        assert heard.split(" ") == [
            sounds.place("Chaim"),
            "0of",
            "01923",
            "0ha",
            sounds.place("Levi"),
            sounds.place("Halevi"),
        ]
        assert written.split(" ") == [
            "Ḥayim",
            "of",
            "1923",
            "ha",
            "Leṿi",
            "ha-Leṿi",
        ]

    def test_an_index_from_before_there_were_sounds_is_rebuilt(self, only):
        only()
        Record.objects.create(title="Ḥayim")
        older = [
            name
            for name in FTS_COLUMNS
            if name not in ("responsibility", "sounds", "written")
        ]
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE {FTS_TABLE}")
            cursor.execute(
                f"CREATE VIRTUAL TABLE {FTS_TABLE} USING "
                f"fts5({', '.join(older)})"
            )
        assert _titles("Chaim") == (set(), {"Ḥayim"})


def _others(text):
    query = read_query(text)
    return other_spellings(query, [each for each, _ in find(query).others])


class TestNamingTheSpellings:
    def test_the_commonest_comes_first_as_the_records_write_it(self, only):
        only()
        for title in ("Chaim", "Haim", "Ḥayim", "Ḥayim", "by ḥayim", "Haim"):
            _add(title)
        assert _others("Chaim") == ["Ḥayim", "Haim"]

    def test_accents_and_capitals_do_not_make_another_spelling(self, only):
        only()
        for title in ("Yitsḥaḳ", "YITSHAK", "Yitshak"):
            _add(title)
        assert len(_others("Yitzchak")) == 1

    def test_a_word_that_was_typed_is_not_named(self, only):
        only()
        _add("Ḥayim Soloveitchik")
        assert _others("Chaim Soloveitchik") == ["Ḥayim"]

    def test_tied_words_are_named_together(self, only):
        only()
        _add("The Dybbuk, by An-ski")
        assert _others("Ansky") == ["An-ski"]

    def test_a_character_read_as_two_words_names_the_word_found(self, only):
        only("Shabbat Shabbos")
        _add("2½ Shabbos lider")
        assert _others("shabbat") == ["Shabbos"]


def _offers(text):
    return [(offer.query, offer.count) for offer in nearby.offers(text)]


class TestTheNearestWords:
    @pytest.fixture(autouse=True)
    def books(self, index, only):
        only()
        for title in (
            "Bialystok yizkor book",
            "The Jews of Bialystok",
            "Białostoccy",
            "Vilna",
            "ניגונים",
        ):
            _add(title)

    def test_the_one_meant_is_offered_with_how_many_it_finds(self):
        assert _offers("Bialistok")[0] == ("Bialystok", 2)

    def test_the_other_words_are_kept(self):
        assert _offers("Bialistok yizkor") == [("Bialystok yizkor", 1)]

    def test_one_that_would_find_nothing_either_is_left_out(self):
        assert _offers("Bialistok Vilna") == []

    def test_in_hebrew_letters(self):
        assert _offers("נגונים") == [("ניגונים", 1)]

    @pytest.mark.parametrize("text", ["Xylophone", "Zq", "?!", "", "1923"])
    def test_nothing_is_offered_for_a_word_like_no_other(self, text):
        assert _offers(text) == []

    def test_words_the_catalog_has_get_no_offer(self):
        assert _offers("Bialystok Vilna") == []

    def test_a_word_after_a_character_read_as_two_words_is_offered(self):
        _add("2½ Zemirot")
        assert _offers("zemirat") == [("Zemirot", 1)]

    def test_a_word_with_no_spelling_in_the_index_is_not_offered(self):
        record = _add("Shire zemirot")
        # The sounds column has a word that the written column has not.
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {FTS_TABLE} SET written = 'Shire' "
                "WHERE record_id = %s",
                [record.record_id],
            )
        assert _offers("zemirat") == []
