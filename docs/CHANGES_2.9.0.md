# Meowth 2.9.0: one page to show Claude when something is wrong

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.8.0.

## New

- **More > Report for Claude** puts on one page: the versions, the mode, the switches, the heartbeat, the Robinhood
  check and sign-in, what the window asks of you, the latest warnings and errors (each once, with how often it came)
  and the end of the last installation. It also works while Meowth is off.
- You see the page first. **Copy** puts it on the clipboard, and nothing is sent anywhere.
- Keys, sign-in codes, e-mail addresses, account numbers, amounts of money and your Windows user name are taken out.
  The page never opens `.env`, `config.toml`, the sign-in file, the access key or the books. Symbols of funds can
  appear in it, because errors often name them, so read it before you paste it.
