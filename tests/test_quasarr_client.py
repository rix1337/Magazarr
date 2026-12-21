import base64

import pytest

from magazarr.quasarr_client import (
    USER_AGENT,
    QuasarrClient,
    QuasarrError,
    download_slot,
    parse_release_reference,
    release_reference,
)
from magazarr.utils import release_source


class Response:
    def __init__(self, data=None, status_code=200, reason="OK"):
        self._data = data
        self.status_code = status_code
        self.reason = reason

    def json(self):
        if self._data is None:
            raise ValueError("no body")
        return self._data

    def raise_for_status(self):
        pass


class Session:
    def __init__(self, handler):
        self.headers = {}
        self.calls = []
        self.handler = handler

    def request(self, method, url, headers=None, timeout=None, **kwargs):
        self.calls.append((method, url, headers, kwargs))
        return self.handler(method, url, kwargs)

    def get(self, url, params=None, timeout=None):
        self.calls.append(("LEGACY", url, None, {"params": params}))
        return self.handler("LEGACY", url, {"params": params})


def _client(handler):
    client = QuasarrClient("http://quasarr", "key")
    client.session = Session(handler)
    return client


def _release(idx, title, source="xx"):
    return {
        "id": f"r1.id{idx}",
        "title": title,
        "source": {"key": source},
        "size_bytes": 1234,
        "published_at": "2026-05-05T10:00:00Z",
    }


def _legacy_link(title, source):
    payload = f"{title}|https://site.invalid/x|12|pw|tt|{source}"
    encoded = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    return f"http://quasarr/download/?payload={encoded}"


def test_client_uses_magazarr_user_agent():
    client = QuasarrClient("http://quasarr", "key")

    assert client.session.headers["User-Agent"] == USER_AGENT
    assert USER_AGENT.startswith("Magazarr/")


def test_requests_send_the_key_in_a_header_not_the_url():
    client = _client(
        lambda m, u, kw: Response({"items": [], "has_more": False}),
    )

    client.search("Magazine", "7000")

    method, url, headers, kwargs = client.session.calls[0]
    assert (method, url) == ("GET", "http://quasarr/api/v1/releases")
    assert headers["X-Api-Key"] == "key"
    assert "apikey" not in kwargs["params"]
    assert kwargs["params"]["q"] == "Magazine"


def test_search_fetches_pages_until_has_more_is_false():
    pages = {
        0: ["Magazine Title Three May 2026", "Magazine Title Three April 2026"],
        2: ["Magazine Title Three March 2026", "Magazine Title Three Feb 2026"],
        4: ["Magazine Title Three January 2026"],
    }

    def handler(method, url, kwargs):
        offset = kwargs["params"]["offset"]
        items = [_release(offset + i, t) for i, t in enumerate(pages[offset])]
        return Response({"items": items, "has_more": offset < 4})

    client = _client(handler)
    results = client.search("Magazine Title Three", "7000", page_limit=2)

    assert [c[3]["params"]["offset"] for c in client.session.calls] == [0, 2, 4]
    assert len(results) == 5
    first = results[0]
    assert first.download_url == "ddl://xx/r1.id0"
    assert first.source == "xx"
    assert first.size_bytes == 1234
    assert first.pub_date == "Tue, 05 May 2026 10:00:00 +0000"


def test_unknown_size_and_missing_source_are_kept_unknown():
    item = {"id": "r1.abc", "title": "Magazine", "size_bytes": None, "source": None}
    client = _client(lambda m, u, kw: Response({"items": [item], "has_more": False}))

    [result] = client.search("Magazine", "7000")

    assert result.size_bytes == 0
    assert result.download_url == "ddl:///r1.abc"
    assert release_source(result.download_url) == ""


def test_release_reference_round_trip_and_source():
    reference = release_reference("r1.abc-_", "XX")

    assert parse_release_reference(reference) == ("xx", "r1.abc-_")
    assert release_source(reference) == "xx"
    assert release_source(_legacy_link("Magazine", "yy")) == "yy"
    assert parse_release_reference("http://quasarr/download/?payload=x") is None


def test_add_url_grabs_a_release_reference():
    def handler(method, url, kwargs):
        assert (method, url) == ("POST", "http://quasarr/api/v1/downloads")
        assert kwargs["json"] == {"release_id": "r1.abc", "download_category": "docs"}
        return Response({"download": {"id": "Quasarr_docs_1"}, "created": True}, 201)

    client = _client(handler)

    assert client.add_url("ddl://xx/r1.abc", "docs") == ["Quasarr_docs_1"]


