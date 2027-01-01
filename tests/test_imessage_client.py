"""Tests for the Chert iMessage client (CHE-6). No network: Chert is faked."""

import asyncio
import json

import httpx
import pytest

from app.config import Settings
from imessage.client import MAX_TEXT, ChertError, ChertMessenger, Inbound

LINE = "line-1"


class FakeChert:
    """Records every request and answers from a queue (default: 202 accepted)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: list[httpx.Response] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.answers:
            return self.answers.pop(0)
        return httpx.Response(202, json={"data": {"group_id": "group-1", "state": "submitted"}})

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.content]


def messenger(chert: FakeChert) -> ChertMessenger:
    client = httpx.AsyncClient(transport=httpx.MockTransport(chert))
    return ChertMessenger("ftk_test", "project-1", LINE, client)


def listing(*items: dict) -> httpx.Response:
    return httpx.Response(200, json={"data": {"items": list(items)}})


def text(id: str, body: str, at: str, direction: str = "inbound", sender: str = "***-***-0002") -> dict:
    return {
        "id": id,
        "direction": direction,
        "masked_recipient": sender,
        "text": body,
        "created_at": at,
    }


def test_a_private_text_goes_to_one_recipient_with_the_required_headers():
    chert = FakeChert()

    asyncio.run(messenger(chert).send_private("+15551230001", "Your word is: Fish"))

    request = chert.requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://app.trychert.com/api/v1/shared-messages"
    assert request.headers["Authorization"] == "Bearer ftk_test"
    assert request.headers["X-Chert-Project-Id"] == "project-1"
    assert 8 <= len(request.headers["Idempotency-Key"]) <= 200
    assert chert.bodies() == [
        {"line_id": LINE, "recipient": "+15551230001", "text": "Your word is: Fish"}
    ]


def test_every_send_gets_its_own_idempotency_key():
    chert = FakeChert()
    sender = messenger(chert)

    asyncio.run(sender.send_private("+15551230001", "one"))
    asyncio.run(sender.send_private("+15551230001", "one"))

    keys = [r.headers["Idempotency-Key"] for r in chert.requests]
    assert len(set(keys)) == 2


@pytest.mark.parametrize("bad", ["", "   ", "x" * (MAX_TEXT + 1)])
def test_an_empty_or_too_long_text_is_never_sent(bad):
    chert = FakeChert()

    with pytest.raises(ValueError):
        asyncio.run(messenger(chert).send_private("+15551230001", bad))

    assert chert.requests == []


def test_a_refusal_raises_with_cherts_error_code():
    chert = FakeChert()
    chert.answers.append(
        httpx.Response(
            403,
            json={
                "error": {
                    "code": "recipient_not_verified",
                    "message": "Not joined.",
                    "details": {"next_step": "Text join 123456 to the line."},
                }
            },
        )
    )

    with pytest.raises(ChertError) as raised:
        asyncio.run(messenger(chert).send_private("+15551230001", "hi"))

    assert raised.value.status == 403
    assert raised.value.code == "recipient_not_verified"
    assert raised.value.details["next_step"] == "Text join 123456 to the line."
    assert len(chert.requests) == 1  # never retried


def test_an_error_without_a_json_body_still_raises():
    chert = FakeChert()
    chert.answers.append(httpx.Response(502, text="Bad Gateway"))

    with pytest.raises(ChertError) as raised:
        asyncio.run(messenger(chert).send_private("+15551230001", "hi"))

    assert (raised.value.status, raised.value.code) == (502, "unknown_error")


def test_the_first_group_text_creates_the_chat_and_later_ones_reuse_it():
    chert = FakeChert()
    sender = messenger(chert)
    phones = ["+15551230002", "+15551230001"]

    asyncio.run(sender.send_group(phones, "Round over"))
    asyncio.run(sender.send_group(list(reversed(phones)), "Play again?"))

    assert [r.url.path for r in chert.requests] == [
        "/api/v1/shared-groups",
        "/api/v1/shared-groups/group-1/messages",
    ]
    assert chert.bodies() == [
        {
            "line_id": LINE,
            "recipients": ["+15551230001", "+15551230002"],
            "text": "Round over",
            "consent_confirmed": True,
        },
        {"text": "Play again?"},
    ]


def test_a_different_set_of_players_gets_a_new_chat():
    chert = FakeChert()
    sender = messenger(chert)

    asyncio.run(sender.send_group(["+15551230001", "+15551230002"], "a"))
    asyncio.run(sender.send_group(["+15551230001", "+15551230003"], "b"))

    assert [r.url.path for r in chert.requests] == ["/api/v1/shared-groups"] * 2


def test_a_failed_group_create_is_not_remembered():
    chert = FakeChert()
    chert.answers.append(httpx.Response(409, json={"error": {"code": "shared_groups_disabled"}}))
    sender = messenger(chert)
    phones = ["+15551230001", "+15551230002"]

    with pytest.raises(ChertError):
        asyncio.run(sender.send_group(phones, "a"))
    asyncio.run(sender.send_group(phones, "b"))

    assert [r.url.path for r in chert.requests] == ["/api/v1/shared-groups"] * 2


@pytest.mark.parametrize("phones", [[], ["+15551230001"], ["+15551230001", "+15551230001"]])
def test_a_group_needs_two_different_phones(phones):
    chert = FakeChert()

    with pytest.raises(ValueError):
        asyncio.run(messenger(chert).send_group(phones, "hi"))

    assert chert.requests == []


def test_new_inbound_returns_players_texts_oldest_first():
    chert = FakeChert()
    chert.answers.append(
        listing(
            text("m3", "vote Ana", "2026-12-17T01:00:03Z"),
            text("m2", "Your word is: Fish", "2026-12-17T01:00:02Z", direction="outbound"),
            text("m1", "got it", "2026-12-17T01:00:01Z", sender="+1 (555) 123-0001"),
        )
    )

    texts = asyncio.run(messenger(chert).new_inbound())

    assert texts == [
        Inbound("m1", "0001", "got it", "2026-12-17T01:00:01Z"),
        Inbound("m3", "0002", "vote Ana", "2026-12-17T01:00:03Z"),
    ]
    assert chert.requests[0].method == "GET"
    assert chert.requests[0].url.path == "/api/v1/shared-messages"


def test_a_text_is_only_returned_once():
    chert = FakeChert()
    first = text("m1", "got it", "2026-12-17T01:00:01Z")
    second = text("m2", "chewy", "2026-12-17T01:00:05Z")
    chert.answers += [listing(first), listing(second, first), listing(second, first)]
    receiver = messenger(chert)

    polls = [asyncio.run(receiver.new_inbound()) for _ in range(3)]

    assert [[t.id for t in poll] for poll in polls] == [["m1"], ["m2"], []]


def test_skip_existing_ignores_texts_from_before_the_game():
    chert = FakeChert()
    old = text("m1", "hello from yesterday", "2026-12-16T01:00:01Z")
    new = text("m2", "got it", "2026-12-17T01:00:05Z")
    chert.answers += [listing(old), listing(new, old)]
    receiver = messenger(chert)

    asyncio.run(receiver.skip_existing())

    assert [t.id for t in asyncio.run(receiver.new_inbound())] == ["m2"]


def test_a_failed_poll_raises():
    chert = FakeChert()
    chert.answers.append(httpx.Response(429, json={"error": {"code": "rate_limited"}}))

    with pytest.raises(ChertError) as raised:
        asyncio.run(messenger(chert).new_inbound())

    assert raised.value.code == "rate_limited"


def test_from_settings_reads_the_three_chert_values():
    chert = FakeChert()
    settings = Settings(
        chert_facetime_api_key="ftk_abc", chert_project_id="p", chert_facetime_line_id="l"
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(chert))

    asyncio.run(ChertMessenger.from_settings(settings, client).send_private("+15551230001", "hi"))

    assert chert.requests[0].headers["Authorization"] == "Bearer ftk_abc"
    assert chert.bodies()[0]["line_id"] == "l"


def test_missing_settings_fail_at_startup_without_naming_values():
    with pytest.raises(ValueError, match="CHERT_FACETIME_API_KEY"):
        ChertMessenger.from_settings(Settings())


# ---- pictures and reactions (CHE-76) ---------------------------------------------


def uploaded(id: str = "att-1") -> httpx.Response:
    return httpx.Response(201, json={"data": {"attachment_id": id}})


def refused(status: int = 409, code: str = "shared_images_disabled") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "No."}})


def test_a_card_is_uploaded_then_sent_to_one_player():
    chert = FakeChert()
    chert.answers.append(uploaded())

    asyncio.run(messenger(chert).send_card("+15551230001", b"jpeg", "Your word: Fish"))

    upload, send = chert.requests
    assert upload.url.path == "/api/v1/shared-messages/attachments"
    assert dict(upload.url.params) == {
        "line_id": LINE, "filename": "card.jpg", "content_type": "image/jpeg"}
    assert upload.headers["Content-Type"] == "image/jpeg" and upload.content == b"jpeg"
    assert send.url.path == "/api/v1/shared-messages"
    assert json.loads(send.content) == {
        "line_id": LINE, "recipient": "+15551230001", "attachments": ["att-1"]}
    assert upload.headers["Idempotency-Key"] != send.headers["Idempotency-Key"]


@pytest.mark.parametrize("answers", [
    [refused()],  # the upload
    [uploaded(), refused(429, "rate_limited")],  # the send
    [uploaded(), refused(502, "upstream_error")],
    [httpx.Response(200, json={"data": {}})],  # no id for the upload
])
def test_a_card_that_fails_goes_out_as_its_text(answers, caplog):
    chert = FakeChert()
    chert.answers += answers
    asyncio.run(messenger(chert).send_card("+15551230001", b"jpeg", "Your word: Fish"))
    assert json.loads(chert.requests[-1].content)["text"] == "Your word: Fish"
    assert "Fish" not in caplog.text


def test_without_a_picture_only_the_text_is_sent():
    chert = FakeChert()
    asyncio.run(messenger(chert).send_card("+15551230001", None, "Your word: Fish"))
    assert [body["text"] for body in chert.bodies()] == ["Your word: Fish"]


def test_a_card_whose_text_fails_too_raises():
    chert = FakeChert()
    chert.answers += [refused(), refused(403, "recipient_not_verified")]
    with pytest.raises(ChertError) as error:
        asyncio.run(messenger(chert).send_card("+15551230001", b"jpeg", "hi"))
    assert error.value.code == "recipient_not_verified"


def test_a_thumbs_up_goes_on_the_players_own_text():
    chert = FakeChert()
    asyncio.run(messenger(chert).react("m1"))
    assert chert.requests[0].url.path == "/api/v1/shared-messages/m1/reactions"
    assert chert.bodies() == [{"reaction": "like", "action": "add"}]


def test_a_dropped_connection_is_a_chert_error():
    """Callers only handle ChertError: anything else would stop the texts being read."""
    def drop(request):
        raise httpx.ReadTimeout("slow")
    sender = ChertMessenger("ftk_test", "p", LINE, httpx.AsyncClient(
        transport=httpx.MockTransport(drop)))
    for attempt in (sender.new_inbound(), sender.react("m1")):
        with pytest.raises(ChertError) as error:
            asyncio.run(attempt)
        assert error.value.status == 504
