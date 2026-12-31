from need2know.adapters.enterprise_rag import PEOPLE, split, teams_of, visible


def test_split_keeps_all_text_within_size():
    text = "a" * 4000 + "\nshort\n" + "b\n" * 900
    pieces = split(text)
    assert "".join(pieces) == text and max(map(len, pieces)) <= 1500


def test_no_employee_sees_everything():
    containers = {f"jira:group-{i}" for i in range(60)}
    assert all(visible(i, containers) < containers for i in range(PEOPLE))
    assert all(teams_of(c) for c in containers)