def test_add_url_migrates_a_legacy_link_by_finding_the_release_again():
    def handler(method, url, kwargs):
        if method == "GET":
            assert kwargs["params"]["q"] == "Magazine May 2026"
            items = [
                _release(1, "Magazine May 2026", source="other"),
                _release(2, "Magazine May 2026", source="xx"),
            ]
            return Response({"items": items, "has_more": False})
        assert kwargs["json"]["release_id"] == "r1.id2"
        return Response({"download": {"id": "Quasarr_docs_2"}}, 201)

    client = _client(handler)

    assert client.add_url(_legacy_link("Magazine May 2026", "xx"), "docs") == [
        "Quasarr_docs_2"
    ]


def test_add_url_falls_back_to_legacy_endpoint_when_release_is_gone():
    def handler(method, url, kwargs):
        if method == "LEGACY":
            assert url == "http://quasarr/api"
            assert kwargs["params"]["mode"] == "addurl"
            return Response({"status": True, "nzo_ids": ["Quasarr_docs_3"]})
        return Response({"items": [], "has_more": False})

    client = _client(handler)

    assert client.add_url(_legacy_link("Gone", "xx"), "docs") == ["Quasarr_docs_3"]


def test_errors_use_the_ddl_error_envelope():
    body = {"error": {"code": "forbidden", "message": "Wrong API key"}}
    client = _client(lambda m, u, kw: Response(body, 403, "Forbidden"))

    with pytest.raises(QuasarrError, match="Wrong API key"):
        client.search("Magazine", "7000")


def test_missing_ddl_api_asks_for_a_quasarr_update():
    client = _client(lambda m, u, kw: Response(None, 404, "Not Found"))

    with pytest.raises(QuasarrError, match="Update Quasarr"):
        client.downloads()


def test_disconnected_downloader_never_reports_downloads_as_gone():
    data = {"items": [], "total": 0, "downloader_connected": False}
    client = _client(lambda m, u, kw: Response(data))

    with pytest.raises(QuasarrError):
        client.queue_and_history()


def test_downloads_split_into_active_and_finished_slots():
    items = [
        {
            "id": "Quasarr_docs_1",
            "title": "Magazine May 2026",
            "state": "downloading",
            "progress": {
                "total_bytes": 2097152,
                "downloaded_bytes": 1048576,
                "percent": 50.0,
                "eta_seconds": 75,
            },
        },
        {
            "id": "Quasarr_docs_2",
            "title": "Magazine April 2026",
            "state": "completed",
            "import_ready": True,
            "output_path": "/downloads/Magazine April 2026",
        },
        {
            "id": "Quasarr_docs_3",
            "title": "Magazine March 2026",
            "state": "failed",
            "error": {"code": "download_failed", "message": "Hoster offline"},
        },
        {
            "id": "Quasarr_docs_4",
            "title": "Magazine Feb 2026",
            "state": "awaiting_interaction",
            "interaction_required": True,
        },
    ]
    data = {"items": items, "total": 4, "downloader_connected": True}
    client = _client(lambda m, u, kw: Response(data))

    queue, history = client.queue_and_history()

    assert [s["nzo_id"] for s in queue] == ["Quasarr_docs_1", "Quasarr_docs_4"]
    assert [s["status"] for s in history] == ["Completed", "Failed"]
    assert queue[0]["mb"] == 2 and queue[0]["mbleft"] == 1
    assert queue[0]["timeleft"] == "0:01:15"
    assert queue[1]["type"] == "protected"
    assert history[0]["storage"] == "/downloads/Magazine April 2026"
    assert history[1]["fail_message"] == "Hoster offline"


def test_completed_without_import_ready_keeps_waiting():
    slot = download_slot({"id": "x", "state": "completed", "import_ready": False})

    assert slot["finished"] is False


def test_delete_treats_an_already_removed_download_as_deleted():
    body = {"error": {"code": "download_not_found", "message": "Unknown download"}}
    client = _client(lambda m, u, kw: Response(body, 404, "Not Found"))

    assert client.delete_package("Quasarr_docs_1") is True


def test_delete_reports_a_failed_removal():
    body = {"error": {"code": "removal_failed", "message": "Still there"}}
    client = _client(lambda m, u, kw: Response(body, 503, "Unavailable"))

    assert client.delete_package("Quasarr_docs_1") is False


def test_unknown_download_category_falls_back_to_quasarr_default():
    bodies = []

    def handler(method, url, kwargs):
        bodies.append(kwargs["json"])
        if "download_category" in kwargs["json"]:
            error = {"code": "unknown_category", "message": "Unknown category"}
            return Response({"error": error}, 400, "Bad Request")
        return Response({"download": {"id": "Quasarr_docs_1"}}, 201)

    client = _client(handler)

    assert client.add_url("ddl://xx/r1.abc", "custom") == ["Quasarr_docs_1"]
    assert bodies == [
        {"release_id": "r1.abc", "download_category": "custom"},
        {"release_id": "r1.abc"},
    ]
