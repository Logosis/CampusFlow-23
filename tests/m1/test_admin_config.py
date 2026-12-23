from uuid import uuid4

import pytest

from backend.m1 import api
from backend.shared.errors import ApiError
from tests.m1.test_reservation_and_limits import call, period


ADMIN = {"Authorization": "Bearer admin"}


def test_lower_limit_keeps_existing_reservation_and_applies_to_new_requests(m1_client, user_headers):
    current = call(m1_client, "get_config", {"owner": "M1"}, ADMIN)
    assert current == {"owner": "M1", "config": {"maxReservationHours": 4, "version": 1}}
    original = call(m1_client, "reserve_seat", {
        "seatId": "seat-school-1", **period(2, 6), "requestId": str(uuid4()),
    }, user_headers)
    update = {"owner": "M1", "config": {"maxReservationHours": 3},
              "expectedVersion": 1, "requestId": str(uuid4())}
    assert call(m1_client, "get_config", {"owner": "M1"}, user_headers, 403)["code"] == "FORBIDDEN"
    assert call(m1_client, "update_config", update, user_headers, 403)["code"] == "FORBIDDEN"
    expected = {"owner": "M1", "config": {"maxReservationHours": 3, "version": 2}}
    assert call(m1_client, "update_config", update, ADMIN) == expected
    assert call(m1_client, "update_config", update, ADMIN) == expected
    assert call(m1_client, "update_config", update | {"requestId": str(uuid4())},
                ADMIN, 409)["code"] == "CONFLICT"
    assert call(m1_client, "get_my_reservation", {"reservationId": original["reservationId"]},
                user_headers) == original
    new = {"seatId": "seat-school-2", **period(7, 11), "requestId": str(uuid4())}
    assert call(m1_client, "reserve_seat", new, user_headers, 422)["code"] == "INVALID_ARGUMENT"
    allowed = new | period(7, 10) | {"requestId": str(uuid4())}
    assert call(m1_client, "reserve_seat", allowed, user_headers)["status"] == "RESERVED"


@pytest.mark.parametrize("hours", [0, 25, 2.5, "3", True])
def test_reservation_limit_requires_integer_in_range(m1_client, hours):
    body = {"owner": "M1", "config": {"maxReservationHours": hours},
            "expectedVersion": 1, "requestId": str(uuid4())}
    assert call(m1_client, "update_config", body, ADMIN, 422)["code"] == "INVALID_ARGUMENT"


@pytest.mark.parametrize(("owner", "read_function", "write_function", "values"), [
    ("M2", "get_approval_config", "update_approval_config", {
        "applicationScopes": [{"type": "GLOBAL", "id": None}],
        "approvalLevels": [{"level": 1, "approverId": "u1"}, {"level": 2, "approverId": "u2"}],
        "clockStart": "CURRENT_LEVEL", "timeoutSeconds": 86400, "checkIntervalSeconds": 60,
    }),
    ("M3", "get_timeout_config", "update_timeout_config", {"checkIntervalSeconds": 60, "rules": []}),
    ("D", "manage_public_config", "manage_public_config", {
        "authMethod": "PASSWORD", "notificationChannel": "EMAIL", "notificationRetryLimit": 2,
    }),
])
def test_other_config_forwards_to_owner_with_original_user(
    m1_client, monkeypatch, owner, read_function, write_function, values,
):
    forward = api.call_peer
    calls = []

    async def peer(settings, target, function, payload, actor):
        if function == "check_permission":
            return await forward(settings, target, function, payload, actor)
        assert (target, actor.mode, actor.user_credential) == (owner.lower(), "USER", "admin")
        calls.append((function, payload))
        return values | {"version": 2 if "expectedVersion" in payload else 1}

    monkeypatch.setattr(api, "call_peer", peer)
    assert call(m1_client, "get_config", {"owner": owner}, ADMIN) == {
        "owner": owner, "config": values | {"version": 1},
    }
    version = {"expectedVersion": 1, "requestId": str(uuid4())}
    assert call(m1_client, "update_config", {"owner": owner, "config": values, **version}, ADMIN) == {
        "owner": owner, "config": values | {"version": 2},
    }
    assert calls == [
        (read_function, {"operation": "GET"} if owner == "D" else {}),
        (write_function, values | version | ({"operation": "UPDATE"} if owner == "D" else {})),
    ]


def test_role_management_preserves_user_and_provider_denial(m1_client, monkeypatch, user_headers):
    from backend.d.role_schemas import ROLE_INPUT

    changes = {"operation": "CREATE_ROLE", "name": "教室管理员", "grants": [{
        "permissionCode": "m1.opening.manage", "scope": {"type": "SPACE", "id": "sp-school"},
    }], "requestId": str(uuid4())}
    created = {"roleId": "new-role", "name": changes["name"], "grants": changes["grants"],
               "status": "ACTIVE", "version": 1}
    calls = []

    async def peer(settings, target, function, payload, actor):
        assert (target, function, actor.mode) == ("d", "manage_roles", "USER")
        assert ROLE_INPUT.validate_python(payload).model_dump() == changes
        calls.append(actor.user_credential)
        if actor.user_credential != "admin":
            raise ApiError("FORBIDDEN", "当前用户没有角色管理权限")
        return created

    monkeypatch.setattr(api, "call_peer", peer)
    assert call(m1_client, "manage_roles", changes, ADMIN) == created
    assert call(m1_client, "manage_roles", changes, user_headers, 403)["code"] == "FORBIDDEN"
    assert calls == ["admin", "student1"]
