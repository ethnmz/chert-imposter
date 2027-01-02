# chert-imposter

FaceTime-native AI Impostor host. See [docs/PRD.md](docs/PRD.md) for the game flow.

## Setup

Requires Python 3.12+.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # then fill in the secrets; never commit .env
```

## Run

```sh
uvicorn app.main:app --reload
curl localhost:8000/healthz
```

`/healthz` shows which packages are wired in:

```json
{"status": "ok", "modules": {"imessage": false, "facetime": false}}
```

## Run the FaceTime agent

Needs the three `LIVEKIT_*` values and the Chert CLI (`npm install -g @trychert/facetime@0.1.0-beta.22`, then `chert login` once).

```sh
python -m facetime.agent dev                          # terminal 1
chert setup --env-file .env --project <CHERT_PROJECT_ID>   # terminal 2, once
chert doctor --agent chert-imposter-host && chert dev      # terminal 2
```

Then FaceTime the line. Restart both terminals after changing agent code.

## Run the game host

Same setup, but terminal 1 runs the game instead of the test agent:

```sh
PLAYERS_FILE=players.json GAME_STORE=game.json python -m facetime.host_agent dev   # terminal 1
chert dev --agent chert-imposter-host                                              # terminal 2
```

- No `chert` command? `npx @trychert/facetime@0.1.0-beta.22 dev ...` does the same.
- Don't add `--minutes 15` for a real game: it closes the line after 15 minutes, even mid-game.
- `PLAYERS_FILE` turns on texting: secret words, votes and the recap. Without it the host runs a rehearsal.
- `GAME_STORE` (optional) saves the game, so a restarted host picks it up again.
- Players pick the game on the call, from a menu: [docs/MENU.md](docs/MENU.md). `GAME=impostor` goes straight to Impostor instead.
- `GAME=kmk` (optional) goes straight to Kiss, Marry, Kill: [docs/KISS_MARRY_KILL.md](docs/KISS_MARRY_KILL.md).
- `GAME=wyr` (optional) goes straight to Would You Rather: [docs/WOULD_YOU_RATHER.md](docs/WOULD_YOU_RATHER.md).
- `MASCOT=shrimp` (optional) puts another mascot on the tile. All of them, and how to add one: [docs/MASCOTS.md](docs/MASCOTS.md).
- Both files hold players' details. They stay out of git.
- The checks for a playtest are in [docs/TUESDAY_CHECKLIST.md](docs/TUESDAY_CHECKLIST.md).

## Test

```sh
pytest
```

## Plugging a package into the app

To add HTTP routes (for example a Chert webhook), expose a module-level `router`
in your package's `__init__.py`:

```python
# imessage/__init__.py
from fastapi import APIRouter

router = APIRouter()

@router.post("/webhook")
async def webhook(): ...
```

The app mounts it under the package name, so this route is served at
`/imessage/webhook`. Only `imessage` and `facetime` are mounted; `game` is a
plain library that the other two import.

Read secrets from the shared settings object, not from `os.environ`:

```python
from fastapi import Request

@router.post("/webhook")
async def webhook(request: Request):
    secret = request.app.state.settings.chert_signing_secret
```
