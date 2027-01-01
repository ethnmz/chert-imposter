# Internal smoke test (CHE-19)

One full game with 4 teammates before the friend playtest (`CHE-12`). Steps follow
the v1 game flow in [PRD.md](PRD.md). Mark each step pass or fail and note what broke.

## Before the call

- [ ] All Sprint 1 PRs are merged into `main` and `pytest` passes
- [ ] Every variable in `.env.example` is set in `.env`
- [ ] The server is running and reachable by Chert webhooks
- [ ] `/healthz` shows `imessage` and `facetime` as `true`
- [ ] 4 players are on iPhones with iMessage and FaceTime

## During the game

| # | Step | Pass? | Notes |
|---|------|-------|-------|
| 1 | Host joins the group FaceTime call through Add People | | |
| 1 | Host greets, confirms every player's name, explains the rules | | |
| 2 | Every player gets a private iMessage in the same format | | |
| 2 | Exactly one player has the different word and is not told | | |
| 3 | Host announces a speaking order and hears each verbal clue | | |
| 3 | A clue sent by iMessage is accepted when audio fails | | |
| 4 | Host questions a vague clue without exposing the Impostor | | |
| 5 | After a round, everyone texts ROUND or VOTE at once. Nobody is asked out loud, and the host decides as soon as the last text lands (15 s at most) | | |
| 5 | Speaking order rotates in the second round | | |
| 6 | Discussion stays open until someone says "let's vote" or texts VOTE (60 s at most), then everyone is asked to text a name | | |
| 6 | Every texted vote is counted, and nobody hears a vote before they are all in | | |
| 7 | Reveal names the Impostor and both words, and handles a tie | | |
| 7 | Winner appears on the host's FaceTime camera | | |
| 7 | Recap arrives in the group iMessage chat | | |
| 8 | A second game starts in the same call | | |
| 8 | Host leaves without ending the call | | |

## Game rules (CHE-11, CHE-16)

These check the rules in [RULES.md](RULES.md) and the cases in [EDGE_CASES.md](EDGE_CASES.md). Most need someone to play badly on purpose, so pick who does what before the call. Rows marked † need #13 merged (it includes the #17 host update).

**Calls use the full game** now that Chert allows 15 minutes ([RULES.md](RULES.md#two-formats-quick-and-full), decision 17). Rows marked "quick" need `GAME_FORMAT=quick`.

| Step | How to trigger it | Pass? | Notes |
|------|-------------------|-------|-------|
| Round cap † (full only) | Text ROUND after rounds 1 and 2. After round 3 the host says it was the last round and starts the timer without asking. | | |
| Majority on a split (full only) | 2 text ROUND, 2 text VOTE. The group votes (a tie means vote). Also try 1 ROUND and nobody else answering: after 15 s, another round starts. | | |
| Quick game length (quick) | Time the call from answer to "play again" with 4–5 players. It must stay under Chert's 5:00 even when the talk runs the full 60 s; note when the vote starts. After the clues the host reacts, grills at most one player, and opens the discussion. The recap card arrives while the host reads the scores (never before the Impostor is named). The winner card goes up as the host says goodbye, and the host ends with "Just call me back" instead of asking to play again. | | |
| Returning player | Someone already in `players.json` texts "hi" at the start. They join under their saved name. | | |
| New player | Someone not in the file texts their name and number. They join, and on the next call "hi" is enough. | | |
| Calling the vote | Talk for a bit, then one player says "okay, let's vote". The host says "Vote called" within about a second and asks everyone to text a name. On another game, have someone text VOTE instead. Also say "I'm not ready to vote" first: it must not start the vote. | | |
| Discussion cap | Keep talking without calling the vote. The host warns at 10 seconds left and says "Time's up" at 60 s. | | |
| Short, quick clue (CHE-30) | One player says a one-word clue ("white") the instant the host finishes "your clue?". The host moves on without "I'm having trouble hearing you". | | |
| Talking over the host (CHE-30) | On one player's turn, someone else starts talking while the host is saying "your clue?" and carries on past it. The player then gives their clue. Note whose words the recap shows as the clue. Known risk: the host hears one mixed feed, so the other person's words may be taken as the clue. Fail if that happens in normal play, not just when forced. | | |
| Missed clue (CHE-30) | One player stays quiet until the host offers text, then says the clue out loud. It counts. | | |
| Grilling (CHE-47) | Over a 3-round game, the host grills at most one player a round, and in most rounds nobody. Two players give the same clue with Claude off (no `ANTHROPIC_API_KEY`): one of them is grilled. | | |
| Another game only if it fits | Play a 3-round game, then say "play again". With time for another game, a second one starts. Near the end of the call (after about 7 minutes with 3 players, or about 5 with 8), the host says "call me back" and doesn't ask. No game is cut off by Chert's 15:00. Note the call time at each reveal. | | |
| Self-vote | One player texts their own name. They get a text back listing the other players, and can vote again. | | |
| Tied vote | Split the votes 2 and 2. The host names the tie and gives you 30 seconds. Once 3 of 4 text the same name, it moves on at once. On another game, don't agree: the Impostor wins. | | |
| No interrogation leaks | Over the whole game, no question from the host says either secret word. | | |
| Secret word as a clue | Someone says their own word as a clue. The host accepts it without comment. | | |
| "ok" to the word text | Reply "ok" to the word text. The clues start about 5 s after the host says the words are out, whether or not anyone replies, and the "ok" isn't taken as a clue. | | |
| Missing vote | One player doesn't vote. The host names them once after about 15 s, closes the vote at 30 s, and the game goes on. | | |
| Vote reveal | The host reads who voted for whom, matching what each player texted, then names the Impostor. | | |
| Player drops mid-round | A player who has already given a clue hangs up. Known gap: the host can't see who left on Chert's single feed, so each of their later turns times out (about 30 s), and the vote waits its full 30 s before they abstain. Note how long the wait feels. | | |
| Leave by text | A player texts `LEAVE GAME` mid-round. They get a goodbye text, later turns skip them, and the recap doesn't reach them. If it's the Impostor, the game ends with no points. | | |
| Text that can't be delivered † | Only if it happens: that player sits out this game and plays the next. The host says so. | | |
| Play again (full only) | Second game: new words, new Impostor pick, and scores carry over. | | |

## Record

- Date and players:
- Total time for one game:
- Host response delay (rough seconds):
- What broke:
- Where players got confused:
- Fixes needed before `CHE-12`:
