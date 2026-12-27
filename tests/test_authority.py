"""Tests for authority matching and series workflow modules."""

import pytest

from catalog.models import Author, Record, Series, SeriesVolume
from ingest.authority import (
    find_author_matches,
    normalize_for_comparison,
    resolve_author,
    single_strong_match,
)
from ingest.series_workflow import (
    MOST_VOLUMES_ADDED,
    VolumeSpecRefused,
    create_series_volumes,
    detect_series_from_marc,
    find_matching_series,
)


class TestNormalizeForComparison:
    def test_strips_punctuation(self):
        assert normalize_for_comparison('Hello, "World"!') == "hello world!"

    def test_lowercases(self):
        assert normalize_for_comparison("FOO BAR") == "foo bar"

    def test_strips_hebrew_punctuation(self):
        assert normalize_for_comparison("שם׳ הכהן") == "שם הכהן"

    def test_collapses_whitespace(self):
        assert normalize_for_comparison("  foo   bar  ") == "foo bar"

    def test_an_accent_can_be_a_character_of_its_own(self):
        assert normalize_for_comparison(
            "Lu\u0308scher"
        ) == normalize_for_comparison("L\u00fcscher")

    def test_empty_string(self):
        assert normalize_for_comparison("") == ""

    def test_none_returns_empty(self):
        assert normalize_for_comparison(None) == ""


@pytest.mark.django_db
class TestFindAuthorMatchesExact:
    def test_exact_name_match(self):
        author = Author.objects.create(name="Rashi")
        matches = find_author_matches("Rashi")
        assert len(matches) == 1
        assert matches[0] == (author, "exact")

    def test_no_match(self):
        Author.objects.create(name="Rashi")
        matches = find_author_matches("Rambam")
        assert len(matches) == 0


@pytest.mark.django_db
class TestFindAuthorMatchesRomanized:
    def test_romanized_name_match(self):
        author = Author.objects.create(
            name="ר׳ שלמה יצחקי",
            name_romanized="Rashi",
        )
        matches = find_author_matches("other name", name_romanized="Rashi")
        assert len(matches) == 1
        assert matches[0] == (author, "romanized")


@pytest.mark.django_db
class TestFindAuthorMatchesVariant:
    def test_variant_name_match(self):
        author = Author.objects.create(
            name="Rashi",
            variant_names=["R. Shlomo Yitzhaki", "Shelomo Yishaki"],
        )
        matches = find_author_matches("R. Shlomo Yitzhaki")
        assert len(matches) == 1
        assert matches[0] == (author, "variant")

    def test_variant_match_normalized(self):
        """Variant matching ignores punctuation differences."""
        author = Author.objects.create(
            name="Some Author",
            variant_names=["Shlomo, Yitzhaki"],
        )
        matches = find_author_matches("Shlomo Yitzhaki")
        assert len(matches) == 1
        assert matches[0] == (author, "variant")


@pytest.mark.django_db
class TestFindAuthorNoMatches:
    def test_empty_input(self):
        assert find_author_matches("") == []

    def test_no_authors_in_db(self):
        assert find_author_matches("Rashi") == []


class TestDetectSeriesFromMarc:
    def test_with_series_info(self):
        parsed = {
            "title": "Book Title",
            "series_title": "Library of Jewish thought",
            "series_volume": "vol. 3",
        }
        result = detect_series_from_marc(parsed)
        assert result is not None
        assert result["series_title"] == "Library of Jewish thought"
        assert result["series_volume"] == "vol. 3"

    def test_without_series_info(self):
        parsed = {
            "title": "Book Title",
            "series_title": None,
            "series_volume": None,
        }
        result = detect_series_from_marc(parsed)
        assert result is None

    def test_empty_series_title(self):
        parsed = {
            "title": "Book",
            "series_title": "",
            "series_volume": "vol. 1",
        }
        assert detect_series_from_marc(parsed) is None

    def test_missing_keys(self):
        parsed = {"title": "Book"}
        assert detect_series_from_marc(parsed) is None


@pytest.mark.django_db
class TestFindMatchingSeries:
    def test_exact_match(self):
        series = Series.objects.create(title="Library of Jewish thought")
        result = find_matching_series("Library of Jewish thought")
        assert result == series

    def test_normalized_match(self):
        series = Series.objects.create(title="Library of Jewish thought")
        result = find_matching_series("Library of Jewish Thought")
        assert result == series

    def test_no_match(self):
        Series.objects.create(title="Library of Jewish thought")
        assert find_matching_series("Unrelated Series") is None

    def test_empty_title(self):
        assert find_matching_series("") is None


