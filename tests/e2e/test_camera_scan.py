"""Reading an ISBN barcode with the camera, through a fake camera that
shows a barcode."""

from unittest.mock import patch

import pytest
from playwright.sync_api import expect

from catalog.search import ensure_fts_table
from ingest.models import ScanResult
from tests.candidates import answers
from tests.e2e.barcodes import write_barcode_video
from tests.e2e.conftest import login
from tests.e2e.test_ingest import MOCK_ISBN_RESULT
from tests.phones import phone_path

ISBN = "9780140449136"

# How long the barcode sent last has to be out of sight before it can be
# taken again, in static/js/barcode-scan.js.
GONE_AFTER_MS = 1000

# Keeps the page's time of each frame the barcode reader reads, so that
# a test can wait for the camera to have looked for a while rather than
# for a time that a loaded machine fills with fewer frames.
COUNT_FRAMES_READ = """() => {
  window.framesRead = [];
  const read = ZXingWASM.readBarcodes;
  ZXingWASM.readBarcodes = async (...args) => {
    const results = await read(...args);
    window.framesRead.push(performance.now());
    return results;
  };
}"""


@pytest.fixture
def camera(playwright, tmp_path):
    """Opens a page in a browser whose camera shows the barcode for ISBN,
    in a video ``write_barcode_video`` makes with what it is given."""
    browsers = []

    def open_page(**video):
        path = tmp_path / f"barcode-{len(browsers)}.y4m"
        write_barcode_video(path, ISBN, **video)
        browser = playwright.chromium.launch(
            args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-video-capture={path}",
            ]
        )
        browsers.append(browser)
        return browser.new_context().new_page()

    yield open_page
    for browser in browsers:
        browser.close()


@pytest.fixture
def camera_page(camera):
    """A page in a browser whose camera shows the barcode for ISBN."""
    return camera()


def lookups_sent(page):
    """The ISBNs *page* sends to be looked up, as it sends them."""
    sent = []
    page.on(
        "request",
        lambda request: (
            sent.append(request.post_data_json["isbn"])
            if request.method == "POST"
            and request.url.endswith("/ingest/isbn-lookup/")
            else None
        ),
    )
    return sent


@patch("ingest.views.isbn_lookup")
def test_the_camera_reads_a_barcode_and_looks_it_up(
    mock_lookup, camera_page, live_server, staff_user
):
    """Inside the guide box, a barcode is read, put in the ISBN field and
    looked up, with nothing fetched from another site."""
    mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
    ensure_fts_table()
    page = camera_page
    elsewhere = []
    page.on(
        "request",
        lambda request: (
            None
            if request.url.startswith(live_server.url)
            else elsewhere.append(request.url)
        ),
    )
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    page.get_by_role("button", name="Scan with the camera").click()

    expect(page.get_by_label("ISBN")).to_have_value(ISBN, timeout=15000)
    expect(
        page.get_by_text("The social life of information").first
    ).to_be_visible(timeout=10000)
    assert mock_lookup.call_args.args == (ISBN,)
    expect(
        page.get_by_role("button", name="Scan with the camera")
    ).to_be_visible()
    assert elsewhere == []


@patch("ingest.views.isbn_lookup")
def test_a_barcode_held_in_front_of_the_phone_is_sent_once(
    mock_lookup, camera_page, live_server, staff_user
):
    """The phone's camera starts again after each send, and finds the
    same barcode in front of it. It is not sent again."""
    mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
    ensure_fts_table()
    page = camera_page
    sent = lookups_sent(page)
    page.goto(live_server.url + phone_path(staff_user))
    page.evaluate(COUNT_FRAMES_READ)

    page.get_by_role("button", name="Scan with the camera").click()

    expect(page.get_by_text(f"Sent ISBN {ISBN} to the queue.")).to_be_visible(
        timeout=15000
    )
    expect(
        page.get_by_text(
            f"ISBN {ISBN} has been sent. Hold up the next barcode."
        )
    ).to_be_visible(timeout=10000)
    # The camera goes on reading the barcode for longer than one out of
    # sight takes to be forgotten. The frame before the last one counted
    # has been dealt with, sending and all, by the time the last is read.
    page.wait_for_function(
        "(after) => window.framesRead.filter((at) => at > after).length > 1",
        arg=page.evaluate("performance.now()") + GONE_AFTER_MS,
    )
    assert sent == [ISBN]
    assert ScanResult.objects.count() == 1


@patch("ingest.views.isbn_lookup")
def test_a_barcode_taken_away_and_shown_again_is_read_again(
    mock_lookup, camera, live_server, staff_user
):
    """Read again, the ISBN leads to the scan already in the queue."""
    mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
    ensure_fts_table()
    page = camera(frames=4, blank=4, rate=2)
    sent = lookups_sent(page)
    page.goto(live_server.url + phone_path(staff_user))

    page.get_by_role("button", name="Scan with the camera").click()

    expect(page.get_by_text(f"Sent ISBN {ISBN} to the queue.")).to_be_visible(
        timeout=15000
    )
    expect(
        page.get_by_text(
            f"ISBN {ISBN} is already waiting in the queue, so no second "
            "scan was made."
        )
    ).to_be_visible(timeout=20000)
    assert sent[:2] == [ISBN, ISBN]
    assert ScanResult.objects.count() == 1
    mock_lookup.assert_called_once()


