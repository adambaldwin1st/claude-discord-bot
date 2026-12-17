terraform {
  required_version = ">= 1.10" # use_lockfile (native S3 locking)
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
  }

  # Partial config: pass bucket via `terraform init -backend-config=backend.hcl`.
  backend "s3" {
    key          = "discord-notes-mcp/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "discord-notes-mcp" }
  }
}
