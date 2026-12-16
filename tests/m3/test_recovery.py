import asyncio
from datetime import timedelta
from sqlalchemy import select, func
from backend.m3 import worker
from backend.m3.models import Outbox, Record, TimeoutConfig, StageCycle
from backend.m3.seed import seed_async
from tests.m3.conftest import FIXTURE
from tests.m3.test_lifecycle import assigned, mutate
from tests.m3.test_report_dispatch import report


def run_jobs(work_id=None):
    return asyncio.run(worker.process_jobs(work_id))


def test_unknown_repair_reconciles_original_id_and_release_overtakes_it(call, peers_double, db_factory):
    peers_double.fail['m1', 'change_room_limit'] = 'TRANSPORT'
    started = mutate(call, 'start_repair', assigned(call), 'technician')
    assert started['workOrder']['status'] == 'REPAIRING'
    assert started['seatSync']['status'] == 'UNKNOWN'
    repair_request = started['seatSync']['requestId']
    assert started['seatSync']['checkedAt'] is None
    completed = mutate(call, 'submit_completion', started['workOrder'], 'technician', summary='done')
    del peers_double.fail['m1', 'change_room_limit']
    accepted = mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector',
        completionId=completed['recordId'], decision='PASS')
    assert accepted['seatSync']['status'] == 'SUCCESS'
    assert accepted['seatSync']['sourceVersion'] > started['seatSync']['sourceVersion']
    assert accepted['seatSync']['result']['currentLimit']['state'] == 'RELEASED'
    before = len([c for c in peers_double.calls if c[0:2] == ('m1', 'change_room_limit')])
    run_jobs()
    after = len([c for c in peers_double.calls if c[0:2] == ('m1', 'change_room_limit')])
    assert before == after  # obsolete REPAIR is queried, never resent after RELEASE
    assert any(c[1] == 'get_room_limit' and c[2]['requestId'] == repair_request for c in peers_double.calls)
    with db_factory() as session:
        old = session.scalar(select(Outbox).where(Outbox.request_id == repair_request))
        assert old.status == 'UNKNOWN'


def test_unknown_write_retries_same_request_after_unknown_lookup(call, peers_double):
    w = assigned(call)
    peers_double.fail['m1', 'change_room_limit'] = 'UNAVAILABLE'
    result = mutate(call, 'start_repair', w, 'technician')
    key = result['seatSync']['requestId']
    del peers_double.fail['m1', 'change_room_limit']
    assert not run_jobs()
    writes = [c[2] for c in peers_double.calls if c[0:2] == ('m1', 'change_room_limit')]
    assert len(writes) == 2 and writes[0] == writes[1]
    assert writes[1]['requestId'] == key
    detail = call('get_work_tasks', {'purpose': 'REPAIR', 'workOrderId': w['workOrderId']}, 'technician')['items'][0]
    assert detail['seatSync']['status'] == 'SUCCESS'


def test_known_rejection_not_retried_and_query_error_does_not_reject(call, peers_double):
    peers_double.fail['m1', 'change_room_limit'] = 'CONFLICT'
    started = mutate(call, 'start_repair', assigned(call), 'technician')
    assert started['seatSync']['status'] == 'REJECTED'
    before = len(peers_double.calls)
    run_jobs()
    assert not any(c[0] == 'm1' for c in peers_double.calls[before:])
    peers_double.fail['m1', 'change_room_limit'] = 'UNAVAILABLE'
    started = mutate(call, 'start_repair', assigned(call), 'technician')
    peers_double.fail['m1', 'get_room_limit'] = 'FORBIDDEN'
    run_jobs()
    detail = call('get_work_tasks', {'purpose': 'REPAIR', 'workOrderId': started['workOrder']['workOrderId']}, 'technician')['items'][0]
    assert detail['seatSync']['status'] == 'UNKNOWN'


