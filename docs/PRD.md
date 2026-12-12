# One-Page PRD: FaceTime-Native Impostor (Odysseus)

- **Linear:** `CHE-10` (Prototype)
- **Team:** Ethan (PM/Integration), Akshi (FaceTime/Audio), Diego (iMessage), Aditri (Game State/Logic)

## Problem
Existing social deduction games force everyone onto a separate app or website, breaking the casual flow of a group FaceTime call.

## Target Users
College and friend groups (4-8 players) already on iMessage and FaceTime.

## v1 Game Flow (AI Host: Odysseus)
1. **Start & Join:** Players start a Group FaceTime call and invite **Odysseus** (the AI host) via **Add People**. Odysseus greets everyone, confirms player names, and explains the rules.
2. **Word Selection & Private DMs:** Odysseus picks a category and two related words (e.g., *Sour Patch Kids* vs. *Swedish Fish*). One random player gets the different word without being told they are the Impostor. All players receive identical-format private iMessages and confirm receipt.
3. **Clue Rounds (Fixed/Rotated Order):** Odysseus announces a randomized speaking order. Each player gives one verbal clue (with iMessage fallback if audio detection fails). Subsequent rounds rotate the speaking order.
4. **AI Interrogation (Sprint 1/2):** After each clue round, Odysseus neutrally questions unusual or vague clues to spark discussion without exposing the Impostor.
5. **Continue or Vote:** Players verbally choose *"Another round"* or *"Guess the Impostor"* (majority decides on disagreement).
6. **30-Second Discussion & Voting:** Odysseus runs a 30-second silent discussion timer, then collects votes (verbal per-player in Aditri's flow, or anonymous iMessage text fallback) without revealing individual correctness until all votes are in.
7. **Story-Based Reveal & Recap:** Odysseus delivers a short custom story referencing actual clues/explanations, reveals the Impostor and both words, announces results/scores (and handles ties), shows the winner on its FaceTime camera, and sends a full recap to the group iMessage chat.
8. **Play Again or Leave:** Players can start a new round in the same call or end the session (Odysseus leaves without ending the group's FaceTime call).

## Scope
- **Sprint 1 MVP (Dec 14-20):** Core playable FaceTime + iMessage loop, plain-code state machine (`/game`), deterministic clue/vote/reveal flow, basic error/timeout handling (`CHE-16`), and first 4-5 friend playtest (`CHE-12`).
- **Sprint 2 / Stretch (Jan 2-9):** Daily challenge variants (`CHE-14`), polished FaceTime onboarding & camera/text recap (`CHE-15`), dynamic interrogation/story polish, and broader beta playtests (`CHE-13`).
- **Out of Scope:** Standalone website/lobby UI, XP/profiles, secret round mini-objectives, and Wavelength (Game 2 candidate).

## Success Metrics
- Games started
- % of games completed through reveal
- Average players per call
- Repeat play within 7 days
