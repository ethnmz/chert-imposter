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
| 5 | "Another round" and "Guess the Impostor" are both understood | | |
| 5 | Speaking order rotates in the second round | | |
| 6 | 30-second discussion timer runs, then each player is asked to vote | | |
| 6 | A vote sent by iMessage is accepted when audio fails | | |
| 7 | Reveal names the Impostor and both words, and handles a tie | | |
| 7 | Winner appears on the host's FaceTime camera | | |
| 7 | Recap arrives in the group iMessage chat | | |
| 8 | A second game starts in the same call | | |
| 8 | Host leaves without ending the call | | |

## Record

- Date and players:
- Total time for one game:
- Host response delay (rough seconds):
- What broke:
- Where players got confused:
- Fixes needed before `CHE-12`:
