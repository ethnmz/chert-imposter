"""The menu on a FaceTime call (CHE-77): a voice and a page of text, no mascot.

    picked = await choose(menu, call, script.WELCOME, act=session.run)

Anyone picks, out loud or by text (`imessage.menu`). Once a game is on, `WayBack` listens
for "go back" while the game still allows it. Who sets up each game is
`facetime.host_agent.Table`.
"""
import asyncio

from facetime.host import direct
from facetime.pages import Page
from facetime.visualizer import Scene
from game.menu import Listing, Menu, Phase, script
from game.menu.choices import read_choice, wants_menu

TITLE = "What do you want to play?"
POLL = 0.25  # how soon a text is noticed
REMIND = 20.0  # one reminder after this many seconds, then the menu just stays up
EAR = 0.3  # how long `WayBack` listens at a time: each line the host says ends its turn


def screen(menu: Menu, by_text: bool = False) -> Scene:
    rows = tuple((str(n), game.name, game.players) for n, game in enumerate(menu.games, 1))
    return Scene(page=Page(TITLE, rows=rows, foot='Say or text one, or "we\'re done"' if by_text
                           else 'Say one, or "we\'re done"'))


async def choose(menu: Menu, call, line: str, *, act=None, poll: float = POLL,
                 remind: float = REMIND, reminder: str = script.REMINDER) -> Listing | None:
    """Ask `line` and wait, for as long as it takes, for a pick. None if they're done."""
    act = act or direct(menu)
    await call.say(line)
    hearing, clock = None, asyncio.get_running_loop().time
    remind_at = clock() + remind
    try:
        while menu.phase is Phase.OPEN:
            if torn := menu.asked():
                await call.say(script.which(torn))
                hearing = await _hang_up(hearing)  # that line ended its turn
                remind_at = None
            elif remind_at is not None and clock() >= remind_at:
                remind_at = None
                await call.say(reminder)
                hearing = await _hang_up(hearing)
            if menu.phase is not Phase.OPEN:  # a text came in during the line
                break
            if hearing is None:
                hearing = asyncio.ensure_future(call.receive(None, "discussion", "voice"))
            await asyncio.wait({hearing}, timeout=poll)
            if not hearing.done():
                continue
            heard, hearing = hearing.result(), None
            if heard is None:
                await asyncio.sleep(poll)  # voice can't be heard right now: texts still work
            elif wanted := read_choice(heard, menu.games):
                await act(lambda m: m.obey(wanted))
    finally:
        await _hang_up(hearing)
    return menu.picked


async def _hang_up(hearing) -> None:
    if hearing is not None:
        hearing.cancel()
        await asyncio.gather(hearing, return_exceptions=True)


class WayBack:
    """A Call that also hears "go back", as long as `allowed()`: sets `asked`.

    In a rehearsal the game itself listens during the sign-up, so its answers are checked.
    With texts nobody is listening then, so `listen` does, until the game wants the turn."""

    def __init__(self, call, allowed, asked: asyncio.Event):
        self._call, self._allowed, self._asked = call, allowed, asked
        self._ear: asyncio.Task | None = None

    def listen(self) -> None:
        self._ear = asyncio.ensure_future(self._listen())

    async def close(self) -> None:
        self._ear = await _hang_up(self._ear)

    async def receive(self, player, kind, source):
        await self.close()
        heard = await self._call.receive(player, kind, source)
        if self._allowed() and wants_menu(heard):
            self._asked.set()
            await asyncio.Event().wait()  # until the game is stopped
        return heard

    async def _listen(self) -> None:
        while self._allowed():
            try:
                heard = await asyncio.wait_for(
                    self._call.receive(None, "discussion", "voice"), EAR)
            except TimeoutError:
                continue
            if wants_menu(heard):
                self._asked.set()
                return
            await asyncio.sleep(0 if heard else POLL)

    def __getattr__(self, name):
        return getattr(self._call, name)


async def until(asked: asyncio.Event, work):
    """Run a game to its end, or until someone asked for the menu. Returns its result."""
    playing, waiting = asyncio.ensure_future(work), asyncio.ensure_future(asked.wait())
    try:
        await asyncio.wait({playing, waiting}, return_when=asyncio.FIRST_COMPLETED)
        return playing.result() if playing.done() else None
    finally:
        for task in (playing, waiting):
            task.cancel()
        await asyncio.gather(playing, waiting, return_exceptions=True)
