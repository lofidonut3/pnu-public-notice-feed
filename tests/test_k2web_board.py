import pytest

from pnu_notice_feed.k2web_board import (
    fetch_k2web_board,
    parse_k2web_list,
    parse_k2web_total_pages,
)
from pnu_notice_feed.types import Source


def _gallery_card(article_id, title):
    return f"""
    <div class="albumWrap"><ul class="boxtype4"><li>
    <a href="/bbs/example/1/{article_id}/artclView.do">
      <strong class="title">{title}<span class="new">&gt;새글</span></strong>
      <ul class="detail"><li><strong>작성자</strong>Department</li>
        <li><strong>작성일</strong>2026.12.07</li></ul>
    </a></li></ul></div>"""


def test_gallery_migration_paginates_baseline_preserving_new_rows(monkeypatch):
    source = Source("example", "Example", "k2web-board", "https://example.test/example/1/subview.do")
    html = (
        '<form action="/bbs/example/1/artclList.do"></form><span class="_totPage">2</span>'
        + _gallery_card("33", "New") + _gallery_card("32", "Deadline 2030-01-01")
    )
    def fetch(url, form=None):
        if url == source.entry_url:
            return html
        assert form == {"page": "2"}
        return _gallery_card("31", "Older")
    monkeypatch.setattr("pnu_notice_feed.k2web_board.fetch_text", fetch)
    records = fetch_k2web_board(source, 1, baseline_notice_ids=("example:32", "example:31"))
    assert [r.notice_id for r in records] == ["example:33", "example:32", "example:31"]
    assert records[1].title == "Deadline 2030-01-01"
    assert records[1].published_at == "2026-12-07"


def test_k2web_only_accepts_explicit_empty_board(monkeypatch):
    source = Source("example", "Example", "k2web-board", "https://example.test/example/1/subview.do")
    form = '<form action="/bbs/example/1/artclList.do"></form>'
    html = form + '총 <strong>0</strong> 개의 게시물<li class="no-data">게시물이 없습니다.</li>'
    monkeypatch.setattr("pnu_notice_feed.k2web_board.fetch_text", lambda url: html)
    assert fetch_k2web_board(source, 20) == []
    html = form + '총 <strong>10</strong> 개의 게시물'
    with pytest.raises(ValueError, match="verified empty board"):
        fetch_k2web_board(source, 20)


def test_parse_k2web_list_extracts_rows_and_deduplicates_fixed_notice():
    html = """
    <table>
      <tbody>
        <tr>
          <td class="td-num">공지</td>
          <td class="td-subject">
            <a href="/bbs/international/2081/1442154/artclView.do">
              Notice title
            </a>
          </td>
          <td class="td-date">2026.06.01</td>
        </tr>
        <tr>
          <td class="td-num">1</td>
          <td class="td-subject">
            <a href="/bbs/international/2081/1442154/artclView.do">
              Notice title duplicate
            </a>
          </td>
          <td class="td-date">2026.06.01</td>
        </tr>
        <tr>
          <td class="td-num">2</td>
          <td class="td-subject">
            <a href="/bbs/international/2081/1442462/artclView.do">
              New notice
            </a>
          </td>
          <td class="td-date">2026.06.04</td>
        </tr>
      </tbody>
    </table>
    """

    notices = parse_k2web_list(html, "https://international.pusan.ac.kr/international/15224/subview.do")

    assert [notice.notice_id for notice in notices] == ["1442154", "1442462"]
    assert notices[0].title == "Notice title"
    assert notices[0].published_at == "2026-06-01"
    assert notices[0].url == "https://international.pusan.ac.kr/bbs/international/2081/1442154/artclView.do"
    assert notices[0].is_pinned is True
    assert notices[1].is_pinned is False


def test_fetch_k2web_board_paginates_until_non_pinned_known_id(monkeypatch):
    first_page = """
    <form method="post" action="/bbs/example/1/artclList.do">
      <input name="layout" value="layout-token">
    </form>
    <table>
      <tr class="notice"><td><span class="notice-title">공지</span></td>
        <td><a href="/bbs/example/1/900/artclView.do">Pinned known</a></td></tr>
      <tr><td>1</td><td><a href="/bbs/example/1/105/artclView.do">New item</a></td></tr>
    </table>
    """
    second_page = """
    <table>
      <tr class="notice"><td><span class="notice-title">공지</span></td>
        <td><a href="/bbs/example/1/900/artclView.do">Pinned known</a></td></tr>
      <tr><td>2</td><td><a href="/bbs/example/1/100/artclView.do">Known boundary</a></td></tr>
    </table>
    """
    calls = []

    def fake_fetch(url, form=None):
        calls.append((url, form))
        return first_page if form is None else second_page

    monkeypatch.setattr("pnu_notice_feed.k2web_board.fetch_text", fake_fetch)
    source = Source(
        id="example",
        name="Example",
        adapter="k2web-board",
        entry_url="https://example.test/example/1/subview.do",
    )

    notices = fetch_k2web_board(
        source,
        limit=80,
        known_notice_ids={"example:900", "example:100"},
        max_catchup_pages=3,
    )

    assert [notice.notice_id for notice in notices] == [
        "example:900",
        "example:105",
        "example:100",
    ]
    assert calls[1] == (
        "https://example.test/bbs/example/1/artclList.do",
        {"page": "2", "layout": "layout-token"},
    )


