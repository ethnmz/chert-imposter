# Impostor: Rules and Host Script (CHE-11)

The rules the AI host enforces, and where each one lives in code. Game state is
plain code in `game/machine.py`. What the host says is in `game/script.py`.
Word pairs are in `game/words.py`.

## Two formats: quick and full

Chert ends every FaceTime call at 5 minutes, and a full game doesn't fit (CHE-7, Dec 18). So the
session runs one of two formats, `QUICK` or `FULL` in `game/machine.py`. The host picks one when it
creates the game. `Game()` defaults to `FULL`. The format is saved with the game, so a restart keeps it.

| | Quick | Full |
|---|---|---|
| Clue rounds | 1, no "another round or guess?" step | up to 3 |
| Interrogation questions per round | 1 | 2 |
| Discussion | 20 s | 30 s |
| Said about the game at the start | `rules(QUICK)`: just the premise, 13 words | `RULES`, 102 words |
| Reveal story | 2 sentences, under 40 words | 3 to 4 sentences, under 80 words |
| After the reveal | Goodbye: "call me back" for a rematch (`call_back`) | "Play again?" in the same call |

**Estimated length of a first game on a real call**, including setup and word texts, at today's measured
speeds: quick about 3:50 for 3 players, 4:15 for 4, 4:35 for 5 and 5:00 for 6. The full game takes
about 5:10 for 3 players and one round, and longer with each round or player. So **use quick with up
to 5 players** while the 5-minute limit applies. The estimate comes from a time model of the host
script. It matched Akshi's measured first game to within 3 s, with real calls running about 15% slower.

The sections below describe the full game. Quick differs only as shown in the table.

## Players

- 3 to 8 players. The PRD targets 4 to 8; 3 is allowed so a 4-person game survives one drop.
- Names come from speech, so they match ignoring case and spaces ("maryjane" is "Mary Jane").
- Someone who joins mid-game is dealt in at the next game.

## Words

- Each game has a **category** and two words. Everyone gets the **common** word except one random player, the **Impostor**, who gets the **odd** word.
- The Impostor is **not told** they're the Impostor. Every private text has the same format, so the message gives nothing away.
- A pair is valid if both words are non-empty, at most 30 characters, different, and neither contains the other ("Fish" vs. "Swedish Fish" is rejected).
- `choose_pair` asks Claude for a fresh pair, checks it in code, and falls back to the 36 curated pairs in `WORD_BANK` if anything goes wrong. Pairs already played in the session are avoided. Which word is the odd one is random.

## Clue rounds

- Round 1's speaking order is random. Each later round starts one player further along.
- Each player gives one clue, by voice or by text if audio fails. A player who doesn't answer before the host's timeout is skipped.
- Saying your secret word as your clue is allowed. It's a bad move, not a rule break.

## Mini-round interrogation

- After each clue round, the host asks up to **2** neutral questions.
- Who gets asked is decided in code, vaguest clue first: a skipped clue, then a clue someone else also gave, then the shortest. Anyone can be asked, the Impostor included, so being questioned means nothing by itself.
- Claude may phrase the questions, but it is never told the words or who the Impostor is. A question that names either word, or doesn't address the right player, is replaced by a plain question.

## Another round or vote

- Everyone answers "another round" or "guess the Impostor". The majority decides.
- A tie, or nobody answering, means **vote**, so the game can't loop forever on a split group.
- There are at most **3** clue rounds. After the third, the host skips this question and the game goes straight to discussion.

## Discussion and voting

- 30 seconds of discussion (`DISCUSSION_SECONDS`). The host runs the timer.
- The host then asks each player in speaking order for their vote. You can't vote for yourself. You can change your vote until the last one is in. Missing votes when time runs out count as abstentions.
- Nobody hears whether they were right until every vote is in.

## Reveal

- **The group wins** only if the Impostor alone has the most votes.
- **The Impostor wins** if someone else has the most votes, the top is a tie, or nobody voted.
- If the Impostor leaves the call, or too few players are left, the game ends with no points.
- The host tells a short story from the real clues (Claude, optional), then the facts: who the Impostor was, both words, and the result. The facts always come from code (`reveal_facts`), never from Claude.

## Scoring

- Each player on the winning side gets 1 point. Scores carry across games in the same call.

## Play again

- After the reveal, players can start a new game in the same call or end the session. The host leaves without ending the FaceTime call.
- Quick game: one game per call. A second game would be cut off by the 5-minute limit, so the host says goodbye and asks the group to call back for a rematch. A new call starts with new names and scores from zero.
- The iMessage recap is sent right after the spoken reveal, before the 10 s winner card, so a call that hits the limit still gets it.

