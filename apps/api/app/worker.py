"""Background worker: durable jobs, webhook retries, and retention (spec §40, §71, §73).

Run with::

    python -m app.worker

Design notes that matter:

**The database is the queue.** ``scheduled_jobs`` and ``webhook_deliveries`` are the queue tables,
not a cache in front of one. That means a job survives a restart, an operator can see exactly what
is pending, and there is no second source of truth to reconcile. Valkey, when present, is used for
rate limiting and room state — not for job durability.

**Claiming is atomic.** A job is claimed with a conditional ``UPDATE ... WHERE status='pending'``,
so two workers started by accident cannot both run the same job. Duplicate side effects (a
double-sent webhook, a double-charged call) are exactly the kind of bug that only appears in
production.

**Retries are bounded.** A job that keeps failing is moved to ``failed`` after ``max_attempts`` and
stops consuming the loop. Infinite retry of a poison job is a self-inflicted outage.

**Idle is not an error.** With no work to do the worker sleeps and logs at debug level. A worker
that logs a warning every second trains operators to ignore its output.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal
import sys
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, cast

from sqlalchemy import delete, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import configure_logging, get_logger
from app.db.session import check_database, dispose_engine, session_scope
from app.db.types import utcnow
from app.models.call import Call, CallState
from app.models.integration import (
    DeliveryStatus,
    JobStatus,
    ScheduledJob,
    Webhook,
    WebhookDelivery,
)
from app.services.webhook_delivery import apply_outcome, attempt_delivery

logger = get_logger(__name__)

#: How long to sleep when the queue is empty. Short enough that a due job is picked up promptly,
#: long enough that an idle worker is invisible in the logs.
IDLE_SLEEP_S = 5.0

#: How long to sleep after an unexpected loop error, so a persistent failure cannot spin the CPU.
ERROR_SLEEP_S = 15.0


# --------------------------------------------------------------------------------------
# Job handlers
# --------------------------------------------------------------------------------------


async def handle_webhook_retry(db: AsyncSession, job: ScheduledJob) -> dict[str, Any]:
    """Attempt every due webhook delivery. This is the retry pump for spec §40."""
    now = utcnow()
    due = (
        (
            await db.execute(
                select(WebhookDelivery)
                .where(
                    WebhookDelivery.status == DeliveryStatus.PENDING,
                    or_(
                        WebhookDelivery.next_attempt_at.is_(None),
                        WebhookDelivery.next_attempt_at <= now,
                    ),
                )
                .order_by(WebhookDelivery.next_attempt_at.asc().nullsfirst())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )

    if not due:
        return {"attempted": 0, "delivered": 0, "dead_lettered": 0}

    delivered = 0
    dead = 0
    for delivery in due:
        webhook = (
            await db.execute(select(Webhook).where(Webhook.id == delivery.webhook_id))
        ).scalar_one_or_none()
        if webhook is None or webhook.deleted_at is not None:
            delivery.status = DeliveryStatus.DEAD_LETTER
            delivery.error = "webhook no longer exists"
            delivery.next_attempt_at = None
            dead += 1
            continue

        delivery.status = DeliveryStatus.DELIVERING
        await db.flush()

        outcome = await attempt_delivery(delivery, webhook)
        status = apply_outcome(delivery, webhook, outcome)
        if status == DeliveryStatus.SUCCEEDED:
            delivered += 1
        elif status == DeliveryStatus.DEAD_LETTER:
            dead += 1
            logger.warning(
                "webhook delivery dead-lettered",
                extra={
                    "delivery_id": str(delivery.id),
                    "event": delivery.event_type,
                    "attempts": delivery.attempts,
                    "error": delivery.error,
                },
            )

    return {"attempted": len(due), "delivered": delivered, "dead_lettered": dead}


async def handle_retention_purge(db: AsyncSession, job: ScheduledJob) -> dict[str, Any]:
    """Delete call audio past its retention window (spec §72, §73).

    Recordings live in their own ``call_audio`` table precisely so they can be removed without
    touching the business record. Transcripts are kept; only audio is deleted. That is the
    deliberate reading of "retention": the recording is the sensitive artefact, while the
    transcript is what the business actually needs afterwards.

    Two passes, because both situations occur in practice:

    1. rows that already carry an ``expires_at`` — the normal path, set when the recording is made;
    2. rows with no ``expires_at`` whose call is older than their tenant's policy — the backfill
       path, so changing a retention policy actually takes effect on existing data instead of only
       on recordings made from that day forward.
    """
    from app.models.call import CallAudio
    from app.models.tenant import Tenant

    now = utcnow()

    expired = await db.execute(
        update(CallAudio)
        .where(
            CallAudio.deleted_at.is_(None),
            CallAudio.expires_at.is_not(None),
            CallAudio.expires_at <= now,
        )
        .values(deleted_at=now)
    )
    # `execute()` is typed as returning `Result`, but an UPDATE returns a `CursorResult` —
    # which is where `rowcount` lives. Casting documents that this is the DML path.
    purged = cast(CursorResult[Any], expired).rowcount or 0

    backfilled = 0
    tenants = (await db.execute(select(Tenant).where(Tenant.deleted_at.is_(None)))).scalars().all()
    for tenant in tenants:
        days = int(tenant.recording_retention_days or 0)
        if days <= 0:
            # Zero means "keep indefinitely" — an explicit choice, not an oversight.
            continue
        cutoff = now - timedelta(days=days)
        result = await db.execute(
            update(CallAudio)
            .where(
                CallAudio.tenant_id == tenant.id,
                CallAudio.deleted_at.is_(None),
                CallAudio.expires_at.is_(None),
                CallAudio.created_at < cutoff,
            )
            .values(deleted_at=now)
        )
        backfilled += cast(CursorResult[Any], result).rowcount or 0

    if purged or backfilled:
        logger.info(
            "retention purge deleted audio",
            extra={
                "expired": purged,
                "policy_backfill": backfilled,
                "tenants_checked": len(tenants),
            },
        )
    return {
        "audio_deleted_by_expiry": purged,
        "audio_deleted_by_policy": backfilled,
        "tenants_checked": len(tenants),
        "note": "audio rows are tombstoned via deleted_at; the storage backend is purged separately",
    }


async def handle_stale_call_reaper(db: AsyncSession, job: ScheduledJob) -> dict[str, Any]:
    """Close calls stuck in a live state.

    A crashed worker leaves a call in ``ACTIVE`` forever, which inflates concurrency accounting and
    eventually blocks new outbound calls. Reaping is not cosmetic — it is what stops one crash from
    degrading the platform for hours.
    """
    now = utcnow()
    stale_cutoff = now - timedelta(hours=2)

    stuck = (
        (
            await db.execute(
                select(Call).where(
                    Call.state.in_([CallState.INITIALIZING, CallState.RINGING, CallState.ACTIVE]),
                    Call.started_at.is_not(None),
                    Call.started_at < stale_cutoff,
                )
            )
        )
        .scalars()
        .all()
    )

    for call in stuck:
        call.state = CallState.COMPLETED
        call.ended_at = now
        if call.started_at is not None:
            call.duration_seconds = max(0, int((now - call.started_at).total_seconds()))
        # `failure_reason` is the model's field for "why did this end oddly"; there is no
        # `ended_reason` column and inventing one here would have produced a runtime AttributeError.
        call.failure_reason = "reaped: call exceeded the maximum expected duration"
        call.error_count = (call.error_count or 0) + 1

    if stuck:
        logger.warning("reaped stale calls", extra={"count": len(stuck)})
    return {"reaped": len(stuck), "cutoff_hours": 2}


async def handle_noop(db: AsyncSession, job: ScheduledJob) -> dict[str, Any]:
    """Explicit no-op for job types that are declared but not yet implemented.

    Succeeding with a note is better than failing: the job was recorded, the operator can see it
    ran, and the absence of behaviour is visible in the result rather than hidden behind an error.
    """
    return {"note": f"job type {job.job_type!r} has no handler yet; recorded and skipped"}


#: Registry mapping job type to handler. Campaign ticks and callback scheduling are declared here
#: so the queue is honest about what it will and will not execute.
JOB_HANDLERS: dict[str, Callable[[AsyncSession, ScheduledJob], Awaitable[dict[str, Any]]]] = {
    "webhook.retry": handle_webhook_retry,
    "retention.purge": handle_retention_purge,
    "calls.reap_stale": handle_stale_call_reaper,
    "campaign.tick": handle_noop,
    "callback.dispatch": handle_noop,
    "knowledge.reindex": handle_noop,
}

#: Job types created automatically on a schedule by the worker itself, with their period in seconds.
PERIODIC_JOBS: tuple[tuple[str, int], ...] = (
    ("webhook.retry", 30),
    ("calls.reap_stale", 900),
    ("retention.purge", 86_400),
)


# --------------------------------------------------------------------------------------
# Queue mechanics
# --------------------------------------------------------------------------------------


async def ensure_periodic_jobs(db: AsyncSession) -> int:
    """Make sure the recurring job types exist. Idempotent via ``idempotency_key``."""
    created = 0
    now = utcnow()
    for job_type, period in PERIODIC_JOBS:
        key = f"periodic:{job_type}"
        existing = (
            await db.execute(
                select(ScheduledJob).where(
                    ScheduledJob.idempotency_key == key,
                    ScheduledJob.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        db.add(
            ScheduledJob(
                tenant_id=None,
                job_type=job_type,
                status=JobStatus.PENDING,
                payload={"period_seconds": period},
                run_at=now,
                max_attempts=3,
                idempotency_key=key,
            )
        )
        created += 1
    if created:
        await db.flush()
    return created


async def claim_due_job(db: AsyncSession) -> ScheduledJob | None:
    """Atomically claim one due job, or return ``None``.

    The claim is a conditional UPDATE rather than a read-then-write. Two workers polling the same
    table would otherwise both read the same pending row and both run it — producing duplicate
    webhooks or duplicate outbound calls, which is a class of bug that is very hard to diagnose
    after the fact.
    """
    now = utcnow()
    candidate = (
        await db.execute(
            select(ScheduledJob)
            .where(
                ScheduledJob.status == JobStatus.PENDING,
                ScheduledJob.run_at <= now,
            )
            .order_by(ScheduledJob.run_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if candidate is None:
        return None

    claimed = await db.execute(
        update(ScheduledJob)
        .where(ScheduledJob.id == candidate.id, ScheduledJob.status == JobStatus.PENDING)
        .values(status=JobStatus.RUNNING, started_at=now)
    )
    if not cast(CursorResult[Any], claimed).rowcount:
        # Another worker got there first. Not an error.
        return None

    await db.refresh(candidate)
    return candidate


async def run_one_job(db: AsyncSession, job: ScheduledJob) -> None:
    """Execute a job and record its terminal state.

    ``attempts`` is incremented **here**, not in :func:`claim_due_job`, so the counter means
    "executions" regardless of how the job was obtained. Incrementing at claim time made the retry
    limit depend on the caller: a job run without claiming would keep ``attempts`` at zero and
    retry for ever, which is exactly the poison-job outage the limit exists to prevent.
    """
    job.attempts = (job.attempts or 0) + 1

    handler = JOB_HANDLERS.get(job.job_type)
    if handler is None:
        logger.warning("unknown job type", extra={"job_type": job.job_type, "job_id": str(job.id)})
        job.status = JobStatus.FAILED
        job.last_error = f"no handler registered for job type {job.job_type!r}"
        job.finished_at = utcnow()
        return

    try:
        result = await handler(db, job)
    except Exception as exc:
        job.last_error = f"{type(exc).__name__}: {exc}"
        if job.attempts >= job.max_attempts:
            job.status = JobStatus.FAILED
            job.finished_at = utcnow()
            logger.error(
                "job failed permanently",
                extra={"job_id": str(job.id), "job_type": job.job_type, "error": job.last_error},
            )
        else:
            # Exponential backoff, capped at 15 minutes, so a broken dependency is not hammered.
            delay = min(900, 30 * (2 ** max(0, job.attempts - 1)))
            job.status = JobStatus.PENDING
            job.run_at = utcnow() + timedelta(seconds=delay)
            logger.warning(
                "job failed, will retry",
                extra={
                    "job_id": str(job.id),
                    "job_type": job.job_type,
                    "attempt": job.attempts,
                    "retry_in_s": delay,
                    "error": job.last_error,
                },
            )
        return

    job.status = JobStatus.SUCCEEDED
    job.finished_at = utcnow()
    job.last_error = None
    job.result = result

    # Reschedule recurring jobs immediately, so the queue always has the next occurrence.
    if job.job_type in dict(PERIODIC_JOBS):
        period = dict(PERIODIC_JOBS)[job.job_type]
        job.status = JobStatus.PENDING
        job.run_at = utcnow() + timedelta(seconds=period)
        job.started_at = None
        job.finished_at = None

    logger.info("job completed", extra={"job_type": job.job_type, "result": result})


async def prune_finished_jobs(db: AsyncSession, *, keep_days: int = 30) -> int:
    """Remove old terminal jobs so the queue table does not grow without bound."""
    cutoff = utcnow() - timedelta(days=keep_days)
    result = await db.execute(
        delete(ScheduledJob).where(
            ScheduledJob.status.in_([JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED]),
            ScheduledJob.finished_at.is_not(None),
            ScheduledJob.finished_at < cutoff,
        )
    )
    return cast(CursorResult[Any], result).rowcount or 0


# --------------------------------------------------------------------------------------
# Loop
# --------------------------------------------------------------------------------------


class Worker:
    """The poll loop. One instance per process; concurrency comes from running several."""

    def __init__(self, *, once: bool = False, idle_sleep: float = IDLE_SLEEP_S) -> None:
        self.once = once
        self.idle_sleep = idle_sleep
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    async def run(self) -> int:
        ok, detail = await check_database()
        if not ok:
            logger.error("worker cannot start: database unreachable", extra={"detail": detail})
            return 1
        logger.info("worker started", extra={"database": detail, "once": self.once})

        # Register the periodic jobs and report the queue depth, so the first log line answers
        # "is this worker actually connected to the same queue the API writes to?".
        async with session_scope() as db:
            created = await ensure_periodic_jobs(db)
            pending = (
                (
                    await db.execute(
                        select(ScheduledJob).where(ScheduledJob.status == JobStatus.PENDING)
                    )
                )
                .scalars()
                .all()
            )
        logger.info(
            "queue ready",
            extra={"periodic_jobs_created": created, "pending_jobs": len(pending)},
        )

        while not self._stop.is_set():
            try:
                processed = await self.tick()
            except Exception as exc:
                logger.error("worker tick failed", extra={"error": f"{type(exc).__name__}: {exc}"})
                if self.once:
                    return 1
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=ERROR_SLEEP_S)
                continue

            if self.once:
                logger.info("single tick complete", extra={"jobs_run": processed})
                return 0

            if processed == 0:
                # Idle: wait, but wake immediately if a stop was requested.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self.idle_sleep)

        logger.info("worker stopped cleanly")
        return 0

    async def tick(self) -> int:
        """Run every currently-due job once. Returns how many were executed."""
        processed = 0
        # A bounded loop: if the queue is deep, do not hold the loop forever in one tick.
        for _ in range(20):
            async with session_scope() as db:
                job = await claim_due_job(db)
                if job is None:
                    break
                await run_one_job(db, job)
                processed += 1

        if processed:
            async with session_scope() as db:
                pruned = await prune_finished_jobs(db)
            if pruned:
                logger.info("pruned finished jobs", extra={"count": pruned})
        return processed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.worker", description="background worker")
    parser.add_argument(
        "--once",
        action="store_true",
        help="run every due job once and exit (useful in CI and for a cron-style deployment)",
    )
    parser.add_argument(
        "--idle-sleep",
        type=float,
        default=IDLE_SLEEP_S,
        help="seconds to wait when the queue is empty",
    )
    args = parser.parse_args(argv)

    configure_logging()
    worker = Worker(once=args.once, idle_sleep=args.idle_sleep)

    async def runner() -> int:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                # Windows does not support loop signal handlers for all signals; the KeyboardInterrupt
                # path below covers Ctrl+C there.
                loop.add_signal_handler(sig, worker.request_stop)
        try:
            return await worker.run()
        finally:
            await dispose_engine()

    try:
        return asyncio.run(runner())
    except KeyboardInterrupt:
        logger.info("worker interrupted")
        return 0


if __name__ == "__main__":
    sys.exit(main())
