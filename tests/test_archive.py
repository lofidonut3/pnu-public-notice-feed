import json

from pnu_notice_feed.archive import build_archive_documents, build_recent_events_document, write_archive_outputs
from pnu_notice_feed.generator import CONTENT_TEXT_NOTICE


def test_library_file_route_repair_covers_historical_only_notices_without_events():
    old_url = "https://lib.pusan.ac.kr/attachments/BULLETIN/file-id"
    file_url = "https://lib.pusan.ac.kr/pyxis-api/attachments/BULLETIN/file-id"
    item = _item("file", "original")
    item["_pnu"]["source_id"] = "pnu-library-notices"
    docs, index = build_archive_documents(_feed([item]))
    doc = docs["2026-06"]
    doc["items"][0]["_pnu"]["attachments"] = [{"url": old_url, "download_url": old_url}]
    corrected, _ = build_archive_documents(_feed([]), existing_archive_docs=docs, previous_index=index)
    new_doc = corrected["2026-06"]
    assert new_doc["events"] == doc["events"]
    assert new_doc["items"][0]["_archive"] == doc["items"][0]["_archive"]
    assert new_doc["items"][0]["_pnu"]["attachments"] == [{"url": file_url, "download_url": file_url}]


def test_body_fingerprint_baseline_is_quiet_but_later_body_edit_emits_update():
    docs,index=build_archive_documents(_feed([_item('1','list-hash')]))
    baseline=_item('1','list-plus-body')
    baseline['_pnu']['detail_content_hash']='body-v1'
    next_docs,next_index=build_archive_documents(_feed([baseline]),existing_archive_docs=docs,previous_index=index)
    assert next_index['event_count']==1
    changed=_item('1','list-plus-changed-body')
    changed['_pnu']['detail_content_hash']='body-v2'
    final_docs,final_index=build_archive_documents(_feed([changed]),existing_archive_docs=next_docs,previous_index=next_index)
    assert final_index['event_count']==2
    assert final_docs['2026-06']['events'][-1]['event_type']=='updated'


def test_verified_replatform_baseline_does_not_replay_old_notice_as_new():
    item=_item('1','migration-hash')
    item['_pnu']['migration_baseline']=True
    docs,index=build_archive_documents(_feed([item]))
    assert index['event_count']==0
    assert docs['2026-06']['items'][0]['_archive']['baseline_imported_at']


def test_archive_documents_create_added_event_for_new_notice():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )

    archive_doc = archive_docs["2026-06"]

    assert archive_doc["archive_type"] == "month"
    assert archive_doc["item_count"] == 1
    assert archive_doc["event_count"] == 1
    assert archive_doc["source_counts"] == {"pnu-main-notice": 1}
    assert archive_doc["items"][0]["_archive"] == {
        "archive_month": "2026-06",
        "first_seen_at": "2026-06-03T12:00:00+09:00",
        "last_seen_at": "2026-06-03T12:00:00+09:00",
        "last_changed_at": "2026-06-03T12:00:00+09:00",
        "current_content_hash": "hash-1",
    }
    assert archive_doc["events"][0]["event_type"] == "added"
    assert archive_doc["events"][0]["archive_file"] == "./archive/2026-06.json"
    assert archive_doc["events"][0]["archive_item_id"] == "pnu-main-notice:1"
    assert "item" not in archive_doc["events"][0]
    assert archive_doc["events"][0]["source_name"] == "부산대 대학공지"
    assert archive_doc["events"][0]["topics"] == ["academic"]
    assert index["notice_count"] == 1
    assert index["event_count"] == 1
    assert index["months"][0]["sha256"]


