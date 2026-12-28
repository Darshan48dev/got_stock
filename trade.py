"""Angel One live quote / paper trading command-line system."""
import argparse, csv, fcntl, json, os, sys, time as tm, hashlib
from pathlib import Path
from datetime import datetime, date, timedelta, time
from engine import IST, Quote, new_state, required_symbols, step, save_json, mark
from universe import SYMBOLS, ETF_SYMBOLS
ROOT=Path(__file__).resolve().parent
DATA=ROOT/"runtime"
STATE=DATA/"paper_state.json"
SIG_DIR=DATA/"signals"
SESSIONS=ROOT/"sessions.csv"
MODEL=ROOT/"models.joblib"

def get_sessions():
    with open(SESSIONS) as f:
        return sorted({date.fromisoformat(row["date"]) for row in csv.DictReader(f) if row["regular_session"]=="1"})

def expected_session(today, sessions):
    days=[x for x in sessions if x<today]
    if not days:raise RuntimeError("Calendar needs prior sessions")
    return max(days)

def asof_for_next(sessions,now):
    # Once market is closed, prepare today's completed candles for next session.
    if now.date() in sessions and now.time().replace(tzinfo=None)>=time(18):return now.date()
    return expected_session(now.date(),sessions)

def load_signals(asof, refresh=True):
    from signals import signals,fetch_history
    p=SIG_DIR/(asof.isoformat()+".json")
    if p.exists():
        s=json.loads(p.read_text())
        if s.get("asof")!=asof.isoformat():raise RuntimeError("Wrong signal snapshot date")
        return s
    if not refresh:raise RuntimeError("Missing current signal snapshot; run prepare")
    expected=json.loads((ROOT/"training_manifest.json").read_text())["model_sha256"]
    if hashlib.sha256(MODEL.read_bytes()).hexdigest()!=expected:raise RuntimeError("Model file checksum mismatch; restore supplied model")
    cache=DATA/"history"
    print("Updating all 489 stock and 27 ETF daily histories; this may take minutes.",flush=True)
    fetch_history(cache,asof.isoformat())
    s=signals(cache,MODEL,asof.isoformat())
    save_json(p,s)
    return s

def status(state):
    if not state["month"]:print("Paper account waiting for the first regular session of a new month.")
    for pn,ss in state["portfolios"].items():
        base=sum(s["start"] for s in ss.values());eq=sum(mark(s,{},False) for s in ss.values())
        print(f"{pn:13s}  paper equity ₹{eq:,.2f}  month return (last mark) {(eq/base-1):+.2%}  exits {sum(s['closed'] for s in ss.values())}")
        for name,s in ss.items():
            print(f"  {name:5s} cash ₹{s['cash']:,.2f}  locked={s['locked']}  holdings "+", ".join(f"{sym}×{p['qty']}" for sym,p in s['positions'].items()))
    for row in state["monthly"][-6:]:
        print(row["portfolio"],row["month"],f"{row['net_return']:+.2%}" if row["net_return"] is not None else "incomplete month",row["closed_trades"],"closed")

def write_csv(path,rows,fields=None):
    fields=fields or (list(rows[0]) if rows else [])
    if not fields:return
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    tmp.replace(path)

def export(state,orders):
    write_csv(DATA/"paper_trade_log.csv",state["trades"])
    write_csv(DATA/"monthly_results.csv",state["monthly"])
    # This is an order-review record only, not a broker import or dispatch file.
    write_csv(DATA/"orders_for_review.csv",orders,["paper_id","mode","portfolio","sleeve","side","symbol","quantity","price","fee","realized_pnl","time","reason"])

def demo():
    sig=json.loads((ROOT/"demo_signals.json").read_text())
    state=new_state(1000000)
    days=[date(2026,11,30)]+[date(2026,12,d) for d in range(1,32) if date(2026,12,d).weekday()<5 and d!=25]
    first=days[1]
    def demo_quotes(s,now,mult):
        out={}
        for sym in required_symbols(state,s):
            px=s["raw_closes"][sym]*mult
            out[sym]=Quote(sym,px,px*.999,px*1.001,now,now,100000,100000)
        return out
    t=datetime.combine(first,time(9,16),IST)
    q=demo_quotes(sig,t,1)
    a=step(state,sig,q,t,days,days[0]);assert len(a)==21
    assert not step(state,sig,q,t,days,days[0]) # no duplicate orders
    print("DEMO ONLY: historical candidate rankings, synthetic bid/ask prices, no Angel One connection.")
    print(f"{len(a)} simulated opening buys across two separate ₹1,000,000 virtual portfolios")
    # Day two prior close marked 5% higher, constructed expressly to test profit lock.
    second=days[2];s2=dict(sig,asof=first.isoformat(),raw_closes={k:v*1.05 for k,v in sig["raw_closes"].items()})
    t2=datetime.combine(second,time(9,16),IST)
    b=step(state,s2,demo_quotes(s2,t2,1),t2,days,first)
    assert sum(x["side"]=="SELL" for x in b)==20
    assert state["portfolios"]["stock_only"]["stock"]["locked"]
    assert state["portfolios"]["stock_etf"]["stock"]["locked"]
    assert len(state["portfolios"]["stock_etf"]["etf"]["positions"])==1
    print("Profit lock tested: 20 stock exits; ETF stays invested because ETF sleeve's own 10-exit rule is not met.")
    status(state)

