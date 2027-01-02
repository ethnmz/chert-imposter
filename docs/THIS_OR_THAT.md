# This or That: rules and how it runs (CHE-50)

The third game. Same call, same texting and same tile as Impostor and Kiss, Marry, Kill, with its own rules. Dewey, the twin ice pop, hosts it.

**In one line:** two choices, one answer. Shout your pick when called, and see who's with you.

Rules decided Jan 1 (Aditri, CHE-58). Not tried on a real call yet.

## Play it

```sh
GAME=tot PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `GAME=tot` (or `this or that`) is the only difference from the other games.
- `TOT_PACK=food` (optional) keeps to one pack: `food`, `dating`, `hot takes` or `campus`. Otherwise the packs take turns, one per game.
- `TOT_HISTORY` (default `played_prompts.json`, not in git) remembers the prompts already played, so a pack's prompts don't repeat until all of them have been.
- Without `PLAYERS_FILE` it's a rehearsal: nobody is texted, and names are said out loud.

## The rules

- **2 to 8 players, 8 prompts a game, all from one pack.**
- **One order, said once:** it is random. After the first prompt the host says "Shout in this order: Maya, Jon and Sam. Go!" and then only listens. No names are called. The tile shows whose turn it is.
- **Shout your pick** in that order: the option's name ("tacos"), or "one" or "two". The first pick heard is the first player's, the next is the second's, and so on. Texting 1 or 2 works too.
- **After everyone's turn the host says how it went:** "Unanimous!", who picked what (just the counts for more than four), or "Cy, you're on your own with tacos. Defend yourself." A split between two players, or one player alone, gets about 8 seconds to argue.
- **Missed a turn:** if 5 seconds pass with picks still owed, the host says "I only caught 2. Again, starting with Maya. Go!" and hears the whole order once more, since it can't tell who was skipped. On the second try, whoever is at the end without a pick sits that prompt out.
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
| The recap and incoming texts | `imessage/this_or_that.py` |

Shared with the other games: joining, listening, sending, saving (`facetime/host.py`, `imessage/play.py`, `app/session.py`). One line in `GAMES` in `app/session.py`, and the game's branch in `facetime/host_agent.py`.

## Texts used

Players only text to join, and each gets one recap: 16 messages for eight players, well inside Chert's 100 an hour.

## Times to change after a playtest

All in `facetime/this_or_that.py`: `TURN_SECONDS` (5), `DEFEND_SECONDS` (8). Prompts per game: `ROUNDS` in `game/this_or_that/machine.py`.

## Catching shouts

- The host reads picks from the words while speech-to-text is still transcribing them (`VoiceCall(shouts=...)` in `facetime/voice.py`), and several from one burst.
- The call is one mixed audio track, so picks go by order. Someone going out of turn, or extra talk naming an option, shifts who gets what.
- Two people shouting at the same instant may be heard as one.
- **Not tried on a real call yet.** How fast it feels, and how often shouts run into each other, needs a real call.
