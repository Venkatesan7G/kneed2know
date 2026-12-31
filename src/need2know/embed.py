from functools import lru_cache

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


def scores(question: str, texts: list[str]) -> list[float]:
    """How well each text fits the question: above 0 is a clear match, about -11 is unrelated."""
    return [float(x) for x in ranker().rerank(question, [t[:1700] for t in texts], batch_size=16)] if texts else []
