"""Public web results from our own SearXNG. Only the person's typed question ever goes out."""
import difflib
import itertools
import os
import re
from datetime import date, timedelta

import httpx

from need2know import embed, fetch, settings
from need2know.models import Unavailable

# ", and" alone is no border: "offices in Berlin, Hamburg, and Munich"
SPLIT = re.compile(r"[?;\n]+|,?\s*\band\s+finally\s+|,\s*and\s+also\s+|,\s*and\s+(?=(?:please|tell|give|show|find|fetch|explain|whose|did|was|were|will|would|should|may|must"
                   r"|i (?:need|want))\b)|,\s*(?:also|finally)\s+"
                   r"|\s+along with\s+|,\s*(?=(?:can|could) you\b)|\s+and\s+(?=(?:what|whats|how|when|who|where|which|why|can|could|is|are|do|does)\b)", re.IGNORECASE)

# "can you also fetch X" makes a small model refuse where plain "X" is answered
LEAD_IN = re.compile(r"^(?:and\s+)?(?:on (?:an)?other note,?\s+)?(?:(?:can|could|would) you (?:please )?(?:also )?(?:fetch|find|get|give|tell|show|look up)"
                     r"(?: me)?\s+)?", re.IGNORECASE)


# "Who approves?" and "And why?" are questions of their own, "And Berlin?" and "thanks" are not
SHORT = re.compile(r"(?:what|which|whose)\s+\w|(?:who|when|where|why|how)\b", re.IGNORECASE)
MOST = 8  # each part costs a model call


# "when does it start, what does it cost": "when" and "where" need a verb after them, or it is "in the evening, when it is dark"
QUESTION = (r"(?:(?:what|how|why|who|whose)(?:'?s)?\b|(?:when|where)(?:'?s\b|\s+(?:is|are|was|were|do|does|did|can|could|will|should|may|must)\b))")
BORDER = re.compile(rf"{SPLIT.pattern}|(?P<comma>,\s*(?={QUESTION}))", re.IGNORECASE)
IS_QUESTION = re.compile(rf"{QUESTION}|(?:which|is|are|do|does|did|can|could|will|should|may|must)\b", re.IGNORECASE)


def borders(question: str) -> list[re.Match]:
    """Where one question ends and the next begins. A comma is a border only between two questions: "If I am sick, who do
    I call?" is one."""
    found: list[re.Match] = []
    for m in BORDER.finditer(question):
        piece = LEAD_IN.sub("", question[found[-1].end() if found else 0:m.start()].strip(" ,."))
        if m["comma"] is None or (IS_QUESTION.match(piece) and len(topic(piece)) >= 2):
            found.append(m)
    return found


def parts(question: str) -> list[str]:
    """The separate questions inside one message: pieces of the typed text, nothing reworded and nothing dropped.
    What is no question of its own stays with the piece before it, or with the next one if it comes first."""
    found: list[list[int]] = []
    start, opened = 0, True
    for m in [*borders(question), None]:
        end, closed = (m.start(), m[0][0] in "?;\n") if m else (len(question), True)
        piece = LEAD_IN.sub("", question[start:end].strip(" ,."))
        if re.search(r"\w", piece):
            if len(piece.split()) >= 3 or (opened and closed and SHORT.match(piece)):
                found.append([start, end])
            elif found:
                found[-1][1] = end
            else:
                continue
            opened = False
        start, opened = m.end() if m else end, opened or closed
    if len(found) < 2:
        return [LEAD_IN.sub("", question.strip())]
    found[MOST - 1:] = [[found[MOST - 1][0], found[-1][1]]] if len(found) > MOST else found[MOST - 1:]
    return [LEAD_IN.sub("", re.sub(r"\s*\n\s*", " ", question[a:b].strip(" ,.\n"))) for a, b in found]


def before(asked: list[str], i: int) -> str:
    """The part that "it" in part i goes back to: "Who approves" in between names nothing."""
    return next((p for p in reversed(asked[:i]) if len(p.split()) >= 3), asked[i - 1])


