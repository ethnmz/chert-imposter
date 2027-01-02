# Would You Rather: rules and how it runs (CHE-57)

**In one line:** a dilemma on screen, read out loud once. The group argues for as long as it likes, then someone says "next".

![The opening, two cards and "Play again?"](../assets/would-you-rather.png)

Decided Jan 1 (Diego): no mascot on screen, no voting, no timer, no cards by text and no recap in this version.

## Play it

```sh
GAME=wyr PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `PLAYERS_FILE` turns on commands by text. The file isn't read or changed, because nobody signs up. Without it, the game runs on voice alone.
- `WYR_PACK=chaotic` (optional) sticks to one pack: `chaotic`, `deep`, `school` or `hot`.
- `WYR_HISTORY` (default `played_packs.json`, not in git) remembers which packs were played.

## The rules

- **Anyone can play,** and nobody signs up. The game never knows who is on the call.
- **Each card** is read out once and stays up until someone moves on. The host says nothing else.
- **20 cards a game,** one whole pack. Then the screen asks "Play again?", and the next game has the pack played longest ago, so nothing repeats for four games.
- Chert ends a call at about 15 minutes. Finishing all 20 cards takes about 45 seconds each.

| To | Say | Or text |
|---|---|---|
| See the next card | "next", "next one", "skip", "move on" | `NEXT` |
| Play again, after the last card | "play again", "yes" | `AGAIN` |
| Stop, at any point | "we're done", "end the game" | `DONE` |

- **A command has to be a whole sentence.** "Okay, next one." counts. "The guy next to me" doesn't.
- **"Next" doesn't count while the host is reading,** so two people who ask at once get one card.
- Texts get no reply: the card changing is the reply.
- **If the host restarts,** it reads the same card again. At "Play again?" it starts the next game. It can't stay quiet, because Chert ends a call that has no sound in the first 10 seconds.

## The dilemmas

`game/would_you_rather/packs.json`: Chaotic, Deep, School/Life and Hot Takes, 20 each, all written for this game. Each is a pair that finishes "Would you rather ...":

```json
["fight one goose every morning", "fight one bear at a surprise time once a year"]
```

Keep each option to 50 letters, in lower case, with no full stop. Nothing about looks, identity or real people.

## To check on a real call

- [ ] The line stays connected while the host is quiet for several minutes
- [ ] "Next" is heard, and normal talk doesn't skip a card
- [ ] Nobody ends the game by accident with "we're done"
- [ ] The card is easy to read on a phone

## Where things are

| What | File |
|---|---|
| Which card is up | `game/would_you_rather/machine.py` |
| Hearing "next" | `game/would_you_rather/commands.py` |
| Dealing the packs | `game/would_you_rather/packs.py` |
| The call and what the screen shows | `facetime/would_you_rather.py` |
| Drawing a page of text | `facetime/pages.py` |
| Commands by text | `imessage/would_you_rather.py` |
