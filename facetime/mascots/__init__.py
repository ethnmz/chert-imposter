"""The mascots: one file each, one for every game. How to add one: docs/MASCOTS.md.

Every file in this folder with a `MASCOT` in it is found by itself, so adding a
mascot, or giving a game another one, never touches anyone else's file.
"""
from importlib import import_module
from pkgutil import iter_modules

from facetime.mascots.kit import Character
from facetime.mascots.mellow import MASCOT as MELLOW

CAST: dict[str, Character] = {}  # by file name: "mellow", "shrimp", ...
for _file in sorted(module.name for module in iter_modules(__path__)):
    _mascot = getattr(import_module(f"{__name__}.{_file}"), "MASCOT", None)
    if _mascot is not None:
        CAST[_file] = _mascot


def pick(wanted: str | None) -> Character:
    """The mascot with this file name, or the one that hosts this game. Mellow if
    there is none: a wrong name must never cost a call its picture."""
    wanted = (wanted or "").strip().lower()
    if wanted in CAST:
        return CAST[wanted]
    return next((who for who in CAST.values() if who.game == wanted), MELLOW)
