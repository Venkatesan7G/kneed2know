# need2know MCP server and SDK

Lets an AI agent use the need2know gateway through MCP. It is a thin layer: it passes the caller's own token on, and
the gateway decides everything. It holds no secret and never logs tokens or document text.

Tools: `search_documents`, `read_text`, `ask`, `propose_email`, `email_status`. There is no tool to approve an email:
a person does that on the web page.

## Run

`deploy/start.sh` in the main project already starts it at `http://localhost:8700/mcp`. On its own:

```sh
docker build -t need2know-mcp .
docker run --rm -p 127.0.0.1:8700:8700 -e GATEWAY_URL=http://gateway:8000 \
  -e OIDC_ISSUER=http://localhost:8081/realms/need2know need2know-mcp
```

| Variable | Meaning |
| --- | --- |
| `GATEWAY_URL` | Address of the gateway. Required. |
| `OIDC_ISSUER` | Sign-in server named in the metadata. Required. |
| `MCP_URL` | Address clients use for this server. Default `http://localhost:8700/mcp`. |
| `ALLOWED_ORIGINS` | Browser origins that may call it, separated by commas. Default: none. |

Use HTTPS in front of it for anything but this machine: the token travels in a header.
`GET /health` says that this process is up, not that the gateway is. If the gateway cannot check a token, `/mcp` is 503.

## Connect an MCP client

Claude Code, with a token for the person and agent:

```sh
claude mcp add --transport http need2know http://localhost:8700/mcp --header "Authorization: Bearer $TOKEN"
```

A token from the web page is refused (403 `agent_token_required`): it counts as the person, not an agent.

Any other client: streamable HTTP, the same URL and header. The server speaks MCP 2026-07-28 and, without sessions,
the 2025 versions.

## Use the SDK without MCP

After `npm run build`:

```ts
import { GatewayClient, GatewayError } from "need2know-mcp";

const gateway = new GatewayClient("http://localhost:8000", token);
try {
  const { chunks } = await gateway.search("orion", 5);
} catch (error) {
  if (error instanceof GatewayError) console.error(error.status, error.code); // 404 "not_found"; status 0: no answer
}
```

After a `timeout` or `unreachable` from `proposeEmail`, the proposal may exist. Look before you try again.

## Develop

Node 24.2 or newer: `npm ci`, then `npm run check` (types and tests).