@pytest.mark.django_db
class TestCreateSeriesVolumes:
    """Volume positions and the gaps between them.

    Only a work-set gets them. A gap placeholder says a volume exists
    and the collection does not hold it, which is a claim about a set
    with a determinate extent.
    """

    @staticmethod
    def work_set(title="Test Series"):
        return Series.objects.create(title=title, kind=Series.KIND_WORK)

    def test_range_spec(self):
        series = self.work_set()
        created = create_series_volumes(series, "1-5")
        assert len(created) == 5
        assert SeriesVolume.objects.filter(series=series).count() == 5
        vol_nums = sorted(sv.volume_number for sv in created)
        assert vol_nums == ["1", "2", "3", "4", "5"]

    def test_all_n_spec(self):
        series = self.work_set()
        created = create_series_volumes(series, "all 3")
        assert len(created) == 3

    def test_list_spec(self):
        series = self.work_set()
        created = create_series_volumes(series, [1, 3, 7])
        assert len(created) == 3
        vol_nums = {sv.volume_number for sv in created}
        assert vol_nums == {"1", "3", "7"}

    def test_with_records_marks_held(self):
        series = self.work_set()
        record = Record.objects.create(title="Vol 2 Book")
        created = create_series_volumes(series, "1-3", records={"2": record})
        assert len(created) == 3
        vol2 = SeriesVolume.objects.get(series=series, volume_number="2")
        vol1 = SeriesVolume.objects.get(series=series, volume_number="1")
        assert vol2.held is True
        assert vol2.record == record
        assert vol1.held is False
        assert vol1.record is None

    def test_no_duplicate_volumes(self):
        series = self.work_set()
        create_series_volumes(series, "1-3")
        created2 = create_series_volumes(series, "1-5")
        # Only 4 and 5 should be new
        assert len(created2) == 2
        assert SeriesVolume.objects.filter(series=series).count() == 5

    def test_numbers_and_ranges_together(self):
        series = self.work_set()
        created = create_series_volumes(series, "1-3, 7, 9 - 10")
        assert [sv.volume_number for sv in created] == [
            "1",
            "2",
            "3",
            "7",
            "9",
            "10",
        ]

    def test_a_number_is_kept_as_it_is_read(self):
        series = self.work_set()
        created = create_series_volumes(series, "007")
        assert [sv.volume_number for sv in created] == ["7"]

    @pytest.mark.parametrize(
        "spec",
        ["abc", 'ח"א', "-3", "0", "1, abc", "5-1", "0-3", "all 0", "1.5"],
    )
    def test_anything_but_a_positive_number_is_refused(self, spec):
        series = self.work_set()
        with pytest.raises(VolumeSpecRefused):
            create_series_volumes(series, spec)
        assert not SeriesVolume.objects.filter(series=series).exists()

    @pytest.mark.parametrize(
        "spec",
        [
            "1-20000",
            "all 20000",
            f"1-{MOST_VOLUMES_ADDED}, {MOST_VOLUMES_ADDED + 1}",
        ],
    )
    def test_more_than_a_set_has_is_refused(self, spec):
        series = self.work_set()
        with pytest.raises(VolumeSpecRefused):
            create_series_volumes(series, spec)
        assert not SeriesVolume.objects.filter(series=series).exists()

    def test_the_most_at_once_are_added(self):
        series = self.work_set()
        created = create_series_volumes(series, f"all {MOST_VOLUMES_ADDED}")
        assert len(created) == MOST_VOLUMES_ADDED

    def test_a_publishers_series_gets_no_volumes(self):
        """Nobody is missing volume 3 of ArtScroll."""
        series = Series.objects.create(
            title="ArtScroll series", kind=Series.KIND_IMPRINT
        )

        assert create_series_volumes(series, "1-5") == []
        assert SeriesVolume.objects.filter(series=series).count() == 0


# The headings the catalogs give for one person. The Library of Congress
# and the National Library of Israel give both scripts where the book is
# in Hebrew, and one of them where it is not.
LATIN = "Shneur Zalman, of Lyady, 1745-1812"
HEBREW = "שניאור זלמן, מליאדי, 1745-1812"


