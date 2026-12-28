# ==========================================
# CLOUD RUN 3-SERVICE DISTRIBUTED STACK (v2)
# ==========================================
# Deploys the 3 SostaApp microservices from a shared container image:
# 1. MCP SSE Server (`adk-agent-dev-mcp-sse`)         -> SERVICE_ROLE=mcp
# 2. Suggeritore A2A Server (`adk-agent-dev-suggeritore-a2a`) -> SERVICE_ROLE=a2a
# 3. SostaApp Production Runner (`adk-agent-dev`)     -> SERVICE_ROLE=runner

locals {
  cloud_run_v2_ingress_map = {
    "all"                               = "INGRESS_TRAFFIC_ALL"
    "internal"                          = "INGRESS_TRAFFIC_INTERNAL_ONLY"
    "internal-and-cloud-load-balancing" = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  }
  # Entrypoint Runner ingress (defaults to INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER behind Cloud Armor LB)
  effective_v2_ingress = lookup(local.cloud_run_v2_ingress_map, var.cloud_run_ingress, "INGRESS_TRAFFIC_ALL")
  # When Direct VPC Egress is enabled, lock internal A2A and MCP services strictly to INGRESS_TRAFFIC_INTERNAL_ONLY
  internal_v2_ingress = var.enable_private_vpc_egress ? "INGRESS_TRAFFIC_INTERNAL_ONLY" : local.effective_v2_ingress

  # Optional CI/CD or admin identities allowed to run deployment smoke tests
  admin_invoker_members = distinct(compact([
    var.impersonate_service_account != "" ? "serviceAccount:${var.impersonate_service_account}" : "",
  ]))

  # ONE-WAY (DIRECTIONAL) SERVICE-TO-SERVICE INVOKER LISTS:
  # Runner -> Suggeritore A2A -> MCP SSE (never upstream or lateral!)
  runner_invoker_members      = local.admin_invoker_members
  suggeritore_invoker_members = distinct(concat(["serviceAccount:${google_service_account.adk_agent.email}"], local.admin_invoker_members))
  mcp_invoker_members         = distinct(concat(["serviceAccount:${google_service_account.suggeritore_a2a.email}"], local.admin_invoker_members))
}

# ------------------------------------------------------------------------------
# 1. MCP SSE SERVER (BigQuery Geospatial Tool Server)
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "mcp_sse" {
  name     = local.cloud_run_config.mcp_service_name
  location = var.gcp_region
  project  = var.gcp_project
  ingress  = local.internal_v2_ingress

  template {
    service_account = google_service_account.mcp_sse.email
    timeout         = "${local.cloud_run_config.timeout}s"

    dynamic "vpc_access" {
      for_each = var.enable_private_vpc_egress ? [1] : []
      content {
        network_interfaces {
          network    = google_compute_network.sosta_vpc[0].id
          subnetwork = google_compute_subnetwork.sosta_subnet[0].id
        }
        egress = "ALL_TRAFFIC"
      }
    }

    scaling {
      min_instance_count = local.cloud_run_config.min_instances
      max_instance_count = local.cloud_run_config.max_instances
    }

    containers {
      image = var.cloud_run_image_url

      resources {
        limits = {
          cpu    = local.cloud_run_config.cpu
          memory = local.cloud_run_config.memory
        }
        cpu_idle = true
      }

      env {
        name  = "SERVICE_ROLE"
        value = "mcp"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "1"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.gcp_project
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.gcp_region
      }
      env {
        name  = "ENVIRONMENT"
        value = var.environment
      }
      env {
        name  = "BIGQUERY_DATASET"
        value = local.bigquery_config.dataset_id
      }
      env {
        name  = "BIGQUERY_TABLE"
        value = local.bigquery_config.table_id
      }

      ports {
        container_port = 8080
      }

      startup_probe {
        http_get {
          path = "/health/ready"
          port = 8080
        }
        initial_delay_seconds = 0
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 12
      }

      liveness_probe {
        http_get {
          path = "/health/live"
          port = 8080
        }
        initial_delay_seconds = 10
        timeout_seconds       = 5
        period_seconds        = 15
        failure_threshold     = 3
      }
    }
  }

  labels = local.common_labels

  depends_on = [
    google_project_service.required_apis,
    google_service_account.mcp_sse,
    google_bigquery_table.db_soste,
  ]
}

