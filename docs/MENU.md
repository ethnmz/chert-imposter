# The menu: picking a game on the call (CHE-77)

**In one line:** the call opens on a menu, someone says which game they want, and when they've had enough of it the menu comes back.

![The menu](../assets/menu.png)

```sh
PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                              # terminal 2
```

`GAME=impostor`, `GAME=kmk` or `GAME=wyr` skips the menu: that host plays one game and then leaves the call.

## At the menu

- **It's a voice and a page of text,** with no mascot. The voice and the blue background are Mellow's.
- **Anyone picks,** out loud or by text, with the name or the number on screen. It has to be a whole sentence: "Let's play Impostor." counts, "Impostor was so good last time" doesn't.
- **Two games in the same breath:** the host asks which one. Otherwise the first answer wins.
- **Nobody answers:** one reminder after 20 seconds, then the menu stays up.
- **"We're done"** (or `DONE`) ends the call for the host. The screen says so; the voice doesn't.
- **Only games that still fit are shown.** Chert ends a call at about 15 minutes, and a full Impostor game with sign-up needs about 9.

## In a game

- **Impostor and Kiss, Marry, Kill keep their own sign-up,** and it starts once they're picked. Would You Rather has none.
- **Nobody signs up twice on one call.** In the next game with a sign-up, whoever is in stays in, and others can still join. Scores start at zero.
- **"Go back"** returns to the menu, out loud or by text: until the sign-up is over. In Would You Rather it leads from a card to the packs, and from the packs to the menu. "Wrong game" works too.
- **"Play again?" works as before.** "We're done" then leads to the menu, not to the end of the call.
- **Too few or too many players:** the host says so, and the menu comes back.
- **If the host restarts** in the middle of a game, it goes on with it. Anywhere else, it shows the menu.

## Adding a game

1. Add a `Listing` to `GAMES` in `game/menu/machine.py`: its name, how many can play, and how speech-to-text may write it.
2. Add how it starts to `STARTS` in `facetime/host_agent.py`, and to `SIGN_UP` there if players have to text in.
3. Give its `host_session` a `menu` option: with it, the game ends without a goodbye.
4. If it has its own texts or its own scenes on the tile, add them in `Table.texts` and `Table.play`.

## To check on a real call

- [ ] The voice, the mascot and the background change with the game, and back (Would You Rather keeps the menu's voice)
- [ ] The names of the games are heard, and talking it over doesn't pick one
- [ ] "Go back" during a sign-up
- [ ] A second game doesn't ask anyone to sign up again
- [ ] The menu is easy to read on a phone

## Where things are

| What | File |
|---|---|
| The games on offer, and what was picked | `game/menu/machine.py` |
| Hearing a pick, "we're done" and "go back" | `game/menu/choices.py` |
| What the host says | `game/menu/script.py` |
| Asking, listening, and what the screen shows | `facetime/menu.py` |
| Setting up each game, and going from one to the next | `Table` in `facetime/host_agent.py` |
| Picking by text | `imessage/menu.py` |
