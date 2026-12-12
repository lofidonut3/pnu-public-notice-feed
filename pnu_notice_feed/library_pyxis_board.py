from __future__ import annotations

import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from .types import Attachment, Notice, Source

USER_AGENT = "PNUPublicNoticeFeed/0.1 (+https://github.com/pnu-public-notice-feed)"
LIBRARY_BASE_URL = "https://lib.pusan.ac.kr"
PYXIS_BASE_URL = f"{LIBRARY_BASE_URL}/pyxis-api/1"
OLD_FILE_PREFIX = f"{LIBRARY_BASE_URL}/attachments/BULLETIN/"
FILE_PREFIX = f"{LIBRARY_BASE_URL}/pyxis-api/attachments/BULLETIN/"


def fetch_library_pyxis_board(
    source: Source, limit: int, *, known_ids: set[str] | None = None
) -> list[Notice]:
    board_id = source.board_id or "2"
    api_url = f"{PYXIS_BASE_URL}/bulletin-boards/{board_id}/bulletins"

    def api_page(offset: int) -> dict:
        query = urlencode({"offset": offset, "max": limit, "sort": "dateCreated", "order": "desc"})
        return json.loads(_read(f"{api_url}?{query}", "application/json"))["data"]

    def website_page(offset: int) -> dict:
        # These are the public board's own paginator parameters.
        url = source.entry_url if not offset else f"{source.entry_url}?offset={offset}&max=20"
        return _page_from_html(_read(url, "text/html"), api_url, offset)

    try:
        rows = _collect_pages(api_page, limit, known_ids or set())
    except HTTPError as error:
        if error.code not in {403, 404, 410}:
            raise
        rows = _collect_pages(website_page, limit, known_ids or set())
    return [_to_notice(source, row) for row in rows]


def _read(url: str, accept: str) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8")


def _collect_pages(fetch_page, limit: int, known_ids: set[str]) -> list[dict]:
    collected: dict[str, dict] = {}
    offset = 0
    for _ in range(50):
        page = fetch_page(offset)
        rows = page["list"]
        total = page["totalCount"]
        if not isinstance(rows, list) or page["offset"] != offset or total < offset + len(rows):
            raise ValueError("Library board returned inconsistent pagination")
        if not rows and offset < total:
            raise ValueError("Library board returned an empty intermediate page")
        for row in rows:
            if row.get("isPrivate") or row.get("isPersonal"):
                continue
            notice_id = str(row["id"])
            if not row["id"] or not row.get("title") or notice_id in collected:
                raise ValueError("Library board returned an invalid or repeated notice")
            collected[notice_id] = row
        offset += len(rows)
        boundary_found = not known_ids or not known_ids.isdisjoint(collected)
        if boundary_found and (len(collected) >= limit or offset >= total):
            return list(collected.values()) if known_ids else list(collected.values())[:limit]
        if offset >= total:
            break
    raise ValueError("Library catch-up did not reach a previously collected notice")


class LibraryBoardHTML(HTMLParser):
    """Read the board's public Angular transfer state and displayed pagination."""

    def __init__(self) -> None:
        super().__init__()
        self.capture = ""
        self.state = ""
        self.page_range = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script" and fields.get("id") == "ng-state" and fields.get("type") == "application/json":
            self.capture = "script"
        elif tag == "div" and "mat-mdc-paginator-range-label" in fields.get("class", "").split():
            self.capture = "div"

    def handle_endtag(self, tag):
        if tag == self.capture:
            self.capture = ""

    def handle_data(self, data):
        if self.capture == "script":
            self.state += data
        elif self.capture == "div":
            self.page_range += data


