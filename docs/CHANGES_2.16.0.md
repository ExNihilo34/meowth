# Meowth 2.16.0: what a fixed share in the S&P 500 would have changed

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.15.2.

## New

- **Performance > Long history > What would a fixed share in the S&P 500 have changed?** compares the plain rule with
  25%, 50% and 75% always in the S&P 500 (the setting `core_weight`, there since version 1) and with the S&P 500 alone,
  for the whole time and for the later half.

## What it shows

| Always in the S&P 500 | Growth a year since 2004 | Worst fall | Growth a year since June 2015 | Worst fall since June 2015 |
|---|---:|---:|---:|---:|
| 0%, the plain rule | 11.6% | -17.0% | 9.9% | -14.1% |
| 25% | 11.5% | -15.2% | 11.1% | -12.8% |
| 50% | 11.4% | -26.3% | 12.1% | -15.2% |
| 75% | 11.1% | -39.4% | 13.1% | -19.6% |
| only the S&P 500 | 10.7% | -50.8% | 14.0% | -23.9% |

- The rule bought smaller falls and, since 2015, paid for them with growth. A larger share moves the result towards the
  S&P 500, its falls included.

## Good to know

- This is a replay of the plain rule on ten index funds, not of your own list, and it does not promise anything.
- Meowth changes no setting. Whether to use the dial is your decision.
