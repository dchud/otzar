"""Tests for the SRU client module.

All tests use mocked HTTP — no live server requests.
"""

import os
from unittest.mock import patch

import httpx
import pytest

from sources.cache import DEFAULT_TTL, EMPTY_TTL, ResponseCache
from sources.catalogs import Catalog
from sources.sru import (
    SRU_NS,
    SRUClient,
    SRUResult,
    build_sru_params,
    client_for,
    cql_value,
    read_answer,
)

# --- CQL query building ---


class TestBuildSRUParams:
    def test_defaults(self):
        params = build_sru_params("alma.title = Talmud")
        assert params["operation"] == "searchRetrieve"
        assert params["version"] == "1.1"
        assert params["query"] == "alma.title = Talmud"
        assert params["maximumRecords"] == "20"
        assert params["recordSchema"] == "marcxml"

    def test_custom_values(self):
        params = build_sru_params(
            "dc.title = test", version="1.2", max_records=5, record_schema="dc"
        )
        assert params["version"] == "1.2"
        assert params["maximumRecords"] == "5"
        assert params["recordSchema"] == "dc"


# --- NLI phrase quoting ---


# --- Values in a query ---


class TestCQLValue:
    @pytest.mark.parametrize(
        "value, quoted",
        [
            ("Talmud Bavli", '"Talmud Bavli"'),
            ('שו"ת', '"שו ת"'),
            ('Die "Hilchoth" des Maimonides', '"Die Hilchoth des Maimonides"'),
            ("Who is a Jew?", '"Who is a Jew"'),
            ("A* ^ B\\", '"A B"'),
            (" two\n lines ", '"two lines"'),
        ],
    )
    def test_only_words_are_sent(self, value, quoted):
        assert cql_value(value) == quoted


# --- Reading a response ---


def _response(body, prefix=""):
    """An SRU response, with the namespace prefixed or not, as catalogs
    differ on."""
    name = f"{prefix}:" if prefix else ""
    declared = f"xmlns:{prefix}" if prefix else "xmlns"
    return (
        f'<{name}searchRetrieveResponse {declared}="{SRU_NS}">'
        f"{body.replace('<~', '<' + name).replace('</~', '</' + name)}"
        f"</{name}searchRetrieveResponse>"
    )


# As each catalog words a query it cannot read.
NLI_REFUSAL = _response(
    '<~diagnostics><d:diagnostic xmlns:d="http://www.loc.gov/zing/srw/'
    'diagnostic/"><d:uri>200812</d:uri><d:message>Invalid query</d:message>'
    "</d:diagnostic></~diagnostics>"
)
LC_REFUSAL = _response(
    '<~diagnostics><d:diagnostic xmlns:d="http://www.loc.gov/zing/srw/'
    'diagnostic/"><d:uri>104</d:uri><d:details>104</d:details><d:message>'
    "Masking character not supported</d:message></d:diagnostic>"
    "</~diagnostics>",
    prefix="zs",
)
VIAF_REFUSAL = NLI_REFUSAL.replace(
    "<diagnostics>",
    "<numberOfRecords>0</numberOfRecords><diagnostics>",
)
WARNED = NLI_REFUSAL.replace(
    "<diagnostics>",
    "<numberOfRecords>4</numberOfRecords><diagnostics>",
)


class TestReadAnswer:
    @pytest.mark.parametrize(
        "count, ttl", [("0", EMPTY_TTL), (" 12 ", DEFAULT_TTL)]
    )
    @pytest.mark.parametrize("prefix", ["", "zs"])
    def test_a_count_is_an_answer(self, count, ttl, prefix):
        text = _response(
            f"<~numberOfRecords>{count}</~numberOfRecords>", prefix
        )
        assert read_answer(text) == (SRUResult(success=True, data=text), ttl)

    @pytest.mark.parametrize(
        "text, error",
        [
            (NLI_REFUSAL, "Invalid query"),
            (LC_REFUSAL, "Masking character not supported: 104"),
            (VIAF_REFUSAL, "Invalid query"),
        ],
    )
    def test_a_diagnostic_is_a_refusal(self, text, error):
        result, ttl = read_answer(text)
        assert result == SRUResult(success=False, error=error, refused=True)
        assert ttl is None

    def test_records_with_a_warning_are_used_and_not_remembered(self):
        result, ttl = read_answer(WARNED)
        assert result.success
        assert ttl is None

    @pytest.mark.parametrize(
        "text",
        [
            "Service unavailable",
            "",
            "<html><body>Down for maintenance</body></html>",
            _response("<~numberOfRecords></~numberOfRecords>"),
            _response(""),
        ],
    )
    def test_anything_else_is_no_answer(self, text):
        result, ttl = read_answer(text)
        assert not result.success
        assert not result.refused
        assert ttl is None

    def test_a_web_page_after_a_whole_response_is_cut_off(self):
        text = _response("<~numberOfRecords>3</~numberOfRecords>")
        assert read_answer(text + "<html><p>hello")[0].success


