"""SpinBack Manager: the Discord ticket bot for the SpinBack Rust Console server.

Where things live:
    bot.py       start-up, events and background loops; registers every command
    commands/    slash and ! commands, the /help catalog and the panels commands open
    tickets/     opening, working on and closing tickets
    ai/          the ticket AI: the assistant, its providers, budget, memory and learning
    staff/       on-duty shifts, the staff leaderboard, the staff hub, stats and the weekly report
    community/   the bounty and clan boards, giveaways, polls, suggestions, welcomes, wipes and rules
    ui/          the dashboard, persistent buttons and forms, and the embed builders
    brand/       names, colours and the logo
    core/        settings, the database, backups, the status endpoint and the RCE bot link
"""

__version__ = "2.0.0"