def run(args):
    from angel_feed import AngelFeed
    DATA.mkdir(exist_ok=True)
    sessions=get_sessions()
    now=datetime.now(IST)
    run_day=now.date()
    if run_day>max(sessions):raise RuntimeError("Calendar expired; refresh official NSE dates first")
    if args.preview:
        sig=load_signals(asof_for_next(sessions,now))
        print("As of",sig["asof"],sig["regime"],"Top 10",sig["stocks"][:10],"ETF",sig["etfs"][0])
        print("Signal preview only. No quote connection or orders.");return
    if run_day not in sessions:
        print("No regular NSE session today; no live paper fills.");return
    if now.time().replace(tzinfo=None)>=time(15,15):
        print("Continuous session is over; no live paper fills.");return
    # One writer at a time; macOS/Linux advisory lock. Ctrl+C saves already committed ticks.
    with open(DATA/"writer.lock","a") as guard:
        try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError("Another paper process is running")
        state=json.loads(STATE.read_text()) if STATE.exists() else new_state(args.capital)
        if state["capital_per_portfolio"]!=args.capital:raise RuntimeError("Capital differs from saved paper account. Use original capital, or archive runtime first.")
        save_json(STATE,state)
        asof=expected_session(run_day,sessions)
        sig=load_signals(asof)
        print("As of",sig["asof"],sig["regime"],"Top 10",sig["stocks"][:10],"ETF",sig["etfs"][0])
        if datetime.now(IST).time().replace(tzinfo=None)>=time(15,15):
            print("Market closed during preparation. Ranking saved; no orders.");return
        feed=AngelFeed()
        missing=feed.refresh_master(set(SYMBOLS+ETF_SYMBOLS))
        if missing:print("Unmapped instruments (will not trade):",", ".join(missing))
        print("PAPER ONLY. Polling Angel One quotes; Ctrl+C to stop.",flush=True)
        while True:
            now=datetime.now(IST)
            if now.date() not in sessions or now.date()!=run_day or now.time().replace(tzinfo=None)>=time(15,15):
                break
            if now.time().replace(tzinfo=None)<time(9,15):
                if args.once:print("Market not open.");break
                tm.sleep(10);continue
            try:
                q=feed.quotes(required_symbols(state,sig))
                now=datetime.now(IST)
                orders=step(state,sig,q,now,sessions,asof)
                save_json(STATE,state); export(state,orders)
                print(f"{now:%H:%M:%S} IST: {len(q)} quote records, {len(orders)} paper orders",flush=True)
                for row in orders:print(row)
                status(state)
            except RuntimeError as e:
                print(f"Paused this tick: {e}",flush=True)
            if args.once:break
            tm.sleep(args.poll)

def quote_check(symbols):
    from angel_feed import AngelFeed
    feed=AngelFeed()
    bad=feed.refresh_master(set(symbols))
    if bad:print("Unmapped:",bad)
    quotes=feed.quotes(symbols)
    now=datetime.now(IST)
    for symbol,q in quotes.items():
        active=now.date() in get_sessions() and time(9,15)<=now.time().replace(tzinfo=None)<time(15,15)
        freshness="fresh during regular session" if active and q.valid(now) else "last/closed/stale quote; not a fill"
        print(f"{symbol}: ₹{q.ltp:,.2f} bid ₹{q.bid:,.2f} ask ₹{q.ask:,.2f} | {q.trade_time.isoformat()} | {freshness}")
    if not quotes:print("No usable quotes returned. Check instrument mapping, access and market status.")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("demo");sub.add_parser("status")
    qp=sub.add_parser("quotes");qp.add_argument("symbols",nargs="+",help="NSE symbols, e.g. RELIANCE SBIN NIFTYBEES")
    pp=sub.add_parser("prepare");pp.add_argument("--asof",help="Explicit completed session YYYY-MM-DD, for research only")
    rr=sub.add_parser("run");rr.add_argument("--capital",type=float,default=100000);rr.add_argument("--poll",type=int,default=15)
    rr.add_argument("--once",action="store_true");rr.add_argument("--preview",action="store_true")
    a=p.parse_args()
    if a.command=="demo":demo()
    elif a.command=="quotes":quote_check([s.upper() for s in a.symbols])
    elif a.command=="status":
        if not STATE.exists():print("No paper account yet; run demo or run.")
        else:status(json.loads(STATE.read_text()))
    elif a.command=="prepare":
        sessions=get_sessions(); now=datetime.now(IST)
        d=date.fromisoformat(a.asof) if a.asof else asof_for_next(sessions,now)
        if d not in sessions or d>now.date() or (d==now.date() and now.time().replace(tzinfo=None)<time(18)):
            raise RuntimeError("Date must be a complete, known session; same-day history allowed after 18:00 IST.")
        sig=load_signals(d);print("Signal date:",sig["asof"],"regime:",sig["regime"]);print("Stocks:",sig["stocks"][:15]);print("ETFs:",sig["etfs"][:5])
    else:
        if a.poll<5:raise ValueError("Minimum polling interval is 5 seconds")
        run(a)
if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:print("\nStopped. Saved paper state remains.")
    except (RuntimeError,ValueError,KeyError) as e:print("Stopped safely:",e,file=sys.stderr);sys.exit(1)
