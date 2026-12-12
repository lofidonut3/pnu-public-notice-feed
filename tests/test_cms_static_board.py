import pytest

from pnu_notice_feed.cms_static_board import (
    ListItem,
    fetch_cms_listing,
    parse_cms_detail,
    parse_cms_list,
    should_fetch_cms_detail,
)
from pnu_notice_feed.generator import PublicSource, fetch_source_with_retries


def _cms_source():
    return PublicSource(
        id="board", name="Board", adapter="pusan-cms-static-board",
        official_url="https://example.test/Board.do?mCode=MN103",
        category="recruitment_notice", poll_interval_minutes=60,
        public_only=True, tags=[],
    )


def _row(seq, pinned=False):
    row_class = 'class="isnotice"' if pinned else ""
    return (
        f'<tr {row_class}><td class="subject"><a href="?mode=view&board_seq={seq}">'
        f'Notice {seq}</a></td><td class="date">2026-06-02</td></tr>'
    )


def test_unchanged_cms_list_validates_without_refetching_fresh_details(monkeypatch):
    source = _cms_source()
    cached = {"board:101": _cached_item("board:101", "Notice 101", "2026-06-02")}
    pages = {source.official_url: _row(101)}
    monkeypatch.setattr("pnu_notice_feed.cms_static_board.fetch_text", pages.__getitem__)
    assert fetch_source_with_retries(source, 80, cached, "2026-06-04T07:00:00+09:00", 1) == []
    pages[source.official_url] = "<html>Maintenance</html>"
    with pytest.raises(ValueError, match="no notice rows"):
        fetch_source_with_retries(source, 80, cached, "2026-06-04T08:00:00+09:00", 1)


def test_cms_resume_follows_published_next_page_until_known_regular_row(monkeypatch):
    source = _cms_source().to_adapter_source()
    next_url = source.entry_url + "&page=2"
    pages = {
        source.entry_url: _row(900, pinned=True) + _row(104) + _row(103)
        + '<a class="afterpage hidden" href="?mCode=MN103&amp;page=2">2</a>',
        next_url: _row(900, pinned=True) + _row(102) + _row(101) + _row(99),
    }
    monkeypatch.setattr("pnu_notice_feed.cms_static_board.fetch_text", pages.__getitem__)
    rows = fetch_cms_listing(source, 2, {"board:900", "board:101"})
    assert [row.notice_id for row in rows] == ["900", "104", "103", "102", "101"]
    pages[next_url] = _row(102)
    with pytest.raises(ValueError, match="previously observed"):
        fetch_cms_listing(source, 2, {"board:101"})


def test_cms_maintenance_detail_does_not_overwrite_cached_metadata(monkeypatch):
    source = _cms_source()
    pages = {
        source.official_url: _row(101),
        "https://example.test/Board.do?mode=view&board_seq=101": "<html>Maintenance</html>",
    }
    monkeypatch.setattr("pnu_notice_feed.cms_static_board.fetch_text", pages.__getitem__)
    cached = {"board:101": _cached_item("board:101", "Previous title", "2026-06-02")}
    with pytest.raises(ValueError, match="detail page contains no notice metadata"):
        fetch_source_with_retries(source, 80, cached, "2026-06-04T07:00:00+09:00", 1)


def test_parse_cms_list_extracts_notice_rows():
    html = """
    <table><tbody>
      <tr class="child_1 isnotice">
        <td class="num">공지</td>
        <td class="subject">
          <p class="stitle">
            <a href="?mgr_seq=3&mode=view&mgr_seq=3&board_seq=1509224">
              <strong>짧은 제목...</strong>
            </a>
            <img class="isFileIcon" alt="'긴 제목 전체'의 첨부파일" />
          </p>
        </td>
        <td class="writer">황*수</td>
        <td class="date">2026-06-02</td>
        <td class="cnt">148</td>
      </tr>
    </tbody></table>
    """

    items = parse_cms_list(
        html,
        "https://www.pusan.ac.kr/kor/CMS/Board/PopupBoard.do?mgr_seq=3&mode=list",
    )

    assert len(items) == 1
    assert items[0].notice_id == "1509224"
    assert items[0].title == "긴 제목 전체"
    assert items[0].published_at == "2026-06-02"
    assert items[0].url.endswith("board_seq=1509224")


