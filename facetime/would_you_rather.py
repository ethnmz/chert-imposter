"""Would You Rather on a FaceTime call (CHE-74).

    await host_session(game, call, deal=partial(packs.deal, rng=rng), act=session.run)

The group picks a pack. The host reads each dilemma out once and says nothing else. The card stays on the tile for
as long as the group talks: there is no timer. Someone says "next", or texts it
(`imessage.would_you_rather`), how people's answers split shows for a second, and the next
card comes up.

Nobody signs up and no mascot is shown (Diego, Jan 1). See docs/WOULD_YOU_RATHER.md.
"""
import asyncio

from facetime.host import direct
from facetime.menu import choose
from facetime.pages import Page
from facetime.visualizer import Scene
from game.menu import Menu, script as menu_script
from game.would_you_rather import Dilemma, Phase, WouldYouRather
from game.would_you_rather.commands import read_command
from game.would_you_rather.packs import listings

TITLE = "Would you rather"
OPENING = Scene(page=Page(f"{TITLE}..."))  # until the first card, and after the last
POLL = 0.25  # how soon a texted command is noticed
SPLIT_SECONDS = 1.0  # how long the percentages are up
WHICH_PACK = "Which pack?"
REMINDER = "Say the name of a pack, or its number."


def capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def card(dilemma: Dilemma, by_text: bool) -> Page:
    return Page(TITLE, (capital(dilemma.this), capital(dilemma.that)),
                'Say "next" or text NEXT' if by_text else 'Say "next" for the next one')


def split(dilemma: Dilemma) -> Page:
    return Page(TITLE, (capital(dilemma.this), capital(dilemma.that)),
                shares=(dilemma.share, 100 - dilemma.share))


def packs(menu: Menu, by_text: bool, from_menu: bool) -> Page:
    """The menu of packs. `from_menu`: "go back" leads to the games."""
    leave = "go back" if from_menu else "we're done"
    return Page(WHICH_PACK, rows=tuple((str(n), pack.name, pack.players)
                                       for n, pack in enumerate(menu.games, 1)),
                foot=f'Say {"or text " if by_text else ""}one, or "{leave}"')


def again(by_text: bool) -> Page:
    return Page("Play again?", ('Say "play again"', 'Say "we\'re done"'),
                "Or text AGAIN or DONE" if by_text else "")


def screen(game: WouldYouRather, by_text: bool = False, from_menu: bool = False) -> Scene:
    """What the tile shows now."""
    if game.phase is Phase.PACK and game.menu is not None:
        return Scene(page=packs(game.menu, by_text, from_menu))
    if game.phase is Phase.SPLIT:
        return Scene(page=split(game.dilemma))
    if game.dilemma:
        return Scene(page=card(game.dilemma, by_text))
    return Scene(page=again(by_text)) if game.phase is Phase.AGAIN else OPENING


def read_out(text: str) -> str:
    """The stage direction for a voice that acts: the usual ones would laugh at a deep one."""
    return f"[warm, curious, clear] {text}"


async def listen(game: WouldYouRather, call, act, poll: float = POLL) -> None:
    """Wait, for as long as it takes, until someone moves the game on, out loud or by text."""
    now, hearing = game.moment, None
    try:
        while game.moment == now:
            if hearing is None:
                # A "discussion" turn: anyone may speak, and every piece is passed on.
                hearing = asyncio.ensure_future(call.receive(None, "discussion", "voice"))
            await asyncio.wait({hearing}, timeout=poll)
            if not hearing.done():
                continue
            heard, hearing = hearing.result(), None
            if heard is None:
                await asyncio.sleep(poll)  # voice can't be heard right now: texts still work
            elif command := read_command(heard, game.phase):
                # Unless a text got there first: one "next" is one card.
                await act(lambda g: g.obey(command) if g.moment == now else None)
    finally:
        if hearing is not None:
            hearing.cancel()
            await asyncio.gather(hearing, return_exceptions=True)


async def pick_pack(game: WouldYouRather, call, poll: float) -> str | None:
    """Ask which pack. None if they're done. `imessage.would_you_rather` reads the texts."""
    game.menu = Menu(listings())
    try:
        picked = await choose(game.menu, call, WHICH_PACK, poll=poll, reminder=REMINDER)
        if picked is None:
            return None
        await call.say(menu_script.starting(picked))
        return picked.kind
    finally:
        game.menu = None


async def host_session(game: WouldYouRather, call, *, deal, pack: str | None = None, act=None,
                       poll: float = POLL, split_seconds: float | None = None):
    """A whole call, until someone says they're done. `deal(pack)` returns a game's dilemmas.
    `pack`: play only this one, without asking.
    Returns the game, or None if it had already ended."""
    act = act or direct(game)
    if game.phase is Phase.ENDED:
        return None
    await act(lambda g: g.resume())
    while game.phase is not Phase.ENDED:
        if game.phase is Phase.PACK:
            chosen = pack or await pick_pack(game, call, poll)
            if chosen is None:
                await act(lambda g: g.end_session())
                continue
            deck = deal(chosen)
            await act(lambda g: g.start_game(deck) if g.phase is Phase.PACK else None)
        elif game.phase is Phase.SPLIT:
            await asyncio.sleep(SPLIT_SECONDS if split_seconds is None else split_seconds)
            # Someone may have texted DONE, or to go back.
            await act(lambda g: g.next_card() if g.phase is Phase.SPLIT else None)
        elif game.phase is Phase.READING:
            await call.say(str(game.dilemma))
            # Someone may have texted DONE meanwhile.
            await act(lambda g: g.finish_reading() if g.phase is Phase.READING else None)
        else:
            await listen(game, call, act, poll)
    return game
