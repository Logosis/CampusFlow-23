from uuid import uuid4

from sqlalchemy import select

from backend.m1 import api
from backend.m1.models import OutboxEvent, Violation
from backend.m1.tasks import _queue_reservation_events
from backend.shared.db import session_factory
from backend.shared.errors import ApiError
from tests.m1.test_reservation_and_limits import call, period


ADMIN = {"Authorization": "Bearer admin"}
OTHER = {"Authorization": "Bearer student2"}
SCREEN = {"Authorization": "Bearer screen"}


def book(client, headers, seat="seat-school-1", start=2, end=3):
    return call(client, "reserve_seat", {
        "seatId": seat, **period(start, end), "requestId": str(uuid4()),
    }, headers)


def advance(client, value):
    client.app.state.test_clock.write_text(value, encoding="utf-8")


def test_search_keeps_matching_busy_seat_but_never_offers_it(m1_client, user_headers):
    book(m1_client, OTHER)
    query = {"spaceId": "sp-school", "socketTag": "FIXED"}
    untimed = call(m1_client, "search_seats", query, user_headers)["items"]
    assert [item["seat"]["seatId"] for item in untimed] == ["seat-school-1"]
    assert untimed[0]["available"] is None
    result = call(m1_client, "search_seats", query | period(), user_headers)["items"]
    assert result[0]["available"] is False and "个人预约" in result[0]["reason"]
    assert call(m1_client, "search_seats", query | period(3, 4), user_headers)["items"][0]["available"]
    assert call(m1_client, "search_seats", {"startTime": period()["startTime"]}, user_headers, 422)["code"] == "INVALID_ARGUMENT"
    other_results = call(m1_client, "search_seats", {}, OTHER)["items"]
    assert all(item["space"]["spaceId"] != "sp-cs" for item in other_results)


def test_reservation_rejects_same_user_overlap_and_allows_adjacent_slot(m1_client, user_headers):
    book(m1_client, user_headers)
    overlapping = {"seatId": "seat-school-2", **period(), "requestId": str(uuid4())}
    assert call(m1_client, "reserve_seat", overlapping, user_headers, 409)["code"] == "CONFLICT"
    assert book(m1_client, OTHER, start=3, end=4)["status"] == "RESERVED"
    non_hour = overlapping | {"startTime": "2026-01-01T04:30:00Z", "endTime": "2026-01-01T05:30:00Z"}
    assert call(m1_client, "reserve_seat", non_hour, user_headers, 422)["code"] == "INVALID_ARGUMENT"


def test_checkin_at_cutoff_is_rejected_even_before_worker_runs(m1_client, user_headers):
    original = book(m1_client, user_headers)
    code = call(m1_client, "get_check_in_code", {"spaceId": "sp-school"}, SCREEN)
    request = {"reservationId": original["reservationId"], "token": code["token"],
               "expectedVersion": original["version"], "requestId": str(uuid4())}
    advance(m1_client, "2026-01-01T02:15:00Z")
    assert call(m1_client, "check_in", request, user_headers, 409)["code"] == "CONFLICT"
    assert call(m1_client, "check_in", request, OTHER, 404)["code"] == "NOT_FOUND"


def test_code_rotates_at_campus_midnight(m1_client):
    lookup = {"spaceId": "sp-school"}
    advance(m1_client, "2026-01-01T15:59:59Z")
    before = call(m1_client, "get_check_in_code", lookup, SCREEN)
    assert before["expiresAt"] == "2026-01-01T16:00:00Z"
    assert call(m1_client, "get_check_in_code", lookup, SCREEN) == before
    advance(m1_client, "2026-01-01T16:00:00Z")
    after = call(m1_client, "get_check_in_code", lookup, SCREEN)
    assert after["date"] == "2026-01-02" and after["token"] != before["token"]


def test_worker_reminds_at_each_threshold_and_ends_checked_in_booking(m1_client, user_headers):
    missed = book(m1_client, user_headers)
    attended = book(m1_client, OTHER, seat="seat-school-2")
    clock = m1_client.app.state.test_clock

    def step(value):
        clock.write_text("2026-01-01T" + value + "Z", encoding="utf-8")
        _queue_reservation_events()
        with session_factory("m1")() as db:
            events = db.scalars(select(OutboxEvent).where(
                OutboxEvent.kind == "NOTIFICATION",
            ).order_by(OutboxEvent.id)).all()
            return [item.payload["kind"] for item in events if item.payload["businessId"] == missed["reservationId"]]

    assert step("01:44:59") == []
    assert step("01:45:00") == ["M1_BEFORE_START"]
    advance(m1_client, "2026-01-01T02:00:00Z")
    code = call(m1_client, "get_check_in_code", {"spaceId": "sp-school"}, SCREEN)
    call(m1_client, "check_in", {"reservationId": attended["reservationId"], "expectedVersion": 1,
         "token": code["token"], "requestId": str(uuid4())}, OTHER)
    assert step("02:09:59") == ["M1_BEFORE_START"]
    assert step("02:10:00") == ["M1_BEFORE_START", "M1_NOT_CHECKED_IN"]
    expected = ["M1_BEFORE_START", "M1_NOT_CHECKED_IN", "M1_AUTO_CANCELLED"]
    assert step("02:15:00") == step("03:00:00") == expected
    with session_factory("m1")() as db:
        assert [row.reservation_id for row in db.scalars(select(Violation))] == [missed["reservationId"]]
    assert call(m1_client, "get_my_reservation", {"reservationId": attended["reservationId"]}, OTHER)["status"] == "ENDED"
    assert call(m1_client, "get_my_reservation", {"reservationId": missed["reservationId"]}, user_headers)["status"] == "CANCELLED_NO_SHOW"


