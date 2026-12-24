"""SpinBack Manager: the Discord ticket bot for the SpinBack Rust Console server.

Where things live:
    bot.py       start-up and events; loads every command
    client.py    the bot itself: settings, start-up and the background loops
    commands/    slash and ! commands, each opens a page
    tickets/     opening, working on and closing tickets
    ai/          the AI helper: the assistant, its providers, budget, memory and learning
    staff/       the dashboard, the staff hub, duty, moderation, reports, numbers and posts
    community/   the hub, giveaways, ideas, bounties, clan offers, links, welcome card, verification and rules
    ui/          the blocks cards are made of, private panels, and cards that stay up
    brand/       names, colours, icons, banners and the logo
    core/        settings, the database, backups, the status page and the link with the RCE bot
"""

__version__ = "2.0.0"
