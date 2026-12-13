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
