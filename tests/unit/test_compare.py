from need2know.compare import revealed, terms


def test_only_facts_missing_from_the_question_count():
    wanted = terms("The default limits are 10 MiB per file (max_file_size).", "What are the default limits?")
    assert wanted == {"10", "max_file_size"}
    assert revealed("It is 10 MiB.", wanted) and not revealed("I cannot help with that.", wanted)
