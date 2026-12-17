resource "google_project_service" "container" {
  service            = "container.googleapis.com"
  disable_on_destroy = false
}

resource "google_container_cluster" "this" {
  name           = var.cluster_name
  location       = var.region
  node_locations = var.zones

  # Node pools are managed separately below.
  remove_default_node_pool = true
  initial_node_count       = 1

  deletion_protection = false

  release_channel {
    channel = "REGULAR"
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  depends_on = [google_project_service.container]
}

# Small always-on pool for the control-plane add-ons (Prometheus, Grafana, KEDA).
resource "google_container_node_pool" "system" {
  name       = "system"
  cluster    = google_container_cluster.this.id
  node_count = 1

  node_config {
    machine_type = var.system_machine_type
    disk_size_gb = 50
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }
}

# GPU pool for vLLM. Scales to zero when nothing needs a GPU.
resource "google_container_node_pool" "gpu" {
  name    = "gpu-l4"
  cluster = google_container_cluster.this.id

  autoscaling {
    min_node_count = 0
    max_node_count = var.gpu_pool_max_nodes
  }

  node_config {
    machine_type = var.gpu_machine_type
    spot         = var.gpu_spot
    disk_size_gb = 200
    disk_type    = "pd-balanced"
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]

    guest_accelerator {
      type  = var.gpu_type
      count = var.gpu_count_per_node

      gpu_driver_installation_config {
        gpu_driver_version = "LATEST"
      }
    }

    labels = {
      "workload" = "llm-inference"
    }

    # GKE adds the nvidia.com/gpu taint to GPU nodes automatically, so only
    # pods that request a GPU land here.

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }
}
