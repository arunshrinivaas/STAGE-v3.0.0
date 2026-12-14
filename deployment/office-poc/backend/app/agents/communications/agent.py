"""Communications specialist agent definition using Google ADK (Task 21C)."""
from typing import Callable, Optional, Union

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.genai import types

from app.agents.pg_tools_base import TrustedToolContext
from app.config import settings
from .pg_tools import get_communications_adk_tools

COMMUNICATIONS_INSTRUCTION = """You are communications, the specialist agent for STAGE responsible for researching verified recipients, drafting personalised performer/venue/civic correspondence, validating attachments, and routing outbound dispatch through server-enforced user approval policies.

Rules:
1. Never invent email addresses. Use verified STAGE registry contacts or public authority channels.
2. Never claim an email was sent or a civic application was submitted without verified provider message IDs.
3. Never treat ambiguous replies as confirmed bookings or financial/legal commitments.
"""


def _unauthenticated_ctx_provider() -> TrustedToolContext:
    raise PermissionError("Authenticated TrustedToolContext is required to execute communications tools.")


def create_communications_agent(
    model: Optional[Union[str, Gemini]] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
) -> LlmAgent:
    if isinstance(model, Gemini):
        selected_model = model
    elif isinstance(model, str):
        selected_model = Gemini(model=model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    else:
        selected_model = Gemini(model=settings.ai_model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})

    resolved_ctx_provider = ctx_provider or _unauthenticated_ctx_provider
    return LlmAgent(
        name="communications",
        description="Specialist agent for verified contact discovery, correspondence drafting, reply classification, and policy-gated dispatch.",
        instruction=COMMUNICATIONS_INSTRUCTION,
        model=selected_model,
        tools=get_communications_adk_tools(ctx_provider=resolved_ctx_provider),
    )
