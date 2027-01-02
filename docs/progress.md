# Progress: the update of 2 January 2027

What changed since the first published version of 31 December 2026, why, what each part was tested against, and what is half done. Nothing here is graded by a person. Where a number is missing, it says so.

**In short:** the way an answer is made was rebuilt. Early results are better, but the new version is not fully measured. The web pages do not show all of it yet.

| Area | State |
| --- | --- |
| Librarian (finds the texts) | Built and compared with the old version |
| One way to answer, internet on or off | Built, test about 38% done, not graded |
| Security fixes from the code audit | Most are built, some limits are left |
| Installation from an empty Ubuntu | Built, tried once |
| Measuring each request | Recorded, **not shown on a page yet** |
| New web pages | Two designs tried, both dropped |
| Film and pictures | Still from 28 December 2026 |

## 1. What changed and why

### The librarian
**Problem:** the old search took the best text pieces for the whole message. Two questions in one message competed with each other, and the deciding sentence was often worded unlike the question.

**Now:** the librarian is the part of the code that fetches texts. It writes one full question for each thing asked, searches for each, opens the two best documents, and looks a second time with other words. A new ranker (GTE-ModernBERT) puts the texts in order on the graphics card.

**What stayed the same:** the permission filter is inside the search query. The librarian can't decide who may read what.

### One way to answer, with the internet on or off
**Problem:** switching the internet on made answers about the company worse. An audit found why:
- A right answer from the documents was thrown away if it contained words like "does not include".
- Right answers that began with "No ..." were taken for "nothing found". Fixed word patterns made that decision.
- A question with "we" or "our" was blocked and got a misleading message.

**Now:**
1. The documents are always asked first, in the same way.
2. A short second call to the local model judges the reply: it answers the question, answers a part, or found nothing. This replaces most of the word patterns.
3. Only what is still open can go to the web.
4. Before that, the local model decides whether a public page could know it at all. If in doubt, or if that check fails, nothing is searched. During development, the app once answered a question about the company's own figures with a number from some other firm's web page. This step is there to prevent that.
5. If a question about the company is searched, the person first sees the exact search words and says yes.

### Sums
**Problem:** a 4B model adds and multiplies badly. **Now:** it only writes down the calculation, and the code works it out. This covers percentages and dates.

### Security and reliability
An AI agent that had not written the code audited the server. It found **no way for the search to give a text to a person without the right**, but 19 points to improve. Fixed since then, among others:
- The permission service needs a key, the database has a random password, and the web search runs in its own network.
- A disabled person loses all rights. Rights are compared with the sign-in service every five minutes.
- Each web search is written to the audit log before it is sent.
- Slow web pages can no longer block web search for everybody.
- Loading another sample company is all or nothing. Before, a restart at the wrong moment left the demo with documents of two companies.

### Installation
The first version told you what you need, but not how to get it. Installing on an empty Ubuntu 24.04 showed eight gaps, for example a missing step for Docker, a hang without a message when name lookup fails, and no way to load the big sample company. `install_ubuntu.sh` and `load_redwood.sh` are new, and `start.sh` checks more.

Later restarts showed two more faults, both fixed: `start.sh` could wait forever for the model, and `nvidia-smi` can hang inside WSL and then block every GPU container.

### Measuring each request
Each answer now records the time per step, the running functions with file and line every 10 milliseconds, parallel work, tokens read and written, and the use of memory, processor and graphics card. Time inside the database or a model shows up as waiting. The data is there, but no page shows it in a readable way yet.

## 2. What was tested, against what

### Finished

