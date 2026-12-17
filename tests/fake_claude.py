"""A stand-in for anthropic.Anthropic so /game tests never touch the network."""

from types import SimpleNamespace

import anthropic
import httpx2


class FakeClaude:
    """Replays queued answers. Each answer is a parsed object (for messages.parse),
    a string (for messages.create), or an exception to raise."""

    def __init__(self, *answers, stop_reason: str = "end_turn"):
        self.answers = list(answers)
        self.stop_reason = stop_reason
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(parse=self._parse, create=self._create)

    def _next(self, kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _parse(self, **kwargs):
        answer = self._next(kwargs)
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=answer, content=[])

    def _create(self, **kwargs):
        answer = self._next(kwargs)
        return SimpleNamespace(
            stop_reason=self.stop_reason, content=[SimpleNamespace(type="text", text=answer)]
        )

    @property
    def prompt(self) -> str:
        return self.calls[-1]["messages"][-1]["content"]


def api_down() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
