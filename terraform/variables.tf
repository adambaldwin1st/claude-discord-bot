variable "region" {
  type    = string
  default = "us-east-2"
}

variable "name" {
  type    = string
  default = "discord-notes-mcp"
}

variable "allowed_cidrs" {
  type        = list(string)
  description = "Source ranges allowed to reach the API. Claude's outbound MCP range; verify at https://platform.claude.com/docs/en/api/ip-addresses"
  default     = ["160.79.104.0/21"]
}

variable "log_retention_days" {
  type    = number
  default = 14
}
