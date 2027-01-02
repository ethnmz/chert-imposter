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

## Known limits

- The host can't tell voices apart, so someone else shouting the answer on your turn can count as yours.
- Table talk ("nice!", "just a second", "good question") isn't an answer. But a sentence with a whole option in it is: "people always forget this" picks "People".
- The host can't see who hung up. Their turns run out and get passed on until they text `LEAVE GAME`.
- On the tile, names over about 10 letters are cut short next to the scores. The recap card has them in full.

## Decisions

Approved by Akshi, Trivia's lead, on Jan 1, 2027. The Linear tickets left these open.

| Decision | Where it is in the code |
|---|---|
| One player is asked at a time. They answer out loud, or by text as a backup | `take_answer` in `facetime/trivia.py` |
| After a wrong answer, the next player gets one try to steal. No answer or a pass counts as wrong | `_miss` in `game/trivia/machine.py` |
| Questions are worth 100, 200 or 300 points, and nobody loses points | `TIERS` and `record_answer`, same file |
| 12 questions with two or four players, 9 with three | `full_laps` in `facetime/trivia.py` |
| Four options, and the categories come up at random | `packs.json` and `Deck` in `game/trivia/packs.py` |
| A tie is shared | `_finish` in `game/trivia/machine.py` |
| If one player is left, the game ends without a winner | `remove_player`, same file |

## The questions

`game/trivia/packs.json`: 96 questions, 8 for each value in each pack. To add or fix one, edit the file:

```json
{"points": 100, "question": "What kind of fish is Nemo?", "answer": "Clownfish", "wrong": ["Goldfish", "Pufferfish", "Swordfish"]}
```

- A question has at most 60 letters and an option 22, so they fit on the card and the tile.
- No option may be a number from one to four, or sound like another option.
- No option may be something people say anyway: with "Nice" as an option, "Nice!" was an answer.
- Use facts that don't change: no records, ages or "most recent".
- `pytest tests/test_trivia_game.py` checks all but the last one.
- Every answer was checked on Jan 1, 2027, on Wikipedia and on a second source (NASA, NOAA, the World Bank, UNESCO, Apple Music, the Rock Hall, Rotten Tomatoes, news sites and others). Check new ones too.
- How hard they are is a guess until people play. These may be easy for 300: Evergreen Terrace, sommelier, fear of spiders.

## Where things are

| What | File |
|---|---|
| Turns, steals, points | `game/trivia/machine.py` |
| Reading "two" or "Taylor Swift" | `game/trivia/answers.py` |
| The questions, and which come up | `game/trivia/packs.json`, `game/trivia/packs.py` |
| Everything the host says | `game/trivia/script.py` |
| The call and the tile | `facetime/trivia.py` |
| Cards and incoming texts | `imessage/trivia.py` |

## Call length

Chert ends calls at 15 minutes (`CALL_LIMIT`, [RULES.md](RULES.md) decision 17; it was 5 until Dec 27). Simulated calls, sign-up included but with everyone signing up at once:

| Players | Usual | Nobody ever answers |
|---|---|---|
| 2 | 4 to 8 min | 12:20 |
| 3 | 4 to 5 min | 9:35 |
| 4 | 4 to 8 min | 12:06 |

**A whole game doesn't fit in 5 minutes.** With `CALL_LIMIT=300` the host plays 2 to 4 questions and still ends in time.

## Texts used

Chert allows 100 messages an hour for the whole project, incoming ones included. A 👍 is free.

| Players | Cards sent | With sign-up | If every answer is texted |
|---|---|---|---|
| 2 | 26 | 30 | up to 54 |
| 3 | 30 | 36 | up to 54 |
| 4 | 52 | 60 | up to 84 |

Texts the host has to answer, like an unclear one, come on top. **One game fits. A second one with four players in the same hour can hit the limit.** The game still works then: the host reads everything out, and the options are on the tile.

## Times to change after a playtest

All in `facetime/trivia.py`: `ANSWER_SECONDS` (12), `NUDGE_SECONDS` (10), `STEAL_SECONDS` (12), and `full_laps` for the length of a game.

## Checklist for a real call

Nothing below has been tried on FaceTime yet. Use 3 or 4 iPhones and the command at the top, with texting on. Play one game normally, then one where people do the odd things on purpose.

**Before:** `ELEVEN_API_KEY` is set, `GAME_STORE` has no unfinished game, and no other game used many texts in the last hour.

| What to do | It should | Pass? |
|---|---|---|
| Call, and everyone texts to join | Professor Egg greets in her own voice, on the purple background. A dot fills for each player | |
| Listen to one question | It's clear, and the card arrives before the options are finished. Note the delay | |
| Look at the tile on the smallest phone | All four options can be read, also with everyone on screen | |
| Answer with a number, then with a name | Both count, and she reacts within about 2 seconds | |
| Answer while she's still reading the options | Note if it's heard, or has to be said again | |
| Answer by text | A 👍, and she moves on without waiting | |
| Say "ooh, good question", then answer | Only the answer counts | |
| Say "pass" | The next player can steal at once | |
| Say nothing | She asks once more, then it can be stolen after about 22 seconds. Note if that feels long | |
| Miss, and let the next player steal | Their name shows, the wrong option is gone, and they get the points | |
| Somebody else shouts the answer | It can count (known limit). Note how often it happens | |
| One player hangs up, another texts `LEAVE GAME` | The first one's turns time out. The second one's are dropped | |
| Stop the host mid-question, start it again and call back | The same question goes on with the same scores | |
| Finish the game | Drum roll, winner, dance, last card on the tile, and a recap to everyone | |
| Say "play again" | New questions, scores from zero, somebody else goes first | |
| Time both games | 4 to 8 minutes each, and she says goodbye before minute 15 | |

Write down which questions nobody got, which were too easy, and any answer that was heard wrong.