def test_notification_lost_receipt_is_queried_without_resend_and_audit_retries(call, peers_double, db_factory, monkeypatch):
    import httpx
    original = peers_double.handler
    lost = []
    def accepted_then_lost(request):
        result = original(request)
        if request.url.path.endswith('/d/send_notification') and not lost:
            lost.append(True)
            raise httpx.ReadTimeout('response lost after actual acceptance', request=request)
        return result
    monkeypatch.setattr(peers_double, 'handler', accepted_then_lost)
    peers_double.fail['d', 'audit'] = 'UNAVAILABLE'
    w = assigned(call)
    with db_factory() as s:
        jobs = list(s.scalars(select(Outbox).where(Outbox.kind == 'NOTIFICATION')))
        key = jobs[0].request_id
        assert jobs[0].status == 'UNKNOWN'
    del peers_double.fail['d', 'audit']
    run_jobs()
    assert len([c for c in peers_double.calls if c[1] == 'send_notification' and c[2]['requestId'] == key]) == 1
    assert any(c[1] == 'get_notification' and c[2]['requestId'] == key for c in peers_double.calls)
    with db_factory() as s:
        assert all(j.status == 'SUCCESS' for j in s.scalars(select(Outbox).where(Outbox.kind == 'AUDIT')))
        assert s.scalar(select(Outbox).where(Outbox.request_id == key)).status == 'ACCEPTED'


def test_unreceived_notification_replays_same_acceptance_request(call, peers_double, db_factory):
    peers_double.fail['d', 'send_notification'] = 'TRANSPORT'
    assigned(call)
    with db_factory() as session:
        job = session.scalar(select(Outbox).where(Outbox.kind == 'NOTIFICATION'))
        key, original = job.request_id, job.payload.copy()
        assert job.status == 'UNKNOWN'
    del peers_double.fail['d', 'send_notification']
    run_jobs()
    writes = [body for target, fn, body, *_ in peers_double.calls if fn == 'send_notification' and body['requestId'] == key]
    assert writes == [original, original]
    assert len(peers_double.notifications) == 1
    with db_factory() as session:
        assert session.scalar(select(Outbox).where(Outbox.request_id == key)).status == 'ACCEPTED'


def test_malformed_external_result_never_becomes_success(call, peers_double):
    peers_double.responses['m1', 'change_room_limit'] = {'requestStatus': 'SUCCESS'}
    started = mutate(call, 'start_repair', assigned(call), 'technician')
    assert started['seatSync']['status'] == 'UNKNOWN' and started['seatSync']['result'] is None


def test_timeout_each_cycle_once_and_no_automatic_release(call, now, db_factory, peers_double):
    asyncio.run(seed_async())
    w = report(call)['workOrder']
    now[0] += timedelta(hours=24)
    worker._scan_due()
    run_jobs()
    worker._scan_due()
    with db_factory() as s:
        events = list(s.scalars(select(Record).where(Record.kind == 'ESCALATE')))
        assert len(events) == 1 and events[0].data['configVersion'] == 1
        jobs = list(s.scalars(select(Outbox).where(Outbox.kind == 'NOTIFICATION')))
        assert jobs[0].payload['recipientUserIds'] == ['u-admin', 'u-supervisor']
        assert s.scalar(select(func.count()).select_from(Outbox).where(Outbox.kind == 'SEAT')) == 0
    dispatched = call('dispatch_order', dict(workOrderId=w['workOrderId'], assigneeId='u-technician', expectedVersion=1, requestId='d'), 'dispatcher')
    w = mutate(call, 'start_repair', dispatched['workOrder'], 'technician')['workOrder']
    now[0] += timedelta(hours=24)
    worker._scan_due()
    completed = mutate(call, 'submit_completion', w, 'technician', summary='done')
    returned = mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector', completionId=completed['recordId'], decision='FAIL')
    now[0] += timedelta(hours=24)
    worker._scan_due()
    with db_factory() as s:
        repairing = list(s.scalars(select(Record).where(Record.kind == 'ESCALATE')))
        assert [(r.data['stage'], r.data['cycle']) for r in repairing] == [('WAITING_ASSIGNMENT', 1), ('REPAIRING', 1), ('REPAIRING', 2)]


def test_seed_twice_preserves_configuration_and_business(call, db_factory):
    asyncio.run(seed_async())
    w = report(call)['workOrder']
    with db_factory() as s, s.begin():
        row = s.get(TimeoutConfig, 1)
        row.data = row.data | {'version': 5}
    asyncio.run(seed_async())
    with db_factory() as s:
        assert s.get(TimeoutConfig, 1).data['version'] == 5
        cycle = s.scalar(select(StageCycle).where(StageCycle.work_order_id == w['workOrderId']))
        assert cycle.config_version == 1 and cycle.rule['timeoutSeconds'] == 86400