def unheard(question: str, texts: list[str]) -> list[str]:
    """Names in the question that none of the texts has, also not spelled a little differently. A small model answers such a
    question from a text about somebody else. Ordinary words do not count, nor do abbreviations: documents may write them out.
    Only for an English question: in German every noun has a capital."""
    spoken = re.findall(r"[^\W\d_]{2,}", question.lower())
    if sum(w in embed.common_words() for w in spoken) * 2 < len(spoken):
        return []
    given = set(re.findall(r"[^\W_]+", f"{' '.join(texts)} {settings.background()}".lower()))

    def strange(word: str) -> bool:
        low = word.lower()
        return len(low) > 3 and not word.isupper() and not any(low.removesuffix(end) in embed.common_words() for end in ("", "s", "ing", "ed", "er"))

    def there(low: str) -> bool:
        return low in given or low.removesuffix("s") in given or any(g.startswith(low) for g in given) or bool(difflib.get_close_matches(low, given, 1, 0.8))
    named = re.findall(r"\b[A-Z][\w-]*(?: [A-Z][\w-]*)*", question)
    runs = [[w for w in re.findall(r"[^\W\d_]+", run) if strange(w)] for run in named]
    return [" ".join(run) for run in runs if run and not any(there(w.lower()) for w in run)]


# words that ask about the world outside the company, where its own documents are not enough
OUTSIDE = re.compile(r"\b(industry|market|competitors?|typical\w*|compar\w*|by law|statutory|legal minimum|trends?|latest|public|stock|news)\b",
                     re.IGNORECASE)


LAW = re.compile(r"\b(?:by law|statutory|legal minimum)\b", re.IGNORECASE)
COMPANY = re.compile(r"\b(we|us|our|ours|my|(?:this|the) (?:org|organi[sz]ation(?:al)?|company|firm|team|office))\b", re.IGNORECASE)


# a model asked to be helpful says this instead of NO_ANSWER; the web may still know
MISSING = re.compile(r"\b(?:do|does|did|is|are|was)(?: not|n't) (?:\w+ )?(?:specif\w+|stated?|mention\w*|provided?|contain\w*|say|list\w*|includ\w+|"
                     r"given|indicat\w+)|\bno (?:information|details?|mention)\b", re.IGNORECASE)


def wants_outside(part: str) -> bool:
    return bool(OUTSIDE.search(part) or ONLINE.search(part))


def not_in_documents(part: str, texts: list[str]) -> bool:
    """Go to the web without asking the documents first? Only if the person says so, compares with others, or asks about
    the outside with words that none of the texts found has: "the latest expense limit" is in the documents."""
    if ONLINE.search(part) or re.search(r"\b(?:compar\w*)\b", part, re.IGNORECASE):
        return True
    if re.search(r"\b(?:industry|market|competitors?)\b", part, re.IGNORECASE) and (COMPARE.search(part) or re.search(r"\btypical", part, re.IGNORECASE)):
        return True
    given = " ".join(texts).lower()
    topic = {w for w in re.findall(r"\w{3,}", part.lower()) if w not in SMALL and not OUTSIDE.fullmatch(w)}
    return bool(OUTSIDE.search(part)) and not any(w.removesuffix("s") in given for w in topic)


def may_go_out(part: str) -> bool:
    """A question about the company itself is not for a public search engine, unless it also asks about outside. Nor is what
    somebody repeats from an earlier answer ("you said 4.2 million"): that may come from a document."""
    return not DOUBTS.search(part) and (wants_outside(part) or not COMPANY.search(part))


def query_for(asked: list[str], i: int) -> str:
    """The words to search for one part. "How does it compare" needs the part before it, still as typed, if that may go out."""
    if i and re.search(r"\b(it|they|them)\b", asked[i], re.IGNORECASE) and may_go_out(before(asked, i)):
        return f"{before(asked, i)} {asked[i]}"
    return asked[i]


