# ==========================================
# CENTRALIZED AI GATEWAY ROUTING & VPC SERVICE CONTROLS (OPTIONAL 07c)
# ==========================================
# Completes the 5-Wall Enterprise AgentOps Zero-Trust Blueprint:
# 1. Optional Centralized Gateway Routing (`var.agent_gateway_base_url`):
#    Routes `Cameriere -> Suggeritore` A2A and `SosteSearchAgent -> MCP` calls through
#    Google Cloud Agent Gateway or Apigee API Management instead of direct service URLs.
# 2. Optional VPC Service Controls (`var.enable_vpc_service_controls`):
#    Wraps the GCP project inside a destination-based Access Context Manager Service Perimeter
#    guarding Cloud Run, Firestore, BigQuery, Cloud Storage, Vertex AI, Secret Manager, and DLP
#    so data cannot be exfiltrated to external GCP projects even with valid IAM tokens.

data "google_project" "current" {
  count      = var.enable_vpc_service_controls ? 1 : 0
  project_id = var.gcp_project
}

resource "google_access_context_manager_service_perimeter" "sosta_perimeter" {
  count  = var.enable_vpc_service_controls && var.access_context_manager_policy_id != "" ? 1 : 0
  parent = "accessPolicies/${var.access_context_manager_policy_id}"
  name   = "accessPolicies/${var.access_context_manager_policy_id}/servicePerimeters/${replace(local.resource_prefix, "-", "_")}_perimeter"
  title  = "SostaApp Zero-Trust AgentOps Perimeter (${var.environment})"

  status {
    resources = [
      "projects/${data.google_project.current[0].number}",
    ]

    restricted_services = [
      "run.googleapis.com",
      "firestore.googleapis.com",
      "bigquery.googleapis.com",
      "storage.googleapis.com",
      "aiplatform.googleapis.com",
      "secretmanager.googleapis.com",
      "dlp.googleapis.com",
    ]

    vpc_accessible_services {
      enable_restriction = true
      allowed_services   = ["RESTRICTED-SERVICES"]
    }
  }
}
