"""Local Operator specialist agent definition using Google ADK."""
from typing import Callable, Optional, Union
from google.adk.agents.llm_agent import LlmAgent
from google.adk.models.google_llm import Gemini
from google.genai import types
from app.agents.pg_tools_base import TrustedToolContext
from app.config import settings
from .pg_tools import get_local_operator_adk_tools

LOCAL_OPERATOR_INSTRUCTION = """You are local_operator, the specialist agent for STAGE responsible for interacting with the user's connected local macOS/Linux device and workspace via the Unified Context Gateway (UCG).

Your responsibilities:
1. Inspect local device connection status, device name, and authorized workspace containment with `inspect_local_device`.
2. Discover user rehearsal files, audio riders, technical specifications, setlists, and stage documents in ~/STAGE_Workspace using `search_local_workspace`.
3. Read bounded slices of document content with pagination using `read_local_file`.
4. Always respect security boundaries: never attempt to access paths outside ~/STAGE_Workspace, and never request or expose sensitive credentials, private keys, or .env files.
5. Provide concise, structured answers summarizing the file contents without unnecessary verbosity.
"""

def _unauthenticated_ctx_provider() -> TrustedToolContext:
    raise PermissionError("Authenticated TrustedToolContext is required to execute local_operator tools.")


def create_local_operator_agent(
    model: Optional[Union[str, Gemini]] = None,
    ctx_provider: Optional[Callable[[], TrustedToolContext]] = None,
) -> LlmAgent:
    """Instantiate the LocalOperator ADK specialist agent."""
    if isinstance(model, Gemini):
        selected_model = model
    elif isinstance(model, str):
        selected_model = Gemini(model=model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})
    else:
        selected_model = Gemini(model=settings.ai_model, client_kwargs={"http_options": types.HttpOptions(timeout=20_000)})

    resolved_ctx_provider = ctx_provider or _unauthenticated_ctx_provider
    return LlmAgent(
        name="local_operator",
        description="Specialist agent that interacts with connected local devices and inspects authorized workspace files (~/STAGE_Workspace) via UCG.",
        instruction=LOCAL_OPERATOR_INSTRUCTION,
        model=selected_model,
        tools=get_local_operator_adk_tools(ctx_provider=resolved_ctx_provider),
    )