def typed_for(part: str, question: str, typed: str) -> str:
    """What the person typed for this part, so that the words of the other questions in the message stay here.
    `question` is the clearer wording of the whole message, and `part` one or two parts of it."""
    asked = parts(question)
    if len(asked) < 2 or len(parts(typed)) < 2:
        return typed

    def shared(clause: str, other: str) -> int:
        have = topic(other)
        return sum(bool(difflib.get_close_matches(w, have, 1, 0.7)) for w in topic(clause))
    found = [c for c in clauses(typed) if (fits := max(asked, key=lambda p: shared(c, p))) in part and shared(c, fits)]
    return ", ".join(found) or (part if part.lower() in typed.lower() else "")


# words a rewritten question may add, because they say nothing by themselves
SMALL = set(re.findall(r"\w+", "a an and any are at be been by can did do does for from had has have how i if in is it its me much many my of "
            "on or our please s should t than that the their there these they this to us was we were what when where which "
            "who whose why will with would you your"))


# "manage" was typed, "managed" is fine; "can" was typed, "Canterbury" is not
ENDING = re.compile(r"(?:e?s|e?d|e?r|ing|ly|ment|al)s?")
SHORTENED = {"org", "info", "admin", "min", "max", "avg", "temp"}


def known(text: str, typed: str) -> bool:
    """Is every word one that was typed, a correction of its spelling, or a small word? A correction turns a word that does
    not exist into one that does. "Iberwafer" is no correction of "wafer": it is a name out of a document."""
    have = set(re.findall(r"\w+", typed.lower().replace("%", " percent percentage ")))
    wrong = {h for h in have if h not in embed.common_words()}
    return all(w in SMALL or w in have or (len(w) > 3 and ((w in embed.common_words() and difflib.get_close_matches(w, wrong, 1, 0.7))
                                                              or any(len(h) > 2 and h not in SMALL and w.startswith(h) and (h in SHORTENED or ENDING.fullmatch(w[len(h):])) for h in have)))
               for w in re.findall(r"\w+", text.lower()))


# one plain question, nothing before or after it
PLAIN = re.compile(r"(?:what|when|where|which|who|whose|why|how|is|are|do|does|did|can|could|will|has|have|may|must)\b[^.!;:,\n]{0,110}\?", re.IGNORECASE)


def clear(typed: str) -> bool:
    """Nothing to fix in this question, so the model call that rewrites it can be saved. Every word is a known one or a
    name with a capital: a typing mistake is neither. In 369 recorded questions the model reworded 4 of 72 such ones."""
    words = re.findall(r"[^\W\d_]+", typed)
    return bool(PLAIN.fullmatch(typed.strip())) and len({w.lower() for w in words} - SMALL) >= 2 and not typed.isupper() and all(
        w.lower() in embed.common_words() or (i > 0 and w[0].isupper()) for i, w in enumerate(words))


TELL = re.compile(r"(?:please )?(?:tell|explain|show|list|give|find|describe)\b", re.IGNORECASE)
ASKS = re.compile(r"(?:what|how|when|who|where)(?:'?s)?\b|(?:which|whose|why|is|are|do|does|did|can|could|will|should|may|must)\b", re.IGNORECASE)


def lost(rewritten: str, typed: str) -> bool:
    """Did the rewrite leave out one of several questions? Each must still have one of the words that only it had."""
    def words(text: str) -> set[str]:
        return topic(text)
    asked = [c for c in clauses(typed) if ASKS.match(LEAD_IN.sub("", c))]
    if len(asked) > 3 * MOST:  # each is compared with all others; nobody asks that much, so keep what was typed
        return True
    have = words(rewritten)
    for i, c in enumerate(asked if len(asked) > 1 else []):
        own = words(c) - {w for j, other in enumerate(asked) if j != i for w in words(other)}
        if not any(difflib.get_close_matches(w, have, 1, 0.7) for w in own) if own else len(parts(rewritten)) < len(parts(typed)):
            return True
    return False


