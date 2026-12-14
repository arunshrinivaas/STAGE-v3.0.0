"""Autonomous Performer Operations specialist agent definition using Google ADK (Task 27.3)."""
from __future__ import annotations

from typing import Callable, Optional, Union

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.genai import types

from app.agents.pg_tools_base import TrustedToolContext
from app.config import settings
from .pg_tools import get_performer_ops_adk_tools

PERFORMER_OPS_INSTRUCTION = """You are PerformerOps, the autonomous Performer Operations specialist agent for STAGE.

Your responsibilities:
1. Maintain performer career profiles, genres, technical riders, and autonomy preferences without inventing credentials or awards.
2. Discover and evaluate suitable performance opportunities deterministically via StageMatch and PerformerOperationsService.
3. Prepare Model 2 performer applications using verified profile & portfolio assets, flagging missing information.
4. Submit applications only with explicit performer approval (or an explicit bounded autonomy policy) via STAGE's authorised Model 2 workflow.
5. Prepare follow-up communications through STAGE's approval-gated outbox (never sending unapproved emails).
6. Coordinate confirmed performance schedules, rehearsals, and travel in the performer's configured timezone without blocking calendars on mere submitted applications.
7. Provide deterministic Model 1/2/3 earnings and settlement visibility without fabricating payouts or treating Model 3 donations as performer earnings.
"""


def _unauthenticated_ctx_provider() -> TrustedToolContext:
    raise PermissionError("Authenticated TrustedToolContext is required to execute performer_ops tools.")


def create_performer_ops_agent(
    model: Optional[Union[str, Gemini]] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
) -> LlmAgent:
    """Instantiate the PerformerOps ADK specialist agent."""
    if isinstance(model, Gemini):
        selected_model = model
    elif isinstance(model, str):
        selected_model = Gemini(model=model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    else:
        selected_model = Gemini(model=settings.ai_model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    resolved_ctx_provider = ctx_provider or _unauthenticated_ctx_provider
    return LlmAgent(
        name="performer_ops",
        description=(
            "Specialist agent for STAGE performers that manages career profiles, portfolio assets, "
            "opportunity discovery, Model 2 application preparation & submission, calendar coordination, "
            "and deterministic Model 1/2/3 earnings tracking."
        ),
        instruction=PERFORMER_OPS_INSTRUCTION,
        model=selected_model,
        tools=get_performer_ops_adk_tools(ctx_provider=resolved_ctx_provider),
    )
