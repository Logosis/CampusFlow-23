"""Opt-in real HTTP scenario. Use only a fresh, isolated test Compose project.

Run explicitly with python -m pytest tests/m3/maintenance_http.py -q. The shared
compose fixture checks the project and APP_ENV. This test advances the test clock.
"""
import pytest

from backend.shared.clock import parse_time, utc_now
from tests.integration.test_journeys import audits, call, eventually, has_event, login, rid, slot, sync_success
from tests.integration.test_resilience import advance, compose, post, private_room

pytestmark = pytest.mark.integration


def test_checked_in_and_future_bookings_with_two_repairs(compose):
    # Other integration scenarios can leave personal bookings on the seed users.
    # Move to a fresh day before logging in, then reserve a new private room.
    advance(24 * 3600)
    room, seat = private_room()
    student, other, admin, dispatcher, tech, inspector = [
        login(account) for account in ('student1', 'student2', 'admin', 'dispatcher', 'technician', 'inspector')
    ]

    def reserve(user, period, expected=200):
        return call('m1', 'reserve_seat', dict(seatId=seat, requestId=rid(), **period), user, expected=expected)

    def reservation(user, original):
        return call('m1', 'get_my_reservation', {'reservationId': original['reservationId']}, user)

    def act(fn, user, work, **data):
        return call('m3', fn, dict(workOrderId=work['workOrderId'], expectedVersion=work['version'],
                                   requestId=rid(), **data), user)

    def detail(work):
        return call('m3', 'get_work_order', {'workOrderId': work['workOrderId']}, admin)['detail']

    def synced(work, state):
        data = eventually(lambda: detail(work), sync_success)
        assert data['seatSync']['result']['currentLimit']['state'] == state
        return data['workOrder']

    def assign(place):
        body = dict(spaceId=room, faultLocation=place, description='无法使用', requestId=rid())
        first = call('m3', 'report_fault', body, student)
        assert first['seatSync'] is None and first['workOrder']['status'] == 'WAITING_ASSIGNMENT'
        assert call('m3', 'report_fault', body, student)['workOrder'] == first['workOrder']
        result = act('dispatch_order', dispatcher, first['workOrder'], assigneeId='u-technician')
        assert result['seatSync'] is None and result['workOrder']['status'] == 'ASSIGNED'
        return result['workOrder']

    def finish(work):
        done = act('submit_completion', tech, work, summary='检修完成')
        assert done['workOrder']['status'] == 'WAITING_ACCEPTANCE'
        synced(work, 'ACTIVE')
        accepted = act('submit_acceptance', inspector, done['workOrder'],
                       completionId=done['recordId'], decision='PASS')
        assert accepted['workOrder']['status'] == 'ACCEPTED'
        synced(work, 'RELEASED')

    first, second = assign('窗边插座'), assign('门口照明')
    # Both reports and assignments leave the room bookable.
    current = reserve(student, slot(1))
    future = reserve(other, slot(2))
    advance(int((parse_time(current['startTime']) - utc_now()).total_seconds()))
    code = call('m1', 'get_check_in_code', {'spaceId': room}, admin)
    checked = call('m1', 'check_in', dict(reservationId=current['reservationId'], token=code['token'],
                   expectedVersion=current['version'], requestId=rid()), student)
    assert checked['status'] == 'CHECKED_IN' and checked['checkInTime']
    assert reservation(other, future)['status'] == 'RESERVED'

    first = synced(act('start_repair', tech, first)['workOrder'], 'ACTIVE')
    for user, original in [(student, checked), (other, future)]:
        assert reservation(user, original)['status'] == 'CANCELLED_MAINTENANCE'
    second = synced(act('start_repair', tech, second)['workOrder'], 'ACTIVE')
    target = slot(3)
    assert reserve(student, target, 409)['code'] == 'CONFLICT'
    notice_texts = []
    for user, original in [(student, checked), (other, future)]:
        cancelled = reservation(user, original)
        assert cancelled['status'] == 'CANCELLED_MAINTENANCE'
        assert cancelled['checkInTime'] == original['checkInTime']
        assert cancelled['version'] == original['version'] + 1
        eventually(lambda: audits(admin, 'M1', original['reservationId']), has_event('CANCEL_MAINTENANCE', 'M1'))
        # M1's existing event key identifies the exact cancellation, not any previous email.
        key = f"m1-maintenance-{original['reservationId']}-{cancelled['version']}"

        def notification():
            response = post('d', 'get_notification', {'requestId': key}, admin)
            body = response.json()
            if response.status_code == 404 and body['error']['code'] == 'NOT_FOUND':
                return None  # The asynchronous event may not yet be visible in D.
            assert response.status_code == 200 and body['ok'] and body['error'] is None
            return body['data']

        def submitted(result):
            assert result is not None
            assert result['kind'] == 'M1_MAINTENANCE_CANCELLED'
            assert result['businessId'] == original['reservationId']
            assert [d['recipientUserId'] for d in result['deliveries']] == [original['userId']]
            assert result['deliveries'][0]['status'] == 'SUBMITTED'
            assert result['deliveries'][0]['attemptCount'] == 1

        notice = eventually(notification, submitted)
        notice_texts.append((notice['title'], notice['body']))

    # M1 uses the same maintenance notice for both check-in states.
    assert notice_texts[0] == notice_texts[1]
    assert all(text.strip() for text in notice_texts[0])

    finish(first)
    synced(second, 'ACTIVE')
    availability = call('m1', 'get_room_availability', {'spaceId': room, **target}, source='m2')
    assert 'M3' in availability['blockedBy']
    assert reserve(student, target, 409)['code'] == 'CONFLICT'
    finish(second)
    control = reserve(student, target)
    assert control['status'] == 'RESERVED'
    # Positive control: M1 has processed a *later* missed check-in. The two
    # earlier maintenance cancellations must not also acquire a no-show audit.
    advance(int((parse_time(target['startTime']) - utc_now()).total_seconds()) + 16 * 60)
    eventually(lambda: audits(admin, 'M1', control['reservationId']), has_event('AUTO_CANCEL_NO_SHOW', 'M1'))
    assert reservation(student, control)['status'] == 'CANCELLED_NO_SHOW'
    for user, original in [(student, checked), (other, future)]:
        record = reservation(user, original)
        assert record['status'] == 'CANCELLED_MAINTENANCE'
        assert record['version'] == original['version'] + 1
        assert record['checkInTime'] == original['checkInTime']
        actions = [r['action'] for r in audits(admin, 'M1', original['reservationId'])]
        assert actions.count('CANCEL_MAINTENANCE') == 1 and 'AUTO_CANCEL_NO_SHOW' not in actions
