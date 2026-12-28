"""How things on the tile move (facetime.motion)."""
import pytest

from facetime import motion
from facetime.motion import Glide


def run(glide, target, seconds, dt=1 / 30):
    return [glide.step(target, dt) for _ in range(round(seconds / dt))]


def test_it_sets_off_at_once_arrives_softly_and_never_goes_past():
    path = run(Glide(0.0, 7.5), 1.0, 3.0)
    assert path == sorted(path) and max(path) <= 1.0
    assert path[8] > 0.55 and path[-1] == pytest.approx(1.0, abs=0.001)


@pytest.mark.parametrize("dt", [1 / 240, 1 / 60, 1 / 10])
def test_it_is_in_the_same_place_whatever_the_frame_rate(dt):
    assert run(Glide(0.0, 7.5), 1.0, 0.5, dt)[-1] == pytest.approx(
        run(Glide(0.0, 7.5), 1.0, 0.5, 1 / 1000)[-1], abs=0.001)


def test_a_change_of_target_on_the_way_does_not_jerk():
    glide = Glide(0.0, 8.0)
    path = run(glide, 1.0, 0.2) + run(glide, -1.0, 1.0)
    steps = [b - a for a, b in zip(path, path[1:])]
    assert max(abs(b - a) for a, b in zip(steps, steps[1:])) < 0.13


def test_ramp_arrives_on_time_and_stops_there():
    value, steps = 0.0, 0
    while value < 1.0:
        value, steps = motion.ramp(value, 1.0, 0.1, 0.5), steps + 1
    assert steps in (5, 6) and motion.ramp(1.0, 1.0, 0.1, 0.5) == 1.0
    assert motion.ramp(1.0, 0.0, 0.1, 0.5) == pytest.approx(0.8)
