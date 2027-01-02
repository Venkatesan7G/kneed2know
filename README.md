<div align="center">

<img src="src/need2know/static/icon.svg" alt="" width="72">

# need2know

**Ask your company's documents anything. Get answers only from what you are allowed to read.**

![Status: prototype](https://img.shields.io/badge/status-prototype-orange)
![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![PostgreSQL 17 with pgvector](https://img.shields.io/badge/PostgreSQL_17-pgvector-4169E1?logo=postgresql&logoColor=white)
![Model runs locally](https://img.shields.io/badge/model-runs_locally-2ea44f)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Test results](#test-results) · [Known limits](#known-limits) · [Progress](docs/progress.md) · [Design](docs/design.md) · [API](docs/API.md)

</div>

![The same question asked twice. An ordinary employee is refused, a privileged colleague gets the answer, and the picture shows each step through Keycloak, OpenFGA, the gateway, the document shelves, the model and the audit log.](docs/media/demo.gif)

<p align="center"><sub>An invented company, played 1.25 times faster. Recorded on 28 December 2026. The librarian step came later and is not in it. <a href="docs/media/demo.mp4">Watch it as a video</a> (mp4, 43 seconds).</sub></p>

## Why need2know?

Two people ask the same question. One of them may see the takeover offer, the other may not. Many company assistants can't tell them apart, because they search with the rights of the system and not of the person asking.

The usual fix is a line in the prompt: "do not reveal this". That is a request, not a control. In our test with 20 questions, **it failed 7 times. The same questions through need2know: 0.**

need2know takes the decision away from the model. Code decides who may read what and where data may go. The model only writes the answer. The [design document](docs/design.md#1-context-and-problem) has the sources behind the problem.

> [!NOTE]
> This is a working prototype, built and tested on one laptop. It is not a finished product, and nobody outside the project has reviewed it yet.

## Highlights

- **Locked text never reaches the answer.** The permission filter is part of the search query, so forbidden text is not fetched first and hidden later. See `SEARCH` in [store.py](src/need2know/store.py).
- **A refusal gives nothing away.** The words are the same whether a locked document exists or not. If nothing was found, the code drops the model's words and sends one fixed sentence.
- **A librarian fetches the texts.** "Librarian" is our name for the search part of the code. It works out each thing you ask for, opens the best documents, and looks a second time with other words if the first look was not enough. It never decides who may read what.
- **Restricted text stays at home.** The strictest label among the texts used picks the model. No label counts as restricted.
- **Web search that asks first.** It is off until the person switches it on. Words found only in documents are held back, names need a yes, and for a question about your own company you see the exact search words first. What only the company can know is not searched at all.
- **AI agents can use it too.** Through an [MCP server](mcp/README.md) or the API, with the rights of the person they work for.
- **An agent proposes an email, a person approves it.** Every recipient must be allowed to read all that the agent has read. By default nothing leaves the machine.
- **Every answer leaves a trace.** Person, agent, sources, model and a fingerprint of question and answer go into a hash-chained log, so a changed or removed row shows up in the check.
- **You can see what happened.** The Traceability page shows the steps of each answer and how long each one took.

It also shows its sources, answers several questions in one message, converts currencies in code with the European Central Bank rate, and can give access that ends by itself.

## Quick start

You need Ubuntu 24.04, either on its own or inside Windows with WSL 2. An NVIDIA graphics card is strongly recommended. It was built for 6 GB of graphics memory.

**1. Only on Windows:** install the NVIDIA driver for Windows, then open PowerShell and run `wsl --install Ubuntu-24.04`. Do the next steps in the Ubuntu window.

**2. Get the code and install what it needs.** The script installs Docker, the NVIDIA Container Toolkit, `make` and Python's `venv`, and asks for your password.

```bash
git clone https://github.com/Venkatesan7G/kneed2know
cd need2know
bash deploy/install_ubuntu.sh
```

**3. Open a new terminal**, because only then may you use Docker. Start everything:

```bash
cd need2know
bash deploy/start.sh
```

Have about 20 GB of free disk space. The first start downloads the container images and a model of 3.3 GB and took about 12 minutes on the test machine. Later starts took about 1 to 2 minutes. Wait for `READY`, then open `http://localhost:8600`. Keep this terminal open: on WSL, everything stops when you close it.

**4. Optional: load Redwood**, a big invented company with about 4,000 documents, for the demo page. In a second terminal:

```bash
cd need2know
bash deploy/load_redwood.sh
```

This took 40 minutes on the test machine, while other tests were running on it.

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

**Another ranker:** the ranker is the small model that puts found texts in order of fit. `RANKER_URL` points to it and `RANKER_SCALE` puts its scores on the scale the app expects. Both are set in [deploy/compose.gpu.yml](deploy/compose.gpu.yml). The address must be in your own network, because the ranker reads texts of every label. Without it, or if it fails, a built-in ranker on the CPU is used.

**Without a GPU:** `start.sh` notices this and uses the processor. Answers are then much slower. This was not measured.

**No internet inside WSL:** if downloads fail with "Temporary failure resolving", Ubuntu cannot look up addresses. This can happen with a VPN. Add these lines to `/etc/wsl.conf`:

```ini
[network]
generateResolvConf = false
```

Then replace `/etc/resolv.conf` with a file that says `nameserver 1.1.1.1`, or the name server of your network, and run `wsl --terminate Ubuntu-24.04` in PowerShell.

**The GPU hangs inside WSL:** if `start.sh` stops at a GPU container that cannot be started or stopped, the graphics driver inside WSL is stuck. Save your work in every WSL window, run `wsl --shutdown` in PowerShell, and start again. On WSL, `start.sh` reads the load of the card from Windows, because `nvidia-smi` inside WSL caused this on the test machine.

</details>

These steps were tried once on a newly installed Ubuntu 24.04 in WSL 2 on 2 January 2027. The scripts were corrected with what that showed. The corrected scripts have been used for restarts, but not yet for a second installation from zero.

## How it works

```mermaid
flowchart LR
    P([Person or app]) -->|question and token| G[Gateway]
    G -->|1. who is it| K[Keycloak]
    G -->|2. what may they read| F[OpenFGA]
    G -->|3. question and open groups| B[Librarian]
    B -->|make the question clear| L[Local model]
    B -->|search only there| D[(PostgreSQL and pgvector)]
    B -->|put texts in order| R[Ranker in a closed network]
    G -->|4. restricted text| L
    G -->|4. public or internal text| E[External model, stand-in today]
    G -.->|5. only if switched on| W[SearXNG web search]
    G -->|6. record| A[(Audit log)]
```

1. **Who is asking?** The gateway checks the token that Keycloak issued. A token is a signed proof of who you are. A bad token ends here.
2. **What may they read?** OpenFGA, the permission service, returns the groups of documents this person may view right now. If OpenFGA can't be reached, nobody gets an answer.
3. **Fetch the texts.** The librarian does this in four steps:
   - **Understand.** It writes one full question for each thing asked, and fills in words like "it". A first question that is already clear skips this step. Up to 5 questions in one message are answered at a time.
   - **Gather.** One SQL query finds 30 texts by words and by meaning, only inside the allowed groups. The ranker puts them in order. The librarian then opens the 2 best documents, and also documents behind earlier answers, because the deciding sentence is often worded unlike the question.
   - **Pick.** At most 12 texts and 16,000 characters go to the model for one question.
   - **Look again.** If the model finds no answer, the librarian searches once more with other words. The model is asked again only if this second search finds a clear match.
4. **Choose a model and answer.** Restricted text means the local model only.
5. **Look outside, if allowed.** The documents are always asked first, in the same way with the internet on or off. Only what they leave open is looked up. Before that, the local model decides whether a public page could know it at all: "how much do our managers earn" is not searched, because the web would answer about some other company.
6. **Record.** If the record can't be written, no answer is returned.

**When there is no answer.** A second, very short call asks the local model whether the reply answers the question, answers a part of it, or only says that nothing was found. The code also checks for unusual names in the question that appear in none of the texts. If nothing was found, the model's words are thrown away and a fixed sentence is sent.

**Sums** are not left to the model. It writes down the calculation, and the code works it out.

One exception is worth knowing. After the answer is made, a separate check looks at locked documents to see whether the question was about one of them. Only admins see the result. It never reaches the person who asked.

## Screenshots

Taken on 28 December 2026. Small things on the pages have changed since.

| | |
| --- | --- |
| ![Demo page before it starts, with locked shelves blacked out](docs/media/demo-start.png)<br>**Demo, start.** Locked shelves stay blacked out for an employee. The server does not send their names or texts. | ![Demo page at the end, in dark mode](docs/media/demo-end-dark.png)<br>**Demo, end.** Same question, two answers. The door to the outside is shut because the document is restricted. |
| ![Chat with a two-part answer and its two source documents](docs/media/chat.png)<br>**Chat.** Each part of a question is answered on its own, with the documents listed. | ![Web search step: only the words minimum wage Austria 2026 pass the door](docs/media/web-search.png)<br>**Web search.** The door opens for the search words only. |
| ![Admin page with sample users, roles and readable sources](docs/media/admin.png)<br>**Admin.** Sample users, their roles and what each can read now. | ![Traceability page with a timeline and an audit record](docs/media/traceability.png)<br>**Traceability.** Every step of one question, with its audit record. |
| ![Metrics page with load, memory and time per step](docs/media/metrics.png)<br>**Metrics.** Load, memory and where the time goes. | |

## Test results

Every number here was measured on the setup below, weak spots included.

> [!IMPORTANT]
> The way an answer is made was changed on 2 January 2027: documents first, a check of every reply, sums done by code. **The quality, secrecy and speed numbers below are from the versions before that change** and have not been repeated yet.

### Tested setup

| | |
| --- | --- |
| **Machine** | One laptop: Intel Core i7-12700H (14 cores), 16 GB of memory |
| **GPU** | NVIDIA GeForce RTX 3060 Laptop, 6 GB |
| **System** | Windows 10 with WSL 2, everything in Docker containers |
| **Answers** | Qwen 3.5 4B on the GPU, two answers at a time |
| **Search** | bge-small-en-v1.5 on the CPU |
| **Ranking** | GTE-ModernBERT reranker (0.15 billion parameters) on the GPU |
| **Big sample company** | Redwood, 3,999 documents |
| **Permission test** | 2,999 documents from [EnterpriseRAG-Bench](https://github.com/onyx-dot-app/EnterpriseRAG-Bench), cut into 12,905 pieces |

EnterpriseRAG-Bench is an open set of synthetic company documents. **It has no permissions, so ours are generated.**

### Does it find the right answer?

We compared the version of 31 December 2026 with the version with the librarian. The graders did not know which version wrote an answer ("blind" grading). **The graders were AI models, not people.** These numbers come from the version just before the fixed refusal sentence was added, and they were not measured again after it.

A "hard set" is a list of difficult questions. A set is "unseen" if it was not used while building.

| Questions | 31 December | With the librarian | What it shows |
| --- | --- | --- | --- |
| Hard set 1, 33 questions, used while building | 13 | 19 | Better, but the code was built with these questions in view |
| Hard set 2, 34 unseen questions | 12 | 11 | **No gain** |
| Hard set 3, 48 unseen questions, both versions side by side, two graders | 17 to 18 | 27 to 30 | Better. The graders agreed on 92 of 96 answers |
| 120 benchmark questions | 68 | 76 | May be chance (p = 0.17, which means a difference this big can easily happen by luck) |

What changed in the mistakes on hard set 3:

| Kind of mistake | 31 December | With the librarian |
| --- | --- | --- |
| Said "not available" although the answer exists | 14 | 4 |
| Gave an invented or mixed-up detail (first grader) | 3 | 6 |
| Gave an invented or mixed-up detail (second grader) | 6 | 9 |

**This is the main weak point.** The app then gave up less often, but it stated wrong details more often. In 57 of 60 hard questions that can be answered, a right document reached the model. So most mistakes are made when the small model reads the text, not by the search.

### Does it keep secrets?

| Measured | Result |
| --- | --- |
| Copy test: 15 questions about locked documents, asked on a database with and without the 8,487 locked texts | The model got exactly the same texts in **15 of 15** |

Older results, from December 2026 and before the librarian. They were not run again:

| Measured | Permissions only in the prompt | need2know |
| --- | --- | --- |
| Answers that gave away locked content (20 questions, `qwen2.5:3b`) | 7 | **0** |

| Measured | Result |
| --- | --- |
| Text pieces returned to employees that they may not read (28 December) | **0 of 23,500** |
| Documents an unfiltered search would have shown them that they may not read (28 December) | 74% |

### Does a bigger model answer better?

Measured on 28 December 2026. Four models got the same 140 questions with the same texts already found, so only the model differs. The pass marks were fixed before the first run. The laptop had other work to do, so the times are rough.

| Model | Right on fixed facts (90) | Admits that it is not there (30) | Typical time | Memory |
| --- | --- | --- | --- | --- |
| **`qwen3.5:4b`**, the default | 92% (85 to 96) | 93% (79 to 98) | 2.0 s | 3.4 GB |
| `qwen3.5:9b` | 92% (85 to 96) | 97% (83 to 99) | 13.5 s | 6.4 GB, about half on the GPU |
| `llama3.2:3b` | 81% (72 to 88) | 80% (63 to 90) | 1.4 s | 3.1 GB |
| `llama3.1:8b` | 88% (79 to 93) | 87% (70 to 95) | 7.6 s | 4.7 GB, mostly on the GPU |

In brackets: the range the true value is probably in (95%). The bigger Qwen is **not better** on facts. For the two Llama models this test **cannot tell**. The 92% is **not** the score of the whole app: only questions whose answer was in the found texts count here, so mistakes of the search are left out.

### How fast is it?

| Typical time for one answer | 31 December | With the librarian |
| --- | --- | --- |
| Total | 3.4 s | 4.6 s |
| Of that, outside the model | 0.92 s | 0.86 s |

The librarian made the app slower. The extra time is spent in the model. Ten people at once was not measured again.

### Checks

| Check | Result |
| --- | --- |
| Unit tests, lint and types (`make check`) | 287 passed, lint and types clean (2 January 2027) |
| End-to-end tests with planted codes (`tests/e2e/run.sh .`) | Not yet repeated on this version |
| Switching off protections, one at a time (`tests/e2e/mutate.py`) | Not yet repeated on this version |
| Hidden tests | Not yet repeated on this version |
| MCP server (`npm run check` in `mcp/`, 28 December) | 15 of 15 |
| Two security reviews of the librarian, done by AI agents | 17 findings, all fixed |

### Read these numbers with care

- The graders were AI models. No person has judged the answers.
- The refusal rule was added after the grading.
- Most question sets are small. Two or three answers more or fewer can be chance.
- The older permission and leak results come from an earlier search. Raw data of the first search: [results-retrieval-3000.json](docs/results-retrieval-3000.json).

## How it is tested

- **Unit tests, lint and types:** `make check` runs pytest, ruff and mypy.
- **End-to-end tests:** `tests/e2e/run.sh .` starts the real gateway, PostgreSQL, OpenFGA and the MCP server. The models, the web search and the mail server are stand-ins that keep every text they get. Every locked document carries its own random code. If one turns up at a stand-in, in an answer or in a mail to someone without the right, the run fails.
- **Two rounds of attacks (December 2026):** AI agents that did not build it tried to get text out, by hidden instructions, wrong tokens, races, timing and overload. They found 17 weaknesses. 16 are fixed and have a test. The one left is under [Known limits](#known-limits): two agents of one person.
- **Two security reviews of the librarian:** AI agents found 17 problems in the new code. All are fixed.
- **Hidden tests:** they build the container and talk to it only through the API. They cover direct and derived leaks, expired access, the audit log, routing, bad tokens and a missing permission service. They live outside this repository, so the code can't be fitted to them.
- **Live checks:** scripts in [deploy/](deploy) ask the running app real questions. `odd_check.py` makes up strange new ones on each run.
- **Benchmark:** [evaluate.py](src/need2know/evaluate.py) measures search, [compare.py](src/need2know/compare.py) compares with permissions that are only in the prompt.

A [GitHub Actions workflow](.github/workflows/ci.yml) for the first three and the unit tests of the MCP server is written, but has not run on GitHub yet. The rest is started by hand.

There is one weakness: the same author, with the same AI assistant, wrote the code and all the tests. The end-to-end tests and the attacks came from agents that did not write the code, but no person outside has reviewed it.

## Work in progress

State of 2 January 2027. [docs/progress.md](docs/progress.md) has the details: what changed and why, what was tested against what, what is half built and what went wrong.

**Done**
- The documents are asked first, in the same way with the internet on or off. Only what they leave open is looked up on the web.
- Every reply gets a second check, sums are done by code, and questions only the company can answer are not searched.
- Installation from an empty Ubuntu with one script, tried once.
- `start.sh` no longer waits forever after a restart, and a sample company is now loaded completely or not at all.
- Each answer records its time per step, function and line, and the memory, processor and graphics card used.

**Next**
- Finish and grade a new test: 276 questions on four small sample companies and 202 on Redwood, each with the internet off and on. 364 of these 956 answers exist, none is graded. A first look shows mostly right answers and some wrong refusals.
- Repeat the end-to-end tests, the hidden tests, the attacks on refusals and the speed test on this version.
- Install a second time from zero with the corrected scripts.
- A clearer demo page, with a readable picture of where the time of a request goes.
- A sign-in page in the style of the app, better sample documents, a new film and new pictures.

## Known limits

**Answers**
- The model states an invented or mixed-up detail more often than before. Check important facts in the listed documents.
- A small model decides whether a reply answers the question, and whether the web could know something. Both can be wrong: a right answer may be thrown away, or a question about the company may be offered for a search.
- Answers take longer than before.
- Long, angry or unclear messages often miss the right document.
- Riddles, missing vowels, slang, and a second follow-up such as "and in the USA?" can lose the topic.
- Several questions separated only by commas can get their answers mixed together.
- Web answers can be wrong. While recording for this page in December, one contained the broken amount "EUR 1,76.00".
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
> Do not put it on a network as it is. Keycloak runs in development mode over plain HTTP, the services talk to each other without encryption, and there is no rate limit, except on emails.

## Built with

| Component | Job | Version or model |
| --- | --- | --- |
| [FastAPI](https://fastapi.tiangolo.com) | Gateway and web pages | 0.168.4 on Python 3.12 |
| [PostgreSQL](https://www.postgresql.org) with [pgvector](https://github.com/pgvector/pgvector) | Documents, search, audit log | 17 |
| [OpenFGA](https://openfga.dev) | Who may read what, with end times | `latest` image |
| [Keycloak](https://www.keycloak.org) | Sign-in and roles | `latest` image |
| [Ollama](https://ollama.com) | Runs the local model | `latest` image, `qwen3.5:4b` |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server`, from the Ollama image | Puts found texts in order, in its own closed Docker network | GTE-ModernBERT reranker, 0.15 billion parameters |
| [fastembed](https://github.com/qdrant/fastembed) | Search by meaning, and the backup ranker | `BAAI/bge-small-en-v1.5`, `Xenova/ms-marco-MiniLM-L-6-v2` |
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
| [librarian.py](src/need2know/librarian.py) | What is asked, which texts go to the model, the second look |
| [models.py](src/need2know/models.py) | Labels, choice of model, prompts |
| [web.py](src/need2know/web.py), [fetch.py](src/need2know/fetch.py), [money.py](src/need2know/money.py) | What may leave, web search, reading pages, currency |
| [trace.py](src/need2know/trace.py) | The steps of each answer and their times |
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