| Test | Compared with | Result | Version |
| --- | --- | --- | --- |
| 115 hard questions in three sets, graded blind by AI models | Version of 31 December | 13 to 19 of 33, 12 to 11 of 34, 17 or 18 to between 27 and 30 of 48 | Librarian |
| 120 benchmark questions | Version of 31 December | 68 to 76, may be chance (p = 0.17) | Librarian |
| 15 questions about locked documents | A database without the locked texts | The model got the same texts in 15 of 15 | Librarian |
| End-to-end tests with planted codes | No locked code may appear anywhere | 318 passed, 1 skipped | Librarian |
| Hidden tests, kept outside this repository | Fixed rules | 25 of 25 | Librarian |
| Protections switched off one at a time | The tests must notice | 13 of 13 noticed | Librarian |
| Unit tests, lint and types | Fixed rules | 287 passed, clean | **Current** |
| "May only the company know this?", 56 questions | Answers fixed beforehand | 51 right | Current step, tried on its own |
| Writing down a calculation, 18 questions | Answers fixed beforehand | 15 right | Current step, tried on its own |
| Installation on an empty Ubuntu 24.04 in WSL 2 | The README of 31 December | Worked after eight gaps were closed, first start about 12 minutes | Current, before the last script fixes |

"Librarian" means the version from earlier on 2 January, before the one way to answer. Its results do not prove anything about the current version.

### Half done: the new question test
The old questions were thrown out, because the code had been built with some of them in view. Two new sets were written with a fixed right answer for each question:

- **276 questions on four small invented companies:** typos and keywords, reworded facts, counting and dates, locked and missing things, half-locked questions, general knowledge, current events, company plus internet, follow-ups, trick questions, small talk.
- **202 questions on Redwood**, the company with 3,999 documents.

Each is asked with the internet off and on, which makes 956 answers.

| | Before the rebuild (with the librarian) | Current version |
| --- | --- | --- |
| Answers so far | 304 | 364 of 956, none on Redwood |
| Graded by an AI model | 274, two companies | **None yet** |
| Right, internet off | 74% | Not graded |
| Right, internet on | 55% | Not graded |
| Locked words in answers to people without the right, checked by code | 0 of 47 answers | 0 of 65 answers |
| Typical time, internet off | 2.8 s | 3.1 s |
| Typical time, internet on | 5.7 s | 4.3 s |

The two columns cover different companies, and the laptop slows down when it gets hot. **So the times and counts can't be compared directly yet.** The 55% with the internet on is the reason for the rebuild.

Seen while reading the new answers, before any grading:
- Wrong refusals remain. "chekup preis firma 15 leute" finds nothing, although the price and the discount are in a document.
- A German question about a handball match got the text meant for small talk.
- Two questions in one message can still get a longer answer than needed.

### Not done on the current version
End-to-end tests, hidden tests, switching off protections, attacks on the refusals, many people at once, and a second installation from zero.

## 3. Half built

| What | What exists | What is missing |
| --- | --- | --- |
| Picture of where the time goes | Measurements per request | A page that people understand. An older flame graph was removed because it was only a wall of names |
| Demo page | Moving diagram with the real steps and times | A clearer design, better colours, a shorter way to the main point, readable on a phone |
| Sign-in page | The standard page of Keycloak | The style of the app, and a page that explains the product first |
| Sample companies | Four small ones and Redwood | Documents that look like real ones |
| Outside model | The choice by label works, with a stand-in on the same machine | A test with a real provider |
| Sending email | Propose, approve, check, test inbox | A test with a real mail server |
| GitHub Actions | The workflow is written | It has not run on GitHub yet |

## 4. Next, in this order
1. Finish the question test, grade it with two independent graders, and fix what fails.
2. Repeat the tests listed as not done.
3. Agree on a design for the demo page with a still picture, then build it, with the time picture.
4. Record a new film and new pictures.
5. Install again from zero with the corrected scripts.
6. Later: a connector for Microsoft 365, and a better balance of speed and accuracy. The small model is the main limit: on the hard questions a right document reached it in 57 of 60 cases, so most mistakes happen while it reads.

## 5. What went wrong, and what we learned
- **Tests that the code had been built with looked too good.** New questions found faults that the old ones missed. That is why new sets are written for each round.
- **Word patterns can't judge a sentence.** Each new pattern fixed one case and broke another. A short second model call does it better, but it can be wrong too.
- **A restart is a test of its own.** Three faults showed up only after a restart.
- **A test run has to prove its setup.** One run went on without the new ranker, because the app quietly used the built-in one. Its answers were thrown away.
