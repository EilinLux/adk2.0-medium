# ==========================================
# GOOGLE CLOUD SECRET MANAGER & CONVERSATION PROTECTION IAM (07b)
# ==========================================
# Isolates third-party routing/partner API credentials inside Secret Manager.
# Only `suggeritore_a2a` (which runs RoutePlannerAgent) is granted `secretAccessor` —
# neither the front-desk Runner nor the BigQuery MCP server can read this secret,
# and the secret never enters the LLM context window.

resource "google_secret_manager_secret" "routes_api_key" {
  project   = var.gcp_project
  secret_id = "${local.resource_prefix}-routes-api-key"

  replication {
    auto {}
  }

  labels = local.common_labels

  depends_on = [google_project_service.required_apis]
}

resource "google_secret_manager_secret_iam_member" "suggeritore_routes_secret_accessor" {
  project   = var.gcp_project
  secret_id = google_secret_manager_secret.routes_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.suggeritore_a2a.email}"
}

# Least-privilege Cloud Sensitive Data Protection (DLP) runtime inspection/redaction roles
resource "google_project_iam_member" "runner_dlp_user" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.adk_agent.email}"
}

resource "google_project_iam_member" "suggeritore_dlp_user" {
  count   = var.enable_project_iam_bindings ? 1 : 0
  project = var.gcp_project
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.suggeritore_a2a.email}"
}
