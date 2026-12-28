# ==========================================
# PRIVATE VPC, SUBNET (PRIVATE GOOGLE ACCESS) & CLOUD NAT (OPTIONAL 06c PERIMETER)
# ==========================================
# When `var.enable_private_vpc_egress = true`, wraps the 3 Cloud Run services inside an
# isolated VPC network:
# 1. Direct VPC Egress (`ALL_TRAFFIC`) routes all container outbound calls into `sosta_subnet`.
# 2. `private_ip_google_access = true` routes Firestore, BigQuery, GCS, and Vertex AI privately.
# 3. Internal services (`suggeritore_a2a` & `mcp_sse`) lock down to `INGRESS_TRAFFIC_INTERNAL_ONLY`.
# 4. Cloud Router + Cloud NAT provide controlled, auditable outbound egress without public container IPs.

resource "google_compute_network" "sosta_vpc" {
  count                   = var.enable_private_vpc_egress ? 1 : 0
  name                    = "${local.resource_prefix}-vpc"
  project                 = var.gcp_project
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
  description             = "Isolated VPC network for SostaApp Cloud Run multi-agent mesh (${var.environment})"
}

resource "google_compute_subnetwork" "sosta_subnet" {
  count                    = var.enable_private_vpc_egress ? 1 : 0
  name                     = "${local.resource_prefix}-subnet"
  project                  = var.gcp_project
  region                   = var.gcp_region
  network                  = google_compute_network.sosta_vpc[0].id
  ip_cidr_range            = var.vpc_subnet_cidr
  private_ip_google_access = true
  description              = "Regional subnet for Cloud Run Direct VPC Egress with Private Google Access"

  depends_on = [google_project_service.required_apis]
}

resource "google_compute_router" "sosta_router" {
  count   = var.enable_private_vpc_egress ? 1 : 0
  name    = "${local.resource_prefix}-nat-router"
  project = var.gcp_project
  region  = var.gcp_region
  network = google_compute_network.sosta_vpc[0].id
}

resource "google_compute_router_nat" "sosta_nat" {
  count                              = var.enable_private_vpc_egress ? 1 : 0
  name                               = "${local.resource_prefix}-cloud-nat"
  project                            = var.gcp_project
  region                             = var.gcp_region
  router                             = google_compute_router.sosta_router[0].name
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"

  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}
