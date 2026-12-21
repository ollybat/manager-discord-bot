# AI strikes, AI log channel and server knowledge — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Warn players three times for mocking the AI before a 10-minute timeout, send every AI event to an auto-created staff-only channel, and give the AI the whole server's layout plus the RCE store and events.

**Architecture:** Strikes live in SQLite (schema 28). A new `spinback/ai/ai_log.py` builds and posts AI log cards. A new `spinback/ai/server_layout.py` turns a guild into text for the prompt. The RCE bot gains a read-only `GET /internal/knowledge` partner endpoint, which `RceLink.ensure_knowledge` caches for 15 minutes.

**Tech Stack:** Python 3.11, discord.py 2.7, SQLite (manager); Node 24 ESM (RCE).

**Spec:** docs/superpowers/specs/2026-12-21-ai-strikes-and-log-channel-design.md

## Global Constraints
- Defaults: AI_MOCK_WARNINGS=3, AI_MOCK_TIMEOUT_MINUTES=10, AI_STRIKE_HOURS=24.
- The log channel is named `spinback-ai-logs`. @everyone cannot view it; the bot and the configured staff roles can.
- Staff, admins, the guild owner and bots are never warned or timed out.
- SpinBack branding, console Rust wording, blue theme (use the existing brand colours).
- No secrets in the knowledge endpoint; it only answers GET with a guild snowflake.

## Review Focus
- A strike older than 24 h: the next mock is warning 1/3 again (test_strike_expires).
- The bot lacks Timeout Members at the 4th strike: log "could not time out", keep the count (test_timeout_without_permission_keeps_strikes).
- The log channel was deleted by hand: posting falls back to the ticket logs channel, and `/ai setup on` recreates it (test_log_falls_back_when_channel_missing).
- A huge server (500 channels): the layout text stays under 4000 chars (test_layout_is_capped).
- The RCE bot is older and answers 404 for /internal/knowledge: the AI just has no store section (test_knowledge_404_is_empty).

---

### Task 1: Strike storage (schema 28)
**Files:** Modify `spinback/core/database.py`, `spinback/core/db/ai.py`; Test `tests/test_ai_strikes.py`, update the version in `tests/test_core.py` and `tests/test_features.py`/docs/PROJECT_MAP.md.
**Produces:** `Database.add_ai_strike(guild_id:int, user_id:int, hours:int=24, now:datetime|None=None) -> int` (the new count; it resets to 1 when the last strike is older than `hours`), `Database.reset_ai_strikes(guild_id, user_id) -> None`, `Database.ai_strikes(guild_id, user_id) -> int`. Also `ai_settings()["log_channel"]` and `set_ai_settings(..., log_channel=int|None)`.
- [ ] Tests: 1, 2, 3 in a row; expiry after 25 h gives 1; reset gives 0; log_channel round trip.
- [ ] Implement it, with a column migration for `ai_settings.log_channel` and SCHEMA_VERSION=28.
- [ ] pytest green; commit.

### Task 2: Strike ladder in the assistant
**Files:** Modify `spinback/ai/assistant.py` (replace `time_out_mocker` with `handle_mocker`), `.env.example`, `spinback/commands/ai.py` (status line). Test `tests/test_ai_strikes.py`.
**Produces:** `TicketAssistant.handle_mocker(channel, member, row) -> str` (the note appended to the reply). Strikes 1..N give `⚠️ **Warning {n}/{N}**: please don't make fun of the helper. After {N} warnings you'll be timed out for {m} minutes.` Strike N+1 gives a timeout, resets the count and posts `⏳ **{name}** has been timed out for {m} minutes for mocking the AI.` With warnings at 0, the first mock is a timeout. Every outcome calls `ai_log.post`.
- [ ] Tests: three warnings then a timeout; staff exempt; no permission keeps the strikes; warnings=0 times out at once.
- [ ] Implement; commit.

### Task 3: AI log channel and log cards
**Files:** Create `spinback/ai/ai_log.py`; modify `spinback/commands/ai.py` (`/ai setup` creates the channel), `spinback/ai/assistant.py` (post on reply, hand-over, auto-close, knowledge gap, unavailable). Test `tests/test_ai_log.py`.
**Produces:** `ai_log.CHANNEL_NAME="spinback-ai-logs"`, `async ensure_channel(guild, db) -> TextChannel|None` (reuses the stored or same-named channel, else creates it private with staff-role overwrites), `log_channel(guild, db) -> channel|None` (the AI channel, else the ticket logs channel), `log_card(kind:str, *, title:str, lines:list[str], ticket_id=None, member=None) -> discord.Embed` (footer "AI log · {kind} · {ticket_id}"), and `async post(guild, db, kind, **card) -> bool`.
- [ ] Tests: ensure_channel creates once and reuses; private overwrites; fallback to logs_channel; post swallows Discord errors.
- [ ] Implement and wire it in; commit.

### Task 4: Server knowledge
**Files:** Create `spinback/ai/server_layout.py`; modify `spinback/core/rce.py` (`ensure_knowledge`, `knowledge_text`, `format_knowledge`), `spinback/ai/assistant.py` (`server_context` gains `layout` and `rce_knowledge`), and the refresher that already calls ensure_rules. Test `tests/test_server_knowledge.py`.
**Produces:** `server_layout.layout_text(guild, limit=4000) -> str`: the member count, then categories with their visible text channels (`#name — topic`), then roles (no @everyone or managed roles, highest first, with member counts). Also `format_knowledge(data) -> str`, made of a store section (`- Name (Category) £price — description`) and an events section (`- Name: state, next at <UTC>, prize`).
- [ ] Tests: layout ordering and cap; format_knowledge; a 404 gives "".
- [ ] Implement; prompt rule: "When you point the player somewhere, use the exact channel name from the server layout (e.g. #support) and the exact command."
- [ ] Commit.

### Task 5: RCE knowledge endpoint (rust-console-discord-bot)
**Files:** Modify `src/web/partner.js` (`knowledgeFacts({ products, events }, guildId)` and the route), `src/bot.js` (pass `products: storeProducts`, `events: g => clanEvents.view(g).events`). Test `test/partner.test.js`; update CHANGELOG.
**Produces:** `GET /internal/knowledge?guild=` → `{ store: [{name, category, price, currency:'GBP', billing, description}], events: [{name, state, nextAt (ISO|null), prize, format}] }`.
- [ ] Tests; implement; npm test, check and format; commit; open a draft PR.

### Task 6: Better replies, docs and verification
- [ ] Prompt: the `<mocking>` block says to reply calmly in one sentence without lecturing (the bot adds the warning line itself). `<style>` gains the channel-pointing rule and "end with at most one question".
- [ ] README, SETUP_GUIDE and .env.example cover the new env vars and the log channel.
- [ ] Full checks (pytest, ruff, flake8, validators); push; open a draft PR.
