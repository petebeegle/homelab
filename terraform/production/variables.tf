variable "github_token" {
  description = "GitHub token to use for the bootstrap script"
  type        = string
  sensitive   = true
}

variable "github_user" {
  description = "GitHub user to use for the bootstrap script"
  type        = string
}

variable "docker_user" {
  description = "Docker user for authenticating to the pass-through docker registry"
  type        = string
}

variable "docker_password" {
  description = "Docker password for authenticating to the pass-through docker registry"
  type        = string
  sensitive   = true
}

variable "nodes" {
  description = "List of nodes to create in the cluster"
  type = list(object({
    address      = string
    node         = string
    vm_id        = number
    memory       = number
    cores        = number
    machine_type = string
    disk_size    = number
  }))
  # Not secret, so it lives here rather than in the ignored terraform.tfvars, which must not set
  # nodes (a tfvars value overrides this default). The 36000 MiB workers leave pve01 and pve02
  # headroom; see docs/decisions.md and tools/terraform/tests/test_proxmox_memory_budget.py.
  default = [
    {
      address      = "192.168.30.150"
      node         = "pve01"
      vm_id        = 150
      memory       = 16000
      cores        = 4
      machine_type = "controlplane"
      disk_size    = 40
    },
    {
      address      = "192.168.30.151"
      node         = "pve02"
      vm_id        = 151
      memory       = 16000
      cores        = 4
      machine_type = "controlplane"
      disk_size    = 40
    },
    {
      address      = "192.168.30.160"
      node         = "pve01"
      vm_id        = 160
      memory       = 36000
      cores        = 20
      machine_type = "worker"
      disk_size    = 40
    },
    {
      address      = "192.168.30.161"
      node         = "pve02"
      vm_id        = 161
      memory       = 36000
      cores        = 16
      machine_type = "worker"
      disk_size    = 90
    },
    {
      address      = "192.168.30.162"
      node         = "pve03"
      vm_id        = 162
      memory       = 24000
      cores        = 4
      machine_type = "worker"
      disk_size    = 90
    }
  ]

  validation {
    condition = alltrue([
      for node in var.nodes : can(regex("^pve", node.node))
    ])
    error_message = "The node field must start with 'pve' (e.g., pve01, pve02, etc.)."
  }

  validation {
    condition = alltrue([
      for node in var.nodes : contains(["controlplane", "worker"], node.machine_type)
    ])
    error_message = "The machine_type must be either 'controlplane' or 'worker'."
  }

  validation {
    condition = alltrue([
      for node in var.nodes : node.cores >= 1
    ])
    error_message = "The cores must be at least 1."
  }

  validation {
    condition = alltrue([
      for node in var.nodes : can(cidrhost("${node.address}/24", 0)) && can(regex("^192\\.168\\.30\\.", node.address))
    ])
    error_message = "All keys in the nodes map must be valid IP addresses from the 192.168.30.0/24 subnet."
  }

  validation {
    condition = length([
      for node in var.nodes : node.vm_id
      ]) == length(distinct([
        for node in var.nodes : node.vm_id
    ]))
    error_message = "All vm_id values must be unique across nodes."
  }

  validation {
    condition = length([
      for node in var.nodes : node if node.machine_type == "controlplane"
    ]) >= 1
    error_message = "At least one controlplane node is required."
  }
}

variable "talos_version" {
  description = "The version of Talos to use for the cluster"
  type        = string
  # Matches the nodes; Renovate bumps it. Upgrading the nodes is docs/runbooks/upgrade-talos.md.
  default = "v1.12.1"
}

variable "kubernetes_version" {
  description = "Pins the Talos-generated Kubernetes component images so provider defaults cannot jump ahead of the selected Talos version"
  type        = string
  # Matches the nodes; Renovate offers patch releases. Applying it is the upgrade; do not use
  # talosctl upgrade-k8s (docs/runbooks/upgrade-talos.md).
  default = "v1.35.12"
}

variable "kubeconfig_output_path" {
  description = "Path where the production kubeconfig should be written"
  type        = string
  default     = "~/.kube/homelab-production.config"
}

variable "talosconfig_output_path" {
  description = "Path where the production talosconfig should be written"
  type        = string
  default     = "~/.talos/homelab-production.config"
}

variable "flux_bootstrap_path" {
  description = "Repository path that Flux should bootstrap for production"
  type        = string
  default     = "./kubernetes/clusters/production"
}

variable "onepassword_service_account_token_ref" {
  description = "Non-secret op:// reference used to bootstrap the production operator service-account token"
  type        = string
  default     = "op://cluster bootstrap/onepassword-production-operator/credential"

  validation {
    condition     = startswith(var.onepassword_service_account_token_ref, "op://")
    error_message = "The 1Password service-account token reference must use the op:// scheme."
  }
}
