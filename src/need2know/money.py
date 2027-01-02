"""Currency conversion by code. Only the public rate table is fetched: the amount, which may be confidential, stays here."""
import re
from typing import NamedTuple

from need2know import fetch, web
from need2know.models import Unavailable

RATES = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
NAMES = {"EUR": "euros?|€", "USD": r"us[- ]?dollars?|dollars?|us\$|\$", "GBP": "pounds?|sterling|£", "CHF": "swiss francs?|francs?|franken", "JPY": "yen|¥",
         "PLN": "zloty|złoty", "INR": "rupees?|₹", "SEK": "swedish kron(?:a|or)", "NOK": "norwegian kroner?", "DKK": "danish kroner?", "CZK": "czech korun(?:a|y)",
         "CAD": r"canadian dollars?|ca\$", "AUD": r"australian dollars?|au\$", "CNY": "yuan|renminbi", "SGD": "singapore dollars?", "BRL": "reais|brazilian real",
         "TRY": "turkish lira", "HUF": "forint"}
# the longer names first, so that "canadian dollars" is not read as "dollars"
ANY = "|".join(sorted((f"(?:{code}|{names})" for code, names in NAMES.items()), key=len, reverse=True))
ANY = "|".join(x for code in ("CAD", "AUD", "SGD") for x in (f"(?:{code}|{NAMES[code]})",)) + "|" + ANY
ANY = ANY.replace("TRY|", "(?-i:TRY)|")  # "to try" is not Turkish money
BIG = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mio": 1e6, "million": 1e6, "millions": 1e6, "bn": 1e9, "billion": 1e9}
NUMBER = r"(\d{1,3}(?:[.,\s]\d{3}){1,6}(?:[.,]\d{1,9})?|\d{1,18}(?:[.,]\d{1,9})?)\s*(thousand|millions?|mio|billion|bn|m|k)?"
AMOUNT = re.compile(rf"(?<![\w.,]){NUMBER}\s*({ANY})(?![a-z])|(?<!\w)({ANY})\s*{NUMBER}\b(?!%)", re.IGNORECASE)
TARGET = re.compile(rf"\b(?:in|to|into|as)\s+(?:the\s+)?({ANY})(?![a-z])", re.IGNORECASE)
# what makes it a request to convert: "convert", "how much", or the amount right before the target
ASKED = re.compile(r"\bconver\w*|\bhow much\b", re.IGNORECASE)
NEXT_TO = re.compile(rf"(?:(?:{ANY})|{NUMBER}|\b(?:it|that|this|those|them|these))(?:\s+(?:be|worth|now))?\s+(?:in|to|into|as)\s+(?:the\s+)?(?:{ANY})(?![a-z])",
                     re.IGNORECASE)
YES_NO = re.compile(r"\W*(?:(?:and|so|but|ok)\s+)?(?:do|does|did|is|are|was|were|has|have|had|must|should|may|will)\b", re.IGNORECASE)
# "who approves transfers of 5,000 EUR to USD accounts", "can I change 100 USD to EUR at reception": about a rule, not about a rate
RULE = re.compile(r"\W*(?:(?:and|so|but|ok)\s+)?(?:who|why|where|when|(?:can|may|could|should|must|do|does|did) (?:i|we|they)|am i|are we)\b", re.IGNORECASE)
MEANT = re.compile(r"\b(?:it|that|this|those|them|these)\b|\bconver\w*\b", re.IGNORECASE)


class Amount(NamedTuple):
    text: str
    value: float
    currency: str


def code_of(name: str) -> str:
    for code in ("CAD", "AUD", "SGD", *NAMES):
        if re.fullmatch(f"{code}|{NAMES[code]}", name.strip(), re.IGNORECASE):
            return code
    raise ValueError(name)


def number(text: str) -> float:
    """"240,000", "4.5", "4,5" and "1.250.000,50": a last group of three digits after a separator means thousands."""
    text = re.sub(r"\s", "", text)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", text):
        return float(re.sub(r"[.,]", "", text))
    whole, _, rest = text.rpartition("," if text.rfind(",") > text.rfind(".") else ".")
    return float(f"{re.sub(r'[.,]', '', whole)}.{rest}") if whole else float(text)


def amounts(text: str) -> list[Amount]:
    out = []
    for m in AMOUNT.finditer(text):
        digits, big, name = (m[1], m[2], m[3]) if m[1] else (m[5], m[6], m[4])
        out.append(Amount(" ".join(m[0].split()), number(digits) * BIG.get((big or "").lower(), 1), code_of(name)))
    return list(dict.fromkeys(out))[:5]


def wanted(typed: str, last_question: str, last_answer: str) -> tuple[list[Amount], str] | None:
    """What to convert into what: an amount in this message, or the ones in the last answer if the message points to it."""
    def words(text: str) -> set[str]:
        return set(re.findall(r"[^\W\d]{5,}", text.lower()))
    for clause in web.SPLIT.split(typed):
        targets = [code_of(m[1]) for m in TARGET.finditer(clause)]
        if not targets or RULE.match(clause) or (YES_NO.match(clause) and not ASKED.search(clause)):
            continue
        found = [a for a in amounts(clause) or amounts(typed) if a.currency != targets[-1]]
        if found and not (ASKED.search(clause) or NEXT_TO.search(clause)):
            continue
        if not found and (MEANT.search(clause) or words(clause) & words(last_question)):
            found = [a for a in amounts(last_answer) if a.currency != targets[-1]]
        if found:
            return found, targets[-1]
    return None


def rates() -> tuple[str, dict[str, float]]:
    """The day and how much one euro was worth."""
    try:
        table = fetch.get(RATES, ("text/xml", "application/xml"))
        day = re.search(r"time=['\"](\d{4}-\d\d-\d\d)", table)
        found = {c: float(r) for c, r in re.findall(r"currency=['\"]([A-Z]{3})['\"]\s+rate=['\"]([\d.]+)", table)}
    except Exception as exc:  # network, status, format: without a rate there is no answer
        raise Unavailable(str(exc)) from exc
    if not day or not found:
        raise Unavailable("no rates in the table")
    return day[1], {"EUR": 1.0, **found}


def shown(value: float) -> str:
    for size, name in ((1e9, " billion"), (1e6, " million")):
        if value >= size:
            return f"{value / size:,.2f}{name}"
    return f"{value:,.2f}" if value < 1000 else f"{value:,.0f}"


def convert(found: list[Amount], target: str) -> str:
    day, table = rates()
    lines = []
    for a in found:
        if a.currency not in table or target not in table:
            raise Unavailable("no rate for this currency")
        lines.append(f"{a.text} is about {shown(a.value * table[target] / table[a.currency])} {target}.")
    used = ", ".join(f"1 {c} = {table[target] / table[c]:.4f} {target}" for c in dict.fromkeys(a.currency for a in found))
    return "\n".join([*lines, f"Rate: {used}, European Central Bank reference rate of {day}. A bank will charge a slightly different one."])
