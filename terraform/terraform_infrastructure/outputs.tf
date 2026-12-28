# ==========================================
# OUTPUT VALUES
# ==========================================
# Expose important resource information for use in other systems


# ==========================================
# CLOUD RUN OUTPUTS (3-Service Stack)
# ==========================================

output "cloud_run_service_url" {
  description = "The URL of the SostaApp Production Runner Cloud Run service"
  value       = google_cloud_run_v2_service.adk_agent.uri
}

output "cloud_run_service_name" {
  description = "The name of the SostaApp Production Runner Cloud Run service"
  value       = google_cloud_run_v2_service.adk_agent.name
}

output "cloud_run_suggeritore_a2a_url" {
  description = "The URL of the Suggeritore A2A Cloud Run service"
  value       = google_cloud_run_v2_service.suggeritore_a2a.uri
}

output "cloud_run_mcp_sse_url" {
  description = "The URL of the BigQuery MCP SSE Cloud Run service"
  value       = google_cloud_run_v2_service.mcp_sse.uri
}



# ==========================================
# SERVICE ACCOUNT OUTPUTS
# ==========================================

output "service_account_email" {
  description = "Email of the dedicated SostaApp Runner service account"
  value       = google_service_account.adk_agent.email
}

output "suggeritore_service_account_email" {
  description = "Email of the dedicated Suggeritore A2A service account"
  value       = google_service_account.suggeritore_a2a.email
}

output "mcp_service_account_email" {
  description = "Email of the dedicated BigQuery MCP SSE service account"
  value       = google_service_account.mcp_sse.email
}

output "service_account_id" {
  description = "The ID of the service account"
  value       = google_service_account.adk_agent.unique_id
}

output "service_account_name" {
  description = "The name of the service account"
  value       = google_service_account.adk_agent.account_id
}

# ==========================================
# BIGQUERY OUTPUTS
# ==========================================

output "bigquery_dataset_id" {
  description = "The ID of the BigQuery dataset"
  value       = google_bigquery_dataset.soste_app_dev.dataset_id
}

output "bigquery_dataset_project" {
  description = "The project containing the BigQuery dataset"
  value       = google_bigquery_dataset.soste_app_dev.project
}

output "bigquery_table_id" {
  description = "The ID of the BigQuery table"
  value       = google_bigquery_table.db_soste.table_id
}

output "bigquery_table_full_id" {
  description = "The fully qualified ID of the BigQuery table (project.dataset.table)"
  value       = "${google_bigquery_table.db_soste.project}.${google_bigquery_table.db_soste.dataset_id}.${google_bigquery_table.db_soste.table_id}"
}

# ==========================================
# FIRESTORE OUTPUTS
# ==========================================

output "firestore_session_database_name" {
  description = "Name of the Firestore session memory database"
  value       = google_firestore_database.adk_session_memory.name
}

output "firestore_session_database_uid" {
  description = "UID of the Firestore session memory database"
  value       = google_firestore_database.adk_session_memory.uid
}

output "firestore_food_kb_database_name" {
  description = "Name of the Firestore food knowledge base database"
  value       = google_firestore_database.food_knowledge_base.name
}

output "firestore_food_kb_database_uid" {
  description = "UID of the Firestore food knowledge base database"
  value       = google_firestore_database.food_knowledge_base.uid
}

output "firestore_application_database_name" {
  description = "Name of the Firestore application database"
  value       = google_firestore_database.application_db.name
}

output "firestore_application_database_uid" {
  description = "UID of the Firestore application database"
  value       = google_firestore_database.application_db.uid
}

# ==========================================
# GCP PROJECT INFORMATION
# ==========================================

output "gcp_project_id" {
  description = "The GCP project ID"
  value       = var.gcp_project
}

output "gcp_region" {
  description = "The GCP region"
  value       = var.gcp_region
}

output "environment" {
  description = "The deployment environment"
  value       = var.environment
}

# ==========================================
# DEPLOYMENT INFORMATION
# ==========================================

output "deployment_summary" {
  description = "Summary of the deployed 3-service Cloud Run infrastructure"
  value = {
    runner_service_name         = google_cloud_run_v2_service.adk_agent.name
    runner_service_url          = google_cloud_run_v2_service.adk_agent.uri
    suggeritore_a2a_url         = google_cloud_run_v2_service.suggeritore_a2a.uri
    mcp_sse_url                 = google_cloud_run_v2_service.mcp_sse.uri
    load_balancer_ip            = google_compute_global_address.lb_ip.address
    load_balancer_url           = "http://${google_compute_global_address.lb_ip.address}"
    cloud_armor_policy          = google_compute_security_policy.sosta_armor.name
    service_account             = google_service_account.adk_agent.email
    suggeritore_service_account = google_service_account.suggeritore_a2a.email
    mcp_service_account         = google_service_account.mcp_sse.email
    bigquery_table              = "${google_bigquery_table.db_soste.project}.${google_bigquery_table.db_soste.dataset_id}.${google_bigquery_table.db_soste.table_id}"
    firestore_dbs = [
      google_firestore_database.application_db.name,
      google_firestore_database.adk_session_memory.name,
      google_firestore_database.food_knowledge_base.name,
    ]
    region      = var.gcp_region
    environment = var.environment
  }
}

