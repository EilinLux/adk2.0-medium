# adk_agent_app/a2a_resilience.py
"""Resilient A2A Transport, Circuit Breaker & Soft Contract-Drift Validation (07c).

Solves both failure modes of `RemoteA2aAgent` (`Cameriere -> Suggeritore`):
1. Hard Transport Failures (HTTP 429/502/503/504, cold-start timeouts, connection drops):
   - `ResilientA2ATransport` retries transient HTTP and transport errors with exponential
     backoff and jitter before failing over to `A2ACircuitBreaker` (fail-fast protection).
2. Soft Contract Drift (`HTTP 200 OK` with changed, truncated, or ungrounded format):
   - `SuggeritoreItineraryContract` and `validate_suggeritore_a2a_contract` (`after_agent_callback`
     on `suggeritore_agent`) deterministically check every `200 OK` A2A response on `Cameriere`'s
     side so drifted or safety-incomplete itineraries never pass quietly to travelers.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from typing import List, Optional, Set

from google.adk.agents.callback_context import CallbackContext
from google.genai import types
import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES: Set[int] = {408, 429, 500, 502, 503, 504}

SAFE_A2A_FALLBACK_ADVISORY = (
    "I encountered a temporary validation issue while verifying live highway charging "
    "and official allergen sheets from our trip optimization service (Suggeritore). "
    "For your safety — especially regarding dietary/allergen requirements and EV charging "
    "availability — please retry in a moment or verify allergen labels directly on-site."
)


class CircuitBreakerOpenError(httpx.TransportError):
    """Raised when the downstream A2A microservice circuit breaker is OPEN."""


class A2ACircuitBreaker:
    """Fail-fast state machine (`closed` -> `open` -> `half_open`) protecting A2A calls."""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout_sec: float = 30.0,
    ):
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_sec = max(0.1, recovery_timeout_sec)
        self.consecutive_failures: int = 0
        self.opened_at: Optional[float] = None

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        if (time.monotonic() - self.opened_at) >= self.recovery_timeout_sec:
            return "half_open"
        return "open"

    def before_request(self) -> None:
        if self.state == "open":
            raise CircuitBreakerOpenError(
                "Suggeritore A2A circuit breaker is OPEN; failing fast to protect Runner latency."
            )

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.opened_at = time.monotonic()
            logger.error(
                "A2A Circuit Breaker OPENED after %d consecutive failures (cooldown=%.1fs).",
                self.consecutive_failures,
                self.recovery_timeout_sec,
            )


class ResilientA2ATransport(httpx.AsyncBaseTransport):
    """Wraps an `httpx.AsyncBaseTransport` with bounded exponential-backoff retries and a circuit breaker."""

    def __init__(
        self,
        wrapped_transport: Optional[httpx.AsyncBaseTransport] = None,
        circuit_breaker: Optional[A2ACircuitBreaker] = None,
        max_attempts: int = 3,
        initial_backoff_sec: float = 0.25,
        max_backoff_sec: float = 4.0,
        jitter_ratio: float = 0.15,
    ):
        self._transport = wrapped_transport or httpx.AsyncHTTPTransport()
        self.circuit_breaker = circuit_breaker or A2ACircuitBreaker()
        self.max_attempts = max(1, max_attempts)
        self.initial_backoff_sec = initial_backoff_sec
        self.max_backoff_sec = max_backoff_sec
        self.jitter_ratio = jitter_ratio

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.circuit_breaker.before_request()

        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = await self._transport.handle_async_request(request)
                if response.status_code in RETRYABLE_STATUS_CODES:
                    if attempt < self.max_attempts:
                        await response.aclose()
                        await self._sleep_backoff(attempt)
                        continue
                    self.circuit_breaker.record_failure()
                    return response

                self.circuit_breaker.record_success()
                return response

            except CircuitBreakerOpenError:
                raise
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < self.max_attempts:
                    logger.warning(
                        "Transient A2A transport error on attempt %d/%d (%s); retrying...",
                        attempt,
                        self.max_attempts,
                        exc,
                    )
                    await self._sleep_backoff(attempt)
                    continue
                self.circuit_breaker.record_failure()
                raise

        self.circuit_breaker.record_failure()
        raise last_exc or httpx.ConnectError("A2A request failed after max retries.")

    async def _sleep_backoff(self, attempt: int) -> None:
        base = min(
            self.max_backoff_sec,
            self.initial_backoff_sec * (2 ** (attempt - 1)),
        )
        jitter = base * self.jitter_ratio * random.random()
        await asyncio.sleep(base + jitter)

    async def aclose(self) -> None:
        await self._transport.aclose()


# ==============================================================================
# SOFT CONTRACT-DRIFT VALIDATION (`Cameriere <- Suggeritore` A2A Output Check)
# ==============================================================================

_NUMBERED_STOP_RE = re.compile(r"(?:^|\n)\s*1\.\s+\*{0,2}[A-Za-zÀ-ÿ0-9]", re.MULTILINE)
_CHARGING_OR_FUEL_RE = re.compile(
    r"\b(?:charging|fuel|electric|gasoline|diesel|lpg|methane|carburante|ricarica|ev)\b",
    re.IGNORECASE,
)
_DINING_OR_DIET_RE = re.compile(
    r"\b(?:dining|vegan|vegetarian|gluten|allergen|salad|sandwich|coffee|menu|food|preferences|ristorazione|opzioni)\b",
    re.IGNORECASE,
)
_RAW_ERROR_LEAK_RE = re.compile(
    r"(?:Traceback \(most recent call last\)|BigQuery Execution Exception|ConnectionRefusedError|JSONRPCError)",
    re.IGNORECASE,
)


class SuggeritoreItineraryContract(BaseModel):
    """Deterministic contract validated on `Cameriere`'s side for every `Suggeritore` A2A response."""

    raw_text: str = Field(..., min_length=40)
    has_numbered_stops: bool
    has_charging_or_fuel_section: bool
    has_dining_or_dietary_section: bool
    has_no_raw_error_trace: bool
    issues: List[str] = Field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return (
            len(self.raw_text.strip()) >= 40
            and self.has_numbered_stops
            and self.has_charging_or_fuel_section
            and self.has_dining_or_dietary_section
            and self.has_no_raw_error_trace
            and not self.issues
        )

    @classmethod
    def evaluate(cls, response_text: str) -> "SuggeritoreItineraryContract":
        text = (response_text or "").strip()
        issues: List[str] = []

        if len(text) < 40:
            issues.append("response_too_short")

        has_stops = bool(_NUMBERED_STOP_RE.search(text))
        if not has_stops:
            issues.append("missing_numbered_stops")

        has_fuel = bool(_CHARGING_OR_FUEL_RE.search(text))
        if not has_fuel:
            issues.append("missing_charging_or_fuel_details")

        has_dining = bool(_DINING_OR_DIET_RE.search(text))
        if not has_dining:
            issues.append("missing_dining_or_dietary_details")

        no_raw_err = not bool(_RAW_ERROR_LEAK_RE.search(text))
        if not no_raw_err:
            issues.append("contains_upstream_error_trace")

        return cls(
            raw_text=text or "<empty>",
            has_numbered_stops=has_stops,
            has_charging_or_fuel_section=has_fuel,
            has_dining_or_dietary_section=has_dining,
            has_no_raw_error_trace=no_raw_err,
            issues=issues,
        )


