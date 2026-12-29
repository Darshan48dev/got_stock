"""Historical, broker-free replay of the original paper engine.

Date-based daily OHLC execution proxies: no real orders, no intraday
timestamps, bid/ask, displayed depth or claims of exact historical fills.
The model is fitted only through the session preceding the simulation
warm-up (the first trading session of the selected month).
"""
from __future__ import annotations

import calendar as month_calendar
import csv
from datetime import date, datetime, time, timedelta
import json
import math
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import engine
import signals
from universe import SYMBOLS, ETF_SYMBOLS

METHOD = ("Historical NSE/Yahoo Finance daily candles; original engine, "
          "same-day raw daily open and raw daily close execution proxies.")
LIMITATIONS = [
    "Historical simulation only. No Angel One account or actual orders.",
    "Original trading rules and 0.2% fee per leg are unchanged. Prices use historical raw daily open and close, not historical bid/ask executions. Spread and order-book depth are unavailable; the proxy assumes sufficient depth and zero spread. Actual fills can differ.",
    "Close proxy also represents the original month-end liquidation window (15:05–15:15 IST); official daily close may occur later. Exact execution time is unavailable. Intraday price movements and stop triggers between snapshots are not reconstructed.",
    "The historical portfolio begins with fresh capital on the first observed regular session of the selected month. Earlier portfolio positions are not assumed. Only the selected day's actual simulated BUY entries are followed to exit; open positions remain open at the end.",
    "One model is trained using only rows through the session preceding the simulated month's first session. Forward labels must mature by that cutoff. The model stays fixed for the replay; no future realized trades are used to train it.",
    "Historical prices/adjustments and current universe membership are retrieved retrospectively. They may contain later corporate-action adjustments, survivorship or revision effects, so this is not a true point-in-time investment test.",
    "The original strict 98% market-data coverage, 25% raw-prior-close deviation, cash, liquidity, 10-session review and monthly lock rules apply. If inputs are missing the replay may skip a session or leave positions open, never invent a fill.",
    "Reported equity uses the original engine’s last accepted mark, which may predate the end date if later prices are missing or rejected. Earlier months use observed Nifty sessions; bundled official regular-session dates take precedence wherever available.",
    "3% monthly profit is not guaranteed. Past results do not establish future returns.",
]


def _days(frame):
    return [x.date() for x in frame.index]


def _month_end(d):
    return d.replace(day=month_calendar.monthrange(d.year, d.month)[1])


def _parse_day(value, label):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise ValueError(f"{label} must use YYYY-MM-DD.") from None


def _latest_cutoff(now):
    return now.date() if now.time().replace(tzinfo=None) >= time(18) else now.date() - timedelta(days=1)


def _prepare_schedule(root: Path, cache: Path, start: date, end: date):
    # Use actual benchmark calendar and only bundled future official sessions
    # beyond the last observed bar, never weekdays invented as sessions.
    observed = _days(signals.read_price(cache / "^NSEI.json"))
    with (root / "sessions.csv").open(newline="") as fp:
        rows = {date.fromisoformat(row["date"]): row["regular_session"] == "1"
                for row in csv.DictReader(fp)}
    official = {d for d, regular in rows.items() if regular}
    observed = [d for d in observed if rows.get(d, True)]
    if start not in observed:
        raise ValueError("Selected date is not an observed completed NSE session. Choose a trading day.")
    eligible = [d for d in observed if d <= end]
    if not eligible or eligible[-1] < start:
        raise ValueError("No completed trading sessions in the selected interval.")
    actual_end = eligible[-1]
    warm = min(d for d in observed if (d.year, d.month) == (start.year, start.month))
    prior = [d for d in observed if d < warm]
    if not prior:
        raise ValueError("Historical input does not include the preceding session.")
    previous = prior[-1]
    # Engine needs each calendar month's true last session, not the artificial
    # end of the selected replay. Read official calendar where available.
    schedule = set(observed)
    missing = sorted(d for d in official if previous < d <= actual_end and d not in schedule)
    if missing:
        raise RuntimeError("Nifty history is missing a scheduled session: " + missing[0].isoformat())
    schedule.update(d for d in official if d > observed[-1])
    if observed[-1] < _month_end(end) and not any(
            x >= _month_end(end) for x in schedule) and not any(
            x > actual_end and (x.year, x.month) == (end.year, end.month) for x in schedule):
        # If the month-end calendar date is in the past, a final observed
        # session earlier than the calendar month-end may be legitimate (e.g.
        # weekend). The caller's history horizon explicitly covers month end.
        if end >= _latest_cutoff(datetime.now(engine.IST)) or _month_end(end) > _latest_cutoff(datetime.now(engine.IST)):
            raise RuntimeError("Cannot establish the remaining official sessions in this month. Choose a fully observed month.")
    return sorted(schedule), observed, warm, previous, actual_end


