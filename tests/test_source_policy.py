from dataclasses import replace
from pathlib import Path
from pnu_notice_feed import generator
from pnu_notice_feed.generator import load_sources, fetch_source_result, notice_to_feed_item, compact_state_item
from pnu_notice_feed.types import Notice


def test_registry_explicit_critical_policy_covers_real_recruitment_ids():
    sources = load_sources(Path(__file__).parents[1] / 'sources.json')
    ids = {s.id for s in sources}
    assert generator.CRITICAL_SOURCE_IDS <= ids
    assert all(s.critical is not None for s in sources)
    assert all(s.critical for s in sources if s.id in {'pnu-job-recruit-recommendation','pnu-job-recruit-internship'})


def test_disabled_sources_preserve_history_without_network_calls(monkeypatch):
    source = replace(load_sources(Path(__file__).parents[1]/'sources.json')[0],
                     enabled=False, disabled_reason="Official board requires login")
    monkeypatch.setattr(generator, 'fetch_source', lambda *a, **k: (_ for _ in ()).throw(AssertionError('disabled source fetched')))
    result = fetch_source_result(source,10,'2026-11-09T16:00:00+09:00')
    assert result.status == 'disabled'
    assert result.error == source.disabled_reason
    assert not generator.source_is_degraded(result)


def test_medicine_public_tab_retains_identity_and_flags_login_for_cached_and_current_items():
    from pnu_notice_feed.medicine_headlines import medicine_tab_notices

    src = next(s for s in load_sources(Path(__file__).parents[1] / "sources.json")
               if s.id == "pnu-academic-medicine-grad-14500")
    item = {"artclSeq": 456, "sj": "공고", "regDt": "2026-12-10 10:00:00",
            "artclViewUrl": "/bbs/medicine/1951/456/artclView.do?layout=unknown"}
    groups = [{"tabMoreUrl": "/bbs/medicine/1938/artclList.do", "bbsArtclList": []},
              {"tabMoreUrl": "/bbs/medicine/1951/artclList.do?layout=unknown", "bbsArtclList": [item]}]
    notice, = medicine_tab_notices(src.to_adapter_source(), groups, 10, {})
    assert notice.notice_id == src.id + ":456"
    assert notice.published_at == "2026-12-10"
    record = generator.enrich_item_with_source_metadata(notice_to_feed_item(notice, "2026-12-10T10:00:00+09:00"), src)
    assert record["_pnu"]["content_access"]["requires_login"] is True
    assert record["_pnu"]["content_access"]["fallback_url"] == src.official_url


def test_medicine_window_turnover_retains_new_notices_and_reports_last_possible_gap(monkeypatch):
    src = next(s for s in load_sources(Path(__file__).parents[1] / "sources.json")
               if s.id == "pnu-academic-medicine-grad-14500")
    def notice(number):
        return Notice(src.id, src.name, f"{src.id}:{number}", f"공지 {number}",
                      f"https://medicine.pusan.ac.kr/bbs/medicine/1951/{number}/artclView.do",
                      "2026-12-01", None, [], [], "hash")

    initial_time = "2026-12-01T09:00:00+09:00"
    second_time = "2026-12-02T09:00:00+09:00"
    third_time = "2026-12-03T09:00:00+09:00"
    initial = [notice(n) for n in range(1, 10)]
    second = [notice(9)] + [notice(n) for n in range(10, 18)]
    # An older cached article returns, but no article from the preceding poll remains.
    third = [notice(1)] + [notice(n) for n in range(18, 26)]
    observations = iter([initial, second, third, third])
    monkeypatch.setattr(generator, "fetch_source", lambda *a, **kw: next(observations))

    first = fetch_source_result(src, 80, initial_time)
    assert "last_possible_gap" not in generator.source_to_status_json(first)
    state = generator.build_state([first], initial_time)
    partial_overlap = fetch_source_result(src, 80, second_time, state)
    assert "last_possible_gap" not in generator.source_to_status_json(partial_overlap)
    state = generator.build_state([partial_overlap], second_time, state)
    turnover = fetch_source_result(src, 80, third_time, state)
    expected_gap = {"reason": "no_overlap_in_public_headlines",
                    "previous_success_at": second_time, "detected_at": third_time}
    assert turnover.status == "ok"
    assert generator.source_to_status_json(turnover)["last_possible_gap"] == expected_gap
    assert {i["id"] for i in turnover.items} == {n.notice_id for n in initial + second + third}

    state = generator.build_state([turnover], third_time, state)
    skipped = fetch_source_result(src, 80, "2026-12-03T09:01:00+09:00", state)
    assert skipped.status == "skipped"
    assert generator.source_to_status_json(skipped)["last_possible_gap"] == expected_gap
    state = generator.build_state([skipped], skipped.checked_at, state)
    steady = fetch_source_result(src, 80, "2026-12-04T09:00:00+09:00", state)
    assert steady.status == "ok"
    assert generator.source_to_status_json(steady)["last_possible_gap"] == expected_gap


def test_library_replatform_preserves_canonical_id_and_replaces_broken_url(monkeypatch):
    source = next(s for s in load_sources(Path(__file__).parents[1]/'sources.json') if s.id=='pnu-library-notices')
    notice = Notice(source.id,source.name,source.id+':58212','[안내] 도서관 홈페이지 및 모바일 앱 개편 안내','https://lib.pusan.ac.kr/guide/notice/58212','2026-11-06',None,[],[],'hash')
    old = notice_to_feed_item(notice,'2026-11-09T11:32:21+09:00')
    new = replace(notice,notice_id=source.id+':okh54dsep2uuhtsi',url='https://lib.pusan.ac.kr/guide/notice/okh54dsep2uuhtsi')
    monkeypatch.setattr(generator,'fetch_source',lambda *a,**k:[new])
    state={'sources':{source.id:{'items':[old]}}}
    result=fetch_source_result(source,80,'2026-11-09T16:00:00+09:00',state)
    assert len(result.items)==1
    item=result.items[0]
    assert item['id']==old['id']
    assert item['url']==new.url
    assert compact_state_item(item)['_pnu']['upstream_notice_id']==new.notice_id


def test_registered_transient_source_has_one_bounded_retry_without_relaxing_validation(monkeypatch):
    source=next(s for s in load_sources(Path(__file__).parents[1]/'sources.json') if s.id=='pnu-museum-notices')
    attempts=[]
    def fetch(*a,**k):
        attempts.append(1)
        if len(attempts)==1:
            raise RuntimeError('K2Web catch-up boundary is missing and pagination is unavailable')
        return [Notice(source.id,source.name,source.id+':1765472','전시 안내','https://pnumuseum.pusan.ac.kr/notice','2026-10-23',None,[],[],'hash')]
    monkeypatch.setattr(generator,'fetch_source',fetch)
    monkeypatch.setattr(generator.time,'sleep',lambda _:None)
    result=fetch_source_result(source,80,'2026-11-09T17:40:00+09:00',fetch_attempts=2)
    assert result.status=='ok'
    assert len(attempts)==2


def test_successful_poll_refreshes_public_health_even_without_new_notices():
    old={'id':'source','status':'ok','last_success_at':'2026-11-09T17:00:00+09:00'}
    checked={**old,'last_success_at':'2026-11-09T17:30:00+09:00'}
    skipped={**old,'status':'skipped','skipped_reason':'poll_interval'}
    assert generator.source_status_signature(old)!=generator.source_status_signature(checked)
    assert generator.source_status_signature(old)==generator.source_status_signature(skipped)
