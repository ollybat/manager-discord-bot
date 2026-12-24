"""Ideas from players: everyone can vote on them, and staff say what becomes of each.

An idea is a card of its own in the channel staff picked. The numbers on its buttons are the votes. Staff answer from
/suggestion list with "Planned", "Done" or "Not this time" and a few words: the card shows it, and whoever sent the idea
gets a private message.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from typing import Any, NamedTuple

import discord

from spinback.brand.theme import BLUE, MUTED, SKY, SUCCESS
from spinback.community import posted
from spinback.core import background
from spinback.core.utils import suggestion_custom_id, utcnow
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

NEW_ID = "spinback:suggestion:new"
LEAST, MOST = 5, 1000
"""Letters in an idea."""
AN_HOUR = 3
"""How many ideas one player can send in an hour."""
SHOWN = 10
"""Ideas on one page of the staff list."""
DRAWN_FOR = 60
"""Days after which an idea keeps the look it has."""


class State(NamedTuple):
    emoji: str
    name: str
    colour: discord.Colour
    news: str
    """What the player reads in private."""
    voting: bool


STATES = {
    "planned": State("📌", "Planned", SKY, "Your idea is planned", True),
    "done": State("✅", "Done", SUCCESS, "Your idea is done", False),
    "no": State("❌", "Not this time", MUTED, "Your idea: not this time", False),
}
"""What staff can answer. Until then an idea is "open"."""


def channel_of(bot: Any, guild: Any) -> Any:
    """Where ideas go; None until staff picked a channel, and when it's gone."""
    config = bot.database.config(guild.id)
    return (
        guild.get_channel(config["suggestion_channel"]) if config and config["suggestion_channel"] else None
    )


def _not_set_up() -> Refused:
    return Refused(
        "Suggestions aren't set up yet",
        "Staff can pick a channel for them with `/suggestion config`.",
        kind="info",
    )


def _there(bot: Any, guild: Any, suggestion_id: str) -> Any:
    row = bot.database.suggestion(guild.id, suggestion_id)
    if row is None:
        raise Refused("This idea is gone", "Somebody took it down.", kind="info")
    return row


def _link(guild: Any, row: Any) -> str:
    return f"https://discord.com/channels/{guild.id}/{row['channel_id']}/{row['message_id']}"


def _title(row: Any, most: int = 70) -> str:
    """An idea on one line."""
    return kit.clip(" ".join(str(row["body"]).split()), most)


def _name(guild: Any, row: Any) -> str:
    member = guild.get_member(row["author_id"])
    return kit.escape(member.display_name) if member else "somebody who left"


# ---------------------------------------------------------------- what everyone sees


def _standing(votes: dict[str, int]) -> str:
    total = votes["up"] + votes["down"]
    if not total:
        return "No votes yet. What do you think?"
    share = round(100 * votes["up"] / total)
    return f"{kit.bar(votes['up'], total)}\n**{share}% want it**, {kit.plural(total, 'vote')}"


def _vote_buttons(bot: Any, suggestion_id: str, votes: dict[str, int], off: bool = False) -> list[kit.Button]:
    def button(way: str, value: int, emoji: str) -> kit.Button:
        async def pressed(interaction: Any) -> None:
            await vote(bot, suggestion_id, value, interaction)

        return kit.button(
            str(votes[way]), pressed, emoji=emoji, id=suggestion_custom_id(way, suggestion_id), off=off
        )

    return [button("up", 1, "👍"), button("down", -1, "👎")]


def new_button(bot: Any, *, style: str = "grey") -> kit.Button:
    async def pressed(interaction: Any) -> None:
        await start(interaction, bot)

    return kit.button("Suggest something", pressed, style=style, emoji="💡", id=NEW_ID)


def _answer(row: Any) -> str | None:
    """What staff said about it."""
    state = STATES.get(row["status"])
    if state is None:
        return None
    words = f"\n{kit.quote(kit.escape(row['answer']))}" if row["answer"] else ""
    return f"{state.emoji} **{state.name}**{words}"


