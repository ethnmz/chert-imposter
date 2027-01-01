# Kiss, Marry, Kill: rules and how it runs (CHE-51)

The second game. Same call, same texting and same tile as Impostor, with its own rules.

**In one line:** three names; kiss one, marry one, kill one; text your picks in secret, then defend them out loud.

## Play it

```sh
GAME=kmk PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `GAME=kmk` is the only difference from Impostor. Smooch the strawberry is on the tile by itself.
- `KMK_PACK=anime` (optional) keeps to one pack: `celebrities`, `campus`, `anime` or `wildcard`. Otherwise every round is from a different one.
- `KMK_HISTORY` (default `played_prompts.json`, not in git) remembers the last 30 prompts, so the next calls get new ones.
- Without `PLAYERS_FILE` it's a rehearsal: nobody is texted, and the host asks everyone out loud.

## The rules

- **2 to 4 players, 3 rounds,** about 4 minutes for three people.
- **Each round:** the host names three options. They're on the tile, and everyone gets them as a card.
- **Everyone texts their picks at the same time,** within 30 seconds: `2 1 3` means kiss 2, marry 1, kill 3. Names work, in that order or as "marry Batman, kill Dracula" (the third is filled in). Each of the three is used once. Picks can change until the last ones are in.
- **Nobody's picks are shown or said until everyone is in.** The tile only counts them.
- Someone who hasn't texted after 30 seconds is asked out loud. If they stay silent, they sit that round out.
- **The host reads out everyone's picks,** then makes up to two players defend one. Whoever has defended least goes first, so it evens out.
- **The ending:** which two players think most alike. Two players hear how many they agreed on. Then the most married and most killed.
- **Nobody wins points.** See decision 1.
- "Play again?" comes if at least two more rounds fit in the call, in the worst case.
- Leaving (`LEAVE GAME`) works as in Impostor. With one player left the game wraps up with what was played.
- If the host restarts mid-game, it goes on in the same round.

## The packs

Celebrities, Campus, Anime and games, Wildcard: 12 prompts each, in `game/kmk/packs.py`. To add one, put it in the list: the tests check that it fits and that it can be answered by number and by name. What makes a good one is written at the top of that file. The important one: **adults only, also for anime and games,** no politicians, nobody who has died.

Claude never writes the prompts. It may write the two questions per round (`script.roasts`), and a ready-made line replaces any that is off. It is told to joke about the choice, never about a player or about how a real person looks. Without a key, the ready-made lines carry the whole game.

## Where things are

| What | File |
|---|---|
| Rounds, picks, who thinks alike | `game/kmk/machine.py` |
| Reading "2 1 3" or "marry Batman" | `game/kmk/picks.py` |
| Prompts | `game/kmk/packs.py` |
| Everything the host says | `game/kmk/script.py` |
| The call and the tile | `facetime/kmk.py` |
| Cards and incoming texts | `imessage/kmk.py` |

Shared with Impostor: joining, listening, sending, saving (`facetime/host.py`, `imessage/play.py`, `app/session.py`). A third game can do the same: its own package with a `kind`, one line in `GAMES` in `app/session.py`, and one in `facetime/host_agent.py`.

## Texts used

Chert allows 100 messages an hour for the whole project, incoming ones included. Four players use about 36 for a game: 8 to join, 24 for picks, 4 recaps. So two full games an hour, with room to spare; a third can hit the limit. If a card can't be sent, the game still works: the options are said out loud and are on the tile.

## Decisions to confirm (drafted Jan 1)

The tickets didn't say how a round works. These are the calls made while building it:

1. **No points.** Scoring matches would reward guessing what others say instead of being honest. "Who thinks alike" still gives the game an ending.
2. **Picks are texted in secret, then read out.** Saying them in turn would let later players copy, as Impostor's spoken votes did.
3. **3 rounds, 30 seconds to pick, two defenses a round.** `ROUNDS` in `game/kmk/machine.py`, `PICK_SECONDS` in `facetime/kmk.py`, `ROASTS_PER_ROUND` in `game/kmk/script.py`.
4. **The Campus pack is types of people** ("the gym bro"), never the players themselves.

Not tried yet: a real call with real players.
