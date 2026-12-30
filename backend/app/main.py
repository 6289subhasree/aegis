"""FastAPI application entrypoint, middleware setup, and health endpoints."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from .api import demo, incidents, reports
from .config import get_settings
from .db import get_db, init_db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize database schema on application startup."""
    init_db()
    yield


app = FastAPI(
    title="Aegis (DisasterSignal)",
    description="Rural disaster communication and severity-first emergency prioritisation.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(reports.router)
app.include_router(incidents.router)
app.include_router(demo.router)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Lightweight liveness probe confirming the API process is running."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["meta"])
def health_ready(db: Session = Depends(get_db)) -> dict[str, str]:
    """Readiness probe verifying database connectivity."""
    db.execute(text("SELECT 1"))
    return {"status": "ready"}
