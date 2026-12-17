output "mcp_url" {
  description = "Paste this as the connector URL in Claude."
  value       = "${aws_api_gateway_stage.prod.invoke_url}/mcp"
}

output "ssm_parameters" {
  value = {
    bot_token   = aws_ssm_parameter.bot_token.name
    auth_secret = aws_ssm_parameter.auth_secret.name
  }
}
