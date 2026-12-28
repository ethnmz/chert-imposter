"""How things on the tile move: quickly at first, then gliding to a stop.

Nothing overshoots, wobbles or squashes. `Glide` is the one kind of movement
used for everything: it sets off at once, arrives softly and never goes past.
Each step takes the time that has passed, so it looks the same at any frame rate.
"""
import math


class Glide:
    """A value on its way to a target. `quick` is how fast: it is about nine
    tenths of the way there after 3.9 / quick seconds."""

    def __init__(self, value: float, quick: float):
        self.value, self.speed, self.quick = value, 0.0, quick

    def step(self, target: float, dt: float, quick: float | None = None) -> float:
        # A critically damped spring, worked out exactly: steady however long `dt` is.
        quick = quick or self.quick
        off = self.value - target
        push = self.speed + quick * off
        fade = math.exp(-quick * dt)
        self.value = target + (off + push * dt) * fade
        self.speed = (self.speed - quick * push * dt) * fade
        return self.value

    def jump(self, value: float) -> None:
        self.value, self.speed = value, 0.0


def ease(amount: float) -> float:
    """0 to 1, slow at both ends."""
    amount = min(1.0, max(0.0, amount))
    return amount * amount * (3.0 - 2.0 * amount)


def ramp(value: float, target: float, dt: float, seconds: float) -> float:
    """`value` moved evenly towards `target`, 0 to 1 taking `seconds`."""
    step = dt / seconds
    return min(target, value + step) if target > value else max(target, value - step)


def mix(a: float, b: float, share: float) -> float:
    return a + (b - a) * share


def dice(number: float, salt: float = 0.0) -> float:
    """A fixed, scattered number from 0 to 1 for each whole `number`: the same
    every time, so the mascot's "random" habits can be tested."""
    return (math.sin(number * 12.9898 + salt * 78.233) * 43758.5453) % 1.0
