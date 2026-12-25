# Meowth 2.8.0: a file that is busy is not an empty file

**The rule Meowth trades by did not change.** The list, every limit and `config.toml` are as in 2.7.0.

Windows sometimes refuses to open a file for a few milliseconds, while it is being replaced or checked by a virus
scanner. In several places Meowth took such a refusal for "the file is empty".

## Fixed

- **The saved Robinhood sign-in.** When a new sign-in was saved at such a moment, the app registration stored next to
  it could be erased, and Meowth would have had to ask you to sign in again. Both are now always kept.
- **Holdings taken in from outside the list.** One refused read could erase the record of the others.
- **Small status files.** Saved prices, the posted-message list and the window's connection details are read again
  before they count as missing, so the window no longer says "not running" because of one refused read.

These faults are older than 2.0.0. None was seen to happen on the real account; they were found by reading the code
after a stress test showed that Windows refuses about 4 in 100 first reads of a new file under heavy load.