def card(bot: Any, guild: Any, row: Any) -> kit.Card:
    """An idea in the channel, with its votes on the buttons."""
    votes, state = bot.database.suggestion_votes(row["suggestion_id"]), STATES.get(row["status"])
    member = guild.get_member(row["author_id"])
    words = f"### 💡 Idea from {_name(guild, row)}\n{kit.escape(row['body'])}"
    return kit.Card(
        kit.section(words, member.display_avatar.url) if member else words,
        _answer(row),
        kit.divider(),
        _standing(votes),
        kit.row(
            *_vote_buttons(bot, row["suggestion_id"], votes, off=state is not None and not state.voting),
            new_button(bot),
        ),
        colour=state.colour if state else BLUE,
        timeout=None,
        signed=False,
    )


def invite(bot: Any) -> kit.Card:
    """The card on top of the channel that asks for ideas."""
    return kit.Card(
        kit.banner("ideas", "## 💡 Suggestions"),
        "What would make the server better? Press the button and write it down. It goes into this channel, everyone "
        "can vote on it, and staff say what becomes of it.",
        kit.row(new_button(bot, style="blue")),
        timeout=None,
    )


async def vote(bot: Any, suggestion_id: str, value: int, interaction: Any) -> None:
    """A vote on an idea: 1 for it, -1 against it. The same vote again takes it back."""
    guild = interaction.guild
    row = _there(bot, guild, suggestion_id)
    if row["status"] in STATES and not STATES[row["status"]].voting:
        raise Refused("The voting is over", "Staff answered this idea already.", kind="info")
    bot.database.record_suggestion_vote(suggestion_id, interaction.user.id, value, utcnow().isoformat())
    fresh = card(bot, guild, row)
    await kit.redraw(interaction, fresh)
    bot.database.update_suggestion(suggestion_id, look=fresh.fingerprint())


# ---------------------------------------------------------------- sending one


async def start(interaction: Any, bot: Any) -> None:
    """Opens the form for a new idea."""
    if channel_of(bot, interaction.guild) is None:
        await kit.answer(interaction, _not_set_up().card())
        return

    async def sent(answer: Any, given: dict[str, Any]) -> None:
        await answer.response.defer(ephemeral=True, thinking=True)
        row = await publish(bot, answer.guild, answer.user, given["idea"])
        await kit.answer(answer, _is_up(bot, answer.guild, row))

    await interaction.response.send_modal(
        kit.Form(
            "Suggest something",
            sent,
            idea=kit.field(
                "Your idea",
                "What should change, and why? One idea at a time.",
                long=True,
                least=LEAST,
                most=MOST,
            ),
        )
    )


