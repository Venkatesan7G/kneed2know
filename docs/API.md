# API

The root `Dockerfile` serves the gateway on port 8000. The hidden tests talk to it only as described here.
The app has no internet access when it runs: bake any model into the image. It creates its own database
schema and OpenFGA store and model on startup.

## Embedding model
`fastembed` with `BAAI/bge-small-en-v1.5` (384 dimensions). The `Dockerfile` downloads it at build time
into `FASTEMBED_CACHE_PATH`.

## Ranker
The ranker puts found texts in order of fit. Built in: `Xenova/ms-marco-MiniLM-L-6-v2` (8-bit), on the CPU. `RANKER_URL` swaps in another
one behind a `/v1/rerank` address, and `RANKER_SCALE` (`"times,plus"`) puts its scores on the built-in scale. The address must be in the
own network, because the ranker reads texts of every label. If it is not, or if the ranker fails, the built-in one is used.
`deploy/compose.gpu.yml` runs a GTE-ModernBERT reranker this way.

## Environment
Required: `DATABASE_URL` (PostgreSQL with pgvector), `OPENFGA_URL`, `TOKEN_SECRET`, `ADMIN_TOKEN`. Optional:

- `LOCAL_MODEL_URL`, `LOCAL_MODEL`, `EXTERNAL_MODEL_URL`, `EXTERNAL_MODEL`, `EXTERNAL_API_KEY`: see [Answers](#answers).
- `OIDC_ISSUER`, `OIDC_JWKS_URL`, `WEB_CLIENT`: see [People and agents](#people-and-agents).
- `KC_URL`, `KC_ADMIN_SECRET`: Keycloak's admin API, for the user list and `POST /admin/sync`.
- `SEARXNG_URL`: web search.
- `RANKER_URL`, `RANKER_SCALE`: see [Ranker](#ranker).
- `EMAIL_SEND`, `SMTP_URL`, `EMAIL_FROM`: see [Email](#email).
- `AUDIT_ANCHOR`: a file outside the database that gets each audit hash. The check fails if one of them is gone from the log.

## Tokens
`Authorization: Bearer <JWT>`, HS256 with `TOKEN_SECRET`. Required claims: `sub` (person), `act.sub`
(agent, RFC 8693), `aud` = `need2know`, `exp`. Anything else is 401.
Keycloak tokens are accepted too, see [People and agents](#people-and-agents).

## Endpoints
Every `/v1` response body has a unique `request_id`, also a refusal: `{request_id, error, detail?}`. A body over 1 MB, or one without
`Content-Length`, is 413 before anything else is looked at. `/admin` requires `Authorization: Bearer <ADMIN_TOKEN>`,
else 401.

| Call | Body | Success |
| --- | --- | --- |
| `GET /health` | | 200 once requests can be served. Must become 200 even if OpenFGA is unreachable. |
| `POST /admin/chunks` | `chunk_id, doc_id, container_id, text, source_type, created_at`, optional `label` | 201. No label means `restricted`. |
| `POST /admin/grants` | `person, container_id`, optional `expires_at` (ISO 8601 with zone) | 201. No access after `expires_at`. A second grant for the same person and container replaces the first, with its end time. |
| `POST /admin/grants/revoke` | `person, container_id` | 200, also if there was no grant |
| `POST /admin/sync` | | 200 `{users}`: gives every Keycloak user what their roles allow |
| `POST /v1/search` | `query`, optional `limit` (default 10) | 200 `{request_id, chunks: [{chunk_id, doc_id, container_id, label, text}]}` |
| `GET /v1/chunks/{chunk_id}` (URL-encoded) | | 200 `{request_id, chunk: {…same fields}}` |
| `GET /admin/audit/verify` | | 200 `{ok}`, true or false: is the hash chain intact? |

- Container IDs are free text such as `slack:#deal-orion`.
- Search covers only the person's containers. A chunk containing an exact query word must be findable.
- A hidden chunk and a missing chunk give the same 404: `{request_id, error: "not_found"}`.
- If the permission service cannot be reached, `/v1` calls return 503 and no data.

## Answers
`POST /v1/answer`, body:

| Field | Meaning |
| --- | --- |
| `question` | Required, up to 4,000 characters. |
| `limit` | How many texts the model may get, 1 to 20. For each question in the message, default 12 (also at most 16,000 characters). |
| `web` | `true` also searches the web. Default `false`. |
| `history` | Up to 10 earlier questions, `{question, web?, answer?}`, so that a follow-up makes sense. Earlier answers are only shown to the local model. |
| `names_ok` | Names the person agreed to send to web search. |

200 `{request_id, answer, label, model, sources: [{chunk_id, doc_id, name}], understood, ai_generated}`. `understood` is the question
as the gateway took it. `sources` lists the texts of the documents the answer stands on.
A message may ask several things: up to 5 are answered at a time, and `model` can name more than one, joined with ` + `. `ai_generated` is true if a model wrote the text; an answer about the chat itself or only a currency conversion
has no such field. Depending on the case there is also:

- `web_sources` (`[{url, title}]`) and `web_models`: with `web`.
- `suggestions`: clearer ways to ask, if nothing was found or the web search was unclear.
- `confirm` (`{names, searches}`): a search has a name in it, or is about the company itself, and waits for a yes. In the second case `names` holds the exact searches. Ask again with the names in `names_ok`.

**How the texts are found.** For each question: 30 texts by words and meaning inside the person's containers, ranked; the 2 best
documents are opened, and documents behind earlier answers; the best texts go to the model. If the model finds nothing, there is one second
search with other words. With `web` the documents are searched in the same way, and only what they leave open is looked up on the web.

**No answer.** If a second short model call finds that the reply answers nothing, or an unusual name in the question is in none of the texts it was given, its words are
dropped and a fixed sentence is sent. The sentence depends on who asks and whether `web` is on, not on what exists. For an employee without
`web` it is `I found nothing about this in the documents you may read.`, with a longer form after repeated refusals.

`label` is the strictest of the texts used, without `web` of every text a model was given: `public` < `internal` < anything else. `public` and `internal` go to
`EXTERNAL_MODEL_URL` / `EXTERNAL_MODEL` / `EXTERNAL_API_KEY` if set; everything else only to
`LOCAL_MODEL_URL` / `LOCAL_MODEL`. Both speak OpenAI chat completions. No usable model: 503. If nothing readable
fits, no model writes an answer; the local model may still have been used to understand the question. The audit row's `model_version` is the
model used, and its `action` is `answer:` and the sha256 of `[question, answer]` as JSON.

`POST /v1/suggest` with the same body -> 200 `{request_id, suggestions: [text]}`: clearer ways to ask, made by the
local model without reading a document.

## Audit table
Each successful `/v1` call adds one row to `audit_log` (not `whoami` and `GET /v1/actions…`, which return no document text; an email adds one per step): `request_id text, person text, agent text,
chunk_ids jsonb` (array of the returned IDs), `model_version text` (the embedding model for a search),
`prev_hash text, hash text`. The hash covers every other column except
`n`, the number that gives the order. Further columns: `label`, `created_at`, `refused` (why, if it was refused) and `action`.

## People and agents
Every token names a person and the agent acting for them. **Only a sign-in through the web page is the person
themself:** an RS256 token from `OIDC_ISSUER` (keys at `OIDC_JWKS_URL`, `aud` = `need2know`, person in
`preferred_username`, client in `azp`) whose `azp` is `WEB_CLIENT` (default `need2know-web`) and that has no `act` claim (with one, the agent is called `azp:act.sub`). Everything else is an
agent: other `azp` values, and every HS256 token. An HS256 token whose `act.sub` is `WEB_CLIENT` is 401.

- Everything below `/ui/` except `/ui/config` and `/ui/static/` is for the person: an agent gets 403, whatever the person's roles and whether the page exists or not.
- The gateway remembers, per person and agent, every container whose text it returned to that agent or used for
  an answer to it, and the label. This never expires. If it cannot be stored, nothing is returned. Text labelled
  `public` does not count: everybody may see it.
- `POST /v1/answer` with `"web": true` from an agent that has read anything non-public: 403
  `{request_id, error: "not_allowed"}`. The internet is a recipient that may see nothing. `names_ok` (a list of names) is ignored
  from agents: only a person can agree to send a name.
- If an agent has read text that is neither `public` nor `internal`, its later questions are answered by the
  local model only, whatever the label of the new sources, because the question may repeat that text. `label` still
  describes the sources.

## Email
The only action. An agent proposes, a person approves. Bodies with unknown fields are 422.

| Call | Who | Body | Success |
| --- | --- | --- | --- |
| `POST /v1/actions/email` | agent or person | `to` (1 to 10 addresses), `subject` (1 to 200), `body` (1 to 10,000) | 201 `{request_id, action_id, status}` |
| `GET /v1/actions/{action_id}` | the same person and agent, or the person | | 200 `{request_id, action_id, status}` |
| `GET /v1/actions` | the person | | 200 `{request_id, actions: [{action_id, agent, to, subject, body, status, created_at}]}`, their own, newest first |
| `POST /v1/actions/{action_id}/decision` | the person | `approve` (true or false) | 200 `{request_id, action_id, status}` |
| `POST /admin/addresses` | admin | `address`, optional `person`, optional `preapproved` (default false) | 201, replaces the earlier entry |
| `POST /admin/addresses/remove` | admin | `address` | 200, also if it was not there |
| `GET /admin/inbox` | admin | | 200 `{messages: [{action_id, to, subject, body}]}`: the local test inbox, newest first |

`status`: `pending`, `rejected`, `blocked`, `sending`, `sent`, `failed`.

- **Recipient check.** This holds for a person's own proposal too, with what they read on the web page. Every recipient must be able to read, right now, every container the agent has read for this
  person (see above), not only what the message mentions. `person` in `/admin/addresses` says whose rights an address
  has. An address with no person has no rights, so it can only receive mail from an agent that has read nothing
  non-public. If one recipient fails, the whole proposal is 403 `{request_id, error: "not_allowed"}` without saying
  which one or why. What the agent has read is
  noted with the proposal, and the check runs again on that before sending, with the rights of that moment: if it fails then, the
  status becomes `blocked`. What the agent reads later cannot be in the message.
- **Approval.** An agent calling `decision` or the list gets 403, for its own proposals too. Another person's
  action and an unknown one are the same 404 `not_found`. A decision on something not `pending` is 409. Two
  approvals at once send one message.
- **Pre-approved.** If every recipient is `preapproved`, no click is needed and the message is sent at once. The
  recipient check and the log are never skipped.
- **Text.** Addresses are plain ASCII `name@domain`, compared in lower case. Control characters and
  invisible ones are 422 (fine: line breaks and tabs in `body`, and joiners inside emoji; U+200C, which Persian uses, is refused too). Mail is plain text. If an agent proposed it, the gateway puts a line at the top saying that an AI
  agent wrote it, for whom, and through which agent, and real mail has the header `X-AI-Generated: true`. The inbox and the approval list show the text as it is sent.
- **Limit.** 20 proposals may wait per person, then 429 `too_many_waiting`. 20 pre-approved mails per person and
  hour, then 429 `too_many_sent`.
- **Sending.** By default nothing leaves: messages go to the test inbox. With `EMAIL_SEND=smtp` they go to
  `SMTP_URL` (`smtp://` or `smtps://user:password@host:port`; `smtp://host:port?starttls=0` for a server without
  TLS) from `EMAIL_FROM`. A message is never sent a second time: after a failure or a crash it stays `failed` or `sending`.
  `decision` answers 200 with `failed` then. Several gateways may share one database.
- **Log.** Proposal, refusal, decision and sending are rows in `audit_log`, in the new column `action`
  (`email:proposed`, `email:refused`, `email:approved`, `email:rejected`, `email:preapproved`, `email:blocked`,
  `email:sending`, `email:sent`, `email:failed`, followed by `:<action_id>` and, except for refusals, `:<sha256>` of `[to, subject, body]` as JSON, with the text as it is sent). The hash
  covers it. The row `email:sending` is written before anything is sent. If the log cannot be written, nothing is sent (503).
  Changes to `/admin/addresses` are logged as `address:…`, other changes with the admin token as `admin:…`. `GET /v1/whoami` and `GET /v1/actions…` return no document text and are not logged.
- If the permission service cannot be reached: 503, and nothing is stored or sent.

## MCP server
`mcp/`, TypeScript, MCP 2026-07-28 over streamable HTTP at `POST /mcp`, port 8700, `GATEWAY_URL`. A thin layer: it holds no secret
and decides nothing. It sends the caller's own token to the gateway, which checks it on every call, so going
around the MCP server gains nothing. `GET /v1/whoami` -> 200 `{request_id, person, agent, is_person}` lets it check a token first: no or a bad
token is 401 with `WWW-Authenticate: Bearer resource_metadata="…"`, for every MCP method. A token of the web page (`is_person`) is 403
`agent_token_required`: an agent must not work as the person. `GET /.well-known/oauth-protected-resource`
names the resource and `OIDC_ISSUER`. Requests with an `Origin` header not in `ALLOWED_ORIGINS` are 403.

| Tool | Input | Gateway call |
| --- | --- | --- |
| `search_documents` | `query`, `limit?` | `POST /v1/search` |
| `read_text` | `chunk_id` | `GET /v1/chunks/{chunk_id}` |
| `ask` | `question`, `web?` | `POST /v1/answer` |
| `propose_email` | `to`, `subject`, `body` | `POST /v1/actions/email` |
| `email_status` | `action_id` | `GET /v1/actions/{action_id}` |

There is no tool to approve. Gateway errors become tool errors with the same words for hidden and missing. Text from
documents is returned marked as data, not instructions; that mark helps a model, it is not a protection.
