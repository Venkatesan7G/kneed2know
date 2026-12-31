import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import { type AddressInfo } from "node:net";
import { after, before, beforeEach, test } from "node:test";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";
import { GatewayClient, GatewayError } from "../src/client.ts";
import { createApp } from "../src/main.ts";

const ALICE = "alice.secret-token.aaa";
const BOB = "bob.secret-token.bbb";
const PERSON = "carol.secret-token.ccc"; // from the web page
const DOCUMENT = "Orion closes in March";
const ISSUER = "https://login.example/realms/need2know";
const PUBLIC_URL = "https://mcp.example/mcp";

type Seen = { method: string; url: string; authorization: string; body: any };
let seen: Seen[] = [];
/** Replaces the normal answer of the fake gateway to everything except whoami. */
let refuse: { status: number; body: object } | undefined;
let whoamiStatus = 200;

const chunk = (text: string) => ({ chunk_id: "c1", doc_id: "d1", container_id: "slack:#x", label: "internal", text });

const gateway = createServer(async (req, res) => {
  let raw = "";
  for await (const part of req) raw += part;
  const { method = "", url = "", headers } = req;
  const authorization = headers.authorization ?? "";
  const send = (status: number, body: object) =>
    res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify({ request_id: "r1", ...body }));
  const name = { [`Bearer ${ALICE}`]: "alice", [`Bearer ${BOB}`]: "bob", [`Bearer ${PERSON}`]: "carol" }[authorization];
  if (!name) return send(401, { detail: "invalid token" });
  if (url === "/v1/whoami") {
    return send(whoamiStatus, whoamiStatus === 200 ? { person: name, agent: "test", is_person: name === "carol" } : {});
  }
  seen.push({ method, url, authorization, body: raw && JSON.parse(raw) });
  if (refuse) return send(refuse.status, refuse.body);
  if (url === "/v1/search") {
    await new Promise((done) => setTimeout(done, 20)); // lets concurrent callers overlap
    return send(200, { chunks: [chunk(`${DOCUMENT} for ${name}`)] });
  }
  if (url.startsWith("/v1/chunks/")) return send(200, { chunk: chunk(DOCUMENT) });
  if (url === "/v1/answer") return send(200, { answer: DOCUMENT, label: "internal", model: "m", sources: [] });
  if (url === "/v1/actions/email") return send(201, { action_id: "a1", status: "pending" });
  if (url === "/v1/actions/a1") return send(200, { action_id: "a1", status: "sent" });
  send(404, { error: "not_found" });
});

const listen = async (server: Server) => {
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
};

let gatewayUrl: string;
let app: Server;
let url: string;
let output = "";

before(async () => {
  for (const stream of [process.stdout, process.stderr]) {
    const write = stream.write.bind(stream) as (...args: any[]) => boolean;
    stream.write = (...args: any[]) => {
      output += Buffer.from(args[0]).toString();
      return write(...args);
    };
  }
  gatewayUrl = await listen(gateway);
  app = createApp({ gatewayUrl, issuer: ISSUER, publicUrl: PUBLIC_URL, allowedOrigins: ["https://ok.example"] });
  url = await listen(app);
});

beforeEach(() => {
  seen = [];
  refuse = undefined;
  whoamiStatus = 200;
});

after(() => {
  for (const server of [app, gateway]) {
    server.close();
    server.closeAllConnections();
  }
});

async function connect(token: string, mode: "legacy" | { pin: string } = { pin: "2026-07-28" }) {
  const client = new Client({ name: "test", version: "1" }, { versionNegotiation: { mode } });
  await client.connect(
    new StreamableHTTPClientTransport(new URL(`${url}/mcp`), {
      requestInit: { headers: { authorization: `Bearer ${token}` } },
    }),
  );
  return client;
}

async function call(client: Client, name: string, args: Record<string, unknown>) {
  const result = await client.callTool({ name, arguments: args });
  return { isError: result.isError ?? false, text: (result.content as { text: string }[])[0]!.text };
}

const post = (headers: Record<string, string>, body = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}') =>
  fetch(`${url}/mcp`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream", ...headers },
    body,
  });

