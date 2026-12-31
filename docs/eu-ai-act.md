# need2know and the EU AI Act: an engineering map

This is an engineering map, not legal advice and not a claim of compliance. It shows which parts of the EU AI Act touch what need2know does, what the code has today, and what is missing. need2know is a prototype and no company uses it yet. Whether a duty applies depends on who offers it, who uses it and for what, so a company needs its own legal check.

Checked on 28 December 2026 against the [consolidated text of 27 July 2026][cons], which includes the [Digital Omnibus on AI][omni] (Regulation (EU) 2026/1744). "Guidelines" means the Commission's [guidelines on Article 50][guide] of 12 November 2026. They explain the law and are not law themselves.

## 1. Which role and which risk class

**Role**

- **Provider** (Article 3(3)): whoever develops an AI system and places it on the market or puts it into service under their own name, "whether for payment or free of charge". That could be this project once it is released, or a company that builds its own version and runs it.
- **Deployer** (Article 3(4)): whoever uses the system under their authority. That is the company, not each employee.
- **Is a public repository already "on the market"?** Open. The definitions speak of supply "in the course of a commercial activity" (Article 3(9) and (10)). Development and testing before release are outside the Act, but testing in real world conditions is not (Article 2(8)).
- **Open source is only a partial way out.** Article 2(12) exempts systems under free and open-source licences, unless they are high-risk or fall under Article 5 or 50. need2know talks to people and writes text, so Article 50 has to be looked at anyway. The repository also has no licence yet, so today it could not use this exemption at all.

**Risk class: it depends on the use**

