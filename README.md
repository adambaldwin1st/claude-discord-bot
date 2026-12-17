# Discord Notes MCP

A small remote MCP server that lets Claude (claude.ai, desktop, mobile, voice) read and post in a personal Discord notes/lists server through a Discord **bot**.

- **Runtime:** one Python 3.13 AWS Lambda (stdlib + the runtime's boto3, nothing to package), stateless streamable HTTP, JSON responses only.
- **Front door:** API Gateway REST API with a resource policy that only allows Claude's outbound range (`160.79.104.0/21`). Port 443 only.
- **Auth:** static secret, sent as `Authorization: Bearer <secret>` or `x-api-key: <secret>`. Anything else gets 401. The secret is never accepted in the URL or query string.
- **Secrets:** SSM Parameter Store SecureStrings, read by the Lambda at runtime and cached for 5 minutes.
- **IaC:** Terraform in `terraform/`, with remote state in S3 (native locking, no DynamoDB).

## Ownership convention

A bot can only edit and delete **its own** messages. So the bot owns notes: anything you want Claude to be able to edit should be posted (or re-posted) by the bot. Your own messages are raw input that Claude can read, reply to and pin, but not edit. `read_messages` marks each message with `is_bot_message`.

## Tools

`list_channels`, `read_messages`, `post_message`, `edit_message` (bot's own only), `delete_message` (bot's own only), `pin_message`, `unpin_message`.

The own-message check is enforced in the server, not just by Discord.

## Setup, in order

### 1. Discord app and bot
1. https://discord.com/developers/applications → New Application → **Bot** tab.
2. Enable **Message Content Intent** (Privileged Gateway Intents).
3. **Reset Token** and copy it. You'll need it in step 5.
4. OAuth2 → URL Generator: scope `bot`; permissions *View Channels, Send Messages, Read Message History, Manage Messages* (Manage Messages is needed to pin). Open the URL and invite the bot to your server.
5. Enable Developer Mode in Discord, then right-click channels to copy IDs if you want them. (`list_channels` also returns them.)

### 2. Bootstrap the state bucket (once)
```sh
cd bootstrap
terraform init
terraform apply -var state_bucket_name=<globally-unique-name>
```
Region is `us-east-2`. The bucket has versioning and encryption on and blocks public access.

### 3. Configure the main stack
```sh
cd ../terraform
cp backend.hcl.example backend.hcl      # put your bucket name in it (git-ignored)
terraform init -backend-config=backend.hcl
```

### 4. Apply
```sh
terraform apply
```
This creates the Lambda, IAM role (can read only the two SSM parameters), API Gateway with the IP allowlist, and the two SecureString parameters holding the placeholder `REPLACE_ME`. The `mcp_url` output is your connector URL.

### 5. Put in the real secrets
Terraform ignores changes to the values (`ignore_changes`), so these CLI writes are never overwritten:

| Parameter | Contents |
|---|---|
| `/discord-notes-mcp/bot-token` | Discord bot token |
| `/discord-notes-mcp/auth-secret` | Connector secret (generate below) |

```sh
SECRET=$(openssl rand -hex 32); echo "$SECRET"   # save it for step 6
aws ssm put-parameter --region us-east-2 --name /discord-notes-mcp/auth-secret \
  --type SecureString --overwrite --value "$SECRET"
aws ssm put-parameter --region us-east-2 --name /discord-notes-mcp/bot-token \
  --type SecureString --overwrite --value '<discord bot token>'
```

### 6. Add the connector in Claude
Settings → Connectors → Add custom connector. URL = the `mcp_url` output. Under authentication choose **API key** and paste the auth secret.

- **Verify first that your account's form offers "API key".** If it doesn't, the fallback is OAuth (DCR or CIMD) with something like Cognito in front, which is a much larger change. Nothing here does that yet.
- Claude calls the server from Anthropic's cloud, so it must be publicly reachable (it is, but only from the allowlisted range).
- Editing a custom connector means removing and re-adding it.
- Turn off the write tools when using Research mode with this connector.

### 7. Smoke test
```sh
curl -sS -X POST "$(terraform output -raw mcp_url)" \
  -H "Authorization: Bearer $SECRET" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```
From your own machine this returns 403 `Forbidden` because your IP is outside the allowlist. To test locally, temporarily add your IP: `terraform apply -var 'allowed_cidrs=["160.79.104.0/21","<your.ip>/32"]'`, then apply again without it. Or invoke the Lambda directly with `aws lambda invoke`.

## Rotating secrets

Paste a new value into the same parameter with `put-parameter --overwrite` (step 5). The Lambda picks it up within 5 minutes (cache TTL). No redeploy needed.

- **Auth secret:** after rotating, remove and re-add the connector in Claude with the new secret.
- **Discord token reset:** Developer Portal → Bot → **Reset Token**, then put the new token into `/discord-notes-mcp/bot-token`. The old token dies immediately, so the server returns Discord 401 errors until the new one is stored (and cached values expire).

## Checking the Claude IP range
Claude's outbound range is documented at https://platform.claude.com/docs/en/api/ip-addresses. If it changes, update `allowed_cidrs` in `terraform/variables.tf` and apply.

## Development
```sh
python3 -m unittest discover -s tests
terraform -chdir=terraform validate
```

## Not included
- CI. Deploys are `terraform apply` from your machine. If you deploy often, add GitHub Actions with an OIDC role.
- A one-time migration pass that re-posts old notes as the bot. Not yet built.
