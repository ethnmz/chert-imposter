# Impostor: Rules and Host Script (CHE-11)

The rules the AI host enforces, and where each one lives in code. Game state is
plain code in `game/machine.py`. What the host says is in `game/script.py`.
Word pairs are in `game/words.py`.

## Two formats: quick and full

Chert ends every FaceTime call at **15 minutes** (since Dec 27; it was 5). Calls use the **full game**
by default (`GAME_FORMAT=full`, decision 17). The quick game, made for the old 5-minute limit, is still
available with `GAME_FORMAT=quick`. Both are in `game/machine.py`. The host picks one when it creates
the game. `Game()` defaults to `FULL`. The format is saved with the game, so a restart keeps it.

| | Quick | Full |
|---|---|---|
| Clue rounds | 1, no "another round or guess?" step | up to 3 |
| Interrogation questions per round | 1 | 2 |
| Discussion | until a player calls the vote, at most 60 s | same |
| Said about the game at the start | `rules(QUICK)`: just the premise, 13 words | `RULES`: the premise and the choice after each round, 27 words |
| Line before the reveal | 1 or 2 sentences, under 25 words | 1 or 2 sentences, under 35 words |
| After the reveal | Goodbye: "call me back" for a rematch (`call_back`) | "Play again?" in the same call, if another game still fits (otherwise `call_back`) |

**Estimated length on a real call** (CHE-32), from a time model of the host script that matched Akshi's
measured first game to within 3 s, scaled up 15% to real-call speed. It assumes 40 s of talk and a 15 s
text vote when typical, and the full 60 s and 30 s in the worst case. "Round or guess?" was texted
then (decision 18): 8 s when typical, the full 15 s in the worst case. It is now a 5 s spoken window
(decision 31), so these numbers are about 10 s a round on the cautious side. The worst case also includes a tied
vote that the group argues over to the end (decision 27), about 45 s.

| Players | First full game, 1 round | First full game, 3 rounds | Worst first game (3 rounds, 45 s check-in) | Worst for another game |
|---|---|---|---|---|
| 3 | 5:07 | 7:26 | 9:39 | 8:11 |
| 5 | 5:27 | 8:14 | 10:28 | 8:59 |
| 8 | 5:56 | 9:27 | 11:40 | 10:11 |

So one full game always fits in 15:00. A second one fits only after a short first game, which is why
"play again?" depends on the time left (decision 17).

The sections below describe the full game. Quick differs only as shown in the table.

## Players

- 3 to 8 players. The PRD targets 4 to 8; 3 is allowed so a 4-person game survives one drop.
- Names come from speech, so they match ignoring case and spaces ("maryjane" is "Mary Jane").
- Someone who joins mid-game is dealt in at the next game.

## Words

- Each game has a **category** and two words. Everyone gets the **common** word except one random player, the **Impostor**, who gets the **odd** word.
- The Impostor is **not told** they're the Impostor. Every private text has the same format, so the message gives nothing away.
- A pair is valid if both words are non-empty, at most 30 characters, different, and neither contains the other ("Fish" vs. "Swedish Fish" is rejected).
- `choose_pair` asks Claude for a fresh pair, checks it in code, and falls back to the curated pairs in `WORD_BANK` if anything goes wrong. Pairs already played are avoided, and so are obvious twins like Tennis / Pickleball (decision 23). Which word is the odd one is random.

## Clue rounds

- Round 1's speaking order is random. Each later round starts one player further along.
- Each player gives one clue, by voice or by text if audio fails. While the host waits for a text, saying the clue again also counts (CHE-30). A player who doesn't answer before the host's timeout is skipped.
- Saying your secret word as your clue is allowed. It's a bad move, not a rule break.

## Mini-round interrogation

- After each clue round, the host asks up to **2** questions. Each roasts the clue, never the person, and goes equally hard on everyone, so a roast means nothing by itself (decision 19).
- Who gets asked is decided in code, vaguest clue first: a skipped clue, then a clue someone else also gave, then the shortest. Anyone can be asked, the Impostor included, so being questioned means nothing by itself.
- At least one question is about a clue the host heard, if there is one (CHE-30). So in a quick game, with its single question, a missed clue doesn't use up the questioning.
- Claude may phrase the questions, but it is never told the words or who the Impostor is. A question that names either word, or doesn't address the right player, or runs past 30 words, is replaced by a ready-made one.
- The host reacts to the round (`clues_heard`) while Claude writes the questions, and answers the round's last explanation with a `comeback`.

