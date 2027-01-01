"""How Well Do You Know Me: half an avocado, who knows the other half by heart."""
from facetime.mascots.kit import Backdrop, Character, Patch, mirrored

FLESH, RIM, SKIN, STONE = "#e6f08f", "#b5d957", "#4f9e4b", "#c98552"

_half = ((0, -0.98), (0.3, -0.9), (0.5, -0.56), (0.74, -0.12), (0.84, 0.32), (0.66, 0.74), (0, 0.94))


def _inside(share):
    return mirrored(*((x * share, y * share) for x, y in _half))


# Slanted stripes, like wrapping paper.
_stripes = tuple(Patch("#ffffff12", ((x, 1.9), (x + 0.22, 1.9), (x + 2.42, -1.9), (x + 2.2, -1.9)))
                 for x in (step * 0.5 - 5.6 for step in range(18)))

MASCOT = Character(
    name="Avi", game="how well do you know me", body=FLESH, shade="#9dbb3f", blush="#ffab8f",
    edge=mirrored(*_half),
    face=(0.0, -0.12, 0.9),
    marks=(Patch(SKIN, _inside(1.1)), Patch(RIM, _inside(0.93)), Patch(FLESH, _inside(0.85)),
           # Her stone is a heart, under her smile.
           Patch(STONE, mirrored((0, 0.5), (0.07, 0.44), (0.17, 0.43), (0.23, 0.52), (0.17, 0.64),
                                 (0.06, 0.75), (0, 0.79)))),
    backdrop=Backdrop("#99400f", "#bb5519", "#dd8a52", _stripes),
    voice="Whez8hBysHW6IVGRgjGA", volume=4.0,  # Killian
)