# ------------------------------------------------------------------------------
# 2. SUGGERITORE A2A SERVER (Remote Trip Optimization Microservice)
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "suggeritore_a2a" {
  name     = local.cloud_run_config.suggeritore_service_name
  location = var.gcp_region
  project  = var.gcp_project
  ingress  = local.internal_v2_ingress

  template {
    service_account = google_service_account.suggeritore_a2a.email
    timeout         = "${local.cloud_run_config.timeout}s"

    dynamic "vpc_access" {
      for_each = var.enable_private_vpc_egress ? [1] : []
      content {
        network_interfaces {
          network    = google_compute_network.sosta_vpc[0].id
          subnetwork = google_compute_subnetwork.sosta_subnet[0].id
        }
        egress = "ALL_TRAFFIC"
      }
    }

    scaling {
      min_instance_count = local.cloud_run_config.min_instances
      max_instance_count = local.cloud_run_config.max_instances
    }

    containers {
      image = var.cloud_run_image_url

      resources {
        limits = {
          cpu    = local.cloud_run_config.cpu
          memory = local.cloud_run_config.memory
        }
        cpu_idle = true
      }

      env {
        name  = "SERVICE_ROLE"
        value = "a2a"
      }
      env {
        name  = "MCP_SSE_URL"
        value = "${google_cloud_run_v2_service.mcp_sse.uri}/sse"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "1"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.gcp_project
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.gcp_region
      }
      env {
        name  = "ENVIRONMENT"
        value = var.environment
      }
      env {
        name  = "FIRESTORE_FOOD_KB_DB"
        value = google_firestore_database.food_knowledge_base.name
      }
      env {
        name  = "GCS_BUCKET"
        value = google_storage_bucket.product_specs_bucket.name
      }
      env {
        name  = "VERTEX_RAG_LOCATION"
        value = "europe-west3"
      }
      env {
        name  = "VERTEX_RAG_CORPUS_DISPLAY_NAME"
        value = "sosta-product-specs-corpus"
      }
      env {
        name  = "ROUTES_API_SECRET_ID"
        value = google_secret_manager_secret.routes_api_key.secret_id
      }
      env {
        name  = "AGENT_GATEWAY_BASE_URL"
        value = var.agent_gateway_base_url
      }

      ports {
        container_port = 8080
      }

      startup_probe {
        http_get {
          path = "/health/ready"
          port = 8080
        }
        initial_delay_seconds = 0
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 12
      }

      liveness_probe {
        http_get {
          path = "/health/live"
          port = 8080
        }
        initial_delay_seconds = 10
        timeout_seconds       = 5
        period_seconds        = 15
        failure_threshold     = 3
      }
    }
  }

  labels = local.common_labels

  depends_on = [
    google_service_account.suggeritore_a2a,
    google_cloud_run_v2_service.mcp_sse,
    google_firestore_database.food_knowledge_base,
    google_storage_bucket.product_specs_bucket,
  ]
}

