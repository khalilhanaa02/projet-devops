variable "enable_ssh_tunnel" {
  type    = bool
  default = false
}

resource "aws_security_group" "tunnel" {
  count       = var.enable_ssh_tunnel ? 1 : 0
  name_prefix = "${var.project}-tunnel-"
  description = "EC2 Instance Connect - outbound SSH only"
  vpc_id      = aws_vpc.lab.id
  tags        = { Name = "${var.project}-ssh-tunnel" }
}

resource "aws_vpc_security_group_egress_rule" "tunnel_ssh" {
  count                        = var.enable_ssh_tunnel ? 1 : 0
  security_group_id            = aws_security_group.tunnel[0].id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "tcp"
  from_port                    = 22
  to_port                      = 22
}

resource "aws_ec2_instance_connect_endpoint" "ansible" {
  count              = var.enable_ssh_tunnel ? 1 : 0
  subnet_id          = aws_subnet.nodes.id
  security_group_ids = [aws_security_group.tunnel[0].id]
  preserve_client_ip = false
  tags               = { Name = "${var.project}-ansible" }
  depends_on         = [aws_vpc_security_group_egress_rule.tunnel_ssh]
}

output "nouhaila_tunnel_policy" {
  description = "Politique IAM à rattacher uniquement à l’identité AWS de Nouhaila."
  value = var.enable_ssh_tunnel ? jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "ec2-instance-connect:OpenTunnel"
      Resource = aws_ec2_instance_connect_endpoint.ansible[0].arn
      Condition = {
        NumericEquals = { "ec2-instance-connect:remotePort" = 22 }
        IpAddress     = { "ec2-instance-connect:privateIpAddress" = [for n in aws_instance.node : "${n.private_ip}/32"] }
      }
    }]
  }) : null
}

output "ansible_inventory_tunnel" {
  description = "Inventaire Ansible avec AWS CLI v2 et clé SSH personnelle."
  value = var.enable_ssh_tunnel ? join("\n", concat([
    for role, node in aws_instance.node :
    "[${role}]\n${role}-01 ansible_host=${node.private_ip} node_private_ip=${node.private_ip}\n"
    ], [
    "[all:vars]",
    "ansible_user=ubuntu",
    "ansible_ssh_common_args=-o ProxyCommand=\"aws ec2-instance-connect open-tunnel --region ${var.region} --instance-connect-endpoint-id ${aws_ec2_instance_connect_endpoint.ansible[0].id} --instance-connect-endpoint-dns-name ${aws_ec2_instance_connect_endpoint.ansible[0].dns_name} --private-ip-address %h --remote-port 22\"",
    ""
  ])) : null
}