def test_lost_response_and_expired_lease_recover_from_persisted_original_receipt(call, peers_double, db_factory, now):
    peers_double.fail['m1', 'change_room_limit'] = 'TRANSPORT'
    result = mutate(call, 'start_repair', assigned(call), 'technician')
    key = result['seatSync']['requestId']
    with db_factory() as session, session.begin():
        job = session.scalar(select(Outbox).where(Outbox.request_id == key))
        payload = job.payload
        job.lease_until = now[0] - timedelta(seconds=1)
    # The remote side committed, but its response was lost and the sender restarted.
    peers_double.limits[payload['businessId']] = {k: payload[k] for k in ('source', 'businessId', 'spaceId', 'startTime', 'endTime', 'sourceVersion')} | {'state': 'ACTIVE'}
    peers_double.requests[key] = 'SUCCESS'
    before = len([c for c in peers_double.calls if c[0:2] == ('m1', 'change_room_limit')])
    del peers_double.fail['m1', 'change_room_limit']
    run_jobs()
    with db_factory() as session:
        assert session.scalar(select(Outbox).where(Outbox.request_id == key)).status == 'SUCCESS'
    assert before == len([c for c in peers_double.calls if c[0:2] == ('m1', 'change_room_limit')])


def test_tick_failure_is_reported_and_subsequent_recovery_succeeds(call, peers_double, now):
    from backend.shared.errors import ApiError
    import pytest
    asyncio.run(seed_async())
    peers_double.fail['d', 'audit'] = 'UNAVAILABLE'
    report(call)
    with pytest.raises(ApiError):
        asyncio.run(worker.tick())
    del peers_double.fail['d', 'audit']
    now[0] += timedelta(seconds=5)
    asyncio.run(worker.tick())


def test_health_keeps_failure_until_real_compensation_recovers(call, peers_double, now):
    from queue import Queue
    from fastapi.testclient import TestClient
    from backend.shared.factory import create_app
    from backend.m3.api import router

    asyncio.run(seed_async())
    peers_double.fail['d', 'audit'] = 'UNAVAILABLE'
    report(call)
    cycles = Queue()

    async def tick():
        try:
            await worker.tick()
        finally:
            cycles.put(True)

    with TestClient(create_app('m3', router, tick=tick)) as client:
        cycles.get(timeout=5)
        assert client.get('/health').json()['data']['workerError'] is True
        attempts = len(peers_double.calls)
        for _ in range(4):
            now[0] += timedelta(seconds=1)
            cycles.get(timeout=5)
            assert client.get('/health').json()['data']['workerError'] is True
        assert len(peers_double.calls) == attempts  # preserve the five-second retry interval
        del peers_double.fail['d', 'audit']
        now[0] += timedelta(seconds=1)
        cycles.get(timeout=5)
        assert client.get('/health').json()['data']['workerError'] is False
        now[0] += timedelta(seconds=1)
        cycles.get(timeout=5)
        assert client.get('/health').json()['data']['workerError'] is False


def test_worker_reload_preserves_failure_and_active_lease_is_not_recovery(call, peers_double, now, db_factory):
    import importlib
    import pytest
    from backend.shared.errors import ApiError

    asyncio.run(seed_async())
    peers_double.fail['d', 'audit'] = 'UNAVAILABLE'
    report(call)
    with pytest.raises(ApiError):
        asyncio.run(worker.tick())
    # Recreate module-level state; only the database survives this worker reload.
    importlib.reload(worker)
    now[0] += timedelta(seconds=1)
    with pytest.raises(ApiError):
        asyncio.run(worker.tick())
    del peers_double.fail['d', 'audit']
    with db_factory() as session, session.begin():
        job = session.scalar(select(Outbox).where(Outbox.kind == 'AUDIT'))
        job.lease_until = now[0] + timedelta(seconds=30)
    now[0] += timedelta(seconds=4)
    with pytest.raises(ApiError):
        asyncio.run(worker.tick())  # skipping an in-flight job must not mean recovered
    now[0] += timedelta(seconds=30)
    asyncio.run(worker.tick())
    assert not worker._compensation_failed()


