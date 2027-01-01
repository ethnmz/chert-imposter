"""This or That: a twin ice pop, one flavour on each side."""
from facetime.mascots.kit import Character, Patch, flipped, line, mirrored

LEMON, BERRY, STICK = "#ffd873", "#ff94bd", "#e8bd86"

_stick = line(0.24, (0.38, 0.6), (0.38, 0.95))
_shine = mirrored((0, -0.62), (0.045, -0.56), (0.045, -0.3), (0, -0.24))

MASCOT = Character(
    name="Dewey", game="this or that", body=LEMON, shade="#e08a4e", blush="#ff8f7d",
    edge=mirrored((0, -0.72), (0.1, -0.84), (0.42, -0.96), (0.72, -0.82), (0.82, -0.5), (0.82, 0),
                  (0.82, 0.54), (0.72, 0.74), (0.4, 0.78), (0.08, 0.76), (0, 0.7)),
    marks=(Patch(BERRY, ((0, -1.05), (1.05, -1.05), (1.05, 1.05), (0, 1.05))),
           Patch("#fff3cf", tuple((x - 0.64, y) for x, y in _shine)),
           Patch("#ffd0e2", tuple((x + 0.64, y) for x, y in _shine))),
    behind=(Patch(STICK, _stick), Patch(STICK, flipped(_stick))),
)