def test_history_is_private_and_rebooking_preserves_original(m1_client, user_headers):
    original = book(m1_client, user_headers)
    fresh = book(m1_client, user_headers, seat=original["seatId"], start=4, end=5)
    assert fresh["reservationId"] != original["reservationId"]
    assert call(m1_client, "get_my_reservation", {"reservationId": original["reservationId"]}, OTHER, 404)["code"] == "NOT_FOUND"
    assert call(m1_client, "get_my_reservations", {}, OTHER)["items"] == []
    assert call(m1_client, "get_my_reservations", period(2, 4), user_headers)["items"] == [original]


def test_usage_counts_checkins_after_maintenance_cancellation(
    m1_client, user_headers, module_headers,
):
    attended = book(m1_client, user_headers)
    book(m1_client, OTHER, seat="seat-school-2")
    code = call(m1_client, "get_check_in_code", {"spaceId": "sp-school"}, SCREEN)
    advance(m1_client, "2026-01-01T02:00:00Z")
    checked = call(m1_client, "check_in", {
        "reservationId": attended["reservationId"], "expectedVersion": 1,
        "token": code["token"], "requestId": str(uuid4()),
    }, user_headers)
    call(m1_client, "change_room_limit", {
        "source": "M3", "businessId": "school-repair", "spaceId": "sp-school", "action": "REPAIR",
        "businessState": "REPAIRING", "startTime": None, "endTime": None,
        "sourceVersion": 1, "requestId": str(uuid4()),
    }, module_headers("m3"))
    cancelled = call(m1_client, "get_my_reservation", {
        "reservationId": attended["reservationId"],
    }, user_headers)
    assert cancelled["status"] == "CANCELLED_MAINTENANCE"
    assert cancelled["checkInTime"] == checked["checkInTime"]
    _queue_reservation_events()
    with session_factory("m1")() as db:
        assert list(db.scalars(select(Violation))) == []
        notices = db.scalars(select(OutboxEvent).where(OutboxEvent.kind == "NOTIFICATION")).all()
        assert sum(item.payload["kind"] == "M1_MAINTENANCE_CANCELLED" for item in notices) == 2
    params = period(2, 4) | {"spaceId": "sp-school", "limit": 1}
    first = call(m1_client, "get_usage", params, ADMIN)
    second = call(m1_client, "get_usage", params | {"cursor": first["reservations"]["nextCursor"]}, ADMIN)
    for page in (first, second):
        assert (page["reservationCount"], page["checkedInCount"]) == (2, 1)


def test_usage_excludes_other_rooms_and_keeps_overlapping_limits(m1_client, user_headers, monkeypatch, module_headers):
    original = book(m1_client, user_headers, start=2, end=4)
    book(m1_client, user_headers, seat="seat-cs-1", start=4, end=5)
    call(m1_client, "change_room_limit", {
        "source": "M3", "businessId": "cs-repair", "spaceId": "sp-cs", "action": "REPAIR",
        "businessState": "REPAIRING", "startTime": None, "endTime": None,
        "sourceVersion": 1, "requestId": str(uuid4()),
    }, module_headers("m3"))
    peer = api.call_peer

    async def scoped(settings, target, function, payload, actor):
        if function == "check_permission" and payload["permissionCode"] == "m1.usage.read":
            scope = {"type": "SPACE", "id": "sp-school"}
            return {"allowed": payload.get("targetScope") in (None, scope), "allowedScopes": [scope]}
        if function == "query_master" and payload.get("spaceId") == "sp-cs" and actor.mode == "USER":
            raise ApiError("FORBIDDEN", "运营用户不允许读取该教室")
        return await peer(settings, target, function, payload, actor)

    monkeypatch.setattr(api, "call_peer", scoped)
    result = call(m1_client, "get_usage", period(3, 6), ADMIN)
    assert result["reservationCount"] == 0 and result["checkedInCount"] == 0
    assert [item["businessId"] for item in result["limits"]] == [original["reservationId"]]
    for seat in ("seat-school-1", "seat-school-2"):
        result = call(m1_client, "get_usage", period(3, 6) | {"seatId": seat}, ADMIN)
        assert len(result["limits"]) == int(seat == "seat-school-1")
    assert call(m1_client, "get_usage", period(3, 6) | {"seatId": "seat-cs-1"}, ADMIN, 403)["code"] == "FORBIDDEN"


def test_rejected_room_takeover_keeps_personal_reservation(m1_client, user_headers, module_headers):
    personal = book(m1_client, user_headers)
    occupant = module_headers("m2")
    body = {"source": "M2", "spaceId": "sp-school", "businessId": "late-approval",
            "action": "OCCUPY", "businessState": "APPROVED", "sourceVersion": 1,
            "requestId": str(uuid4()), **period()}
    assert call(m1_client, "change_room_limit", body, occupant, 409)["code"] == "CONFLICT"
    receipt = call(m1_client, "get_room_limit", {
        "source": "M2", "businessId": body["businessId"], "requestId": body["requestId"],
    }, occupant)
    assert receipt["requestStatus"] == "REJECTED" and receipt["currentLimit"] is None
    assert call(m1_client, "get_my_reservation", {"reservationId": personal["reservationId"]},
                user_headers) == personal
