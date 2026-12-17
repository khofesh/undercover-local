import threading
from collections.abc import Iterator

import pytest

from agent import service


@pytest.fixture(autouse=True)
def recovery_finishes_within_its_test(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Wait for the service's startup recovery before the test's database goes.

    Starting the service runs recover_with_retry on a thread of its own. A test can
    end while that thread is still reading claims, and it would then fail against the
    next test's database, or work on a claim the next test is using.
    """
    recover = service.recover_with_retry
    finished: list[threading.Event] = []

    def tracked() -> None:
        done = threading.Event()
        finished.append(done)
        try:
            recover()
        finally:
            done.set()

    monkeypatch.setattr(service, "recover_with_retry", tracked)
    yield
    for done in finished:
        assert done.wait(timeout=30), "The service's startup recovery never finished"