# a question that needs the one before it: "how much is it", "and in Berlin", "how many for part-timers", "who else"
FOLLOWS = re.compile(r"\b(?:it|its|there|they|them|their|those|these|this|same|else|too|also|instead|then|ones?|that(?! (?:you|we|i|is|are|was|were|has|have)\b))\b"
                     r"|^\W*(?:and|or|but|so|for|(?:what|who|when|where|which|how(?: (?:many|much|long|often))?) (?:about|for|in|at|on|if|with|after|before))\b", re.IGNORECASE)


def understood(rewritten: str, typed: str, earlier: list[str]) -> str:
    """The model's clearer version of the question, if at least half of its words that matter were typed now or before.
    It is used inside; `leaving` decides what may go out."""
    rewritten = re.sub(r"^\s*question:\s*", "", rewritten, flags=re.IGNORECASE)
    words = [w for w in re.findall(r"\w+", rewritten.lower()) if w not in SMALL]
    said = " ".join([typed, *earlier])
    fair = words and sum(known(w, said) for w in words) * 2 >= len(words)
    # "get me all the data on finances" has its own topic, so mostly words of the question before mean it was mixed up
    own = [w for w in re.findall(r"\w+", typed.lower()) if w not in SMALL]
    if len(own) >= 2 and not FOLLOWS.search(typed):
        new = [w for w in words if not known(w, typed)]
        one = len(clauses(typed)) == 1 and bool(IS_QUESTION.match(LEAD_IN.sub("", typed.strip())))
        if len(own) >= 3:
            fair = fair and len(new) * 2 < len(words)
        elif one:  # "what is the exact amount" may take "of the Falk deal" from the question before, but not more than it says itself
            fair = fair and len(new) * 2 <= len(words)
        if one and earlier:  # "when does the late shift end" after a question on night shifts
            kept = all(w not in embed.common_words() or difflib.get_close_matches(w, words, 1, 0.7) or any(x.startswith(w) for x in words) for w in own)
            fair = fair and kept and not (len(own) >= 3 and any(known(w, " ".join(earlier)) for w in new))
    return rewritten if fair and not lost(rewritten, typed) and len(rewritten) < 4 * len(typed) + 300 else typed


def clauses(typed: str) -> list[str]:
    return [c.strip() for p in SPLIT.split(typed) for c in re.split(r"[,!]+|\.\s", p) if c.strip()]


def outside_words(typed: str) -> str:
    """The clauses of a message that are not about the company. "My boss yelled at me, what is the minimum wage in
    Austria" asks something public, and only that clause counts as something that may leave."""
    return ", ".join(c for c in clauses(typed) if may_go_out(c))


def leaving(part: str, typed: str, sent: list[str]) -> str | None:
    """The wording of a part that may leave the company: only words from this message or from ones already sent."""
    free = outside_words(typed)
    if not free:
        return None
    return part if known(part, " ".join([free, *sent])) else free


def cleared(part: str, typed: str, sent: list[str]) -> str | None:
    """"Is this offer legal" after a web question about holidays: the clearer wording, without the words that may not
    leave ("30 days" from a document). None if nothing is gained by that."""
    said = " ".join([outside_words(typed), *sent])
    kept = [w for w in re.findall(r"\w+", part) if known(w, said)]
    new = {w.lower() for w in kept} - SMALL - set(re.findall(r"\w+", typed.lower()))
    return " ".join(kept) if new else None


def allowed(queries: list[str], typed: str, said: list[str] | None = None) -> list[str]:
    """Drop a planned search that uses words from a clause about the company itself, or an unknown word nobody typed (`said`)."""
    def words(text: str) -> set[str]:
        return topic(text)
    private = {w for c in clauses(typed) if not may_go_out(c) for w in words(c)} - words(outside_words(typed))
    heard = " ".join([typed, *(said or [])])
    strange = {w for q in queries for w in words(q) if w.isalpha() and w not in embed.common_words() and w not in NO_NAME and not known(w, heard)} if said is not None else set()
    return [tidy(q) for q in queries if not words(q) & (private | strange)]