def test_interrupted_cycle_stays_failed_and_older_cycle_cannot_clear_newer_failure(call, now):
    import pytest
    from backend.shared.errors import ApiError

    asyncio.run(seed_async())
    old_cycle = worker._begin_compensation()  # process exits before it records completion
    now[0] += timedelta(seconds=1)
    with pytest.raises(ApiError):
        asyncio.run(worker.tick())
    now[0] += timedelta(seconds=4)
    new_cycle = worker._begin_compensation()
    worker._finish_compensation(old_cycle, False)
    assert worker._compensation_failed()
    worker._finish_compensation(new_cycle, False)
    assert not worker._compensation_failed()


def test_success_without_matching_current_limit_is_unknown(call, peers_double):
    def malformed(body):
        return dict(source='M3', businessId=body['businessId'], spaceId=body['spaceId'],
            maxProcessedVersion=body['sourceVersion'], currentLimit=None, queriedRequestId=body['requestId'],
            requestStatus='SUCCESS', message='bad receipt')
    peers_double.responses['m1', 'change_room_limit'] = malformed
    result = mutate(call, 'start_repair', assigned(call), 'technician')
    assert result['seatSync']['status'] == 'UNKNOWN'


def test_unconfigured_timeouts_fail_health_worker_until_seed(call):
    import pytest
    from backend.shared.errors import ApiError
    with pytest.raises(ApiError, match='超时规则尚未初始化'):
        asyncio.run(worker.tick())
    asyncio.run(seed_async())
    asyncio.run(worker.tick())


def pending_notification(call, peers_double, monkeypatch):
    # Only change D's initial response. Its next lookup will show submitted deliveries.
    original = peers_double.handler

    def accepted_pending(request):
        result = original(request)
        if request.url.path.endswith('/d/send_notification'):
            data = result.json()['data']
            data['deliveries'] = [d | dict(status='PENDING', lastAttemptAt=None,
                attemptCount=0, reason='QUEUED') for d in data['deliveries']]
            return peers_double.ok(data)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(peers_double, 'handler', accepted_pending)
        return assigned(call)


def test_accepted_notification_survives_missing_delivery_lookup(call, peers_double, db_factory, monkeypatch):
    w = pending_notification(call, peers_double, monkeypatch)
    with db_factory() as session:
        job = session.scalar(select(Outbox).where(Outbox.kind == 'NOTIFICATION'))
        accepted = job.result
        assert job.status == 'ACCEPTED' and all(d['status'] == 'PENDING' for d in accepted['deliveries'])
    peers_double.fail['d', 'get_notification'] = 'NOT_FOUND'
    peers_double.fail['d', 'send_notification'] = 'FORBIDDEN'
    assert run_jobs(w['workOrderId'])
    with db_factory() as session:
        job = session.scalar(select(Outbox).where(Outbox.kind == 'NOTIFICATION'))
        assert job.status == 'ACCEPTED' and job.result == accepted
    assert len([b for _, fn, b, *_ in peers_double.calls if fn == 'send_notification']) == 1
    del peers_double.fail['d', 'get_notification']
    assert not run_jobs(w['workOrderId'])
    with db_factory() as session:
        job = session.scalar(select(Outbox).where(Outbox.kind == 'NOTIFICATION'))
        assert all(d['status'] == 'SUBMITTED' for d in job.result['deliveries'])


def test_reconciliation_checks_limit_state_and_version_without_losing_history(call, peers_double):
    peers_double.fail['m1', 'change_room_limit'] = 'TRANSPORT'
    started = mutate(call, 'start_repair', assigned(call), 'technician')
    w, sync = started['workOrder'], started['seatSync']
    limit = dict(source='M3', businessId=w['workOrderId'], spaceId=w['spaceId'], startTime=None,
                 endTime=None, sourceVersion=sync['sourceVersion'], state='ACTIVE')
    receipt = dict(source='M3', businessId=w['workOrderId'], spaceId=w['spaceId'],
                   maxProcessedVersion=sync['sourceVersion'], queriedRequestId=sync['requestId'],
                   requestStatus='SUCCESS', message='查询原下架记录', currentLimit=limit)

    def latest():
        return call('get_work_order', {'workOrderId': w['workOrderId']})['detail']['seatSync']

    for inconsistent in [None, limit | {'state': 'RELEASED'}, limit | {'sourceVersion': 1},
                         limit | {'sourceVersion': 10}, limit | {'startTime': w['createdAt']}]:
        peers_double.responses['m1', 'get_room_limit'] = receipt | {'currentLimit': inconsistent}
        assert run_jobs()
        assert latest()['status'] == 'UNKNOWN' and latest()['checkedAt'] is None
    peers_double.responses['m1', 'get_room_limit'] = receipt
    assert not run_jobs()
    assert latest()['status'] == 'SUCCESS' and latest()['result'] == receipt
    assert len([b for _, fn, b, *_ in peers_double.calls if fn == 'change_room_limit']) == 1


