from unittest.mock import patch
from uuid import UUID

import httpx
import pytest
import pytest_asyncio

from app.api.dependencies import get_current_verified_user
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.user import User


@pytest_asyncio.fixture
async def client():
    user_id = UUID("00000000-0000-0000-0000-000000000001")
    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            user = User(
                id=user_id,
                email="test_research_user@example.com",
                name="Test Researcher",
                password_hash="fake_hash",
                is_verified=True,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)

    app.dependency_overrides[get_current_verified_user] = lambda: user

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client

    app.dependency_overrides.pop(get_current_verified_user, None)


@pytest.fixture
def mock_background_research():
    with patch(
        "app.api.research.run_research_in_background",
    ) as mock:
        yield mock


@pytest.mark.asyncio
async def test_create_research_session(
    client: httpx.AsyncClient,
    mock_background_research,
) -> None:
    response = await client.post(
        "/api/research",
        json={
            "question": "What are the economic effects of AI automation in India?"
        },
    )

    assert response.status_code == 201

    data = response.json()

    assert UUID(data["id"])
    assert data["question"] == (
        "What are the economic effects of AI automation in India?"
    )
    assert data["status"] == "pending"
    assert data["confidence"] is None
    assert data["final_report"] is None

    mock_background_research.assert_called_once()

    delete_response = await client.delete(
        f"/api/research/{data['id']}"
    )

    assert delete_response.status_code == 204


@pytest.mark.asyncio
async def test_get_research_session(
    client: httpx.AsyncClient,
    mock_background_research,
) -> None:
    create_response = await client.post(
        "/api/research",
        json={"question": "How does AI affect software engineering jobs?"},
    )

    assert create_response.status_code == 201

    research_id = create_response.json()["id"]

    response = await client.get(f"/api/research/{research_id}")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == research_id
    assert data["question"] == (
        "How does AI affect software engineering jobs?"
    )

    mock_background_research.assert_called_once()

    delete_response = await client.delete(
        f"/api/research/{research_id}"
    )

    assert delete_response.status_code == 204


@pytest.mark.asyncio
async def test_list_research_sessions(
    client: httpx.AsyncClient,
    mock_background_research,
) -> None:
    first = await client.post(
        "/api/research",
        json={"question": "First research question"},
    )
    second = await client.post(
        "/api/research",
        json={"question": "Second research question"},
    )

    assert first.status_code == 201
    assert second.status_code == 201

    first_id = first.json()["id"]
    second_id = second.json()["id"]

    response = await client.get("/api/research")

    assert response.status_code == 200

    data = response.json()
    ids = {item["id"] for item in data}

    assert first_id in ids
    assert second_id in ids

    assert mock_background_research.call_count == 2

    await client.delete(f"/api/research/{first_id}")
    await client.delete(f"/api/research/{second_id}")


@pytest.mark.asyncio
async def test_get_missing_research_session(
    client: httpx.AsyncClient,
) -> None:
    missing_id = "00000000-0000-0000-0000-000000000000"

    response = await client.get(f"/api/research/{missing_id}")

    assert response.status_code == 404
    assert response.json()["detail"] == "Research session not found."


@pytest.mark.asyncio
async def test_delete_research_session(
    client: httpx.AsyncClient,
    mock_background_research,
) -> None:
    create_response = await client.post(
        "/api/research",
        json={"question": "Question to delete"},
    )

    assert create_response.status_code == 201

    research_id = create_response.json()["id"]

    delete_response = await client.delete(
        f"/api/research/{research_id}",
    )

    assert delete_response.status_code == 204

    get_response = await client.get(
        f"/api/research/{research_id}",
    )

    assert get_response.status_code == 404

    mock_background_research.assert_called_once()


@pytest.mark.asyncio
async def test_create_research_with_invalid_question(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/research",
        json={"question": ""},
    )

    assert response.status_code == 422

    data = response.json()

    assert data["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_get_research_status(
    client: httpx.AsyncClient,
    mock_background_research,
) -> None:
    create_response = await client.post(
        "/api/research",
        json={"question": "What are the effects of AI on employment?"},
    )

    assert create_response.status_code == 201

    research_id = create_response.json()["id"]

    response = await client.get(
        f"/api/research/{research_id}/status",
    )

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == research_id
    assert data["status"] == "pending"
    assert data["progress"] == {
        "completed_subquestions": 0,
        "total_subquestions": 0,
        "research_iterations": 0,
        "max_research_iterations": 3,
    }
    assert data["error"] is None

    mock_background_research.assert_called_once()

    delete_response = await client.delete(
        f"/api/research/{research_id}",
    )

    assert delete_response.status_code == 204

@pytest.mark.asyncio
async def test_get_missing_research_status(
    client: httpx.AsyncClient,
) -> None:
    missing_id = "00000000-0000-0000-0000-000000000000"

    response = await client.get(
        f"/api/research/{missing_id}/status",
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Research session not found."