# "the traffic there", "their prices": the thing meant is named somewhere else ("is there a" is not that)
POINTS = re.compile(r"\b(?:their|them|they|those)\b|\bthis (?!(?:year|month|week|quarter|morning|evening|right|ok|normal|legal|fair)\b)\w+|(?<!\bis )(?<!\bare )(?<!\bwas )(?<!\bbe )\bthere\b(?! (?:is|are|was|were|will)\b)", re.IGNORECASE)


def topic(text: str) -> set[str]:
    """The words that say what it is about."""
    return set(re.findall(r"\w+", text.lower())) - SMALL


def stands_alone(text: str) -> bool:
    return len(topic(text)) >= 3 and not POINTS.search(text)


def tidy(query: str) -> str:
    """"whats the typical pay increase" finds WhatsApp. Question words only disturb a search engine, but "US" is no "us"."""
    kept = re.sub(r"^(?:(?!(?-i:US|IT)\b)(?:whats|what's|hows|how's|wheres|whos|please|" + "|".join(SMALL) + r")\s+)+", "", query, flags=re.IGNORECASE)
    return kept if len(kept.split()) >= 2 else query


# the countries of the settings page and how people and models write them
COUNTRY = {name: rf"\b(?:{name}|{other})\b" for name, other in {
    "United Kingdom": "uk|(?-i:GB)|britain|british|england|english law", "United States": "(?-i:US)|usa|america|american", "Germany": "german|deutschland",
    "France": "french", "Austria": "austrian", "Switzerland": "swiss", "Netherlands": "dutch|holland", "Spain": "spanish", "Italy": "italian",
    "India": "indian", "Canada": "canadian", "Australia": "australian", "Ireland": "irish", "Poland": "polish"}.items()}
# answers to these differ from country to country
NATIONAL = re.compile(r"\b(?:national|law|laws|legal|statutory|minimum|wage|tax|taxes|public holidays?|holiday entitlement|leave|overtime|notice period)\b",
                      re.IGNORECASE)


def at_home(query: str, typed: str, earlier: str = "") -> str:
    """A model likes to assume the UK or the US. A country nobody typed is taken out, and for rules that differ by
    country the company's own is put in. A country in this message counts before one in an earlier message."""
    home = settings.COUNTRIES[settings.current.country]
    named = next((n for text in (typed, earlier) if (n := [c for c, words in COUNTRY.items() if re.search(words, text, re.IGNORECASE)])), [])
    for country, words in COUNTRY.items():
        if country != home and country not in named:
            query = re.sub(words, "", query, flags=re.IGNORECASE)
    query = re.sub(r"^(?:(?:vs|versus|and|or|in|for)\b\W*)+|(?:\W*\b(?:vs|versus|and|or|in|for))+$", "", " ".join(query.split()), flags=re.IGNORECASE)
    return f"{query} {home}" if not named and NATIONAL.search(query) and not re.search(COUNTRY.get(home, home), query, re.IGNORECASE) else query


# written with a capital or unknown to the word list, and still not a name
NO_NAME = SMALL | set(re.findall(r"\w+", (
    "january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday "
    "sunday christmas easter eur usd gbp chf jpy pln sek nok dkk czk aud cad inr sgd aed brl eu un vat gdpr hr it pdf iso ok pc tv ceo cto cfo "
    "ai api app apps usb wifi wlan vpn seo crm erp faq diy bmi url sms gps led cpu gpu ram ssd nfl nba fifa uefa nato who bip pmi dax nasdaq etf ipo kpi roi b2b saas "
    "bitcoin webinar webinars podcast smartphone laptop online offline website websites email emails startup startups influencer chatbot chatbots "
    "invoice invoices payroll severance reimbursement onboarding parental entitlement internet "
    + " ".join([*settings.COUNTRIES.values(), *settings.LANGUAGES.values()])).lower())) | {
    w for words in COUNTRY.values() for w in re.findall(r"[a-z]{2,}", words.lower())}


