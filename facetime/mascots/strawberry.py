"""Kiss, Marry, Kill: a strawberry shaped like a heart."""
from facetime.mascots.kit import Backdrop, Character, Patch, mirrored, oval, smooth, strewn

RED, SEED, LEAF, STEM = "#ff7389", "#ffe08a", "#6fd08c", "#4fb572"

_seeds = [(0.0, -0.52), (0.42, -0.5), (0.76, -0.28), (0.74, 0.12), (0.5, 0.45), (0.22, 0.7)]

# Hearts.
_heart = Patch("#ffffff1c", mirrored((0, -0.09), (0.08, -0.16), (0.17, -0.1), (0.13, 0.03), (0, 0.16)))

MASCOT = Character(
    name="Smooch", game="kiss marry kill", body=RED, shade="#d42f56", blush="#ffa3a0",
    edge=mirrored((0, -0.66), (0.42, -0.8), (0.84, -0.54), (0.9, -0.06), (0.62, 0.46),
                  (0.24, 0.82), (0, 0.92)),
    face=(0.0, -0.1, 0.95),
    marks=tuple(Patch(SEED, oval(side * x, y, 0.028, 0.045))
                for x, y in _seeds for side in ((1, -1) if x else (1,))),
    front=(
        Patch(STEM, smooth((-0.05, -0.72), (-0.03, -1.02), (0.1, -1.08), (0.13, -1.0), (0.06, -0.72))),
        Patch(LEAF, smooth((0.0, -0.84), (0.34, -0.9), (0.66, -0.74), (0.36, -0.66), (0.04, -0.68))),
        Patch(LEAF, smooth((0.0, -0.84), (-0.34, -0.9), (-0.66, -0.74), (-0.36, -0.66), (-0.04, -0.68))),
        Patch(LEAF, smooth((-0.17, -0.82), (0.17, -0.82), (0.13, -0.58), (0.0, -0.42), (-0.13, -0.58))),
    ),
    backdrop=Backdrop("#6d1459", "#932476", "#b9509d", strewn(_heart)),
    voice="gE0owC0H9C8SzfDyIUtB",  # Ivanna
)
