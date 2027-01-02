import pytest

from need2know import models
from need2know.models import Unavailable, route, strictest

BOTH = {"LOCAL_MODEL_URL": "http://l", "LOCAL_MODEL": "l", "EXTERNAL_MODEL_URL": "http://e", "EXTERNAL_MODEL": "e"}


def test_strictest_label_wins_and_unknown_is_strict():
    assert strictest(["public", "internal"]) == "internal"
    assert strictest(["restricted", "internal"]) == "restricted"
    assert strictest(["internal", "wall:deal"]) == "wall:deal"


@pytest.mark.parametrize("label,name", [("public", "e"), ("internal", "e"), ("restricted", "l"), ("wall:x", "l"),
                                        ("Internal", "l")])
def test_only_low_labels_leave_the_company(label, name):
    assert route(label, BOTH).name == name


def test_no_local_model_means_refusal_not_external():
    with pytest.raises(Unavailable):
        route("restricted", {"EXTERNAL_MODEL_URL": "http://e", "EXTERNAL_MODEL": "e"})


def test_only_a_model_on_another_server_counts_as_external():
    outside = models.Model("http://e", "e")
    assert models.where(outside, BOTH) == "external"
    assert models.where(outside, {**BOTH, "LOCAL_MODEL_URL": "http://e"}) == "local"  # the stand-in of start.sh
