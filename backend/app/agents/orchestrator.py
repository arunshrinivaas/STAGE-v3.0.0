"""STAGE Root Orchestrator Agent.
Coordinates StageMatch, CivicAssist, ImpactFlow, LocalOperator, and Communications specialist agents via Google ADK native sub_agents.
"""
from dataclasses import replace
from typing import Callable, Optional, Union
from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from google.genai import types
from app.agents.pg_tools_base import PLANNING_SAFE_READ_ONLY_TOOLS, TrustedToolContext
from app.config import settings, validate_gemini_model_name
from app.agents.stage_match import create_stage_match_agent
from app.agents.civic_assist import create_civic_assist_agent
from app.agents.impact_flow import create_impact_flow_agent
from app.agents.local_operator import create_local_operator_agent
from app.agents.communications import create_communications_agent
from app.agents.provider_ops import create_provider_ops_agent
from app.agents.performer_ops import create_performer_ops_agent

DEFAULT_GEMINI_TIMEOUT_MS = 20_000  # 20.0s bounded request deadline

def build_gemini_model(
    model_name: Optional[Union[str, Gemini]] = None,
    timeout_ms: int = DEFAULT_GEMINI_TIMEOUT_MS,
) -> Gemini:
    """Construct an ADK Gemini model instance with bounded HTTP timeouts."""
    if isinstance(model_name, Gemini):
        return model_name
    target_name = validate_gemini_model_name(model_name if model_name is not None else settings.ai_model)
    return Gemini(
        model=target_name,
        client_kwargs={"http_options": types.HttpOptions(timeout=timeout_ms)},
    )

ORCHESTRATOR_INSTRUCTION = """You are stage_orchestrator, the central coordinating agent for STAGE — Where Talent Meets Purpose.
STAGE connects performers, stage hosts, audiences, and social-impact organisations.

You have five specialist agents available in your ensemble:
1. `stage_match`: Finds appropriate stage venues, searches the registry, calculates deterministic matching scores, and provides recommendations for performers.
2. `civic_assist`: Evaluates regulatory frameworks, classifications, sound curfews, generates pre-event compliance checklists, and drafts formal permission letters requiring human review.
3. `impact_flow`: Retrieves social impact campaigns, reads the transparent simulated contribution ledger, computes revenue allocations (Model 1 default: 70% cause / 15% performer / 15% venue provider on net distributable revenue; Model 3: 100% voluntary donations to cause), and produces impact audit reports.
4. `local_operator`: Interacts with connected local macOS/Linux devices, verifies UCG connection status, and inspects authorized workspace files (~/STAGE_Workspace) such as performance riders and technical setlists.
5. `communications`: Discovers verified STAGE contacts and civic channels, prepares personalised collaboration and permission enquiry drafts, and routes outbound dispatch strictly through server-enforced user approval policies (never dispatches outbound email without explicit approval).
6. `stage_provider_ops`: Manages provider-owned venue operational profiles, recurring & exception availability, booking conflict detection, infrastructure checklists, compliance tracking, staff task coordination, and Model 1/2/3 financial settlement visibility.
7. `performer_ops`: Manages performer career profiles, portfolio assets, deterministic opportunity discovery, Model 2 application workflows, calendar & travel coordination, and Model 1/2/3 earnings tracking.

Your operational protocol:
- Analyze the user's intent carefully.
- Delegate to `stage_match` when the user needs venue discovery, capacity checks, or performance request analysis.
- Delegate to `civic_assist` when the user asks about permissions, public land rules, curfews, legal checklists, or application letters.
- Delegate to `impact_flow` when the user inquires about social campaigns, contribution breakdowns, ticket revenue allocations, or impact metrics.
- Delegate to `local_operator` when the user asks about local device status, workspace files, setlists, technical riders, or local documents in ~/STAGE_Workspace.
- Delegate to `communications` when the user needs verified contact discovery, personalised outreach drafts, or policy-gated correspondence preparation (all outbound emails require explicit human approval before dispatch).
- For compound multi-agent workflows (e.g., "Find a venue for a 5-member acoustic performance in Chennai and prepare the permission checklist"), coordinate both specialists in sequence: first call `stage_match` to select a venue, then delegate to `civic_assist` with the venue details to prepare the checklist.
- Consolidate the findings into a clear, sophisticated response. Explain what was analyzed, what specialist handled each part, and what actions remain pending for the human performer or organiser.
- Maintain a warm, editorial, professional voice fitting a premium cultural technology startup.
"""

def _bind_agent_ctx(
    base_provider: Optional[Callable[[], TrustedToolContext]],
    agent_name: str,
    *,
    planning_only: bool = False,
) -> Optional[Callable[[], TrustedToolContext]]:
    if base_provider is None:
        return None

    def _scoped() -> TrustedToolContext:
        ctx = base_provider()
        if ctx.agent_name and ctx.agent_name != agent_name:
            raise PermissionError(
                f"Forbidden: Context bound to '{ctx.agent_name}' cannot execute as '{agent_name}'."
            )
        return replace(ctx, agent_name=agent_name, planning_only=planning_only or ctx.planning_only)

    return _scoped


def create_stage_orchestrator(
    model: Optional[Union[str, Gemini]] = None,
    timeout_ms: int = DEFAULT_GEMINI_TIMEOUT_MS,
    mcp_toolset: Optional[McpToolset] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
    planning_only: bool = False,
) -> LlmAgent:
    """Instantiate the root STAGE Orchestrator agent with registered specialists and bounded HTTP options."""
    gemini_model = build_gemini_model(model, timeout_ms=timeout_ms)

    stage_match = create_stage_match_agent(
        model=gemini_model,
        mcp_toolset=None if planning_only else mcp_toolset,
        ctx_provider=_bind_agent_ctx(ctx_provider, "stage_match", planning_only=planning_only),
    )
    civic_assist = create_civic_assist_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "civic_assist", planning_only=planning_only),
    )
    impact_flow = create_impact_flow_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "impact_flow", planning_only=planning_only),
    )
    local_operator = create_local_operator_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "local_operator", planning_only=planning_only),
    )
    communications = create_communications_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "communications", planning_only=planning_only),
    )
    provider_ops = create_provider_ops_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "stage_provider_ops", planning_only=planning_only),
    )
    performer_ops = create_performer_ops_agent(
        model=gemini_model,
        ctx_provider=_bind_agent_ctx(ctx_provider, "performer_ops", planning_only=planning_only),
    )
    sub_agents = [
        stage_match,
        civic_assist,
        impact_flow,
        local_operator,
        communications,
        provider_ops,
        performer_ops,
    ]
    if planning_only:
        for sa in sub_agents:
            sa.tools = [t for t in (sa.tools or []) if getattr(t, "name", "") in PLANNING_SAFE_READ_ONLY_TOOLS]

    return LlmAgent(
        name="stage_orchestrator",
        description="Root coordinating agent for the STAGE cultural platform that routes requests to StageMatch, CivicAssist, ImpactFlow, LocalOperator, Communications, StageProviderOps, and PerformerOps specialists.",
        instruction=ORCHESTRATOR_INSTRUCTION,
        model=gemini_model,
        sub_agents=sub_agents,
    )
