"""Would You Rather on a FaceTime call (CHE-74).

    await host_session(game, call, deal=Deck(rng, path).deal, act=session.run)

The host reads each dilemma out once and says nothing else. The card stays on the tile for
as long as the group talks: there is no timer. Someone says "next", or texts it
(`imessage.would_you_rather`), and the next card comes up.

Nobody signs up and no mascot is shown (Diego, Jan 1). See docs/WOULD_YOU_RATHER.md.
"""
import asyncio

from facetime.host import direct
from facetime.pages import Page
from facetime.visualizer import Scene
from game.would_you_rather import Dilemma, Phase, WouldYouRather
from game.would_you_rather.commands import read_command

TITLE = "Would you rather"
OPENING = Scene(page=Page(f"{TITLE}..."))  # until the first card, and after the last
POLL = 0.25  # how soon a texted command is noticed


def capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def card(dilemma: Dilemma, by_text: bool) -> Page:
    return Page(TITLE, (capital(dilemma.this), capital(dilemma.that)),
                'Say "next" or text NEXT' if by_text else 'Say "next" for the next one')


def again(by_text: bool) -> Page:
    return Page("Play again?", ('Say "play again"', 'Say "we\'re done"'),
                "Or text AGAIN or DONE" if by_text else "")


def screen(game: WouldYouRather, by_text: bool = False) -> Scene:
    """What the tile shows now."""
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


async def host_session(game: WouldYouRather, call, *, deal, act=None, poll: float = POLL):
    """A whole call, until someone says they're done. `deal()` returns a game's dilemmas.
    Returns the game, or None if it had already ended."""
    act = act or direct(game)
    if game.phase is Phase.ENDED:
        return None
    await act(lambda g: g.resume())
    while game.phase is not Phase.ENDED:
        if game.phase is Phase.LOBBY:
            deck = deal()
            await act(lambda g: g.start_game(deck) if g.phase is Phase.LOBBY else None)
        elif game.phase is Phase.READING:
            await call.say(str(game.dilemma))
            # Someone may have texted DONE meanwhile.
            await act(lambda g: g.finish_reading() if g.phase is Phase.READING else None)
        else:
            await listen(game, call, act, poll)
    return game
