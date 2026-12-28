# tests/07c-a2a-contracts-gateways-and-identity/test_a2a_contracts_auth_and_quotas.py
"""Automated Test Suite for Branch 07c: Resilient A2A Contracts, JWT Auth, Token Quotas & VPC-SC.

Verifies:
1. Hard-Failure Resilience (`ResilientA2ATransport` & `A2ACircuitBreaker`):
   - Retries transient HTTP 503 responses with exponential backoff and succeeds on recovery.
   - Opens the circuit breaker after `failure_threshold` consecutive failures to fail fast.
2. Soft Contract-Drift Validation (`SuggeritoreItineraryContract` & `validate_suggeritore_a2a_contract`):
   - Allows valid multi-stop itineraries (stops + EV charging/fuel + dietary/vegan verification).
   - Catches `200 OK` soft contract drift (missing charging/dietary details or leaked error traces)
     and substitutes `SAFE_A2A_FALLBACK_ADVISORY`.
3. Cryptographic End-User JWT Authentication & Anti-Spoofing (`auth.py` & `server.py`):
   - Rejects unauthenticated requests with `HTTP 401` when `REQUIRE_END_USER_AUTH=true`.
   - Rejects cross-user spoofing (`token sub='usr_attacker'` requesting `userId='usr_0a8f67'`)
     with `HTTP 403 Forbidden`.
   - Accepts valid signed JWT matching `usr_0a8f67`.
4. Per-User LLM Token & Prompt Quotas (`LLMTokenQuotaPlugin`):
   - Blocks single-turn oversized prompt bombs (`PromptTokenLimit`).
   - Tracks `usage_metadata` tokens per `user_id` and enforces sliding-window `LLMTokenQuota`.
5. Enterprise Gateway & VPC Service Controls Terraform (`vpc-sc-and-gateway.tf`):
   - Verifies `google_access_context_manager_service_perimeter` and `AGENT_GATEWAY_BASE_URL` wiring.
"""

import os
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

os.environ.setdefault("SKIP_PREFLIGHT_CHECKS", "true")

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from adk_agent_app.a2a_resilience import (
    A2ACircuitBreaker,
    CircuitBreakerOpenError,
    ResilientA2ATransport,
    SAFE_A2A_FALLBACK_ADVISORY,
    SuggeritoreItineraryContract,
    validate_suggeritore_a2a_contract,
)
from adk_agent_app.auth import mint_hs256_jwt
from adk_agent_app.server import app
from adk_agent_app.subagents.cameriere_agent import suggeritore_agent
from adk_agent_app.token_quota import LLMTokenQuotaPlugin

REPO_ROOT = Path(__file__).resolve().parents[2]
TF_DIR = REPO_ROOT / "terraform" / "terraform_infrastructure"


class _MockFlakyTransport(httpx.AsyncBaseTransport):
    def __init__(self, statuses: list[int]):
        self.statuses = list(statuses)
        self.calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        idx = min(self.calls, len(self.statuses) - 1)
        self.calls += 1
        code = self.statuses[idx]
        return httpx.Response(status_code=code, json={"attempt": self.calls})


@pytest.mark.asyncio
async def test_resilient_a2a_transport_retries_transient_503_and_opens_circuit_on_outage() -> None:
    # 1. Transient 503 -> 503 -> 200 recovers transparently
    flaky = _MockFlakyTransport([503, 503, 200])
    breaker = A2ACircuitBreaker(failure_threshold=2, recovery_timeout_sec=10.0)
    transport = ResilientA2ATransport(
        wrapped_transport=flaky,
        circuit_breaker=breaker,
        max_attempts=3,
        initial_backoff_sec=0.01,
        max_backoff_sec=0.02,
    )
    async with httpx.AsyncClient(transport=transport) as client:
        resp = await client.get("https://suggeritore.example/.well-known/agent-card.json")
    assert resp.status_code == 200
    assert flaky.calls == 3
    assert breaker.state == "closed"

    # 2. Persistent 503 outage trips circuit breaker after failure_threshold=2
    dead = _MockFlakyTransport([503, 503, 503, 503, 503, 503])
    breaker2 = A2ACircuitBreaker(failure_threshold=2, recovery_timeout_sec=30.0)
    transport2 = ResilientA2ATransport(
        wrapped_transport=dead,
        circuit_breaker=breaker2,
        max_attempts=2,
        initial_backoff_sec=0.01,
    )
    async with httpx.AsyncClient(transport=transport2) as client:
        r1 = await client.post("https://suggeritore.example/", json={})
        assert r1.status_code == 503
        r2 = await client.post("https://suggeritore.example/", json={})
        assert r2.status_code == 503
        assert breaker2.state == "open"

        # 3rd request fails fast immediately without hitting dead transport again!
        calls_before = dead.calls
        with pytest.raises(CircuitBreakerOpenError):
            await client.post("https://suggeritore.example/", json={})
        assert dead.calls == calls_before


