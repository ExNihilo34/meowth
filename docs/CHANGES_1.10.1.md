# Meowth 1.10.1 (2026-12-09, built by Claude in Claude Code)

Built on Meowth 1.10.0 (market news). New: the `!news` command, read-only.

- In #meowth: `!news` shows the top headlines for Meowth's funds, each with its level, why it ranks and a link,
  then the Fed / CPI / jobs dates coming up, in Pacific time. Same layout as Zapp's `!news`.
- In #break_room: `@Meowth !news` gives the same answer (only to Jacob; other agents never get commands).
  This needs the shared rules file `meowth/roundtable.py` revision 4 (sha256 830eec19...6e3fb), which
  makes "news" a command word.
- It only reads the news file the news thread already writes. It cannot change a setting, an order or the
  Event guard (a test checks the handler never reaches the guard). When there is no news yet, or reading fails,
  it says so in one line. Replies are cut at 1900 characters for Discord.

Nothing else changed: config.toml, limits and the strategy are as they were. Installer:
`Install_Meowth_v1.10.1.bat` (INVEST), back: `Rollback_Meowth_from_v1.10.1.bat` (BACK), in
`C:\AI Agent\_staging\news_commands_2026-12-09\`. New tests: `tests/unit/test_v1101_news_command.py`.
