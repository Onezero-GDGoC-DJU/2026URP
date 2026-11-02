output "instance_id" {
  value = aws_instance.app.id
}

output "public_ip" {
  value = aws_eip.app.public_ip
}

output "public_dns" {
  description = "CloudFront 오리진 주소 (EIP의 퍼블릭 DNS)"
  value       = aws_eip.app.public_dns
}

output "role_name" {
  value = aws_iam_role.app.name
}
