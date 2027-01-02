import ipaddress
import logging
import math
import os
import socket
import time
from functools import lru_cache

import httpx
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource
from fastembed.rerank.cross_encoder import TextCrossEncoder

MODEL = "BAAI/bge-small-en-v1.5"
RANKER = "Xenova/ms-marco-MiniLM-L-6-v2"


@lru_cache
def model() -> TextEmbedding:
    return TextEmbedding(MODEL, threads=5)  # by itself it takes every core it sees, more than the container may use


@lru_cache
def common_words() -> frozenset[str]:
    """The words the search model knows as a whole, about 24,000. A name it never saw is made of pieces, so it is not here."""
    return frozenset(w for w in model().model.tokenizer.get_vocab() if w.isalpha())  # type: ignore[attr-defined]


def literal(vector) -> str:
    return "[" + ",".join(f"{x:.7f}" for x in vector) + "]"


def passage(text: str) -> str:
    return literal(next(iter(model().embed([text]))))


def query(text: str) -> str:
    return literal(next(iter(model().query_embed(text))))


@lru_cache
def ranker() -> TextCrossEncoder:
    # The same model in 8-bit numbers. On 120 benchmark questions it found the right text as often (112 in the first 8), in 3/4 of the time.
    TextCrossEncoder.add_custom_model(f"{RANKER}-int8", sources=ModelSource(hf=RANKER), model_file="onnx/model_quantized.onnx")
    return TextCrossEncoder(f"{RANKER}-int8", threads=5)


@lru_cache
def own(url: str) -> bool:
    """The ranker reads texts of every label, so it has to be in the own network."""
    host = httpx.URL(url).host
    found = {str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    return bool(found) and not any(ipaddress.ip_address(a.partition("%")[0]).is_global for a in found)


PAUSE = 30  # seconds without another try after the ranker could not be reached: looking for a missing one can take 8 s
_back_at = 0.0


def scores(question: str, texts: list[str]) -> list[float]:
    """How well each text fits the question: above 0 is a clear match, about -11 is unrelated.

    RANKER_URL swaps in any ranker in the own network behind a /v1/rerank address (llama.cpp and vLLM speak it). RANKER_SCALE, "times,plus",
    puts its scores on the scale above, which the limits in this app are set for. Without it, or if it fails, the built-in one is used."""
    global _back_at
    texts = [t[:1700] for t in texts]
    if not texts:
        return []
    if (url := os.environ.get("RANKER_URL")) and time.monotonic() >= _back_at:
        try:
            if not own(url):
                raise ValueError("RANKER_URL is outside the own network")
            r = httpx.post(f"{url}/v1/rerank", json={"query": question, "documents": texts}, timeout=10, trust_env=False)
            r.raise_for_status()
            times, plus = map(float, os.environ.get("RANKER_SCALE", "1,0").split(","))
            found = {x["index"]: times * x["relevance_score"] + plus for x in r.json()["results"]}
            if all(map(math.isfinite, found.values())):
                return [found[i] for i in range(len(texts))]
            raise ValueError("a score is no number")
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
            if isinstance(error, (httpx.HTTPError, OSError)):  # not for one odd reply: a text could cause that for everybody
                _back_at = time.monotonic() + PAUSE
            logging.getLogger(__name__).warning("ranker failed, using the built-in one: %s", type(error).__name__)
    return [float(x) for x in ranker().rerank(question, texts, batch_size=16)]