@pytest.mark.django_db
class TestFindAuthorMatchesByEitherForm:
    """Either name a record gives can be either name an author has."""

    @pytest.mark.parametrize(
        "stored, kind",
        [
            ({"name": HEBREW}, "exact"),
            ({"name": LATIN}, "exact"),
            ({"name": "שניאור זלמן", "name_romanized": LATIN}, "romanized"),
            ({"name": "Zalman", "variant_names": [HEBREW]}, "variant"),
        ],
    )
    def test_a_record_in_two_scripts(self, stored, kind):
        author = Author.objects.create(**stored)
        assert find_author_matches(HEBREW, LATIN) == [(author, kind)]

    @pytest.mark.parametrize(
        "form, kind", [(HEBREW, "exact"), (LATIN, "romanized")]
    )
    def test_a_record_in_one_script(self, form, kind):
        author = Author.objects.create(name=HEBREW, name_romanized=LATIN)
        assert find_author_matches(form) == [(author, kind)]

    def test_the_strongest_match_comes_first(self):
        variant = Author.objects.create(
            name="Zalman, Shneur", variant_names=[HEBREW]
        )
        exact = Author.objects.create(name=HEBREW)
        matches = find_author_matches(HEBREW, LATIN)
        assert [author for author, _ in matches] == [exact, variant]

    def test_another_person_of_the_name_is_not_a_match(self):
        Author.objects.create(name="Menaḥem Mendel, of Vitebsk, 1730?-1788")
        assert find_author_matches("Menaḥem Mendel, of Kotsk, 1787-1859") == []


@pytest.mark.django_db
class TestSingleStrongMatch:
    def test_one_exact_match_is_strong(self):
        author = Author.objects.create(name=HEBREW)
        matches = find_author_matches(HEBREW, LATIN)
        assert single_strong_match(matches) == author

    def test_one_variant_match_is_not_strong(self):
        Author.objects.create(name=LATIN, variant_names=[HEBREW])
        assert single_strong_match(find_author_matches(HEBREW)) is None

    def test_several_matches_are_not_strong(self):
        Author.objects.create(name=HEBREW)
        Author.objects.create(name="Zalman, Shneur", name_romanized=LATIN)
        matches = find_author_matches(HEBREW, LATIN)
        assert len(matches) == 2
        assert single_strong_match(matches) is None

    def test_no_matches(self):
        assert single_strong_match([]) is None


@pytest.mark.django_db
class TestResolveAuthor:
    def test_a_new_author_has_both_names(self):
        author = resolve_author(HEBREW, LATIN)
        assert (author.name, author.name_romanized) == (HEBREW, LATIN)
        assert author.variant_names == []

    def test_names_in_other_scripts_are_romanized_too(self):
        author = resolve_author(
            "Бабель, И., 1894-1940", "Babelʹ, I., 1894-1940"
        )
        assert author.name_romanized == "Babelʹ, I., 1894-1940"

    def test_a_single_strong_match_is_reused(self):
        existing = Author.objects.create(name=HEBREW)
        assert resolve_author(HEBREW, LATIN) == existing
        assert Author.objects.count() == 1

    def test_an_ambiguous_match_is_not_taken_silently(self):
        Author.objects.create(name=LATIN, variant_names=[HEBREW])
        author = resolve_author(HEBREW)
        assert author.name == HEBREW
        assert Author.objects.count() == 2

    def test_an_explicit_choice_is_used(self):
        chosen = Author.objects.create(name="Zalman, Shneur")
        assert resolve_author(HEBREW, LATIN, chosen.pk) == chosen
        assert Author.objects.count() == 1

    def test_choosing_an_author_teaches_it_the_names(self):
        """The choice states that these headings are one person."""
        chosen = Author.objects.create(name="Zalman, Shneur")
        for _ in range(2):
            resolve_author(HEBREW, LATIN, chosen.pk)
        chosen.refresh_from_db()
        assert chosen.variant_names == [HEBREW, LATIN]

    def test_asking_for_a_new_author_overrides_a_strong_match(self):
        existing = Author.objects.create(name=HEBREW)
        assert resolve_author(HEBREW, LATIN, "new") != existing
        assert Author.objects.count() == 2

    def test_a_choice_that_no_longer_exists_falls_back_to_matching(self):
        existing = Author.objects.create(name=HEBREW)
        assert resolve_author(HEBREW, LATIN, existing.pk + 1000) == existing

    @pytest.mark.parametrize(
        "first, then",
        [
            ((HEBREW, LATIN), (LATIN,)),
            ((LATIN,), (HEBREW, LATIN)),
            ((HEBREW, LATIN), (HEBREW,)),
            ((HEBREW,), (HEBREW, LATIN)),
        ],
    )
    def test_one_person_from_two_records_is_one_author(self, first, then):
        assert resolve_author(*first) == resolve_author(*then)
        assert Author.objects.count() == 1