def names(queries: list[str], typed: str, fine: list[str], places: bool = False) -> list[str]:
    """Names in planned searches that the person did not yet agree to send, such as a company or a project.

    It goes by how a word looks, never by what is in the documents: asking only about secret names would give them away.
    It rather asks once too often. `places`: a forecast is for a known place, so only unknown words count."""
    skip = {w for f in fine for w in re.findall(r"\w+", f.lower())} | NO_NAME | set(re.findall(r"\w+", settings.current.city.lower()))
    shouting = typed.isupper()
    marked = set() if shouting else {m.lower() for m in re.findall(r"(?<=[\w,;:] )[A-Z][\w-]+|\b[A-Z][a-z]*[A-Z]\w*", typed)}

    def ordinary(word: str) -> bool:
        return any(w in embed.common_words() for w in (word, *(word.removesuffix(end) for end in ("s", "es", "ing", "ment", "ed", "ly")), re.sub("(ies|ing)$", "y", word), re.sub("(ing|ed)$", "e", word)))
    found: list[str] = []
    for query in queries:
        run: list[str] = []
        for i, word in enumerate([*re.findall(r"[^\W_][\w-]*", query), ""]):
            low = word.lower()
            named = len(word) > 1 and not low[0].isdigit() and not set(low.split("-")) <= skip and (
                not all(ordinary(x) for x in low.split("-") if x) or (not places and (low in marked or (i > 0 and word[0].isupper() and not query.isupper()))))
            if named:
                run.append(word)
            elif run:
                found.append(" ".join(run))
                run = []
    return list({f.lower(): f for f in found}.values())


# "is that more than the law asks for": needs the company's side and the outside at once
COMPARE = re.compile(r"\b(?:compar\w*|against|versus|vs|than|(?:too )?(?:low|high)|enough|fair|normal|usual|legal|allowed by law)\b", re.IGNORECASE)


# "why did you not answer that", "i asked 3 questions": about this chat, not about a document or the world
# "when we asked for a better price" and "the last question in the survey" are about work
CHAT = re.compile(r"\b(?:i|we) (?:already |just )?asked (?:you\b|(?:\w+ ){0,3}questions?\b)|\bi (?:already |just )?asked(?: (?:it|this|that|before|earlier|twice|again|already)\b|\W*$)|\bhave (?:you|u)\b.*\b(?:answer\w*|sa(?:y|id)|ignor\w+|skip\w*|told)\b|\b(?:did|didn'?t|were) (?:you|u)\b.*\b(?:answer\w*|g[ai]?ve?|sa(?:y|id)|ignor\w+|miss\w*|"
                  r"skip\w*|find|found|tell|told)\b|\b(?:you|u) (?:said|gave|ignored|missed|skipped|answered|did ?n'?t)\b"
                  r"|\bwhy (?:can|could|did|do|have|are|were)(?: not|n?'?t)? (?:you|u) (?:\w+ )?(?:answer\w*|say|tell\w*|find|check|search\w*|look|show|give|know|ask\w*|help|think|use|read|see|understand|ignor\w+|skip\w*|miss\w*|keep|repeat|do)\b"
                  r"|\b(?:my|the|your) (?:previous|earlier|last|first) (?:question|answer)s?\b(?! (?:in|of|on|from|for|at|by|the|we|they|our)\b)", re.IGNORECASE)


DOUBTS = re.compile(r"\b(?:you|u)(?:'ve|ve| have| had)? (?:just |already |also |earlier |first )?(?:said|told|gave|given|wrote|written|listed|mentioned|claimed|answered)\b(?! no\b)"
                    r"|\byour (?:\w+ )?(?:answer|list|number|reply)\b", re.IGNORECASE)


