variable "region" { type = string }
variable "ami_id" {
  type = string
  validation {
    condition     = can(regex("^ami-[0-9a-f]{17}$", var.ami_id))
    error_message = "Indiquer une AMI régionale valide."
  }
}
variable "key_name" {
  type = string
  validation {
    condition     = length(trimspace(var.key_name)) > 0 && !startswith(var.key_name, "REMPLACER")
    error_message = "Indiquer le nom de la paire SSH du groupe."
  }
}
variable "ssh_public_key_path" {
  description = "Chemin facultatif vers une clé publique OpenSSH .pub à importer lors du déploiement."
  type        = string
  default     = null
  validation {
    condition     = var.ssh_public_key_path == null ? true : endswith(var.ssh_public_key_path, ".pub")
    error_message = "Seul un fichier public .pub est accepté."
  }
}
resource "aws_key_pair" "ansible" {
  count      = var.ssh_public_key_path == null ? 0 : 1
  key_name   = var.key_name
  public_key = trimspace(file(var.ssh_public_key_path))
  lifecycle {
    precondition {
      condition     = can(regex("^(ssh-ed25519|ssh-rsa) [A-Za-z0-9+/=]+( [^\\r\\n]*)?$", trimspace(file(var.ssh_public_key_path))))
      error_message = "Fournir uniquement la clé publique OpenSSH au format RSA ou Ed25519."
    }
  }
}
variable "project" { default = "devops-loubna" }
variable "root_volume_gib" {
  type    = number
  default = 8
  validation {
    condition     = var.root_volume_gib >= 8 && floor(var.root_volume_gib) == var.root_volume_gib
    error_message = "Ubuntu nécessite au moins 8 Gio par nœud."
  }
}
variable "sizes" {
  type = object({ master = string, worker = string })
}
variable "vpc_cidr" {
  default = "10.42.0.0/16"
  validation {
    condition     = can(cidrnetmask(var.vpc_cidr)) && try(tonumber(split("/", var.vpc_cidr)[1]) == 16, false)
    error_message = "Choisir un réseau IPv4 /16."
  }
}
variable "subnet_index" { default = 1 }
variable "public_access" { default = false }
variable "public_football_app" {
  description = "Avec public_access = true, activer cette option pour exposer Football App sur le port TCP 30080 aux clients IPv4."
  type        = bool
  default     = false
}
variable "ssh_sources" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for ip in var.ssh_sources : can(cidrnetmask(ip)) && endswith(ip, "/32")])
    error_message = "Chaque source SSH doit être une IPv4 /32."
  }
}
variable "internal_ports" {
  type    = map(number)
  default = { api = 6443, kubelet = 10250 }
  validation {
    condition     = alltrue([for p in values(var.internal_ports) : p >= 1 && p <= 65535 && floor(p) == p])
    error_message = "Port TCP invalide."
  }
}
variable "vxlan" { default = false }
resource "aws_vpc" "lab" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  tags                 = { Name = var.project }
}
resource "aws_subnet" "nodes" {
  vpc_id     = aws_vpc.lab.id
  cidr_block = cidrsubnet(var.vpc_cidr, 8, var.subnet_index)
}
resource "aws_internet_gateway" "igw" {
  count  = var.public_access ? 1 : 0
  vpc_id = aws_vpc.lab.id
}
resource "aws_route_table" "nodes" {
  vpc_id = aws_vpc.lab.id
  dynamic "route" {
    for_each = aws_internet_gateway.igw
    content {
      cidr_block = "0.0.0.0/0"
      gateway_id = route.value.id
    }
  }
}
resource "aws_route_table_association" "nodes" {
  subnet_id      = aws_subnet.nodes.id
  route_table_id = aws_route_table.nodes.id
}
resource "aws_security_group" "nodes" {
  name_prefix = var.project
  vpc_id      = aws_vpc.lab.id
  dynamic "ingress" {
    for_each = aws_security_group.tunnel
    content {
      protocol        = "tcp"
      from_port       = 22
      to_port         = 22
      security_groups = [ingress.value.id]
    }
  }
  dynamic "ingress" {
    for_each = var.internal_ports
    content {
      protocol  = "tcp"
      from_port = ingress.value
      to_port   = ingress.value
      self      = true
    }
  }
  dynamic "ingress" {
    for_each = var.vxlan ? [8472] : []
    content {
      protocol  = "udp"
      from_port = ingress.value
      to_port   = ingress.value
      self      = true
    }
  }
  dynamic "ingress" {
    for_each = var.public_access && var.public_football_app ? [30080] : []
    content {
      description = "football-app"
      protocol    = "tcp"
      from_port   = ingress.value
      to_port     = ingress.value
      self        = false
      cidr_blocks = ["0.0.0.0/0"]
    }
  }
  dynamic "ingress" {
    for_each = var.ssh_sources
    content {
      protocol    = "tcp"
      from_port   = 22
      to_port     = 22
      self        = false
      cidr_blocks = [ingress.value]
    }
  }
  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_instance" "node" {
  for_each                    = tomap(var.sizes)
  ami                         = var.ami_id
  instance_type               = each.value
  key_name                    = var.ssh_public_key_path == null ? var.key_name : aws_key_pair.ansible[0].key_name
  subnet_id                   = aws_subnet.nodes.id
  associate_public_ip_address = var.public_access
  vpc_security_group_ids      = [aws_security_group.nodes.id]
  metadata_options { http_tokens = "required" }
  credit_specification {
    cpu_credits = "standard"
  }
  root_block_device {
    encrypted             = true
    volume_type           = "gp3"
    volume_size           = var.root_volume_gib
    delete_on_termination = true
  }
  tags = { Name = "${var.project}-${each.key}", Role = each.key }
}
output "nodes" {
  value = { for role, n in aws_instance.node : role => { id = n.id, private_ip = n.private_ip, public_ip = var.public_access ? n.public_ip : null } }
}
output "ansible_inventory" {
  description = "Inventaire INI pour Ansible, à utiliser après vérification de la connectivité SSH."
  value = var.public_access && anytrue([for node in aws_instance.node : node.public_ip == null || node.public_ip == ""]) ? null : join("\n", concat([
    for role, node in aws_instance.node :
    "[${role}]\n${role}-01 ansible_host=${var.public_access ? node.public_ip : node.private_ip} node_private_ip=${node.private_ip}\n"
  ], ["[all:vars]", "ansible_user=ubuntu", ""]))
}
