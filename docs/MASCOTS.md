# Mascots

One file per mascot in [`facetime/mascots`](../facetime/mascots). The face, blinking, talking, icons, countdown and win animation are shared, so a mascot is only a body, colours and outlines, the background behind her and the voice she speaks with.

![Every mascot in several moods](mascots.png)

| Game | Mascot | Background | Voice | File |
| --- | --- | --- | --- | --- |
| Impostor | Mellow, a marshmallow | Plain blue | Jessica | `mellow.py` |
| Kiss, Marry, Kill | Smooch, a heart-shaped strawberry | Plum, with hearts | Ivanna | `strawberry.py` |
| This or That | Dewey, a twin ice pop with two flavours | Half day, half night | Sheldon | `popsicle.py` |
| Who's Most Likely To | Poppins, a bucket of popcorn | A red theatre curtain | Matt | `popcorn.py` |
| Trivia | Professor Egg, an egghead | Purple, with question marks | Odd Todd | `egg.py` |
| Would You Rather | Scampi, a shrimp curled like a question mark | Under the sea | Little Dude | `shrimp.py` |
| How Well Do You Know Me | Avi, half an avocado | Orange, with slanted stripes | Killian | `avocado.py` |

All but Mellow are proposals. To give a game another mascot, change `game=` in the mascots' files; nothing else refers to them.

## Use yours

On a call, with no code: `MASCOT=trivia` (the game) or `MASCOT=egg` (the file) in front of the host command.

In code, when the host joins, or later in the same call:

```python
from facetime import mascots, visualizer

stage = await visualizer.start(room, voice_session, mascots.pick("trivia"))
stage.who = mascots.pick("this or that")  # the group picked another game
```

`pick` takes the text in `game=` or a file name, and gives Mellow for anything it doesn't know.

Without `MASCOT=`, the game being played (`GAME=`) picks her. Her voice comes with her. Changing `stage.who` during a call changes only the picture.

## See it without a call

```sh
python -m tools.mascots          # redraws the picture above
python -m tools.mascots shrimp   # shrimp.gif: talking, an icon, a name card, the countdown, a win
```

## Pictures for the site

Ready-made files for every mascot are in [`assets/mascots`](../assets/mascots), named after its file here:

| File | What it is |
| --- | --- |
| `shrimp.png` | Smiling, on a transparent background, 800 × 800 |
| `shrimp-happy.png` | The same, laughing |
| `shrimp-idle.webp` | Looking about and blinking, on a loop, transparent |
| `shrimp-win.webp` | The win dance in front of the sunburst, on a loop |

After changing a mascot, make them again with `python -m tools.mascots --export`.

## Add one

Save this as `facetime/mascots/<name>.py`. It is found by itself.

```python
"""My Game: a lemon."""
from facetime.mascots.kit import Backdrop, Character, Patch, mirrored, oval, strewn

MASCOT = Character(
    name="Zest", game="my game", body="#ffe066", shade="#d9a520",
    edge=mirrored((0, -0.95), (0.5, -0.7), (0.85, 0), (0.5, 0.7), (0, 0.95)),  # down her right side
    marks=(Patch("#fff3b0", oval(-0.5, -0.5, 0.1, 0.05, -40)),),  # on her body
    front=(Patch("#6fd08c", oval(0.2, -0.95, 0.2, 0.08, -20)),),  # on top: a leaf
    backdrop=Backdrop("#1d5c2e", "#2b7a40", "#62ad74",  # at the edges, in the middle, her win rays
                      strewn(Patch("#ffffff1c", oval(0, 0, 0.1)))),  # a faint pattern: dots
)
```

- Half her width is about 0.85. `(0, 0)` is her middle, x goes right, y goes **down**.
- `behind` is for tails and feelers, `front` for hats, `painted` for things that turn with her face, like glasses. `face=(right, down, size)` moves the face.
- Keep everything within 1.17 of the middle, or the countdown ring cuts through it.
- From the middle, every point of `edge` must be in plain sight: no hooks or holes. Put those in `behind`.
- Pick a light `body`: the face is navy.
- Without a `backdrop` she gets Mellow's blue. Keep it deep, for the white and yellow type on the winner card and the texted cards, which are on it too, and its pattern faint: the last two digits of `#ffffff1c` are how strong it is.
- `voice` is an ElevenLabs voice ID; without one she has Mellow's. `volume` is the decibels to add so she is as loud as the others, about -19 LUFS.
- `pytest tests/test_mascots.py` checks all of this for every file in the folder.