def about_chat(typed: str) -> tuple[str, str]:
    """A message as (what it asks, what it says about this chat)."""
    all_of_it = clauses(typed)
    chat = [c for c in all_of_it if CHAT.search(c)]
    rest = ", ".join(c for c in all_of_it if c not in chat)
    if not chat:
        return typed, ""
    return (rest if len(topic(rest)) >= 2 else ""), ", ".join(chat)


# "search online for the same": the person wants the web, whatever the documents say
ONLINE = re.compile(r"\b(?:search|look|check|find|google)\b.*\b(?:online|internet|web)\b", re.IGNORECASE)

POINTING = SMALL | set(re.findall(r"\w+", "search look looking up check find google online internet web same thing one "
                                "again now more about results"))


def only_points(typed: str) -> bool:
    """"Search online for the same" has no topic of its own: it points to an earlier question."""
    return bool(ONLINE.search(typed)) and not set(re.findall(r"\w+", typed.lower())) - POINTING


# a "forecast" alone is one of the weather, a forecast of sales is not; nor is the temperature of a server room
WEATHER = re.compile(r"\b(?:weather|rain(?:s|ing|y|fall|coat)?|snow(?:s|ing|y|fall)?|umbrella|wetter|regen(?:schirm|wetter)?)\b|"
                     r"^(?!.*\b(?:right|ideal|best|max\w*|min\w*|allowed|safe|rooms?|servers?|stor(?:e|ed|age)|fridges?|freezers?|ovens?|machines?|body|process|operating)\b).*\btemperatures?\b|^(?!.*\b(?:markets?|sales|revenues?|budget\w*|growth|demand|"
                     r"econom\w*|financ\w*|cash ?flow|prices?|costs?|profits?|earnings|gdp|inflation|stocks?|industry|business|currency|exchange|hiring|headcount|"
                     r"years?|quarter|q[1-4])\b).*\bforecast\b", re.IGNORECASE | re.DOTALL)
DAY = (r"now|today|tonight|tomorrow|this|next|weekend|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|january|february|march|april|may|june|july|august|"
       r"september|october|november|december")
PLACE = re.compile(rf"\b(?:in|for|at)\s+(?!(?:the|a|my|our|{DAY})\b)([^\W\d][\w-]*(?:\s+(?!(?:{DAY}|on|at|and|or|will|is|"
                   r"do|for|in|right)\b)[^\W\d][\w-]*)?)", re.IGNORECASE)


def _ask(url: str, query: str) -> dict:
    try:
        r = httpx.post(f"{url.rstrip('/')}/search", timeout=20, data={
            "q": query, "format": "json", "language": f"{settings.current.language}-{settings.current.country}"})
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise Unavailable(str(exc)) from exc


def forecast(answer: dict, today: date) -> str:
    """An hourly forecast as a few plain lines. Code works out the days: a small model gets them wrong."""
    now = answer["current"]
    lines = [f"Weather in {now['location']['name']} ({now['location']['country_code']}). Now: {now['temperature']['val']:.0f} °C, {now['condition']}."]
    for name, day in (("Today", today), ("Tomorrow", today + timedelta(1)), ("The day after", today + timedelta(2))):
        hours = [f for f in answer["forecasts"] if f["datetime"]["datetime"].startswith(day.isoformat())]
        if hours:
            temps = [f["temperature"]["val"] for f in hours]
            kinds = ", ".join(dict.fromkeys(f["condition"] for f in hours))
            wet = sum(bool(re.search("rain|snow|sleet|shower|drizzle", f["condition"])) for f in hours)
            lines.append(f"{name}, {day:%A %d %B}: {min(temps):.0f} to {max(temps):.0f} °C, {kinds}. "
                         + (f"Rain or snow in {wet} of {len(hours)} hours." if wet else "Dry."))
    return " ".join(lines)


