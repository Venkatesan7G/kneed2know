export type Chunk = { chunk_id: string; doc_id: string; container_id: string; label: string; text: string };
export type SearchResult = { request_id: string; chunks: Chunk[] };
export type ChunkResult = { request_id: string; chunk: Chunk };
export type Answer = {
  request_id: string;
  answer: string;
  label: string;
  model: string;
  sources: { chunk_id: string; doc_id: string }[];
};
export type Email = { to: string[]; subject: string; body: string };
export type EmailResult = {
  request_id: string;
  action_id: string;
  status: "pending" | "rejected" | "blocked" | "sending" | "sent" | "failed";
};
export type Identity = { request_id: string; person: string; agent: string; is_person: boolean };

// The gateway sends no `error` word with these.
const CODES: Record<number, string> = {
  401: "invalid_token",
  409: "conflict",
  422: "invalid_request",
  429: "too_many_requests",
  503: "unavailable",
};

/** `status` is the gateway's HTTP status, or 0 if no usable answer came (`unreachable` or `timeout`). */
export class GatewayError extends Error {
  override readonly name = "GatewayError";
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(`Gateway error: ${code}`);
    this.status = status;
    this.code = code;
  }
}

/** Calls the need2know gateway with one caller's token. The gateway decides what that caller may see. */
export class GatewayClient {
  readonly #url: string;
  readonly #token: string;
  readonly #timeoutMs: number;
  readonly #askTimeoutMs: number;

  constructor(url: string, token: string, { timeoutMs = 30_000, askTimeoutMs = 300_000 } = {}) {
    this.#url = url.replace(/\/+$/, "");
    this.#token = token;
    this.#timeoutMs = timeoutMs;
    this.#askTimeoutMs = askTimeoutMs;
  }

  whoami(): Promise<Identity> {
    return this.#call("GET", "/v1/whoami");
  }

  search(query: string, limit?: number): Promise<SearchResult> {
    return this.#call("POST", "/v1/search", { query, limit });
  }

  async readText(chunkId: string): Promise<ChunkResult> {
    return this.#call("GET", `/v1/chunks/${segment(chunkId)}`);
  }

  ask(question: string, web?: boolean): Promise<Answer> {
    return this.#call("POST", "/v1/answer", { question, web }, this.#askTimeoutMs);
  }

  proposeEmail(email: Email): Promise<EmailResult> {
    return this.#call("POST", "/v1/actions/email", email);
  }

  async emailStatus(actionId: string): Promise<EmailResult> {
    return this.#call("GET", `/v1/actions/${segment(actionId)}`);
  }

  async #call<T>(method: string, path: string, body?: object, timeoutMs = this.#timeoutMs): Promise<T> {
    let response: Response;
    let data: any;
    try {
      response = await fetch(this.#url + path, {
        method,
        headers: { authorization: `Bearer ${this.#token}`, ...(body && { "content-type": "application/json" }) },
        body: body && JSON.stringify(body),
        redirect: "error",
        signal: AbortSignal.timeout(timeoutMs),
      });
      const text = await response.text();
      try {
        data = JSON.parse(text);
      } catch {
        if (response.ok) throw new Error("not JSON");
      }
    } catch (error) {
      // The original error is dropped on purpose: fetch can quote the token in it.
      throw new GatewayError(0, (error as Error).name === "TimeoutError" ? "timeout" : "unreachable");
    }
    if (response.ok) return data;
    const code = typeof data?.error === "string" ? data.error : CODES[response.status];
    throw new GatewayError(response.status, code ?? `http_${response.status}`);
  }
}

function segment(id: string): string {
  // URLs drop "." and ".." even when encoded, so these would reach another endpoint.
  if (["", ".", ".."].includes(id)) throw new GatewayError(404, "not_found");
  return encodeURIComponent(id);
}
