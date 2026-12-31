import pytest

from need2know.access import can_see


@pytest.mark.parametrize("roles, audience, allowed", [
    (set(), "everyone", True),
    (set(), "sales", False),
    (set(), "privileged", False),
    ({"sales"}, "sales", True),
    ({"sales"}, "privileged", False),
    ({"privileged"}, "privileged", True),
    ({"privileged"}, "everyone", True),
    ({"privileged"}, "typo", False),
    ({"privileged"}, "sales", True),
    ({"admin"}, "privileged", True),
    ({"admin"}, "typo", False),
])
def test_who_sees_what(roles, audience, allowed):
    assert can_see(frozenset(roles), audience) is allowed
