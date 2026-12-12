import hashlib
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from pnu_notice_feed import library_pyxis_board as library
from pnu_notice_feed.library_pyxis_board import notices_from_pyxis_payload
from pnu_notice_feed.types import Source


def test_notices_from_pyxis_payload_extracts_attachments():
    payload = {
        "success": True,
        "data": {
            "list": [
                {
                    "id": 56924,
                    "title": "도서관 보조인력 공개채용 공고",
                    "dateCreated": "2026-06-01 09:06:57",
                    "attachments": [
                        {
                            "logicalName": "채용 공고.hwp",
                            "fileType": "application/haansofthwp",
                            "originalImageUrl": "/attachments/BULLETIN/file-id",
                        }
                    ],
                }
            ]
        },
    }

    notices = notices_from_pyxis_payload(payload, "https://lib.pusan.ac.kr/guide/notice", 10)

    assert len(notices) == 1
    assert notices[0].notice_id == "56924"
    assert notices[0].url == "https://lib.pusan.ac.kr/guide/notice/56924"
    assert notices[0].published_at == "2026-06-01"
    assert notices[0].attachments[0].name == "채용 공고.hwp"
    old_url = "https://lib.pusan.ac.kr/attachments/BULLETIN/file-id"
    assert notices[0].attachments[0].url == "https://lib.pusan.ac.kr/pyxis-api/attachments/BULLETIN/file-id"
    assert notices[0].content_hash == hashlib.sha256(
        f"도서관 보조인력 공개채용 공고\n2026-06-01\n채용 공고.hwp\t{old_url}".encode()
    ).hexdigest()


def test_public_listing_recovers_to_cached_boundary_beyond_first_page(monkeypatch):
    source = Source("library", "Library", "library-pyxis-board", "https://lib.pusan.ac.kr/guide/notice")
    archive_url = library.PYXIS_BASE_URL + "/bulletin-boards/2/bulletins"
    requests = []

    def fetch(url, accept):
        if accept == "application/json":
            raise HTTPError(url, 403, "Forbidden", None, None)
        offset = int(parse_qs(urlsplit(url).query).get("offset", [0])[0])
        requests.append(offset)
        def document(numbers, total, start):
            rows = [{"id": str(i), "title": f"Notice {i}"} for i in numbers]
            return {"u": archive_url, "s": 200, "b": {"success": True, "data": {
                "offset": start, "max": 20, "totalCount": total, "list": rows,
            }}}
        values = {"pinned": document([99], 1, 0), "board": document(range(offset+1, offset+21), 100, offset)}
        return (
            '<div class="mat-mdc-paginator-range-label">1 – 20 of 100</div>'
            '<script type="application/json" id="ng-state">' + json.dumps(values) + '</script>'
        )

    monkeypatch.setattr(library, "_read", fetch)
    notices = library.fetch_library_pyxis_board(source, 20, known_ids={"22"})
    assert requests == [0, 20]
    assert [n.notice_id for n in notices] == [f"library:{i}" for i in range(1, 41)]


def test_website_with_missing_or_ambiguous_notice_list_fails_closed():
    with pytest.raises(ValueError, match="notice list"):
        library._page_from_html("<html>Maintenance</html>", "https://lib.pusan.ac.kr/api", 0)


def test_missing_library_catchup_boundary_fails_closed():
    def page(offset):
        return {"offset": offset, "totalCount": 1, "list": [{"id": "new", "title": "New"}]}
    with pytest.raises(ValueError, match="previously collected"):
        library._collect_pages(page, 1, {"old"})