def validate_suggeritore_a2a_contract(
    callback_context: CallbackContext,
) -> Optional[types.Content]:
    """ADK `after_agent_callback` attached to `RemoteA2aAgent` (`Suggeritore`) inside `Cameriere`.

    Catches `200 OK` soft contract drift or leaked error payloads from `Suggeritore` and
    substitutes a safe travel advisory rather than passing unverified output to the driver.
    """
    session = getattr(callback_context, "session", None)
    if session is None:
        inv_ctx = getattr(callback_context, "_invocation_context", None)
        session = getattr(inv_ctx, "session", None)

    latest_a2a_text = ""
    if session and getattr(session, "events", None):
        for event in reversed(session.events):
            if getattr(event, "author", "") == "Suggeritore" and event.content and event.content.parts:
                parts_text = [
                    p.text for p in event.content.parts if hasattr(p, "text") and p.text
                ]
                if parts_text:
                    latest_a2a_text = "\n".join(parts_text).strip()
                    break

    contract = SuggeritoreItineraryContract.evaluate(latest_a2a_text)
    state = getattr(callback_context, "state", None)
    if state is not None:
        state["temp:a2a_contract_valid"] = contract.is_valid
        state["temp:a2a_contract_issues"] = contract.issues

    if not contract.is_valid:
        logger.warning(
            "Suggeritore A2A soft contract drift detected on Cameriere side: issues=%s",
            contract.issues,
        )
        return types.Content(
            role="model",
            parts=[types.Part.from_text(text=SAFE_A2A_FALLBACK_ADVISORY)],
        )

    return None