def test_archive_documents_do_not_append_event_when_hash_is_unchanged():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )

    next_archive_docs, next_index = build_archive_documents(
        _feed(
            [_item("1", "hash-1")],
            generated_at="2026-06-03T12:30:00+09:00",
        ),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    assert next_archive_docs == archive_docs
    assert next_index == index


def test_quiet_poll_updates_health_heartbeat_without_changing_archive_or_events(tmp_path):
    index, events = write_archive_outputs(tmp_path, _feed([_item("1", "hash-1")]), True)
    (tmp_path / "index.json").write_text(json.dumps({"archives": index}), encoding="utf-8")
    original_archive = (tmp_path / "archive/2026-06.json").read_bytes()
    checked_at = "2026-06-03T18:00:00+09:00"
    next_index, next_events = write_archive_outputs(
        tmp_path, _feed([_item("1", "hash-1")], generated_at=checked_at), True
    )
    assert (tmp_path / "archive/2026-06.json").read_bytes() == original_archive
    assert next_index == index
    assert next_events["events"] == events["events"]
    assert next_events["latest_event_id"] == events["latest_event_id"]
    assert next_events["generated_at"] == events["generated_at"]
    assert next_events["checked_at"] == checked_at
    assert next_events["checked_at"] != events["checked_at"]


def test_archive_documents_append_updated_event_when_hash_changes():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )

    next_archive_docs, next_index = build_archive_documents(
        _feed(
            [_item("1", "hash-2", title="수정된 공지")],
            generated_at="2026-06-03T12:30:00+09:00",
        ),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    events = next_archive_docs["2026-06"]["events"]
    assert [event["event_type"] for event in events] == ["added", "updated"]
    assert events[1]["previous_content_hash"] == "hash-1"
    assert events[1]["content_hash"] == "hash-2"
    assert events[1]["title"] == "수정된 공지"
    assert "item" not in events[1]
    assert next_archive_docs["2026-06"]["items"][0]["title"] == "수정된 공지"
    assert next_archive_docs["2026-06"]["items"][0]["_archive"]["first_seen_at"] == (
        "2026-06-03T12:00:00+09:00"
    )
    assert next_archive_docs["2026-06"]["items"][0]["_archive"]["last_changed_at"] == (
        "2026-06-03T12:30:00+09:00"
    )
    assert next_index["event_count"] == 2


def test_archive_documents_do_not_emit_removed_when_item_is_absent_from_current_feed():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )

    next_archive_docs, next_index = build_archive_documents(
        _feed([], generated_at="2026-06-03T12:30:00+09:00"),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    assert next_archive_docs == archive_docs
    assert next_index == index


def test_recent_events_document_uses_latest_events_as_agent_cursor_stream():
    archive_docs, index = build_archive_documents(
        _feed(
            [
                _item("1", "hash-1", fetched_at="2026-06-03T12:00:00+09:00"),
                _item("2", "hash-2", fetched_at="2026-06-03T12:30:00+09:00"),
                _item("3", "hash-3", fetched_at="2026-06-03T13:00:00+09:00"),
            ],
            generated_at="2026-06-03T13:00:00+09:00",
        ),
        pretty=True,
    )

    events = build_recent_events_document(
        archive_docs,
        index,
        event_limit=2,
    )

    assert events["schema_version"] == "0.1"
    assert events["event_stream_version"] == "0.4"
    assert events["generated_at"] == index["last_modified_at"]
    assert events["event_count"] == 2
    assert events["total_event_count"] == 3
    assert events["event_limit"] == 2
    assert events["latest_event_id"] == index["latest_event_id"]
    assert events["oldest_event_id"] == events["events"][0]["event_id"]
    assert events["oldest_seen_at"] == "2026-06-03T12:30:00+09:00"
    assert events["latest_seen_at"] == "2026-06-03T13:00:00+09:00"
    assert events["is_truncated"] is True
    assert events["index_url"] == "./index.json"
    assert events["archive_url_pattern"] == "./archive/{YYYY-MM}.json"
    assert [event["notice_id"] for event in events["events"]] == [
        "pnu-main-notice:2",
        "pnu-main-notice:3",
    ]
    assert events["events"][0]["archive_file"] == "./archive/2026-06.json"
    assert events["events"][0]["archive_item_id"] == "pnu-main-notice:2"
    assert "item" not in events["events"][0]


def test_archive_documents_store_baseline_items_without_added_events():
    archive_docs, index = build_archive_documents(
        _feed(
            [_item("1", "hash-1")],
            baseline_source_ids=["pnu-main-notice"],
        ),
        pretty=True,
    )

    archive_doc = archive_docs["2026-06"]
    assert archive_doc["item_count"] == 1
    assert archive_doc["event_count"] == 0
    assert archive_doc["events"] == []
    assert archive_doc["items"][0]["_archive"]["baseline_imported_at"] == (
        "2026-06-03T12:00:00+09:00"
    )
    assert index["notice_count"] == 1
    assert index["event_count"] == 0


def test_archive_documents_remove_existing_events_for_baseline_items():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )
    assert archive_docs["2026-06"]["event_count"] == 1

    next_archive_docs, next_index = build_archive_documents(
        _feed(
            [_item("1", "hash-1")],
            generated_at="2026-06-03T12:30:00+09:00",
            baseline_source_ids=["pnu-main-notice"],
        ),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    assert next_archive_docs["2026-06"]["events"] == []
    assert next_archive_docs["2026-06"]["event_count"] == 0
    assert next_index["event_count"] == 0


def test_archive_documents_update_metadata_without_updated_event_when_hash_unchanged():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )

    next_archive_docs, next_index = build_archive_documents(
        _feed(
            [
                _item(
                    "1",
                    "hash-1",
                    topics=["academic", "scholarship"],
                )
            ],
            generated_at="2026-06-03T12:30:00+09:00",
        ),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    archive_doc = next_archive_docs["2026-06"]
    assert archive_doc["event_count"] == 1
    assert [event["event_type"] for event in archive_doc["events"]] == ["added"]
    assert archive_doc["items"][0]["_pnu"]["topics"] == ["academic", "scholarship"]
    assert archive_doc["events"][0]["topics"] == ["academic", "scholarship"]


def test_archive_documents_sync_duplicate_metadata_to_existing_events():
    archive_docs, index = build_archive_documents(
        _feed([_item("1", "hash-1")]),
        pretty=True,
    )
    original_event_id = archive_docs["2026-06"]["events"][0]["event_id"]

    next_archive_docs, next_index = build_archive_documents(
        _feed(
            [
                _item(
                    "1",
                    "hash-1",
                    same_notice_group_id="same_notice:1",
                    canonical_item_id="pnu-main-notice:canonical",
                    is_canonical=False,
                    same_notice_source_ids=[
                        "pnu-main-notice",
                        "pnu-onestop-notices",
                    ],
                )
            ],
            generated_at="2026-06-03T12:30:00+09:00",
        ),
        existing_archive_docs=archive_docs,
        previous_index=index,
        pretty=True,
    )

    archive_doc = next_archive_docs["2026-06"]
    event = archive_doc["events"][0]
    assert archive_doc["event_count"] == 1
    assert event["event_id"] == original_event_id
    assert event["event_type"] == "added"
    assert event["content_hash"] == "hash-1"
    assert event["same_notice_group_id"] == "same_notice:1"
    assert event["canonical_item_id"] == "pnu-main-notice:canonical"
    assert event["is_canonical"] is False
    assert event["same_notice_source_ids"] == [
        "pnu-main-notice",
        "pnu-onestop-notices",
    ]
    assert next_index["event_count"] == 1


def _feed(
    items,
    generated_at="2026-06-03T12:00:00+09:00",
    baseline_source_ids=None,
):
    return {
        "_pnu": {
            "generated_at": generated_at,
            "baseline_source_ids": baseline_source_ids or [],
        },
        "items": items,
    }


def _item(
    suffix,
    content_hash,
    title="공지",
    published_at="2026-06-02",
    fetched_at="2026-06-03T12:00:00+09:00",
    topics=None,
    same_notice_group_id=None,
    canonical_item_id=None,
    is_canonical=True,
    same_notice_source_ids=None,
):
    item_id = f"pnu-main-notice:{suffix}"
    return {
        "id": item_id,
        "url": f"https://www.pusan.ac.kr/notice/{suffix}",
        "title": title,
        "content_text": CONTENT_TEXT_NOTICE,
        "summary": "본문 일부",
        "date_published": "2026-06-02T00:00:00+09:00",
        "_pnu": {
            "source_id": "pnu-main-notice",
            "source_name": "부산대 대학공지",
            "source_category": "university_notice",
            "source_tags": ["pnu", "official", "main_notice"],
            "published_at": published_at,
            "fetched_at": fetched_at,
            "snippet": "본문 일부",
            "content_access": {
                "detail_url": f"https://www.pusan.ac.kr/notice/{suffix}",
                "requires_login": False,
                "content_mirrored": False,
                "attachments_mirrored": False,
            },
            "attachments": [],
            "tags": ["pnu", "official"],
            "topics": topics or ["academic"],
            "same_notice_group_id": same_notice_group_id,
            "canonical_item_id": canonical_item_id or item_id,
            "is_canonical": is_canonical,
            "same_notice_source_ids": (
                same_notice_source_ids or ["pnu-main-notice"]
            ),
            "content_hash": content_hash,
        },
    }
