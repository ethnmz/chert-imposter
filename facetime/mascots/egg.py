"""Trivia: an egghead, with round glasses and a graduate's cap."""
from facetime.mascots.kit import Backdrop, Character, Patch, line, mirrored, oval, strewn

SHELL, FRAME, LENS, CAP, TASSEL = "#ffd9b0", "#8a5a3c", "#fff6e6", "#8f5be8", "#ffd166"

# Question marks.
_ask = (Patch("#ffffff1c", line(0.07, (-0.1, -0.1), (0, -0.19), (0.1, -0.1), (0.02, 0.0), (0, 0.09))),
        Patch("#ffffff1c", oval(0, 0.2, 0.045)))

MASCOT = Character(
    name="Professor Egg", game="trivia", body=SHELL, shade="#d08f5c", blush="#ff9f8f",
    edge=mirrored((0, -0.92), (0.4, -0.78), (0.68, -0.4), (0.82, 0.08), (0.78, 0.5), (0.5, 0.82),
                  (0, 0.94)),
    face=(0.0, 0.02, 0.95),
    marks=tuple(Patch("#f0b987", oval(x, y, size)) for x, y, size in (
        (-0.62, 0.52, 0.03), (-0.5, 0.64, 0.02), (0.6, 0.56, 0.028), (0.47, 0.68, 0.02),
        (-0.44, -0.36, 0.022), (0.5, -0.3, 0.025))),
    painted=(Patch(FRAME, line(0.05, (-0.1, 0.0), (0, -0.03), (0.1, 0.0))),
             Patch(FRAME, oval(-0.29, 0.02, 0.255)), Patch(FRAME, oval(0.29, 0.02, 0.255)),
             Patch(LENS, oval(-0.29, 0.02, 0.21)), Patch(LENS, oval(0.29, 0.02, 0.21))),
    front=(Patch("#7443c9", ((-0.4, -0.82), (0.4, -0.82), (0.43, -0.58), (0.22, -0.52), (0, -0.5),
                             (-0.22, -0.52), (-0.43, -0.58))),
           Patch(CAP, ((0, -1.1), (0.76, -0.86), (0, -0.64), (-0.76, -0.86))),
           Patch(TASSEL, line(0.04, (0, -0.87), (0.4, -0.84), (0.6, -0.74), (0.62, -0.5))),
           Patch(TASSEL, oval(0.62, -0.46, 0.055, 0.09))),
    backdrop=Backdrop("#3a12a8", "#5527cf", "#8560ea", strewn(*_ask)),
    voice="SDARFhQygpPvpLh7Ad1B", volume=5.0,  # Odd Todd
)
