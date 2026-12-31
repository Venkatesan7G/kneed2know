import os

# Only inside the tests container: a plain `pytest` in the repo must not collect these.
if "GATEWAY" not in os.environ:
    collect_ignore_glob = ["*"]
else:
    import pytest
    import stubs
    from harness import MAIN, NOFGA, SMTP, http, uid, wait

    def up(url):
        try:
            return http.get(url + "/health").status_code == 200
        except Exception:
            return False

    def pytest_sessionstart(session):
        stubs.start()
        for url in MAIN, NOFGA, SMTP:
            if not wait(lambda: up(url), 180, 0.5):
                pytest.exit(f"{url} did not become healthy", returncode=3)

    @pytest.fixture
    def alice():
        return uid("alice-")

    @pytest.fixture
    def bob():
        return uid("bob-")

    @pytest.fixture(autouse=True)
    def mail_works():
        yield
        stubs.mail.mode = "ok"

    def pytest_terminal_summary(terminalreporter):
        import sweep
        terminalreporter.write_line(sweep.summary)
