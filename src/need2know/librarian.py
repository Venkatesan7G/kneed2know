"""The librarian: works out what is being asked, fetches the texts that answer it, and goes back to the shelf once if they do not.

It never decides who may read what: every text comes from `store`, whose queries hold the permission filter. If the model answers
nonsense, the question is used as it was typed."""
import re
from collections.abc import Sequence
from functools import lru_cache
from typing import NamedTuple

from need2know import embed, web

LEADS = re.compile(r"^\s*(?:(?:question|new message):|[-*•]|\d+[.)])\s*", re.IGNORECASE)  # of a line in a list
POINTS = re.compile(r"\b(?:it|its|they|them|their|that|this|those|these|there)\b", re.IGNORECASE)
MOST = 5  # questions in one message; each costs a model call
LOOKED_AT = 30  # texts from one search that are ranked
TEXTS, EACH = 12, 3  # texts for one answer, and from one document (5 from the best one): else a long document crowds out a needed second one
CLEAR = -5  # a score above this is a clear match
ROOM = 16_000  # characters of text for one answer, which leaves space for the talk in an 8k context


class Need(NamedTuple):
    """One thing the person wants to know."""
    ask: str  # makes sense on its own
    back: tuple[int, ...] = ()  # the earlier exchanges it builds on, counted from 0


def key(word: str) -> str:
    """The same for "payment" and "payments", "fail" and "fails"."""
    return word.removesuffix("s")[:5]


@lru_cache(64)
def said_in(text: str) -> frozenset[str]:
    return frozenset(key(w) for w in re.findall(r"\w+", text.lower()))


def told(ask: str, *where: str, typed: str = "") -> list[str]:
    """The words of `ask` that matter and were said there, or that correct the spelling of a word in `typed`."""
    return [w for w in re.findall(r"\w+", ask.lower()) if w not in web.SMALL
            and (any(key(w) in said_in(x) for x in where) or (typed and web.known(w, typed[:600])))]  # comparing with more costs seconds


def read_needs(out: str, typed: str, earlier: list[tuple[str, str]]) -> tuple[str, list[Need]]:
    """(the message as it was understood, what it asks for) from the model's lines, one question each. A small model is good at
    wording and bad at keeping count, so the code finds which earlier exchange a question builds on."""
    talk = [" ".join(pair).lower() for pair in earlier]
    now, said = typed.lower(), " ".join([typed.lower(), *talk])
    asks: list[str] = []
    for line in re.sub(r"\? +(?=[A-Z])", "?\n", out).splitlines():  # two questions on one line are two: one may be unanswerable
        # a code or number nobody mentioned is made up
        ask = " ".join(w for w in LEADS.sub("", line).split() if not re.search(r"\d", w) or re.sub(r"^\W+|\W+$", "", w).lower() in said)
        words = [w for w in re.findall(r"\w+", ask.lower()) if w not in web.SMALL]
        # mostly words that nobody said: made up too, or an example from its instructions
        if len(ask.split()) >= 2 and len(ask) < 4 * len(typed) + 400 and len(told(ask, said, typed=typed)) * 3 > len(words) and ask not in asks:
            asks.append(ask)
    # it likes to ask the old questions again: those have no word of the new message, which "you said three" may need
    if len(asks) > 1 and not web.DOUBTS.search(typed):
        asks = [ask for ask in asks if told(ask, now, typed=typed)] or asks[:1]
    text = " ".join(asks) or typed
    needs = []
    for ask in asks or web.parts(typed):
        new = " ".join(set(re.findall(r"\w+", ask.lower())) - set(told(ask, now, typed=typed)))
        hits = [len(told(new, t)) for t in talk]
        # the latest of those that have most of the words which the new message itself lacks
        back = max((i for i, n in enumerate(hits) if n == max(hits)), default=-1) if any(hits) else -1 if web.stands_alone(ask) else len(talk) - 1
        needs.append(Need(ask, (back,) if back >= 0 else ()))
    return text, needs


def titled(chunk: dict) -> str:
    """A piece from the middle of a document says little without the start of that document."""
    name = " ".join((chunk.get("title") or chunk.get("doc_id") or "").split())  # "handbook-office" says what "open from 07:00" is about
    return f"[{name}]\n{chunk['text']}" if name else chunk["text"]


