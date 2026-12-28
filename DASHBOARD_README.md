# MarketDesk — modern desktop, tablet and mobile dashboard
**Local-only extension of Angel One Two Pattern Trading System.** The original 16 files, including all model, feature, algorithm, fee, trade, calendar and broker functions, are byte-for-byte identical to the previous ZIP. The default active model remains the supplied, frozen `models.joblib`. Paper execution only; no actual broker order endpoint or real account holdings are added.

## Start (macOS)
1. Download the new ZIP and extract it. If you have an existing working installation, **back it up**. Add the new `dashboard/`, `Launch_Dashboard.command`, `DASHBOARD_README.md`, and `test_dashboard.py` files to your existing `angel_trading_system/` folder; this preserves your existing `runtime/` data and CLI. Or use the included complete fresh project if you have not started it yet.
2. Install Python 3.12 if needed from [python.org](https://www.python.org/downloads/).
3. Double-click **Launch_Dashboard.command**. On first launch it sets up the original Python packages if needed and opens a browser at **http://127.0.0.1:8765**. Keep the launcher window open. If macOS prevents opening a downloaded shell script, open Terminal **once** in the folder and run `bash Launch_Dashboard.command`.
4. After setup, all workflow buttons and data are accessible in the browser; no source-code or terminal interaction is needed for day-to-day monitoring.
5. For Linux or manual launch:
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python -m dashboard.server
   ```
   Choose an unused port with `python -m dashboard.server --port 8766` if necessary. No Flask, Streamlit, npm, CDN or extra dashboard package is required. The standard-library HTTP server binds only to localhost; it is not intended for external hosting.

## Use the dashboard
- **Overview:** switch between Stock-only and 90% Stocks / 10% ETF via the dropdown. Never pool the two virtual accounts. Each shows existing cash, net liquidation value, invested open-position basis, total P&L, open positions and actual BUY/SELL transaction counts. A blank account is N/A, not a ₹0 or fictional balance.
- **Stock signals:** click **Run prediction** to call the original `trade.py prepare` command (optional completed historical date). The original daily downloader and frozen `signals()` perform the work; it may take several minutes. The supplied dated December 24 scan is displayed before the first runtime prediction. The model outputs rankings, not independent BUY/SELL/HOLD recommendations. Actual latest paper transactions are clearly labeled BUY/SELL; candidates without an emitted action are shown as ranked / N/A. No fabricated absolute predicted prices, confidence, expected profits or explicit HOLD counts. Company names and incremental model-accuracy scores are not exported. Signal as-of date and runtime file generation time are distinct.
- **Holdings:** paper open and closed positions, existing transaction amounts, purchase time, share counts, engine marks and actual latest valid quote if available. Net liquidation values reuse the original fee model. The target and stop thresholds for open holdings are displayed from the unchanged extreme rule (entry × 11 and max(entry × 0.01, peak × 0.01)); these are effectively not a meaningful protective stop. The core does not export target/stop decision flags, so those status fields are N/A. A latest actual paper action is only shown when recorded; otherwise recommendation N/A.
- **Trade history:** search, filter side and date range, sort columns and paginate. Export filtered rows to CSV. Full BUY/SELL ledger, matched completed positions, realized P&L, win/loss counts and win rate from actually closed positions only.
- **Analytics:** equity and daily differences collected **from actual observed state** while the dashboard is running, not manufactured from historical data. Adjacent regular-session observations only for daily P&L. Monthly returns use original completed-month records with exit counts derived from actual timestamped SELL records. Pass is net return ≥3% AND ≥10 exits, separate per portfolio, valid month-end only. Missing or incomplete months are not passes. Allocation values are net marks and cash. Candlesticks use existing cached raw Yahoo OHLC, with actual paper-history buy/sell markers. No candles until the relevant history is available. The model-performance chart parses the documented historical target-month counts from the unchanged README; these are not model accuracy.
- **Model management:** download the separate original **Reconstructed_Model_Training_Snapshot.zip** from the previous Library delivery (about 33 MB, not bundled twice). Choose it in the browser, click **Import training data**, then **Train model**. The browser verifies all 517 archive hashes against the original manifest. Training uses the unchanged original `signals.train()` in a subprocess so navigation and status refresh stay responsive. The function does not expose numeric fit progress, so the UI displays a running phase, time and log; the downloader supplies its own 50-file milestones. The retrained file is saved at `dashboard_data/retrained.joblib` for comparison; the original active artifact and checksum are deliberately never replaced. With the exact snapshot and pinned dependencies the verification run produced a byte-identical model. Last dashboard training time appears only after a real completed run.
- **System status:** use **Check Angel One** to test a small read-only quote sample. Fill local SmartAPI key/public IP plus a current JWT OR client code/PIN/current 6-digit TOTP. Optional local IP fallback only if host name resolution fails. Follow broker registration and static-IP requirements; do not purchase anything before verifying your app settings. These values remain in the local browser and child process, not persisted. A quote returned outside the active window or older than original freshness requirements is not displayed as a fresh price. The original adapter is IPv4-only; if you encounter an IPv6-only connection, contact your broker or ask for a separate approved compatibility update rather than editing the original trading code.
- **Start paper trading:** run a prediction for the immediately preceding completed session first. During the core 09:15–15:15 IST scheduled window, click Start paper trading, choose the original saved virtual capital (or a new positive amount for a new account), then enter fresh local credentials. A confirmation dialog appears before starting. The unchanged CLI runs in a background child process, updates `runtime/`, and the dashboard refreshes every five seconds. Press Stop task to interrupt normally. Market status reflects the bundled schedule / conservative core window, not live exchange status. When stopped, quotes do not continue streaming; read-only check is available. No real purchases or sales can be placed.

## Architecture and safety
```
angel_trading_system/
  README.md, Trading_System.ipynb, requirements.txt   # original
  trade.py, engine.py, signals.py, angel_feed.py      # original core
  universe.py, models.joblib, sessions.csv            # original
  training_manifest.json, demo_signals.json           # original
  Latest_Verified_Scan_2026-12-24.*                    # original
  test_system.py, test_results.txt                    # original
  Launch_Dashboard.command                            # new launcher
  DASHBOARD_README.md, test_dashboard.py              # new documentation/tests
  dashboard/
    __init__.py
    server.py                                         # localhost HTTP / CSRF protection
    jobs.py                                           # background tasks and input verification
    worker.py                                         # calls core CLI/model, read-only quote telemetry
    data.py                                           # display-only derived views of original outputs
    static/index.html, styles.css, app.js              # responsive dashboard
  runtime/                                            # original core output, created at run time
  dashboard_data/                                     # separate UI metadata, observed equity and retrained copy
```
- No original source, model parameters, indicators, forecasts, transaction rules, data source, fee, cash or portfolio rules were changed. The thin wrapper supplies local credentials and adds read-only telemetry to original `AngelFeed.quotes()` while returning its exact original result; all fills and ranking logic remain in core.
- The dashboard computes display-only accounting and aggregate reports from the existing ledger and uses original `engine.mark`. Never treats a lock trigger as a guaranteed monthly pass. Original strategies failed the strict every-calendar-month target in historical tests.
- A localhost-only server, request token, origin check, secret redaction, confirmation dialogs and fixed command allowlist protect local actions. It does not send credentials to a third-party dashboard service. Original broker calls still go directly to Angel One. Do not expose the localhost port over the public Internet.
- Existing CLI and original notebook remain usable independently. Avoid both dashboard and CLI writing simultaneously; core writer lock still applies. The dashboard observes external CLI state, but only controls processes it started. Existing data is never reset by this dashboard.
- Financial fields unavailable from original core are N/A, with notes. No dummy data is served. Any synthetic data used by tests is confined to test fixtures and original offline demo.

## Test
```bash
python -m unittest -v test_system test_dashboard
```
The original eight tests and dashboard adapter tests verify byte preservation, original equity/account separation, realized P&L, closed-position matching, valid-month thresholds, stale / missing data, calendar behavior, and original result provenance. Original training was repeated on the frozen input archive and the output model SHA-256 matched exactly. The December 24 ranking was recomputed and matched the delivered scan across all ranks, regime, raw closes and coverage. Authenticated SmartAPI access and actual future paper results require your local account and market session. Neither the dashboard nor the original strategies promise +3% each month.

See `CORE_INTEGRITY.json` for each original file's SHA-256 and `DASHBOARD_TEST_RESULTS.txt` for the test run and verification details. The latest dashboard build was tested in Chromium at desktop and 390px mobile sizes, including responsive navigation, sorting/filtering/pagination, themes, CSV, original prediction and actual background training. No live broker credentials were used.
