# -*- coding: utf-8 -*-
"""Quasarr client for the DDL API v1 (``/api/v1``).

Releases are stored as references (``ddl://<source>/<release_id>``) so the
source of a release stays known after the search. Rows written before the
DDL API carry Quasarr's legacy payload links; ``add_url`` still grabs those,
first by finding the same release again, then through the legacy endpoint.
"""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests

from magazarr.version import get_version

USER_AGENT = f"Magazarr/{get_version()}"
TIMEOUT = 30
SHORT_TIMEOUT = 5
SEARCH_PAGE_LIMIT = 100
DOWNLOAD_PAGE_LIMIT = 1000
API_PATH = "api/v1/"
REFERENCE_SCHEME = "ddl"
LEGACY_SEARCH_CATEGORY = "7000"
FINISHED_STATES = {"completed", "failed"}
STATE_LABELS = {
    "awaiting_interaction": "Needs CAPTCHA",
    "queued": "Queued",
    "downloading": "Downloading",
    "paused": "Paused",
    "extracting": "Extracting",
    "completed": "Completed",
    "failed": "Failed",
}


class QuasarrError(RuntimeError):
    """Quasarr answered with an error, or cannot work right now."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class QuasarrResult:
    title: str
    download_url: str
    pub_date: str
    size_bytes: int
    source: str


def release_reference(release_id: str, source: str = "") -> str:
    return f"{REFERENCE_SCHEME}://{quote(source or '', safe='')}/{release_id}"


def parse_release_reference(reference: str) -> tuple[str, str] | None:
    """(source, release_id) of a DDL reference, or None for anything else."""
    parsed = urlparse(str(reference or ""))
    if parsed.scheme != REFERENCE_SCHEME:
        return None
    release_id = parsed.path.lstrip("/")
    if not release_id:
        return None
    return parsed.netloc.casefold(), release_id


def legacy_payload_fields(reference: str) -> list[str]:
    """Fields of a legacy payload link: title|url|size|password|imdb|source."""
    payload = parse_qs(urlparse(str(reference or "")).query).get("payload", [""])[0]
    if not payload:
        return []
    try:
        return (
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            .decode("utf-8")
            .split("|")
        )
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return []


class QuasarrClient:
    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/") + "/"
        self.api_key = api_key
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    # -- transport -----------------------------------------------------

    def _request(self, method: str, path: str, timeout=None, **kwargs):
        response = self.session.request(
            method,
            urljoin(self.base_url, API_PATH + path),
            headers={"X-Api-Key": self.api_key, "Accept": "application/json"},
            timeout=timeout or TIMEOUT,
            **kwargs,
        )
        if response.status_code >= 400:
            raise QuasarrError(*_error_details(response))
        return response

    # -- releases ------------------------------------------------------

    def search(
        self,
        query: str,
        category: str,
        on_page=None,
        page_limit: int = SEARCH_PAGE_LIMIT,
    ) -> list[QuasarrResult]:
        results = []
        offset = 0
        while True:
            page, has_more = self.search_page(query, category, offset, page_limit)
            if on_page:
                on_page(offset, page)
            results.extend(page)
            if not has_more:
                return results
            offset += page_limit

    def search_page(
        self,
        query: str,
        category: str,
        offset: int = 0,
        limit: int = SEARCH_PAGE_LIMIT,
    ) -> tuple[list[QuasarrResult], bool]:
        params = {"category": category, "offset": offset, "limit": limit}
        if query:
            params["q"] = query
        data = self._request("GET", "releases", params=params).json()
        items = data.get("items") or []
        return [r for r in map(parse_release, items) if r], bool(data.get("has_more"))

    # -- downloads -----------------------------------------------------

    def add_url(self, reference: str, category: str) -> list[str]:
        """Grab a stored release reference; returns the Quasarr download IDs."""
        parsed = parse_release_reference(reference)
        if parsed:
            return [self.grab(parsed[1], category)]
        release_id = self._find_legacy_release(reference)
        if release_id:
            return [self.grab(release_id, category)]
        return self._legacy_add_url(reference, category)

    def grab(self, release_id: str, category: str) -> str:
        body = {"release_id": release_id}
        if category:
            body["download_category"] = category
        try:
            data = self._request("POST", "downloads", json=body).json()
        except QuasarrError as exc:
            if exc.code != "unknown_category":
                raise
            # The legacy API fell back to Magazarr's default category; so do we.
            data = self._request(
                "POST", "downloads", json={"release_id": release_id}
            ).json()
        download_id = str((data.get("download") or {}).get("id") or "")
        if not download_id:
            raise QuasarrError("Quasarr did not return a download id")
        return download_id

    def downloads(self, timeout: int | None = None) -> list[dict]:
        items: list[dict] = []
        offset = 0
        while True:
            data = self._request(
                "GET",
                "downloads",
                params={"offset": offset, "limit": DOWNLOAD_PAGE_LIMIT},
                timeout=timeout,
            ).json()
            if data.get("downloader_connected") is False:
                # The list is stale; never let callers treat downloads as gone.
                raise QuasarrError("Quasarr cannot reach JDownloader right now")
            page = data.get("items") or []
            items.extend(page)
            offset += len(page)
            if not page or offset >= int(data.get("total") or 0):
                break
        unique = {str(item.get("id")): item for item in items if item.get("id")}
        return list(unique.values())

    def queue_and_history(
        self, timeout: int | None = None
    ) -> tuple[list[dict], list[dict]]:
        """Downloads split into active and finished package slots."""
        queue, history = [], []
        for item in self.downloads(timeout=timeout):
            slot = download_slot(item)
            (history if slot["finished"] else queue).append(slot)
        return queue, history

    def queue(self, timeout: int | None = None) -> list[dict]:
        return self.queue_and_history(timeout)[0]

    def history(self, timeout: int | None = None) -> list[dict]:
        return self.queue_and_history(timeout)[1]

    def delete_package(self, package_id: str, title: str = "") -> bool:
        try:
            self._request("DELETE", f"downloads/{quote(str(package_id), safe='')}")
        except QuasarrError as exc:
            # Already gone is what a delete wants.
            return exc.code == "download_not_found"
        return True

    # -- legacy references ---------------------------------------------

    def _find_legacy_release(self, reference: str) -> str:
        fields = legacy_payload_fields(reference)
        title = fields[0].strip() if fields else ""
        if not title:
            return ""
        source = fields[5].strip().casefold() if len(fields) >= 6 else ""
        try:
            results = self.search(title, LEGACY_SEARCH_CATEGORY)
        except (QuasarrError, requests.RequestException):
            return ""
        for result in results:
            parsed = parse_release_reference(result.download_url)
            if not parsed or result.title.casefold() != title.casefold():
                continue
            if source and parsed[0] and parsed[0] != source:
                continue
            return parsed[1]
        return ""

    def _legacy_add_url(self, download_url: str, category: str) -> list[str]:
        response = self.session.get(
            urljoin(self.base_url, "api"),
            params={
                "mode": "addurl",
                "name": download_url,
                "cat": category,
                "apikey": self.api_key,
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("status"):
            return []
        return [str(item) for item in data.get("nzo_ids", []) if item]


def parse_release(item: dict) -> QuasarrResult | None:
    release_id = str(item.get("id") or "")
    title = str(item.get("title") or "").strip()
    if not release_id or not title:
        return None
    source = str((item.get("source") or {}).get("key") or "").casefold()
    return QuasarrResult(
        title=title,
        download_url=release_reference(release_id, source),
        pub_date=_rfc822(item.get("published_at")),
        size_bytes=int(item.get("size_bytes") or 0),
        source=source,
    )


def download_slot(item: dict) -> dict:
    """A DDL download as the package slot Magazarr tracks and shows."""
    state = str(item.get("state") or "").strip().lower()
    progress = item.get("progress") or {}
    error = item.get("error") or {}
    total = progress.get("total_bytes") or 0
    done = progress.get("downloaded_bytes") or 0
    finished = state == "failed" or (state == "completed" and item.get("import_ready"))
    return {
        "nzo_id": str(item.get("id") or ""),
        "name": str(item.get("title") or ""),
        "state": state,
        "status": STATE_LABELS.get(state, state.replace("_", " ").title()),
        "type": "protected" if item.get("interaction_required") else "",
        "finished": bool(finished),
        "storage": str(item.get("output_path") or ""),
        "fail_message": str(error.get("message") or ""),
        "percentage": progress.get("percent") or 0,
        "mb": total / 1048576,
        "mbleft": max(total - done, 0) / 1048576,
        "timeleft": _timeleft(progress.get("eta_seconds")),
    }


def _timeleft(seconds) -> str:
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"


def _rfc822(value) -> str:
    """Stored dates stay RFC 822, as Newznab gave them before the DDL API."""
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return format_datetime(parsed.astimezone(timezone.utc))


def _error_details(response) -> tuple[str, str]:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    if response.status_code == 404 and not error:
        return "Quasarr does not offer the DDL API at /api/v1. Update Quasarr.", ""
    code = error.get("code") or f"http_{response.status_code}"
    message = error.get("message") or response.reason or "Quasarr request failed"
    return f"{message} ({code})", code
