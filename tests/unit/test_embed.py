import httpx
import pytest

from need2know import embed


@pytest.fixture
def builtin(monkeypatch):
    monkeypatch.setenv("RANKER_URL", "http://ranker")
    monkeypatch.setenv("RANKER_SCALE", "5.5,-12")
    monkeypatch.setattr(embed, "own", lambda url: True)
    monkeypatch.setattr(embed, "ranker", lambda: type("R", (), {"rerank": lambda self, q, texts, batch_size: [7] * len(texts)})())


@pytest.fixture(autouse=True)
def ready(monkeypatch):
    monkeypatch.setattr(embed, "_back_at", 0.0)


def answers(monkeypatch, status, body):
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(status, json=body, request=httpx.Request("POST", url)))


def test_another_ranker_is_put_on_the_same_scale_and_in_the_order_of_the_texts(builtin, monkeypatch):
    answers(monkeypatch, 200, {"results": [{"index": 1, "relevance_score": 2.0}, {"index": 0, "relevance_score": 0.0}]})
    assert embed.scores("q", ["a", "b"]) == [-12.0, -1.0]


@pytest.mark.parametrize("status, body", [(503, {}), (200, {}), (200, {"results": [{"index": 0, "relevance_score": 1}]}), (200, {"results": [{"index": 0, "relevance_score": None}]}),
                                          (200, []), (200, {"results": [{"index": i, "relevance_score": 10 ** 400} for i in (0, 1)]})])
def test_a_ranker_that_fails_is_replaced_by_the_built_in_one(builtin, monkeypatch, status, body):
    answers(monkeypatch, status, body)
    assert embed.scores("q", ["a", "b"]) == [7.0, 7.0]


def test_a_score_that_is_no_number(builtin, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(200, text='{"results": [{"index": 0, "relevance_score": NaN}, {"index": 1, "relevance_score": 1}]}', request=httpx.Request("POST", url)))
    assert embed.scores("q", ["a", "b"]) == [7.0, 7.0]


def test_texts_never_go_to_a_ranker_outside(monkeypatch):
    sent = []
    monkeypatch.setenv("RANKER_URL", "http://8.8.8.8")
    monkeypatch.setattr(embed, "ranker", lambda: type("R", (), {"rerank": lambda self, q, texts, batch_size: [7] * len(texts)})())
    monkeypatch.setattr(httpx, "post", lambda *a, **k: sent.append(a))
    assert embed.scores("q", ["secret"]) == [7.0] and not sent and embed.own("http://127.0.0.1:8790")


def test_a_missing_ranker_is_not_looked_for_on_every_search(builtin, monkeypatch):
    tried = []

    def gone(url, **k):
        tried.append(url)
        raise httpx.ConnectError("gone")
    monkeypatch.setattr(httpx, "post", gone)
    assert [embed.scores("q", ["a"]) for _ in range(5)] == [[7.0]] * 5 and len(tried) == 1
    monkeypatch.setattr(embed, "_back_at", 0.0)  # the pause is over
    embed.scores("q", ["a"])
    assert len(tried) == 2
