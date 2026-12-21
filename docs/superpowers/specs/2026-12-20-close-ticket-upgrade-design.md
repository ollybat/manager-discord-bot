# Close-ticket upgrade: design

## Intent

When someone in a ticket asks for it to be closed, the bot should close and delete it. It must never close a ticket the player asked to keep open, and a mistaken close must be undoable. The owner asked for this so players and staff can close tickets by just saying so.

## Goals

- Fix a bug: "dont close my ticket" and "do not delete this ticket" currently close the ticket.
- Catch everyday phrasings that are missed today: "all good you can close it", "sorted thanks you can close", "ok close it", "close it bro", "im done close it", "can u close this", "ticket can be closed".
- Show a goodbye card with a **Keep it open** button and wait 10 seconds before closing. Pressing the button cancels the close.
- Close the ticket the same way when a staff member types a short "close ticket" or "close" in it.

## Non-goals and anti-goals

- No change to the archive or delete flow itself (`close_system`).
- Questions about closing ("how do I close my ticket?", "why did you close my ticket") must not close anything.
- Staff talking about closing in a longer sentence ("I'll close this once you send the clip") must not close anything.

## Approaches

1. **Regex rules with negation and filler words (picked).** Fast and predictable, with no AI call before acting, and the phrase tests pin the behaviour down.
2. **Ask the AI model whether the message means "close".** It understands more phrasings, but it is slow, costs tokens, depends on the AI being up, and can't be pinned down by tests.
3. **Always show a confirm button instead of closing.** The safest option, but the owner wants the bot to just do it. The 10-second Keep it open button gives most of the safety without the extra click.

## Design

- `wants_close(text)`:
  - Returns false if the message has a negation (don't / do not / dont / not yet / wait / never / no need to).
  - Removes leading filler ("all good", "sorted", "thanks", "ok", "im done", "issue fixed", followed by a comma or "you can") and trailing filler ("bro", "mate", "pls", "now", "thanks").
  - Then applies the existing short-command and "verb … ticket" rules. It also accepts "ticket can be closed/deleted".
- `staff_wants_close(text)`: true only for a short command of 4 words or fewer, such as "close", "close ticket", "close this", "delete ticket".
- `close_on_request(channel, row, by)`:
  - Posts the goodbye card with a **Keep it open** button and waits `CLOSE_GRACE_SECONDS` (10).
  - If the ticket's owner or a staff member presses the button within that time, the close is cancelled: the bot audits `ai_close_cancelled` and posts a short note.
  - Otherwise it closes as it does today.
  - Staff-requested closes are audited as `staff_typed_close`.
- Tests cover every phrase in this document, the cancel button, and a staff close.

## Left to the builder

How the wait and cancel are wired (an `asyncio.Event` per channel set by the button is fine), and the exact wording of the cards.