# --- SRUClient search ---

FAKE_REQUEST = httpx.Request("GET", "https://example.com/sru")

FAKE_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>1</numberOfRecords>
  <records>
    <record>
      <recordData>fake</recordData>
    </record>
  </records>
</searchRetrieveResponse>
"""


class TestSRUClientSearch:
    def _make_client(self, **kwargs):
        defaults = {
            "base_url": "https://example.com/sru",
            "request_delay": 0,
        }
        defaults.update(kwargs)
        return SRUClient(**defaults)

    @patch("sources.sru.httpx.get")
    def test_successful_search(self, mock_get):
        mock_response = httpx.Response(
            200, text=FAKE_XML, request=FAKE_REQUEST
        )
        mock_get.return_value = mock_response

        client = self._make_client()
        result = client.search("dc.title = test")

        assert result.success is True
        assert "<searchRetrieveResponse" in result.data
        assert result.error == ""

        # Verify params were passed correctly.
        _, kwargs = mock_get.call_args
        assert kwargs["params"]["operation"] == "searchRetrieve"

    @patch("sources.sru.httpx.get")
    def test_timeout_returns_error_result(self, mock_get):
        mock_get.side_effect = httpx.TimeoutException("timed out")

        client = self._make_client()
        result = client.search("dc.title = test")

        assert result.success is False
        assert "timed out" in result.error.lower()
        assert result.data == ""

    @patch("sources.sru.httpx.get")
    def test_it_waits_seconds_to_connect_and_longer_for_an_answer(
        self, mock_get
    ):
        mock_get.return_value = httpx.Response(
            200, text=FAKE_XML, request=FAKE_REQUEST
        )
        self._make_client().search("dc.title = test")
        timeout = mock_get.call_args.kwargs["timeout"]
        assert (timeout.connect, timeout.read) == (5, 30)

    @patch("sources.sru.httpx.get")
    def test_a_catalog_that_does_not_connect_says_so(self, mock_get):
        mock_get.side_effect = httpx.ConnectTimeout("timed out")
        result = self._make_client().search("dc.title = test")
        assert result == SRUResult(
            success=False, error="No connection within 5s"
        )

    @patch("sources.sru.httpx.get")
    def test_http_status_error(self, mock_get):
        mock_response = httpx.Response(500, text="Internal Server Error")
        mock_get.side_effect = httpx.HTTPStatusError(
            "server error",
            request=httpx.Request("GET", "https://example.com"),
            response=mock_response,
        )

        client = self._make_client()
        result = client.search("dc.title = test")

        assert result.success is False
        assert "500" in result.error

    @patch("sources.sru.httpx.get")
    def test_non_xml_response(self, mock_get):
        mock_response = httpx.Response(
            200, text="this is not xml", request=FAKE_REQUEST
        )
        mock_get.return_value = mock_response

        client = self._make_client()
        result = client.search("dc.title = test")

        assert result.success is False
        assert "not an SRU response" in result.error

    @patch("sources.sru.httpx.get")
    def test_connection_error(self, mock_get):
        mock_get.side_effect = httpx.ConnectError("connection refused")

        client = self._make_client()
        result = client.search("dc.title = test")

        assert result.success is False
        assert "error" in result.error.lower()


# --- Delay configuration ---


class TestDelayConfig:
    def test_explicit_delay(self):
        client = SRUClient(base_url="https://example.com", request_delay=5.0)
        assert client._get_delay() == 5.0

    def test_env_delay(self):
        client = SRUClient(base_url="https://example.com")
        with patch.dict("os.environ", {"SRU_REQUEST_DELAY": "7"}):
            assert client._get_delay() == 7.0

    def test_default_delay(self):
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("SRU_REQUEST_DELAY", None)
            client = SRUClient(base_url="https://example.com")
            assert client._get_delay() == 1.0


# --- The client for a catalog ---


class TestClientForACatalog:
    CATALOG = Catalog(
        code="TEST",
        name="Test Library",
        short="Test",
        url="https://example.com/sru",
        version="1.2",
        schema="MARC21-xml",
        isbn_index="test.isbn",
    )

    @pytest.fixture(autouse=True)
    def made_again(self):
        client_for.cache_clear()
        yield
        client_for.cache_clear()

    def test_asks_as_the_table_says(self):
        client = client_for(self.CATALOG)
        assert client.base_url == "https://example.com/sru"
        assert client.version == "1.2"
        assert client.record_schema == "MARC21-xml"

    def test_there_is_one_so_that_requests_wait_for_each_other(self):
        assert client_for(self.CATALOG) is client_for(self.CATALOG)

    def test_another_address_can_be_set(self, monkeypatch):
        monkeypatch.setenv("SRU_TEST_URL", "http://mirror.example.com")
        assert client_for(self.CATALOG).base_url == "http://mirror.example.com"


# --- SRUResult dataclass ---


class TestSRUResult:
    def test_success_result(self):
        r = SRUResult(success=True, data="<xml/>")
        assert r.success is True
        assert r.data == "<xml/>"
        assert r.error == ""

    def test_error_result(self):
        r = SRUResult(success=False, error="boom")
        assert r.success is False
        assert r.data == ""
        assert r.error == "boom"


# --- Response caching ---

FAKE_EMPTY_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
  <numberOfRecords>0</numberOfRecords>
  <records/>
</searchRetrieveResponse>
"""


