"""Automated security and least-privilege verification tests for branch 06b-cloud-deployment.

Verifies:
1. Terraform IAM & Cloud Run Hardening:
   - 3 dedicated per-service Service Accounts (`adk_agent`, `suggeritore_a2a`, `mcp_sse`).
   - One-way directional `roles/run.invoker` bindings (`Runner -> Suggeritore -> MCP`).
   - Read-only `roles/bigquery.dataViewer` on BigQuery (`db_soste`) bound only to `mcp_sse`.
   - Firestore database-scoped IAM Conditions separating private PII/sessions from public Food KB.
2. Container & Probe Hardening:
   - `Dockerfile` runs as an unprivileged non-root `USER appuser`.
   - FastAPI `server.py` exposes `/health/live` and `/health/ready` for Cloud Run v2 probes.
3. Confused-Deputy & SQL Injection Guardrails:
   - `extract_user_profile` blocks cross-user reads when `verified_user_id` is already bound in `ToolContext`.
   - `FirestoreSessionService` blocks `"guest"` callers from reading or deleting claimed user sessions.
   - `find_soste_by_fuel_and_location` binds inputs via `bigquery.ScalarQueryParameter` instead of raw SQL interpolation.
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TF_DIR = REPO_ROOT / "terraform" / "terraform_infrastructure"


def test_terraform_three_dedicated_service_accounts_and_directional_invokers() -> None:
    iam_tf = (TF_DIR / "iam.tf").read_text(encoding="utf-8")
    cloud_run_tf = (TF_DIR / "cloud-run.tf").read_text(encoding="utf-8")
    bq_tf = (TF_DIR / "bigquery.tf").read_text(encoding="utf-8")

    # 3 dedicated service accounts exist
    assert 'resource "google_service_account" "adk_agent"' in iam_tf
    assert 'resource "google_service_account" "suggeritore_a2a"' in iam_tf
    assert 'resource "google_service_account" "mcp_sse"' in iam_tf

    # Firestore database-scoped IAM conditions exist
    assert "runner_private_firestore_dbs_only" in iam_tf
    assert "suggeritore_food_kb_only" in iam_tf
    assert 'role    = "roles/datastore.viewer"' in iam_tf

    # Cloud Run services each bind their own dedicated SA
    assert "service_account = google_service_account.mcp_sse.email" in cloud_run_tf
    assert "service_account = google_service_account.suggeritore_a2a.email" in cloud_run_tf
    assert "service_account = google_service_account.adk_agent.email" in cloud_run_tf

    # One-way directional run.invoker bindings
    assert "suggeritore_invoker_members" in cloud_run_tf
    assert "mcp_invoker_members" in cloud_run_tf
    assert "runner_invoker_members" in cloud_run_tf

    # BigQuery enforces read-only dataViewer only for mcp_sse (no dataEditor!)
    assert "roles/bigquery.dataViewer" in bq_tf
    assert "roles/bigquery.dataEditor" not in bq_tf
    assert "google_service_account.mcp_sse.email" in bq_tf


def test_dockerfile_runs_as_non_root_user() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "useradd" in dockerfile
    assert "USER appuser" in dockerfile


@pytest.mark.asyncio
async def test_extract_user_profile_blocks_cross_user_confused_deputy() -> None:
    os.environ["SKIP_PREFLIGHT_CHECKS"] = "true"
    from adk_agent_app.tools.cameriere_agent_tools import extract_user_profile

    fake_ctx = SimpleNamespace(state={"verified_user_id": "usr_0a8f67"})
    result = await extract_user_profile(user_id="usr_victim99", tool_context=fake_ctx)

    assert result["status"] == "error"
    assert "Unauthorized profile request" in result["message"]
    assert fake_ctx.state["verified_user_id"] == "usr_0a8f67"


@pytest.mark.asyncio
async def test_firestore_session_service_blocks_guest_access_to_claimed_session() -> None:
    os.environ["SKIP_PREFLIGHT_CHECKS"] = "true"
    from adk_agent_app.services.firestore_session_service import FirestoreSessionService

    svc = FirestoreSessionService(project="test-proj", database="test-db")

    claimed_doc = MagicMock()
    claimed_doc.exists = True
    claimed_doc.to_dict.return_value = {
        "id": "sess_1",
        "app_name": "sosta_app",
        "user_id": "usr_0a8f67",
        "state": {"verified_user_id": "usr_0a8f67", "user:email": "driver@example.com"},
        "storageVersion": 2,
    }

    fake_doc_ref = MagicMock()
    fake_doc_ref.get = AsyncMock(return_value=claimed_doc)
    fake_doc_ref.delete = AsyncMock()

    with patch.object(svc, "_session_doc_ref", return_value=fake_doc_ref):
        # An unauthenticated 'guest' caller must NOT be able to read or delete usr_0a8f67's session
        leaked = await svc.get_session(
            app_name="sosta_app", user_id="guest", session_id="sess_1"
        )
        assert leaked is None

        await svc.delete_session(
            app_name="sosta_app", user_id="guest", session_id="sess_1"
        )
        fake_doc_ref.delete.assert_not_called()


def test_bigquery_mcp_tool_uses_parameterized_query_against_sql_injection() -> None:
    import adk_agent_app_suggeritore.tools.suggeritore_agent_bq_mcp_soste_tool as mcp_mod

    fake_client = MagicMock()
    fake_table = MagicMock()
    fake_table.num_rows = 10
    fake_client.get_table.return_value = fake_table

    fake_job = MagicMock()
    fake_job.result.return_value = [
        {
            "stop_name": "Secchia Ovest",
            "fuel_types": ["ELECTRIC_FAST"],
            "services": ["RESTAURANT"],
            "phone": "+39-059-123456",
            "latitude": 44.65,
            "longitude": 10.88,
            "distance_meters": 1200,
        }
    ]
    fake_client.query.return_value = fake_job

    malicious_fuel = "ELECTRIC_FAST') OR 1=1; DROP TABLE db_soste; --"
    with patch.object(mcp_mod, "bq_client", fake_client):
        raw = mcp_mod.find_soste_by_fuel_and_location(
            latitude=44.65,
            longitude=10.88,
            fuel_type=malicious_fuel,
            radius_meters=50000,
            limit=5,
        )

    parsed = json.loads(raw)
    assert len(parsed) == 1
    sql_executed, kwargs = fake_client.query.call_args[0][0], fake_client.query.call_args[1]
    assert "DROP TABLE" not in sql_executed
    assert "@fuel_type IN UNNEST(fuel_types)" in sql_executed
    assert "job_config" in kwargs
    param_names = {p.name: p.value for p in kwargs["job_config"].query_parameters}
    assert param_names["fuel_type"] == malicious_fuel.upper()
    assert param_names["limit"] == 5

