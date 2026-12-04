"""Durable failure details, status mirroring and execution claims."""

import asyncio
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.research_status import (
    DEGRADATION_CONFLICT_DETECTION,
    FAILURE_SEARCH_ERROR,
    FAILURE_TIMEOUT,
    STAGE_SYNTHESIS,
    STATUS_COMPLETED,
    STATUS_PENDING,
    STATUS_PLANNING,
    STATUS_RESEARCHING,
    STATUS_SYNTHESIS_FAILED,
)
from app.db.session import AsyncSessionLocal, engine
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository


async def create_owner(session: AsyncSession) -> UUID:
    """Persist an owner so research sessions satisfy the user foreign key."""

    owner = User(
        email=f"m4_owner_{uuid4().hex[:12]}@example.com",
        name="M4 Test Owner",
        password_hash="not-a-real-hash",
        is_verified=True,
    )
    session.add(owner)
    await session.commit()
    await session.refresh(owner)

    return owner.id


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_engine():
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


@pytest.mark.asyncio
async def test_save_checkpoint_mirrors_status_onto_session(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    assert created.status == STATUS_PENDING

    await repository.save_checkpoint(
        created.id,
        {
            "status": STATUS_RESEARCHING,
            "error": None,
            "failure_reason": None,
            "degradations": [],
        },
    )

    detail = await repository.get_by_id(created.id, user_id=owner_id)

    assert detail is not None
    assert detail.status == STATUS_RESEARCHING
    assert detail.workflow_state["status"] == STATUS_RESEARCHING

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_checkpoint_never_regresses_a_completed_session(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    created.status = STATUS_COMPLETED
    await db_session.commit()

    saved = await repository.save_checkpoint(
        created.id,
        {"status": STATUS_RESEARCHING, "error": None},
    )

    assert saved is not None
    assert saved.status == STATUS_COMPLETED

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_mark_failed_persists_details_and_checkpoint(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    await repository.claim_for_execution(created.id)
    await repository.save_checkpoint(
        created.id,
        {"status": STATUS_RESEARCHING, "error": None},
    )

    failed = await repository.mark_failed(
        created.id,
        error="Search service failed.",
        failure_reason=FAILURE_SEARCH_ERROR,
    )

    assert failed is not None
    assert failed.status == STATUS_SYNTHESIS_FAILED
    assert failed.error == "Search service failed."
    assert failed.failure_reason == FAILURE_SEARCH_ERROR
    assert failed.workflow_state["status"] == STATUS_SYNTHESIS_FAILED
    assert failed.workflow_state["error"] == "Search service failed."
    assert failed.workflow_state["failure_reason"] == FAILURE_SEARCH_ERROR

    # Idempotent: a repeated failure write must not replace the first
    # failure's metadata.
    again = await repository.mark_failed(
        created.id,
        error="Second failure.",
        failure_reason=FAILURE_TIMEOUT,
    )

    assert again is not None
    assert again.status == STATUS_SYNTHESIS_FAILED
    assert again.error == "Search service failed."
    assert again.failure_reason == FAILURE_SEARCH_ERROR

    fetched = await repository.get_by_id(created.id, user_id=owner_id)

    assert fetched is not None
    assert fetched.status == STATUS_SYNTHESIS_FAILED
    assert fetched.error == "Search service failed."
    assert fetched.failure_reason == FAILURE_SEARCH_ERROR

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_mark_failed_never_overwrites_a_completed_session(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    created.status = STATUS_COMPLETED
    created.final_report = "Real report."
    await db_session.commit()

    result = await repository.mark_failed(
        created.id,
        error="Late failure.",
        failure_reason=FAILURE_TIMEOUT,
    )

    assert result is not None
    assert result.status == STATUS_COMPLETED
    assert result.final_report == "Real report."
    assert result.error is None

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_mark_failed_on_missing_session(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)

    result = await repository.mark_failed(
        uuid4(),
        error="Missing.",
        failure_reason=FAILURE_SEARCH_ERROR,
    )

    assert result is None


@pytest.mark.asyncio
async def test_claim_for_execution_is_exclusive(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    first = await repository.claim_for_execution(created.id)

    assert first is not None
    assert first.status == STATUS_PLANNING

    second = await repository.claim_for_execution(created.id)

    assert second is None

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_claim_for_execution_rejects_terminal_sessions(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    await repository.mark_failed(
        created.id,
        error="Failed.",
        failure_reason=FAILURE_SEARCH_ERROR,
    )

    assert await repository.claim_for_execution(created.id) is None

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_save_result_round_trips_failure_and_degradations(
    db_session: AsyncSession,
) -> None:
    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    degradations = [
        {
            "stage": STAGE_SYNTHESIS,
            "reason": DEGRADATION_CONFLICT_DETECTION,
            "detail": "What are the employment effects?",
        }
    ]

    await repository.save_result(
        created.id,
        status=STATUS_COMPLETED,
        research_plan={"goal": "Question?", "subquestions": []},
        sources=[],
        evidence=[],
        findings=[],
        citations=[],
        finding_citations=[],
        conflicts=[],
        sufficiency_score=0.8,
        sufficiency_reasons=[],
        confidence=0.7,
        final_report="Report.",
        error=None,
        failure_reason=None,
        degradations=degradations,
    )

    fetched = await repository.get_by_id(created.id, user_id=owner_id)

    assert fetched is not None
    assert fetched.status == STATUS_COMPLETED
    assert fetched.error is None
    assert fetched.failure_reason is None
    assert fetched.degradations == degradations

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_failure_details_are_scoped_to_the_owner(
    db_session: AsyncSession,
) -> None:
    """M3 isolation still holds for failure details."""

    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)
    other_owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )
    await repository.mark_failed(
        created.id,
        error="Search service failed.",
        failure_reason=FAILURE_SEARCH_ERROR,
    )

    foreign = await repository.get_by_id(created.id, user_id=other_owner_id)

    assert foreign is None

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_checkpoint_after_claim_does_not_regress_to_pending(
    db_session: AsyncSession,
) -> None:
    """LangGraph echoes the input state first; that must not undo a claim."""

    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )

    claimed = await repository.claim_for_execution(created.id)

    assert claimed is not None
    assert claimed.status == STATUS_PLANNING

    await repository.save_checkpoint(
        created.id,
        {
            "status": STATUS_PENDING,
            "question": created.question,
            "error": None,
        },
    )

    fetched = await repository.get_by_id(created.id, user_id=owner_id)

    assert fetched is not None
    assert fetched.status == STATUS_PLANNING
    assert fetched.workflow_state["status"] == STATUS_PLANNING

    await repository.delete(created.id, user_id=owner_id)


async def _save_completed_result(
    repository: ResearchSessionRepository,
    research_id: UUID,
    *,
    final_report: str = "Late report.",
) -> object:
    return await repository.save_result(
        research_id,
        status=STATUS_COMPLETED,
        research_plan={"goal": "Question?", "subquestions": []},
        sources=[],
        evidence=[],
        findings=[],
        citations=[],
        finding_citations=[],
        conflicts=[],
        sufficiency_score=0.8,
        sufficiency_reasons=[],
        confidence=0.7,
        final_report=final_report,
        error=None,
        failure_reason=None,
        degradations=[],
    )


@pytest.mark.asyncio
async def test_late_save_result_cannot_overwrite_a_failure(
    db_session: AsyncSession,
) -> None:
    """Ordering 1: mark_failed, then a late save_result(completed)."""

    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )
    await repository.claim_for_execution(created.id)

    failed = await repository.mark_failed(
        created.id,
        error="Search service failed.",
        failure_reason=FAILURE_SEARCH_ERROR,
    )

    assert failed is not None
    assert failed.status == STATUS_SYNTHESIS_FAILED

    late = await _save_completed_result(repository, created.id)

    assert late is not None
    assert late.status == STATUS_SYNTHESIS_FAILED
    assert late.final_report is None
    assert late.error == "Search service failed."
    assert late.failure_reason == FAILURE_SEARCH_ERROR

    fetched = await repository.get_by_id(created.id, user_id=owner_id)

    assert fetched is not None
    assert fetched.status == STATUS_SYNTHESIS_FAILED
    assert fetched.final_report is None
    assert fetched.error == "Search service failed."
    assert fetched.failure_reason == FAILURE_SEARCH_ERROR

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_late_failure_cannot_overwrite_a_completed_result(
    db_session: AsyncSession,
) -> None:
    """Ordering 2: save_result(completed), then a late mark_failed."""

    repository = ResearchSessionRepository(db_session)
    owner_id = await create_owner(db_session)

    created = await repository.create(
        "What are the effects of AI automation?",
        user_id=owner_id,
    )
    await repository.claim_for_execution(created.id)

    saved = await _save_completed_result(
        repository,
        created.id,
        final_report="Real report.",
    )

    assert saved is not None
    assert saved.status == STATUS_COMPLETED

    late = await repository.mark_failed(
        created.id,
        error="Late failure.",
        failure_reason=FAILURE_TIMEOUT,
    )

    assert late is not None
    assert late.status == STATUS_COMPLETED
    assert late.final_report == "Real report."
    assert late.error is None
    assert late.failure_reason is None

    fetched = await repository.get_by_id(created.id, user_id=owner_id)

    assert fetched is not None
    assert fetched.status == STATUS_COMPLETED
    assert fetched.final_report == "Real report."
    assert fetched.error is None
    assert fetched.failure_reason is None

    await repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_terminal_writes_are_safe_across_separate_sessions() -> None:
    """Both orderings must hold through independent sessions and transactions."""

    async with AsyncSessionLocal() as setup_session:
        setup_repository = ResearchSessionRepository(setup_session)
        owner_id = await create_owner(setup_session)

        failed_first = await setup_repository.create(
            "What are the effects of AI automation?",
            user_id=owner_id,
        )
        completed_first = await setup_repository.create(
            "What are the effects of AI automation?",
            user_id=owner_id,
        )

    # Ordering 1 in its own transaction: failure lands before the result.
    async with AsyncSessionLocal() as failure_session:
        failure_repository = ResearchSessionRepository(failure_session)
        await failure_repository.claim_for_execution(failed_first.id)
        await failure_repository.mark_failed(
            failed_first.id,
            error="Search service failed.",
            failure_reason=FAILURE_SEARCH_ERROR,
        )

    async with AsyncSessionLocal() as late_result_session:
        late_result_repository = ResearchSessionRepository(late_result_session)
        late = await _save_completed_result(
            late_result_repository,
            failed_first.id,
        )

        assert late is not None
        assert late.status == STATUS_SYNTHESIS_FAILED
        assert late.final_report is None
        assert late.failure_reason == FAILURE_SEARCH_ERROR

    # Ordering 2 in its own transaction: the result lands before the failure.
    async with AsyncSessionLocal() as result_session:
        result_repository = ResearchSessionRepository(result_session)
        await result_repository.claim_for_execution(completed_first.id)
        await _save_completed_result(
            result_repository,
            completed_first.id,
            final_report="Real report.",
        )

    async with AsyncSessionLocal() as late_failure_session:
        late_failure_repository = ResearchSessionRepository(late_failure_session)
        late_failure = await late_failure_repository.mark_failed(
            completed_first.id,
            error="Late failure.",
            failure_reason=FAILURE_TIMEOUT,
        )

        assert late_failure is not None
        assert late_failure.status == STATUS_COMPLETED
        assert late_failure.final_report == "Real report."
        assert late_failure.error is None

    async with AsyncSessionLocal() as verify_session:
        verify_repository = ResearchSessionRepository(verify_session)

        failed_detail = await verify_repository.get_by_id(
            failed_first.id,
            user_id=owner_id,
        )
        completed_detail = await verify_repository.get_by_id(
            completed_first.id,
            user_id=owner_id,
        )

        assert failed_detail is not None
        assert failed_detail.status == STATUS_SYNTHESIS_FAILED
        assert failed_detail.final_report is None
        assert failed_detail.error == "Search service failed."
        assert failed_detail.failure_reason == FAILURE_SEARCH_ERROR

        assert completed_detail is not None
        assert completed_detail.status == STATUS_COMPLETED
        assert completed_detail.final_report == "Real report."
        assert completed_detail.error is None
        assert completed_detail.failure_reason is None

        await verify_repository.delete(failed_first.id, user_id=owner_id)
        await verify_repository.delete(completed_first.id, user_id=owner_id)


async def _wait_until_a_terminal_write_is_blocked(
    timeout_seconds: float = 5.0,
) -> bool:
    """Wait until PostgreSQL reports a transaction waiting on a row lock.

    The competing writer runs in another connection, so the only shared state
    to observe is the database itself. Polling ``pg_locks`` proves the write
    is actually waiting on a lock instead of merely not having started yet.
    The loop is bounded and returns as soon as the waiter appears.
    """

    deadline = asyncio.get_running_loop().time() + timeout_seconds

    while asyncio.get_running_loop().time() < deadline:
        async with AsyncSessionLocal() as observer:
            result = await observer.execute(
                text(
                    "SELECT count(*) FROM pg_locks "
                    "WHERE NOT granted "
                    "AND locktype = 'transactionid'"
                )
            )

            if result.scalar_one() > 0:
                return True

        await asyncio.sleep(0.05)

    return False


async def _hold_lock_until_released_then_fail(
    research_id: UUID,
    lock_held: asyncio.Event,
    release_lock: asyncio.Event,
) -> None:
    """Lock the session, signal the lock, then commit a failure."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        locked = await repository._lock_session(research_id)

        assert locked is not None

        lock_held.set()

        await release_lock.wait()

        await repository.mark_failed(
            research_id,
            error="Search service failed.",
            failure_reason=FAILURE_SEARCH_ERROR,
        )


async def _hold_lock_until_released_then_complete(
    research_id: UUID,
    lock_held: asyncio.Event,
    release_lock: asyncio.Event,
) -> None:
    """Lock the session, signal the lock, then commit a completion."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        locked = await repository._lock_session(research_id)

        assert locked is not None

        lock_held.set()

        await release_lock.wait()

        await _save_completed_result(
            repository,
            research_id,
            final_report="Real report.",
        )


async def _late_completion(
    research_id: UUID,
    started: asyncio.Event,
) -> object:
    """Attempt a completion in its own connection and transaction."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        started.set()

        return await _save_completed_result(repository, research_id)


async def _late_failure(
    research_id: UUID,
    started: asyncio.Event,
) -> object:
    """Attempt a failure in its own connection and transaction."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        started.set()

        return await repository.mark_failed(
            research_id,
            error="Late failure.",
            failure_reason=FAILURE_TIMEOUT,
        )


@pytest.mark.asyncio
async def test_concurrent_late_completion_waits_for_a_failure_lock() -> None:
    """Failure wins: a conflicting completion blocks on the row lock."""

    async with AsyncSessionLocal() as setup_session:
        setup_repository = ResearchSessionRepository(setup_session)
        owner_id = await create_owner(setup_session)

        created = await setup_repository.create(
            "What are the effects of AI automation?",
            user_id=owner_id,
        )

        await setup_repository.save_checkpoint(
            created.id,
            {"status": STATUS_RESEARCHING, "error": None},
        )

    lock_held = asyncio.Event()
    release_lock = asyncio.Event()

    failure_task = asyncio.create_task(
        _hold_lock_until_released_then_fail(
            created.id,
            lock_held,
            release_lock,
        )
    )

    await asyncio.wait_for(lock_held.wait(), timeout=5)

    started = asyncio.Event()
    completion_task = asyncio.create_task(
        _late_completion(created.id, started)
    )

    await asyncio.wait_for(started.wait(), timeout=5)

    assert await _wait_until_a_terminal_write_is_blocked()
    assert not completion_task.done()

    release_lock.set()

    await asyncio.wait_for(failure_task, timeout=10)
    late = await asyncio.wait_for(completion_task, timeout=10)

    assert late is not None
    assert late.status == STATUS_SYNTHESIS_FAILED
    assert late.final_report is None
    assert late.error == "Search service failed."
    assert late.failure_reason == FAILURE_SEARCH_ERROR
    assert late.workflow_state["status"] == STATUS_SYNTHESIS_FAILED

    async with AsyncSessionLocal() as verify_session:
        verify_repository = ResearchSessionRepository(verify_session)
        detail = await verify_repository.get_by_id(
            created.id,
            user_id=owner_id,
        )

        assert detail is not None
        assert detail.status == STATUS_SYNTHESIS_FAILED
        assert detail.final_report is None
        assert detail.error == "Search service failed."
        assert detail.failure_reason == FAILURE_SEARCH_ERROR

        await verify_repository.delete(created.id, user_id=owner_id)


@pytest.mark.asyncio
async def test_concurrent_late_failure_waits_for_a_completion_lock() -> None:
    """Completion wins: a conflicting failure blocks on the row lock."""

    async with AsyncSessionLocal() as setup_session:
        setup_repository = ResearchSessionRepository(setup_session)
        owner_id = await create_owner(setup_session)

        created = await setup_repository.create(
            "What are the effects of AI automation?",
            user_id=owner_id,
        )

        await setup_repository.save_checkpoint(
            created.id,
            {"status": STATUS_RESEARCHING, "error": None},
        )

    lock_held = asyncio.Event()
    release_lock = asyncio.Event()

    completion_holder = asyncio.create_task(
        _hold_lock_until_released_then_complete(
            created.id,
            lock_held,
            release_lock,
        )
    )

    await asyncio.wait_for(lock_held.wait(), timeout=5)

    started = asyncio.Event()
    failure_task = asyncio.create_task(
        _late_failure(created.id, started)
    )

    await asyncio.wait_for(started.wait(), timeout=5)

    assert await _wait_until_a_terminal_write_is_blocked()
    assert not failure_task.done()

    release_lock.set()

    await asyncio.wait_for(completion_holder, timeout=10)
    late = await asyncio.wait_for(failure_task, timeout=10)

    assert late is not None
    assert late.status == STATUS_COMPLETED
    assert late.final_report == "Real report."
    assert late.error is None
    assert late.failure_reason is None
    assert late.workflow_state["status"] == STATUS_COMPLETED

    async with AsyncSessionLocal() as verify_session:
        verify_repository = ResearchSessionRepository(verify_session)
        detail = await verify_repository.get_by_id(
            created.id,
            user_id=owner_id,
        )

        assert detail is not None
        assert detail.status == STATUS_COMPLETED
        assert detail.final_report == "Real report."
        assert detail.error is None
        assert detail.failure_reason is None

        await verify_repository.delete(created.id, user_id=owner_id)
