variable "project_id" {
  description = "GCP project to create the cluster in."
  type        = string
}

variable "region" {
  description = "Region for the cluster. Must have L4 GPU quota."
  type        = string
  default     = "europe-west4"
}

variable "zones" {
  description = "Zones for the node pools. Pick zones in the region that offer nvidia-l4."
  type        = list(string)
  default     = ["europe-west4-a"]
}

variable "cluster_name" {
  description = "Name of the GKE cluster."
  type        = string
  default     = "vllm-bench"
}

variable "system_machine_type" {
  description = "Machine type for the CPU pool that runs Prometheus, Grafana and KEDA."
  type        = string
  default     = "e2-standard-4"
}

variable "gpu_machine_type" {
  description = "Machine type for the GPU pool. g2-standard-8 has one L4."
  type        = string
  default     = "g2-standard-8"
}

variable "gpu_type" {
  description = "Accelerator type attached to each GPU node."
  type        = string
  default     = "nvidia-l4"
}

variable "gpu_count_per_node" {
  description = "Number of GPUs per node."
  type        = number
  default     = 1
}

variable "gpu_pool_max_nodes" {
  description = "Upper bound for the GPU pool autoscaler, per zone."
  type        = number
  default     = 2
}

variable "gpu_spot" {
  description = "Use spot VMs for GPU nodes. Much cheaper; nodes can be reclaimed."
  type        = bool
  default     = true
}