def test_unattempted_repair_never_sent_after_acceptance(call, peers_double, monkeypatch):
    w = assigned(call)
    async def interrupted(work_id):
        # Crash window between the business commit and the first attempt to contact M1.
        return True
    with monkeypatch.context() as patch:
        patch.setattr(worker, 'process_jobs', interrupted)
        started = mutate(call, 'start_repair', w, 'technician')
        assert started['seatSync']['status'] == 'PENDING'
        completed = mutate(call, 'submit_completion', started['workOrder'], 'technician', summary='修好')
    accepted = mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector',
                      completionId=completed['recordId'], decision='PASS')
    assert accepted['seatSync']['status'] == 'SUCCESS'
    assert not run_jobs()
    writes = [b['action'] for _, fn, b, *_ in peers_double.calls if fn == 'change_room_limit']
    assert writes == ['RELEASE']
    assert peers_double.limits[w['workOrderId']]['state'] == 'RELEASED'


def test_timeout_scan_obeys_interval_and_preserves_active_limit(call, now, peers_double):
    asyncio.run(seed_async())
    cfg = call('get_timeout_config', {}, 'admin', source='m1')
    assert cfg['checkIntervalSeconds'] == 60
    assert {rule['timeoutSeconds'] for rule in cfg['rules']} == {86400}
    call('update_timeout_config', dict(expectedVersion=cfg['version'], requestId='short',
        checkIntervalSeconds=60, rules=[r | {'timeoutSeconds': 10} for r in cfg['rules']]),
        'admin', source='m1')
    w = mutate(call, 'start_repair', assigned(call), 'technician')['workOrder']
    def escalations():
        return call('get_work_order', {'workOrderId': w['workOrderId']}, 'admin')['detail']['escalations']
    asyncio.run(worker.tick())
    now[0] += timedelta(seconds=59)
    asyncio.run(worker.tick())
    assert not escalations()  # Due, but the next configured poll has not arrived.
    for delta in (1, 60):
        now[0] += timedelta(seconds=delta)
        asyncio.run(worker.tick())
        events = escalations()
        assert len(events) == 1 and events[0]['stage'] == 'REPAIRING'
        assert events[0]['cycle'] == 1 and events[0]['configVersion'] == 2
        assert peers_double.limits[w['workOrderId']]['state'] == 'ACTIVE'
    sends = [b for _, fn, b, *_ in peers_double.calls
             if fn == 'send_notification' and b['kind'] == 'M3_TIMEOUT_ESCALATED']
    assert len(sends) == 1 and sends[0]['recipientUserIds'] == ['u-admin', 'u-supervisor']


def test_reconciliation_distinguishes_old_success_from_current_release(call, peers_double, monkeypatch):
    import httpx
    original = peers_double.handler
    def lose_repair_receipt(request):
        result = original(request)
        if request.url.path.endswith('/m1/change_room_limit') and result.json()['data']['currentLimit']['state'] == 'ACTIVE':
            raise httpx.ReadTimeout('lost', request=request)
        return result

    w = assigned(call)
    request = dict(workOrderId=w['workOrderId'], expectedVersion=w['version'], requestId='start')
    with monkeypatch.context() as patch:
        patch.setattr(peers_double, 'handler', lose_repair_receipt)
        peers_double.fail['m1', 'get_room_limit'] = 'UNAVAILABLE'
        started = call('start_repair', request, 'technician')
        assert started['seatSync']['status'] == 'UNKNOWN'
        completed = mutate(call, 'submit_completion', started['workOrder'], 'technician', summary='完成')
        accepted = mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector',
                          completionId=completed['recordId'], decision='PASS')
    del peers_double.fail['m1', 'get_room_limit']
    assert not run_jobs()
    replay = call('start_repair', request, 'technician')['seatSync']
    assert replay['status'] == 'SUCCESS' and replay['requestId'] == started['seatSync']['requestId']
    assert replay['result']['currentLimit']['state'] == 'RELEASED'
    assert replay['sourceVersion'] < replay['result']['currentLimit']['sourceVersion'] == accepted['seatSync']['sourceVersion']
    assert [b['action'] for _, fn, b, *_ in peers_double.calls if fn == 'change_room_limit'] == ['REPAIR', 'RELEASE']