def _ok(text=FAKE_XML):
    return httpx.Response(200, text=text, request=FAKE_REQUEST)


class TestSearchCaching:
    """A repeated identical search is answered from the cache.

    The cache sits inside ``search``, below the cascade, so the cascade
    needs no knowledge of it. Every test here runs against the per-test
    locmem cache installed by ``tests/conftest.py``.
    """

    def _make_client(self, **kwargs):
        defaults = {
            "base_url": "https://example.com/sru",
            "request_delay": 0,
        }
        defaults.update(kwargs)
        return SRUClient(**defaults)

    @patch("sources.sru.httpx.get")
    def test_second_identical_search_makes_no_request(self, mock_get):
        mock_get.return_value = _ok()
        client = self._make_client()

        first = client.search("dc.title = test")
        second = client.search("dc.title = test")

        assert mock_get.call_count == 1
        assert first.success is True
        assert second.success is True
        assert second.data == first.data

    @pytest.mark.disable_socket
    def test_cached_search_succeeds_with_the_network_blocked(self):
        """The second call could not reach the network even if it tried.

        The mock is out of scope by then, so anything other than a cache
        hit would open a real connection and pytest-socket would raise.
        """
        client = self._make_client()
        with patch("sources.sru.httpx.get", return_value=_ok()) as mock_get:
            client.search("dc.title = blocked")
            assert mock_get.call_count == 1

        result = client.search("dc.title = blocked")

        assert result.success is True
        assert "<searchRetrieveResponse" in result.data

    @patch("sources.sru.time.sleep")
    @patch("sources.sru.httpx.get")
    def test_cache_hit_skips_the_polite_delay(self, mock_get, mock_sleep):
        """The delay is politeness to the server; a hit contacts no
        server."""
        mock_get.return_value = _ok()
        client = self._make_client(request_delay=3)

        client.search("dc.title = polite")
        client.search("dc.title = polite")

        mock_sleep.assert_not_called()

    @patch("sources.sru.time.sleep")
    @patch("sources.sru.httpx.get")
    def test_requests_are_spaced_from_the_one_before(
        self, mock_get, mock_sleep
    ):
        mock_get.return_value = _ok()
        client = self._make_client(request_delay=3)

        client.search("dc.title = first")
        mock_sleep.assert_not_called()
        client.search("dc.title = second")
        client.search("dc.title = third")

        # Nothing slept here, so each wait is for all those before it.
        second, third = (call.args[0] for call in mock_sleep.call_args_list)
        assert 2 < second <= 3
        assert 5 < third <= 6

    @patch("sources.sru.httpx.get")
    def test_different_query_is_a_separate_entry(self, mock_get):
        mock_get.return_value = _ok()
        client = self._make_client()

        client.search("dc.title = one")
        client.search("dc.title = two")

        assert mock_get.call_count == 2

    @patch("sources.sru.httpx.get")
    def test_different_max_records_is_a_separate_entry(self, mock_get):
        """The key covers every request parameter, not just the query."""
        mock_get.return_value = _ok()
        client = self._make_client()

        client.search("dc.title = same", max_records=5)
        client.search("dc.title = same", max_records=20)

        assert mock_get.call_count == 2

    @patch("sources.sru.httpx.get")
    def test_different_endpoints_do_not_share_entries(self, mock_get):
        mock_get.return_value = _ok()
        nli = self._make_client(base_url="https://nli.example/sru")
        lc = self._make_client(base_url="https://lc.example/sru")

        nli.search("dc.title = shared")
        lc.search("dc.title = shared")

        assert mock_get.call_count == 2

    @patch("sources.sru.httpx.get")
    def test_timeout_is_not_cached(self, mock_get):
        """A transient outage must not be remembered for thirty days."""
        mock_get.side_effect = [httpx.TimeoutException("timed out"), _ok()]
        client = self._make_client()

        first = client.search("dc.title = flaky")
        second = client.search("dc.title = flaky")

        assert first.success is False
        assert second.success is True
        assert mock_get.call_count == 2

    @patch("sources.sru.httpx.get")
    def test_http_error_is_not_cached(self, mock_get):
        mock_get.side_effect = [
            httpx.HTTPStatusError(
                "server error",
                request=FAKE_REQUEST,
                response=httpx.Response(503, text="unavailable"),
            ),
            _ok(),
        ]
        client = self._make_client()

        assert client.search("dc.title = down").success is False
        assert client.search("dc.title = down").success is True
        assert mock_get.call_count == 2

    @pytest.mark.parametrize(
        "text",
        ["not xml", "<html><body>Down</body></html>", LC_REFUSAL],
    )
    @patch("sources.sru.httpx.get")
    def test_what_is_not_an_answer_is_not_cached(self, mock_get, text):
        mock_get.side_effect = [_ok(text), _ok()]
        client = self._make_client()

        assert not client.search("dc.title = flaky").success
        assert client.search("dc.title = flaky").success
        assert mock_get.call_count == 2

    @patch("sources.sru.httpx.get")
    def test_zero_record_response_is_cached(self, mock_get):
        """Misses are what make the cascade slow, so they get cached too."""
        mock_get.return_value = _ok(FAKE_EMPTY_XML)
        client = self._make_client()

        first = client.search("dc.title = nothing")
        second = client.search("dc.title = nothing")

        assert mock_get.call_count == 1
        assert first.success is True
        assert second.data == first.data

    @patch("sources.sru.httpx.get")
    def test_zero_record_response_uses_the_short_ttl(self, mock_get):
        mock_get.return_value = _ok(FAKE_EMPTY_XML)
        client = self._make_client()

        with patch.object(ResponseCache, "set", autospec=True) as mock_set:
            client.search("dc.title = nothing")

        assert mock_set.call_args.kwargs["ttl"] == EMPTY_TTL

    @patch("sources.sru.httpx.get")
    def test_response_with_records_uses_the_default_ttl(self, mock_get):
        mock_get.return_value = _ok()
        client = self._make_client()

        with patch.object(ResponseCache, "set", autospec=True) as mock_set:
            client.search("dc.title = something")

        assert mock_set.call_args.kwargs["ttl"] == DEFAULT_TTL
