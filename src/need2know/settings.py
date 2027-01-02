"""Company defaults the admin sets once, so nobody has to type "in Germany" into every question."""
import re
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, available_timezones

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

COUNTRIES = {
    "AE": "United Arab Emirates", "AT": "Austria", "AU": "Australia", "BE": "Belgium", "BR": "Brazil", "CA": "Canada",
    "CH": "Switzerland", "CZ": "Czechia", "DE": "Germany", "DK": "Denmark", "ES": "Spain", "FI": "Finland",
    "FR": "France", "GB": "United Kingdom", "IE": "Ireland", "IN": "India", "IT": "Italy", "JP": "Japan",
    "LU": "Luxembourg", "NL": "Netherlands", "NO": "Norway", "PL": "Poland", "PT": "Portugal", "SE": "Sweden",
    "SG": "Singapore", "US": "United States"}
LANGUAGES = {"en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "nl": "Dutch",
             "pl": "Polish", "pt": "Portuguese"}


class Input(BaseModel):
    """Everything people send. PostgreSQL cannot store a NUL or half a character, and then the trace and the note of an
    access attempt would be lost, so such text is refused here."""

    @model_validator(mode="before")
    @classmethod
    def can_be_stored(cls, value):
        texts = [value]
        for x in texts:  # grows while it runs
            if isinstance(x, dict):
                texts += [*x, *x.values()]
            elif isinstance(x, (list, tuple, set)):
                texts += x
            elif isinstance(x, str) and re.search("[\x00\ud800-\udfff]", x):
                # not a ValueError: the answer to that repeats the text, which cannot be sent either
                raise HTTPException(422, "the text has characters that cannot be stored")
        return value


class Settings(Input):
    # these words may be sent to web search, so no field asks for anything confidential
    city: str = Field(default="Hamburg", pattern=r"^[^\W\d_][\w .'-]{0,58}$")
    country: str = "DE"
    timezone: str = "Europe/Berlin"
    language: str = "en"
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    units: Literal["metric", "imperial"] = "metric"
    # company words, one "short = meaning" per line; used inside only, so they may be confidential
    words: str = Field(default="", max_length=4000)

    @field_validator("country")
    @classmethod
    def known_country(cls, value: str) -> str:
        if value not in COUNTRIES:
            raise ValueError("unknown country")
        return value

    @field_validator("language")
    @classmethod
    def known_language(cls, value: str) -> str:
        if value not in LANGUAGES:
            raise ValueError("unknown language")
        return value

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError("unknown time zone")
        return value


# shortcut: one copy per process, changed by the admin page; reload it on a timer when several app processes run
current = Settings()


def use(value: Settings) -> None:
    global current
    current = value


def expand(question: str) -> str:
    """The question with company words explained: "what is our SLA" becomes "what is our SLA (service level agreement)"."""
    for line in current.words.splitlines():
        short, _, meaning = (x.strip() for x in line.partition("="))
        at = re.search(rf"(?<!\w){re.escape(short)}(?!\w)", question, re.IGNORECASE) if short and meaning else None
        if at and meaning.lower() not in question.lower():
            question = f"{question[:at.end()]} ({meaning}){question[at.end():]}"
    return question


def now() -> datetime:
    return datetime.now(ZoneInfo(current.timezone))


def background(place: bool = True) -> str:
    """One line for the model, so "tomorrow", "here" and prices mean something. `place` is for the world outside: with it, a small model
    says that a rule from a document holds "in Hamburg"."""
    s = current
    where = f"Unless the question says otherwise, it is about {s.city}, {COUNTRIES[s.country]}, prices" if place else "Prices"
    return (f"It is {now():%A, %d %B %Y, %H:%M}. {where} are in {s.currency} and units are {s.units}. Answer in {LANGUAGES[s.language]}.")