def test_claimed_but_unsent_repair_rechecks_for_newer_release(call, peers_double, db_factory, monkeypatch):
    w = assigned(call)
    async def paused(work_id):
        return True
    with monkeypatch.context() as patch:
        patch.setattr(worker, 'process_jobs', paused)
        started = mutate(call, 'start_repair', w, 'technician')
        with db_factory() as session:
            job_id = session.scalar(select(Outbox.id).where(Outbox.kind == 'SEAT'))
        claim = worker._claim(job_id)
        completed = mutate(call, 'submit_completion', started['workOrder'], 'technician', summary='完成')
        mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector',
               completionId=completed['recordId'], decision='PASS')
    # The worker resumes before M1 receives the release.
    asyncio.run(worker._process(claim))
    assert not run_jobs()
    assert [b['action'] for _, fn, b, *_ in peers_double.calls if fn == 'change_room_limit'] == ['RELEASE']


def test_unconfirmed_repair_does_not_fail_health_after_confirmed_release(call, peers_double, now):
    asyncio.run(seed_async())
    peers_double.fail['m1', 'change_room_limit'] = 'TRANSPORT'
    first = mutate(call, 'start_repair', assigned(call), 'technician')
    completed = mutate(call, 'submit_completion', first['workOrder'], 'technician', summary='完成')
    del peers_double.fail['m1', 'change_room_limit']
    accepted = mutate(call, 'submit_acceptance', completed['workOrder'], 'inspector',
                      completionId=completed['recordId'], decision='PASS')
    assert accepted['seatSync']['result']['currentLimit']['state'] == 'RELEASED'
    asyncio.run(worker.tick())
    before = len([1 for target, *_ in peers_double.calls if target == 'm1'])
    now[0] += timedelta(seconds=5)
    asyncio.run(worker.tick())
    assert len([1 for target, *_ in peers_double.calls if target == 'm1']) == before
    assert not worker._compensation_failed()


def test_repair_cannot_be_reconciled_with_nonexistent_local_release(call, peers_double):
    peers_double.fail['m1', 'change_room_limit'] = 'TRANSPORT'
    result = mutate(call, 'start_repair', assigned(call), 'technician')
    w, sync = result['workOrder'], result['seatSync']
    impossible = dict(source='M3', businessId=w['workOrderId'], spaceId=w['spaceId'], startTime=None,
                      endTime=None, state='RELEASED', sourceVersion=w['version'] + 1)
    peers_double.responses['m1', 'get_room_limit'] = dict(source='M3', businessId=w['workOrderId'],
        spaceId=w['spaceId'], queriedRequestId=sync['requestId'], requestStatus='SUCCESS',
        maxProcessedVersion=impossible['sourceVersion'], currentLimit=impossible, message='解除')
    assert run_jobs()
    assert call('get_work_order', {'workOrderId': w['workOrderId']})['detail']['seatSync']['status'] == 'UNKNOWN'


def test_unexpected_delivery_lookup_error_preserves_acceptance(call, peers_double, db_factory, monkeypatch):
    import pytest
    w = pending_notification(call, peers_double, monkeypatch)
    original = peers_double.handler
    def broken_lookup(request):
        if request.url.path.endswith('/d/get_notification'):
            raise RuntimeError('delivery lookup interrupted')
        return original(request)
    with monkeypatch.context() as patch:
        patch.setattr(peers_double, 'handler', broken_lookup)
        with pytest.raises(RuntimeError, match='lookup interrupted'):
            run_jobs(w['workOrderId'])
    with db_factory() as session:
        job = session.scalar(select(Outbox).where(Outbox.kind == 'NOTIFICATION'))
        assert job.status == 'ACCEPTED' and job.result and job.lease_until is None
    assert not run_jobs()
    assert len([b for _, fn, b, *_ in peers_double.calls if fn == 'send_notification']) == 1
