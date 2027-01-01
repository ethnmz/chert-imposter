"""Who's Most Likely To: a bucket of popcorn, here for the drama."""
from facetime.mascots.kit import Backdrop, Character, Patch, oval

CREAM, STRIPE, CORN, BUTTER = "#fff4e2", "#ff7d80", "#fff0c4", "#ffd978"


def _kernel(x, y, size, colour=CORN):
    """One popped piece: three puffs."""
    return (Patch(colour, oval(x - 0.1 * size, y + 0.03 * size, 0.13 * size)),
            Patch(colour, oval(x + 0.11 * size, y + 0.02 * size, 0.13 * size)),
            Patch(colour, oval(x, y - 0.09 * size, 0.14 * size)))


def _stripe(top, foot):
    """From the bucket's rim to its foot, narrower at the foot."""
    return Patch(STRIPE, ((top[0], -0.7), (top[1], -0.7), (foot[1], 0.95), (foot[0], 0.95)))


# A theatre curtain.
_folds = tuple(Patch(colour, ((x, -1.9), (x + wide, -1.9), (x + wide, 1.9), (x, 1.9)))
               for fold in range(-8, 8) for x, wide, colour in (
                   (fold * 0.45, 0.16, "#00000026"), (fold * 0.45 + 0.27, 0.07, "#ffffff14")))

MASCOT = Character(
    name="Poppins", game="most likely to", body=CREAM, shade="#dba98a", blush="#ffa39a",
    edge=((-0.86, -0.52), (-0.8, -0.58), (0.8, -0.58), (0.86, -0.52), (0.71, 0.72), (0.69, 0.79),
          (0.65, 0.84), (0.58, 0.87), (0.4, 0.91), (0.2, 0.93), (0, 0.935), (-0.2, 0.93), (-0.4, 0.91),
          (-0.58, 0.87), (-0.65, 0.84), (-0.69, 0.79), (-0.71, 0.72)),
    face=(0.0, 0.05, 0.92),
    marks=(_stripe((-0.9, -0.64), (-0.75, -0.52)), _stripe((-0.4, -0.16), (-0.31, -0.12)),
           _stripe((0.16, 0.4), (0.12, 0.31)), _stripe((0.64, 0.9), (0.52, 0.75))),
    behind=(*_kernel(-0.24, -0.86, 1.15), *_kernel(0.2, -0.87, 1.2, BUTTER),
            *_kernel(-0.62, -0.68, 1.1, BUTTER), *_kernel(0.62, -0.68, 1.1),
            *_kernel(-0.3, -0.66, 1.2), *_kernel(0.3, -0.66, 1.2), *_kernel(0.0, -0.72, 1.2, BUTTER)),
    sway=1.0,
    backdrop=Backdrop("#861322", "#b02335", "#d4586a", _folds),
    voice="Q1QcmfZPmFDVUWmzASdy", volume=-0.5,  # Matt
)
