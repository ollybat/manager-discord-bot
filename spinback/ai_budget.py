"""Keep each AI request small enough for free plans, without losing what matters.

Groq's free plan allows about 8,000 tokens a minute per model, and one ticket reply used to ask for 6,600:
every rule section, the RCE rules, saved replies, info-channel posts and up to 40 ticket messages. Now the
prompt has a budget (AI_PROMPT_TOKENS, default 2,000 on Groq, unlimited on paid services):

- The ticket keeps the player's first message (the form answers) and as many of the newest messages as fit.
- Server information is split into blocks and the ones that match the ticket's words come first; the server
  name, time and live status are always kept.

Also here: reading "try again in 4.2s" from a rate-limit error, and the backup models to use while one
model's limit is used up (each Groq model has its own limit).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

CHARS_PER_TOKEN = 4
DEFAULT_BUDGETS = {"groq": 2000}  # tokens for the user prompt; others unlimited
HISTORY_SHARE = 0.55
ALWAYS_KEEP_BLOCKS = 2  # "Server name: …" and "Current time: …" (and live status, which follows them)
MAX_WAIT_SECONDS = 15.0
BACKUP_MODELS = {
    "groq": ("openai/gpt-oss-20b", "llama-3.1-8b-instant"),
    "gemini": ("gemini-2.5-flash-lite",),
}
_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = frozenset(
    "the and for you your with that this have has are was were not but can will from what when how why "
    "they them their there here just about please help need want get got its it's into out our server "
    "player staff ticket rules rule".split()
)
_RETRY = re.compile(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)\s*(ms|s)?", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def prompt_budget(provider_key: str, env: Mapping[str, str] | None = None) -> int:
    """Tokens the user prompt may use (0 means no limit). AI_PROMPT_TOKENS overrides the default."""
    env = os.environ if env is None else env
    raw = str(env.get("AI_PROMPT_TOKENS", "")).strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_BUDGETS.get(provider_key, 0)


def words(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if word not in _STOP}


def trim_history(text: str, budget_chars: int) -> str:
    """The first message (the player's form) plus the newest messages that fit, oldest first."""
    if budget_chars <= 0 or len(text) <= budget_chars:
        return text
    lines = text.split("\n")
    first, rest = lines[0][: budget_chars // 3], lines[1:]
    room = budget_chars - len(first) - 90  # room for the "left out" note and line breaks
    kept: list[str] = []
    for line in reversed(rest):
        if len(line) + 1 > room:
            if not kept and room > 200:  # always show at least part of the newest message
                kept.append(line[: room - 1] + "…")
            break
        kept.append(line)
        room -= len(line) + 1
    kept.reverse()
    skipped = len(rest) - len(kept)
    gap = [f"[… {skipped} earlier message(s) left out to keep the request small …]"] if skipped else []
    return "\n".join([first, *gap, *kept])


def fit_context(context: str, query: str, budget_chars: int) -> str:
    """Server information within budget: the first blocks always, then the blocks most about `query`."""
    if budget_chars <= 0 or len(context) <= budget_chars:
        return context
    blocks = [block for block in context.split("\n\n") if block.strip()]
    keep = blocks[:ALWAYS_KEEP_BLOCKS]
    room = budget_chars - sum(len(block) + 2 for block in keep)
    wanted = words(query)
    scored = []
    for index, block in enumerate(blocks[ALWAYS_KEEP_BLOCKS:], start=ALWAYS_KEEP_BLOCKS):
        hits = len(wanted & words(block))
        # Live status and wipes are short and often what players ask about; they win ties.
        scored.append((-hits, len(block), index, block))
    chosen: dict[int, str] = {}
    for _neg_hits, _size, index, block in sorted(scored):
        if room <= 120:
            break
        if len(block) + 2 > room:
            block = block[: room - 3].rsplit("\n", 1)[0] + "\n…"
        chosen[index] = block
        room -= len(block) + 2
    ordered = keep + [chosen[index] for index in sorted(chosen)]
    return "\n\n".join(ordered)


def retry_after(message: str) -> float | None:
    """Seconds a rate-limit error asks us to wait ("try again in 4.19s", "1m2.5s", "350ms")."""
    found = _RETRY.search(message or "")
    if not found:
        return None
    minutes, amount, unit = found.groups()
    seconds = float(amount) / 1000 if unit == "ms" else float(amount)
    return seconds + 60 * int(minutes or 0)


def backups(provider_key: str, current: str) -> list[str]:
    return [model for model in BACKUP_MODELS.get(provider_key, ()) if model != current]