## Another round or vote

- The host asks once, and everyone shouts it at the same time: "round" or "vote" (decision 31). For 5 seconds (`DECISION_SECONDS`) the host listens to the whole call. With texting, a texted ROUND or VOTE counts too.
- Every "round" or "vote" heard counts once, and so does each player's text. The call is one mixed track, so the host can't tell who said what: one player saying it twice counts twice. Each answer gets a pop.
- More "vote" than "round" means vote. A tie, or nothing said, means **another round**.
- There are at most **3** clue rounds. After the third, the host skips this question and the game goes straight to discussion.

## Discussion and voting

- Open discussion until any player calls the vote: say "let's vote" on the call, or text `VOTE`. If nobody does, voting starts after 60 seconds (`DISCUSSION_SECONDS`), with a spoken warning at 10 seconds left. The host says "Vote called" or "Time's up".
- Everyone then texts the host one name, all at the same time. The host gives one reminder after 15 seconds and closes the vote after 30, or as soon as every vote is in. (In a rehearsal with no texting, it asks each player out loud instead.) You can't vote for yourself. You can change your vote until the last one is in. Missing votes when time runs out count as abstentions.
- Votes are secret until every vote is in. Before that the host only says who still has to vote.

## Breaking a tie

- If two or more players tie for the most votes, the host names them and the group has **30 seconds** (`TIEBREAK_SECONDS`) to agree on one of them (decision 27).
- Everyone texts the host the name they agreed on. It counts as soon as **more than half** the players have texted the same name (2 of 3, 3 of 4, 3 of 5). You can't text your own name, and you can change your answer until then.
- If time runs out first, the tie stands and the Impostor wins.
- A rehearsal with no texting has no tiebreak: the tie stands.

## Reveal

- **The group wins** only if the Impostor alone has the most votes, or is the one the group agrees on after a tie.
- **The Impostor wins** if someone else has the most votes or is agreed on, the group can't break a tie, or nobody voted.
- If the Impostor leaves the call, or too few players are left, the game ends with no points.
- The host builds suspense in a sentence or two (Claude, optional) without going back over the clues (decision 21), then who voted for whom, then the facts: who the Impostor was, both words, and the result. The facts always come from code (`reveal_facts`), never from Claude.
- If the host restarts after the votes are counted but before it finishes the reveal, it repeats the reveal with the saved votes (decision 20).

## Scoring

- Each player on the winning side gets 1 point. Scores carry across games in the same call.

## Play again

- After the reveal, players can start a new game in the same call or end the session. The host leaves without ending the FaceTime call.
- The host asks "play again?" only if another game still fits before Chert ends the call: the time left must cover the worst case for another game with this many players (`Format.worst_case_seconds`) plus 30 seconds. Otherwise it says goodbye and asks the group to call back for a rematch (`call_back`). A new call starts with scores from zero.
- Quick game: always one game per call.
- The iMessage recap card goes to each player privately right after the spoken reveal, before the 10 s winner card, so a call that ends early still gets it.

## Host script order

| Phase | Lines (`game/script.py`) |
|---|---|
| Lobby | `welcome`, `rules(format)`, `player_joined_mid_game`, `game_full`, `name_taken` |
| Words | `words_sent`, `sat_out`, `redeal` |
| Clues | `round_start`, `your_turn`, `text_fallback_hint`, `clue_skipped` |
| Interrogation | `clues_heard`, `interrogation_questions`, `comeback` |
| Decision | `decision_by_text`, `waiting_for_decisions` (spoken `decision_prompt` without texting), `decision_result`, or `last_round_done(max_rounds)` when the game skips it |
| Discussion | `discussion_start`, `discussion_warning`, `discussion_end` |
| Voting | `vote_by_text`, `waiting_for_votes`, `votes_in` (rehearsal: `ask_vote`, `vote_unclear`, `no_self_vote`) |
| Tiebreak | `tie_start`, `tie_warning`, `tie_end` |
| Reveal | `reveal_story`, `votes_reveal`, then `reveal_facts`, `scoreboard`, `winner_caption` (camera) |
| After | `play_again_prompt`, `goodbye` (full); `call_back` (quick) |

