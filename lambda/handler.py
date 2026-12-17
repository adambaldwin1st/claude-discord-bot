"""Discord Notes MCP: stateless streamable-HTTP MCP server for AWS Lambda.

Stdlib + boto3 (provided by the Lambda runtime) only, so there is nothing to package.
Fronted by an API Gateway REST API (proxy integration) that enforces the IP allowlist;
this handler enforces the static bearer secret.
"""

import base64
import hmac
import json
import os
import time
import urllib.error
import urllib.request

import boto3

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "discord-notes-mcp", "version": "0.1.0"}
DISCORD_API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/discord-notes-mcp, 0.1.0)"
SECRET_TTL_SECONDS = 300

BOT_TOKEN_PARAM = os.environ.get("BOT_TOKEN_PARAM", "/discord-notes-mcp/bot-token")
AUTH_SECRET_PARAM = os.environ.get("AUTH_SECRET_PARAM", "/discord-notes-mcp/auth-secret")

_ssm = None
_secret_cache = {}  # name -> (expires_at, value)
_bot_user_id = None


# ---------------------------------------------------------------- secrets

def get_secret(name):
    global _ssm
    now = time.time()
    hit = _secret_cache.get(name)
    if hit and hit[0] > now:
        return hit[1]
    if _ssm is None:
        _ssm = boto3.client("ssm")
    value = _ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
    _secret_cache[name] = (now + SECRET_TTL_SECONDS, value)
    return value


# ---------------------------------------------------------------- discord

class DiscordError(Exception):
    pass


