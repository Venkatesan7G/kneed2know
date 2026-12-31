import { createServer, type Server } from "node:http";
import { toNodeHandler } from "@modelcontextprotocol/node";
import { createMcpHandler } from "@modelcontextprotocol/server";
import { GatewayClient, GatewayError } from "./client.ts";
import { buildServer } from "./server.ts";

const METADATA_PATH = "/.well-known/oauth-protected-resource";
const MAX_BODY_BYTES = 256 * 1024; // the longest allowed email still fits when every character is escaped

export type Config = { gatewayUrl: string; issuer: string; publicUrl: string; allowedOrigins: string[] };

export function createApp({ gatewayUrl, issuer, publicUrl, allowedOrigins }: Config): Server {
  const mcp = createMcpHandler(({ authInfo }) => buildServer(new GatewayClient(gatewayUrl, authInfo!.token)), {
    maxRequestBodySize: MAX_BODY_BYTES,
  });
  const unauthorized = () =>
    Response.json(
      { error: "invalid_token" },
      {
        status: 401,
        headers: { "www-authenticate": `Bearer resource_metadata="${new URL(METADATA_PATH, publicUrl)}"` },
      },
    );

  async function handle(request: Request): Promise<Response> {
    const origin = request.headers.get("origin");
    if (origin !== null && !allowedOrigins.includes(origin)) {
      return Response.json({ error: "origin_not_allowed" }, { status: 403 });
    }

    const route = `${request.method} ${new URL(request.url).pathname}`;
    if (route === "GET /health") return Response.json({ ok: true });
    if (route === `GET ${METADATA_PATH}`) {
      return Response.json({ resource: publicUrl, authorization_servers: [issuer] });
    }
    if (route !== "POST /mcp") return Response.json({ error: "not_found" }, { status: 404 });

    const token = /^Bearer ([\w.~+/-]+=*)$/i.exec(request.headers.get("authorization") ?? "")?.[1];
    if (!token) return unauthorized();
    try {
      const { agent, is_person } = await new GatewayClient(gatewayUrl, token, { timeoutMs: 10_000 }).whoami();
      // A web page token counts as the person, who may approve emails. An agent must never work with one.
      if (is_person !== false) return Response.json({ error: "agent_token_required" }, { status: 403 });
      return await mcp.fetch(request, { authInfo: { token, clientId: agent, scopes: [] } });
    } catch (error) {
      if (!(error instanceof GatewayError)) throw error;
      if (error.status === 401) return unauthorized();
      console.error(`token check failed: ${error.status} ${error.code}`);
      return Response.json({ error: "unavailable" }, { status: 503 });
    }
  }

  return createServer(toNodeHandler({ fetch: handle }, { maxRequestBodySize: MAX_BODY_BYTES }));
}

if (import.meta.main) {
  const { GATEWAY_URL, OIDC_ISSUER, MCP_URL = "http://localhost:8700/mcp", ALLOWED_ORIGINS = "" } = process.env;
  if (!GATEWAY_URL || !OIDC_ISSUER) throw new Error("GATEWAY_URL and OIDC_ISSUER are required");
  const app = createApp({
    gatewayUrl: GATEWAY_URL,
    issuer: OIDC_ISSUER,
    publicUrl: MCP_URL,
    allowedOrigins: ALLOWED_ORIGINS.split(",").map((origin) => origin.trim()).filter(Boolean),
  });
  app.listen(8700, () => console.log("listening on 8700"));
  process.on("SIGTERM", () => app.close()); // as process 1 in a container, node ignores SIGTERM otherwise
}