def test_parse_cms_list_extracts_normal_rows_without_class():
    html = """
    <table><tbody>
      <tr>
        <td class="num">1</td>
        <td class="subject">
          <p class="stitle">
            <a href="?mgr_seq=3&mode=view&mgr_seq=3&board_seq=1509234">
              일반 공지 제목
            </a>
          </p>
        </td>
        <td class="writer">홍*동</td>
        <td class="date">2026-06-02</td>
        <td class="cnt">10</td>
      </tr>
    </tbody></table>
    """

    items = parse_cms_list(
        html,
        "https://www.pusan.ac.kr/kor/CMS/Board/PopupBoard.do?mgr_seq=3&mode=list",
    )

    assert len(items) == 1
    assert items[0].notice_id == "1509234"
    assert items[0].title == "일반 공지 제목"


def test_parse_cms_detail_extracts_title_snippet_and_attachments():
    html = """
    <div class="board-view-title">
      <h4 class="vtitle">공지 상세 제목</h4>
      <div class="vtitle-winfo">작성자 홍*동 작성일자 2026-06-02</div>
    </div>
    <div class="board-view-contents">
      <div id="boardContents">
        <p>첫 문장입니다.</p>
        <p>둘째 문장입니다.</p>
      </div>
    </div>
    <ul class="board-view-filelist">
      <li>
        <a href="/kor/ajx_json/UploadMgr/downloadRun.do?qcode=abc">
          첨부파일.pdf (257KB)
        </a>
      </li>
    </ul>
    """

    detail = parse_cms_detail(html, "https://www.pusan.ac.kr/kor/CMS/Board/PopupBoard.do")

    assert detail.title == "공지 상세 제목"
    assert detail.snippet == "첫 문장입니다. 둘째 문장입니다."
    assert len(detail.attachments) == 1
    assert detail.attachments[0].name == "첨부파일.pdf (257KB)"
    assert detail.attachments[0].type == "pdf"


def test_cms_detail_revalidation_fetches_new_notice():
    item = _list_item("1509234", "새 공지", "2026-06-02")

    assert should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=None,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=0,
    )


def test_cms_detail_revalidation_fetches_when_list_metadata_changed():
    item = _list_item("1509234", "수정된 제목", "2026-06-02")
    cached_item = _cached_item("pnu-main-notice:1509234", "이전 제목", "2026-06-02")

    assert should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=cached_item,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=20,
    )


def test_cms_detail_revalidation_fetches_top_item_when_ttl_expired():
    item = _list_item("1509234", "공지", "2026-06-02")
    missing_timestamp_item = _cached_item(
        "pnu-main-notice:1509234",
        "공지",
        "2026-06-02",
        detail_checked_at=None,
    )
    cached_item = _cached_item(
        "pnu-main-notice:1509234",
        "공지",
        "2026-06-02",
        detail_checked_at="2026-06-04T00:00:00+09:00",
    )

    assert should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=cached_item,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=0,
    )
    assert should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=missing_timestamp_item,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=0,
    )


def test_cms_detail_revalidation_skips_fresh_top_item_and_old_window_item():
    item = _list_item("1509234", "공지", "2026-06-02")
    fresh_cached_item = _cached_item(
        "pnu-main-notice:1509234",
        "공지",
        "2026-06-02",
        detail_checked_at="2026-06-04T06:00:00+09:00",
    )
    stale_cached_item = _cached_item(
        "pnu-main-notice:1509234",
        "공지",
        "2026-06-02",
        detail_checked_at="2026-06-03T00:00:00+09:00",
    )

    assert not should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=fresh_cached_item,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=0,
    )
    assert not should_fetch_cms_detail(
        item,
        "pnu-main-notice:1509234",
        cached_item=stale_cached_item,
        checked_at="2026-06-04T12:00:00+09:00",
        item_index=10,
    )


def _list_item(suffix: str, title: str, published_at: str | None) -> ListItem:
    return ListItem(
        notice_id=suffix,
        title=title,
        url=f"https://www.pusan.ac.kr/notice/{suffix}",
        published_at=published_at,
    )


def _cached_item(
    notice_id: str,
    title: str,
    published_at: str | None,
    detail_checked_at: str | None = "2026-06-04T06:00:00+09:00",
) -> dict:
    pnu = {
        "published_at": published_at,
        "content_hash": "cached-hash",
    }
    if detail_checked_at:
        pnu = {**pnu, "detail_checked_at": detail_checked_at}
    return {
        "id": notice_id,
        "title": title,
        "_pnu": pnu,
    }