# Chromium's fake camera has no light: its track lists no torch among
# its capabilities and refuses a constraint that asks for one. This
# makes every track say it has one and take the setting, as a phone's
# back camera does, so what can be checked is what the page does with
# a camera that has a light, not that the light comes on.
A_CAMERA_WITH_A_LIGHT = """
const capabilities = MediaStreamTrack.prototype.getCapabilities;
MediaStreamTrack.prototype.getCapabilities = function () {
  return { ...capabilities.call(this), torch: true };
};
const apply = MediaStreamTrack.prototype.applyConstraints;
MediaStreamTrack.prototype.applyConstraints = function (constraints) {
  const sets = (constraints && constraints.advanced) || [];
  if (sets.some((set) => "torch" in set)) return Promise.resolve();
  return apply.call(this, constraints);
};
"""


def test_a_camera_with_a_light_offers_to_turn_it_on_and_off(
    camera, live_server, staff_user
):
    page = camera(frames=0, blank=2)
    page.add_init_script(A_CAMERA_WITH_A_LIGHT)
    page.goto(live_server.url + phone_path(staff_user))

    page.get_by_role("button", name="Scan with the camera").click()

    light = page.get_by_role("button", name="Light")
    expect(light).to_be_visible(timeout=15000)
    expect(
        page.get_by_role("button", name="Light", pressed=False)
    ).to_be_visible()
    light.click()
    expect(
        page.get_by_role("button", name="Light", pressed=True)
    ).to_be_visible()
    light.click()
    expect(
        page.get_by_role("button", name="Light", pressed=False)
    ).to_be_visible()

    page.get_by_role("button", name="Stop scanning").click()
    expect(light).to_be_hidden()


def test_a_camera_without_a_light_offers_none(camera, live_server, staff_user):
    page = camera(frames=0, blank=2)
    page.goto(live_server.url + phone_path(staff_user))

    page.get_by_role("button", name="Scan with the camera").click()

    # Said once the camera is running and has been asked about a light.
    expect(page.get_by_text("Hold the barcode inside the box")).to_be_visible(
        timeout=15000
    )
    expect(page.get_by_role("button", name="Light")).to_be_hidden()


# Holds each call for the camera until the test answers it, as a person
# answers the browser's question whether this site may use the camera.
# The streams the browser hands over are kept, to see whether the page
# stops them.
ASK_BEFORE_THE_CAMERA = """
(() => {
  const open = navigator.mediaDevices.getUserMedia.bind(
    navigator.mediaDevices
  );
  const waiting = [];
  window.cameraAsked = 0;
  window.cameraStreams = [];
  window.answerTheCamera = () => waiting.shift()();
  navigator.mediaDevices.getUserMedia = (constraints) => {
    window.cameraAsked += 1;
    return new Promise((answer) => waiting.push(answer))
      .then(() => open(constraints))
      .then((stream) => {
        window.cameraStreams.push(stream);
        return stream;
      });
  };
})();
"""

STREAM_STOPPED = """
(n) => window.cameraStreams.length > n
  && window.cameraStreams[n].getTracks().every(
    (track) => track.readyState === "ended"
  )
"""


def test_stopping_while_the_browser_asks_for_the_camera_turns_it_off(
    camera_page, live_server, staff_user
):
    """Pressed before the camera is allowed, "Stop scanning" still
    turns off the camera the browser hands over once it is allowed."""
    page = camera_page
    page.add_init_script(script=ASK_BEFORE_THE_CAMERA)
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    page.get_by_role("button", name="Scan with the camera").click()
    page.wait_for_function("window.cameraAsked === 1")
    page.get_by_role("button", name="Stop scanning").click()
    page.evaluate("window.answerTheCamera()")

    page.wait_for_function(STREAM_STOPPED, arg=0)
    expect(
        page.get_by_role("button", name="Scan with the camera")
    ).to_be_visible()
    expect(page.get_by_role("button", name="Stop scanning")).to_be_hidden()


@patch("ingest.views.isbn_lookup")
def test_starting_again_while_the_browser_asks_uses_one_camera(
    mock_lookup, camera_page, live_server, staff_user
):
    """Stopped and started again before the first start is allowed: the
    barcode is read, and neither camera the browser hands over is left
    on."""
    mock_lookup.return_value = answers(MOCK_ISBN_RESULT)
    ensure_fts_table()
    page = camera_page
    page.add_init_script(script=ASK_BEFORE_THE_CAMERA)
    login(page, live_server)
    page.goto(f"{live_server.url}/ingest/scan/")

    page.get_by_role("button", name="Scan with the camera").click()
    page.wait_for_function("window.cameraAsked === 1")
    page.get_by_role("button", name="Stop scanning").click()
    page.get_by_role("button", name="Scan with the camera").click()
    page.wait_for_function("window.cameraAsked === 2")
    page.evaluate("window.answerTheCamera()")
    page.evaluate("window.answerTheCamera()")

    expect(page.get_by_label("ISBN")).to_have_value(ISBN, timeout=15000)
    page.wait_for_function(STREAM_STOPPED, arg=0)
    page.wait_for_function(STREAM_STOPPED, arg=1)
    assert mock_lookup.call_args.args == (ISBN,)
