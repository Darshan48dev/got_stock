# Angel One · two-pattern NSE paper-trading system
**Version 1 / 27 December 2026.** Python 3.12, macOS/Linux. This is a local research and order-review tool, not a money-management service. It has **no actual order-placement API**. Every generated order and balance is virtual. You personally review and submit any real securities trades through Angel One. Never copy a paper position or quantity as though it were your actual broker holding.

## Quick start on your Mac
1. Unzip this folder; open Terminal in the extracted `angel_trading_system` folder.
2. Use Python 3.12. Create an isolated environment:
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python trade.py demo
   python -m unittest -v test_system
   ```
   The demo needs no brokerage account or network, uses a historical 30-Nov-2026 ranking and **synthetic** quotes to exercise the engine. Its artificial +5% price change is only a unit test, not an investment result.
3. In [Angel One SmartAPI](https://smartapi.angelone.in/), create an app/API key, enable TOTP through Angel One, and follow SmartAPI account and IP requirements. [Angel One's setup instructions](https://www.angelone.in/knowledge-center/smartapi/how-to-generate-smartapi-key-and-install-python-on-your-machine). Do not share your API key, PIN, JWT, OTP or TOTP secret in chat or code. The program requests the key, PIN and current six-digit code locally with hidden input. It requests client code and public IP locally; if you already use a supported authentication flow, you may instead provide the current JWT and API key through your local environment (`ANGEL_JWT`, `ANGEL_API_KEY`, `ANGEL_PUBLIC_IP`). The script never saves credentials.
4. Check only live/last trade prices:
   ```bash
   python trade.py quotes RELIANCE SBIN NIFTYBEES
   ```
   Outside the regular session, quotes are labelled closed/stale. The first instrument-master request is large and can take time. Your local system clock must be correct.
5. Prepare today/tomorrow's ranking from the last completed session (after 18:00 IST for same-day data):
   ```bash
   python trade.py prepare
   ```
   All 489 research stocks, Nifty50, and 27 ETFs download **adjusted daily** histories from the original Yahoo Finance source. Allow several minutes; a failed download or stale benchmark halts preparation rather than using stale rankings. Angel One supplies the separate live executable-price proxy, not Yahoo.
6. Start each trading day before 09:15 IST:
   ```bash
   python trade.py run --capital 1000000
   ```
   This creates two *independent* ₹10 lakh **virtual** accounts for comparison; adjust the number if desired. Existing saved capital must match on restarts. The run automatically prepares missing prior-close ranking, fetches Angel One FULL quotes during 09:15–15:15 IST, and checks every 15 seconds (configurable via `--poll`, minimum 5). Ctrl+C stops. Keep the Mac awake and network connected. Restart each regular trading day as session credentials expire at midnight. Do not attempt to catch up missed opening fills at a later price. A fresh paper account starts on the first regular session of a new calendar month, so the next expected start is 1 Jan 2027. You can check quotes or rankings beforehand.
7. Read status in another Terminal window:
   ```bash
   source .venv/bin/activate
   python trade.py status
   ```
   `runtime/paper_state.json` persists cash, holdings, paper trade history, exit count and monthly lock. `runtime/paper_trade_log.csv` is the comprehensive ledger; `runtime/orders_for_review.csv` is **only the latest tick** (can be empty), with paper ID, symbol, side, quantity, simulated price, fee, timestamp and reason. `runtime/monthly_results.csv` is updated when a new month starts after all prior positions are closed. These files are not broker import files. You can review in Excel or pandas. `Trading_System.ipynb` is a notebook interface for demo/status/ranking.
   
## Rules used
| | Strategy 1 | Strategy 2 |
|---|---|---|
| Capital allocation | 100% stock sleeve | 90% stock + 10% ETF |
| Stock ranking | Past Nifty50 close vs SMA200 chooses industry-relative regressor or top-quartile classifier | Same |
| Stock eligibility | Positive 63-session return, previous 20-session median traded value ≥ ₹10 crore | Same |
| Stock selection | Ten slots, keep existing in highest 15, refill next eligible | Same within 90% sleeve |
| ETF sleeve | None | Rank 3-session return, close above SMA50, ₹1 crore median turnover, one position |
| Review schedule | First, 11th, 21st regular trading sessions (every ten sessions) | Same |
| Monthly lock | Previous-close marked sleeve equity ≥ start × 1.03 and closed exits + open positions ≥ 10 | Applied independently to each sleeve; not a combined 3% lock |
| Month-end | Exit in 15:05–15:15 continuous-session window | Same; reset 90/10 weights after prior month closed |

### Changes required for live paper execution
- A historical ideal opening price is not a live fill. Paper buys use current best displayed ask and paper sells use best displayed bid, only during the first 15-minute review window. Profit-lock liquidations retry during the regular session; month-end exits are attempted before 15:15. The conservative 15:15 cutoff avoids uncertain closing auction timing. If the calendar or timings change, update them first. The monthly-lock equity observation is from the prior complete raw close, not an intraday quote.
- Whole shares only; ₹100,000 might be inadequate for 10 positions in expensive shares. No leverage, no shorts, no actual order routing. The simulated fill uses displayed top-level size; it is not a confirmation that a broker would fill a real order. A 0.2% fee is charged per leg, plus bid/ask spread. Actual taxes, DP charges, charges per order, slippage, liquidity, settlement and partial fills may differ. The book uses simulated same-session sale proceeds. Do not assume they are immediately usable at your broker.
- Each quote needs recent exchange feed and actual trade timestamps (≤90 seconds), positive bid/ask and displayed depth, spread ≤2%, and a price within 25% of prior raw close. Exact NSE cash symbol mapping is required. Missing/stale/bad quotes suppress trades. A large price jump might be a corporate action: check the symbol, adjustment and holding entitlements yourself. The paper engine does not reconcile splits, mergers, dividend entitlements, actual holdings or margin automatically.
- The research model uses an extreme 99% stop/trail and +1000% target, effectively **no meaningful stop-loss**. The paper execution keeps those thresholds but stale/large-gap safeguards can prevent exits. Use this for research, not as a recommended risk-managed investment. A +3% profit lock is not a guarantee; gaps, spreads, data outages and losses can prevent it.
- It may miss whole trades when a symbol is not mapped, does not have sufficient depth, bids are stale, or capital is too small. When you miss a review opening window, no mid-day entry is manufactured. If a prior-month position could not be exited, the system attempts liquidation rather than starting fresh; it may miss a full month. Manual investigation is needed if unresolved positions persist.
- `sessions.csv` contains regular NSE cash trading dates Dec 2026–Dec 2027 from the published general holiday lists, excluding special sessions (including Muhurat Oct 29, 2027). Verify current exchange notices; additional special closures/sessions are not automatically updated. The paper engine refuses to run after the covered date range. Sources: [NSE 2026 cash holidays](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf), [NSE 2027 cash holidays](https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf).
- This is an experimental implementation, not a broker-certified trading application. Current SmartAPI market-data response shape is implemented from [SmartAPI documentation](https://smartapi.angelone.in/docs/MarketData); authenticated live integration still needs testing with your local account when NSE opens. [SEBI retail algo circular](https://www.sebi.gov.in/legal/circulars/feb-2025/safer-participation-of-retail-investors-in-algorithmic-trading_91614.html) for context.

## Model reproducibility
The supplied `models.joblib` contains the two pre-2025 ML rankers trained on the **fresh reconstructed** cache used in the delivered notebooks: not the lost original team's old audit data. Use only the supplied trusted model, with pinned requirements (joblib files can execute code when loaded). The original cached audit had 18/23 and 16/23 months reaching +3%; the independently rebuilt notebooks on new data reached 13/23 for each, worst months -18.57% and -16.96%. Neither met the requirement of +3% and 10 trades in every month. Live results will differ.
- `signals.py`: original daily feature and model-training logic, plus latest-session ranking. `universe.py`: fixed research universe and sector map. `engine.py`: state machine, cash accounting and both paper execution strategies. `angel_feed.py`: read-only Angel One market data. `trade.py`: CLI. `test_system.py`: deterministic tests. `training_manifest.json`: exact input/output checksums.
- Optional companion `Reconstructed_Model_Training_Snapshot.zip`: frozen 517 historical JSON files from the reconstructed notebooks, hashes included. Unzip into a separate directory. To train another model file:
  ```bash
  python -c "from signals import train; train('/path/to/extracted/history','retrained.joblib')"
  ```
  Compare before replacing any model. Original model selection used historical test outcomes, current-universe survivorship bias, estimated transaction costs and idealized historical fills. Do not treat its prior results as prospectively validated income.

## Verified latest-data scan
Fetched all 517 daily files (489 stocks, 27 ETFs, Nifty50) and ranked the completed **24 December 2026** session on 27 December IST. `Latest_Verified_Scan_2026-12-24.csv` contains the top stock/ETF ranks with prior close prices and `Latest_Verified_Scan_2026-12-24.json` includes the full signal and daily input hashes. These are dated research rankings, not current live prices or buy orders. The NSE is closed on the weekend; no authenticated live price test or actual trades have been performed. All eight offline unit tests and the synthetic demo passed; see `test_results.txt`.
