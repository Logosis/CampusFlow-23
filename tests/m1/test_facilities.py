from uuid import uuid4

import pytest

from backend.m1 import api
from backend.shared.errors import ApiError
from tests.m1.test_reservation_and_limits import call, period


ADMIN = {"Authorization": "Bearer admin"}


@pytest.mark.parametrize("operation, fields", [
    ("UPDATE_SEAT", {"seatId": "seat-school-1", "seatCode": "S-1", "enabled": False, "socketTags": ["FIXED"]}),
    ("UNREGISTER_SEAT", {"seatId": "seat-school-1"}),
    ("UPDATE_SPACE", {"spaceId": "sp-school", "name": "公共自习室", "location": "测试楼101",
                      "ownerKind": "DEPARTMENT", "departmentId": "dep-cs", "isStudyRoom": True, "enabled": True}),
    ("UPDATE_SPACE", {"spaceId": "sp-school", "name": "公共自习室", "location": "测试楼101",
                      "ownerKind": "SCHOOL", "departmentId": None, "isStudyRoom": True, "enabled": False}),
    ("UPDATE_SPACE", {"spaceId": "sp-school", "name": "公共自习室", "location": "测试楼101",
                      "ownerKind": "SCHOOL", "departmentId": None, "isStudyRoom": False, "enabled": True}),
    ("UNREGISTER_SPACE", {"spaceId": "sp-school"}),
])
def test_facilities_changes_reject_active_reservation_before_d_write(
    m1_client, user_headers, monkeypatch, operation, fields,
):
    reservation = call(m1_client, "reserve_seat", {
        "seatId": "seat-school-1", **period(10, 12), "requestId": str(uuid4()),
    }, user_headers)
    forward = api.call_peer

    async def peer(settings, target, function, payload, actor):
        assert function != "maintain_master", "受保护的预约必须在写入 D 之前拒绝"
        return await forward(settings, target, function, payload, actor)

    monkeypatch.setattr(api, "call_peer", peer)
    body = {"operation": operation, **fields, "expectedVersion": 1, "requestId": str(uuid4())}
    assert call(m1_client, "maintain_master", body, ADMIN, 409)["code"] == "CONFLICT"
    assert call(m1_client, "get_my_reservation", {"reservationId": reservation["reservationId"]}, user_headers) == reservation


def test_earlier_closing_preserves_opening_hours_and_existing_reservation(m1_client, user_headers):
    space = {"spaceId": "sp-school"}
    original = call(m1_client, "get_opening_times", space, ADMIN)
    reservation = call(m1_client, "reserve_seat", {
        "seatId": "seat-school-1", **period(10, 12), "requestId": str(uuid4()),
    }, user_headers)
    update = {**space, "expectedVersion": original["version"], "requestId": str(uuid4()),
              "timeRanges": [{"startTime": "2026-01-01T08:00:00+08:00", "endTime": "2026-01-01T19:00:00+08:00"}]}
    assert call(m1_client, "set_opening_times", update, user_headers, 403)["code"] == "FORBIDDEN"
    assert call(m1_client, "set_opening_times", update, ADMIN, 409)["code"] == "CONFLICT"
    assert call(m1_client, "get_opening_times", space, ADMIN) == original
    assert call(m1_client, "get_my_reservation", {"reservationId": reservation["reservationId"]}, user_headers) == reservation


def test_opening_rejects_overlap_and_empty_schedule_blocks_new_booking(m1_client, user_headers):
    update = {"spaceId": "sp-school", "expectedVersion": 1, "requestId": str(uuid4())}
    overlap = update | {"timeRanges": [period(2, 5), period(4, 6)]}
    assert call(m1_client, "set_opening_times", overlap, ADMIN, 422)["code"] == "INVALID_ARGUMENT"
    closed = update | {"timeRanges": []}
    result = {"spaceId": "sp-school", "timeRanges": [], "version": 2}
    assert call(m1_client, "set_opening_times", closed, ADMIN) == result
    assert call(m1_client, "set_opening_times", closed, ADMIN) == result
    assert call(m1_client, "reserve_seat", {
        "seatId": "seat-school-1", **period(3, 4), "requestId": str(uuid4()),
    }, user_headers, 409)["code"] == "CONFLICT"


def test_opening_update_preserves_approval_and_repair_limits(m1_client, module_headers):
    for source, identifier, action, state, times in [
        ("M2", "approval", "OCCUPY", "APPROVED", period(6, 7)),
        ("M3", "repair", "REPAIR", "REPAIRING", {"startTime": None, "endTime": None}),
    ]:
        call(m1_client, "change_room_limit", {
            "source": source, "businessId": identifier, "spaceId": "sp-school",
            "action": action, "businessState": state, **times,
            "sourceVersion": 1, "requestId": str(uuid4()),
        }, module_headers(source.lower()))
    opening = call(m1_client, "set_opening_times", {
        "spaceId": "sp-school", "timeRanges": [period(0, 13)],
        "expectedVersion": 1, "requestId": str(uuid4()),
    }, ADMIN)
    assert opening["version"] == 2
    available = call(m1_client, "get_room_availability", {
        "spaceId": "sp-school", **period(6, 7),
    }, module_headers("m2"))
    assert available["blockedBy"] == ["M2", "M3"]


@pytest.mark.parametrize(("kind", "id_key", "identifier", "record"), [
    ("SPACE", "spaceId", "sp-school", {"spaceId": "sp-school", "name": "公共自习室"}),
    ("SEAT", "seatId", "seat-school-1", {"seatId": "seat-school-1", "spaceId": "sp-school"}),
])
def test_retry_unregister_after_d_applied_change_but_response_was_lost(
    m1_client, monkeypatch, kind, id_key, identifier, record,
):
    body = {"operation": "UNREGISTER_" + kind, id_key: identifier,
            "requestId": str(uuid4()), "expectedVersion": 1}
    captured = []
    forward = api.call_peer

    async def peer(settings, target, function, payload, actor):
        if function == "query_master" and payload["operation"] == "GET_" + kind:
            if captured and not payload.get("includeUnregistered"):
                raise ApiError("NOT_FOUND", "已注销资料默认隐藏")
            return record | {"registered": not captured}
        if function == "maintain_master":
            assert (target, actor.mode, actor.user_credential) == ("d", "USER", "admin")
            captured.append(payload)
            if len(captured) == 1:
                raise ApiError("UNAVAILABLE", "D 已处理，但回执丢失")
            return record | {"registered": False, "enabled": False, "version": 2}
        return await forward(settings, target, function, payload, actor)

    monkeypatch.setattr(api, "call_peer", peer)
    assert call(m1_client, "maintain_master", body, ADMIN, 503)["code"] == "UNAVAILABLE"
    result = call(m1_client, "maintain_master", body, ADMIN)
    assert result == record | {"registered": False, "enabled": False, "version": 2}
    assert captured == [body, body]
