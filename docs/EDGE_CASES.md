# Impostor: Gameplay Edge Cases (CHE-16)

Every way the game loop can go off the happy path: what should happen, who
owns it, and whether it's handled. The rules themselves are in `docs/RULES.md`
(CHE-11).

The game (`/game`) never waits or keeps time. The host (FaceTime, CHE-20) owns
every timer, and the texting side (CHE-18) owns message delivery. When a timer
runs out, the host calls the matching `close_*`, `skip_*` or `end_*` method
and the game goes on with what it has. Any action not allowed in the current
phase raises `GameError` and changes nothing, so the host can try something
else.

**Status key.** Done: handled and tested. Host: the game supports it, and the host has to call the right method. Open: needs a decision or code.

## Joining and leaving

> [!WARNING]
> **The host can't detect a silent hang-up yet (CHE-22).** A player who texts `LEAVE GAME` to the line is removed within a few seconds. But Chert delivers the whole FaceTime call as one bridge participant, so nothing calls `remove_player` for someone who just hangs up. The game handles every drop below (tested), but in a real call a dropped player only times out: each of their turns takes about 30 s to skip, and their vote is an abstention. If the Impostor drops, the game goes on instead of ending. Chert's participant feed (`chert.participants`) should show who left, but nothing arrived on the calls we have logs for: see [FACETIME_TEST.md](FACETIME_TEST.md#who-is-on-the-call-che-22). A silent player is only skipped, never removed, until the team decides otherwise. Rows below marked "Done" are done in the game only.

| Case | What happens | Owner | Status |
|---|---|---|---|
| Player joins mid-game | They wait (`game.waiting`) and are dealt in at the next game. Host says `player_joined_mid_game`. | game, host | Done |
| A 9th player joins | `add_player` raises. Host says `game_full`. | game, host | Done |
| Two players with the same name | `add_player` raises. Host says `name_taken` and asks for a nickname. Names compare ignoring case and spaces. | game, host | Done |
| Player texts `LEAVE GAME` | They're removed in any phase, get a goodbye text, and get no recap. Their score stays on the scoreboard. If it's their turn, the host may still wait up to 15 s. | iMessage | Done |
| Player leaves while the words are going out | They're out for the session, not sitting out. The deal goes on. | iMessage | Done |
| Player drops while players read their words | They're removed. The clues start after the pause. | game | Done |
| Current speaker drops | Their turn passes to the next speaker. | game | Done |
| Player drops after speaking | Their clue stays in the record. The turn doesn't move. | game | Done |
| Last speaker of a round drops | The round ends and the interrogation starts. | game | Done |
| Player drops while being questioned | `record_interrogation` raises for them. The host skips to the next question. | host | Host |
| Player drops during "another round or vote" | Their answer is removed. If everyone left has answered, it's decided. | game | Done |
| Player drops during voting | Their vote is removed, and anyone who voted for them votes again. | game | Done |
| The Impostor drops | The game ends at once with no points (`impostor_left`). | game | Done |
| Fewer than 3 players left | The game ends with no points (`not_enough_players`). | game | Done |
| Player drops and rejoins mid-game | They come back as a waiting player for the next game. Their old clues stay under their name. | game | Done |
| Everyone leaves the call | Host calls `end_session` and leaves. | host | Host |
| The game ends, or the host crashes | After the goodbye the host closes the LiveKit room, so the Chert line leaves the FaceTime call too. The group stays on. | host | Done (CHE-34) |
| Play again with too few players | `start_game` raises and nothing changes. Host asks for more players. | game, host | Done |

## Secret words

| Case | What happens | Owner | Status |
|---|---|---|---|
| A player's text can't be delivered | `deal_words` returns the players it couldn't reach and texts the rest. | iMessage | Done (#8) |
| ...and what the host does next | The word can't be said on the call, since everyone would hear it. `deal_words_or_remove` takes that player out of this game (they keep their phone and score, and are dealt in next game), and the host says so out loud. If they were the Impostor, the game ends with nobody scoring and the host starts a new one. | iMessage, host | Host |
| Nobody replies to the word text | No reply is needed (CHE-29). The clues start after a 5 s pause. | host | Done |
| An "ok" arrives during clues | It is ignored, not taken as a clue. | iMessage | Done (#8) |
| Claude is down or suggests a bad pair | `choose_pair` uses the curated list. | game | Done (#9) |
| The same pair twice in one session | `choose_pair` avoids pairs already played until the list runs out. The host keeps the `used` set. | game, host | Done (#9) |
| Chert shows only the last 4 digits of a sender | A new player texts their name and full number, which must end with those 4 digits. Both are saved in `players.json` for later calls. | iMessage | Done (CHE-27) |
| Two players' numbers end in the same 4 digits | Their texts can't be told apart, so the second one can't join and is told why by text. If both are already saved, each has to text their full number to join. | iMessage | Done (CHE-27) |
| A new player picks a saved player's name | They're asked for a different name. | iMessage | Done (CHE-27) |
| A new player texts only a name | Chert hides their number, so they get no reply. The host's spoken reminder asks for name and number. | iMessage, host | Known gap |

## Clues

| Case | What happens | Owner | Status |
|---|---|---|---|
| Speech-to-text fails | The player texts their clue (`source="text"`). Host offers this with `text_fallback_hint`, and still takes the clue by voice while it waits. | host, iMessage | Done |
| Player answers over the end of the host's prompt, or the prompt echoes from a phone | What they say after the prompt counts, and the echo is stripped (clues and explanations only). Speech from before the prompt is dropped. | host | Done (CHE-30) |
| One clue is missed in a quick game | The single question goes to a player whose clue was heard. | game | Done (CHE-30) |
| Speaker says nothing | Host times out and calls `skip_clue`. The clue is recorded as skipped. | host | Host |
| Someone speaks out of turn | `record_clue` raises for anyone but the current speaker. The host ignores it. Texts get "it's X's turn" back. | game, iMessage | Done |
| Empty clue | Rejected. The speaker still has the turn. | game | Done |
| A player says the secret word as their clue | Allowed. It's a bad move, not a rule break, and the group can call it out. No code rule. | rules | Done |
| Everyone skips | The round ends. The interrogation asks the skipped players. | game | Done |

## Interrogation

| Case | What happens | Owner | Status |
|---|---|---|---|
| Claude is down | Plain questions are used. | game | Done (#9) |
| Claude's question names a secret word | It is replaced by a plain question. Claude is never told the words. | game | Done (#9) |
| Player doesn't answer | Host moves on and calls `end_interrogation` when done. Answers are optional. | host | Host |

## Another round or vote

| Case | What happens | Owner | Status |
|---|---|---|---|
| Split decision | Whatever was said or texted most wins. A tie means another round (decision 31). | game | Done |
| Nobody answers | After 5 s the host calls `close_decision`: another round. After round 3 nobody is asked. | game, host | Done |
| A player changes their answer | By text, the latest counts. Said out loud, everything heard counts. | game | Done |
| One player shouts twice, or says "round" in passing | It counts twice, or as a round: the call is one track (decision 31). | host | Accepted |
| The group keeps picking "another round" | After round 3 (`MAX_ROUNDS`) the question is skipped and the game goes straight to discussion. | game | Done |

## Voting

| Case | What happens | Owner | Status |
|---|---|---|---|
| Self-vote | Not recorded. The player gets the other names by text (rehearsal: the host says `no_self_vote`). | iMessage, host | Done |
| A name the game doesn't recognize | Not recorded. The player gets the list of names by text (rehearsal: the host says `vote_unclear`). | iMessage, host | Done |
| A text names several players or nobody | The player gets the list of names back. | iMessage | Done (#8) |
| A player texts a second vote | The latest one counts, until the last vote is in. | game | Done |
| Some players never vote | One spoken reminder at 15 s, then the host calls `close_voting` at 30 s. Missing votes count as abstentions. | game, host | Done |
| Nobody votes | The Impostor wins. | game | Done |
| A tie for the most votes | The group gets 30 s to agree on one of the tied players by text (`Phase.TIEBREAK`). It counts once more than half have texted the same name. | game, iMessage, host | Done (CHE-40) |
| Nobody breaks the tie in time | The Impostor wins. The reveal names who was tied. | game | Done (CHE-40) |
| One player texts a pick for everyone | It isn't enough on its own, so the Impostor can't decide it. | game | Done (CHE-40) |
| A pick that's unclear, their own name, or not one of the tied players | Not recorded. They get a text back with the names they can pick. | iMessage | Done (CHE-40) |
| A tied player drops during the tiebreak | Picks for them are dropped. If only one tied player is left, that one is accused. If the Impostor drops, the game ends with no points. | game | Done (CHE-40) |
| The host restarts during the tiebreak | It names the tied players again and restarts the 30 s. Votes and picks are kept. | game, host | Done (CHE-40) |
| Results leaking before every vote is in | Votes come by text, and nothing is said until voting closes except who still has to vote (`waiting_for_votes`). | game, host | Done |

## Reveal and after

| Case | What happens | Owner | Status |
|---|---|---|---|
| Claude's story names a word or fails | The plain story is used. Who won always comes from code. | game | Done (#9) |
| A picture card can't be drawn or sent | That player gets the same thing as text. After an unclear error they may get both. If one of the two secret words can't be drawn, everyone gets text, so nobody stands out. | iMessage | Done (#8) |
| Someone joins during the reveal | They play the next game. | game | Done |
| Play again | Scores carry over. A new Impostor and pair are picked. | game | Done |

## Host crash

| Case | What happens | Owner | Status |
|---|---|---|---|
| The host process restarts mid-game | `GameSession` saves after every action and reloads on start. | session | Done (#6) |
| A timer was running at the crash | Timers aren't saved. **On restart, the host restarts the timer for the current phase.** | host | Host |
| Restore and replay | `Game.from_dict(game.to_dict())` gives the same game, and it plays on to the same result. | game | Done |
| Restart after the votes are counted, before the reveal is finished | **The host says it dropped out and repeats the reveal with the saved votes.** Nobody votes again and nobody scores twice. Then it asks "play again?" as usual. A reveal it finished isn't repeated (`Game.revealed`, `reveal_pending`). | game, host | Done (CHE-45) |

## Decisions made Dec 17 (Ethan)

1. A player whose secret-word text can't be delivered is removed for that game, and the host says so.
2. Saying the secret word as a clue is allowed. No code rule.
3. The game is capped at 3 clue rounds.
