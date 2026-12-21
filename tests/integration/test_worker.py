"""Background worker and webhook-delivery tests.

These cover the parts of the system that have no HTTP surface and therefore no other test: the job
queue's claim semantics, retry/backoff arithmetic, dead-lettering, and retention.

The two properties worth guarding hardest are:

* **A job is claimed exactly once.** Two workers polling the same table must not both run the same
  job; duplicate outbound calls or duplicate webhooks are the kind of bug that is discovered by a
  customer rather than by a test.
* **Retries are bounded.** A poison job must stop consuming the queue instead of retrying forever.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from app.db.types import utcnow
from app.models.integration import (
    DeliveryStatus,
    JobStatus,
    ScheduledJob,
    Webhook,
    WebhookDelivery,
)
from app.services.webhook_delivery import (
    BACKOFF_SCHEDULE,
    DeliveryOutcome,
    apply_outcome,
    next_attempt_delay,
    sign_payload,
    validate_target,
    verify_signature,
)
from sqlalchemy import select

pytestmark = pytest.mark.integration


# --------------------------------------------------------------------------------------
# Signing
# --------------------------------------------------------------------------------------


def test_signature_round_trip_and_tamper_detection():
    body = b'{"event":"call.ended"}'
    signature, timestamp = sign_payload("s3cret", body)
    assert signature.startswith("sha256=")
    assert verify_signature("s3cret", body, signature, timestamp)

    # A different secret must not verify.
    assert not verify_signature("wrong", body, signature, timestamp)
    # A tampered body must not verify.
    assert not verify_signature("s3cret", body + b" ", signature, timestamp)


def test_signature_rejects_replay_outside_the_tolerance_window():
    body = b"{}"
    # Signed two hours ago: outside the 5-minute default tolerance.
    old_timestamp = int(utcnow().timestamp()) - 7200
    signature, _ = sign_payload("s3cret", body, old_timestamp)
    assert not verify_signature("s3cret", body, signature, old_timestamp)


# --------------------------------------------------------------------------------------
# SSRF defence
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "allowed", "reason_fragment"),
    [
        ("https://hooks.example.com/x", [], "no allowed_hosts"),
        ("https://hooks.example.com/x", ["other.example"], "not in allowed_hosts"),
        ("ftp://hooks.example.com/x", ["hooks.example.com"], "unsupported scheme"),
        ("http://127.0.0.1:8080/x", ["127.0.0.1"], "private"),
        ("http://localhost/x", ["localhost"], "private"),
        ("http://169.254.169.254/latest/meta-data", ["169.254.169.254"], "private"),
    ],
)
def test_target_validation_refuses_unsafe_destinations(url, allowed, reason_fragment):
    ok, reason = validate_target(url, allowed)
    assert not ok, f"{url} should have been refused"
    assert reason_fragment in reason, reason


def test_target_validation_accepts_an_allowlisted_public_host():
    ok, reason = validate_target("https://hooks.example.com/ingest", ["hooks.example.com"])
    assert ok, reason


def test_allowlist_permits_subdomains_but_not_lookalikes():
    assert validate_target("https://a.hooks.example.com/x", ["hooks.example.com"])[0]
    # A host that merely *ends with* the allowed string must not pass.
    assert not validate_target("https://hooks.example.com.evil.test/x", ["hooks.example.com"])[0]


# --------------------------------------------------------------------------------------
# Retry arithmetic and the delivery state machine
# --------------------------------------------------------------------------------------


def test_backoff_is_monotonic_and_bounded():
    delays = [next_attempt_delay(n) for n in range(len(BACKOFF_SCHEDULE) + 5)]
    assert delays == sorted(delays), "backoff must never decrease"
    assert delays[-1] == BACKOFF_SCHEDULE[-1], "backoff must saturate, not grow without bound"
    assert delays[0] >= 5, "the first retry must not be immediate"


def _delivery_and_webhook(max_retries: int = 3) -> tuple[WebhookDelivery, Webhook]:
    tenant = uuid.uuid4()
    webhook = Webhook(
        id=uuid.uuid4(),
        tenant_id=tenant,
        name=f"hook-{uuid.uuid4().hex[:6]}",
        url="https://hooks.example.com/x",
        events=["call.ended"],
        enabled=True,
        max_retries=max_retries,
        timeout_s=5.0,
        headers={},
        allowed_hosts=["hooks.example.com"],
    )
    delivery = WebhookDelivery(
        id=uuid.uuid4(),
        tenant_id=tenant,
        webhook_id=webhook.id,
        event_type="call.ended",
        payload={"a": 1},
        status=DeliveryStatus.PENDING,
        attempts=0,
    )
    return delivery, webhook


def test_successful_attempt_marks_delivered():
    delivery, webhook = _delivery_and_webhook()
    status = apply_outcome(delivery, webhook, DeliveryOutcome(ok=True, status_code=200))
    assert status == DeliveryStatus.SUCCEEDED
    assert delivery.delivered_at is not None
    assert delivery.next_attempt_at is None


def test_transient_failure_schedules_a_retry_rather_than_dead_lettering():
    delivery, webhook = _delivery_and_webhook(max_retries=5)
    status = apply_outcome(delivery, webhook, DeliveryOutcome(ok=False, error="timeout"))
    assert status == DeliveryStatus.PENDING
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is not None
    assert delivery.next_attempt_at > utcnow() - timedelta(seconds=1)


def test_retries_are_bounded_and_end_in_the_dead_letter():
    delivery, webhook = _delivery_and_webhook(max_retries=2)
    status = DeliveryStatus.PENDING
    for _ in range(2):
        status = apply_outcome(delivery, webhook, DeliveryOutcome(ok=False, error="HTTP 500"))
    assert status == DeliveryStatus.DEAD_LETTER, "a job that keeps failing must stop being retried"
    assert delivery.next_attempt_at is None


def test_permanent_failure_dead_letters_immediately():
    """A 404 will never become a 200 — retrying it five times only delays the truth."""
    delivery, webhook = _delivery_and_webhook(max_retries=5)
    status = apply_outcome(
        delivery,
        webhook,
        DeliveryOutcome(ok=False, status_code=404, error="HTTP 404", permanent=True),
    )
    assert status == DeliveryStatus.DEAD_LETTER
    assert delivery.attempts == 1
    assert "not retried" in (delivery.error or "")


# --------------------------------------------------------------------------------------
# Job queue mechanics
# --------------------------------------------------------------------------------------


async def _make_job(db_session, **overrides) -> ScheduledJob:
    defaults = {
        "tenant_id": None,
        "job_type": "test.job",
        "status": JobStatus.PENDING,
        "payload": {},
        "run_at": utcnow() - timedelta(seconds=1),
        "max_attempts": 3,
        "idempotency_key": f"test:{uuid.uuid4().hex}",
    }
    defaults.update(overrides)
    job = ScheduledJob(**defaults)
    db_session.add(job)
    await db_session.flush()
    return job


async def _cleanup_calls(db_session, call_ids: list[uuid.UUID]) -> None:
    """Remove test calls so they do not affect other tests.

    The session fixture commits on exit, so simply not committing is not enough. This matters more
    than it looks: an ``ACTIVE`` call left behind counts against the tenant's concurrency ceiling
    and changes the refusal reason other tests observe.
    """
    from app.models.call import Call, CallAudio
    from sqlalchemy import delete

    await db_session.execute(delete(CallAudio).where(CallAudio.call_id.in_(call_ids)))
    await db_session.execute(delete(Call).where(Call.id.in_(call_ids)))
    await db_session.commit()


async def test_claim_takes_a_job_exactly_once(db_session):
    """The second claim must find nothing, even though the job is still PENDING-scheduled."""
    from app.worker import claim_due_job

    job = await _make_job(db_session)

    first = await claim_due_job(db_session)
    assert first is not None
    assert first.id == job.id
    assert first.status == JobStatus.RUNNING

    # Immediately claiming again must not hand out the same job.
    second = await claim_due_job(db_session)
    assert second is None or second.id != job.id, "the same job was claimed twice"

    await db_session.commit()


async def test_claim_ignores_jobs_scheduled_for_the_future(db_session):
    from app.worker import claim_due_job

    await _make_job(db_session, run_at=utcnow() + timedelta(hours=1))
    await db_session.commit()
    # Only look for our own job; other tests may have left due jobs behind.
    claimed = await claim_due_job(db_session)
    assert claimed is None or claimed.run_at <= utcnow()


async def test_a_failing_job_retries_then_fails_permanently(db_session):
    """A handler that always raises must stop consuming the queue after max_attempts."""
    from app.worker import JOB_HANDLERS, run_one_job

    async def exploding(db, job):
        raise RuntimeError("simulated handler failure")

    JOB_HANDLERS["test.exploding"] = exploding
    try:
        job = await _make_job(db_session, job_type="test.exploding", max_attempts=2)

        await run_one_job(db_session, job)
        assert job.status == JobStatus.PENDING, "first failure should retry"
        assert job.last_error and "simulated handler failure" in job.last_error
        assert job.run_at > utcnow(), "retry must be scheduled in the future"

        await run_one_job(db_session, job)
        assert job.status == JobStatus.FAILED, "second failure must exhaust max_attempts"
        assert job.finished_at is not None
    finally:
        JOB_HANDLERS.pop("test.exploding", None)
        await db_session.rollback()


async def test_unknown_job_type_fails_rather_than_silently_succeeding(db_session):
    from app.worker import run_one_job

    job = await _make_job(db_session, job_type="no.such.handler")
    await run_one_job(db_session, job)
    assert job.status == JobStatus.FAILED
    assert job.last_error and "no handler" in job.last_error
    await db_session.commit()


async def test_periodic_jobs_are_registered_only_once(db_session):
    from app.worker import PERIODIC_JOBS, ensure_periodic_jobs

    first = await ensure_periodic_jobs(db_session)
    await db_session.commit()
    second = await ensure_periodic_jobs(db_session)
    await db_session.commit()

    assert second == 0, "a second worker start duplicated the periodic jobs"
    assert first <= len(PERIODIC_JOBS)

    # Exactly one live row per periodic job type.
    for job_type, _period in PERIODIC_JOBS:
        rows = (
            (
                await db_session.execute(
                    select(ScheduledJob).where(
                        ScheduledJob.idempotency_key == f"periodic:{job_type}",
                        ScheduledJob.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1, f"{job_type} has {len(rows)} live rows"


async def test_retention_purge_tombstones_expired_audio_only(db_session, tenant_id):
    """Expired audio is marked deleted; audio still inside its window is untouched."""
    from app.models.call import Call, CallAudio
    from app.worker import handle_retention_purge

    tenant = uuid.UUID(tenant_id)
    call_id = uuid.uuid4()
    db_session.add(Call(id=call_id, tenant_id=tenant, direction="inbound", state="completed"))
    expired = CallAudio(
        tenant_id=tenant,
        call_id=call_id,
        track="mixed",
        storage_key="k/expired.wav",
        expires_at=utcnow() - timedelta(days=1),
    )
    fresh = CallAudio(
        tenant_id=tenant,
        call_id=call_id,
        track="caller",
        storage_key="k/fresh.wav",
        expires_at=utcnow() + timedelta(days=30),
    )
    db_session.add_all([expired, fresh])
    await db_session.flush()

    job = await _make_job(db_session, job_type="retention.purge")
    result = await handle_retention_purge(db_session, job)

    assert result["audio_deleted_by_expiry"] >= 1
    # The session factory runs with autoflush=False, so refresh() would reload the pre-change row
    # and silently discard what we are trying to verify. Flush first to assert against the database.
    await db_session.flush()
    await db_session.refresh(expired)
    await db_session.refresh(fresh)
    assert expired.deleted_at is not None, "expired audio should have been tombstoned"
    assert fresh.deleted_at is None, "audio inside its retention window must not be deleted"
    await db_session.commit()
    await _cleanup_calls(db_session, [call_id])


async def test_stale_call_reaper_closes_abandoned_calls(db_session, tenant_id):
    """A call left ACTIVE by a crash must be closed, or it blocks concurrency forever."""
    from app.models.call import Call, CallState
    from app.worker import handle_stale_call_reaper

    tenant = uuid.UUID(tenant_id)
    stale = Call(
        tenant_id=tenant,
        direction="inbound",
        state=CallState.ACTIVE,
        started_at=utcnow() - timedelta(hours=5),
    )
    recent = Call(
        tenant_id=tenant,
        direction="inbound",
        state=CallState.ACTIVE,
        started_at=utcnow() - timedelta(minutes=5),
    )
    db_session.add_all([stale, recent])
    await db_session.flush()

    job = await _make_job(db_session, job_type="calls.reap_stale")
    result = await handle_stale_call_reaper(db_session, job)

    assert result["reaped"] >= 1
    await db_session.flush()
    await db_session.refresh(stale)
    await db_session.refresh(recent)
    assert stale.state == CallState.COMPLETED
    assert stale.ended_at is not None
    assert stale.duration_seconds > 0
    assert recent.state == CallState.ACTIVE, "a live call must not be reaped"
    await db_session.commit()
    # Without this the ACTIVE call would count against the tenant's concurrency ceiling and change
    # what other tests observe from the outbound endpoint.
    await _cleanup_calls(db_session, [stale.id, recent.id])


# --------------------------------------------------------------------------------------
# campaign.tick / callback.dispatch / knowledge.reindex
# --------------------------------------------------------------------------------------
#
# These three job types used to be registered as handle_noop — declared, visible, and doing
# nothing. The tests below pin the behaviour that replaced the no-op: deferral without a
# transport (nothing is dialled, nothing burns an attempt, the reason is visible on the
# row), reconciliation of finished calls back into campaign/callback state, and a reindex
# that either refreshes, honestly skips, or advances its next due time instead of hot-
# looping the queue.


def _open_window_campaign_kwargs() -> dict:
    """Campaign settings that never gate on weekday/time, so tests are day-independent."""
    return {
        "allowed_weekdays": [0, 1, 2, 3, 4, 5, 6],
        "calling_window": [],
        "require_consent": False,
        "max_concurrency": 2,
        "max_retries": 1,
        "retry_spacing_minutes": 60,
    }


async def _published_agent(db_session, tenant: str):
    from app.models.agent import Agent, AgentDirection, AgentStatus

    agent = Agent(
        tenant_id=uuid.UUID(tenant),
        name=f"worker-test-{uuid.uuid4().hex[:8]}",
        status=AgentStatus.PUBLISHED,
        direction=AgentDirection.BOTH,
    )
    db_session.add(agent)
    await db_session.flush()
    return agent


async def test_campaign_tick_defers_queued_rows_without_transport(db_session, tenant_id):
    """No transport ⇒ nothing is dialled, no attempt is consumed, the reason is on the row."""
    from app.models.campaign import Campaign, CampaignContact, CampaignStatus, ContactState
    from app.worker import handle_campaign_tick

    agent = await _published_agent(db_session, tenant_id)
    campaign = Campaign(
        tenant_id=uuid.UUID(tenant_id),
        agent_id=agent.id,
        name=f"tick-{uuid.uuid4().hex[:8]}",
        status=CampaignStatus.RUNNING,
        **_open_window_campaign_kwargs(),
    )
    db_session.add(campaign)
    await db_session.flush()

    row = CampaignContact(
        tenant_id=uuid.UUID(tenant_id),
        campaign_id=campaign.id,
        phone="+493055501001",
        state=ContactState.QUEUED,
        next_attempt_at=utcnow() - timedelta(seconds=30),
    )
    db_session.add(row)
    await db_session.commit()

    job = await _make_job(db_session, job_type="campaign.tick")
    result = await handle_campaign_tick(db_session, job)

    await db_session.refresh(row)
    assert result["dispatched"] == 0, "no call may be placed without a transport"
    assert row.state == ContactState.QUEUED, "a deferred row must stay queued"
    assert (row.attempts or 0) == 0, "deferral must not consume an attempt"
    assert row.skip_reason and "SIP is not configured" in row.skip_reason
    assert row.next_attempt_at is not None and row.next_attempt_at > utcnow()

    # Cleanup: contacts cascade with the campaign. Flush between deletes — there is no
    # relationship() between Campaign and Agent, so the unit-of-work cannot order them,
    # and campaigns.agent_id is RESTRICT (agent must go last).
    await db_session.delete(campaign)
    await db_session.flush()
    await db_session.delete(agent)
    await db_session.commit()


async def test_campaign_tick_finalises_a_finished_successful_call(db_session, tenant_id):
    from app.models.call import Call, CallDirection, CallOutcomeEnum, CallState
    from app.models.campaign import Campaign, CampaignContact, CampaignStatus, ContactState
    from app.worker import handle_campaign_tick

    agent = await _published_agent(db_session, tenant_id)
    campaign = Campaign(
        tenant_id=uuid.UUID(tenant_id),
        agent_id=agent.id,
        name=f"fin-{uuid.uuid4().hex[:8]}",
        status=CampaignStatus.RUNNING,
        **_open_window_campaign_kwargs(),
    )
    db_session.add(campaign)
    await db_session.flush()

    now = utcnow()
    call = Call(
        tenant_id=uuid.UUID(tenant_id),
        agent_id=agent.id,
        campaign_id=campaign.id,
        direction=CallDirection.OUTBOUND,
        state=CallState.COMPLETED,
        outcome=CallOutcomeEnum.SUCCESS,
        started_at=now - timedelta(minutes=2),
        ended_at=now - timedelta(minutes=1),
        to_number="+493055501002",
    )
    db_session.add(call)
    await db_session.flush()

    row = CampaignContact(
        tenant_id=uuid.UUID(tenant_id),
        campaign_id=campaign.id,
        phone="+493055501002",
        state=ContactState.ATTEMPTING,
        call_id=call.id,
        attempts=1,
    )
    db_session.add(row)
    await db_session.commit()

    job = await _make_job(db_session, job_type="campaign.tick")
    result = await handle_campaign_tick(db_session, job)

    await db_session.refresh(row)
    await db_session.refresh(campaign)
    assert row.state == ContactState.COMPLETED, "a successful call must complete its contact"
    assert campaign.completed_contacts >= 1
    assert result["finalized"] >= 1

    await db_session.delete(campaign)
    await db_session.flush()
    await db_session.delete(call)
    await db_session.flush()
    await db_session.delete(agent)
    await db_session.commit()


async def test_campaign_tick_requeues_a_failed_attempt_within_the_retry_limit(
    db_session, tenant_id
):
    from app.models.call import Call, CallDirection, CallState
    from app.models.campaign import Campaign, CampaignContact, CampaignStatus, ContactState
    from app.worker import handle_campaign_tick

    agent = await _published_agent(db_session, tenant_id)
    campaign = Campaign(
        tenant_id=uuid.UUID(tenant_id),
        agent_id=agent.id,
        name=f"retry-{uuid.uuid4().hex[:8]}",
        status=CampaignStatus.RUNNING,
        **_open_window_campaign_kwargs(),
    )
    db_session.add(campaign)
    await db_session.flush()

    now = utcnow()
    call = Call(
        tenant_id=uuid.UUID(tenant_id),
        agent_id=agent.id,
        campaign_id=campaign.id,
        direction=CallDirection.OUTBOUND,
        state=CallState.FAILED,
        failure_reason="carrier rejected the call",
        started_at=now - timedelta(minutes=2),
        ended_at=now - timedelta(minutes=1),
        to_number="+493055501003",
    )
    db_session.add(call)
    await db_session.flush()

    row = CampaignContact(
        tenant_id=uuid.UUID(tenant_id),
        campaign_id=campaign.id,
        phone="+493055501003",
        state=ContactState.ATTEMPTING,
        call_id=call.id,
        attempts=1,  # campaign.max_retries is 1... need headroom → set max_retries=2 below
    )
    campaign.max_retries = 2
    db_session.add(row)
    await db_session.commit()

    job = await _make_job(db_session, job_type="campaign.tick")
    result = await handle_campaign_tick(db_session, job)

    await db_session.refresh(row)
    assert row.state == ContactState.QUEUED, "a failed attempt within the limit must requeue"
    assert row.next_attempt_at is not None and row.next_attempt_at > utcnow()
    assert row.skip_reason and "carrier rejected" in row.skip_reason
    assert result["retried"] >= 1

    await db_session.delete(campaign)
    await db_session.flush()
    await db_session.delete(call)
    await db_session.flush()
    await db_session.delete(agent)
    await db_session.commit()


async def test_callback_dispatch_reconciles_and_defers_without_transport(db_session, tenant_id):
    """A finished call completes its callback; a due one defers with attempts counted."""
    from app.models.call import Call, CallDirection, CallOutcomeEnum, CallState
    from app.models.contact import Callback, CallbackStatus
    from app.worker import handle_callback_dispatch

    now = utcnow()

    finished_call = Call(
        tenant_id=uuid.UUID(tenant_id),
        direction=CallDirection.OUTBOUND,
        state=CallState.COMPLETED,
        outcome=CallOutcomeEnum.SUCCESS,
        started_at=now - timedelta(minutes=3),
        ended_at=now - timedelta(minutes=2),
        to_number="+493055502001",
    )
    db_session.add(finished_call)
    await db_session.flush()

    settled = Callback(
        tenant_id=uuid.UUID(tenant_id),
        phone="+493055502001",
        status=CallbackStatus.IN_PROGRESS,
        call_id=finished_call.id,
        attempts=1,
        scheduled_at=now - timedelta(minutes=10),
    )
    due = Callback(
        tenant_id=uuid.UUID(tenant_id),
        phone="+493055502002",
        status=CallbackStatus.PENDING,
        scheduled_at=now - timedelta(minutes=1),
        attempts=0,
    )
    db_session.add_all([settled, due])
    await db_session.commit()

    job = await _make_job(db_session, job_type="callback.dispatch")
    result = await handle_callback_dispatch(db_session, job)

    await db_session.refresh(settled)
    await db_session.refresh(due)
    assert settled.status == CallbackStatus.COMPLETED, "a successful call must settle its callback"
    assert settled.completed_at is not None
    assert result["completed"] >= 1
    assert due.status == CallbackStatus.PENDING, "without transport the callback stays pending"
    assert (due.attempts or 0) == 1, "deferral must count the attempt visibly"
    assert result["deferred"] >= 1

    await db_session.delete(settled)
    await db_session.delete(due)
    await db_session.delete(finished_call)
    await db_session.commit()


async def test_knowledge_reindex_refreshes_and_advances_stale_sources(db_session, tenant_id):
    """A stale fetchable source is re-ingested (honestly failing without content); an
    unsupported one is skipped — both must advance next_refresh_at so neither hot-loops."""
    from app.models.knowledge import (
        IngestionStatus,
        KnowledgeBase,
        KnowledgeSource,
        SourceType,
    )
    from app.worker import handle_knowledge_reindex

    base = KnowledgeBase(
        tenant_id=uuid.UUID(tenant_id),
        name=f"kb-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(base)
    await db_session.flush()

    stale_past = utcnow() - timedelta(hours=1)
    txt = KnowledgeSource(
        tenant_id=uuid.UUID(tenant_id),
        knowledge_base_id=base.id,
        name="stale txt",
        source_type=SourceType.TXT,
        uri=None,  # nothing to fetch: ingestion must fail honestly, not pretend
        next_refresh_at=stale_past,
        refresh_interval_hours=6,
    )
    web = KnowledgeSource(
        tenant_id=uuid.UUID(tenant_id),
        knowledge_base_id=base.id,
        name="stale website",
        source_type=SourceType.WEBSITE,
        uri="https://example.invalid/page",
        next_refresh_at=stale_past,
        refresh_interval_hours=6,
    )
    db_session.add_all([txt, web])
    await db_session.commit()

    job = await _make_job(db_session, job_type="knowledge.reindex")
    result = await handle_knowledge_reindex(db_session, job)

    await db_session.refresh(txt)
    await db_session.refresh(web)
    assert result["due"] >= 2
    assert result["failed"] >= 1, "a source with no content must report a failed refresh"
    assert txt.status == IngestionStatus.FAILED
    assert txt.error, "the failure must carry a reason"
    assert result["skipped"] >= 1, "a website source has no crawler and must be skipped"
    assert txt.next_refresh_at is not None and txt.next_refresh_at > utcnow(), (
        "a failed refresh must advance next_refresh_at or the queue would hot-loop"
    )
    assert web.next_refresh_at is not None and web.next_refresh_at > utcnow()

    # Children first: the ORM has no relationship() from KnowledgeBase to its sources, so
    # the unit-of-work cannot order these (sources also cascade at the DB level).
    await db_session.delete(web)
    await db_session.delete(txt)
    await db_session.flush()
    await db_session.delete(base)
    await db_session.commit()
