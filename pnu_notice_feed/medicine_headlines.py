"""Public headline tabs displayed on the medical school's anonymous homepage."""
import json
import re
from datetime import date
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from .k2web_board import USER_AGENT, _content_hash, normalize_text
from .types import Notice, Source


def fetch_medicine_headlines(source: Source, limit: int, cached: dict[str, dict]) -> list[Notice]:
    home = source.entry_url
    with urlopen(Request(home, headers={"User-Agent": USER_AGENT}), timeout=20) as response:
        page = response.read().decode("utf-8")
    paths = set(re.findall(r"""url\s*:\s*["'](/recentBbs/medicine/\d+/getJsonRecentBbsList\.do)["']""", page))
    if len(paths) != 1:
        raise ValueError("Medicine homepage no longer identifies its public notice widget")
    request = Request(urljoin(home, paths.pop()), method="POST", data=b"", headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=20) as response:
        groups = json.load(response)
    return medicine_tab_notices(source, groups, limit, cached)


def medicine_tab_notices(source: Source, groups: list[dict], limit: int, cached: dict[str, dict]) -> list[Notice]:
    board = source.board_id
    prefix = f"/bbs/medicine/{board}/"
    tabs = [g for g in groups if urlparse(g.get("tabMoreUrl") or "").path == prefix + "artclList.do"]
    if len(tabs) != 1 or not tabs[0].get("bbsArtclList"):
        raise ValueError(f"Medicine homepage is missing public headlines for board {board}")
    notices = []
    for row in tabs[0]["bbsArtclList"][:limit]:
        number = str(row["artclSeq"])
        path = prefix + number + "/artclView.do"
        upstream = urlparse(row["artclViewUrl"])
        if not number.isdecimal() or upstream.path != path or upstream.netloc or upstream.scheme:
            raise ValueError("Medicine headline has an unexpected article link")
        item_id = f"{source.id}:{number}"
        url = urljoin(source.entry_url, path)
        title = normalize_text(row["sj"])
        previous = cached.get(item_id, {}).get("title", "")
        if previous and len(title) < len(previous) and previous.startswith(title) and len(row["sj"]) >= 50:
            title = previous
        published = date.fromisoformat(row["regDt"][:10]).isoformat()
        notices.append(Notice(
            source_id=source.id, source_name=source.name, notice_id=item_id, title=title,
            url=url, published_at=published, snippet=None, attachments=[], tags=source.tags,
            content_hash=_content_hash(title, published, url),
        ))
    return notices
