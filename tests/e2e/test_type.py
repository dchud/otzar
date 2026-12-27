"""End-to-end tests for the type the catalog is set in.

The faces are served from the site, and Hebrew is sized against Latin
in the font itself, so the rule holds in running text, in lists and in
what a person types into a search box alike.
"""

import pytest
from playwright.sync_api import expect

from catalog.models import Record
from catalog.search import ensure_fts_table, index_record

HEBREW_TITLE = "תורה נביאים וכתובים"

# The faces, as the browser lists them once they have been used.
LOADED_FACES = """async () => {
  await document.fonts.ready;
  return [...document.fonts]
    .filter((face) => face.status === "loaded")
    .map((face) => ({
      family: face.family.replace(/"/g, ""),
      style: face.style,
      range: face.unicodeRange,
    }));
}"""

# Height of a Hebrew letter as a share of a Latin capital's, drawn in
# the catalog's sans family. He and H are both flat-topped letters
# that sit on the baseline, so their ink tops are their heights.
HEBREW_TO_CAPITAL = """async () => {
  await document.fonts.load('100px "Otzar Sans"', "Hה");
  const context = document.createElement("canvas").getContext("2d");
  context.font = '100px "Otzar Sans"';
  const top = (text) => context.measureText(text).actualBoundingBoxAscent;
  return top("ה") / top("H");
}"""


@pytest.fixture
def record_with_a_hebrew_title(db, staff_user):
    ensure_fts_table()
    record = Record.objects.create(
        title=HEBREW_TITLE,
        title_romanized="Torah, Neviʼim u-Khetuvim",
        language="heb",
        created_by=staff_user,
    )
    index_record(record)
    return record


def record_url(live_server, record):
    return f"{live_server.url}/catalog/{record.record_id}/{record.slug}/"


@pytest.mark.django_db(transaction=True)
class TestFaces:
    def test_the_faces_come_from_the_site(
        self, page, live_server, record_with_a_hebrew_title
    ):
        blocked = []

        def only_the_site(route, request):
            if request.url.startswith(live_server.url):
                route.continue_()
            else:
                blocked.append(request.url)
                route.abort("connectionfailed")

        page.route("**/*", only_the_site)
        page.goto(record_url(live_server, record_with_a_hebrew_title))
        faces = page.evaluate(LOADED_FACES)

        sans = [face for face in faces if face["family"] == "Otzar Sans"]
        assert any("U+590" in face["range"] for face in sans), faces
        assert any("U+590" not in face["range"] for face in sans), faces
        assert blocked == []

    def test_hebrew_stands_at_about_95_percent_of_latin_capitals(
        self, page, live_server
    ):
        page.goto(live_server.url)
        ratio = page.evaluate(HEBREW_TO_CAPITAL)
        assert 0.93 < ratio < 0.97, ratio

    def test_hebrew_typed_into_search_is_set_in_the_catalog_face(
        self, page, live_server
    ):
        page.goto(live_server.url)
        box = page.get_by_role("searchbox", name="Search the catalog")
        box.fill(HEBREW_TITLE)
        expect(box).to_have_value(HEBREW_TITLE)
        family = box.evaluate("(el) => getComputedStyle(el).fontFamily")
        assert family.startswith('"Otzar Sans"'), family
