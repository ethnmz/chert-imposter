# Would You Rather: rules and how it runs (CHE-57)

**In one line:** pick a pack, and a dilemma comes up on screen, read out loud once. The group argues for as long as it likes, then someone says "next" and sees how the answers split.

![The packs, a card, and how the answers split](../assets/would-you-rather.png)

Decided Jan 1 (Diego): no mascot on screen, no voting, no timer, no cards by text and no recap in this version. Changed later that day: packs to choose from, percentages, and the menu's voice (Mellow's) instead of Scampi's.

## Play it

```sh
GAME=wyr PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                       # terminal 2
```

- `PLAYERS_FILE` turns on commands by text. The file isn't read or changed, because nobody signs up. Without it, the game runs on voice alone.
- `GAME=wyr` goes straight to this game. Without it, players pick it from the menu: [MENU.md](MENU.md).
- `WYR_PACK=chaotic` (optional) plays one pack without asking: `general`, `chaotic`, `deep`, `school` or `hot`.

## The rules

- **Anyone can play,** and nobody signs up. The game never knows who is on the call.
- **First the host asks "Which pack?"** General is a mix of all the others. Pick by name or number, out loud or by text.
- **Each card** is read out once and stays up until someone moves on. The host says nothing else.
- **"Next" shows the percentages first,** for 1 second: how many people pick each option. Then the next card comes up.
- **20 cards a game,** at random from the pack. Then the screen asks "Play again?", which leads back to the packs. Nothing is remembered between games, so cards can repeat.
- Chert ends a call at about 15 minutes. Finishing all 20 cards takes about 40 seconds each.

| To | Say | Or text |
|---|---|---|
| See the next card | "next", "next one", "skip", "move on" | `NEXT` |
| Play again, after the last card | "play again", "yes" | `AGAIN` |
| Pick another pack | "go back", "change packs" | `GO BACK` |
| Stop, at any point | "we're done", "end the game" | `DONE` |

- **A command has to be a whole sentence.** "Okay, next one." counts. "The guy next to me" doesn't.
- **"Next" doesn't count while the host is reading or the percentages are up,** so two people who ask at once get one card.
- Texts get no reply: the card changing is the reply.
- **If the host restarts,** it reads the same card again. At "Play again?" it asks for a pack. It can't stay quiet, because Chert ends a call that has no sound in the first 10 seconds.

## The dilemmas

`game/would_you_rather/packs.json`: Chaotic, Deep, School/Life and Hot Takes, 20 each, all written for this game. Each has two options that finish "Would you rather ...", and the percentage of people who pick the first one:

```json
["fight one goose every morning", "fight one bear at a surprise time once a year", 71]
```

> **The percentages are placeholders.** They were made up on Jan 1, and nothing on screen says so. Diego will supply real ones. Replace them before the game is played by anyone who would take them for real.

A pack can have any number of dilemmas, and a new pack in the file is on the menu by itself. Keep each option to 50 letters, in lower case, with no full stop. Nothing about looks, identity or real people.

## To check on a real call

- [ ] The line stays connected while the host is quiet for several minutes
- [ ] "Next" is heard, and normal talk doesn't skip a card
- [ ] Nobody ends the game by accident with "we're done"
- [ ] The percentages can be read in 1 second
- [ ] The names of the packs are heard
- [ ] The card is easy to read on a phone

## Where things are

| What | File |
|---|---|
| Which card is up | `game/would_you_rather/machine.py` |
| Hearing "next" | `game/would_you_rather/commands.py` |
| Dealing the packs, and their names on the menu | `game/would_you_rather/packs.py` |
| The call and what the screen shows | `facetime/would_you_rather.py` |
| Drawing a page of text | `facetime/pages.py` |
| Commands by text | `imessage/would_you_rather.py` |
