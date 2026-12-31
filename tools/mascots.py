"""See the mascots without a call: a picture of all of them, or one of them moving.

    python -m tools.mascots                      # docs/mascots.png: everyone, in several moods
    python -m tools.mascots shrimp               # shrimp.gif: talking, icons, countdown, a win
    python -m tools.mascots shrimp out.gif       # the same, somewhere else
    python -m tools.mascots --export             # assets/mascots: pictures of everyone for the site
"""
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw

from facetime import visualizer
from facetime.look import ACCENT, INK, PANEL, font
from facetime.mascot import AWAY, FACES, Mascot, draw
from facetime.mascots import CAST
from facetime.visualizer import FPS, HEIGHT, MIDDLE, WIDTH, Scene

SIDE = (WIDTH - HEIGHT) // 2
SQUARE = (SIDE, 0, SIDE + HEIGHT, HEIGHT)  # what a group call shows of the tile
CELL = 200

# How she looks in each column of the sheet.
COLUMNS = {
    "at rest": {},
    "talking": {"voice": 0.8},
    "laughing": {"look": FACES["laughing"][0]},
    "suspicious": {"look": FACES["suspicious"][0]},
    "surprised": {"look": FACES["surprised"][0]},
    "icon": {"icon": "question", "grown": 1.0, "turn": -AWAY},
    "win": {"look": FACES["happy"][1], "party": 1.0, "tumble": -13.0},
    "in the corner": {"size": visualizer.SMALL},
}


def sheet() -> Image.Image:
    """Everyone down the side, their moods across."""
    left, top = 330, 50
    page = Image.new("RGB", (left + CELL * len(COLUMNS), top + CELL * len(CAST)), PANEL)
    pen, painter = ImageDraw.Draw(page), visualizer.Painter()
    for column, title in enumerate(COLUMNS):
        pen.text((left + CELL * (column + 0.5), top / 2), title, font=font(22), fill=INK, anchor="mm")
    for row, (file, who) in enumerate(CAST.items()):
        y = top + CELL * row
        pen.text((24, y + 70), who.name, font=font(34), fill=INK, anchor="lm")
        pen.text((24, y + 108), who.game, font=font(20), fill=ACCENT, anchor="lm")
        pen.text((24, y + 136), f"{file}.py", font=font(18), fill="#9db4ee", anchor="lm")
        for column, how in enumerate(COLUMNS.values()):
            data = painter.picture(Mascot(*MIDDLE, moment=1.0, who=who, **how))
            tile = Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB").crop(SQUARE)
            page.paste(tile.resize((CELL - 6, CELL - 6), Image.LANCZOS),
                       (left + CELL * column + 3, y + 3))
    return page


class _Voice:
    """Talks for the first few seconds, in bursts."""

    def __init__(self, clock):
        self._clock = clock

    def level(self) -> float:
        now = self._clock()
        return 0.8 if 1.5 < now < 4.0 and now * 5 % 1 < 0.6 else 0.0


def _show(now: float) -> Scene:
    """A little of everything a game asks for."""
    for until, scene in ((4.0, Scene()), (6.5, Scene(icon="question")),
                         (8.5, Scene(name="Maya", label="Your turn", face="listening")),
                         (12.0, Scene(icon="ring", face="suspicious", left=(12.0 - now) / 3.5,
                                      seconds=int(12.0 - now) + 1)),
                         (15.5, Scene(face="happy", hop=True)), (17.0, Scene(face="laughing"))):
        if now < until:
            return scene
    return Scene()


def film(who, seconds: float = 17.0, start: float = 0.0) -> list[Image.Image]:
    """The real tile, every other frame, at half size."""
    now = [0.0]
    stage = visualizer.Stage(None, _Voice(lambda: now[0]), lambda: now[0], who)
    stage.follow(lambda: _show(now[0]))
    frames = []
    for index in range(int(seconds * FPS)):
        now[0] = index / FPS
        frame = stage.frame()
        if index % 2 == 0 and now[0] >= start:
            tile = Image.frombytes("RGBA", (WIDTH, HEIGHT), bytes(frame.data)).convert("RGB")
            frames.append(tile.crop(SQUARE).resize((HEIGHT // 2, HEIGHT // 2), Image.LANCZOS))
    return frames


ROOM = 4 / 3  # an exported picture reaches this many radii from her middle


def cutout(mascot: Mascot, side: int) -> Image.Image:
    """Her alone, on nothing, in a square picture `side` pixels wide."""
    page = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    picture, corner = draw(mascot, side / 2 / ROOM)
    page.paste(picture, corner)
    return page


def idle(who, side: int = 320) -> list[Image.Image]:
    """Looking about and blinking, from one look straight at us to a later one, so it loops."""
    now, seen = [0.0], []
    stage = visualizer.Stage(None, _Voice(lambda: 0.0), lambda: now[0], who)
    stage._painter.picture = lambda mascot, **kwargs: seen.append(mascot) or bytes(WIDTH * HEIGHT * 4)
    for index in range(16 * FPS):
        now[0] = index / FPS
        stage.frame()

    def off(index):
        look = seen[index].look
        return abs(look.yaw) + abs(look.pitch) + 90 * (1.0 - seen[index].open)
    start, end = min(range(2 * FPS, 5 * FPS), key=off), min(range(9 * FPS, 15 * FPS), key=off)
    zoom = side / 2 / ROOM / visualizer.RADIUS
    return [cutout(replace(mascot, x=side / 2 + (mascot.x - MIDDLE[0]) * zoom,
                           y=side / 2 + (mascot.y - MIDDLE[1]) * zoom), side)
            for mascot in seen[start:end:2]]


def export(file: str, folder: Path = Path("assets/mascots")) -> str:
    """Two still pictures and two short films of one mascot."""
    who = CAST[file]
    folder.mkdir(parents=True, exist_ok=True)
    for name, how in (("", {}), ("-happy", {"look": FACES["happy"][0]})):
        cutout(Mascot(400, 400, who=who, **how), 800).save(folder / f"{file}{name}.png")
    for name, frames in (("idle", idle(who)), ("win", film(who, 15.5, start=12.2))):
        frames[0].save(folder / f"{file}-{name}.webp", save_all=True, append_images=frames[1:],
                       duration=round(2000 / FPS), loop=0, quality=70, alpha_quality=70, method=2)
    return str(folder / file)


def main(args: list[str]) -> None:
    if args == ["--export"]:
        with ProcessPoolExecutor(4) as pool:
            print(*pool.map(export, CAST), sep="\n")
        return
    if not args:
        sheet().save("docs/mascots.png", optimize=True)
        print("docs/mascots.png")
        return
    if args[0] not in CAST:
        sys.exit(f"no mascot called {args[0]}; there are: {', '.join(CAST)}")
    path = args[1] if len(args) > 1 else f"{args[0]}.gif"
    first, *rest = film(CAST[args[0]])
    first.save(path, save_all=True, append_images=rest, duration=round(2000 / FPS), loop=0)
    print(path)


if __name__ == "__main__":
    main(sys.argv[1:])