def test_fetch_k2web_board_fails_closed_when_known_boundary_is_missing(monkeypatch):
    page = """
    <form method="post" action="/bbs/example/1/artclList.do"></form>
    <table><tr><td>1</td><td>
      <a href="/bbs/example/1/105/artclView.do">New item</a>
    </td></tr></table>
    """
    monkeypatch.setattr(
        "pnu_notice_feed.k2web_board.fetch_text",
        lambda _url, form=None: page,
    )
    source = Source(
        id="example",
        name="Example",
        adapter="k2web-board",
        entry_url="https://example.test/example/1/subview.do",
    )

    with pytest.raises(RuntimeError, match="boundary was not found"):
        fetch_k2web_board(
            source,
            limit=80,
            known_notice_ids={"example:100"},
            max_catchup_pages=2,
        )


def test_fetch_k2web_board_recovers_from_pinned_only_baseline(monkeypatch):
    first_page = """
    <form method="post" action="/bbs/example/1/artclList.do">
      <input name="layout" value="layout-token">
      <span class="_totPage">5</span>
    </form>
    <table><tr><td><span class="notice-title">Notice</span></td><td>
      <a href="/bbs/example/1/900/artclView.do">Pinned known</a>
    </td><td>2026.07.01</td></tr></table>
    """
    repeated_pinned_page = first_page
    boundary_page = """
    <table>
      <tr><td>1</td><td>
        <a href="/bbs/example/1/105/artclView.do">New item</a>
      </td><td>2026.07.02</td></tr>
      <tr><td>2</td><td>
        <a href="/bbs/example/1/99/artclView.do">Old item</a>
      </td><td>2026.06.30</td></tr>
    </table>
    """
    calls = []

    def fake_fetch(url, form=None):
        calls.append((url, form))
        if form is None:
            return first_page
        return repeated_pinned_page if form["page"] == "2" else boundary_page

    monkeypatch.setattr("pnu_notice_feed.k2web_board.fetch_text", fake_fetch)
    source = Source(
        id="example",
        name="Example",
        adapter="k2web-board",
        entry_url="https://example.test/example/1/subview.do",
    )

    notices = fetch_k2web_board(
        source,
        limit=80,
        known_notice_ids={"example:900"},
        known_notice_dates={"example:900": "2026-07-01"},
        max_catchup_pages=5,
    )

    assert [notice.notice_id for notice in notices] == [
        "example:900",
        "example:105",
    ]
    assert [form for _, form in calls[1:]] == [
        {"page": "2", "layout": "layout-token"},
        {"page": "3", "layout": "layout-token"},
    ]


def test_fetch_k2web_board_accepts_single_page_pinned_baseline(monkeypatch):
    page = """
    <form method="post" action="/bbs/example/1/artclList.do">
      <input name="layout" value="layout-token">
      <span class="_totPage">1</span>
    </form>
    <table><tr><td><span class="notice-title">Notice</span></td><td>
      <a href="/bbs/example/1/900/artclView.do">Pinned known</a>
    </td><td>2026.07.01</td></tr></table>
    """
    monkeypatch.setattr("pnu_notice_feed.k2web_board.fetch_text", lambda *_args, **_kwargs: page)
    source = Source(
        id="example",
        name="Example",
        adapter="k2web-board",
        entry_url="https://example.test/example/1/subview.do",
    )

    notices = fetch_k2web_board(
        source,
        limit=80,
        known_notice_ids={"example:900"},
        known_notice_dates={"example:900": "2026-07-01"},
    )

    assert [notice.notice_id for notice in notices] == ["example:900"]


def test_parse_k2web_total_pages():
    assert parse_k2web_total_pages('<span class="_totPage">31</span>') == 31
    assert parse_k2web_total_pages("<div>No pagination</div>") is None