class HistoricalSignals:
    """Compute original causal feature matrices once, score each prior row.

    Equivalent to signals.signals(cache, model_path, asof) for each session;
    no model fitting, future price lookup or feature formula changes here.
    The multi-date acceleration only avoids recalculating causal rolling
    features and raw turnover per session.
    """
    def __init__(self, cache: Path, model_path: Path, through: str):
        print(f"Replay: preparing original daily features through {through}.", flush=True)
        f = signals.features(cache, through)
        self.calendar = pd.DatetimeIndex(f["calendar"])
        self.X = f["X"]
        self.valid = f["valid"]
        self.r63 = f["r63"].to_numpy()
        self.marketup = f["marketup"].to_numpy()
        del f
        self.models = joblib.load(model_path)
        # Match original turnover_and_close exactly: raw Yahoo daily price,
        # volume, median 20 sessions (minimum 15), duplicate keep='last'.
        self.symbols = list(SYMBOLS) + list(ETF_SYMBOLS)
        self.raw = {}
        self.turnover = {}
        self.etfs = {}
        self.etf_scores = {}
        self.etf_above50 = {}
        for s in self.symbols:
            path = cache / (s + ".json")
            d = json.loads(path.read_text())
            q = d["indicators"]["quote"][0]
            idx = pd.to_datetime(d["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None).normalize()
            raw = pd.DataFrame({k: q[k] for k in ("open", "close", "volume")}, index=idx).sort_index()
            raw = raw[~raw.index.duplicated(keep="last")].loc[:through]
            self.turnover[s] = (raw.close * raw.volume).rolling(20, min_periods=15).median().reindex(self.calendar).to_numpy()
            self.raw[s] = raw[["open", "close"]].reindex(self.calendar).to_numpy(dtype=float)
        self.close_matrix = np.stack([self.raw[s][:, 1] for s in self.symbols], axis=1)
        self.turnover_matrix = np.stack([self.turnover[s] for s in self.symbols], axis=1)
        for s in ETF_SYMBOLS:
            p = signals.read_price(cache / (s + ".json")).loc[:through].close.reindex(self.calendar)
            self.etfs[s] = p
            self.etf_scores[s] = p.pct_change(3, fill_method=None).to_numpy()
            self.etf_above50[s] = (p > p.rolling(50).mean()).to_numpy()

    def signal(self, day: date):
        i = self.calendar.get_loc(pd.Timestamp(day))
        bull = bool(self.marketup[i])
        model, ind = self.models["regressor" if bull else "classifier"]
        X = self.X[i][:, ind]
        scores = model.predict(X) if bull else model.predict_proba(X)[:, 1]
        # Missing/nonpositive raw closes are excluded by the original helper.
        c = self.close_matrix[i]
        valid_raw = np.isfinite(c) & (c > 0)
        liquid = (self.valid[i] & valid_raw[:len(SYMBOLS)] &
                  (self.turnover_matrix[i, :len(SYMBOLS)] >= 1e8) & np.isfinite(scores))
        ranked = np.argsort(-np.where(liquid, scores, -np.inf))
        ok = liquid & (self.r63[i] > 0)
        stock = [SYMBOLS[j] for j in ranked if ok[j]]
        etfs = []
        for j, s in enumerate(ETF_SYMBOLS, len(SYMBOLS)):
            score = self.etf_scores[s][i]
            if (np.isfinite(score) and self.etf_above50[s][i] and
                    valid_raw[j] and self.turnover_matrix[i, j] >= 1e7):
                etfs.append(float(score))
            else:
                etfs.append(-np.inf)
        etf = [ETF_SYMBOLS[j] for j in np.argsort(-np.array(etfs)) if np.isfinite(etfs[j])]
        if len(stock) < 10 or not etf:
            raise RuntimeError("Insufficient ranked candidates; no new entries")
        coverage = float(valid_raw.mean())
        if coverage < .98:
            raise RuntimeError(f"Only {coverage:.1%} latest-date coverage; refusing to rank incomplete universe")
        return dict(asof=day.isoformat(), regime="bull / industry" if bull else "bear / classifier",
                    stocks=stock, etfs=etf, raw_closes={s: float(v) for s, v, ok in zip(self.symbols, c, valid_raw) if ok},
                    coverage=coverage)

    def prices(self, day, symbols, phase):
        i = self.calendar.get_loc(pd.Timestamp(day))
        col = 0 if phase == "OPEN" else 1
        return {s: float(self.raw[s][i, col]) for s in symbols if s in self.raw
                and np.isfinite(self.raw[s][i, col]) and self.raw[s][i, col] > 0}


def _quotes(prices, now):
    # Quote adapter for unchanged engine. Daily OHLC never includes historic
    # bid/ask/depth. Equal bid/ask and unrestrictive quantity are explicitly
    # modeling assumptions, not presented as observed market data.
    return {s: engine.Quote(s, px, px, px, now, now, 2**63-1, 2**63-1)
            for s, px in prices.items()}


def _action(row, day, phase):
    # Core requires an internal snapshot time for window validation; never
    # expose it as the actual historical transaction time.
    return {k: v for k, v in row.items() if k not in ("time", "mode")} | {
        "date": day.isoformat(),
        "phase": "Opening proxy" if phase == "OPEN" else "Daily close proxy",
        "price_basis": "Raw daily open" if phase == "OPEN" else "Raw daily close",
        "mode": "HISTORICAL_REPLAY",
    }


def _key(row):
    return (row["portfolio"], row["sleeve"], row["symbol"])


def _follow_entries(actions, selected, holdings):
    pending = {}
    entries = []
    for a in actions:
        k = _key(a)
        if a["side"] == "BUY" and a["date"] == selected:
            entry = dict(portfolio=k[0], sleeve=k[1], symbol=k[2], quantity=a["quantity"],
                         buy_date=a["date"], buy_price=a["price"], buy_fee=a["fee"],
                         buy_reason=a["reason"], status="Open",
                         sell_date=None, sell_price=None, sell_fee=None, sell_reason=None,
                         realized_pnl=None, net_return=None, mark_price=None,
                         buy_phase=a["phase"], sell_phase=None)
            entries.append(entry)
            pending[k] = entry
        elif a["side"] == "SELL" and k in pending:
            e = pending.pop(k)
            # Original engine is all-or-none; avoid invented partial fills.
            if e["quantity"] != a["quantity"]:
                raise RuntimeError("Unexpected partial replay sell.")
            e.update(status="Closed", sell_date=a["date"], sell_price=a["price"],
                     sell_fee=a["fee"], sell_reason=a["reason"], sell_phase=a["phase"],
                     realized_pnl=a["realized_pnl"], net_return=a["realized_pnl"] / (e["quantity"] * e["buy_price"] + e["buy_fee"]))
    for k, e in pending.items():
        h = holdings.get(k, {})
        e["mark_price"] = h.get("last_mark")
    return entries


def _simulate(data, schedule, observed, warm, selected, actual_end, capital):
    state = engine.new_state(capital)
    actions, skipped, missing_prices, day_signal = [], [], [], None
    trading_days = [d for d in observed if warm <= d <= actual_end]
    prior = {d: observed[i - 1] for i, d in enumerate(observed) if i > 0}
    for n, day in enumerate(trading_days, 1):
        prev = prior[day]
        # Never use any price row later than the previous completed session
        # to rank stocks. Current-day prices only enter execution proxies.
        try:
            sig = data.signal(prev)
        except RuntimeError as e:
            skipped.append({"date": day.isoformat(), "previous_session": prev.isoformat(), "reason": str(e)})
            if day == selected:
                day_signal = {"asof": prev.isoformat(), "error": str(e)}
            continue
        if day == selected:
            day_signal = {"asof": sig["asof"], "regime": sig["regime"],
                          "coverage": sig["coverage"],
                          "stocks": sig["stocks"][:15], "etfs": sig["etfs"][:5]}
        for phase, clock in (("OPEN", time(9, 16)), ("CLOSE", time(15, 10))):
            t = datetime.combine(day, clock, engine.IST)
            syms = engine.required_symbols(state, sig)
            p = data.prices(day, syms, phase)
            missing = sorted(set(syms) - p.keys())
            if missing:
                missing_prices.append({"date": day.isoformat(), "phase": phase,
                                       "symbols": missing, "reason": "Missing historical proxy prices; no invented quotes."})
            rows = engine.step(state, sig, _quotes(p, t), t, schedule, prev)
            actions.extend(_action(x, day, phase) for x in rows)
        if n == 1 or n % 5 == 0 or n == len(trading_days):
            print(f"Replay: {n}/{len(trading_days)} sessions completed.", flush=True)
    holdings = {}
    summary = []
    for pname, ss in state["portfolios"].items():
        equity = sum(engine.mark(s, {}, False) for s in ss.values())
        summary.append(dict(portfolio=pname, initial_capital=capital,
                            ending_equity=equity, net_return=equity / capital - 1,
                            closed_trades=sum(1 for x in actions if x["portfolio"] == pname and x["side"] == "SELL")))
        for sleeve, s in ss.items():
            for symbol, pos in s["positions"].items():
                h = dict(portfolio=pname, sleeve=sleeve, symbol=symbol, quantity=pos["qty"],
                         entry_date=pos["entry_time"][:10], entry_price=pos["entry"], last_mark=pos["mark"])
                holdings[(pname, sleeve, symbol)] = h
    events = [{k: v for k, v in e.items() if k != "time"} | {"date": e.get("time", "")[:10]} for e in state["events"]]
    events.extend(skipped)
    events.extend(missing_prices)
    selected_iso = selected.isoformat()
    return {"selected_day_actions": [a for a in actions if a["date"] == selected_iso],
            "selected_day_entries": _follow_entries(actions, selected_iso, holdings),
            "selected_day_signal": day_signal,
            "timeline": actions, "open_positions": list(holdings.values()),
            "portfolio_summary": summary, "events": events, "skipped_sessions": skipped,
            "missing_price_observations": missing_prices,
            "processed_sessions": len(trading_days) - len(skipped),
            "total_sessions": len(trading_days)}


def run(root: Path, start_date: str, end_date: str, capital: float) -> dict:
    """Run replay locally and write a separate result artifact, atomically."""
    from dashboard.history import ensure_history, train_asof

    root = Path(root)
    start = _parse_day(start_date, "Selected date")
    end = _parse_day(end_date, "End date")
    cutoff = _latest_cutoff(datetime.now(engine.IST))
    if start > cutoff or end < start or end > datetime.now(engine.IST).date():
        raise ValueError("Choose a completed selected session and a later or equal end date (not in the future). Same-day selected bars are allowed after 18:00 IST.")
    end_eval = min(end, cutoff)
    if start < date(2017, 1, 1):
        raise ValueError("Choose 2017 or later so the historical model has training and feature warm-up data.")
    capital = float(capital)
    if not math.isfinite(capital) or capital <= 0:
        raise ValueError("Capital must be positive.")
    # Load the full last calendar month if it is already complete, ONLY to
    # establish true month-end sessions. Prices passed to model/features and
    # execution are explicitly sliced at their separate dates.
    horizon = min(_month_end(end), cutoff)
    cache, actual_history, source = ensure_history(root, horizon.isoformat())
    schedule, observed, warm, previous, actual_end = _prepare_schedule(root, Path(cache), start, end_eval)
    print(f"Replay: selected {start}; history {warm}–{actual_end}; training through {previous}.", flush=True)
    model = train_asof(root, previous.isoformat(), cache=Path(cache), source=source)
    if _parse_day(model["trained_through"], "Model cutoff") > previous:
        raise RuntimeError("Historical model cutoff exceeds the preceding simulation session.")
    if _parse_day(model["training_latest_label"], "Latest label") > previous:
        raise RuntimeError("Historical model labels exceed the preceding simulation session.")
    model_path = root / model.get("model_path", model.get("artifact"))
    data = HistoricalSignals(Path(cache), model_path, actual_end.isoformat())
    result = _simulate(data, schedule, observed, warm, start, actual_end, capital)
    result.update(status=("No usable signals" if not result["processed_sessions"] else
                          "Incomplete" if result["skipped_sessions"] else "Complete"),
                  requested_start=start.isoformat(), requested_end=end.isoformat(),
                  selected_date=start.isoformat(), actual_end=actual_end.isoformat(),
                  simulation_start=warm.isoformat(), model=model, capital=capital, source=source,
                  method=METHOD, limitations=LIMITATIONS,
                  generated_at=datetime.now(engine.IST).isoformat())
    engine.save_json(root / "dashboard_data" / "replay_result.json", result)
    print(f"Replay complete: {len(result['selected_day_entries'])} selected-day entries, {len(result['timeline'])} total simulated actions.", flush=True)
    return result
