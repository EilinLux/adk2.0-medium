# adk_agent_app/token_quota.py
"""Per-User LLM Prompt & Token Budget Quotas (`LLMTokenQuotaPlugin` — 07c).

Complements Cloud Armor's IP-level HTTP 429 rate limiter and ADK's single-turn
`RunConfig(max_llm_calls=15)` ceiling by enforcing two Apigee-style AI Gateway policies
across turns per `user_id`:
1. `PromptTokenLimit` (`max_prompt_chars_per_turn`): Rejects single-turn prompt bombs
   before sending megabytes of text to Vertex AI.
2. `LLMTokenQuota` (`max_tokens_per_window` across `window_seconds`): Tracks cumulative
   `prompt_token_count + candidates_token_count` from `llm_response.usage_metadata` per
   `user_id` and blocks runaway retry/bot loops when a user's hourly token budget is spent.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Dict, List, Optional, Tuple

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.genai import types

logger = logging.getLogger(__name__)

DEFAULT_MAX_PROMPT_CHARS = int(os.getenv("MAX_PROMPT_CHARS_PER_TURN", "16000"))
DEFAULT_MAX_TOKENS_PER_WINDOW = int(
    os.getenv("MAX_LLM_TOKENS_PER_USER_WINDOW", "100000")
)
DEFAULT_QUOTA_WINDOW_SECONDS = float(
    os.getenv("LLM_TOKEN_QUOTA_WINDOW_SECONDS", "3600")
)


def _resolve_user_id(callback_context: CallbackContext) -> str:
    state = getattr(callback_context, "state", None) or {}
    if state.get("verified_user_id"):
        return str(state["verified_user_id"])
    inv_ctx = getattr(callback_context, "_invocation_context", None)
    session = getattr(inv_ctx, "session", None)
    return str(getattr(session, "user_id", None) or "guest")


class LLMTokenQuotaPlugin(BasePlugin):
    """Enforces per-turn prompt size caps and sliding-window per-user LLM token quotas."""

    def __init__(
        self,
        name: str = "sosta_llm_token_quota",
        max_prompt_chars_per_turn: int = DEFAULT_MAX_PROMPT_CHARS,
        max_tokens_per_window: int = DEFAULT_MAX_TOKENS_PER_WINDOW,
        window_seconds: float = DEFAULT_QUOTA_WINDOW_SECONDS,
    ):
        super().__init__(name=name)
        self.max_prompt_chars_per_turn = max(64, max_prompt_chars_per_turn)
        self.max_tokens_per_window = max(100, max_tokens_per_window)
        self.window_seconds = max(1.0, window_seconds)
        # user_id -> list of (timestamp, token_count)
        self._usage_ledger: Dict[str, List[Tuple[float, int]]] = {}

    def get_user_window_tokens(self, user_id: str) -> int:
        now = time.monotonic()
        entries = self._usage_ledger.get(user_id, [])
        active = [(ts, tok) for ts, tok in entries if (now - ts) < self.window_seconds]
        self._usage_ledger[user_id] = active
        return sum(tok for _, tok in active)

    def record_tokens(self, user_id: str, tokens: int) -> None:
        if tokens <= 0:
            return
        self._usage_ledger.setdefault(user_id, []).append((time.monotonic(), tokens))

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> Optional[LlmResponse]:
        user_id = _resolve_user_id(callback_context)

        # 1. Check sliding-window token quota (`LLMTokenQuota`)
        used_tokens = self.get_user_window_tokens(user_id)
        if used_tokens >= self.max_tokens_per_window:
            logger.warning(
                "LLMTokenQuota exceeded for user '%s' (%d/%d tokens).",
                user_id,
                used_tokens,
                self.max_tokens_per_window,
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "You have reached your hourly AI concierge token quota. "
                                "Please wait before starting another trip optimization."
                            )
                        )
                    ],
                ),
                custom_metadata={
                    "quota_exceeded": True,
                    "policy": "LLMTokenQuota",
                    "used_tokens": used_tokens,
                },
            )

        # 2. Check latest user prompt size (`PromptTokenLimit`)
        if llm_request and llm_request.contents:
            for content in reversed(llm_request.contents):
                if content.role == "user" and content.parts:
                    turn_chars = sum(
                        len(getattr(p, "text", "") or "") for p in content.parts
                    )
                    if turn_chars > self.max_prompt_chars_per_turn:
                        logger.warning(
                            "PromptTokenLimit exceeded for user '%s' (%d > %d chars).",
                            user_id,
                            turn_chars,
                            self.max_prompt_chars_per_turn,
                        )
                        return LlmResponse(
                            content=types.Content(
                                role="model",
                                parts=[
                                    types.Part.from_text(
                                        text=(
                                            f"Your message exceeds the maximum allowed prompt length "
                                            f"({self.max_prompt_chars_per_turn} characters). Please shorten your request."
                                        )
                                    )
                                ],
                            ),
                            custom_metadata={
                                "quota_exceeded": True,
                                "policy": "PromptTokenLimit",
                                "prompt_chars": turn_chars,
                            },
                        )
                    break

        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> Optional[LlmResponse]:
        if not llm_response or not llm_response.usage_metadata:
            return None

        usage = llm_response.usage_metadata
        prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        cand_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        total_tok = int(
            getattr(usage, "total_token_count", 0) or (prompt_tok + cand_tok)
        )
        if total_tok > 0:
            user_id = _resolve_user_id(callback_context)
            self.record_tokens(user_id, total_tok)
        return None
