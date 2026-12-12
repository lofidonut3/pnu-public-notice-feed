from pnu_notice_feed.simple_html_board import (
    parse_plato_ubboard_list,
    parse_simple_html_list,
)


def test_parse_simple_html_list_extracts_boardview_rows():
    html = """
    <table><tbody>
      <tr>
        <th scope="row">42</th>
        <td class="text-left">
          <a href="/sanhak/boardview/4/54">산학협력단 공지</a>
        </td>
        <td>관리자</td>
        <td>2026.06.04 15:59</td>
      </tr>
    </tbody></table>
    """

    items = parse_simple_html_list(html, "https://sanhak.pusan.ac.kr/sanhak/board/4")

    assert len(items) == 1
    assert items[0].notice_id == "4-54"
    assert items[0].title == "산학협력단 공지"
    assert items[0].url == "https://sanhak.pusan.ac.kr/sanhak/boardview/4/54"
    assert items[0].published_at == "2026-06-04"


def test_parse_plato_ubboard_list_extracts_public_rows():
    html = """
    <table><tbody>
      <tr>
        <td class="tcenter">공지</td>
        <td>
          <a href="https://plato.pusan.ac.kr/mod/ubboard/article.php?id=1&amp;bwid=2446603">
            PLATO 공지
          </a>
        </td>
        <td class="tcenter">교수학습부</td>
        <td class="tcenter">2026-06-01</td>
      </tr>
    </tbody></table>
    """

    items = parse_plato_ubboard_list(
        html,
        "https://plato.pusan.ac.kr/mod/ubboard/view.php?id=1",
    )

    assert len(items) == 1
    assert items[0].notice_id == "2446603"
    assert items[0].title == "PLATO 공지"
    assert items[0].url == (
        "https://plato.pusan.ac.kr/mod/ubboard/article.php?id=1&bwid=2446603"
    )
    assert items[0].published_at == "2026-06-01"


def test_plato_home_discovery_follows_pagination_past_known_pins(monkeypatch):
    from pnu_notice_feed import simple_html_board as board
    from pnu_notice_feed.types import Source

    home = "https://plato.pusan.ac.kr/"
    board_url = home + "mod/ubboard/view.php?id=2624"
    source = Source("plato", "PLATO", "plato-ubboard", home)
    def row(number, pinned=False):
        classes = "grid-row row-fixed" if pinned else "grid-row"
        return (f'<div class="{classes}"><a href="/mod/ubboard/article.php?bwid={number}&amp;id=2624">'
                f'공지 {number} 마감 2030-01-01</a><div class="grid-cell-date">'
                '<span>2026-12-10</span></div></div>')

    next_url = board_url + "&page=2"
    pages = {
        home: f'<a href="{board_url}"><span>공지사항</span></a>',
        board_url: row(94715, True) + row(94600) + f'<a href="{next_url}">2</a>',
        next_url: row(94500) + row(94400),
    }
    monkeypatch.setattr(board, "fetch_text", pages.__getitem__)
    cached = {f"plato:{n}": {"url": home + f"mod/ubboard/article.php?id=2624&bwid={n}", "_pnu": {}}
              for n in (94715, 94400)}
    items = board.fetch_plato_ubboard(source, 2, cached)
    assert [i.notice_id for i in items] == ["plato:94715", "plato:94600", "plato:94500", "plato:94400"]
    assert all(i.published_at == "2026-12-10" for i in items)
