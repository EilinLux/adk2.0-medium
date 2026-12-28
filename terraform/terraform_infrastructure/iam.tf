# ==========================================
# DEDICATED PER-SERVICE ACCOUNTS (LEAST PRIVILEGE)
# ==========================================
# Never share one blanket identity across an entire multi-agent mesh.
# Each Cloud Run microservice receives its own dedicated non-human identity:
#   1. adk_agent       (SERVICE_ROLE=runner) -> Front-desk Gatekeeper, Registratore, Cameriere
#   2. suggeritore_a2a (SERVICE_ROLE=a2a)    -> Remote A2A Trip & Menu Optimizer
#   3. mcp_sse         (SERVICE_ROLE=mcp)    -> Standalone BigQuery Geospatial MCP Server

resource "google_service_account" "adk_agent" {
  project      = var.gcp_project
  account_id   = local.service_account_id
  display_name = "${var.service_account_display_name} (Runner)"
  description  = "Dedicated identity for SostaApp Production Runner (${var.environment})"
}

resource "google_service_account" "suggeritore_a2a" {
  project      = var.gcp_project
  account_id   = local.a2a_service_account_id
  display_name = "${var.service_account_display_name} (Suggeritore A2A)"
  description  = "Dedicated identity for Suggeritore A2A microservice (${var.environment})"
}

resource "google_service_account" "mcp_sse" {
  project      = var.gcp_project
  account_id   = local.mcp_service_account_id
  display_name = "${var.service_account_display_name} (BigQuery MCP SSE)"
  description  = "Dedicated identity for BigQuery MCP SSE tool server (${var.environment})"
}

# ==========================================
# RESOURCE-SCOPED STORAGE IAM (SUGGERITORE A2A ONLY)
# ==========================================
# Only MenuCheckerAgent inside Suggeritore A2A reads official allergen PDFs from GCS.

resource "google_storage_bucket_iam_member" "suggeritore_pdf_reader" {
  bucket = google_storage_bucket.product_specs_bucket.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.suggeritore_a2a.email}"
}

# ==========================================
# PROJECT-LEVEL LEAST-PRIVILEGE IAM BINDINGS
# ==========================================
# Note: Enabled by default (`var.enable_project_iam_bindings = true`).
# In restricted workshop sandboxes (e.g., @gcplab.me) where student accounts lack
# `resourcemanager.projects.setIamPolicy`, pass `-var="enable_project_iam_bindings=false"`.

locals {
  all_workload_service_accounts = {
    runner = google_service_account.adk_agent.email
    a2a    = google_service_account.suggeritore_a2a.email
    mcp    = google_service_account.mcp_sse.email
  }
}

# 1. Service 1 (Runner): Read/write access scoped strictly to Application DB & Session/Memory DB
resource "google_project_iam_member" "runner_firestore_scoped" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.adk_agent.email}"

  condition {
    title       = "runner_private_firestore_dbs_only"
    description = "Restricts Runner SA to user profiles and session/memory Firestore databases"
    expression  = "resource.name == \"projects/${var.gcp_project}/databases/${google_firestore_database.application_db.name}\" || resource.name.startsWith(\"projects/${var.gcp_project}/databases/${google_firestore_database.application_db.name}/\") || resource.name == \"projects/${var.gcp_project}/databases/${google_firestore_database.adk_session_memory.name}\" || resource.name.startsWith(\"projects/${var.gcp_project}/databases/${google_firestore_database.adk_session_memory.name}/\")"
  }
}

resource "google_project_iam_member" "runner_vertex_ai_user" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.adk_agent.email}"
}

# 2. Service 2 (Suggeritore A2A): Read-only access scoped strictly to Food Knowledge Base + Vertex AI RAG
#    Zero IAM access to traveler PII (`application-db-fs`) or chat logs (`session-memory-fs`).
resource "google_project_iam_member" "suggeritore_firestore_food_kb_viewer" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/datastore.viewer"
  member  = "serviceAccount:${google_service_account.suggeritore_a2a.email}"

  condition {
    title       = "suggeritore_food_kb_only"
    description = "Restricts Suggeritore A2A SA to read-only access on the public Food Knowledge Base"
    expression  = "resource.name == \"projects/${var.gcp_project}/databases/${google_firestore_database.food_knowledge_base.name}\" || resource.name.startsWith(\"projects/${var.gcp_project}/databases/${google_firestore_database.food_knowledge_base.name}/\")"
  }
}

resource "google_project_iam_member" "suggeritore_vertex_ai_user" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.suggeritore_a2a.email}"
}

# 3. Service 3 (MCP SSE): BigQuery query execution only (`roles/bigquery.dataViewer` granted on table/dataset in bigquery.tf)
#    Zero IAM access to Firestore, Cloud Storage, or Vertex AI.
resource "google_project_iam_member" "mcp_bigquery_job_user" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.mcp_sse.email}"
}

# 4. Standard Observability Roles (Cloud Logging, Monitoring, Cloud Trace) for all 3 microservices
resource "google_project_iam_member" "logging_log_writer" {
  for_each = var.enable_project_iam_bindings ? local.all_workload_service_accounts : {}
  project  = var.gcp_project
  role     = "roles/logging.logWriter"
  member   = "serviceAccount:${each.value}"
}

resource "google_project_iam_member" "monitoring_metric_writer" {
  for_each = var.enable_project_iam_bindings ? local.all_workload_service_accounts : {}
  project  = var.gcp_project
  role     = "roles/monitoring.metricWriter"
  member   = "serviceAccount:${each.value}"
}

resource "google_project_iam_member" "cloudtrace_agent" {
  for_each = var.enable_project_iam_bindings ? local.all_workload_service_accounts : {}
  project  = var.gcp_project
  role     = "roles/cloudtrace.agent"
  member   = "serviceAccount:${each.value}"
}

resource "google_project_iam_member" "extra_roles" {
  for_each = var.enable_project_iam_bindings ? toset(var.service_account_extra_roles) : toset([])
  project  = var.gcp_project
  role     = each.value
  member   = "serviceAccount:${google_service_account.adk_agent.email}"
}
