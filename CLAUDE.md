# chert-imposter
FaceTime-native AI Impostor host built on Python 3.12+, FastAPI, LiveKit, and Chert APIs.

## Folder Ownership
- `/app`: FastAPI entrypoint and shared settings; mounts each package's `router` (`CHE-19`)
- `/game`: Plain-code Impostor state machine, word-pair selection, narrator script (`CHE-11`, `CHE-16`)
- `/facetime`: LiveKit BYOR room/agent, TTS narration, fixed-order clue capture, winner camera frame (`CHE-7`)
- `/imessage`: Chert `/api/v1` webhooks, private word DMs, anonymous voting, end-game recap (`CHE-6`)

## Rules for Coding Agents
1. Never push directly to `main`. Create a branch named after your Linear ticket (e.g. `che-6-imessage`) and open a PR referencing `CHE-XX`.
2. Never hardcode or commit API keys; read all secrets from `.env`.
3. Keep game state deterministic in `/game`; use Claude only for word pairs and narrator phrasing.
4. Every game texts players the same way: picture cards from `imessage/cards.py` with a text fallback, and a thumbs up instead of "received". Follow `docs/TEXTING.md`.
5. Add unit tests under `/tests` for every state transition and edge case (`pytest`).
