# This or That: rules and how it runs (CHE-50)

The third game. Same call, same texting and same tile as Impostor and Kiss, Marry, Kill, with its own rules. Dewey, the twin ice pop, hosts it.

**In one line:** two choices, one answer. Text 1 or 2, and see who's with you.

Rules decided Jan 1 (Aditri, CHE-58). Not tried on a real call yet.

## Play it

```sh
GAME=tot PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `GAME=tot` (or `this or that`) is the only difference from the other games.
- `TOT_PACK=food` (optional) keeps to one pack: `food`, `dating`, `hot takes` or `campus`. Otherwise the packs take turns, one per game.
- `TOT_HISTORY` (default `played_prompts.json`, not in git) remembers the prompts already played, so a pack's prompts don't repeat until all of them have been.
- Without `PLAYERS_FILE` it's a rehearsal: nobody is texted, and the host asks everyone out loud.

## The rules

- **2 to 4 players, 8 prompts a game, all from one pack.**
- **Each prompt:** the host reads it ("Pizza, or tacos?"). The tile shows the two options, numbered, and everyone gets them as a card by text.
- **Text 1 or 2.** The option's name works too ("tacos"). You can change your answer until the last one is in.
- **As soon as everyone has answered, the host says how it went:** "Unanimous!", who picked what, or "Cy, you're on your own with tacos. Defend yourself." A split between two players, or one player alone, gets about 8 seconds to argue before the next prompt.
- **If someone doesn't answer:** the host names who is missing after 12 seconds, and moves on without them at 20.
- **The ending:** the two players most in sync (with two players: how many they matched), how many prompts everyone agreed on, and the lone wolf: the one player who was alone on their side most often, at least twice. The recap by text has the same, plus who picked what on every prompt.
- **Nobody wins points.**
- "Play again?" comes if at least half a game (4 prompts) still fits in the call. The next game takes the next pack.
- Leaving (`LEAVE GAME`) works as in the other games. With one player left the game wraps up with what was played.
- If the host restarts mid-game, it goes on with the same prompt; after the last one, it repeats the ending.

## The prompts

`game/this_or_that/packs.json` has four packs of 24: Food, Dating, Hot Takes and Campus. Each prompt is `["this", "that"]`.

- **To add one,** put it in its pack. Each option has to fit one line of the tile (24 letters), and the two can't be the same. An invalid prompt is skipped with a warning.
- **Good prompts** split a group: both sides should have fans. Nothing about anyone's looks, identity or background, and nothing mean about a real person.
- Either option may come first in a game.

## Where things are

| What | File |
|---|---|
| Prompts, answers, who is in sync, the lone wolf | `game/this_or_that/machine.py` |
| Reading "2" or "tacos" | `game/this_or_that/answers.py` |
| The packs, and which prompts come up next | `game/this_or_that/packs.py`, `packs.json` |
| Everything the host says | `game/this_or_that/script.py` |
| The call and the tile | `facetime/this_or_that.py` |
| Cards and incoming texts | `imessage/this_or_that.py` |

Shared with the other games: joining, listening, sending, saving (`facetime/host.py`, `imessage/play.py`, `app/session.py`). One line in `GAMES` in `app/session.py`, and the game's branch in `facetime/host_agent.py`.

## Texts used

Chert allows 100 messages an hour for the whole project, incoming ones included. Four players use about 76 for a game: 8 to join, 32 cards, 32 answers, 4 recaps. So one full game an hour with four players; with three, about 58. This is the texting-heaviest game so far. If it's a problem, the cards can go only to players who haven't answered after a few seconds, since the options are also on the tile and said out loud.

## Times to change after a playtest

All in `facetime/this_or_that.py`: `ANSWER_SECONDS` (20), `REMINDER` (12), `DEFEND_SECONDS` (8). Prompts per game: `ROUNDS` in `game/this_or_that/machine.py`.
