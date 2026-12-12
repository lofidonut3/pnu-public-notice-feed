from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, replace
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

from .types import Notice, Source
from .html_dates import publication_date
from .plato_legacy_ids import LEGACY_BWIDS

USER_AGENT = "PNUPublicNoticeFeed/0.1 (+https://github.com/pnu-public-notice-feed)"


@dataclass(frozen=True)
class HtmlListNotice:
    notice_id: str
    title: str
    url: str
    published_at: str | None
    is_pinned: bool = False


def fetch_simple_html_board(source: Source, limit: int) -> list[Notice]:
    html_text = fetch_text(source.entry_url)
    return _to_notices(source, parse_simple_html_list(html_text, source.entry_url)[:limit])


def fetch_plato_ubboard(source: Source, limit: int, cached_items: dict[str, dict] | None = None) -> list[Notice]:
    home = fetch_text(source.entry_url)
    board_url = discover_plato_board(home, source.entry_url)
    board_id = parse_qs(urlparse(board_url).query)["id"][0]
    cached = cached_items or {}
    # The migration renumbered articles. Refresh all previously published
    # locators once, then page only until reaching a known non-pinned row.
    pending = {
        item_id for item_id, item in cached.items()
        if parse_qs(urlparse(item["url"]).query).get("id") == ["1"]
    } if board_id == "2624" else set()
    migrating = bool(pending)
    cutoff = max((item["_pnu"].get("published_at") or "" for item in cached.values()), default="")
    notices: dict[str, Notice] = {}
    page_url = board_url
    for number in range(1, 51):
        page = fetch_text(page_url)
        rows = parse_plato_ubboard_list(page, board_url)
        if not rows:
            raise ValueError("PLATO public board contains no recognized notice rows")
        known_boundary = False
        for row in rows:
            legacy = LEGACY_BWIDS.get(row.notice_id) if board_id == "2624" else None
            identity = legacy or row.notice_id
            item_id = f"{source.id}:{identity}"
            if migrating and not legacy and row.published_at and row.published_at < cutoff:
                continue
            notice = _to_notice(source, row)
            if legacy:
                original = urljoin(board_url, f"article.php?id=1&bwid={legacy}")
                notice = replace(
                    notice, notice_id=item_id,
                    content_hash=_content_hash(replace(row, url=original)),
                    detail_access={"original_detail_url": original},
                )
            notices[item_id] = notice
            pending.discard(item_id)
            known_boundary |= not row.is_pinned and item_id in cached

        if not cached or (migrating and not pending) or (not migrating and known_boundary):
            break
        next_url = plato_next_page(page, board_url, number + 1)
        if not next_url:
            if pending:
                raise ValueError("PLATO migration could not reconcile archived article IDs")
            if cached and not known_boundary:
                raise ValueError("PLATO public board ended before a known non-pinned notice")
            break
        page_url = next_url
    else:
        raise ValueError("PLATO catch-up exceeded 50 pages without a known boundary")
    result = list(notices.values())
    return result if cached else result[:limit]


def discover_plato_board(page: str, home: str) -> str:
    urls = {
        urljoin(home, html.unescape(href))
        for href, label in re.findall(r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', page, re.I | re.S)
        if normalize_text(label) == "공지사항"
    }
    valid = [
        url for url in urls
        if urlparse(url).netloc == urlparse(home).netloc and urlparse(url).scheme == "https"
        and urlparse(url).path == "/mod/ubboard/view.php"
        and re.fullmatch(r"id=\d+", urlparse(url).query)
    ]
    if len(valid) != 1:
        raise ValueError("PLATO homepage did not identify a unique official notice board")
    return valid[0]


def plato_next_page(page: str, board_url: str, number: int) -> str | None:
    board = urlparse(board_url)
    for href in re.findall(r'<a\b[^>]*\bhref=["\']([^"\']+)["\']', page, re.I):
        url = urlparse(urljoin(board_url, html.unescape(href)))
        if ((url.scheme, url.netloc, url.path) == (board.scheme, board.netloc, board.path)
                and parse_qs(url.query) == {**parse_qs(board.query), "page": [str(number)]}):
            return url.geturl()
    return None


def fetch_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=20) as response:
        encoding = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(encoding, errors="replace")