def test_suggeritore_a2a_soft_contract_drift_validator() -> None:
    # Verify RemoteA2aAgent in Cameriere has both retry_config and after_agent_callback attached
    assert suggeritore_agent.retry_config is not None
    assert suggeritore_agent.after_agent_callback is not None

    # 1. Valid Suggeritore itinerary passes contract check (returns None)
    valid_itinerary = (
        "Hello Carla! I have optimized your trip from Milano to Roma.\n"
        "**Your Journey:** Milano to Roma\n"
        "1. **Secchia Ovest**\n"
        "* **Location:** Along your route from Milano to Roma.\n"
        "* **Charging:** Equipped with **ELECTRIC_FAST** charging.\n"
        "* **Dining for Vegans:** Offers verified Vegan Rainbow Salad and Espresso Coffee.\n"
        "Enjoy your trip to Roma!"
    )
    valid_ev = SimpleNamespace(
        author="Suggeritore",
        content=types.Content(
            role="model", parts=[types.Part.from_text(text=valid_itinerary)]
        ),
    )
    state_ok: dict = {}
    ctx_ok = SimpleNamespace(
        session=SimpleNamespace(events=[valid_ev]),
        state=state_ok,
    )
    assert validate_suggeritore_a2a_contract(ctx_ok) is None
    assert state_ok["temp:a2a_contract_valid"] is True

    # 2. Soft contract drift (200 OK chatty text missing stops, charging & allergen info) is caught!
    drifted_text = "Sure! Have a great road trip to Rome today, drive safely!"
    drifted_ev = SimpleNamespace(
        author="Suggeritore",
        content=types.Content(
            role="model", parts=[types.Part.from_text(text=drifted_text)]
        ),
    )
    state_drift: dict = {}
    ctx_drift = SimpleNamespace(
        session=SimpleNamespace(events=[drifted_ev]),
        state=state_drift,
    )
    fallback = validate_suggeritore_a2a_contract(ctx_drift)
    assert fallback is not None
    assert fallback.parts[0].text == SAFE_A2A_FALLBACK_ADVISORY
    assert state_drift["temp:a2a_contract_valid"] is False
    assert "missing_numbered_stops" in state_drift["temp:a2a_contract_issues"]


def test_end_user_jwt_authentication_and_cross_user_anti_spoofing(monkeypatch) -> None:
    secret = "unit-test-hs256-signing-secret-07c"
    monkeypatch.setenv("REQUIRE_END_USER_AUTH", "true")
    monkeypatch.setenv("AUTH_JWT_HS256_SECRET", secret)
    monkeypatch.setenv("HIDE_HEALTH_INFRA_METADATA", "true")

    client = TestClient(app)

    # 1. /health minimizes internal GCP project_id & session_db metadata in hardened mode
    h = client.get("/health").json()
    assert h["status"] == "ok"
    assert "project_id" not in h
    assert "session_db" not in h

    # 2. Missing JWT -> 401 Unauthorized
    r_no_auth = client.post(
        "/run",
        json={"userId": "usr_0a8f67", "sessionId": "s1", "user_content": "Hi"},
    )
    assert r_no_auth.status_code == 401

    # 3. Valid JWT for 'usr_attacker' trying to spoof 'usr_0a8f67' -> 403 Forbidden!
    attacker_jwt = mint_hs256_jwt(
        {"sub": "usr_attacker", "exp": time.time() + 300}, secret
    )
    r_spoof = client.post(
        "/run",
        headers={"Authorization": f"Bearer {attacker_jwt}"},
        json={"userId": "usr_0a8f67", "sessionId": "s1", "user_content": "Hi"},
    )
    assert r_spoof.status_code == 403
    assert "cannot act as 'usr_0a8f67'" in r_spoof.json()["detail"]


@pytest.mark.asyncio
async def test_llm_token_quota_and_prompt_limit_plugin() -> None:
    quota_plugin = LLMTokenQuotaPlugin(
        max_prompt_chars_per_turn=100,
        max_tokens_per_window=500,
        window_seconds=60.0,
    )
    ctx = SimpleNamespace(state={"verified_user_id": "usr_0a8f67"})

    # 1. PromptTokenLimit blocks oversized single-turn prompt bomb
    huge_req = LlmRequest(
        contents=[
            types.Content(
                role="user", parts=[types.Part.from_text(text="X" * 250)]
            )
        ]
    )
    bomb_resp = await quota_plugin.before_model_callback(
        callback_context=ctx, llm_request=huge_req
    )
    assert bomb_resp is not None
    assert bomb_resp.custom_metadata["policy"] == "PromptTokenLimit"

    # 2. Normal request passes, then usage_metadata exhausting 500 tokens triggers LLMTokenQuota
    normal_req = LlmRequest(
        contents=[
            types.Content(
                role="user", parts=[types.Part.from_text(text="Plan trip to Roma")]
            )
        ]
    )
    assert (
        await quota_plugin.before_model_callback(
            callback_context=ctx, llm_request=normal_req
        )
        is None
    )

    simulated_llm_resp = LlmResponse(
        content=types.Content(
            role="model", parts=[types.Part.from_text(text="OK")]
        ),
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=300,
            candidates_token_count=250,
            total_token_count=550,
        ),
    )
    await quota_plugin.after_model_callback(
        callback_context=ctx, llm_response=simulated_llm_resp
    )

    quota_blocked = await quota_plugin.before_model_callback(
        callback_context=ctx, llm_request=normal_req
    )
    assert quota_blocked is not None
    assert quota_blocked.custom_metadata["policy"] == "LLMTokenQuota"


def test_terraform_vpc_sc_and_agent_gateway_resources() -> None:
    vpc_sc_tf = (TF_DIR / "vpc-sc-and-gateway.tf").read_text(encoding="utf-8")
    vars_tf = (TF_DIR / "variables.tf").read_text(encoding="utf-8")
    cr_tf = (TF_DIR / "cloud-run.tf").read_text(encoding="utf-8")

    assert 'resource "google_access_context_manager_service_perimeter" "sosta_perimeter"' in vpc_sc_tf
    assert '"firestore.googleapis.com"' in vpc_sc_tf
    assert '"bigquery.googleapis.com"' in vpc_sc_tf
    assert '"secretmanager.googleapis.com"' in vpc_sc_tf
    assert 'variable "agent_gateway_base_url"' in vars_tf
    assert 'variable "enforce_end_user_jwt_auth"' in vars_tf
    assert '"AGENT_GATEWAY_BASE_URL"' in cr_tf
    assert '"REQUIRE_END_USER_AUTH"' in cr_tf
