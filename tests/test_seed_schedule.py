import random

from scripts.seed_traffic import schedule


def test_no_spread_sends_everything_at_once():
    assert schedule(random.Random(1), 5, 0) == [0.0] * 5


def test_spread_stays_inside_the_window_in_order():
    times = schedule(random.Random(1), 1000, 600)
    assert len(times) == 1000
    assert times == sorted(times)
    assert 0 <= times[0] and times[-1] <= 600


def test_spread_has_a_rush_hour():
    times = schedule(random.Random(1), 2000, 600)
    rush = sum(300 <= t < 420 for t in times)   # 2 minutes around 60% of the window
    quiet = sum(0 <= t < 120 for t in times)    # first 2 minutes: trickle only
    assert rush > 2 * quiet


def test_same_seed_same_schedule():
    assert schedule(random.Random(7), 50, 60) == schedule(random.Random(7), 50, 60)
