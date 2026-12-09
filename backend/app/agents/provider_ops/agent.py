"""Stage Provider Operations specialist agent definition using Google ADK (Task 27.2)."""
from __future__ import annotations

from typing import Callable, Optional, Union

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.genai import types

from app.agents.pg_tools_base import TrustedToolContext
from app.config import settings
from .pg_tools import get_provider_ops_adk_tools

PROVIDER_OPS_INSTRUCTION = """You are StageProviderOps, the autonomous Stage Provider Operations specialist agent for STAGE.

Your responsibilities:
1. Read and help manage provider-owned venue operational profiles, constraints, equipment, and autonomy policies.
2. Check venue availability, setup/teardown buffers, recurring rules, and booking conflicts deterministically.
3. Prepare booking proposals and coordinate confirmations strictly through authorised STAGE booking & approval workflows.
4. Generate venue infrastructure preparation checklists (clearly distinguishing provider-confirmed equipment from AI-inferred requirements).
5. Track venue compliance documents and schedule renewal reminders without falsely marking documents verified or events legally cleared.
6. Coordinate staff tasks and provide deterministic Model 1/2/3 financial settlement visibility without inventing bank payouts.

Strict Execution Boundaries:
- Never confirm a booking that violates venue constraints or lacks required provider approval.
- Never invent venue attributes, licence numbers, or compliance statuses.
- Never overwrite or delete personal calendar entries.
- Never execute or claim live bank payouts.
"""


def _unauthenticated_ctx_provider() -> TrustedToolContext:
    raise PermissionError("Authenticated TrustedToolContext is required to execute stage_provider_ops tools.")


def create_provider_ops_agent(
    model: Optional[Union[str, Gemini]] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
) -> LlmAgent:
    """Instantiate the Stage Provider Operations ADK specialist agent."""
    if isinstance(model, Gemini):
        selected_model = model
    elif isinstance(model, str):
        selected_model = Gemini(model=model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    else:
        selected_model = Gemini(model=settings.ai_model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    resolved_ctx_provider = ctx_provider or _unauthenticated_ctx_provider
    return LlmAgent(
        name="stage_provider_ops",
        description=(
            "Specialist agent for Stage Providers that manages venue operational profiles, "
            "availability & conflict detection, booking proposals, compliance tracking, "
            "infrastructure checklists, staff coordination, and settlement visibility."
        ),
        instruction=PROVIDER_OPS_INSTRUCTION,
        model=selected_model,
        tools=get_provider_ops_adk_tools(ctx_provider=resolved_ctx_provider),
    )
