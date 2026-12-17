"""The daily Impostor loop (CHE-14): a reason to call back tomorrow.

Three pieces, all plain code:

- **Daily theme.** Every group playing on the same date gets the same themed
  pack of word pairs ("Finals Week", "Late-Night Food"...), like a daily
  puzzle everyone can talk about. Packs rotate so none repeats until all have
  been used.
- **Daily twist.** Most days add one public clue rule, such as "one-word clues
  only". The host announces it, and the group enforces it on the honor system.
  Nothing in the game checks it.
- **Group streak.** Consecutive days a group has finished a game. The host
  and the recap tell them tomorrow's theme and what streak is at stake.

Nothing here reads a clock. The caller passes the group's local date, so the
same date always gives the same theme, and tests can play any day.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from game.machine import Outcome, Result, WordPair
from game.words import choose_pair

if TYPE_CHECKING:
    import anthropic

EPOCH = date(2027, 1, 1)  # day 0 of the rotation; any fixed date works

# Each pack: a theme name and pairs that fit it. Every pair must pass
# game.words.is_valid_pair (checked in tests).
PACKS: dict[str, tuple[tuple[str, str], ...]] = {
    "Finals Week": (
        ("Coffee", "Energy drink"),
        ("Highlighter", "Sticky note"),
        ("Office hours", "Study group"),
        ("Professor", "TA"),
        ("Library", "Study room"),
    ),
    "Late-Night Food": (
        ("Taco Bell", "Wendy's"),
        ("Ramen", "Pho"),
        ("Mozzarella sticks", "Onion rings"),
        ("Nachos", "Quesadilla"),
        ("Waffle House", "IHOP"),
    ),
    "Holiday Break": (
        ("Hot chocolate", "Eggnog"),
        ("Snowman", "Gingerbread man"),
        ("Ugly sweater", "Pajamas"),
        ("Road trip", "Flight home"),
        ("Gift card", "Cash"),
    ),
    "Childhood Throwbacks": (
        ("Pokémon", "Digimon"),
        ("Hannah Montana", "iCarly"),
        ("Tamagotchi", "Furby"),
        ("Club Penguin", "Webkinz"),
        ("Scooby-Doo", "Tom and Jerry"),
    ),
    "Game Day": (
        ("Touchdown", "Home run"),
        ("Referee", "Coach"),
        ("Tailgate", "Watch party"),
        ("Halftime show", "Pregame"),
        ("Fantasy football", "March Madness"),
    ),
    "Music": (
        ("Taylor Swift", "Olivia Rodrigo"),
        ("Karaoke", "Open mic"),
        ("Vinyl", "Cassette"),
        ("AirPods", "Headphones"),
        ("Playlist", "Album"),
    ),
    "Travel": (
        ("Passport", "Boarding pass"),
        ("Hotel", "Airbnb"),
        ("Suitcase", "Backpack"),
        ("Cruise", "Road trip"),
        ("Souvenir", "Postcard"),
    ),
    "Movie Night": (
        ("Netflix", "Hulu"),
        ("Popcorn", "Candy"),
        ("Horror", "Thriller"),
        ("Marvel", "DC"),
        ("Sequel", "Remake"),
    ),
    "Dorm Life": (
        ("Roommate", "RA"),
        ("Mini fridge", "Microwave"),
        ("Bunk bed", "Futon"),
        ("Laundry", "Dishes"),
        ("Shower shoes", "Slippers"),
    ),
    "Wild Animals": (
        ("Penguin", "Puffin"),
        ("Frog", "Toad"),
        ("Octopus", "Squid"),
        ("Cheetah", "Leopard"),
        ("Bee", "Wasp"),
    ),
    "Sweet Tooth": (
        ("Cookie", "Brownie"),
        ("Ice cream", "Frozen yogurt"),
        ("Donut", "Bagel"),
        ("Cheesecake", "Tiramisu"),
        ("Skittles", "M&M's"),
    ),
    "Game Night": (
        ("Minecraft", "Roblox"),
        ("Mario Kart", "Smash Bros"),
        ("Chess", "Checkers"),
        ("Jenga", "Twister"),
        ("Among Us", "Fall Guys"),
    ),
    "Online": (
        ("Story", "Post"),
        ("Selfie", "Group photo"),
        ("Meme", "GIF"),
        ("Snapchat", "BeReal"),
        ("Group chat", "DM"),
    ),
    "Great Outdoors": (
        ("Hiking", "Camping"),
        ("Mountain", "Volcano"),
        ("Kayak", "Canoe"),
        ("Campfire", "Fireworks"),
        ("Tent", "Hammock"),
    ),
}

# Public clue rules, announced by the host and enforced by the group.
# None means a plain day with no twist.
TWISTS: tuple[str | None, ...] = (
    None,
    "One-word clues only.",
    "No saying any colors.",
    "Every clue has to be a place you'd find it.",
    "Describe it like you're talking to a five-year-old.",
    "Every clue has to be exactly three words.",
    "No clues about how it looks.",
)


@dataclass(frozen=True)
class DailyTheme:
    day: date
    name: str
    pairs: tuple[WordPair, ...]  # in the order today's games use them
    twist: str | None


def daily_theme(day: date) -> DailyTheme:
    """Today's theme, the same for every group on this date.

    Packs are shuffled once per cycle of len(PACKS) days, so a pack never
    repeats within a cycle. The pairs' order, and which word is the odd one,
    are shuffled per day.
    """
    index = (day - EPOCH).days
    names = sorted(PACKS)
    cycle, position = divmod(index, len(names))
    random.Random(f"packs-{cycle}").shuffle(names)
    name = names[position]

    rng = random.Random(f"day-{day.isoformat()}")
    pairs = [WordPair(name, a, b) if rng.random() < 0.5 else WordPair(name, b, a) for a, b in PACKS[name]]
    rng.shuffle(pairs)
    return DailyTheme(day=day, name=name, pairs=tuple(pairs), twist=rng.choice(TWISTS))


def daily_pair(
    day: date,
    used: set[WordPair],
    rng: random.Random,
    client: anthropic.Anthropic | None = None,
) -> WordPair:
    """The pair for a group's next game today.

    Uses today's pack first, skipping pairs this group already played. Once the
    pack runs out, asks `choose_pair` for more in the same theme (Claude, if a
    client is given, else the general word bank).
    """
    theme = daily_theme(day)
    played = {frozenset((p.common, p.odd)) for p in used}
    for pair in theme.pairs:
        if frozenset((pair.common, pair.odd)) not in played:
            return pair
    return choose_pair(rng, client, category=theme.name, used=used)


# ---- streaks ---------------------------------------------------------------


@dataclass(frozen=True)
class Streak:
    """One group's daily streak. Immutable: `record_game` returns a new one."""

    current: int = 0  # consecutive days, ending on last_day
    best: int = 0
    last_day: date | None = None
    days_played: int = 0
    games: int = 0

    def to_dict(self) -> dict:
        return {
            "current": self.current,
            "best": self.best,
            "last_day": self.last_day.isoformat() if self.last_day else None,
            "days_played": self.days_played,
            "games": self.games,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Streak:
        last = data.get("last_day")
        return cls(
            current=data["current"],
            best=data["best"],
            last_day=date.fromisoformat(last) if last else None,
            days_played=data["days_played"],
            games=data["games"],
        )


def counts_for_streak(result: Result) -> bool:
    """Only games played through to a real reveal count. One that ended because
    the Impostor left, or too few players were left, does not."""
    return result.outcome in (Outcome.CREW_WINS, Outcome.IMPOSTOR_WINS)


def record_game(streak: Streak, day: date) -> Streak:
    """Count one finished game, played on `day` (the group's local date)."""
    last = streak.last_day
    if last is not None and day < last:
        # A date earlier than the last game (a clock or time-zone mix-up): count
        # the game, never move the streak backwards.
        return replace(streak, games=streak.games + 1)
    if last == day:
        return replace(streak, games=streak.games + 1)
    current = streak.current + 1 if last == day - timedelta(days=1) else 1
    return Streak(
        current=current,
        best=max(streak.best, current),
        last_day=day,
        days_played=streak.days_played + 1,
        games=streak.games + 1,
    )


def streak_on(streak: Streak, day: date) -> int:
    """The streak as it stands on `day`: kept alive if they played today or
    yesterday, otherwise 0 (it already broke)."""
    if streak.last_day in (day, day - timedelta(days=1)):
        return streak.current
    return 0


def at_risk(streak: Streak, day: date) -> bool:
    """True if the group has a streak going but hasn't played yet today."""
    return streak.current > 0 and streak.last_day == day - timedelta(days=1)


# ---- what the host says ------------------------------------------------------


def theme_intro(theme: DailyTheme, streak: Streak) -> str:
    """Said after the rules, before the first game of the call."""
    lines = [f"Today's theme is {theme.name}."]
    if theme.twist:
        lines.append(f"Today's twist: {theme.twist}")
    days = streak_on(streak, theme.day)
    if days and at_risk(streak, theme.day):
        lines.append(f"You're on a {days}-day streak. Finish a game to make it {days + 1}.")
    elif days:
        lines.append(f"You're on a {days}-day streak.")
    return " ".join(lines)


def tomorrow_teaser(day: date, streak: Streak) -> str:
    """Said at goodbye, and added to the group recap text."""
    tomorrow = daily_theme(day + timedelta(days=1))
    days = streak_on(streak, day)
    if at_risk(streak, day):  # no finished game yet today: the streak ends at midnight
        return f"Tomorrow's theme is {tomorrow.name}. Finish a game today to keep your {days}-day streak."
    if days >= 2:
        return f"Tomorrow's theme is {tomorrow.name}. Play tomorrow to keep your {days}-day streak."
    if days == 1:
        return f"Tomorrow's theme is {tomorrow.name}. Play tomorrow to start a streak."
    return f"Tomorrow's theme is {tomorrow.name}. See you then!"