async def publish(bot: Any, guild: Any, member: Any, words: str) -> Any:
    """Puts an idea up for voting and gives back its row."""
    database, channel = bot.database, channel_of(bot, guild)
    if channel is None:
        raise _not_set_up()
    words = words.strip()[:MOST]
    if len(words) < LEAST:
        raise Refused("Write a little more", "So that others know what you mean.")
    same = " ".join(words.lower().split())
    for row in database.guild_suggestions(guild.id, 200):
        if row["status"] == "open" and " ".join(row["body"].lower().split()) == same:
            raise Refused(
                "That idea is there already",
                "Give it your vote instead.",
                kit.row(kit.link("Go to it", _link(guild, row))),
                kind="info",
            )
    hour_ago = (utcnow() - timedelta(hours=1)).isoformat()
    if database.suggestions_since(guild.id, member.id, hour_ago) >= AN_HOUR:
        raise Refused("That's a lot of ideas", "Send your next one in an hour.", kind="info")
    suggestion_id = uuid.uuid4().hex[:6].upper()
    database.create_suggestion(
        suggestion_id=suggestion_id,
        guild_id=guild.id,
        author_id=member.id,
        body=words,
        created_at=utcnow().isoformat(),
    )
    fresh = card(bot, guild, database.suggestion(guild.id, suggestion_id))
    try:
        message = await channel.send(view=fresh, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as error:
        database.forget_suggestion(suggestion_id)
        if isinstance(error, discord.Forbidden):
            raise posting.cant_post(channel) from None
        raise Refused("Discord didn't take your idea", "Try again in a moment.") from None
    database.update_suggestion(
        suggestion_id, channel_id=channel.id, message_id=message.id, look=fresh.fingerprint()
    )
    row = database.suggestion(guild.id, suggestion_id)
    if posted.get(database, guild.id, "ideas").settings.get("threads"):
        background.later(_talk(message, _title(row)), "a thread under an idea")
    return row


async def _talk(message: Any, name: str) -> None:
    """A thread under an idea, to talk about it."""
    try:
        await message.create_thread(name=name)
    except discord.HTTPException as error:
        log.warning("No thread under an idea in channel %s: %s", message.channel.id, error)


async def remove(bot: Any, guild: Any, row: Any) -> None:
    """Takes an idea down, with its votes."""
    bot.database.forget_suggestion(row["suggestion_id"])
    await posting.remove(guild.get_channel(row["channel_id"]), row["message_id"])


def _is_up(bot: Any, guild: Any, row: Any) -> kit.Card:
    async def take_back(interaction: Any) -> None:
        now = _there(bot, guild, row["suggestion_id"])
        if now["status"] != "open":
            raise Refused("Staff answered it already", "So it stays up.", kind="info")
        await interaction.response.defer()
        await remove(bot, guild, now)
        await kit.redraw(
            interaction, kit.notice("ok", "Your idea is gone", "You can send another one at any time.")
        )

    return kit.notice(
        "ok",
        "Your idea is up",
        "Everyone can vote on it now. You get a private message when staff answer it.",
        kit.row(kit.link("Go to it", _link(guild, row)), kit.button("Take it back", take_back)),
    )


# ---------------------------------------------------------------- what staff say about it


async def settle(
    bot: Any, guild: Any, member: Any, suggestion_id: str, state: str, words: str = ""
) -> bool | None:
    """Staff answer an idea, or open it for votes again. Gives back whether the player got the private message; None
    when there is nobody to tell."""
    row = _there(bot, guild, suggestion_id)
    bot.database.update_suggestion(suggestion_id, status=state, answer=words[:500], answered_by=member.id)
    about = {"idea": _title(row, 200), "player": row["author_id"], "state": state, "words": words[:200]}
    bot.database.audit(guild.id, None, member.id, "suggestion_answered", json.dumps(about))
    await draw_again(bot, guild, suggestion_id)
    author = guild.get_member(row["author_id"])
    if state not in STATES or author is None or author.id == member.id:
        return None
    return await _tell(author, guild, bot.database.suggestion(guild.id, suggestion_id))


async def _tell(author: Any, guild: Any, row: Any) -> bool:
    state = STATES[row["status"]]
    news = kit.Card(
        f"### {state.emoji} {state.news}",
        f"Staff of {kit.escape(guild.name)} answered it.",
        kit.quote(kit.escape(row["answer"])) if row["answer"] else None,
        kit.divider(),
        f"You wrote\n{kit.quote(kit.escape(row['body']))}",
        kit.row(kit.link("Go to it", _link(guild, row))),
        colour=state.colour,
    )
    try:
        await author.send(view=news)
    except discord.HTTPException:
        return False
    return True


async def draw_again(bot: Any, guild: Any, suggestion_id: str) -> None:
    """Changes the card in the channel to how the idea looks now. One that somebody deleted stays away."""
    row = bot.database.suggestion(guild.id, suggestion_id)
    channel = guild.get_channel(row["channel_id"]) if row and row["message_id"] else None
    if channel is None:
        return
    fresh = card(bot, guild, row)
    try:
        message = await posting.publish_again(channel, fresh, row["message_id"])
    except discord.HTTPException as error:
        log.warning("Could not draw idea %s again: %s", suggestion_id, error)
        return
    if message is None:
        bot.database.update_suggestion(suggestion_id, message_id=None)
    else:
        bot.database.update_suggestion(suggestion_id, message_id=message.id, look=fresh.fingerprint())


async def refresh(bot: Any) -> None:
    """Draws the ideas again that should look different by now, for example after the bot learned a new look."""
    for row in bot.database.suggestions_to_draw(DRAWN_FOR):
        guild = bot.get_guild(row["guild_id"])
        if guild is not None and card(bot, guild, row).fingerprint() != row["look"]:
            await draw_again(bot, guild, row["suggestion_id"])


def listeners(bot: Any) -> list[kit.Card]:
    """The buttons that have to work after a restart: the ones on every idea, and the one for a new idea."""
    none = {"up": 0, "down": 0}
    return [
        invite(bot),
        *(
            kit.Card(kit.row(*_vote_buttons(bot, row["suggestion_id"], none)), timeout=None)
            for row in bot.database.published_suggestions_all()
        ),
    ]


class Ideas(posted.PostedPages):
    """The staff side: every idea with its votes, answering one, and where ideas go (for admins)."""

    def __init__(self, bot: Any, guild: Any, manages: bool = False) -> None:
        self.bot, self.guild, self.manages = bot, guild, manages
        self.sort, self.picked = "newest", ""
        super().__init__()

    def drawn(self, _name: str) -> kit.Card:
        return invite(self.bot)

    # ---------------------------------------------------------------- the list

    def _line(self, row: Any, votes: dict[str, int]) -> str:
        words = _title(row, 60).replace("[", "(").replace("]", ")")
        state = STATES.get(row["status"])
        mark = f"{state.emoji} " if state else ""
        return f"{mark}👍 {votes['up']} 👎 {votes['down']} [{kit.escape(words)}]({_link(self.guild, row)})"

    def home(self) -> kit.Card:
        rows = self.bot.database.guild_suggestions(self.guild.id, 200)
        votes = self.bot.database.suggestion_votes_many([row["suggestion_id"] for row in rows])

        def liked(row: Any) -> int:
            return votes[row["suggestion_id"]]["up"] - votes[row["suggestion_id"]]["down"]

        waiting = [row for row in rows if row["status"] not in STATES]
        shown = {
            "newest": waiting,
            "wanted": sorted(waiting, key=liked, reverse=True),
            "answered": [row for row in rows if row["status"] in STATES],
        }[self.sort]
        here, turning = self.paged(shown, SHOWN)

        async def look(interaction: Any, values: list[str]) -> None:
            self.picked = values[0]
            await self.show(interaction, self.look)

        nowhere = channel_of(self.bot, self.guild) is None
        return self.card(
            "## 💡 Suggestions",
            "⚠️ **Ideas have nowhere to go.** Pick a channel under **Settings**."
            if nowhere and self.manages
            else "⚠️ **Ideas have nowhere to go.** An admin can pick a channel with `/suggestion config`."
            if nowhere
            else None,
            f"**{kit.plural(len(waiting), 'idea')}** {'waits' if len(waiting) == 1 else 'wait'} for an answer."
            if rows
            else "Nobody has sent an idea yet. Players do that with `/suggestion send`.",
            [
                kit.divider(),
                "\n".join(self._line(row, votes[row["suggestion_id"]]) for row in here)
                or (
                    "Nothing is answered yet." if self.sort == "answered" else "Every idea has an answer. 🎉"
                ),
                kit.menu(
                    "Pick one to answer it",
                    [
                        (_title(row, 90), row["suggestion_id"], f"From {_plain_name(self.guild, row)}")
                        for row in here
                    ],
                    look,
                ),
                self.tabs("sort", newest="Newest", wanted="Most wanted", answered="Answered"),
                *turning,
            ]
            if rows
            else None,
            [kit.divider(), kit.row(kit.button("Settings", self.go(self.settings), emoji="⚙️"))]
            if self.manages
            else None,
            banner="ideas",
        )

    # ---------------------------------------------------------------- one idea

    def look(self) -> kit.Card:
        row = _there(self.bot, self.guild, self.picked)
        votes = self.bot.database.suggestion_votes(self.picked)
        name, state = _name(self.guild, row), STATES.get(row["status"])

        async def again(interaction: Any) -> str:
            await settle(self.bot, self.guild, interaction.user, self.picked, "open")
            return kit.done("Open again", "Everyone can vote on it.")

        async def down(interaction: Any) -> str:
            about = {"idea": _title(row, 200), "player": row["author_id"]}
            self.bot.database.audit(
                self.guild.id, None, interaction.user.id, "suggestion_removed", json.dumps(about)
            )
            await remove(self.bot, self.guild, row)
            return kit.done("Taken down")

        by = f" by <@{row['answered_by']}>" if state and row["answered_by"] else ""
        return self.card(
            f"## 💡 Idea from {name}",
            kit.escape(row["body"]),
            kit.divider(),
            _standing(votes),
            f"**Sent by:** <@{row['author_id']}>\n**Staff answer:** "
            + (f"{state.emoji} {state.name}{by}" if state else "none yet")
            + (f"\n{kit.quote(kit.escape(row['answer']))}" if state and row["answer"] else ""),
            kit.divider(),
            kit.row(
                *(
                    kit.button(
                        there.name,
                        self.ask(lambda key=key: self._words(key)),
                        style="blue" if key == "planned" else "grey",
                        emoji=there.emoji,
                        off=key == row["status"],
                    )
                    for key, there in STATES.items()
                ),
                kit.button("Open it again", self.do(again), emoji="🔄") if state else None,
            ),
            kit.row(
                self.back_button(),
                kit.link("Go to it", _link(self.guild, row)),
                kit.button(
                    "Take it down",
                    self.sure(
                        "Take this idea down?",
                        "It goes from the channel with all its votes. This can't be undone.",
                        "Take it down",
                        down,
                        self.home,
                    ),
                    style="red",
                ),
            ),
        )

    def _words(self, state: str) -> kit.Form:
        async def answered(interaction: Any, given: dict[str, Any]) -> str:
            told = await settle(self.bot, self.guild, interaction.user, self.picked, state, given["words"])
            name = _name(self.guild, _there(self.bot, self.guild, self.picked))
            more = {
                True: f"and {name} knows.",
                False: f"but {name} doesn't take private messages.",
                None: "",
            }[told]
            return kit.done(STATES[state].name, more)

        return kit.Form(
            f"Answer: {STATES[state].name}",
            self.do(answered),
            words=kit.field(
                "What you want to say",
                "Everyone reads this under the idea",
                long=True,
                most=500,
                needed=False,
                about="Optional. The player gets it in private too.",
            ),
        )

    # ---------------------------------------------------------------- where they go

    def settings(self) -> kit.Card:
        channel = channel_of(self.bot, self.guild)
        threads = bool(self.kept("ideas").settings.get("threads"))

        async def picked(_interaction: Any, channels: list[Any]) -> str:
            chosen = self.guild.get_channel(channels[0].id)
            await posted.put(self.bot.database, self.guild, "ideas", self.drawn("ideas"), chosen)
            self.bot.database.upsert_config(self.guild.id, suggestion_channel=chosen.id)
            return kit.done("Saved", "The card that asks for ideas is up there.")

        async def switch(_interaction: Any) -> str:
            if not threads and channel is not None:
                may = channel.permissions_for(self.guild.me)
                if not (may.create_public_threads and may.send_messages_in_threads):
                    raise Refused(
                        "I can't make threads there",
                        f"Give me **Create Public Threads** and **Send Messages in Threads** in <#{channel.id}>.",
                    )
            self.keep("ideas", threads=not threads)
            return kit.done("Off", "New ideas come without a thread.") if threads else kit.done("On")

        return self.card(
            "## ⚙️ Suggestions: settings",
            f"**Ideas go to:** <#{channel.id}>" if channel else "Ideas have nowhere to go yet.",
            kit.pick_channel(
                "Send them to another channel" if channel else "Pick a channel for ideas",
                self.do(picked),
                now=[channel.id] if channel else (),
            ),
            kit.divider(),
            kit.setting(
                "A thread under every idea",
                "Players can talk about an idea there, and the channel stays tidy.",
                kit.toggle(threads, self.do(switch)),
            ),
            kit.divider(),
            self.back(),
        )


def _plain_name(guild: Any, row: Any) -> str:
    """The name for a menu, where a star is a star."""
    return kit.unescape(_name(guild, row))
