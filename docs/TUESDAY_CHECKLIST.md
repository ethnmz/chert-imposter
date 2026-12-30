# Tuesday playtest checklist (Dec 29)

For Ethan, who hosts. Covers CHE-22, CHE-30, CHE-33, CHE-34, CHE-35, CHE-36 and CHE-45, all on `main`. The full list is in [SMOKE_TEST.md](SMOKE_TEST.md).

## Before the call

- [ ] `git pull` on `main`, then start the host as in the README, with `PLAYERS_FILE=players.json`. Without it the host runs a rehearsal and texts nothing.
- [ ] `ANTHROPIC_API_KEY` works. If it doesn't, the game still runs, but with ready-made questions and the built-in word pairs.
- [ ] `pip install -e ".[dev]"` has been run since Dec 28 (the ElevenLabs plugin is a new dependency).
- [ ] `.env` has `ELEVEN_API_KEY`, and the account has credits.
- [ ] To test recovery: `GAME_STORE` is set to a file path. It is off by default.
- [ ] Only one `chert dev` session is on the line.

## During the game

| Check | Do this | Pass if | Result |
|---|---|---|---|
| Quick clue (CHE-30) | Say one word the instant the host finishes "your clue?" | The host moves on without "I'm having trouble hearing you" | |
| Repeat out loud (CHE-30) | Stay quiet until the host offers text, then say the clue | It counts | |
| Text the clue (CHE-30) | Same, but text it | It counts once | |
| Missed clue (CHE-30) | One player stays silent throughout | Someone whose clue was heard still gets questioned | |
| Talking over the host (CHE-30) | Someone else talks through "your clue?" | The host's question quotes the right player's clue. Fail if it goes wrong in normal play | |
| Laughing on a turn (CHE-30) | Laugh, then give a clue | Only the clue is recorded | |
| Before the reveal (CHE-35) | Listen after the votes are in | A line or two of suspense, with no clue repeated | |
| Rematch (CHE-34, CHE-35) | Vote after round 1, then say "play again" | A second game starts, the host stays on, and the rules aren't repeated | |
| Word pairs (CHE-36) | Compare words after each game | Not obvious twins, and a new category each game | |
| Hang-up (CHE-22) | After giving a clue, one person hangs up, waits 20 s and rejoins | The game goes on. Afterwards, post only the log lines with `participant_feed` on CHE-22 | |

## Leaving the call (CHE-34)

- [ ] Say "we're done". The whole goodbye and the closing sound are heard, with nothing cut off.
- [ ] The host's tile leaves the FaceTime call within about 10 seconds.
- [ ] Everyone else is still on the call together.
- [ ] `chert dev` prints `Call ended.`
- [ ] The line answers a new call afterwards.
- [ ] If the host's tile stays: end the call in the Chert console, and note whether the log says "closing the room so the host leaves the call".

## Recovery (CHE-33), last, only if there is time

- [ ] During "round or guess?", kill the host process outright. Ctrl+C ends the saved game on purpose, so it doesn't test this.
- [ ] Start the host again and call back. The game carries on at the same step, and saved answers aren't asked for again.
- [ ] Do the same right after the last vote is in, before the reveal (CHE-45). The host says it dropped out, then does the reveal without a new vote.

## To decide on the call

- [x] CHE-40: after a tie, the group gets 30 seconds to agree on one of the tied players by text (RULES.md decision 27).
- [ ] CHE-39: Game #2.
