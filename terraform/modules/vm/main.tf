locals {
  datastore = data.proxmox_virtual_environment_datastores.this.datastores[0]
}

resource "random_pet" "name" {
  length = 2
}

data "proxmox_virtual_environment_datastores" "this" {
  node_name = var.target_node_name
  filters = {
    id = var.boot.datastore
  }
}

output "ds" {
  value = data.proxmox_virtual_environment_datastores.this.datastores[0].id
}


resource "proxmox_virtual_environment_vm" "kubernetes_node" {
  name        = "k8s-${random_pet.name.id}"
  description = <<EOF
    Updated At: ${timestamp()}
    Managed By: Terraform
  EOF

  node_name = var.target_node_name
  vm_id     = var.vm_id
  agent {
    enabled = true
  }
  stop_on_destroy = true

  cpu {
    cores = var.cpu_cores
    # The host's real CPU, AVX2 included; see docs/decisions.md. Changing this reboots
    # the VM on apply, so roll it out one VM at a time with -target.
    type = "host"
  }

  memory {
    dedicated = var.memory
    floating  = 0
  }

  cdrom {
    file_id   = var.boot.file
    interface = "ide3"
  }

  disk {
    datastore_id = local.datastore.id
    interface    = "scsi0"
    size         = var.disk_size
  }

  boot_order = ["scsi0", "ide3"]

  network_device {
    bridge = "vmbr0"
    model  = "virtio"
  }

  dynamic "hostpci" {
    for_each = var.pci_passthrough_devices

    content {
      device   = "hostpci${hostpci.key}"
      id       = hostpci.value.id
      mapping  = hostpci.value.mapping
      mdev     = hostpci.value.mdev
      pcie     = hostpci.value.pcie
      rom_file = hostpci.value.rom_file
      rombar   = hostpci.value.rombar
      xvga     = hostpci.value.xvga
    }
  }

  initialization {
    datastore_id = local.datastore.id

    ip_config {
      ipv4 {
        address = "${var.network.address}/24"
        gateway = var.network.gateway
      }
    }
  }


  lifecycle {
    ignore_changes = [description, tags]
  }
  tags = concat(["kubernetes"], var.additional_tags)
}
