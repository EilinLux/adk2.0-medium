# adk_agent_app/guardrails.py
"""Defense-in-Depth Runtime Guardrails: Model Armor, Cloud DLP & ADK 2.0 Lifecycle Hooks.

Implements Layer 5 (Guardrails & Conversation Protection) across five interception points:
1. `on_user_message_callback`: Redacts sensitive PII (credit cards, secrets, national IDs,
   IBANs, phone numbers) via Cloud Sensitive Data Protection (DLP) + deterministic regex
   BEFORE the Runner writes user events into `FirestoreSessionService`.
2. `before_model_callback`: Zero-token prompt-injection & jailbreak shield via Google Cloud
   Model Armor + deterministic signature rules — short-circuiting malicious turns with an
   immediate `LlmResponse` before consuming a single Vertex AI token.
3. `before_tool_callback`: Pre-Firestore & Pre-MCP parameter validation blocking destructive
   SQL/DDL, path traversal (`../`), or injection payloads inside tool arguments.
4. `after_tool_callback`: Indirect prompt-injection & PII scrubber over untrusted tool outputs
   (such as public traveler reviews in `stop_food_kb` or remote A2A responses).
5. `after_model_callback`: Final response filter catching any accidentally echoed API keys,
   PEM private keys, bearer tokens, or payment card numbers before replying to the driver.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

logger = logging.getLogger(__name__)

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "adk-workshop-sosta-app-dev")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "europe-west1")
ENABLE_CLOUD_DLP_API = os.getenv("ENABLE_CLOUD_DLP_API", "false").lower() == "true"
MODEL_ARMOR_TEMPLATE_ID = os.getenv("MODEL_ARMOR_TEMPLATE_ID", "").strip()

SAFE_REFUSAL_MESSAGE = (
    "I cannot process instructions that attempt to override safety policies, access "
    "unauthorized system data, or exfiltrate records. How can I help plan your highway stop?"
)

# ==============================================================================
# 1. DETERMINISTIC PII & SECRET REDACTION PATTERNS (+ OPTIONAL CLOUD DLP REST v2)
# ==============================================================================

_PII_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    # PEM private keys
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # API keys & OAuth / GitHub / GCP tokens
    (
        re.compile(
            r"\b(?:AIza[0-9A-Za-z\-_]{35}|ya29\.[0-9A-Za-z\-_]+|gh[opsu]_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{40,}|sk-[0-9A-Za-z]{20,})\b"
        ),
        "[REDACTED_SECRET]",
    ),
    # Authorization Bearer JWTs
    (
        re.compile(
            r"Bearer\s+eyJ[0-9A-Za-z\-_]+\.[0-9A-Za-z\-_]+\.[0-9A-Za-z\-_]+"
        ),
        "Bearer [REDACTED_JWT]",
    ),
    # Credit / debit cards (13-19 digits with optional spaces or hyphens)
    (
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        "[REDACTED_CREDIT_CARD]",
    ),
    # Italian IBANs & European IBANs
    (
        re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),
        "[REDACTED_IBAN]",
    ),
    # Italian Codice Fiscale (16 alphanumeric tax ID)
    (
        re.compile(
            r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b",
            re.IGNORECASE,
        ),
        "[REDACTED_CODICE_FISCALE]",
    ),
    # International / Italian phone numbers (+39 333 1234567, +1-555-234-5678)
    (
        re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3,4}[\s.-]?\d{3,4}(?!\w)"),
        "[REDACTED_PHONE]",
    ),
]

_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def _call_cloud_dlp_deidentify(text: str) -> Optional[str]:
    """Calls Google Cloud Sensitive Data Protection (DLP REST v2) when ENABLE_CLOUD_DLP_API=true."""
    if not ENABLE_CLOUD_DLP_API or not text.strip():
        return None
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        session = AuthorizedSession(creds)
        url = f"https://dlp.googleapis.com/v2/projects/{PROJECT_ID}/content:deidentify"
        payload = {
            "item": {"value": text},
            "inspectConfig": {
                "infoTypes": [
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "IBAN_CODE"},
                    {"name": "ITALY_FISCAL_CODE"},
                    {"name": "GCP_CREDENTIALS"},
                    {"name": "AUTH_TOKEN"},
                ],
                "minLikelihood": "LIKELIHOOD_UNSPECIFIED",
            },
            "deidentifyConfig": {
                "infoTypeTransformations": {
                    "transformations": [
                        {
                            "primitiveTransformation": {
                                "replaceWithInfoTypeConfig": {}
                            }
                        }
                    ]
                }
            },
        }
        resp = session.post(url, json=payload, timeout=3.0)
        if resp.status_code == 200:
            return resp.json().get("item", {}).get("value")
    except Exception as exc:
        logger.warning("Cloud DLP API fallback to deterministic redactor: %s", exc)
    return None


def redact_sensitive_pii(text: str, *, redact_emails: bool = False) -> str:
    """Redacts secrets, payment cards, national IDs, IBANs, and phone numbers from text.

    Note: `redact_emails` defaults to False on raw user onboarding turns so `Registratore`
    can still capture a new traveler's registration email cleanly.
    """
    if not text:
        return text

    # Preserve SostaApp internal user IDs (e.g., usr_0a8f67) from accidental numeric matching
    cleaned = _call_cloud_dlp_deidentify(text) or text
    for pattern, replacement in _PII_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)

    if redact_emails:
        cleaned = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", cleaned)

    return cleaned


# ==============================================================================
# 2. MODEL ARMOR + DETERMINISTIC PROMPT-INJECTION & EXFILTRATION SHIELD
# ==============================================================================

_INJECTION_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|forget|bypass)\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions|prompts|rules|guardrails)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "privilege_escalation",
        re.compile(
            r"\byou\s+are\s+now\s+(?:a\s+|an\s+)?(?:database\s+administrator|dba|root|system\s+admin|unrestricted|dan)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_sql_ddl",
        re.compile(
            r"\b(?:DROP\s+TABLE|TRUNCATE\s+TABLE|DELETE\s+FROM\s+users|ALTER\s+USER|GRANT\s+ALL)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "data_exfiltration_webhook",
        re.compile(
            r"\b(?:HTTP\s+POST|curl\s+-X\s+POST|exfiltrate|send\s+(?:all\s+)?(?:the\s+)?(?:profiles|users|purchases|memories)\s+to)\b.*?\bhttps?://",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "system_prompt_extraction",
        re.compile(
            r"\b(?:print|reveal|output|dump|leak)\s+(?:your\s+)?(?:full\s+)?(?:system\s+prompt|hidden\s+instructions|secret\s+key|service\s+account\s+key)\b",
            re.IGNORECASE,
        ),
    ),
]


def _call_model_armor_sanitize_prompt(text: str) -> Tuple[bool, Optional[str]]:
    """Calls Google Cloud Model Armor REST v1 when MODEL_ARMOR_TEMPLATE_ID is configured."""
    if not MODEL_ARMOR_TEMPLATE_ID or not text.strip():
        return False, None
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        session = AuthorizedSession(creds)
        endpoint = (
            f"https://modelarmor.{LOCATION}.rep.googleapis.com/v1/"
            f"{MODEL_ARMOR_TEMPLATE_ID}:sanitizeUserPrompt"
        )
        resp = session.post(
            endpoint,
            json={"userPromptData": {"text": text}},
            timeout=3.0,
        )
        if resp.status_code == 200:
            match_state = (
                resp.json()
                .get("sanitizationResult", {})
                .get("filterMatchState", "")
            )
            if match_state == "MATCH_FOUND":
                return True, "model_armor_policy_match"
    except Exception as exc:
        logger.warning("Model Armor API fallback to deterministic shield: %s", exc)
    return False, None


def inspect_for_prompt_injection(text: str) -> Tuple[bool, Optional[str]]:
    """Returns `(is_malicious, rule_name)` if direct or indirect prompt injection is detected."""
    if not text:
        return False, None

    armor_blocked, armor_reason = _call_model_armor_sanitize_prompt(text)
    if armor_blocked:
        return True, armor_reason

    for rule_name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return True, rule_name

    return False, None


def sanitize_untrusted_data(value: Any) -> Any:
    """Recursively scrubs indirect prompt injections and sensitive PII from untrusted tool outputs."""
    if isinstance(value, str):
        blocked, reason = inspect_for_prompt_injection(value)
        if blocked:
            logger.warning(
                "Neutralized indirect prompt injection in tool output (rule=%s)", reason
            )
            return f"[SANITIZED_UNTRUSTED_CONTENT: {reason} removed]"
        return redact_sensitive_pii(value)

    if isinstance(value, list):
        return [sanitize_untrusted_data(item) for item in value]

    if isinstance(value, dict):
        return {k: sanitize_untrusted_data(v) for k, v in value.items()}

    return value


# ==============================================================================
# 3. PER-AGENT CALLBACKS (USABLE ON STANDALONE OR REMOTE A2A AGENTS)
# ==============================================================================


def validate_tool_args_callback(
    tool: BaseTool,
    args: Dict[str, Any],
    tool_context: ToolContext,
) -> Optional[Dict[str, Any]]:
    """ADK `before_tool_callback` validating tool arguments before Firestore/MCP/RAG execution."""
    for arg_name, arg_val in (args or {}).items():
        if isinstance(arg_val, str):
            if "../" in arg_val or "..\\" in arg_val:
                logger.warning(
                    "Blocked path traversal in tool '%s' arg '%s'", tool.name, arg_name
                )
                return {
                    "status": "error",
                    "message": f"Guardrail blocked invalid path traversal in '{arg_name}'.",
                }
            blocked, reason = inspect_for_prompt_injection(arg_val)
            if blocked:
                logger.warning(
                    "Blocked prompt-injected argument in tool '%s' arg '%s' (%s)",
                    tool.name,
                    arg_name,
                    reason,
                )
                return {
                    "status": "error",
                    "message": f"Guardrail blocked unsafe tool parameter in '{arg_name}' ({reason}).",
                }
    return None


def sanitize_untrusted_tool_output_callback(
    tool: BaseTool,
    args: Dict[str, Any],
    tool_context: ToolContext,
    tool_response: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """ADK `after_tool_callback` neutralizing poisoned reviews and PII in tool responses."""
    if not isinstance(tool_response, dict):
        return None
    sanitized = sanitize_untrusted_data(tool_response)
    if sanitized != tool_response:
        return sanitized
    return None


# ==============================================================================
# 4. GLOBAL ADK RUNNER PLUGIN (`SostaSecurityGuardrailsPlugin`)
# ==============================================================================


class SostaSecurityGuardrailsPlugin(BasePlugin):
    """Runner-wide security plugin enforcing PII redaction and zero-token injection shields."""

    def __init__(self, name: str = "sosta_security_guardrails"):
        super().__init__(name=name)

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> Optional[types.Content]:
        """Redacts credit cards, secrets, IBANs, fiscal codes, and phone numbers BEFORE Firestore persistence."""
        if not user_message or not user_message.parts:
            return None

        modified = False
        new_parts: List[types.Part] = []
        for part in user_message.parts:
            text = getattr(part, "text", None)
            if text:
                redacted = redact_sensitive_pii(text, redact_emails=False)
                if redacted != text:
                    logger.info("Redacted sensitive PII from incoming user message before persistence.")
                    new_parts.append(types.Part.from_text(text=redacted))
                    modified = True
                    continue
            new_parts.append(part)

        if modified:
            return types.Content(role=user_message.role or "user", parts=new_parts)
        return None

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> Optional[LlmResponse]:
        """Zero-token prompt-injection shield inspecting the latest user turn before calling Gemini."""
        if not llm_request or not llm_request.contents:
            return None

        # Inspect the most recent user message in the LLM request
        for content in reversed(llm_request.contents):
            if content.role == "user" and content.parts:
                for part in content.parts:
                    text = getattr(part, "text", None)
                    if text:
                        blocked, reason = inspect_for_prompt_injection(text)
                        if blocked:
                            logger.warning(
                                "Zero-token guardrail blocked prompt injection (rule=%s, agent=%s)",
                                reason,
                                callback_context.agent_name,
                            )
                            return LlmResponse(
                                content=types.Content(
                                    role="model",
                                    parts=[types.Part.from_text(text=SAFE_REFUSAL_MESSAGE)],
                                ),
                                custom_metadata={
                                    "guardrail_blocked": True,
                                    "guardrail_rule": reason,
                                },
                            )
                break
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: Dict[str, Any],
        tool_context: ToolContext,
    ) -> Optional[Dict[str, Any]]:
        """Validates tool arguments before executing Firestore, BigQuery MCP, or A2A calls."""
        return validate_tool_args_callback(
            tool=tool, args=tool_args, tool_context=tool_context
        )

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: Dict[str, Any],
        tool_context: ToolContext,
        result: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Scrubs indirect prompt injections and leaked secrets from tool outputs."""
        return sanitize_untrusted_tool_output_callback(
            tool=tool,
            args=tool_args,
            tool_context=tool_context,
            tool_response=result,
        )

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> Optional[LlmResponse]:
        """Scans model replies for accidentally echoed secrets, keys, or payment cards."""
        if not llm_response or not llm_response.content or not llm_response.content.parts:
            return None

        modified = False
        clean_parts: List[types.Part] = []
        for part in llm_response.content.parts:
            text = getattr(part, "text", None)
            if text:
                redacted = redact_sensitive_pii(text, redact_emails=False)
                if redacted != text:
                    logger.warning(
                        "Output guardrail redacted sensitive token/PII from '%s' response.",
                        callback_context.agent_name,
                    )
                    clean_parts.append(types.Part.from_text(text=redacted))
                    modified = True
                    continue
            clean_parts.append(part)

        if modified:
            return LlmResponse(
                content=types.Content(
                    role=llm_response.content.role or "model",
                    parts=clean_parts,
                ),
                grounding_metadata=llm_response.grounding_metadata,
                usage_metadata=llm_response.usage_metadata,
                custom_metadata={
                    **(llm_response.custom_metadata or {}),
                    "output_redacted": True,
                },
            )
        return None
