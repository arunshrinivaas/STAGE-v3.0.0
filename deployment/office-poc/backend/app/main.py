import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import settings
from app.database import init_db
from app.postgres import init_postgres_engine, dispose_postgres_engine, get_session_factory
from app.services.seed_data import seed_database
from app.services.agent_service import agent_service
from app.services.outbox_publisher import outbox_publisher
from app.services.kafka_consumers import consumer_manager
from app.services.pg_outbox_publisher import pg_outbox_publisher
from app.services.pg_kafka_consumers import pg_consumer_manager
from app.services.pg_agentic_orchestrator import pg_agentic_worker
from app.services.pg_seed_data import seed_postgres_synthetic_data
from app.services.readiness import evaluate_runtime_readiness
from app.ucg.gateway import ucg_gateway
from app.routers import (
    auth_router,
    users_router,
    venues_router,
    requests_router,
    events_router,
    causes_router,
    notifications_router,
    ai_router,
    events_stats_router,
    passes_router,
    reminders_router,
    settlements_router,
    ucg_router,
    help_router,
    talent_router,
    civic_documents_router,
)
from app.routers.v3_agentic import router as v3_agentic_router
from app.routers.v3_auth import router as v3_auth_router
from app.routers.v3_bookings import router as v3_bookings_router
from app.routers.v3_causes import router as v3_causes_router
from app.routers.v3_discovery import router as v3_discovery_router
from app.routers.v3_events import router as v3_events_router
from app.routers.v3_financial import router as v3_financial_router
from app.routers.v3_notifications import router as v3_notifications_router
from app.routers.v3_reminders import router as v3_reminders_router
from app.routers.v3_requests import router as v3_requests_router
from app.routers.v3_talent import (
    applications_router as v3_applications_router,
    opportunities_router as v3_opportunities_router,
    router as v3_talent_router,
)
from app.routers.v3_venues import router as v3_venues_router
from app.routers.v3_venueview import router as v3_venueview_router
from app.routers.v3_journeys import router as v3_journeys_router
from app.routers.v3_operations import router as v3_operations_router
from app.routers.v3_provider_ops import router as v3_provider_ops_router
from app.routers.v3_performer_ops import router as v3_performer_ops_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize database tables and idempotent initial demonstration seed data
    init_db()
    seed_database()
    # Initialize optional PostgreSQL AsyncEngine if DATABASE_URL is configured
    init_postgres_engine()
    # Initialize multi-agent service and local MCP venue server integration
    await agent_service.initialize()
    if get_session_factory() is not None:
        if os.getenv("STAGE_SKIP_STARTUP_SEED") != "1":
            async with get_session_factory()() as seed_session:
                await seed_postgres_synthetic_data(seed_session)
                await seed_session.commit()
        await pg_agentic_worker.start()
    # Initialize Kafka outbox publisher and consumer groups if enabled
    if settings.kafka_enabled:
        outbox_publisher.start()
        consumer_manager.start()
        if get_session_factory() is not None:
            pg_outbox_publisher.start()
            pg_consumer_manager.start()

    try:
        yield
    finally:
        await ucg_gateway.shutdown()
        await pg_agentic_worker.stop()
        if settings.kafka_enabled:
            outbox_publisher.stop()
            consumer_manager.stop()
            await pg_outbox_publisher.stop()
            await pg_consumer_manager.stop()
        await agent_service.shutdown()
        await dispose_postgres_engine()

app = FastAPI(
    title=settings.app_name,
    description=settings.app_description,
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(venues_router)
app.include_router(requests_router)
app.include_router(events_router)
app.include_router(causes_router)
app.include_router(notifications_router)
app.include_router(ai_router)
app.include_router(events_stats_router)
app.include_router(passes_router)
app.include_router(reminders_router)
app.include_router(settlements_router)
app.include_router(ucg_router)
app.include_router(help_router)
app.include_router(talent_router)
app.include_router(civic_documents_router)
app.include_router(v3_agentic_router)
app.include_router(v3_auth_router)
app.include_router(v3_bookings_router)
app.include_router(v3_causes_router)
app.include_router(v3_venues_router)
app.include_router(v3_provider_ops_router)
app.include_router(v3_performer_ops_router)
app.include_router(v3_events_router)
app.include_router(v3_discovery_router)
app.include_router(v3_financial_router)
app.include_router(v3_notifications_router)
app.include_router(v3_reminders_router)
app.include_router(v3_requests_router)
app.include_router(v3_talent_router)
app.include_router(v3_opportunities_router)
app.include_router(v3_applications_router)
app.include_router(v3_venueview_router)
app.include_router(v3_journeys_router)
app.include_router(v3_operations_router)

@app.get("/")
def root():
    return {
        "app": "STAGE",
        "message": "Where talent meets purpose.",
        "status": "running",
        "docs": "/docs",
    }

@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/health/live")
def health_live():
    return {
        "status": "alive",
        "service": settings.app_name,
        "version": settings.app_version,
    }


@app.get("/health/ready")
async def health_ready():
    payload = await evaluate_runtime_readiness()
    status_code = 200 if payload["ready"] else 503
    return JSONResponse(status_code=status_code, content=payload)
