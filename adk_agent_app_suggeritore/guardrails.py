# adk_agent_app_suggeritore/guardrails.py
"""Standalone tool-level guardrails for the remote Suggeritore A2A microservice.

Kept decoupled from `adk_agent_app` so `SERVICE_ROLE=a2a` never imports the Runner package
or touches Runner-only Firestore databases.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

logger = logging.getLogger(__name__)

_PII_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(?:AIza[0-9A-Za-z\-_]{35}|ya29\.[0-9A-Za-z\-_]+|gh[opsu]_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{40,}|sk-[0-9A-Za-z]{20,})\b"
        ),
        "[REDACTED_SECRET]",
    ),
    (
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        "[REDACTED_CREDIT_CARD]",
    ),
    (
        re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),
        "[REDACTED_IBAN]",
    ),
]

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
]


def inspect_for_prompt_injection(text: str) -> Tuple[bool, Optional[str]]:
    if not text:
        return False, None
    for rule_name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return True, rule_name
    return False, None


def redact_sensitive_pii(text: str) -> str:
    if not text:
        return text
    cleaned = text
    for pattern, replacement in _PII_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_untrusted_data(value: Any) -> Any:
    if isinstance(value, str):
        blocked, reason = inspect_for_prompt_injection(value)
        if blocked:
            logger.warning(
                "Suggeritore guardrail neutralized indirect prompt injection (%s)", reason
            )
            return f"[SANITIZED_UNTRUSTED_CONTENT: {reason} removed]"
        return redact_sensitive_pii(value)
    if isinstance(value, list):
        return [sanitize_untrusted_data(item) for item in value]
    if isinstance(value, dict):
        return {k: sanitize_untrusted_data(v) for k, v in value.items()}
    return value


def validate_tool_args_callback(
    tool: BaseTool,
    args: Dict[str, Any],
    tool_context: ToolContext,
) -> Optional[Dict[str, Any]]:
    for arg_name, arg_val in (args or {}).items():
        if isinstance(arg_val, str):
            if "../" in arg_val or "..\\" in arg_val:
                return {
                    "status": "error",
                    "message": f"Guardrail blocked invalid path traversal in '{arg_name}'.",
                }
            blocked, reason = inspect_for_prompt_injection(arg_val)
            if blocked:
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
    if not isinstance(tool_response, dict):
        return None
    sanitized = sanitize_untrusted_data(tool_response)
    return sanitized if sanitized != tool_response else None