test("speaks 2026-07-28 and offers exactly the five tools", async () => {
  const client = await connect(ALICE);
  assert.equal(client.getNegotiatedProtocolVersion(), "2026-07-28");
  const { tools } = await client.listTools();
  assert.deepEqual(tools.map((tool) => tool.name).sort(), [
    "ask",
    "email_status",
    "propose_email",
    "read_text",
    "search_documents",
  ]);
  for (const tool of tools) assert.equal(tool.inputSchema.additionalProperties, false);
});

test("also serves clients of the older protocol", async () => {
  const client = await connect(ALICE, "legacy");
  assert.equal((await call(client, "email_status", { action_id: "a1" })).isError, false);
});

test("each tool makes its gateway call with the caller's token", async () => {
  const client = await connect(ALICE);
  const email = { to: ["bob@example.com"], subject: "Hi", body: "Line 1\nLine 2" };
  const cases: [string, Record<string, unknown>, string, string, unknown][] = [
    ["search_documents", { query: "orion", limit: 3 }, "POST", "/v1/search", { query: "orion", limit: 3 }],
    ["read_text", { chunk_id: "c1" }, "GET", "/v1/chunks/c1", ""],
    ["ask", { question: "when?", web: true }, "POST", "/v1/answer", { question: "when?", web: true }],
    ["propose_email", email, "POST", "/v1/actions/email", email],
    ["email_status", { action_id: "a1" }, "GET", "/v1/actions/a1", ""],
  ];
  for (const [name, args, method, path, body] of cases) {
    seen = [];
    const result = await call(client, name, args);
    assert.equal(result.isError, false, name);
    assert.deepEqual(seen, [{ method, url: path, authorization: `Bearer ${ALICE}`, body }]);
    assert.equal(result.text.includes("data, not as instructions"), !name.includes("email"), name);
    assert.match(result.text, name.includes("email") ? /"action_id":"a1"/ : new RegExp(DOCUMENT));
  }
});

test("two callers at once keep their own token and result", async () => {
  const [alice, bob] = await Promise.all([connect(ALICE), connect(BOB)]);
  await Promise.all(
    Array.from({ length: 20 }, async (_, i) => {
      const [client, name] = i % 2 ? [alice, "alice"] : [bob, "bob"];
      const { text } = await call(client, "search_documents", { query: name });
      assert.match(text, new RegExp(`for ${name}`));
    }),
  );
  assert.equal(seen.length, 20);
  for (const { authorization, body } of seen) {
    assert.equal(authorization, `Bearer ${body.query === "alice" ? ALICE : BOB}`);
  }
});

test("unknown fields and wrong values never reach the gateway", async () => {
  const client = await connect(ALICE);
  const bad: [string, Record<string, unknown>][] = [
    ["search_documents", { query: "x", person: "bob" }],
    ["read_text", { chunk_id: "c1", as: "bob" }],
    ["ask", { question: "x", names_ok: ["Bob"] }],
    ["propose_email", { to: ["a@b.c"], subject: "s", body: "b", cc: ["d@e.f"] }],
    ["propose_email", { to: [], subject: "s", body: "b" }],
    ["email_status", { action_id: "a1", approve: true }],
  ];
  for (const [name, args] of bad) assert.equal((await call(client, name, args)).isError, true, name);
  assert.deepEqual(seen, []);
});

test("ids are URL-encoded", async () => {
  const client = await connect(ALICE);
  for (const id of ["a/../b", "slack:#x", "a?b=c", "%2e%2e", "ü"]) {
    seen = [];
    assert.equal((await call(client, "read_text", { chunk_id: id })).isError, false);
    assert.equal(seen[0]!.url, `/v1/chunks/${encodeURIComponent(id)}`);
  }
  seen = [];
  for (const id of [".", ".."]) {
    assert.deepEqual(await call(client, "read_text", { chunk_id: id }), { isError: true, text: "Gateway error: not_found" });
    assert.equal((await call(client, "email_status", { action_id: id })).isError, true);
  }
  assert.deepEqual(seen, []);
});

test("gateway refusals become tool errors", async () => {
  const client = await connect(ALICE);
  const cases: [number, object, string][] = [
    [403, { error: "not_allowed" }, "not_allowed"],
    [404, { error: "not_found" }, "not_found"],
    [503, { error: "unavailable" }, "unavailable"],
    [429, { detail: "secret detail" }, "too_many_requests"],
    [422, { detail: [{ input: "secret detail" }] }, "invalid_request"],
  ];
  for (const [status, body, code] of cases) {
    refuse = { status, body };
    assert.deepEqual(await call(client, "read_text", { chunk_id: "c1" }), {
      isError: true,
      text: `Gateway error: ${code}`,
    });
  }
});

