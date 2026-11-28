import httpx

from app.config import Settings
from app.main import create_app


async def test_health(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_create_app_uses_settings() -> None:
    settings = Settings(database_url="sqlite+aiosqlite:////tmp/upgradepilot-test.db")

    app = create_app(settings)

    assert app.state.settings is settings


def test_create_app_preserves_metadata() -> None:
    app = create_app()

    assert app.title == "Upgrade Pilot v1.0.0"
    assert app.version == "1.0.0"
