# Meowth 2.6.0: every page readable at every size

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.5.0.

## Fixed

- **News**: the right-hand column was cut off in the smallest window and with 150% text.
- **Activity**: the time of entries from earlier days was cut off ("Wed Dec 23, 11...").
- **Very wide screens** (3440 x 1440): on every page but Overview the figures stood up to 2,000 pixels away from the name
  they belong to. A page now stops at 1,700 pixels, times the text size you chose. Overview keeps its own wide layout.
- The install file said "Meowth Meowth_v1.11.0"; it now says "Meowth 1.11.0".

## For the next builder

- One new test opens every page at four window sizes and fails when anything is wider than the space it has.