- **Answering questions about company documents** is not in itself on the high-risk list in Annex III. It then probably falls under the transparency duties of Article 50 only.
- **Using it on employees can change that.** Annex III point 4 covers recruitment, and systems intended "to monitor and evaluate the performance and behaviour of persons" at work. Examples: asking it which applicant fits best, or who on the team performs badly.
- **Article 6(3) has exceptions** for minor tasks, but not if the system profiles people. A provider who relies on them must write down why (Article 6(4)).
- **A company that changes the purpose can become the provider.** Article 25(1)(c) says so if the change makes the system high-risk. Under Article 25(2), the first provider need not hand over documentation if it clearly said the system is not to be turned into a high-risk one. Our statement is in the [README](../README.md#intended-use).
- **One feature needs special care: "Access attempts".** For admins, it lists people who asked about documents they may not read, with their question and a count per person (`note_attempt` in `app.py`, `GET /ui/admin/attempts`). It is meant to protect data. Used to judge staff, it moves towards point 4. The Commission's [draft guidelines on high-risk systems][draft] (Annex III part, points 274 to 278) leave out systems used purely to protect company assets, but only if they are not also used to evaluate people.

**Articles 12 to 15 bind high-risk systems only.** We use them as a design target. The table does not mean that need2know is a high-risk system.

## 2. What the Act asks, what the code does, what is missing

File names are in `src/need2know/` unless a path is given.

### Design target only: Articles 12 to 15

| Article | What it asks | What the code does | What is missing |
| --- | --- | --- | --- |
| **12** Records | Events are logged automatically over the lifetime of the system. | `Store.record` in `store.py` writes one row per answer, search, opened text and refusal: person, agent, text IDs, label, model, time. If it cannot be written, no answer is returned. | The log holds a sha256 of question and answer, not the words. The question is in the separate table `traces`, where a failed write is ignored. The **answer text** is not stored: the hash can confirm a text somebody shows, but cannot bring it back. |
| **12** Traceability | Logs help to find risks and to monitor the running system. | Each row contains the hash of the row before. `GET /admin/audit/verify` checks the chain. Hashes are also written to a file outside the database (`AUDIT_ANCHOR`). | Without that file, rows cut off the end go unnoticed, and a fully deleted log looks intact. The hashes use no secret key: whoever controls database and file can rewrite both. In our setup both are on one machine. The check runs only when somebody asks for it. |
| **12** Admin actions | (same) | Changes on the admin page are logged with the admin's name (`log` in `ui.py`), calls with the shared `ADMIN_TOKEN` as `operator` (`log_admin` in `app.py`). | The shared token names no person. Reading other people's questions is not logged either. |
| **12** Email | (same) | Proposal, refusal, decision and sending each get a row, with a hash of the message. The row "sending" is written before anything is sent. | Pre-approvals are logged with who made them, but have no end date. With the shared token, the name is missing here too. |
| **13** Information for the deployer | Instructions for use: purpose, limits, accuracy, oversight, logs, contact. | `README.md` gives test results, known limits and hardware. `docs/design.md` has the threat model. Answers list their documents and the model. | No single instructions-for-use document: no contact, and no guide to reading and keeping the logs. |
| **14** Human oversight | People can understand, override and stop the system, and stay aware of trusting it too much. | A person can stop their own running answer (`POST /ui/stop/{trace_id}`). Sources are shown. Web search is off until switched on, and names need a yes. Admins can see traces and take access away. | No switch that stops everything for everyone, short of shutting the app down. No role is defined for oversight. |
| **14** Email | (same) | An agent can only propose. The person sees the text as it will be sent and approves or rejects it. Recipients must have the right to read what the agent has read. | **Pre-approved mail has no person in the loop.** If all recipients are pre-approved, it goes out at once. The check covers rights, not whether the text is true or sensible. Nobody is named who reviews such mail, and there is no end date for a pre-approval and no recall. The only brake is 20 such mails per person and hour. People may also approve without reading. |
| **15** Accuracy | A suitable, declared level of accuracy. | Results and weak spots are published in `README.md`: 59 of 120 known questions right under strict scoring, 11 of 24 when typed in a hurry. | Samples are small (often 24 to 36 questions), the documents are synthetic, scores count words, and some numbers come from older versions. Nothing stops a release when quality drops. |
| **15** Robustness | Resilience to errors and faults. | If the permission service cannot be reached, nobody gets an answer (`authz.py`). Hidden and missing documents get the same reply. | One machine, no backup plan. Several container images use `latest`, so an update can change behaviour without anyone deciding it. |
| **15** Cybersecurity | Protection against attacks, including manipulated input and confidentiality attacks. | Permissions are part of the search query, not of the prompt (`SEARCH` in `store.py`). The label picks the model in code (`route` in `models.py`), and unknown labels count as restricted. | Prompt injection is not solved. Our own attack tests cover hidden instructions (`tests/e2e/`), but no standard benchmark such as AgentDojo has been run. A false text in a document can become a false answer. The demo runs over plain HTTP with a fixed database password and no rate limit. No outside review. A leak was found by hand during development and closed. |

### Can apply whatever the risk class: Articles 4 and 50

| Article | What it asks | What the code does | What is missing |
| --- | --- | --- | --- |
| **4** AI literacy (amended) | Providers and deployers "shall take measures to support the development of AI literacy" of their staff. No fixed level per person is required. | Nothing beyond the README. | A one-page guide for staff: what it can get wrong, when to open the source, what not to type, what approving a mail means. |
| **50(1)** Tell people it is AI (provider) | People must know that they are dealing with an AI system, unless that is obvious. | The chat says it in a line at the question field: "An AI writes the answers. They can be wrong." | Other programs that use the API or the MCP server have to tell their own users. |
| **50(2)** Mark generated text (provider) | Output must be "marked in a machine-readable format and detectable as artificially generated". | The API reply has the field `ai_generated`. Real mail has the header `X-AI-Generated`. | Both marks are lost when somebody copies the text. No decision on watermarking and no way to detect the text later. The exemption for internal business use (guidelines, point 87) is narrow: strictly technical output, a limited group, never shared outside. Do not assume it fits. The voluntary [code of practice][code] accepts no watermark below 200 tokens. |
| **50(4)** Published text (deployer) | AI text published to inform the public on matters of public interest must be labelled, unless a person reviewed it and someone holds editorial responsibility. | Does not apply to answers inside a company. | If a company publishes an answer, it has to check this itself. The software does not warn about it. |
| **50** Email | See 50(1) and 50(2). | The gateway puts a line at the top: an AI agent wrote this, for whom, and through which agent. It is added by code, so the agent cannot leave it out. | See the next section. |

### The difficult case: mail written by an agent for a person

- **Approval by a person does not remove the label.** The exception for human review is in Article 50(4) and is about published text. Paragraphs 1 and 2 have no such exception. The guidelines count private and business correspondence as not published (point 131).
- **The guidelines name this case.** Agents that manage correspondence should disclose "both their artificial nature and the person on whose behalf they are acting" (point 31). Our line does both.
- **The place follows their example.** The guidelines describe an email with "an AI label at the top" (point 36), and Article 50(5) asks for clear information at the latest at the first contact.
- **The line is for people, not for machines.** The mail header adds a machine-readable mark. Whether that is enough under Article 50(2) is open.
- **It is unclear whether one mail is an "interaction".** The guidelines ask for an exchange in both directions, but include AI messages that prompt a person to reply (point 30). need2know cannot read replies. Treating it as covered is the careful choice.
- **Pre-approved mail is where the label matters most,** because nobody read the text before it went out.
- **The label must be true.** If a person writes the mail themself, there is no such line. Replies go to the one sender address of the organisation.
- **Two providers may be involved.** The agent that writes the mail can come from someone else, who then has their own duties.

### Only if a company uses it as a high-risk system: Article 26 (deployers)

| Asks | What this means here |
| --- | --- |
| Oversight by people with "the necessary competence, training and authority" (26(2)) | The company must name them, also for pre-approved mail. The software has no such role. |
| Keep logs "of at least six months", unless other law says otherwise (26(6)) | There is no retention setting. The audit log and questions stay **without an end date**. Access attempts are removed after 90 days, but only when the next one is recorded. Data protection law asks for an end date, so both limits must be set together. |
| Inform workers and their representatives before use at work (26(7)) | The software shows staff no notice that their questions are recorded and that admins and privileged users can read them. |

## 3. Dates

| Date | What applies | Source |
| --- | --- | --- |
| 2 February 2025 | Prohibited practices (Article 5) and AI literacy (Article 4) | [Article 113(a)][cons] |
| 27 July 2026 | The Digital Omnibus is in force (published 24 July 2026), with the softer wording of Article 4 | [Regulation 2026/1744, Article 4][omni] |
| 2 August 2026 | The Act in general, **including Article 50** | [Article 113][cons], [guidelines, point 153][guide] |
| 2 December 2026 | End of the extra time for Article 50(2). It was only for systems on the market before 2 August 2026, so a later release has none. New prohibitions in Article 5 also start | [Articles 111(4) and 113(a)][cons] |
| **2 December 2027** (still to come) | High-risk rules for Annex III uses, including Articles 12 to 15 and 26 | [Article 113(c)(i)][cons] |
| **2 August 2028** (still to come) | High-risk rules for AI in regulated products (Annex I). Not expected to matter here | [Article 113(c)(ii)][cons] |

The Commission's [timeline][time] shows the same dates, except 27 July 2026, which it does not list.

## 4. What a company would still have to do itself

- **Decide and write down the use,** and rule out judging applicants or staff, or treat it as high-risk.
- **Data protection (GDPR):** legal basis, notice to staff, deletion periods, record of processing, and a check whether an impact assessment is needed ([Articles 5, 6, 13, 30 and 35][gdpr]).
- **Works council (Germany):** it usually has a say, because the system records what employees do ([section 87(1) no. 6 BetrVG][betrvg]).
- **Name people** for oversight, for the address list and for reading the logs. Train the staff.
- **Check the external model provider,** if one is connected: contract, place of processing, and what it does with the text.
- **Run it safely:** encryption, own passwords, fixed versions, backups, and the hash file on another machine.

[cons]: https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02024R1689-20260727
[omni]: https://eur-lex.europa.eu/eli/reg/2026/1744/oj/eng
[guide]: https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:52026XC06005
[draft]: https://digital-strategy.ec.europa.eu/en/library/draft-commission-guidelines-classification-high-risk-ai-systems
[code]: https://digital-strategy.ec.europa.eu/en/policies/code-practice-ai-generated-content
[time]: https://ai-act-service-desk.ec.europa.eu/en/ai-act/timeline/timeline-implementation-eu-ai-act
[gdpr]: https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng
[betrvg]: https://www.gesetze-im-internet.de/betrvg/__87.html
