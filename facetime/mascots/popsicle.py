"""This or That: a twin ice pop, one flavour on each side."""
from facetime.mascots.kit import Backdrop, Character, Patch, flipped, line, mirrored, oval

LEMON, BERRY, STICK = "#ffd873", "#ff94bd", "#e8bd86"

_stick = line(0.24, (0.38, 0.6), (0.38, 0.95))
_shine = mirrored((0, -0.62), (0.045, -0.56), (0.045, -0.3), (0, -0.24))

# Day on the left, night on the right.
_night = Patch("#241a63", ((0.5, -1.9), (3.3, -1.9), (3.3, 1.9), (-0.5, 1.9)))
_moon = (Patch("#ffe9a8", oval(1.32, -1.24, 0.25)), Patch("#241a63", oval(1.21, -1.32, 0.22)))
_stars = tuple(Patch("#ffe9a8b0", oval(x, y, size)) for x, y, size in (
    (0.72, -1.5, 0.022), (1.66, -0.72, 0.03), (1.2, -0.62, 0.018), (1.5, -0.1, 0.022), (1.12, 0.42, 0.026),
    (1.62, 0.62, 0.018), (0.6, 1.34, 0.022), (1.3, 1.1, 0.03), (0.1, 1.6, 0.018), (1.66, 1.5, 0.022),
    (2.1, -1.3, 0.026), (2.5, -0.5, 0.02), (2.2, 0.3, 0.03), (2.8, 0.9, 0.024), (2.3, 1.4, 0.02),
    (2.9, -1.1, 0.03)))


def _cloud(x, y, size):
    return Patch("#ffffff1e", tuple((x + a * size, y + b * size) for a, b in mirrored(
        (0, -0.2), (0.16, -0.15), (0.22, -0.04), (0.36, -0.02), (0.38, 0.1), (0, 0.11))))

MASCOT = Character(
    name="Dewey", game="this or that", body=LEMON, shade="#e08a4e", blush="#ff8f7d",
    edge=mirrored((0, -0.72), (0.1, -0.84), (0.42, -0.96), (0.72, -0.82), (0.82, -0.5), (0.82, 0),
                  (0.82, 0.54), (0.72, 0.74), (0.4, 0.78), (0.08, 0.76), (0, 0.7)),
    marks=(Patch(BERRY, ((0, -1.05), (1.05, -1.05), (1.05, 1.05), (0, 1.05))),
           Patch("#fff3cf", tuple((x - 0.64, y) for x, y in _shine)),
           Patch("#ffd0e2", tuple((x + 0.64, y) for x, y in _shine))),
    behind=(Patch(STICK, _stick), Patch(STICK, flipped(_stick))),
    backdrop=Backdrop("#0f6fb5", "#1b82cb", "#5aaee6", (
        _cloud(-1.3, -1.25, 1.0), _cloud(-1.42, 0.75, 0.8), _cloud(-0.4, -1.5, 0.6), _cloud(-2.4, -0.4, 1.2),
        _cloud(-2.3, 1.2, 0.9), _night, *_moon, *_stars)),
    voice="ujcXHLWtGPYXnqBoMBgg", volume=3.5,  # Sheldon
)