# ------------------------------------------------------------------------------
# 3. SOSTA APP PRODUCTION RUNNER (FastAPI + Firestore Session & Memory Services)
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "adk_agent" {
  name     = local.cloud_run_config.service_name
  location = var.gcp_region
  project  = var.gcp_project
  ingress  = local.effective_v2_ingress

  template {
    service_account = google_service_account.adk_agent.email
    timeout         = "${local.cloud_run_config.timeout}s"

    dynamic "vpc_access" {
      for_each = var.enable_private_vpc_egress ? [1] : []
      content {
        network_interfaces {
          network    = google_compute_network.sosta_vpc[0].id
          subnetwork = google_compute_subnetwork.sosta_subnet[0].id
        }
        egress = "ALL_TRAFFIC"
      }
    }

    scaling {
      min_instance_count = local.cloud_run_config.min_instances
      max_instance_count = local.cloud_run_config.max_instances
    }

    containers {
      image = var.cloud_run_image_url

      resources {
        limits = {
          cpu    = local.cloud_run_config.cpu
          memory = local.cloud_run_config.memory
        }
        cpu_idle = true
      }

      env {
        name  = "SERVICE_ROLE"
        value = "runner"
      }
      env {
        name  = "SUGGERITORE_A2A_URL"
        value = google_cloud_run_v2_service.suggeritore_a2a.uri
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "1"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.gcp_project
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.gcp_region
      }
      env {
        name  = "FIRESTORE_APP_DB"
        value = google_firestore_database.application_db.name
      }
      env {
        name  = "FIRESTORE_SESSION_DB"
        value = google_firestore_database.adk_session_memory.name
      }
      env {
        name  = "CORS_ALLOWED_ORIGINS"
        value = join(",", var.cors_allowed_origins)
      }
      env {
        name  = "AGENT_GATEWAY_BASE_URL"
        value = var.agent_gateway_base_url
      }
      env {
        name  = "REQUIRE_END_USER_AUTH"
        value = tostring(var.enforce_end_user_jwt_auth)
      }

      dynamic "env" {
        for_each = var.cloud_run_environment_variables
        content {
          name  = env.key
          value = env.value
        }
      }

      ports {
        container_port = 8080
      }

      startup_probe {
        http_get {
          path = "/health/ready"
          port = 8080
        }
        initial_delay_seconds = 0
        timeout_seconds       = 5
        period_seconds        = 5
        failure_threshold     = 15
      }

      liveness_probe {
        http_get {
          path = "/health/live"
          port = 8080
        }
        initial_delay_seconds = 15
        timeout_seconds       = 5
        period_seconds        = 15
        failure_threshold     = 3
      }
    }
  }

  labels = local.common_labels

  depends_on = [
    google_service_account.adk_agent,
    google_cloud_run_v2_service.suggeritore_a2a,
    google_firestore_database.application_db,
    google_firestore_database.adk_session_memory,
  ]
}

# ==========================================
# CLOUD RUN ONE-WAY IAM INVOKER POLICIES
# ==========================================
# Enforces directional least-privilege invocation across the 3-service mesh:
#   - Runner SA (`adk_agent`)       -> roles/run.invoker ONLY on `suggeritore_a2a`
#   - Suggeritore SA (`a2a-sa`)     -> roles/run.invoker ONLY on `mcp_sse`
#   - MCP SSE SA (`mcp-sa`)         -> ZERO roles/run.invoker permissions anywhere

resource "google_cloud_run_v2_service_iam_member" "mcp_sse_invokers" {
  for_each = toset(local.mcp_invoker_members)

  project  = var.gcp_project
  location = var.gcp_region
  name     = google_cloud_run_v2_service.mcp_sse.name
  role     = "roles/run.invoker"
  member   = each.value
}

resource "google_cloud_run_v2_service_iam_member" "suggeritore_a2a_invokers" {
  for_each = toset(local.suggeritore_invoker_members)

  project  = var.gcp_project
  location = var.gcp_region
  name     = google_cloud_run_v2_service.suggeritore_a2a.name
  role     = "roles/run.invoker"
  member   = each.value
}

resource "google_cloud_run_v2_service_iam_member" "adk_agent_invokers" {
  for_each = toset(local.runner_invoker_members)

  project  = var.gcp_project
  location = var.gcp_region
  name     = google_cloud_run_v2_service.adk_agent.name
  role     = "roles/run.invoker"
  member   = each.value
}

# 2. Optional Public Unauthenticated Access (if enabled via cloud_run_allow_public_access)
resource "google_cloud_run_v2_service_iam_member" "public_access_runner" {
  count    = var.cloud_run_allow_public_access ? 1 : 0
  project  = var.gcp_project
  location = var.gcp_region
  name     = google_cloud_run_v2_service.adk_agent.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