The iMessage recap is built by `imessage/play.py` (CHE-18).

## Decisions for Aditri to confirm

Ethan's draft of the state machine (PR #4) made these calls. They are written above as the current rules:

1. 3 to 8 players.
2. A tie on "another round or vote", or silence, means another round (decision 31). The round cap ends the game.
3. The group wins only if the Impostor alone has the most votes. A tie lets the Impostor win. (Since decision 27, only if the group can't break it.)
4. 1 point per player on the winning side.
5. Later rounds rotate the order by one.
6. No self-votes; votes can change until the last one is in.

## Decided Dec 17 (Ethan)

7. **A round cap of 3.** After the third clue round the host skips "another round or vote" and the game goes straight to discussion. `MAX_ROUNDS` in `game/machine.py`; the host says `script.last_round_done()`.
8. **A player whose secret-word text can't be delivered sits out that game**, and the host says so out loud. They keep their score and are dealt in at the next game. `deal_words_or_remove` in `imessage/play.py`. If that player was the Impostor, the game ends with nobody scoring and the host starts a new one.
9. **Saying the secret word as a clue is allowed.** It's a bad move, not a rule break. No code rule.

## Decided Dec 19 (Aditri)

10. **(Replaced by decision 17, Dec 27.) The quick game is the format for calls while Chert's 5-minute limit applies.** One clue round with no "another round or guess?" step, 1 interrogation question, a short discussion (now up to 60 s, decision 13), shorter rules and a shorter story. The full game stays in code for when a longer call limit is available.

## Changed Dec 21 after the first playtest (CHE-31)

11. **A quick game opens with just the premise, not a rules walkthrough.** The playtest found the spoken rules redundant: each step's own line already says what to do (the word arrives by text, "Ana, your clue?", "who's the Impostor?"). `rules(QUICK)` is now "One of you is the Impostor, with a different secret word. Let's find them." This saves about 15 s of the 5-minute call.
12. **Word pairs don't repeat across calls.** A quick game is one game per call, and the list of played pairs used to last only for the call, so the same pair kept coming back. `game.words.PlayedPairs` now keeps the last 40 pairs in `played_pairs.json` (`PAIR_HISTORY`). Every pick avoids them, in either word order and ignoring case. The category is also picked in code, away from the last 3, so Claude doesn't get the same prompt every time. Within one full game, the rounds still share a word on purpose.

## Decided Dec 22 (Aditri, CHE-26)

13. **Any player can call the vote, with a 60-second cap.** The playtest found 20 s of talk too short. Discussion now stays open until someone says "let's vote" (also "ready to vote", "time to vote", or just "vote"; "can we vote"; "not ready to vote" doesn't count) or texts `VOTE` or `LET'S VOTE` as the whole message. Other texts during discussion get a reply saying how to call the vote. The cap keeps the reveal inside Chert's 5-minute call: about 1:00 to 2:05 is left for talk, depending on group size and check-in (CHE-26 comment, Dec 21). Voice can't tell who spoke, so the host listens to the whole call. A false trigger only starts the vote early. `facetime.host.discuss`, `facetime.answers.calls_vote`, `imessage.play.is_vote_call`.

## Changed Dec 27 after the first playtest (CHE-29)

14. **No "Reply OK" step.** The clues start 5 seconds after the word texts go out (`WORD_PAUSE`). An "ok" is still never taken as a clue.
15. **Votes are texted, and secret until they're all in.** Going around the call out loud was awkward, and later voters heard the earlier votes. Text is the only way to vote on a real call: whoever doesn't text within 30 seconds (`VOTE_SECONDS`) abstains. The host then reads out who voted for whom, just before naming the Impostor. `facetime.host.collect_text_votes`, `game.script.votes_reveal`.
16. **Players are remembered between calls (CHE-27).** `players.json` holds each player's name and number. Someone in it texts anything to join under that name. A new player texts their name and full number once, because Chert shows only a sender's last 4 digits, and is saved. Everyone still sends one text per call: the host can't see who is on it. Check-in ends once at least 3 players are in and nobody new has joined for 10 seconds, after 20 seconds at the earliest and 45 at the latest.

## Changed Dec 27: calls last 15 minutes (CHE-32)

17. **The full game is the default, and "play again?" depends on the time left.** Chert raised its call limit from 5 to 15 minutes, which replaces decision 10. One full game always fits, even in the worst case (8 players, 3 rounds, slow check-in and a tied vote: about 11:40). A second game would sometimes be cut off, so the host offers one only when the time left covers another game's worst case plus 30 seconds (`facetime.host.host_session`, `call_limit`). That's about 8:40 with 3 players and 10:40 with 8, from when the host joins. `CALL_LIMIT` (default 900 seconds) and `GAME_FORMAT` (default `full`) can be changed in `.env`. The 60-second discussion cap (decision 13) stays as it is. The full game also drops its spoken rules walkthrough, as the quick game did in decision 11: it now opens with the premise and the choice after each round, 27 words. The old walkthrough still promised 30 seconds of talk and spoken votes.

## Decided Dec 27 (Aditri): "round or guess?" is texted

18. **Everyone texts "round or guess?" at once.** Going round the call asking each player had the same problems as spoken votes (decision 15): it was slow, and later players heard the earlier answers. Now the host asks once ("Text me ROUND or VOTE. Most texts win; a tie means we guess.") and waits up to 15 seconds (`DECISION_SECONDS`), stopping early once everyone has answered. Missing answers aren't counted, and a tie or no answers means guess, as before. `facetime.host.collect_text_decisions`, `game.script.decision_by_text`. This takes a fixed 15 s at most instead of a few seconds per player, so another game's worst case is now about 7:26 with 3 players and 9:26 with 8 (it was 7:23 and 10:23).

## Changed Dec 28 after the second playtest (CHE-41)

19. **The host roasts, and wastes less time between phases.** The playtest wanted faster transitions and sharper jokes. Questions, comebacks and the reveal now roast the clues. They never accuse anyone or hint at who the Impostor is, and Claude still isn't told the words or the Impostor when it writes questions. Round 1 reads the order once and goes straight to the first clue; later rounds skip the order, since each player is called by name. The reveal story is written while players vote, instead of after the last vote. The time players get to answer is unchanged.

## Decided Dec 29 (Aditri): an unfinished reveal is repeated (CHE-45)

20. **A restart never loses the result.** If the host restarts after the votes are counted but before it has finished the reveal (scores read, recap sent), it says "Sorry, I dropped out for a second. I've still got your votes, so here's the reveal." (`script.back_for_reveal`) and repeats the whole reveal from the saved game. Nobody votes again, scores aren't added twice, and "play again?" follows as usual. The saved game marks the reveal finished only after the scores and recap (`Game.revealed`, `mark_revealed`), so a restart partway through repeats it, and the recap may then be sent twice. A game that ended before any clue (a word text failed) is never revealed, as before. Games saved before this change are treated as revealed.

## Changed Dec 29 after the second playtest (CHE-35)

21. **The clues aren't recapped before the reveal.** Players had just heard them, and the questions had already roasted them. The reveal story is now one or two sentences of suspense about how the game went. Claude is told not to retell any clue or name a player, and code replaces a draft that repeats a clue or runs long (`script.reveal_story`).
22. **No rules on a rematch.** In the same call the host only says "Game 2. New words." In a new call, the rules are skipped when everyone who checked in was already in `players.json` before the call. One new player is enough to hear them (`facetime.host.welcome`, `veterans`).

## Changed Dec 29 after the second playtest (CHE-36)

23. **Word pairs are less obvious and more varied.** Twins and rivals (Tennis / Pickleball, Coke / Pepsi) made the Impostor too easy to spot. The two words now share a setting, a feeling or a use instead (Karaoke / Comedy club). `WORD_BANK` went from 36 to 74 pairs in 27 categories. Claude is told to avoid the first pair anyone would think of, and code rejects the ones in `OBVIOUS_PAIRS`. A new pair's category now differs from the last 6 (it was 3), and 100 played pairs are remembered (it was 40).

## Changed Dec 29 (Ethan): ready-made lines carry the game (CHE-41)

24. **The host is fine without Claude.** There's no working Claude key for tonight's playtest, so the ready-made lines were expanded: 18 roasts, 6 for a missed clue, 7 comebacks, 9 reactions to a round and 7 lines before the reveal. Each game starts at a different place in the lists (`script.variety`, from the game's words), so games and calls don't sound the same. No line repeats within a game.

## Changed Dec 30 (Ethan): no silent waits (CHE-41)

25. **"Round or guess?" is never silent, and clues are quoted cleanly.** On the Dec 29 call the longest pauses were this step: the host waited for texts and said nothing. Now each answer gets a pop, like a vote, and after 6 seconds (`DECISION_REMINDER`) the host names who still has to text. The wait is still 15 seconds; the reminder adds about 3. When the host repeats a clue it drops a leading "um" and the final full stop (`game.script.quoted`), and the same cleaned clue decides who gets questioned. (Spoken clues are now saved without the "um" too: decision 26.)

## Changed Dec 30 (Ethan): "um" isn't a clue (CHE-46)

26. **Thinking sounds are dropped from spoken clues and explanations.** Before, "Um..." and a short pause ended a player's turn with "Um" as their clue. Now "um", "uh", "er" and "hmm" are removed wherever they come up, as are "like," and "so," at the start (`game.script.without_fillers`). If nothing else was said, the host keeps listening until the usual time runs out. Texted clues are saved as typed. Votes and yes/no answers are unchanged.

## Changed Dec 30 (Ethan): the round's clues on screen (CHE-53)

- **After each round the tile lists every player's clue** for 5 seconds, next to their name. With more than four players they come in two cards, 3 seconds each. Only clues already given are shown, and a player's turn or the countdown takes over at once.
- **The host reacts to each clue** with one of three looks, always in the same order, whoever is speaking. No look depends on who the Impostor is.

## Decided Dec 30 (Ethan and the group): the group breaks a tie (CHE-40)

27. **After a tie, the group talks it out and texts in one name.** Before, any tie let the Impostor win. A second secret vote was the other option; the group preferred to argue it out. Players get 30 seconds. One text isn't enough to settle it, or the Impostor could send the wrong name first, so more than half the players have to text the same one. The Impostor alone can never decide it, and everyone else together always can. If they don't agree in time, the Impostor wins as before. The tiebreak runs even when the Impostor isn't one of the tied players, because skipping it would give that away. `Phase.TIEBREAK` and `record_pick` in `game/machine.py`, `facetime.host.break_tie`. It adds about 45 seconds to a game's worst case, so "play again?" needs that much more time left in the call.

## Decided Jan 1 (Ethan): picture cards instead of blocks of text (CHE-76)

28. **The secret word, the vote and the recap are picture cards**, in the video tile's colours with the mascot. Every game follows the same rule: `docs/TEXTING.md`.
    - **The vote card** goes out as the host asks for votes. It numbers the players, and a vote can be the number or the name. Numbers are the same on every card and don't move if someone leaves.
    - **The recap goes to each player privately**, because Chert's group chats can't take pictures. Before, it was one text in the group chat.
    - **A clue, vote or answer that counted gets a thumbs up** instead of a "received" text.
    - **If a picture can't be sent**, that player gets the same thing as text. Only a player who gets neither sits out (decision 8).

## Decided Jan 1 (Aditri): "round or vote?" is shouted out (CHE-49)

31. **"Round or vote?" is said out loud, all at once, in a 5-second window.** Ethan asked for it spoken (CHE-49), since texting it slowed the game even with the pops and reminder of decision 25. The host says "Another round, or guess the Impostor? Round, or vote? Go!" (with texting: "Say it or text it.") and listens to the whole call for 5 seconds (`facetime.host.collect_decisions`, `DECISION_SECONDS`). The call is one mixed track, so the host can't tell who said what. Every "round", "another round", "one more", "vote", "let's vote" or "guess" heard counts once (`facetime.answers.count_decisions`; "no more rounds" and "don't vote" don't), added to the texts (`Game.hear_decision`, saved with the game). More votes than rounds means vote; **a tie or silence now means another round**, replacing decision 18's tie rule. The 3-round cap still ends every game. Nobody is asked by name any more, rehearsals included. The trade-off, accepted by Aditri: one loud player can count more than once, and "what round is it?" said in the window counts as a round. Replaces decisions 18 and 25 for this step.
