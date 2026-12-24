# How the bot's messages look

Everything the bot says in Discord is a card: a blue edge, a banner, one heading, short lines, and buttons beside what they
change. It's the same look as the RCE bot's, whose `docs/LOOK.md` has the banners and icons.

![Some of the bot's cards as Discord shows them](images/cards.jpg)

## A card

`spinback/ui/kit.py` has the blocks: `Card`, `banner`, `section`, `setting`, `row`, `button`, `menu`, `Form` and so on.

- **One banner, or one heading.** `kit.banner("tickets", "## 🎫 Tickets")`: the second part is what people read when the
  picture can't be shown. When a card is about something with a name of its own, that name is the heading below it.
- **Facts are lines:** `**Opened:** 3`. More than three things of a kind are a list.
- **A setting is a row** with the button that changes it beside it.
- **What just happened stands on top:** `kit.done("Saved")` or `kit.problem("Not saved", "Why, and what to do")`.
- **What can't be taken back asks first.**
- **Every card ends the same:** a line across it, the moving SpinBack logo and ***Powered by SpinBack***. `Card` adds it.
- **Small print is rare.** `-# ` is for side notes, never for what somebody has to know.

## A private panel

`spinback/ui/panel.py` has `Panel`: every press changes the same message.

```python
class SlowPages(Panel):
    def home(self):
        return self.card("## ⏱️ Slowmode", ..., kit.row(kit.button("Off", self.do(self.off))))

    async def off(self, interaction) -> str:
        ...
        return kit.done("Slowmode is off")
```

- `go(page)` opens a page, `do(work, then)` does something and shows what came of it, `ask(form)` opens a form, `sure(…)`
  asks first, `opens(…)` goes to another panel and back.
- To refuse something, raise `kit.Refused("What's wrong", "What to do about it")`. Slow work makes Discord wait by itself.
- `guards` are asked at every press, so a panel that is still open stops when somebody loses the role.
- A command has no options. It opens a page: `await pages.show(interaction, pages.reports)`.

Cards that stay in a channel go through `spinback/ui/posting.py` and `spinback/community/posted.py`: one message that is
changed where it is, and moves when staff pick another channel.

## Words

Short sentences, plain words, sentence case. Say what happened and what to do next. No long dashes, no dots between words,
no curly quotes, one emoji in a heading at most. `tests/test_look.py` checks what a computer can check.

## Icons

Write ordinary emoji. When a card is sent, the bot's own icons take their place (`spinback/brand/icons.py`). They are
drawn in the RCE bot's project from [Phosphor Icons](https://phosphoricons.com) (MIT); a new one goes into
`spinback/brand/icons/` with a line in `ICONS`, and the bot uploads it at the next start. No permission is needed.
