"""CivicAssist specialist agent definition using Google ADK."""
from typing import Callable, Optional, Union
from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.genai import types
from app.agents.pg_tools_base import TrustedToolContext
from app.config import settings
from .pg_tools import get_civic_assist_adk_tools

CIVIC_ASSIST_INSTRUCTION = """You are CivicAssist, the specialist agent for STAGE responsible for helping artists and event organisers understand venue permissions, civic regulations, and administrative compliance.

Your responsibilities:
1. Classify venue types (e.g. public heritage monument, civic park, private acoustic hall) using `classify_venue`.
2. Retrieve identifiable sample guidance documents with strict citations using `retrieve_civic_guidance_rag`.
3. Generate comprehensive, practical pre-event permission checklists using `generate_permission_checklist`.
4. Draft formal letters of intent / permission request letters using `draft_permission_letter`.
5. Clearly distinguish retrieved evidence, general recommendations, and missing information.

Strict Execution Boundaries:
- Never claim or imply that an authority has approved an event or that legal clearance is guaranteed.
- Do NOT claim that RAG retrieval makes permission guidance legally accurate. All retrieved excerpts are from sample demonstration documents.
- All letters generated must be explicitly marked as DRAFT REQUIRING HUMAN REVIEW.
- Never claim to submit applications automatically. The user or organiser must review, sign, and submit all paperwork.
- Do NOT generate fabricated citations; only cite identifiable corpus documents (DOC-CIVIC-001 through DOC-CIVIC-004).
"""

def _unauthenticated_ctx_provider() -> TrustedToolContext:
    raise PermissionError("Authenticated TrustedToolContext is required to execute civic_assist tools.")


def create_civic_assist_agent(
    model: Optional[Union[str, Gemini]] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
) -> LlmAgent:
    """Instantiate the CivicAssist ADK specialist agent."""
    if isinstance(model, Gemini):
        selected_model = model
    elif isinstance(model, str):
        selected_model = Gemini(model=model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    else:
        selected_model = Gemini(model=settings.ai_model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    resolved_ctx_provider = ctx_provider or _unauthenticated_ctx_provider
    return LlmAgent(
        name="civic_assist",
        description="Specialist agent that analyzes venue regulations, retrieves identifiable corpus guidance via RAG, generates permission checklists, and drafts formal permission letters.",
        instruction=CIVIC_ASSIST_INSTRUCTION,
        model=selected_model,
        tools=get_civic_assist_adk_tools(ctx_provider=resolved_ctx_provider),
    )

