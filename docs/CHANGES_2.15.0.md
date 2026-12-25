# Meowth 2.15.0: what a fall would cost

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.14.0.

## New

- **Holdings > What a fall would cost**: the loss and what the account would then be worth if everything held fell 10%,
  20%, or as far as the S&P 500 fell from 2007 to 2009 (51%), and if only the largest holding lost half. It is plain
  arithmetic on what is held now, not a forecast. Click a holding to see its trades in the same place.

## Better

- With larger text the window can no longer be made so small that the menu and the pages are cut off.
- Holdings scrolls when the window is low, instead of squeezing the table.

## Good to know

- Meowth has no automatic loss stop: it does not sell because prices fall. The monthly rule decides at the next
  rebalance. You can sell or halt yourself at any time.
