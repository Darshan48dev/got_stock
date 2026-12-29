# MarketDesk v2.1: broker-free research, dated training and historical replay

This is a local extension of the original Angel One Two Pattern Trading System. All 16 original files, including the models, parameters, features, predictions, paper execution engine and fees, are byte-for-byte unchanged (see CORE_INTEGRITY.json). A separate date-limited trainer, historical daily-price adapter and replay view have been added. No real orders are supported.

## 1. Start on macOS

1. Extract the MarketDesk v2.1 ZIP. If you already use an older version, back up your entire old project first. Copy the new dashboard folder, tests, this documentation, Launch_Dashboard.command and .gitignore into your existing angel_trading_system folder if you want to preserve existing runtime/ and dashboard_data/. They are not included in this ZIP.
2. Install Python 3.12 from https://www.python.org/downloads/ if needed.
3. Double-click Launch_Dashboard.command. First launch creates a virtual environment and installs the original pinned requirements. It opens http://127.0.0.1:8765; keep the launcher open. If macOS blocks the command, use Terminal in the project folder:

   ```bash
   bash Launch_Dashboard.command
   ```

   Or run manually:

   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python -m dashboard.server
   ```

   To change ports: `python -m dashboard.server --port 8766`. No new frontend package, Node.js, Streamlit or Flask is needed. The server binds to localhost only; never expose the dashboard or credentials to the Internet.

## Saved data and updating without losing it

Go to **Saved market data → Download / verify data**. This saves actual historical histories and shows file count, storage size, ready/partial status, last completed session, and the actual folder path. The background job does not train or place orders. A completed cache is checked and reused rather than downloaded again if it covers your requested date. If there are newer regular NSE sessions, a new full snapshot may be needed (do not splice mismatched adjusted OHLC data); no older cache is automatically erased.

Files are local to your Mac:
- `dashboard_data/history_full/YYYY-MM-DD/*.json`: full 517 instrument daily histories; `_verified.json` is the SHA-256 manifest.
- `dashboard_data/dated_models/`: saved date-specific models and metadata.
- `dashboard_data/research_signal.json`, `replay_result.json`: most recent research results.
- `runtime/history/`: the original rolling history only for live paper preparation.

To upgrade, **stop the old dashboard**, then copy the new ZIP's `dashboard/` folder and `Launch_Dashboard.command` into the old project folder (replace the dashboard source, not the whole project). Keep `dashboard_data/`, `runtime/`, and `.venv/` intact. The sidebar should say NSE · V2.1. If the old server is still occupying port 8765, close it, or run `bash Launch_Dashboard.command --port 8766`.

If a background action fails, the top banner shows the failure and links to System status logs. Partial data stays on disk; retry the same date rather than deleting the project. For the first run, provider access and network speed may vary.

## 2. Research without Angel One

- **Run prediction:** use the original included model to rank candidates for the latest completed session. No login is needed. Research prediction always uses the full saved history cache. An optional historical date and a model from the dated-training list allow separate research rankings. The model cannot be trained after the historical prediction date. Results show the actual historical close, stock/ETF ranking, market regime and coverage. This is not an unconditional BUY recommendation.
- **Model management:** choose a cutoff in the dialog and press Download & train. No ZIP is required. Both original estimators are fitted in a background subprocess; the interface stays usable.
- **Historical testing:** choose a past trading session, a follow-through end date and virtual capital. Review simulated buys/sells on that session, subsequent exits of those buys, open positions, full timeline and net P&L; no Angel One credentials. Choose a portfolio in the top bar; accounts remain independent. The historical account never alters the original live paper ledger.
- **Angel One is optional.** It is required only for the unchanged live bid/ask quote check and live paper bot. Offline/no-login research uses actual completed daily NSE price data, not real-time quotes or live order book. It cannot place real securities orders or drive the original live paper bot without its required live feed. Internet is needed on the first historical download; complete verified caches can be reused later. No dummy financial data is served.

## 3. Download and train through X

Data source: the original Yahoo Finance daily chart endpoint for the fixed 489 NSE stocks, 27 ETFs and Nifty 50. The background task downloads 517 historical JSON series, validates complete files, writes hashes and caches them locally under dashboard_data/history_full/. Retries can reuse partial successful downloads. An optional imported verified Reconstructed_Model_Training_Snapshot.zip reproduces the original frozen model; only use it if you want exact original-data reproduction or a cached historical fallback. It is not required for new training and is not bundled here. If Yahoo is unavailable/rate-limited, follow the task log and retry; no missing values are made up. A first full download may take several minutes.

Select a calendar cutoff X. Weekends/holidays use the last completed observed session at or before X. Same-day candles are allowed after 18:00 IST; if not yet complete, the preceding session is used. Future dates are rejected. The chosen cutoff, actual training cutoff and latest realized label date are shown. The training lower bound and feature warm-up are unchanged; very early cutoffs with insufficient matured labels are rejected.

The original target is the next-session open to the open 10 trading sessions later. A training example is eligible only if both outcome prices have occurred by the selected cutoff. No future rows enter the fit. A full vendor download can include data beyond X so later-listed instruments can be represented in the original fixed universe, but every feature and target is sliced through X. Retrospective Yahoo adjustments and the fixed current universe are not an archival point-in-time universe; survivorship/revision effects remain.

Each model is saved separately to dashboard_data/dated_models/YYYY-MM-DD.joblib plus SHA/provenance JSON. The original models.joblib remains unchanged. Use **Run prediction** and choose that dated model to obtain a ranking with it. The original live paper bot always uses the supplied frozen model; date-specific research results are separate from runtime/signals. Accuracy/predicted absolute price/confidence remain N/A because the core outputs ranks and does not provide these metrics.

## 4. Test a historical date

Verified example: select 2026-11-02, choose 2026-11-30 as follow-through, and enter virtual capital. Our real-data integration test used ₹1,000,000 per independent portfolio. The tester:
- starts a fresh historical simulation at that month's first regular session, preserving monthly review and profit-lock timing;
- trains both original estimators using only data through the preceding completed session and fixes the model for the replay;
- generates daily rankings from the immediately preceding completed session using the same existing ranking and eligibility rules;
- calls the unchanged engine.step for opening and closing execution proxies, applies the same 10-session review, separate sleeve monthly lock, 0.2% fee each leg, 25% gap guard and original exit rules;
- shows every simulated action on your selected day and follows selected-day BUY entries until they SELL or the test ends. A non-review day may have zero BUY/SELL actions. A position not sold by the test end remains Open with no invented exit. The complete timeline provides the earlier monthly context and future historical exits;
- writes an isolated dashboard_data/replay_result.json, with no change to live paper state. Download CSV from each table.

The test uses historical raw daily OPEN and CLOSE as execution proxies, not historical order-book quotes. No historical bid/ask spread/depth exists in the daily source, so it assumes no spread and sufficient depth. Intraday trigger paths and exact transaction times are unavailable; the close proxy represents the actual engine's 15:05–15:15 month-end window but official daily close can occur later. Do not interpret proxy prices as real fills. If data coverage is insufficient, the replay reports skipped sessions rather than inventing values. No future sell date can be promised; this is retrospective testing using data that already exists. Neither strategy guarantees 3% every month, and model performance can vary materially.

## 5. Original live paper system (optional)

For the original live paper bot, go to System status → Prepare live paper signal (original model and original rolling data), then during the scheduled 09:15–15:15 IST window click System status → Start paper trading. Enter virtual capital and your own current SmartAPI key/public IP plus a current JWT OR client code/PIN/current 6-digit TOTP. Enter only into your local dashboard, never into a chat. Credential strings remain in the child process and are not stored. Check your broker's app/IP requirements. The original client is read-only and has no actual order-placement endpoint. The engine starts a new paper account on the first full month, and the original saved capital must match on restart. The market status is a bundled calendar estimate, not exchange-confirmed. Stop task interrupts normally. Do not run dashboard and CLI writers at the same time. See the original README.md for unchanged strategy and quote rules.

## 6. Folder structure

```
angel_trading_system/
  README.md, Trading_System.ipynb, requirements.txt    # original
  trade.py, engine.py, signals.py, angel_feed.py         # original
  universe.py, models.joblib, sessions.csv               # original
  training_manifest.json, demo_signals.json              # original
  Latest_Verified_Scan_2026-12-24.*                       # original
  test_system.py, test_results.txt                       # original
  CORE_INTEGRITY.json                                  # original hashes
  Launch_Dashboard.command, DASHBOARD_README.md
  DASHBOARD_TEST_RESULTS.txt, test_dashboard.py
  test_dashboard_v2.py, test_history.py, test_replay.py, test_storage.py
  dashboard/
    __init__.py, server.py, data.py, jobs.py, worker.py
    history.py                                          # Yahoo download and cutoff training
    storage.py                                          # persisted data inventory
    replay.py                                           # historical simulation adapter
    static/index.html, styles.css, app.js
  runtime/                                               # generated by original live paper system
  dashboard_data/                                        # generated research data, not committed
    history_full/
    dated_models/
    training_status.json, research_signal.json, replay_result.json
    training_input/                                      # optional imported snapshot
```

## 7. Verify and troubleshoot

```bash
python -m unittest -v test_system test_dashboard test_dashboard_v2 test_history test_replay test_storage
```

See DASHBOARD_TEST_RESULTS.txt for actual verification and limits; training and prediction may take minutes, as may the first data download. System status shows background logs and errors; no account data is displayed as real trading activity unless original live paper execution actually recorded it. The old notebook and CLI remain compatible.
