# Trivia: rules and how it runs (CHE-55)

Professor Egg's game. Same call, same texting and same tile as Impostor, with its own rules.

**In one line:** take turns answering; miss, and the next player can steal it; most points wins.

## Play it

```sh
GAME=trivia PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                                          # terminal 2
```

- `GAME=trivia` is the only difference from Impostor. Professor Egg comes with it.
- `TRIVIA_PACK=music` (optional) keeps to one pack: `pop culture`, `music`, `movies` or `random facts`. Otherwise each lap mixes them.
- `TRIVIA_HISTORY` (default `played_questions.json`, not in git) remembers what was asked, so about eight games go by before a question comes back.
- Without `PLAYERS_FILE` it's a rehearsal: nobody is texted, and answers are by voice only.

## The rules

- **2 to 4 players.** Two players get 6 questions each, three or four get 3 each: 12, 9 or 12 in all. Everyone gets the same number at each value.
- **One player is asked at a time.** The call's audio is one mixed track, so the host can't tell who shouted first.
- **Each question** has a category and four options. Questions are worth 100, then 200, then 300 points.
- **Answer out loud or by text,** with the number or the name. The first clear answer counts. "Pass" or "I don't know" moves on.
- **If it isn't clear,** the host asks once more instead of marking it wrong. After about 22 seconds without an answer it's a miss.
- **A miss** gives the next player one try at the same points, about 12 seconds. Nobody loses points.
- **Most points wins.** A tie is shared. With no points at all, nobody wins. Each game starts from zero, and somebody else goes first.
- **Leaving** (`LEAVE GAME`): that player's remaining questions are dropped, and the rest still get equal turns. With one player left the game stops without a winner, and the scores so far are texted.
- **If the call is running out,** the game gets fewer laps or ends early, always after a full lap. "Play again?" comes if at least two more laps fit.
- If the host restarts mid-game, it goes on with the same question.

**Known limit:** the host can't tell voices apart, so someone else shouting the answer on your turn can count as yours.

## Decisions Linear doesn't make

The tickets ask for 2 to 4 players, four packs, point tiers, one-line rules, no buzzer, and answers by voice or text. These are our choices, **still to be confirmed by the team**:

| Choice | Now | Where to change it |
|---|---|---|
| A miss can be stolen, once, by the next player | yes | `_miss` in `game/trivia/machine.py` |
| Points taken off for a wrong answer | none | `record_answer`, same file |
| Values | 100, 200, 300 | `TIERS`, same file, and `packs.json` |
| Questions in a game | 12, 9 or 12 for 2, 3 or 4 players | `full_laps` in `facetime/trivia.py` |
| Who picks the category | nobody, they are mixed | `Deck` in `game/trivia/packs.py` |
| Form of a question | four options | `packs.json` |
| A tie | shared, no tiebreaker | `_finish` in `game/trivia/machine.py` |
| One player left | the game stops, nobody wins | `remove_player`, same file |

## The questions

`game/trivia/packs.json`: 96 questions, 8 for each value in each pack. To add or fix one, edit the file:

```json
{"points": 100, "question": "What kind of fish is Nemo?", "answer": "Clownfish", "wrong": ["Goldfish", "Pufferfish", "Swordfish"]}
```

- A question has at most 60 letters and an option 22, so they fit on the card and the tile.
- No option may be a number from one to four, or sound like another option.
- Use facts that don't change: no records, ages or "most recent".
- `pytest tests/test_trivia_game.py` checks all but the last one.
- Every answer was checked against its English Wikipedia article on Jan 1, 2027. Check new ones too.

## Where things are

| What | File |
|---|---|
| Turns, steals, points | `game/trivia/machine.py` |
| Reading "two" or "Taylor Swift" | `game/trivia/answers.py` |
| The questions, and which come up | `game/trivia/packs.json`, `game/trivia/packs.py` |
| Everything the host says | `game/trivia/script.py` |
| The call and the tile | `facetime/trivia.py` |
| Cards and incoming texts | `imessage/trivia.py` |

## Texts used

Chert allows 100 messages an hour for the whole project, incoming ones included. Four players use about 60 for a game if they answer out loud: 8 to join, 48 question cards, 4 recaps. **So a second game with four players in the same hour can hit the limit.** The game still works then: the host reads everything out, and the options are on the tile.

## Times to change after a playtest

All in `facetime/trivia.py`: `ANSWER_SECONDS` (12), `NUDGE_SECONDS` (10), `STEAL_SECONDS` (12), and `full_laps` for the length of a game.

Not tried yet: a real call with real players.
