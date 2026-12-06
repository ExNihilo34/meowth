# Meowth strategy research (2026-11-09)

Prepared in a Claude chat for the owner before any strategy code was written. Not financial advice.

## Question
Which rules-based strategy should a small, long-only, no-borrowing stock account run, and how did the candidates
do on real prices over the past four years?

## What the published evidence says
- Most people who trade actively lose. Studies that follow individual day traders find 80% to 97% of them losing
  after costs (Barber, Lee, Liu and Odean on Taiwan 1992-2006; Chague, De-Losso and Giovannetti on Brazil).
- Professionals rarely beat the index either. S&P's SPIVA scorecard: 79% of active US large-cap funds trailed the
  S&P 500 in 2025, and about 90% trail it over 15 years.
- Published edges shrink. McLean and Pontiff (Journal of Finance, 2016) studied 97 published predictors: returns
  were 26% lower out of sample and 58% lower after publication.
- The best-documented simple rules are momentum and trend following. Hurst, Ooi and Pedersen ("A Century of
  Evidence on Trend-Following Investing") find trends in markets for over a century, with drawdowns of up to 25%
  when markets reverse sharply; Faber's "A Quantitative Approach to Tactical Asset Allocation" holds an asset only
  while it is above its 10-month average and reports stock-like returns with shallower losses.
- Implication: prefer a few diversified index funds, few trades, rules taken from the literature without tuning,
  and judge everything against simply holding an index fund.

## Test method
- Data: daily prices adjusted for splits and dividends, January 2003 to November 2026, 24 large funds (Yahoo Finance
  via yfinance, downloaded 2026-11-09).
- Rules were taken from the published sources and not tuned. Signals at a month-end close, trades filled at the
  NEXT day's close, 5 basis points cost per dollar traded. Cash earns the return of SHY (1-3 year Treasuries).
- The past four years (2022-11-01 to 2026-10-31) were kept as the test window and were not used to choose anything.
  The choice was made on 2005-2022 only.

## Results
| Strategy | 2005-2022: per year / worst drop / Sharpe | Last 4 years: per year / worst drop / Sharpe | Trades |
|---|---|---|---|
| Buy and hold S&P 500 (SPY) | 8.8% / -55.2% / 0.45 | 19.9% / -18.8% / 1.02 | none |
| 60/40 stocks and bonds | 6.9% / -34.7% / 0.49 | 13.6% / -11.3% / 0.96 | none |
| Trend filter: SPY above 10-month average, else cash | 7.7% / -21.0% / 0.53 | 10.2% / -11.4% / 0.56 | 2.3x a year |
| Faber 5-asset trend | 5.1% / -14.9% / 0.45 | 6.9% / -6.4% / 0.46 | 2.1x |
| Dual momentum (Antonacci) | 5.7% / -33.8% / 0.33 | 15.5% / -18.8% / 0.79 | 3.0x |
| Sector rotation, top 3 of 9 by 12-month return | 7.4% / -24.7% / 0.46 | 12.5% / -12.8% / 0.69 | 4.1x |
| **Momentum + trend, top 3 of 10 funds (chosen)** | **9.8% / -25.4% / 0.61** | **14.3% / -13.2% / 0.76** | 3.0x |
| Short-term dip buying (Connors RSI-2), daily | 3.6% / -14.2% / 0.35 | 7.1% / -5.2% / 0.56 | 10.8x |

Sharpe = return above cash per unit of risk; higher is better. Cash itself returned 3.8% a year in the test window.

Calendar years inside the test window (chosen strategy vs SPY): 2023 +10.3% vs +26.2%; 2024 +15.8% vs +24.9%;
2025 +24.2% vs +17.7%; 2026 to Nov 9 +4.7% vs +11.2%.

## Reading the results
1. Over the last four years nothing beat holding the S&P 500. It was a strong bull market with one shallow dip.
2. Chosen on 2005-2022 data alone, "momentum + trend" had the best return for its risk and halved the worst loss
   (-25% against -55%, which was 2008-2009). In the untouched four-year test it stayed profitable with a smaller
   worst drop than the index, and trailed the index by about 5.6 points a year.
3. Four years cannot separate skill from luck for any of these. The differences between the active strategies in
   the test window are not statistically meaningful.
4. Honest expectation: this strategy is a smoother ride with protection in long declines, at the price of lagging
   in strong, uninterrupted bull markets. It is not expected to beat the index every year, or at all in some.

## The rule Meowth runs (v1.0.0)
Once a month, for SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC, VNQ: score = average of the 1, 3, 6 and 12-month
returns; take the top 3; each gets one third of the pot if its price is above its 10-month average, otherwise
that third stays in cash. Benchmark shown on the dashboard: the same deposits held in SPY.

## Sources
- Barber, Lee, Liu, Odean, day-trading studies: https://faculty.haas.berkeley.edu/odean/papers/day%20traders/Day%20Trading%20Skill%20110523.pdf
- Chague, De-Losso, Giovannetti, "Day Trading for a Living?": https://www.scribd.com/document/428540384/SSRN-id3423101
- SPIVA U.S. Scorecard: https://spglobal.com/spdji/en/spiva/article/spiva-us
- McLean and Pontiff (2016): https://doi.org/10.1111/jofi.12365
- Hurst, Ooi, Pedersen, "A Century of Evidence on Trend-Following Investing": https://oxfordstrat.com/coasdfASD32/uploads/2016/03/A-Century-of-Evidence-on-Trend-Following-Investing.pdf
- Faber, tactical asset allocation (summary): https://www.etf.com/sections/index-investor-corner/swedroe-why-financial-trends-persist
- Reproduction: research/backtest.py and research/backtest_results.json in the planning zip.

## Addendum (2026-11-09, late): the "index core" check
Asked to look at the plan the way a long-term value investor would, the first question is whether the rule beats
simply holding the index. Same data, same method:

- Across all 228 rolling 5-year windows from 2005 to October 2026, the chosen rule beat SPY in 31% of them.
- Its advantage is concentrated in long declines: 2008 was +9.6% for the rule against -36.8% for SPY; 2022 was
  -7.5% against -18.2%. Its worst calendar year was 2015 (-13.6%).
- Blending a permanent SPY holding ("index core") with the rule (daily-rebalanced approximation):

| Index core | 2005-2022: per year / worst drop / Sharpe | Last 4 years: per year / worst drop / Sharpe |
|---|---|---|
| 0% (rule only) | 9.8% / -25.4% / 0.61 | 14.3% / -13.2% / 0.77 |
| 25% | 9.9% / -21.2% / 0.64 | 15.9% / -14.6% / 0.89 |
| 50% | 9.8% / -30.2% / 0.60 | 17.3% / -16.0% / 0.98 |
| 75% | 9.4% / -42.5% / 0.52 | 18.7% / -17.4% / 1.02 |
| 100% (hold SPY) | 8.8% / -55.2% / 0.44 | 19.9% / -18.8% / 1.02 |

Reading: on the selection period the blend does not improve on the rule alone; what a core buys is a smaller gap
to the index in ordinary bull markets, paid for with a deeper loss in a 2008-type decline. That is a preference
about risk, not a finding, so it is a setting (`core_weight`, requirement R30) that ships at 0.0 and that only
the owner changes. Monthly correlation between the rule and SPY: 0.48.
