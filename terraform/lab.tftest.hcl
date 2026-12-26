mock_provider "aws" {}
variables {
  enable_ssh_tunnel = false
  region            = "eu-north-1"
  account_id        = "000000000000"
  aws_profile       = null
  ami_id            = "ami-00000000000000000"
  key_name          = "simulation"
  sizes             = { master = "t3.small", worker = "t3.small" }
}
run "tunnel_only" {
  command = plan
  variables {
    enable_ssh_tunnel = true
    ssh_sources       = []
    public_access     = false
  }
  assert {
    condition = (
      length(aws_ec2_instance_connect_endpoint.ansible) == 1 &&
      !one(aws_ec2_instance_connect_endpoint.ansible).preserve_client_ip &&
      one(aws_vpc_security_group_egress_rule.tunnel_ssh).from_port == 22 &&
      one(aws_vpc_security_group_egress_rule.tunnel_ssh).to_port == 22 &&
      one(aws_vpc_security_group_egress_rule.tunnel_ssh).ip_protocol == "tcp"
    )
    error_message = "Le tunnel doit utiliser le port SSH sans transmettre l’adresse publique du client."
  }
}
run "ssh_nodes" {
  command = plan
  assert {
    condition     = alltrue([for n in aws_instance.node : n.key_name == var.key_name]) && (var.ssh_public_key_path == null ? length(aws_key_pair.ansible) == 0 : one(aws_key_pair.ansible).public_key == trimspace(file(var.ssh_public_key_path)))
    error_message = "Vérifier la clé publique et son association aux deux nœuds."
  }
}
run "small_standard" {
  command = plan
  assert {
    condition     = alltrue([for role in ["master", "worker"] : aws_instance.node[role].instance_type == "t3.small" && one(aws_instance.node[role].credit_specification).cpu_credits == "standard"])
    error_message = "Les deux nœuds doivent être en t3.small avec crédits CPU standard."
  }
}
run "reject_private_key_path" {
  command = plan
  variables { ssh_public_key_path = "cle.pem" }
  expect_failures = [var.ssh_public_key_path]
}
run "private_nodes" {
  command = plan
  variables {
    public_access = false
    ssh_sources   = []
  }
  assert {
    condition     = length(aws_instance.node) == 2 && length(aws_internet_gateway.igw) == 0 && alltrue([for n in aws_instance.node : !n.associate_public_ip_address])
    error_message = "Deux instances privées attendues."
  }
}
run "single_ssh_source" {
  command = plan
  variables {
    public_access = true
    ssh_sources   = ["192.0.2.25/32"]
    vxlan         = false
  }
  assert {
    condition = (
      length(aws_internet_gateway.igw) == 1 &&
      alltrue([for n in aws_instance.node : n.associate_public_ip_address]) &&
      length([for r in aws_security_group.nodes.ingress : r if r.from_port == 22]) == 1 &&
      alltrue([for r in aws_security_group.nodes.ingress :
        r.from_port == 22 ? (r.protocol == "tcp" && r.to_port == 22 && one(r.cidr_blocks) == "192.0.2.25/32" && !r.self) : r.self
      ])
    )
    error_message = "SSH doit être limité à une seule IPv4 /32 et les autres entrées au groupe."
  }
}
run "reject_world" {
  command = plan
  variables { ssh_sources = ["0.0.0.0/0"] }
  expect_failures = [var.ssh_sources]
}
run "public_nodes" {
  command = plan
  variables {
    public_access = true
    ssh_sources   = ["192.0.2.1/32"]
    vxlan         = true
  }
  assert {
    condition     = length(aws_internet_gateway.igw) == 1 && length(aws_security_group.nodes.ingress) == 4
    error_message = "Vérifier la passerelle et les quatre règles."
  }
  assert {
    condition     = length([for r in aws_security_group.nodes.ingress : r if r.protocol == "udp" && r.from_port == 8472 && r.to_port == 8472 && r.self == true && try(length(r.cidr_blocks), 0) == 0 && try(length(r.ipv6_cidr_blocks), 0) == 0]) == 1
    error_message = "VXLAN doit être limité au groupe des nœuds."
  }
}