# ==========================================
# AUTHENTICATION INFORMATION
# ==========================================

output "authentication_info" {
  description = "Information needed for authentication and configuration"
  value = {
    service_account_email   = google_service_account.adk_agent.email
    service_account_id      = google_service_account.adk_agent.unique_id
    gcp_project             = var.gcp_project
    cloud_run_url           = google_cloud_run_v2_service.adk_agent.uri
    load_balancer_ip        = google_compute_global_address.lb_ip.address
    load_balancer_url       = "http://${google_compute_global_address.lb_ip.address}"
    requires_authentication = var.require_authentication
  }
}

# ==========================================
# LOAD BALANCER & CLOUD ARMOR OUTPUTS
# ==========================================

output "load_balancer_ip" {
  description = "External IPv4 address of the Application Load Balancer"
  value       = google_compute_global_address.lb_ip.address
}

output "load_balancer_url" {
  description = "HTTP entrypoint URL for the SostaApp runner via the External Load Balancer"
  value       = "http://${google_compute_global_address.lb_ip.address}"
}

output "cloud_armor_policy_name" {
  description = "Name of the Cloud Armor security policy attached to the load balancer backend"
  value       = google_compute_security_policy.sosta_armor.name
}

output "cloud_armor_policy_id" {
  description = "ID of the Cloud Armor security policy"
  value       = google_compute_security_policy.sosta_armor.id
}

# ==========================================
# MONITORING ENDPOINTS
# ==========================================

output "cloud_run_metrics_dashboard" {
  description = "URL to Cloud Run metrics dashboard"
  value       = "https://console.cloud.google.com/run/detail/${var.gcp_region}/${google_cloud_run_v2_service.adk_agent.name}/metrics?project=${var.gcp_project}"
}

output "cloud_run_logs_url" {
  description = "URL to Cloud Run logs in Cloud Logging"
  value       = "https://console.cloud.google.com/logs/query;query=resource.type=%22cloud_run_revision%22%20resource.labels.service_name=%22${google_cloud_run_v2_service.adk_agent.name}%22?project=${var.gcp_project}"
}

output "bigquery_console_url" {
  description = "URL to BigQuery dataset in Cloud Console"
  value       = "https://console.cloud.google.com/bigquery?project=${var.gcp_project}&p=${var.gcp_project}&d=${google_bigquery_dataset.soste_app_dev.dataset_id}"
}

output "product_specs_bucket_name" {
  description = "The name of the GCS bucket storing product PDF specification sheets."
  value       = google_storage_bucket.product_specs_bucket.name
}

output "product_specs_bucket_url" {
  description = "The gs:// URI of the product specification bucket."
  value       = "gs://${google_storage_bucket.product_specs_bucket.name}"
}

# ==========================================
# MEMORYSTORE REDIS OUTPUTS
# ==========================================

output "redis_host" {
  description = "IP address of the Cloud Memorystore Redis instance (empty if disabled)"
  value       = var.enable_memorystore_redis && length(google_redis_instance.cache) > 0 ? google_redis_instance.cache[0].host : ""
}

output "redis_port" {
  description = "Port number of the Cloud Memorystore Redis instance (empty if disabled)"
  value       = var.enable_memorystore_redis && length(google_redis_instance.cache) > 0 ? google_redis_instance.cache[0].port : 0
}

# ==========================================
# SECRET MANAGER OUTPUTS (07b)
# ==========================================

output "routes_api_secret_id" {
  description = "Secret Manager secret ID holding the external routing API key (accessible only by suggeritore_a2a)"
  value       = google_secret_manager_secret.routes_api_key.secret_id
}

# ==========================================
# AI GATEWAY & VPC SERVICE CONTROLS OUTPUTS (07c)
# ==========================================

output "agent_gateway_base_url" {
  description = "Configured centralized Agent Gateway / Apigee base URL (empty when using direct Cloud Run OIDC mesh)"
  value       = var.agent_gateway_base_url
}

output "vpc_sc_perimeter_name" {
  description = "Access Context Manager VPC Service Controls perimeter resource name (empty if disabled)"
  value       = length(google_access_context_manager_service_perimeter.sosta_perimeter) > 0 ? google_access_context_manager_service_perimeter.sosta_perimeter[0].name : ""
}