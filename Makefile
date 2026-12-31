.PHONY: check
check: .venv
	.venv/bin/ruff check .
	.venv/bin/mypy src
	.venv/bin/pytest -q

.venv: pyproject.toml
	python3 -m venv .venv && .venv/bin/pip install -q -e '.[dev]' && touch .venv
