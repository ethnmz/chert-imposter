# Kiss, Marry, Kill: rules and how it runs (CHE-51)

The second game. Same call, same texting and same tile as Impostor, with its own rules.

**In one line:** the host shows three famous people; kiss one, marry one, kill one; argue about it, then text your picks.

The format was decided Jan 1 (Ethan): celebrities with photos, open talk until everyone has texted, three times, then a short recap. The first version read picks out each round and made players defend them.

## Play it

```sh
GAME=kmk PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `GAME=kmk` is the only difference from Impostor. Smooch the strawberry is on the tile by itself.
- `KMK_FIELD=athletes` (optional) keeps to one kind: `actors`, `musicians`, `athletes`, `streamers` or `tv`. Otherwise every round mixes three kinds.
- `KMK_HISTORY` (default `played_celebs.json`, not in git) remembers the last 90 people, so about ten games go by before anyone comes back.
- Without `PLAYERS_FILE` it's a rehearsal: nobody is texted, and the host asks everyone out loud.

## The rules

- **2 to 4 players, 3 rounds.**
- **Each round:** the host shows three celebrities, one at a time, then all three stay on the tile with their numbers. Everyone also gets them as a card by text, on the same background as the tile.
- **Then the host keeps quiet** and the group talks for as long as it likes.
- **When you know, text your picks:** `2 1 3` means kiss 2, marry 1, kill 3. Names and nicknames work too, in that order or as "marry Shaq, kill Cher" (the third is filled in). Picks can change until the last ones are in.
- **As soon as everyone is in, the next three come up.** The tile counts who is in, and never says who picked what.
- **If someone wanders off:** the host speaks up once (after 90 seconds, or 30 seconds after only one person is left), gives a last call, and moves on without them after about 4 minutes. It can be a little sooner when the call is running out: Chert ends calls at 15 minutes.
- **The ending:** which two players think most alike, which two least, and who was married and killed most. The recap by text shows all nine faces and what everyone did with them.
- **Nobody wins points.**
- "Play again?" comes if at least two more rounds fit in the call.
- Leaving (`LEAVE GAME`) works as in Impostor. With one player left the game wraps up with what was played.
- If the host restarts mid-game, it goes on in the same round.

## The celebrities

`game/kmk/people` is the database: `people.json` has one line per person, and `photos` a picture of each, cut round the face.

**To add someone,** put `{"name": "Bad Bunny", "field": "Musicians"}` in `people.json` and run:

```sh
pip install opencv-python-headless
WIKIMEDIA_CONTACT=<an email or web page> python -m tools.celebs
```

It finds the photo and fills in the rest. **To take someone out,** delete their line and their photo.

- **Who belongs in it:** people a whole group of friends knows. Adults only, no politicians, nobody in the news for harming someone, nobody who has died. The tool checks age and death when it runs; the rest is up to whoever adds them, and is worth a look now and then.
- **The photos** come from Wikimedia Commons, and only under licences that allow reuse. This repo is public, so pictures from Google or Instagram can't go in it. Who took each photo, and its licence, is in `people.json` under `credit`: keep that when copying a photo anywhere. They are cropped and resized.
- **A free licence covers the photo, not the person.** Using famous people's faces to advertise the game is a different matter: get advice before putting them on the website or in an ad.
- **Every round** has three people famous for different things, never three men or three women, and never two who share a name.

## Where things are

| What | File |
|---|---|
| Rounds, picks, who thinks alike | `game/kmk/machine.py` |
| Reading "2 1 3" or "marry Shaq" | `game/kmk/picks.py` |
| Who is up | `game/kmk/celebs.py`, `game/kmk/people` |
| Filling in the database | `tools/celebs.py` |
| Everything the host says | `game/kmk/script.py` |
| The call and the tile | `facetime/kmk.py` |
| Cards and incoming texts | `imessage/kmk.py` |

Shared with Impostor: joining, listening, sending, saving (`facetime/host.py`, `imessage/play.py`, `app/session.py`). A third game can do the same: its own package with a `kind`, one line in `GAMES` in `app/session.py`, and one in `facetime/host_agent.py`.

## Texts used

Chert allows 100 messages an hour for the whole project, incoming ones included. Four players use about 36 for a game: 8 to join, 24 for picks, 4 recaps. So two full games an hour, with room to spare; a third can hit the limit. If a card can't be sent, the game still works: the host says the names, and they are on the tile.

## Times to change after a playtest

All in `facetime/kmk.py`: `LONGEST_TALK` (240 seconds), `REMINDER` (90), `REMINDER_FOR_ONE` (30), `LAST_CALL` (20). Rounds: `ROUNDS` in `game/kmk/machine.py`.

Not tried yet: a real call with real players.
