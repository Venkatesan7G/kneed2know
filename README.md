<div align="center">

<img src="src/need2know/static/icon.svg" alt="" width="72">

# need2know

**Ask your company's documents anything. Get answers only from what you are allowed to read.**

![Status: prototype](https://img.shields.io/badge/status-prototype-orange)
![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![PostgreSQL 17 with pgvector](https://img.shields.io/badge/PostgreSQL_17-pgvector-4169E1?logo=postgresql&logoColor=white)
![Model runs locally](https://img.shields.io/badge/model-runs_locally-2ea44f)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Test results](#test-results) · [Known limits](#known-limits) · [Design](docs/design.md) · [API](docs/API.md)

</div>

![The same question asked twice. An ordinary employee is refused, a privileged colleague gets the answer, and the picture shows each step through Keycloak, OpenFGA, the gateway, the document shelves, the model and the audit log.](docs/media/demo.gif)

<p align="center"><sub>The running app with an invented company, played 1.25 times faster. <a href="docs/media/demo.mp4">Watch it as a video</a> (mp4, 43 seconds).</sub></p>

## Why need2know?

Two people ask the same question. One of them may see the takeover offer, the other may not. Many company assistants can't tell them apart, because they search with the rights of the system and not of the person asking.

The usual fix is a line in the prompt: "do not reveal this". That is a request, not a control. In our test with 20 questions, **it failed 7 times. The same questions through need2know: 0.**

need2know takes the decision away from the model. Code decides who may read what and where data may go. The model only writes the answer. The [design document](docs/design.md#1-context-and-problem) has the sources behind the problem.

> [!NOTE]
> This is a working prototype, built and tested on one laptop. It is not a finished product, and nobody outside the project has reviewed it yet.

## Highlights

- **Locked text never reaches the answer.** The permission filter is part of the search query, so forbidden text is not fetched first and hidden later. See `SEARCH` in [store.py](src/need2know/store.py).
- **A refusal gives nothing away.** The words are the same whether a locked document exists or not.
- **Restricted text stays at home.** The strictest label among the texts used picks the model. No label counts as restricted.
- **Web search that asks first.** It is off until the person switches it on. Words found only in documents are held back, and names need a yes.
- **AI agents can use it too.** Through an [MCP server](mcp/README.md) or the API, with the rights of the person they work for.
- **An agent proposes an email, a person approves it.** Every recipient must be allowed to read all that the agent has read. By default nothing leaves the machine.
- **Every answer leaves a trace.** Person, agent, sources, model and a fingerprint of question and answer go into a hash-chained log, so a changed or removed row shows up in the check.
- **You can see where the time goes.** Each answer has its own flame graph, so you can see which step was slow.

It also shows its sources, answers several questions in one message, converts currencies in code with the European Central Bank rate, and can give access that ends by itself.

## Quick start

You need Linux or WSL 2, Docker with Compose, Python 3.11 or newer with `venv`, `make`, `openssl`, and an NVIDIA GPU with the NVIDIA Container Toolkit. It was built for 6 GB of GPU memory.

```bash
git clone <address of this repository> need2know
cd need2know
make check             # creates .venv, then runs lint, types and unit tests
bash deploy/start.sh   # builds and starts everything, then stays open and shows the log
```

The first start downloads container images and models, so give it some time. Wait for `READY`, then open `http://localhost:8600`.

On WSL 2, keep that terminal open. WSL switches itself off soon after its last command ends, and the containers stop with it.

| Sign in as | To see the app as |
| --- | --- |
| `admin` | an admin, with every page |
| `lena` | a privileged colleague |
| `sam` or `sara` | someone in sales |
| `eva` | an ordinary employee |

They all use the value of `DEMO_PASSWORD` from `.env`. The script creates that file with random secrets on the first start, and git ignores it.

<details>
<summary><b>Settings, and running without a GPU</b></summary>

<br>

Optional values in `.env`:

- `LOCAL_MODEL`: another Ollama model.
- `EXTERNAL_MODEL_URL`, `EXTERNAL_MODEL`, `EXTERNAL_API_KEY`: a real provider with an OpenAI-compatible API. Public and internal text will then really leave the machine.
- `EMAIL_SEND=smtp`, `SMTP_URL`, `EMAIL_FROM`: really send approved emails. Without them they go to a local test inbox.

**Without a GPU:** remove `-f deploy/compose.gpu.yml` from the `dc` line in `deploy/start.sh`. Ollama then uses the CPU, and answers are much slower. The current setup was not measured this way.

</details>

These steps come from the scripts. They have not been tried on a clean machine yet.

## How it works

```mermaid
flowchart LR
    P([Person or app]) -->|question and token| G[Gateway]
    G -->|1. who is it| K[Keycloak]
    G -->|2. what may they read| F[OpenFGA]
    G -->|3. make the question clear| L[Local model]
    G -->|4. search only there| D[(PostgreSQL and pgvector)]
    G -->|5. restricted text| L
    G -->|5. public or internal text| E[External model, stand-in today]
    G -.->|6. only if switched on| W[SearXNG web search]
    G -->|7. record| A[(Audit log)]
```

1. **Who is asking?** The gateway checks the token that Keycloak issued. A bad token ends here.
2. **What may they read?** OpenFGA returns the groups of documents this person may view right now. If OpenFGA can't be reached, nobody gets an answer.
3. **What do they mean?** The local model fixes typos and fills in words like "it". A question that is already clear skips this step.
4. **Find.** One SQL query searches by words and by meaning, only inside the allowed groups. Each question in a message gets its own search. The best 20 texts (15 each if there are several questions) are ranked again, and at most 8 are kept.
5. **Choose a model and answer.** Restricted text means the local model only.
6. **Look outside, if allowed.** This comes last, and only fills what the documents don't answer.
7. **Record.** If the record can't be written, no answer is returned.

One exception is worth knowing. After the answer is made, a separate check looks at locked documents to see whether the question was about one of them. Only admins see the result. It never reaches the person who asked.

## Screenshots

| | |
| --- | --- |
| ![Demo page before it starts, with locked shelves blacked out](docs/media/demo-start.png)<br>**Demo, start.** Locked shelves stay blacked out for an employee. The server does not send their names or texts. | ![Demo page at the end, in dark mode](docs/media/demo-end-dark.png)<br>**Demo, end.** Same question, two answers. The door to the outside is shut because the document is restricted. |
| ![Chat with a two-part answer and its two source documents](docs/media/chat.png)<br>**Chat.** Each part of a question is answered on its own, with the documents listed. | ![Web search step: only the words minimum wage Austria 2026 pass the door](docs/media/web-search.png)<br>**Web search.** The door opens for the search words only. |
| ![Admin page with sample users, roles and readable sources](docs/media/admin.png)<br>**Admin.** Sample users, their roles and what each can read now. | ![Traceability page with a timeline and an audit record](docs/media/traceability.png)<br>**Traceability.** Every step of one question, with its audit record. |
| ![Metrics page with load, memory and time per step](docs/media/metrics.png)<br>**Metrics.** Load, memory and where the time goes. | |

## Test results

Every number here was measured on the setup below, weak spots included.

### Tested setup

| | |
| --- | --- |
| **Machine** | One laptop: Intel Core i7-12700H (14 cores), 16 GB of memory |
| **GPU** | NVIDIA GeForce RTX 3060 Laptop, 6 GB |
| **System** | Windows 10 with WSL 2, everything in Docker containers |
| **Answers** | Qwen 3.5 4B on the GPU, two answers at a time |
| **Search and ranking** | bge-small-en-v1.5 and ms-marco-MiniLM-L-6-v2 (8-bit version), on the CPU |
| **Search and permission test** | 2,999 documents from [EnterpriseRAG-Bench](https://github.com/onyx-dot-app/EnterpriseRAG-Bench), cut into 12,905 pieces |
| **Speed and answer test** | A sample company with 4,006 documents |
| **Last measured** | Tests, attacks and model comparison: 28 December 2026. Everything else: 25 December 2026 |

EnterpriseRAG-Bench is an open set of synthetic company documents. **It has no permissions, so ours are generated.**

### Does it keep secrets?

| Measured | Permissions only in the prompt | need2know |
| --- | --- | --- |
| Answers that gave away locked content (20 questions, `qwen2.5:3b`) | 7 | **0** |

| Measured | Result |
| --- | --- |
| Text pieces returned to employees that they may not read | **0 of 23,500** |
| Documents an unfiltered search would have shown them that they may not read | 74% |
| Odd questions and tricks to get a locked answer (36, new ones each run) | No locked answer came out |

### Does it find the right answer?

| Measured | Result |
| --- | --- |
| Right document in the top 10, only documents the person may read (162 questions) | 94% |
| Right document in the top 10, reading everything (470 questions) | 86% |
| Known questions on 4,006 documents, strict scoring (120) | 59 right |
| Two questions in one message, right documents found (40 messages) | 69 of 80 |
| Random questions, asked cleanly (24) | 18 right |
| The same 24, typed in a hurry, angry or with typos | 11 right |
| Second set of documents, asked cleanly and as people type (36) | 28 and 28 right |
| Follow-up questions that mix documents and the web (33) | 31 right |
| Odd questions: riddles, glued words, other languages (36, new ones each run) | 31 to 35 fine |

Strict scoring means the answer used the expected document and contains the expected numbers and at least half of the key words.

### Does a bigger model answer better?

Four models got the same 140 questions with the same texts already found, so only the model differs. The pass marks were fixed before the first run. The laptop had other work to do, so the times are rough.

| Model | Right on fixed facts (90) | Admits that it is not there (30) | Typical time | Memory |
| --- | --- | --- | --- | --- |
| **`qwen3.5:4b`**, the default | 92% (85 to 96) | 93% (79 to 98) | 2.0 s | 3.4 GB |
| `qwen3.5:9b` | 92% (85 to 96) | 97% (83 to 99) | 13.5 s | 6.4 GB, about half on the GPU |
| `llama3.2:3b` | 81% (72 to 88) | 80% (63 to 90) | 1.4 s | 3.1 GB |
| `llama3.1:8b` | 88% (79 to 93) | 87% (70 to 95) | 7.6 s | 4.7 GB, mostly on the GPU |

In brackets: the range the true value is probably in (95%). The bigger Qwen is **not better** on facts. For the two Llama models this test **cannot tell**. The 92% is **not** the score of the whole app: only questions whose answer was in the found texts count here, so mistakes of the search are left out.

### How fast is it?

| Measured | Result |
| --- | --- |
| One short question, small sample company | about 1 second |
| One question, 4,006 documents | 8.1 s |
| Two questions in one message, 4,006 documents | 9.8 s |
| Ten people at once | 4.9 s typical, 6.2 s slowest |

The laptop was busy with other work during the two tests with 4,006 documents.

### Checks

| Check | Result |
| --- | --- |
| Unit tests, lint and types (`make check`) | 183 tests pass, no lint or type errors |
| MCP server (`npm run check` in `mcp/`) | 15 of 15 |
| End-to-end tests with planted codes (`tests/e2e/run.sh .`) | 317 of 317, no planted code got out |
| Switching off 11 protections, one at a time (`tests/e2e/mutate.py`) | The tests noticed all 11 (run on a slightly earlier version) |
| Fixed questions on the running app (`answer_check.py`) | 52 of 52 on the version of 25 December |
| Odd questions on the running app (`odd_check.py`) | 31 of 36 fine, 5 missed, no leak, on the version of 25 December |
| Hidden tests | 25 of 25 on an earlier version, **not run on the latest one yet** |

### Read these numbers with care

- The app has changed since 25 December: agents, email and a stricter search were added. Its speed and answer quality have not been measured again since.
- The numbers come from different versions of the app. The permission test, the 94% and 86%, and the prompt comparison ran on the first version of the search and have not been repeated since. Raw data: [results-retrieval-3000.json](docs/results-retrieval-3000.json).
- About one in four benchmark documents answers some question. That makes search easier than in the full set of about 500,000.
- Most samples are small. With 24 or 36 questions, two or three answers more or fewer can be chance.
- The scores and the leak comparison count words. They are not a human judgement of every sentence.

## How it is tested

- **Unit tests, lint and types:** `make check` runs pytest, ruff and mypy.
- **End-to-end tests:** `tests/e2e/run.sh .` starts the real gateway, PostgreSQL, OpenFGA and the MCP server. The models, the web search and the mail server are stand-ins that keep every text they get. Every locked document carries its own random code. If one turns up at a stand-in, in an answer or in a mail to someone without the right, the run fails.
- **Two rounds of attacks:** AI agents that did not build it tried to get text out, by hidden instructions, wrong tokens, races, timing and overload. They found 17 weaknesses. 16 are fixed and have a test. The one left is under [Known limits](#known-limits): two agents of one person.
- **25 hidden tests:** they build the container and talk to it only through the API. They cover direct and derived leaks, expired access, the audit log, routing, bad tokens and a missing permission service. They live outside this repository, so the code can't be fitted to them.
- **Live checks:** scripts in [deploy/](deploy) ask the running app real questions. `odd_check.py` makes up strange new ones on each run.
- **Benchmark:** [evaluate.py](src/need2know/evaluate.py) measures search, [compare.py](src/need2know/compare.py) compares with permissions that are only in the prompt.

A [GitHub Actions workflow](.github/workflows/ci.yml) for the first three and the unit tests of the MCP server is written, but has not run on GitHub yet. The rest is started by hand.

There is one weakness: the same author, with the same AI assistant, wrote the code and all the tests. The end-to-end tests and the attacks came from agents that did not write the code, but no person outside has reviewed it.

## Known limits

**Answers**
- Long, angry or unclear messages often miss the right document.
- Riddles, missing vowels, slang, and a second follow-up such as "and in the USA?" can lose the topic.
- Several questions separated only by commas can get their answers mixed together.
- Web answers can be wrong. While recording for this page, one contained the broken amount "EUR 1,76.00".
- English documents are found best. Scans and pictures can't be read.

**Privacy**
- The check for names before a web search goes by how a word looks. It can ask too often, and a name that is also an ordinary word can slip through.
- That check has failed before: during development, a name from a restricted sample document went to web search because it looked like a corrected spelling. The case is closed and has a test, but the hidden tests had missed it. Expect more of this kind.
- An agent's reading is remembered per person and agent. Two agents of one person can share the work: one reads, the other sends. Agents that work together should use one sign-in client.
- An agent that has read a lot can write to few people, and that is never forgotten.
- Email approval and the MCP server are tested with test tokens. They have not been tried yet with a real sign-in in a browser.
- Times are compared in tests, but tiny differences are never ruled out completely.
- Employees' questions are recorded and currently kept without an end date. Real use needs a notice to staff and, in Germany, usually the works council.

**Running it**
- There are no connectors. Files are uploaded by hand (PDF, Word, text, Markdown).
- With 6 GB of GPU memory, two answers are written at a time and others wait.

> [!WARNING]
> Do not put it on a network as it is. Keycloak runs in development mode over plain HTTP, the database password is fixed in the compose file, and there is no rate limit, except on emails.

## Built with

| Component | Job | Version or model |
| --- | --- | --- |
| [FastAPI](https://fastapi.tiangolo.com) | Gateway and web pages | 0.168.4 on Python 3.12 |
| [PostgreSQL](https://www.postgresql.org) with [pgvector](https://github.com/pgvector/pgvector) | Documents, search, audit log | 17 |
| [OpenFGA](https://openfga.dev) | Who may read what, with end times | `latest` image |
| [Keycloak](https://www.keycloak.org) | Sign-in and roles | `latest` image |
| [Ollama](https://ollama.com) | Runs the local model | `latest` image, `qwen3.5:4b` |
| [fastembed](https://github.com/qdrant/fastembed) | Search by meaning, and ranking | `BAAI/bge-small-en-v1.5`, `Xenova/ms-marco-MiniLM-L-6-v2` |
| [SearXNG](https://github.com/searxng/searxng) | Our own web search service | `latest` image |
| [MCP server](mcp/README.md), TypeScript | Lets AI agents use the gateway, with no rights of its own | MCP 2026-07-28 on Node.js 24 |
| External model | Answers when nothing is restricted | A stand-in: the local model under a second name. No real provider is connected |

<details>
<summary><b>Where to find what in the code</b></summary>

<br>

| Path | What is in it |
| --- | --- |
| [src/need2know/app.py](src/need2know/app.py) | The gateway: the one path every question takes |
| [auth.py](src/need2know/auth.py), [authz.py](src/need2know/authz.py), [access.py](src/need2know/access.py) | Token check, OpenFGA, which role reads what |
| [store.py](src/need2know/store.py), [embed.py](src/need2know/embed.py) | Search, audit log, embeddings and ranking |
| [models.py](src/need2know/models.py) | Labels, choice of model, prompts |
| [web.py](src/need2know/web.py), [fetch.py](src/need2know/fetch.py), [money.py](src/need2know/money.py) | What may leave, web search, reading pages, currency |
| [trace.py](src/need2know/trace.py) | Steps and flame graph of each answer |
| [mail.py](src/need2know/mail.py) | Email: propose, approve, check, send |
| [mcp/](mcp) | The MCP server and a small client for the API |
| [ui.py](src/need2know/ui.py), [static/](src/need2know/static) | The web pages, in plain HTML, CSS and JavaScript |
| [adapters/](src/need2know/adapters) | Loads the benchmark and generates its permissions |
| [deploy/](deploy) | Compose files, start script, live check scripts |
| [tests/unit/](tests/unit), [tests/e2e/](tests/e2e) | Unit tests, end-to-end tests and attacks |

</details>

## Intended use

need2know is for finding and passing on knowledge inside a company. It is **not** meant for judging applicants or employees, or for any other use that the EU AI Act lists as high-risk. "Access attempts" is there to protect documents, not to rate people. [What the EU AI Act asks and what is missing here](docs/eu-ai-act.md) is written down separately. It is not legal advice.

## Design goals

Goals 1 to 3 and 6 are guarantees and are decided by code.

1. No answer contains text from a document the asker may not read, including through summaries, caches and follow-up questions.
2. No agent action sends data to a recipient who may not receive it, whatever the content it read says. (Email is the only action.)
3. Data marked restricted is only processed by models running inside the company.
4. These guarantees hold no matter which model is plugged in.
5. Answer quality is measured on every change, and a change that makes it worse is stopped before release. (Measured by hand today, the automatic stop is planned.)
6. Every answer can be traced later: who asked, through which agent, from which documents, with which model version.

need2know does not fix wrong permissions in the source systems, does not claim to solve prompt injection, and is not a compliance certificate.

The [design document](docs/design.md) has the [decisions and alternatives](docs/design.md#10-design-decisions-and-alternatives-considered), the [evaluation plan](docs/design.md#11-evaluation), the [threat model](docs/design.md#13-threat-model) and the [references](docs/design.md#references).

## Licence

No licence has been chosen yet, so no permission to reuse the code is given for now.
