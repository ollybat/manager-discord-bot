# Close-ticket upgrade: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Typing "close ticket" closes the ticket reliably. It never closes on "don't close", and a Keep it open button gives a 10-second undo. Staff can close a ticket by typing a short "close".

**Architecture:** The text rules live in `spinback/ai/assistant.py` (`wants_close`, plus a new `staff_wants_close`). The flow lives in `spinback/tickets/service.py`: `on_ticket_message` routes the message, and `close_on_request` waits out the grace period, then closes or stops. A small `KeepOpenView` sets an `asyncio.Event` for that channel.

**Tech Stack:** Python 3.11+, discord.py 2.7, unittest under pytest.

**Spec:** `docs/superpowers/specs/2026-12-20-close-ticket-upgrade-design.md`

## Global Constraints

- The grace period is 10 seconds. It can be changed with `CLOSE_GRACE_SECONDS`, and tests set it to 0.
- Audit names: `ai_auto_closed` (owner close, unchanged), `staff_typed_close` (staff close), `ai_close_cancelled` (Keep it open pressed).
- Closing goes through the existing `close_system` only.
- `ruff check .`, `ruff format --check .` and `python -m pytest -q` must pass.

## Review Focus

- A message with a negation anywhere ("pls don't delete it", "wait dont close") never closes. Test in Task 1.
- A long message that only mentions closing ("I'll close my base door") never closes. Test in Task 1.
- Keep it open pressed by someone who isn't the owner or staff is refused, and the close goes ahead. Test in Task 2.
- A second close request while one is already waiting doesn't start a second countdown. Test in Task 2.
- Staff typing a sentence about closing ("I'll close this once you send the clip") doesn't close. Test in Task 1.

---

### Task 1: Phrase rules

**Files:**
- Modify: `spinback/ai/assistant.py`
- Test: `tests/test_ai_auto_close.py` (class `CloseRequestTests`)

**Interfaces:**
- Produces: `wants_close(text: str) -> bool` (fixed) and `staff_wants_close(text: str) -> bool` (new).

- [ ] **Step 1: Write the failing tests.**
  - `test_negations_never_close`: `wants_close(...)` is False for "dont close my ticket", "do not delete this ticket", "don't close it yet", "not yet, wait", "wait dont close", "pls don't delete it", "no need to close".
  - `test_everyday_phrasings_close`: True for "all good you can close it", "sorted thanks you can close", "ok close it", "close it bro", "im done close it", "can u close this", "thanks all sorted, close please", "ticket can be closed", "issue fixed you can close the ticket", "close ticket", "delete ticket".
  - Still False: "how do i close my ticket", "why did you close my ticket", "done", "I'll close my base door tonight", "close this door".
  - `test_staff_short_commands`: `staff_wants_close` is True for "close", "close ticket", "close this", "delete ticket", "close pls". It is False for "I'll close this once you send the clip", "can you close the gate", "closed", "close this door".
- [ ] **Step 2:** Run `python -m pytest -q tests/test_ai_auto_close.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Add a `_NEGATION` regex (`\b(?:don'?t|do\s+not|dont|not\s+yet|wait|never|no\s+need)\b`). Strip leading filler (`all good|sorted|thanks|thank you|ty|ok|okay|im done|i'm done|issue fixed|fixed|done`, followed by a comma, "you can" or "u can"), then trailing filler (`bro|mate|man|pls|please|now|thanks|ty`). Then apply the existing rules, plus `\bticket\s+can\s+be\s+(?:closed|deleted)\b`. `staff_wants_close` takes at most 4 words, no negation, and matches `^(?:close|delete|end)(?:\s+(?:it|this|ticket|the\s+ticket|this\s+ticket))?(?:\s+(?:pls|please|now))?[.!]*$`.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit: "Close requests: never on 'don't', catch everyday phrasings, staff short commands".

### Task 2: Keep it open grace period and staff close

**Files:**
- Modify: `spinback/tickets/service.py`
- Test: `tests/test_ai_auto_close.py` (classes `CloseRequestTests` and `CloseOnRequestTests`)

**Interfaces:**
- Consumes: `wants_close` and `staff_wants_close` from Task 1.
- Produces:
  - `TicketService.close_on_request(channel, row, by_staff: int | None = None) -> None`
  - `TicketService.close_grace: float`, read from `CLOSE_GRACE_SECONDS` (default 10)
  - `KeepOpenView(service, channel_id: int, owner_id: int)`, with button custom_id `spinback:ticket:keep_open`

- [ ] **Step 1: Write the failing tests.**
  - Existing `CloseOnRequestTests` set `service.close_grace = 0` and still pass.
  - `test_keep_open_cancels`: during the wait, `service.cancel_close(channel_id, user_is_allowed=True)` is called. Then `close_system` is not called, the audit has `ai_close_cancelled`, and a "staying open" note is sent.
  - `test_keep_open_refuses_strangers`: `KeepOpenView` refuses a user who is neither the owner nor staff, with an ephemeral "🔒" reply, and the close goes ahead.
  - `test_second_request_while_waiting_is_ignored`: two `close_on_request` calls run together with grace 0.05. `close_system` is called once.
  - `test_staff_typing_close_closes`: a staff member (not the owner) sending "close ticket" calls `close_on_request` with `by_staff=<their id>`. Staff sending "I'll close this once you send the clip" doesn't.
  - `test_staff_close_audits_staff_typed_close`: `close_on_request(channel, row, by_staff=55)` with grace 0 records `staff_typed_close` and uses reason "Closed by staff in the ticket".
- [ ] **Step 2:** Run `python -m pytest -q tests/test_ai_auto_close.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - `self._closing: dict[int, asyncio.Event]` tracks channels in a countdown. A channel already in it returns straight away.
  - The goodbye card says it will close in N seconds and carries `KeepOpenView`. The view's timeout is the grace period plus 5 seconds.
  - Wait with `asyncio.wait_for(event.wait(), self.close_grace)`. If the event is set: audit `ai_close_cancelled`, edit the buttons off, post "👍 Okay, this ticket is staying open.", and return.
  - Otherwise, run the existing close and the existing failure handling. In `on_ticket_message`, a staff member who isn't the owner and whose message passes `staff_wants_close` calls `_spawn(self.close_on_request(channel, row, by_staff=author.id))` and returns.
- [ ] **Step 4:** Run `python -m pytest -q`, `ruff check .` and `ruff format --check .`. Expected: all pass.
- [ ] **Step 5:** Commit: "Close requests: 10-second Keep it open button, staff can type close". Also update README.md's ticket AI section and docs/SETUP_GUIDE.md if they list AI environment variables (add `CLOSE_GRACE_SECONDS`).
