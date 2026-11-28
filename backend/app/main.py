from fastapi import FastAPI

from app.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(
        title="Upgrade Pilot v1.0.0",
        description="A simple API for the Upgrade Pilot",
        version="1.0.0",
    )
    app.state.settings = settings if settings is not None else Settings()

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        "Health check endpoint"
        return {"status": "healthy"}

    return app


app = create_app()
