"""FastAPI router for Google ADK AI Multi-Agent commands and progressive streaming."""
import json
from typing import Any, Optional
from fastapi import APIRouter, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from app.postgres import get_session_factory
from app.repositories.users import UserRecord, UserRepository
from app.schemas.ai import AiCommandRequest, AiCommandResponse
from app.services.agent_service import agent_service
from app.services.auth import get_user_by_token
from app.services.pg_auth import PostgresAuthService

router = APIRouter(prefix="/api/ai", tags=["Agentic AI & Orchestration"])


async def _resolve_ai_principal(
    authorization: Optional[str],
    payload: AiCommandRequest,
) -> tuple[str, Optional[UserRecord], bool]:
    """Authenticate Bearer token if supplied; fail closed for live (non-mock) execution."""
    if authorization is not None:
        if not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required. Please provide a valid Bearer token.",
            )
        token = authorization[7:].strip()
        pg_user: Optional[UserRecord] = None
        factory = get_session_factory()
        if factory is not None:
            async with factory() as session:
                try:
                    auth_svc = PostgresAuthService(UserRepository(session))
                    pg_user, _ = await auth_svc.authenticate_token(token)
                except HTTPException:
                    pg_user = None
        if pg_user is not None:
            if payload.user_id and payload.user_id != pg_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Cannot execute AI commands on behalf of another user.",
                )
            return pg_user.id, pg_user, True

        sqlite_user: Optional[dict[str, Any]] = get_user_by_token(token)
        if sqlite_user is not None:
            uid = str(sqlite_user["id"])
            if payload.user_id and payload.user_id != uid:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Cannot execute AI commands on behalf of another user.",
                )
            return uid, None, True

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid token.",
        )

    if not payload.force_mock:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please provide a valid Bearer token for live ADK execution.",
        )
    return payload.user_id, None, False


@router.post(
    "/command",
    response_model=AiCommandResponse,
    status_code=status.HTTP_200_OK,
    summary="Execute multi-agent command via STAGE Orchestrator",
)
async def execute_ai_command(
    payload: AiCommandRequest,
    authorization: Optional[str] = Header(None),
) -> AiCommandResponse:
    """Execute a natural-language command using the Google ADK multi-agent architecture.

    Delegates to `stage_orchestrator`, which dynamically coordinates all 7 specialists.
    Maintains conversational continuity across requests via `session_id`.
    """
    if not payload.message or not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Message content cannot be empty."
        )

    effective_user_id, pg_user, is_authenticated = await _resolve_ai_principal(authorization, payload)

    try:
        response = await agent_service.execute_command(
            user_id=effective_user_id,
            message=payload.message.strip(),
            session_id=payload.session_id,
            force_mock=bool(payload.force_mock),
            current_user=pg_user,
            is_authenticated=is_authenticated,
        )
        return response
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Multi-agent execution encountered an error: {str(e)}"
        )

@router.post(
    "/command/stream",
    summary="Progressive streaming execution of multi-agent command via Server-Sent Events",
)
async def stream_ai_command(
    payload: AiCommandRequest,
    authorization: Optional[str] = Header(None),
):
    """Stream progressive multi-agent execution events, text fragments, and tool telemetry via SSE."""
    if not payload.message or not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Message content cannot be empty."
        )

    effective_user_id, pg_user, is_authenticated = await _resolve_ai_principal(authorization, payload)

    async def event_generator():
        try:
            async for sse_event in agent_service.stream_command(
                user_id=effective_user_id,
                message=payload.message.strip(),
                session_id=payload.session_id,
                force_mock=bool(payload.force_mock),
                current_user=pg_user,
                is_authenticated=is_authenticated,
            ):
                event_name = sse_event["event"]
                data_str = json.dumps(sse_event["data"])
                yield f"event: {event_name}\ndata: {data_str}\n\n"
        except Exception as e:
            err_data = json.dumps({"error": str(e)})
            yield f"event: error\ndata: {err_data}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

@router.get(
    "/performance-metrics",
    summary="Retrieve latency and execution performance metrics (p50, p95)",
)
def get_ai_performance_metrics():
    """Retrieve historical multi-agent execution latency instrumentation, p50 and p95 distributions."""
    return agent_service.get_performance_metrics()
