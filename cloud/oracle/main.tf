# Dedicated OCI Resource Manager stack for the desktop pet. No application secrets.
terraform {
  required_version = ">= 1.5, < 2.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 7.0"
    }
  }
}

variable "compartment_ocid" {
  type        = string
  description = "放置实例和专用网络的区间 OCID"
}

variable "region" {
  type        = string
  description = "请选择账户主区域，并先检查剩余免费额度"
}

variable "operator_ipv4" {
  type        = string
  description = "允许 SSH 管理的单个公网 IPv4 地址，不加斜线和掩码"
  validation {
    condition     = can(cidrnetmask("${var.operator_ipv4}/32")) && var.operator_ipv4 != "0.0.0.0"
    error_message = "只接受一个 IPv4 地址。"
  }
}

variable "ssh_public_key" {
  type        = string
  description = "管理员的 OpenSSH 公钥，粘贴 .pub 文件中的一行即可"
  validation {
    condition     = can(regex("^(ssh-ed25519|ssh-rsa) [A-Za-z0-9+/]{48,}={0,2}( [^\\r\\n]*)?$", trimspace(var.ssh_public_key)))
    error_message = "请输入 OpenSSH 公钥。不要提供私钥或密码。"
  }
}

variable "availability_domain_number" {
  type        = number
  description = "可用域序号，遇到容量不足时可改为同一主区域内的其他可用域"
  default     = 1
  validation {
    condition     = contains([1, 2, 3], var.availability_domain_number)
    error_message = "可用域序号为 1、2 或 3。"
  }
}

provider "oci" {
  region = var.region
}

locals {
  prefix = "desktop-pet"
  shape  = "VM.Standard.A1.Flex"
}

data "oci_identity_availability_domains" "zones" {
  compartment_id = var.compartment_ocid
}

data "oci_core_images" "ubuntu" {
  compartment_id   = var.compartment_ocid
  operating_system = "Canonical Ubuntu"
  shape            = local.shape
  sort_by          = "TIMECREATED"
  sort_order       = "DESC"
  filter {
    name   = "display_name"
    values = ["^Canonical-Ubuntu-24[.]04-Minimal-aarch64-.*$"]
    regex  = true
  }
}

resource "oci_core_vcn" "pet" {
  compartment_id = var.compartment_ocid
  display_name   = local.prefix
  cidr_blocks    = ["10.72.0.0/24"]
}

resource "oci_core_internet_gateway" "internet" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.pet.id
  display_name   = local.prefix
  enabled        = true
}

resource "oci_core_route_table" "outbound" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.pet.id
  display_name   = local.prefix
  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.internet.id
  }
}

resource "oci_core_security_list" "management" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.pet.id
  display_name   = "${local.prefix}-ssh"
  ingress_security_rules {
    protocol = "6"
    source   = "${var.operator_ipv4}/32"
    tcp_options {
      min = 22
      max = 22
    }
  }
  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }
}

resource "oci_core_subnet" "pet" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.pet.id
  display_name      = local.prefix
  cidr_block        = "10.72.0.0/26"
  route_table_id    = oci_core_route_table.outbound.id
  security_list_ids = [oci_core_security_list.management.id]
}

resource "oci_core_instance" "assistant" {
  compartment_id      = var.compartment_ocid
  availability_domain = data.oci_identity_availability_domains.zones.availability_domains[var.availability_domain_number - 1].name
  display_name        = local.prefix
  shape               = local.shape
  shape_config {
    ocpus         = 2
    memory_in_gbs = 12
  }
  create_vnic_details {
    assign_public_ip = true
    subnet_id        = oci_core_subnet.pet.id
  }
  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = 50
  }
  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }
  metadata = {
    ssh_authorized_keys = join(" ", slice(split(" ", trimspace(var.ssh_public_key)), 0, 2))
    user_data           = filebase64("${path.module}/ubuntu.yaml")
  }

  # Publishing a new Ubuntu image must not recycle an existing pet's disk.
  lifecycle {
    ignore_changes = [source_details[0].source_id]
  }
}

output "ssh_host" {
  value       = "ubuntu@${oci_core_instance.assistant.public_ip}"
  description = "核对主机指纹后，从已授权的网络连接"
  sensitive   = true
}
