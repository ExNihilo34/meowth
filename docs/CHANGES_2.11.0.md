# Meowth 2.11.0: what happened since you last looked

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.10.0.

## New

- **Overview > Since you last looked**: when you come back after four hours or more, a card says what your investments
  gained or lost since then, what money was added or taken out, and what Meowth bought and sold. It stays for the whole
  visit. Money you add is never counted as a gain.
- It counts as looking only while the window is in front. The last look is one small note in `data/window.json` on this
  PC (time, value of the account, what it earned); a damaged note simply means no card.
- Like everywhere else, a dividend counts as money added, because Meowth cannot tell it from a deposit.
