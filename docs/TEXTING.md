# How every game texts its players

Decided Jan 1 (Ethan, CHE-76). This is the rule for Impostor and for **every game we add**: no blocks of text in iMessage. What players have to read comes as a picture card.

## The rules

1. **Anything a player reads is a card.** A secret word, a question, a list of choices, the result. Use `imessage/cards.py` and don't draw your own, so every game looks the same. `who=mascot(session)` (`imessage.play.mascot`) puts whoever is on the tile on it, on her own background and in her colours, so the texts match the call:

   | Card | Use it for | In Impostor |
   |---|---|---|
   | `prompt_card` | one thing to read | the secret word |
   | `choice_card` | a question with numbered answers | the vote |
   | `photo_card` | three people to pick from, with photos | Kiss, Marry, Kill |
   | `photo_result_card` | who won, and a row of people per round | its recap |
   | `result_card` | who won, up to two facts, the scores | the recap |

2. **Every card comes with a text that says the same.** `ChertMessenger.send_card(phone, picture, text)` sends the text if the picture fails. Without it a player could miss their word.
3. **"Got it" is a thumbs up on the player's own text** (`ChertMessenger.react`), never a new message.
4. **Short replies stay text:** one idea per line, a blank line between parts, a few lines at most.
5. **Numbered choices accept the number or the name.** A player's or option's number is the same on everyone's card.
6. **A card never gives a secret away.** If players get different secrets, their cards have the same layout. If one of those cards can't be drawn, everybody gets the text.
7. **Cards go one to one, all at the same time** (`asyncio.gather`). Draw them with `imessage.play.draw`, so the call's audio isn't held up. Never make the game wait for a card that isn't essential.

## Why it's built this way

- **Chert's Shared plan** has no bold text, polls or effects, and its group chats take plain text only. Pictures and the six standard reactions work one to one.
- **Speed**, measured Jan 1 on our line until Chert reported "sent": a text took 1.4 to 1.7 s, a card 2.4 to 3.4 s. Four cards at once took 3.3 s. Four is the most we've tested, so `send_card` sends at most four at a time.
- **Limits:** 100 messages an hour for the project, incoming ones included. A card counts as one message. Reactions are free, at most 30 a minute.
- **Letters:** the typeface covers Latin letters. A card with anything else raises `CannotDraw`, and the text goes instead. Emoji are left out of the picture.

## Adding a game

Write a `*_text` and a `*_card` function side by side for each message, as in `imessage/play.py`, and test both: that the text says everything, and that the card draws with the longest text and the most players you allow.
