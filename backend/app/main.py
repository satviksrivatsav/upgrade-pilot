from fastapi import FastAPI

from app.config import Settings
from app.observability.api import log_event, observe_endpoint


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the UpgradePilot FastAPI app: `/health` + `app.api` (Task 19)."""
    from app.api import create_api_app

    settings = settings if settings is not None else Settings()
    # Task 2 / spec §14: configure Logfire once at process startup; guarded no-op
    from app.observability import configure_observability

    configure_observability(settings)
    app = create_api_app(settings=settings)
    app.title = "Upgrade Pilot v1.0.0"
    app.description = "A simple API for the Upgrade Pilot"
    app.version = "1.0.0"
    app.state.settings = settings

    @app.get("/health")
    @observe_endpoint("/health")
    async def health_check() -> dict[str, str]:
        "Health check endpoint"
        log_event("health", kind="health", status="healthy")
        return {"status": "healthy"}

    return app


app = create_app()
