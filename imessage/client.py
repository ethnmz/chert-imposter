"""Chert iMessage client for a Shared line (CHE-6).

    messenger = ChertMessenger.from_settings(settings)
    await messenger.send_private("+15551230001", "Your word is: Sour Patch Kids")
    await messenger.send_group(["+15551230001", "+15551230002"], "Ana was the Impostor!")
    for text in await messenger.new_inbound():
        print(text.sender_last4, text.text)

Things the Shared plan decides for us:
- Chert does not push incoming texts. `new_inbound` polls, and Chert only
  returns the newest 50 messages, so poll every few seconds during a game.
- An incoming text only shows the sender's last four digits.
- A phone must text `join <code>` to the line once before we can text it.
- 100 messages an hour for the whole project.

A send is never retried here. If Chert answers with an error, `ChertError` is
raised and the caller decides. After a 502 the text may have gone out anyway,
so do not send it again blindly.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx

BASE_URL = "https://app.trychert.com/api/v1"
MAX_TEXT = 4000


class ChertError(Exception):
    """Chert refused a request. `code` is Chert's error code, e.g. recipient_not_verified."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class Inbound:
    """One text a player sent to the line."""

    id: str
    sender_last4: str
    text: str
    created_at: str


class ChertMessenger:
    def __init__(
        self,
        api_key: str,
        project_id: str,
        line_id: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not (api_key and project_id and line_id):
            raise ValueError(
                "CHERT_FACETIME_API_KEY, CHERT_PROJECT_ID and CHERT_FACETIME_LINE_ID must be set."
            )
        self._line_id = line_id
        self._client = client or httpx.AsyncClient(timeout=20)
        self._client.base_url = httpx.URL(BASE_URL + "/")
        self._client.headers.update(
            {"Authorization": f"Bearer {api_key}", "X-Chert-Project-Id": project_id}
        )
        self._seen: set[str] = set()
        self._groups: dict[frozenset[str], str] = {}  # recipients -> Chert group id

    @classmethod
    def from_settings(cls, settings, client: httpx.AsyncClient | None = None) -> ChertMessenger:
        return cls(
            settings.chert_facetime_api_key,
            settings.chert_project_id,
            settings.chert_facetime_line_id,
            client,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    # ---- sending ----------------------------------------------------------

    async def send_private(self, phone: str, text: str) -> None:
        """Text one player. Only they see it."""
        await self._post(
            "shared-messages",
            {"line_id": self._line_id, "recipient": phone, "text": _checked(text)},
        )

    async def send_group(self, phones: list[str], text: str) -> None:
        """Text every player in one group chat. The first call creates the chat."""
        members = frozenset(phones)
        if len(members) < 2:
            raise ValueError("A group text needs at least two different phones.")
        text = _checked(text)

        if group_id := self._groups.get(members):
            await self._post(f"shared-groups/{group_id}/messages", {"text": text})
            return
        data = await self._post(
            "shared-groups",
            {
                "line_id": self._line_id,
                "recipients": sorted(members),
                "text": text,
                # Every player texted `join <code>` to the line to take part.
                "consent_confirmed": True,
            },
        )
        self._groups[members] = data["group_id"]

    # ---- receiving --------------------------------------------------------

    async def new_inbound(self) -> list[Inbound]:
        """Texts from players that this messenger has not returned before, oldest first."""
        response = await self._client.get("shared-messages")
        items = _data(response).get("items", [])
        fresh = [
            Inbound(
                id=item["id"],
                sender_last4=_last4(item.get("masked_recipient") or ""),
                text=item.get("text") or "",
                created_at=item.get("created_at") or "",
            )
            for item in items
            if item.get("direction") == "inbound" and item["id"] not in self._seen
        ]
        self._seen.update(text.id for text in fresh)
        return sorted(fresh, key=lambda text: text.created_at)

    async def skip_existing(self) -> None:
        """Call once at startup so texts from before this game are ignored."""
        await self.new_inbound()

    # ---- internals --------------------------------------------------------

    async def _post(self, path: str, body: dict) -> dict:
        # Chert needs a fresh key of 8 to 200 characters on every POST.
        response = await self._client.post(
            path, json=body, headers={"Idempotency-Key": str(uuid.uuid4())}
        )
        return _data(response)


def _checked(text: str) -> str:
    if not text.strip():
        raise ValueError("A text cannot be empty.")
    if len(text) > MAX_TEXT:
        raise ValueError(f"A text can be at most {MAX_TEXT} characters.")
    return text


def _last4(masked: str) -> str:
    return "".join(ch for ch in masked if ch.isdigit())[-4:]


def _data(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.is_success:
        return payload.get("data") or {}
    error = payload.get("error") or {}
    raise ChertError(
        response.status_code,
        error.get("code", "unknown_error"),
        error.get("message", response.reason_phrase),
        error.get("details"),
    )
