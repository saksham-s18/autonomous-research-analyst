from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from app.core.security import hash_password
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.research_session import ResearchSession
from app.models.user import User


@pytest_asyncio.fixture
async def raw_client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client


@pytest.fixture
def mock_background_research():
    with patch("app.api.research.run_research_in_background") as mock:
        yield mock


@pytest.mark.asyncio
async def test_unauthenticated_requests_blocked(raw_client: httpx.AsyncClient):
    # Unauthenticated GET
    res_list = await raw_client.get("/api/research")
    assert res_list.status_code == 401
    assert "Authentication required" in res_list.json()["detail"]

    # Unauthenticated POST
    res_create = await raw_client.post(
        "/api/research",
        json={"question": "Unauthenticated test question?"},
    )
    assert res_create.status_code == 401


@pytest.mark.asyncio
async def test_unverified_user_blocked(raw_client: httpx.AsyncClient):
    email = f"unverified_{uuid4().hex[:8]}@example.com"
    password = "Password123!"

    # Register
    await raw_client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": "Unverified User"},
    )

    # Login without verifying
    login_res = await raw_client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login_res.status_code == 200
    cookies = login_res.cookies

    # Try creating research -> 403 Forbidden
    res = await raw_client.post(
        "/api/research",
        json={"question": "Should be blocked by verification check"},
        cookies=cookies,
    )
    assert res.status_code == 403
    assert "Email verification required" in res.json()["detail"]

    # Try listing research -> 403 Forbidden
    res_list = await raw_client.get(
        "/api/research",
        cookies=cookies,
    )
    assert res_list.status_code == 403

    # Every read path is blocked for unverified users too
    unknown_id = uuid4()
    assert (
        await raw_client.get(
            f"/api/research/{unknown_id}",
            cookies=cookies,
        )
    ).status_code == 403
    assert (
        await raw_client.get(
            f"/api/research/{unknown_id}/status",
            cookies=cookies,
        )
    ).status_code == 403
    assert (
        await raw_client.delete(
            f"/api/research/{unknown_id}",
            cookies=cookies,
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_multi_user_research_isolation(
    raw_client: httpx.AsyncClient,
    mock_background_research,
):
    # Setup User A (verified)
    user_a_email = f"usera_{uuid4().hex[:8]}@example.com"
    user_b_email = f"userb_{uuid4().hex[:8]}@example.com"
    password = "Password123!"

    async with AsyncSessionLocal() as session:
        user_a = User(
            email=user_a_email,
            password_hash=hash_password(password),
            name="User A",
            is_verified=True,
        )
        user_b = User(
            email=user_b_email,
            password_hash=hash_password(password),
            name="User B",
            is_verified=True,
        )
        session.add_all([user_a, user_b])
        await session.commit()

    # Login User A
    res_login_a = await raw_client.post(
        "/api/auth/login",
        json={"email": user_a_email, "password": password},
    )
    assert res_login_a.status_code == 200
    cookies_a = res_login_a.cookies

    # Login User B
    res_login_b = await raw_client.post(
        "/api/auth/login",
        json={"email": user_b_email, "password": password},
    )
    assert res_login_b.status_code == 200
    cookies_b = res_login_b.cookies

    # User A creates a research session
    create_res = await raw_client.post(
        "/api/research",
        json={"question": "User A secret topic"},
        cookies=cookies_a,
    )
    assert create_res.status_code == 201
    research_id = create_res.json()["id"]

    # User A can get their research
    get_res_a = await raw_client.get(
        f"/api/research/{research_id}",
        cookies=cookies_a,
    )
    assert get_res_a.status_code == 200
    assert get_res_a.json()["id"] == research_id

    # User A sees it in their list
    list_res_a = await raw_client.get(
        "/api/research",
        cookies=cookies_a,
    )
    assert list_res_a.status_code == 200
    assert any(item["id"] == research_id for item in list_res_a.json())

    # User B CANNOT see User A's session in their list
    list_res_b = await raw_client.get(
        "/api/research",
        cookies=cookies_b,
    )
    assert list_res_b.status_code == 200
    assert not any(item["id"] == research_id for item in list_res_b.json())

    # User B CANNOT get User A's session -> 404
    get_res_b = await raw_client.get(
        f"/api/research/{research_id}",
        cookies=cookies_b,
    )
    assert get_res_b.status_code == 404

    # User B CANNOT get User A's session status -> 404
    status_res_b = await raw_client.get(
        f"/api/research/{research_id}/status",
        cookies=cookies_b,
    )
    assert status_res_b.status_code == 404
    assert status_res_b.json()["detail"] == "Research session not found."

    # User B CANNOT delete User A's session -> 404
    del_res_b = await raw_client.delete(
        f"/api/research/{research_id}",
        cookies=cookies_b,
    )
    assert del_res_b.status_code == 404

    # User A CAN delete their session -> 204
    del_res_a = await raw_client.delete(
        f"/api/research/{research_id}",
        cookies=cookies_a,
    )
    assert del_res_a.status_code == 204


@pytest.mark.asyncio
async def test_cross_user_research_status_isolation(
    raw_client: httpx.AsyncClient,
    mock_background_research,
):
    """Explicit regression test: User B cannot retrieve User A's research status (HTTP 404)."""
    user_a_email = f"usera_status_{uuid4().hex[:8]}@example.com"
    user_b_email = f"userb_status_{uuid4().hex[:8]}@example.com"
    password = "Password123!"

    async with AsyncSessionLocal() as session:
        user_a = User(
            email=user_a_email,
            password_hash=hash_password(password),
            name="User A Status",
            is_verified=True,
        )
        user_b = User(
            email=user_b_email,
            password_hash=hash_password(password),
            name="User B Status",
            is_verified=True,
        )
        session.add_all([user_a, user_b])
        await session.commit()

    # Login User A
    res_login_a = await raw_client.post(
        "/api/auth/login",
        json={"email": user_a_email, "password": password},
    )
    assert res_login_a.status_code == 200
    cookies_a = res_login_a.cookies

    # Login User B
    res_login_b = await raw_client.post(
        "/api/auth/login",
        json={"email": user_b_email, "password": password},
    )
    assert res_login_b.status_code == 200
    cookies_b = res_login_b.cookies

    # User A creates a research session
    create_res = await raw_client.post(
        "/api/research",
        json={"question": "User A confidential status query"},
        cookies=cookies_a,
    )
    assert create_res.status_code == 201
    research_id = create_res.json()["id"]

    # User A can retrieve their own research status -> 200
    status_res_a = await raw_client.get(
        f"/api/research/{research_id}/status",
        cookies=cookies_a,
    )
    assert status_res_a.status_code == 200
    assert status_res_a.json()["id"] == research_id

    # User B attempts to retrieve User A's research status -> MUST return 404
    status_res_b = await raw_client.get(
        f"/api/research/{research_id}/status",
        cookies=cookies_b,
    )
    assert status_res_b.status_code == 404
    assert status_res_b.json()["detail"] == "Research session not found."


@pytest.mark.asyncio
async def test_anonymous_requests_blocked_on_every_endpoint(
    raw_client: httpx.AsyncClient,
):
    """Every research route requires authentication before any lookup happens."""
    research_id = uuid4()

    assert (await raw_client.get("/api/research")).status_code == 401
    assert (
        await raw_client.get(f"/api/research/{research_id}")
    ).status_code == 401
    assert (
        await raw_client.get(f"/api/research/{research_id}/status")
    ).status_code == 401
    assert (
        await raw_client.delete(f"/api/research/{research_id}")
    ).status_code == 401
    assert (
        await raw_client.post(
            "/api/research",
            json={"question": "Anonymous question?"},
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_legacy_sessions_without_owner_are_inaccessible(
    raw_client: httpx.AsyncClient,
):
    """Sessions with a NULL user_id must never be visible to any user."""
    email = f"legacy_{uuid4().hex[:8]}@example.com"
    password = "Password123!"

    async with AsyncSessionLocal() as session:
        session.add(
            User(
                email=email,
                password_hash=hash_password(password),
                name="Legacy Session Viewer",
                is_verified=True,
            )
        )
        await session.commit()

    login_res = await raw_client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login_res.status_code == 200
    cookies = login_res.cookies

    async with AsyncSessionLocal() as session:
        legacy = ResearchSession(
            question="Legacy orphan question",
            user_id=None,
        )
        session.add(legacy)
        await session.commit()
        await session.refresh(legacy)
        legacy_id = legacy.id

    list_res = await raw_client.get("/api/research", cookies=cookies)
    assert list_res.status_code == 200
    assert all(item["id"] != str(legacy_id) for item in list_res.json())

    detail_res = await raw_client.get(
        f"/api/research/{legacy_id}",
        cookies=cookies,
    )
    assert detail_res.status_code == 404
    assert detail_res.json()["detail"] == "Research session not found."

    status_res = await raw_client.get(
        f"/api/research/{legacy_id}/status",
        cookies=cookies,
    )
    assert status_res.status_code == 404
    assert status_res.json()["detail"] == "Research session not found."

    delete_res = await raw_client.delete(
        f"/api/research/{legacy_id}",
        cookies=cookies,
    )
    assert delete_res.status_code == 404

    async with AsyncSessionLocal() as session:
        still_present = await session.get(ResearchSession, legacy_id)
        assert still_present is not None
        await session.delete(still_present)
        await session.commit()