def parse_simple_html_list(html_text: str, base_url: str) -> list[HtmlListNotice]:
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", html_text, flags=re.I | re.S)
    notices: list[HtmlListNotice] = []
    seen: set[str] = set()
    for row in rows:
        link = re.search(
            r"<a\b[^>]*href=[\"']([^\"']*/boardview/(\d+)/(\d+)[^\"']*)[\"'][^>]*>(.*?)</a>",
            row,
            flags=re.I | re.S,
        )
        if not link:
            continue
        notice_id = f"{link.group(2)}-{link.group(3)}"
        title = normalize_text(link.group(4))
        if not title or notice_id in seen:
            continue
        seen.add(notice_id)
        notices.append(
            HtmlListNotice(
                notice_id=notice_id,
                title=title,
                url=urljoin(base_url, html.unescape(link.group(1))),
                published_at=_date_from_text(row),
            )
        )
    return notices


def parse_plato_ubboard_list(html_text: str, base_url: str) -> list[HtmlListNotice]:
    # New PLATO renders div.grid-row instead of the old table. Keep using
    # the article URL, row's own date and pin indicator in either layout.
    rows = re.split(r'<div\b(?=[^>]*\bclass=["\'][^"\']*\bgrid-row\b(?:\s|["\']))', html_text, flags=re.I)[1:]
    if not rows:
        rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", html_text, flags=re.I | re.S)
    notices: list[HtmlListNotice] = []
    seen: set[str] = set()
    for row in rows:
        link = re.search(
            r"<a\b[^>]*href=[\"']([^\"']*/mod/ubboard/article\.php\?[^\"']*bwid=(\d+)[^\"']*)[\"'][^>]*>(.*?)</a>",
            row,
            flags=re.I | re.S,
        )
        if not link:
            continue
        notice_id = link.group(2)
        title = normalize_text(link.group(3))
        href = urljoin(base_url, html.unescape(link.group(1)))
        parsed = urlparse(href)
        if (not title or notice_id in seen or parsed.netloc != urlparse(base_url).netloc
                or parsed.scheme != "https" or parsed.path != "/mod/ubboard/article.php"
                or parse_qs(parsed.query).get("id") != parse_qs(urlparse(base_url).query).get("id")):
            continue
        seen.add(notice_id)
        date_cell = re.search(r'\bgrid-cell-date\b[^>]*>\s*<span\b[^>]*>([^<]+)</span>', row)
        published_at = publication_date(f"<td>{date_cell[1]}</td>") if date_cell else _date_from_text(row)
        # Page and search parameters describe the list view, not the notice.
        query = parse_qs(parsed.query)
        identity_query = [(key, query[key][0]) for key in query if key in {"id", "bwid"}]
        href = parsed._replace(query=urlencode(identity_query), fragment="").geturl()
        notices.append(
            HtmlListNotice(
                notice_id=notice_id,
                title=title,
                url=href,
                published_at=published_at,
                is_pinned=bool(re.search(r'\b(?:row-fixed|grid-row-notice)\b', row.split(">", 1)[0])),
            )
        )
    return notices


def normalize_text(value: str) -> str:
    without_icons = re.sub(r"<img\b[^>]*>", " ", value, flags=re.I | re.S)
    without_tags = re.sub(r"<[^>]+>", " ", without_icons)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()


def _date_from_text(value: str) -> str | None:
    return publication_date(value)


def _to_notices(source: Source, items: list[HtmlListNotice]) -> list[Notice]:
    return [_to_notice(source, item) for item in items]


def _to_notice(source: Source, item: HtmlListNotice) -> Notice:
    return Notice(
        source_id=source.id,
        source_name=source.name,
        notice_id=f"{source.id}:{item.notice_id}",
        title=item.title,
        url=item.url,
        published_at=item.published_at,
        snippet=None,
        attachments=[],
        tags=source.tags,
        content_hash=_content_hash(item),
    )


def _content_hash(item: HtmlListNotice) -> str:
    parsed = urlparse(item.url)
    query = parse_qs(parsed.query)
    stable_url = parsed._replace(query="").geturl()
    stable_parts = [item.title, item.published_at or "", stable_url]
    for key in ("bwid", "id"):
        if query.get(key):
            stable_parts.append(f"{key}={query[key][0]}")
    return hashlib.sha256("\n".join(stable_parts).encode("utf-8")).hexdigest()
