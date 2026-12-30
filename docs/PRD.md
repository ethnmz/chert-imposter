# One-Page PRD: FaceTime-Native Impostor

- **Linear:** `CHE-10` (Prototype)
- **Team:** Ethan (PM/Integration), Akshi (FaceTime/Audio), Diego (iMessage), Aditri (Game State/Logic)

## Problem
Existing social deduction games force everyone onto a separate app or website, breaking the casual flow of a group FaceTime call.

## Target Users
College and friend groups (4-8 players) already on iMessage and FaceTime.

## v1 Game Flow
1. **Start & Join:** Players start a Group FaceTime call and invite **the AI host** via **Add People**. The AI host greets everyone, confirms player names, and explains the rules.
2. **Word Selection & Private DMs:** The AI host picks a category and two related words (e.g., *Sour Patch Kids* vs. *Swedish Fish*). One random player gets the different word without being told they are the Impostor. All players receive identical-format private iMessages. No reply is needed.
3. **Clue Rounds (Randomized/Rotated Order):** The AI host announces a randomized speaking order. Each player gives one verbal clue (with iMessage fallback if audio detection fails). Subsequent rounds rotate the speaking order.
4. **Mini-Round AI Interrogation:** After each clue round, the AI host roasts unusual or vague clues and questions them based on live responses to spark discussion without exposing the Impostor.
5. **Continue or Vote:** Players verbally choose *"Another round"* or *"Guess the Impostor"* (majority decides on disagreement).
6. **Discussion & Secret Text Voting:** Players talk until someone calls the vote (60 seconds at most), then everyone texts the AI host one name. Votes stay secret until they are all in. After a tie, the group gets 30 seconds to agree on one of the tied players by text.
7. **Story-Based Reveal & Recap:** The AI host builds suspense in a sentence or two without repeating the clues, reads out who voted for whom, reveals the Impostor and both words, announces results/scores (and handles ties), shows the winner on its FaceTime camera, and sends a short recap (result, both words, scores) to the group iMessage chat.
8. **Play Again or Leave:** Players can start a new round in the same call or end the session (the AI host leaves without ending the group's FaceTime call).

## Scope
- **Sprint 1 MVP (Dec 14-20):** Full core loop above including mini-round AI interrogation and verbal per-player voting, plain-code state machine (`/game`), edge-case handling (`CHE-16`), and first 4-5 friend playtest (`CHE-12`).
- **Sprint 2 / Beta (Jan 2-11):** Daily challenge variants (`CHE-14`), polished FaceTime onboarding & camera/text recap (`CHE-15`, `CHE-21`), multi-game scoreboard, and broader beta playtests (`CHE-13`).
- **Out of Scope:** Standalone website/lobby UI, XP/profiles, secret round mini-objectives, and Wavelength (Game 2 candidate).

## Success Metrics
- Games started
- % of games completed through reveal
- Average players per call
- Repeat play within 7 days
