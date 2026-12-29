import pytest

from casedesk.http.limits import RateLimit


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def test_up_to_the_limit_then_a_wait(clock: Clock) -> None:
    limit = RateLimit(3, 60, clock=clock)
    assert [limit.take("a") for _ in range(4)] == [None, None, None, 60]
    clock.now += 45.5
    assert limit.take("a") == 15  # rounded up, so that waiting this long is enough
    clock.now += 14.5
    assert limit.take("a") is None


def test_room_comes_back_one_request_at_a_time(clock: Clock) -> None:
    limit = RateLimit(2, 60, clock=clock)
    assert limit.take("a") is None
    clock.now += 30
    assert limit.take("a") is None
    clock.now += 30
    assert [limit.take("a") for _ in range(2)] == [None, 30]


def test_no_double_burst_at_the_turn_of_a_minute(clock: Clock) -> None:
    limit = RateLimit(60, 60, clock=clock)
    clock.now = 59
    assert [limit.take("a") for _ in range(60)] == [None] * 60
    clock.now = 61
    assert limit.take("a") == 58


def test_refused_requests_do_not_make_the_wait_longer(clock: Clock) -> None:
    limit = RateLimit(1, 60, clock=clock)
    limit.take("a")
    for _ in range(59):
        clock.now += 1
        assert limit.take("a") is not None
    clock.now += 1
    assert limit.take("a") is None


def test_each_key_has_its_own_limit(clock: Clock) -> None:
    limit = RateLimit(1, 60, clock=clock)
    assert limit.take("a") is None
    assert limit.take("b") is None
    assert limit.take("a") == 60


def test_keys_that_are_no_longer_used_are_forgotten(clock: Clock) -> None:
    limit = RateLimit(1, 60, clock=clock)
    for n in range(1000):
        limit.take(str(n))
    assert len(limit) == 1000
    clock.now += 59
    limit.take("still here")
    clock.now += 2
    limit.take("new")
    assert len(limit) == 2
    assert limit.take("still here") == 58