def gather(ask: str, store, allowed: list[str], talked: list[str], more: str = "", near: Sequence[str] = ()) -> list[dict]:
    """Texts that may hold the answer, best first. `talked`: the documents behind the earlier answers it builds on, so that
    "and who owns it" stays with them. `more`: words for a second look."""
    words = f"{ask} {more}".strip()

    def ranked(texts: list[dict]) -> list[dict]:
        return [c | {"score": s + 2 * (c["doc_id"] in talked)} for s, c in zip(embed.scores(words, [titled(c) for c in texts]), texts)]

    def best_first(texts: list[dict]) -> list[dict]:
        return sorted(texts, key=lambda c: -c["score"])
    found = best_first(ranked(store.search(words, embed.query(words), allowed, LOOKED_AT)))
    # open the best documents: the piece that decides is often worded unlike the question, and the search missed it
    leading = list(dict.fromkeys(c["doc_id"] for c in found))[:2]
    have = {c["chunk_id"] for c in found}
    rest = [c for c in store.pieces([*leading, *talked, *near], allowed) if c["chunk_id"] not in have] if leading or talked or near else []
    return best_first(found + ranked(rest))


def pick(ranked: list[dict], talked: list[str], limit: int = TEXTS) -> list[dict]:
    """The best texts from several documents, each document in its own order: what stands later in a thread often corrects what came first."""
    # next to a clear match, a weak one is noise and its label would count; without one, a weak match may still be the answer
    floor = -8 if ranked and ranked[0]["score"] > CLEAR else -9
    kept: dict[str, list[dict]] = {}
    room = ROOM
    for c in ranked:
        mine, size = kept.get(c["doc_id"], []), len(titled(c))
        most = EACH if kept and c["doc_id"] not in (ranked[0]["doc_id"], *talked) else 2 * EACH - 1
        if not kept or (c["score"] > floor and size <= room and len(mine) < most and sum(map(len, kept.values())) < limit):
            kept[c["doc_id"]] = [*mine, c]
            room -= size
    return [c for texts in kept.values() for c in sorted(texts, key=lambda c: (len(c["chunk_id"]), c["chunk_id"]))]


def together(needs: list[Need], texts: list[list[dict]], typed: str) -> tuple[list[Need], list[list[dict]]]:
    """Questions whose best text is from the same document become one: "who was it, and what can they use instead" has one answer.
    Not those that were typed in full: they stand by themselves."""
    done: list[tuple[Need, list[dict]]] = []
    for need, mine in zip(needs, texts):
        best = max(mine, key=lambda c: c["score"])["doc_id"] if mine else None
        for i, (other, have) in enumerate(done):
            if best and need.ask not in typed and best in {c["doc_id"] for c in sorted(have, key=lambda c: -c["score"])[:3]}:
                both = sorted({c["chunk_id"]: c for c in [*have, *mine]}.values(), key=lambda c: -c["score"])
                done[i] = Need(f"{other.ask} {need.ask}", tuple(dict.fromkeys(other.back + need.back))), pick(both, [best])
                break
        else:
            done.append((need, mine))
    return [n for n, _ in done], [t for _, t in done]


def look_again(out: str, ask: str) -> str:
    """The words the model wants for a second search, without those of the first. Empty if there is nothing new to look for."""
    wanted = re.search(r"NO_ANSWER\W*(.*)", out)
    return " ".join(w for w in re.findall(r"[\w./#-]+", wanted[1][:150]) if w.lower() not in ask.lower()) if wanted else ""


def telling(text: str) -> set[str]:
    """Numbers, codes and names: what an answer can only have from the text that says it."""
    return {w.strip(".-/:").lower() for w in re.findall(r"[\w./:-]*\d[\w./:-]*|(?<![.!?]\s)(?<!^)\b[A-Z][\w-]{2,}", text)}


def helps(reply: str, ask: str, chunks: list[dict]) -> bool:
    """Whether a reply that leaves the question open still tells something new from a text that clearly fits: "It closes at 20:00, and where
    to leave a key is not recorded" is worth more than a refusal."""
    near = " ".join(titled(c) for c in chunks if c["score"] > CLEAR)
    new = {w for w in telling(near) - telling(f"- {ask}") if re.search(r"\d|^(?:january|february|march|april|june|july|august|september|october|november|december)$", w)}  # with names, the harbour of Hamburg was answered with the name of the Wi-Fi
    said = [part for part in re.split(r"[,.;!?]\s+", reply) if len(part.split()) > 3]  # a bare number tells nothing
    return "NO_ANSWER" not in reply and any(telling(f"- {part}") & new for part in said)


def behind(answer: str, chunks: list[dict]) -> list[str]:
    """The documents an answer stands on, at most three: those that share most of its numbers, codes and names."""
    said, points = telling(answer), dict.fromkeys((c["doc_id"] for c in chunks), 0.0)
    texts = [(c["doc_id"], titled(c).lower()) for c in chunks]  # with the title: a customer's name often stands only there
    for w in said:
        having = {doc for doc, text in texts if w in text}
        for doc in having:
            points[doc] += 1 / len(having)
    most = max(points.values(), default=0)
    return [d for d in sorted(points, key=lambda d: -points[d]) if points[d] >= most / 3][:3]