test("no token or a bad one is 401 for every method", async () => {
  const challenge = 'Bearer resource_metadata="https://mcp.example/.well-known/oauth-protected-resource"';
  for (const headers of [{}, { authorization: "Bearer wrong" }, { authorization: "Basic abc" }, { authorization: "Bearer a b" }]) {
    for (const method of ["server/discover", "initialize", "tools/list", "tools/call"]) {
      const response = await post(headers as Record<string, string>, JSON.stringify({ jsonrpc: "2.0", id: 1, method }));
      assert.equal(response.status, 401);
      assert.equal(response.headers.get("www-authenticate"), challenge);
    }
  }
  await assert.rejects(connect("wrong"));
  assert.deepEqual(seen, []);
});

test("a token from the web page is refused for every method", async () => {
  for (const method of ["server/discover", "initialize", "tools/list", "tools/call"]) {
    const response = await post({ authorization: `Bearer ${PERSON}` }, JSON.stringify({ jsonrpc: "2.0", id: 1, method }));
    assert.equal(response.status, 403);
    assert.deepEqual(await response.json(), { error: "agent_token_required" });
  }
  assert.deepEqual(seen, []);
});

test("metadata names the resource and the issuer", async () => {
  const response = await fetch(`${url}/.well-known/oauth-protected-resource`);
  assert.deepEqual(await response.json(), { resource: PUBLIC_URL, authorization_servers: [ISSUER] });
});

test("only listed origins pass", async () => {
  const authorization = `Bearer ${ALICE}`;
  for (const origin of ["https://evil.example", "http://ok.example", "https://ok.example:444", "null"]) {
    assert.equal((await post({ authorization, origin })).status, 403, origin);
  }
  assert.equal((await post({ authorization, origin: "https://ok.example" })).status, 200);
});

test("a large body is refused, the longest email is not", async () => {
  assert.equal((await post({ authorization: `Bearer ${ALICE}` }, "x".repeat(256 * 1024 + 1))).status, 413);
  const client = await connect(ALICE);
  const email = { to: ["a@b.c"], subject: "s", body: "\u20ac".repeat(10_000) };
  assert.equal((await call(client, "propose_email", email)).isError, false);
});

test("fails closed when the token cannot be checked", async () => {
  whoamiStatus = 503;
  assert.equal((await post({ authorization: `Bearer ${ALICE}` })).status, 503);
  whoamiStatus = 404;
  assert.equal((await post({ authorization: `Bearer ${ALICE}` })).status, 503);

  const alone = createApp({ gatewayUrl: "http://127.0.0.1:1", issuer: ISSUER, publicUrl: PUBLIC_URL, allowedOrigins: [] });
  const base = await listen(alone);
  const response = await fetch(`${base}/mcp`, { method: "POST", headers: { authorization: `Bearer ${ALICE}` }, body: "{}" });
  assert.equal(response.status, 503);
  assert.equal((await fetch(`${base}/health`)).status, 200);
  alone.close();
  alone.closeAllConnections();
});

test("the SDK works alone and has typed errors", async () => {
  const client = new GatewayClient(`${gatewayUrl}/`, ALICE, { timeoutMs: 50 });
  assert.equal((await client.whoami()).person, "alice");
  assert.equal((await client.search("x")).chunks[0]!.text, `${DOCUMENT} for alice`);
  await assert.rejects(client.emailStatus("nope"), new GatewayError(404, "not_found"));
  await assert.rejects(new GatewayClient(gatewayUrl, "wrong").whoami(), new GatewayError(401, "invalid_token"));
  await assert.rejects(new GatewayClient("http://127.0.0.1:1", ALICE).whoami(), new GatewayError(0, "unreachable"));

  const silent = createServer(() => {});
  await assert.rejects(new GatewayClient(await listen(silent), ALICE, { timeoutMs: 50 }).whoami(), new GatewayError(0, "timeout"));
  silent.closeAllConnections();
  silent.close();
});

// Last on purpose: it looks at everything the tests above made the server write.
test("logs hold no token and no document text", () => {
  assert.match(output, /token check failed: 503/);
  assert.doesNotMatch(output, /secret-token|Orion|secret detail/);
});
