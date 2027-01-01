"""Would You Rather: a shrimp, curled up like a question mark."""
from facetime.mascots.kit import Backdrop, Character, Patch, line, oval, smooth

FLESH, BAND, DEEP = "#ff9e85", "#ffc9b6", "#f4745f"

# Down her back and round under her, each ring of her tail smaller: (x, y, size).
_tail = ((-0.08, 0.58, 0.36), (0.22, 0.68, 0.33), (0.5, 0.62, 0.29), (0.73, 0.44, 0.245),
         (0.86, 0.21, 0.2), (0.9, 0.0, 0.155))


def _leg(x, y):
    return Patch(DEEP, line(0.12, (x, y), (x - 0.06, y + 0.24), tip=0.07))


# Under the sea: bubbles, and weed along the bottom.
_bubbles = tuple(Patch(colour, oval(x + off * size, y - off * size, size * part)) for x, y, size in (
    (-1.45, -1.2, 0.16), (-1.2, -0.85, 0.07), (-1.5, 0.1, 0.1), (1.4, -1.3, 0.1), (1.5, -0.8, 0.17),
    (1.3, 0.85, 0.08), (-0.5, -1.5, 0.08), (0.6, -1.55, 0.06), (1.55, 0.3, 0.06), (-2.3, -0.6, 0.2),
    (-2.7, 0.4, 0.1), (2.3, -1.2, 0.12), (2.6, 0.0, 0.2), (2.1, 0.7, 0.08))
    for colour, off, part in (("#ffffff22", 0, 1.0), ("#ffffff55", -0.38, 0.2)))
_weed = tuple(Patch("#00000024", line(0.17, (x, 1.95), (x - 0.1, 1.95 - tall * 0.35),
                                      (x + 0.1, 1.95 - tall * 0.7), (x, 1.95 - tall), tip=0.04))
              for x, tall in ((-2.9, 1.3), (-2.5, 0.9), (-2.1, 1.1), (-1.6, 1.0), (-1.3, 0.65), (1.25, 0.6),
                              (1.55, 1.05), (2.0, 0.8), (2.4, 1.3), (2.9, 0.9)))

MASCOT = Character(
    name="Scampi", game="would you rather", body=FLESH, shade="#e0604f", blush="#ff6f69",
    edge=smooth((-0.12, -0.84), (0.3, -0.76), (0.6, -0.42), (0.66, 0.04), (0.5, 0.42), (0.12, 0.64),
                (-0.34, 0.62), (-0.7, 0.36), (-0.86, -0.08), (-0.76, -0.52), (-0.48, -0.78)),
    face=(-0.1, -0.12, 0.92),
    behind=(
        # Feelers, swept back over her head.
        Patch(DEEP, line(0.07, (-0.3, -0.7), (-0.46, -0.96), (-0.7, -0.86), (-0.86, -0.64), tip=0.035)),
        Patch(DEEP, line(0.07, (0.0, -0.7), (0.12, -1.0), (0.44, -0.98), (0.68, -0.76), tip=0.035)),
        _leg(-0.62, 0.42), _leg(-0.42, 0.55), _leg(-0.22, 0.72),
        # The fan at the end of her tail.
        Patch(DEEP, smooth((0.88, -0.02), (0.7, -0.24), (0.72, -0.42), (0.86, -0.38), (0.94, -0.1))),
        Patch(DEEP, smooth((0.88, -0.04), (0.98, -0.32), (1.06, -0.34), (1.1, -0.2), (1.0, -0.02))),
        Patch(FLESH, smooth((0.84, -0.02), (0.83, -0.34), (0.92, -0.5), (1.0, -0.34), (0.97, -0.02))),
        *(Patch(BAND if ring % 2 else FLESH, oval(x, y, size))
          for ring, (x, y, size) in reversed(list(enumerate(_tail)))),
    ),
    sway=1.5,
    backdrop=Backdrop("#045a66", "#0b7f8a", "#45aeb5", _bubbles + _weed),
    voice="fBD19tfE58bkETeiwUoC", volume=0.5,  # Little Dude
)