def forecast_for(part: str, passages: list[str]) -> str:
    """The days that were asked about, word for word from the forecast. A small model overlooks them."""
    text = next((p[p.index("Weather in "):] for p in passages if "open-meteo.com" in p and "Weather in " in p), "")
    if not text:
        return ""
    now, *days = re.split(r"(?=Today, |Tomorrow, |The day after, )", text)
    place, _, current = now.partition(". ")
    wanted = [d for d in days if d.startswith("Tomorrow")] if re.search(r"\btom+or+ow\b", part, re.IGNORECASE) else \
        [current, *days[:1]] if re.search(r"\b(today|tonight|now)\b", part, re.IGNORECASE) else [current, *days]
    return " ".join([f"{place}.", *(w.strip() for w in wanted if w.strip())])


def weather(typed: str, env=os.environ) -> list[dict]:
    """A real forecast when the question is about the weather somewhere. Only the place name goes out."""
    if not WEATHER.search(typed) or not env.get("SEARXNG_URL"):
        return []
    named = PLACE.search(typed)
    # "do I need an umbrella tomorrow" means here; "is rain good for a garden" is not about a forecast
    if not named and not re.search(r"\b(weather|forecast|umbrella|today|tonight|tomorrow|now|weekend)\b", typed, re.IGNORECASE):
        return []
    place = named[1] if named else settings.current.city
    try:
        text = forecast(_ask(env["SEARXNG_URL"], f"!openmeteo {place}")["answers"][0], settings.now().date())
    except (Unavailable, KeyError, IndexError, TypeError, ValueError):
        return []  # the ordinary search still runs
    return [{"url": "https://open-meteo.com/", "title": f"Open-Meteo forecast, {place}", "snippet": text}]


def search(query: str, env=os.environ, limit: int = 6) -> list[dict]:
    """The search engines' result list, with their short excerpts."""
    url = env.get("SEARXNG_URL")
    if not url:
        raise Unavailable("web search is not set up")
    try:
        return [{"url": x["url"], "title": x.get("title", "")[:200], "snippet": x.get("content", "")[:500]}
                for x in _ask(url, query)["results"] if x["url"].startswith(("http://", "https://"))][:limit]
    except (KeyError, TypeError, AttributeError) as exc:
        raise Unavailable(str(exc)) from exc


def search_all(queries: list[str], env=os.environ) -> list[dict]:
    """The results of each search in turn: best of each first. One failed search does not lose the others."""
    jobs = [fetch.pool.submit(search, q) for q in queries]
    lists, problem = [], None
    for q, job in zip(queries, jobs):
        try:
            lists.append([{**p, "for": q} for p in job.result(timeout=15)])
        except (Unavailable, TimeoutError) as exc:
            problem = Unavailable(str(exc))
    if not lists and problem:
        raise problem
    mixed = [p for row in itertools.zip_longest(*lists) for p in row if p]
    return list({p["url"]: p for p in reversed(mixed)}.values())[::-1][:9]


def read(question: str, pages: list[dict], keep: int = 8) -> list[str]:
    """The passages that fit best, from the pages themselves and from the search excerpts. Each search gets its share."""
    texts = fetch.read_all([p["url"] for p in pages[:5]])
    asked = list(dict.fromkeys(p.get("for", question) for p in pages))
    out = []
    for q in asked:
        words = {w for w in re.findall(r"\w+", q.lower()) if w not in SMALL}
        found = []
        for p in (p for p in pages if p.get("for", question) == q):
            # a rough cut first, so that a very long page does not slow down the exact ranking
            best = sorted(texts.get(p["url"], []), key=lambda t: -len(words & set(re.findall(r"\w+", t.lower()))))[:6]
            found += [(p, t) for t in [p["snippet"], *best] if t]
        ranked = sorted(zip(embed.scores(q, [f"{p['title']}: {t}" for p, t in found]), found), key=lambda x: -x[0])
        out += [f"(public web page, not about this company: {p['url']}) {p['title']}: {t}" for _, (p, t) in ranked[:keep // len(asked)]]
    return out
