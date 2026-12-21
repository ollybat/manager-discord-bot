# AI strikes, AI log channel and server knowledge

## Why
Players troll the ticket AI. The owner wants a fair ladder (warnings before a timeout), every AI event in
one staff-only place, better replies, and an AI that knows the whole server.

## Goals
- Mocking the AI: warning 1/3, 2/3, 3/3, then the next mock is a 10-minute timeout and the count resets.
  Strikes expire 24 h after the last one. Staff, admins, the owner and bots are never warned.
- `/ai setup on` creates (or reuses) a private `#spinback-ai-logs` channel that only staff and the bot can
  see, and stores it. Every AI event is posted there as a card: replies, warnings, timeouts, hand-overs,
  closes, knowledge gaps, errors. Falls back to the ticket logs channel when no AI channel exists.
- The AI also learns the Discord server layout (categories, channels with topics, roles, member count)
  and, from the RCE bot, the store catalogue (names, prices, what they are) and clan events with times.
- Better replies: point to real channels/commands from the layout, answer first, one follow-up question.

## Non-goals / anti-goals
- No AI in normal chat (tickets and @-mentions in tickets only, as today).
- Never warn or time out staff; never let the AI decide punishments beyond this ladder.
- Turning the AI off never deletes the log channel.

## Approaches
1. **Strikes in the database + AI log module (picked).** Durable across redeploys, testable.
2. In-memory strike counter: lost on every Railway deploy, so a troll resets by waiting for a deploy.
3. Reuse /warn records: mixes AI strikes into moderation history and has no expiry.

## Decisions
- Env: `AI_MOCK_WARNINGS` (default 3, 0 = timeout at once), `AI_MOCK_TIMEOUT_MINUTES` (10, 0 = warnings
  only), `AI_STRIKE_HOURS` (24).
- Schema 28: `ai_strikes(guild_id, user_id, count, last_at)` and `ai_settings.log_channel`.
- RCE: new read-only partner endpoint `GET /internal/knowledge?guild=` (store catalogue + clan events).
- Builder's call: card wording, channel permission details, how layout is trimmed to the prompt budget.