def _page_from_html(html: str, api_url: str, offset: int) -> dict:
    parser = LibraryBoardHTML()
    parser.feed(html)
    # The website embeds both pinned and chronological lists under the same
    # endpoint. Match the chronological list against its visible total.
    displayed = re.search(r"\bof\s+([\d,]+)\s*$", parser.page_range)
    if not displayed or not parser.state:
        raise ValueError("Library website did not publish its notice list and pagination")
    total = int(displayed.group(1).replace(",", ""))
    candidates = []
    for cached in json.loads(parser.state).values():
        if not isinstance(cached, dict) or cached.get("u") != api_url or cached.get("s") != 200:
            continue
        payload = cached.get("b") or {}
        data = payload.get("data") or {}
        if payload.get("success") is True and data.get("offset") == offset and data.get("totalCount") == total:
            candidates.append(data)
    if not candidates or any(candidate != candidates[0] for candidate in candidates[1:]):
        raise ValueError("Library website did not identify an unambiguous chronological notice list")
    return candidates[0]


def notices_from_pyxis_payload(payload: dict, entry_url: str, limit: int) -> list[Notice]:
    rows = _rows_from_pyxis_payload(payload, limit)
    source = Source(
        id="",
        name="",
        adapter="library-pyxis-board",
        entry_url=entry_url,
    )
    return [_to_notice(source, row) for row in rows]


def _rows_from_pyxis_payload(payload: dict, limit: int) -> list[dict]:
    rows = payload.get("data", {}).get("list", [])
    if not isinstance(rows, list):
        return []
    return [row for row in rows[:limit] if isinstance(row, dict) and row.get("id")]


def _to_notice(source: Source, row: dict) -> Notice:
    notice_id = str(row["id"])
    title = str(row.get("title") or "").strip()
    published_at = _date(row.get("dateCreated"))
    attachments = [_attachment(item) for item in row.get("attachments", []) if item.get("logicalName")]
    return Notice(
        source_id=source.id,
        source_name=source.name,
        notice_id=f"{source.id}:{notice_id}" if source.id else notice_id,
        title=title,
        url=urljoin(source.entry_url.rstrip("/") + "/", notice_id),
        published_at=published_at,
        snippet=None,
        attachments=attachments,
        tags=source.tags,
        content_hash=_content_hash(title, published_at, attachments),
    )


def _attachment(item: dict) -> Attachment:
    name = str(item.get("logicalName") or "").strip()
    url = library_attachment_url(urljoin(LIBRARY_BASE_URL, str(item.get("originalImageUrl") or "")))
    return Attachment(
        name=name,
        url=url,
        type=_extension(name) or _type_from_media(str(item.get("fileType") or "")),
    )


def library_attachment_url(url: str) -> str:
    if url.startswith(OLD_FILE_PREFIX):
        return FILE_PREFIX + url.removeprefix(OLD_FILE_PREFIX)
    return url


def repair_library_attachments(pnu: dict) -> dict:
    if pnu.get("source_id") != "pnu-library-notices":
        return pnu
    attachments = []
    for item in pnu.get("attachments", []):
        attachment = dict(item)
        for key in ("url", "download_url"):
            if attachment.get(key):
                attachment[key] = library_attachment_url(attachment[key])
        attachments.append(attachment)
    if attachments == pnu.get("attachments", []):
        return pnu
    return {**pnu, "attachments": attachments}


def _date(value: object) -> str | None:
    if not value:
        return None
    text = str(value)
    return text[:10] if len(text) >= 10 else None


def _extension(name: str) -> str | None:
    if "." not in name:
        return None
    return name.rsplit(".", 1)[-1].lower()


def _type_from_media(media_type: str) -> str | None:
    if "hwp" in media_type:
        return "hwp"
    if "/" in media_type:
        return media_type.rsplit("/", 1)[-1].lower()
    return None


def _content_hash(title: str, published_at: str | None, attachments: list[Attachment]) -> str:
    # The file ID identifies the attachment across the website's routing change.
    # Keep its original hash representation to avoid link-only update events.
    files = [
        f"{item.name}\t{item.url.replace(FILE_PREFIX, OLD_FILE_PREFIX, 1)}"
        for item in attachments
    ]
    payload = "\n".join([title, published_at or "", *files])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
