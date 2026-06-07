"""FastAPI application factory and router wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.bootstrap import create_tables, seed
from app.core.config import get_settings
from app.routers import accounts, auth, config, imports, jobs, plaid_link, portfolio

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Dev convenience: create tables + seed. In production, run Alembic migrations
    # and disable create_tables.
    await create_tables()
    await seed()
    yield


app = FastAPI(title="MICH Portfolio Dashboard API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth, accounts, imports, plaid_link, portfolio, config, jobs):
    app.include_router(r.router, prefix="/api")


@app.get("/api/health")
async def health():
    return {"status": "ok"}