## Daily theme, twist and streak (CHE-14)

The reason to call back tomorrow. All of it is in `game/daily.py`, in plain code, and the caller passes in the group's local date.

- **Daily theme.** Every group playing on the same date gets the same themed pack of 5 word pairs, such as "Finals Week" or "Late-Night Food". There are 14 packs. No pack repeats until all 14 have been used. A group's games that day use the pack first, then more pairs in the same theme from `choose_pair`.
- **Daily twist.** Most days add one public clue rule, such as "One-word clues only." The host announces it and the group enforces it. Nothing in code checks it. Some days have no twist.
- **Group streak.** The number of days in a row a group has finished at least one game. Only a real reveal counts (`counts_for_streak`), not a game that ended because the Impostor left or too few players were left. Missing a day resets it to 1 at the next game. The best streak is kept.

| When | Host line (`game/daily.py`) |
|---|---|
| After `RULES`, before the first game | `theme_intro(theme, streak)` |
| At goodbye, and added to the group recap | `tomorrow_teaser(today, streak)` |

**Wiring (not in this change):**
- The host's `pick_pair` hook calls `daily_pair(today, used, rng, client)` instead of `choose_pair`.
- After each reveal, if `counts_for_streak(result)`, the session stores `record_game(streak, today)` for this group.
- The group recap adds `tomorrow_teaser`.
- Streaks need a store keyed by group (`Streak.to_dict` / `from_dict`), ideally by the group chat.

## Host script order

| Phase | Lines (`game/script.py`) |
|---|---|
| Lobby | `welcome`, `rules(format)`, `player_joined_mid_game`, `game_full`, `name_taken` |
| Words | `words_sent`, `sat_out`, `redeal`, `waiting_for_confirmations` |
| Clues | `round_start`, `your_turn`, `text_fallback_hint`, `clue_skipped` |
| Interrogation | `interrogation_questions` |
| Decision | `decision_prompt`, `decision_result`, or `last_round_done(max_rounds)` when the game skips it |
| Discussion | `discussion_start`, `discussion_warning`, `discussion_end` |
| Voting | `ask_vote`, `vote_unclear`, `no_self_vote`, `votes_in` |
| Reveal | `reveal_story`, then `reveal_facts`, `scoreboard`, `winner_caption` (camera) |
| After | `play_again_prompt`, `goodbye` (full); `call_back` (quick) |

The group iMessage recap is built by `imessage/play.py` (CHE-18).

## Decisions for Aditri to confirm

Ethan's draft of the state machine (PR #4) made these calls. They are written above as the current rules:

1. 3 to 8 players.
2. A tie on "another round or vote" means vote.
3. The group wins only if the Impostor alone has the most votes. A tie lets the Impostor win.
4. 1 point per player on the winning side.
5. Later rounds rotate the order by one.
6. No self-votes; votes can change until the last one is in.

## Decided Dec 17 (Ethan)

7. **A round cap of 3.** After the third clue round the host skips "another round or vote" and the game goes straight to discussion. `MAX_ROUNDS` in `game/machine.py`; the host says `script.last_round_done()`.
8. **A player whose secret-word text can't be delivered sits out that game**, and the host says so out loud. They keep their score and are dealt in at the next game. `deal_words_or_remove` in `imessage/play.py`. If that player was the Impostor, the game ends with nobody scoring and the host starts a new one.
9. **Saying the secret word as a clue is allowed.** It's a bad move, not a rule break. No code rule.

## Decided Dec 19 (Aditri)

10. **The quick game is the format for calls while Chert's 5-minute limit applies.** One clue round with no "another round or guess?" step, 1 interrogation question, 20 s of discussion, shorter rules and a shorter story. The full game stays in code for when a longer call limit is available.

## Changed Dec 21 after the first playtest (CHE-31)

11. **A quick game opens with just the premise, not a rules walkthrough.** The playtest found the spoken rules redundant: each step's own line already says what to do (the word arrives by text, "Ana, your clue?", "who's the Impostor?"). `rules(QUICK)` is now "One of you is the Impostor, with a different secret word. Let's find them." This saves about 15 s of the 5-minute call.
12. **Word pairs don't repeat across calls.** A quick game is one game per call, and the list of played pairs used to last only for the call, so the same pair kept coming back. `game.words.PlayedPairs` now keeps the last 40 pairs in `played_pairs.json` (`PAIR_HISTORY`). Every pick avoids them, in either word order and ignoring case. The category is also picked in code, away from the last 3, so Claude doesn't get the same prompt every time. Within one full game, the rounds still share a word on purpose.