def discord(method, path, body=None, query=None):
    url = DISCORD_API + path
    if query:
        qs = "&".join(f"{k}={v}" for k, v in query.items() if v is not None)
        if qs:
            url += "?" + qs
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bot {get_secret(BOT_TOKEN_PARAM)}")
    req.add_header("User-Agent", USER_AGENT)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise DiscordError(f"Discord API {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise DiscordError(f"Discord API unreachable: {e.reason}") from None


def bot_user_id():
    global _bot_user_id
    if _bot_user_id is None:
        _bot_user_id = discord("GET", "/users/@me")["id"]
    return _bot_user_id


def require_own_message(channel_id, message_id):
    msg = discord("GET", f"/channels/{channel_id}/messages/{message_id}")
    if msg["author"]["id"] != bot_user_id():
        raise DiscordError(
            "That message was not posted by the bot, so it cannot be changed. "
            "Post a new message (or re-post the content) so the bot owns it."
        )
    return msg


def slim_message(m):
    out = {
        "id": m["id"],
        "author": m["author"].get("global_name") or m["author"]["username"],
        "author_id": m["author"]["id"],
        "is_bot_message": m["author"]["id"] == bot_user_id(),
        "content": m.get("content", ""),
        "timestamp": m["timestamp"],
        "pinned": m.get("pinned", False),
    }
    if m.get("edited_timestamp"):
        out["edited_timestamp"] = m["edited_timestamp"]
    if m.get("attachments"):
        out["attachments"] = [a["url"] for a in m["attachments"]]
    return out


# ---------------------------------------------------------------- tools

def tool_list_channels(args):
    guild_id = args.get("guild_id")
    if not guild_id:
        guilds = discord("GET", "/users/@me/guilds")
        if len(guilds) != 1:
            return {"guilds": [{"id": g["id"], "name": g["name"]} for g in guilds],
                    "note": "Multiple (or no) guilds; pass guild_id to list channels."}
        guild_id = guilds[0]["id"]
    kinds = {0: "text", 2: "voice", 4: "category", 5: "announcement", 13: "stage",
             15: "forum", 16: "media"}
    channels = discord("GET", f"/guilds/{guild_id}/channels")
    return {"guild_id": guild_id, "channels": [
        {"id": c["id"], "name": c["name"], "type": kinds.get(c["type"], str(c["type"])),
         "parent_id": c.get("parent_id"), "topic": c.get("topic")}
        for c in sorted(channels, key=lambda c: (c.get("position", 0), c["name"]))
    ]}


def tool_read_messages(args):
    limit = max(1, min(int(args.get("limit", 25)), 100))
    msgs = discord("GET", f"/channels/{args['channel_id']}/messages",
                   query={"limit": limit, "before": args.get("before"), "after": args.get("after")})
    return {"messages": [slim_message(m) for m in msgs]}  # newest first


def tool_post_message(args):
    body = {"content": args["content"]}
    if args.get("reply_to_message_id"):
        body["message_reference"] = {"message_id": args["reply_to_message_id"]}
    m = discord("POST", f"/channels/{args['channel_id']}/messages", body)
    return {"posted": slim_message(m)}


def tool_edit_message(args):
    require_own_message(args["channel_id"], args["message_id"])
    m = discord("PATCH", f"/channels/{args['channel_id']}/messages/{args['message_id']}",
                {"content": args["content"]})
    return {"edited": slim_message(m)}


def tool_delete_message(args):
    require_own_message(args["channel_id"], args["message_id"])
    discord("DELETE", f"/channels/{args['channel_id']}/messages/{args['message_id']}")
    return {"deleted": args["message_id"]}


def tool_pin_message(args):
    # Pinning needs Pin Messages permission, but works on any message, not just the bot's.
    discord("PUT", f"/channels/{args['channel_id']}/pins/{args['message_id']}")
    return {"pinned": args["message_id"]}


def tool_unpin_message(args):
    discord("DELETE", f"/channels/{args['channel_id']}/pins/{args['message_id']}")
    return {"unpinned": args["message_id"]}


def _schema(props, required):
    return {"type": "object", "properties": props, "required": required}


_CH = {"type": "string", "description": "Discord channel ID"}
_MSG = {"type": "string", "description": "Discord message ID"}

TOOLS = {
    "list_channels": (tool_list_channels, {
        "description": "List channels in the Discord server. Omit guild_id if the bot is in only one server.",
        "inputSchema": _schema({"guild_id": {"type": "string"}}, []),
        "annotations": {"readOnlyHint": True}}),
    "read_messages": (tool_read_messages, {
        "description": "Read recent messages in a channel, newest first. Use `before`/`after` "
                       "(message IDs) to page. Messages with is_bot_message=true can be edited.",
        "inputSchema": _schema({"channel_id": _CH,
                                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                                "before": _MSG, "after": _MSG}, ["channel_id"]),
        "annotations": {"readOnlyHint": True}}),
    "post_message": (tool_post_message, {
        "description": "Post a new message as the bot. The bot owns what it posts and can edit it later.",
        "inputSchema": _schema({"channel_id": _CH,
                                "content": {"type": "string", "maxLength": 2000},
                                "reply_to_message_id": _MSG}, ["channel_id", "content"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False}}),
    "edit_message": (tool_edit_message, {
        "description": "Replace the content of a message the bot previously posted. "
                       "Fails for messages authored by anyone else.",
        "inputSchema": _schema({"channel_id": _CH, "message_id": _MSG,
                                "content": {"type": "string", "maxLength": 2000}},
                               ["channel_id", "message_id", "content"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True}}),
    "delete_message": (tool_delete_message, {
        "description": "Delete a message the bot posted. Fails for messages authored by anyone else.",
        "inputSchema": _schema({"channel_id": _CH, "message_id": _MSG}, ["channel_id", "message_id"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": True}}),
    "pin_message": (tool_pin_message, {
        "description": "Pin a message in its channel.",
        "inputSchema": _schema({"channel_id": _CH, "message_id": _MSG}, ["channel_id", "message_id"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}}),
    "unpin_message": (tool_unpin_message, {
        "description": "Unpin a message in its channel.",
        "inputSchema": _schema({"channel_id": _CH, "message_id": _MSG}, ["channel_id", "message_id"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}}),
}


# ---------------------------------------------------------------- MCP / JSON-RPC

def rpc_result(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def rpc_error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_rpc(msg):
    """Return a response dict, or None for notifications/responses."""
    if not isinstance(msg, dict) or "method" not in msg:
        return None  # client responses / junk: nothing to send
    method, req_id = msg["method"], msg.get("id")
    params = msg.get("params") or {}
    if req_id is None:  # notification
        return None

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return rpc_result(req_id, {"protocolVersion": version,
                                   "capabilities": {"tools": {"listChanged": False}},
                                   "serverInfo": SERVER_INFO})
    if method == "ping":
        return rpc_result(req_id, {})
    if method == "tools/list":
        return rpc_result(req_id, {"tools": [{"name": n, **spec} for n, (_, spec) in TOOLS.items()]})
    if method == "tools/call":
        name = params.get("name")
        if name not in TOOLS:
            return rpc_error(req_id, -32602, f"Unknown tool: {name}")
        fn, spec = TOOLS[name]
        args = params.get("arguments") or {}
        missing = [k for k in spec["inputSchema"]["required"] if k not in args]
        if missing:
            return rpc_error(req_id, -32602, f"Missing required argument(s): {', '.join(missing)}")
        try:
            out = fn(args)
            return rpc_result(req_id, {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]})
        except DiscordError as e:
            return rpc_result(req_id, {"isError": True, "content": [{"type": "text", "text": str(e)}]})
        except (ValueError, TypeError) as e:
            return rpc_result(req_id, {"isError": True, "content": [{"type": "text", "text": f"Bad arguments: {e}"}]})
    return rpc_error(req_id, -32601, f"Method not found: {method}")


# ---------------------------------------------------------------- HTTP

def _resp(status, body=None, extra_headers=None):
    headers = {"Content-Type": "application/json"}
    headers.update(extra_headers or {})
    return {"statusCode": status, "headers": headers,
            "body": json.dumps(body) if body is not None else ""}


def authorized(headers):
    """Accept the secret as `Authorization: Bearer <s>` or `x-api-key: <s>`. Never from the URL."""
    presented = headers.get("x-api-key", "")
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        presented = auth[7:].strip()
    if not presented:
        return False
    return hmac.compare_digest(presented.encode(), get_secret(AUTH_SECRET_PARAM).encode())


def lambda_handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}

    if not authorized(headers):
        return _resp(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})

    method = (event.get("httpMethod") or "").upper()
    if method != "POST":
        # Stateless server: no SSE stream (GET) and no sessions (DELETE).
        return _resp(405, {"error": "method not allowed"}, {"Allow": "POST"})

    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _resp(400, rpc_error(None, -32700, "Parse error"))

    if isinstance(payload, list):
        responses = [r for r in (handle_rpc(m) for m in payload) if r is not None]
        return _resp(200, responses) if responses else _resp(202)
    response = handle_rpc(payload)
    return _resp(200, response) if response is not None else _resp(202)
