"""Pure paper-trading engine. There is deliberately no broker order endpoint."""
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
import math, json, copy
from pathlib import Path

IST=ZoneInfo("Asia/Kolkata")
COST=.002 # each leg; 0.4% round trip before bid/ask spread
TARGET=.03
MIN_TRADES=10
REVIEW=10

@dataclass(frozen=True)
class Quote:
    symbol: str
    ltp: float
    bid: float
    ask: float
    time: datetime
    trade_time: datetime
    bid_qty: int
    ask_qty: int

    def valid(self, now):
        return (self.time.tzinfo is not None and self.trade_time.tzinfo is not None
                and 0 <= (now-self.time).total_seconds() <= 90
                and 0 <= (now-self.trade_time).total_seconds() <= 90
                and self.time.astimezone(IST).date()==now.astimezone(IST).date()
                and all(math.isfinite(x) and x>0 for x in (self.ltp,self.bid,self.ask))
                and self.ask>=self.bid and (self.ask-self.bid)/self.ltp <= .02
                and self.bid_qty>0 and self.ask_qty>0)

def new_state(capital):
    if not math.isfinite(capital) or capital<=0: raise ValueError("Capital must be positive")
    portfolios={}
    for p,alloc in (("stock_only",{"stock":1}),("stock_etf",{"stock":.9,"etf":.1})):
        portfolios[p]={k:sleeve(capital*w) for k,w in alloc.items()}
    return {"schema":1,"capital_per_portfolio":capital,"portfolios":portfolios,"month":None,
            "last_processed_session":None,"trades":[],"monthly":[],"events":[]}

def sleeve(cash):
    return dict(cash=cash,positions={},start=cash,closed=0,locked=False,
                pending_lock=False,reviewed=None,last_mark=None)

def mark(s, prices, require_all=True):
    if require_all and not set(s['positions']).issubset(prices): raise ValueError("Missing holding price")
    return s['cash']+sum(pos['qty']*prices.get(sym,pos['mark'])*(1-COST) for sym,pos in s['positions'].items())

def update_month(state, day, schedule):
    key=day.strftime("%Y-%m")
    if state["month"]==key:return True
    if any(s["positions"] for p in state["portfolios"].values() for s in p.values()):
        # Never pretend an unfilled month-end exit happened. Block all new orders this month.
        if state.get("blocked_month")!=key:
            state["blocked_month"]=key; state["month_incomplete"]=True
            state["events"].append(dict(time=day.isoformat(),event="Prior month carryover: liquidation only; monthly return invalid"))
        return False
    if state.get("blocked_month")==key:return False
    first=min(d for d in schedule if d.strftime("%Y-%m")==key)
    if day!=first: return False # Wait for a new full month.
    if state["month"]:
        for p,ss in state["portfolios"].items():
            base=sum(s["start"] for s in ss.values()); total=sum(s["cash"] for s in ss.values())
            state["monthly"].append(dict(portfolio=p,month=state['month'],net_return=None if state.get("month_incomplete") else total/base-1,
                                         closed_trades=sum(s['closed'] for s in ss.values()),valid_month_end=not state.get("month_incomplete",False)))
    for p,ss in state['portfolios'].items():
        total=sum(s['cash'] for s in ss.values())
        for name in ss:
            w=1 if p=="stock_only" else .9 if name=="stock" else .1
            ss[name]=sleeve(total*w)
    state['month']=key;state["month_incomplete"]=False;state["blocked_month"]=None
    return True

def ranks_for(name, sig):
    return sig['stocks'] if name=='stock' else sig['etfs']

def required_symbols(state, sig):
    syms=set()
    for p,ss in state['portfolios'].items():
        for name,s in ss.items():
            syms.update(s['positions'])
            syms.update(ranks_for(name,sig)[:15 if name=='stock' else 1])
    return sorted(syms)

def order(state,pname,sname,side,symbol,q,now,reason,qty):
    s=state['portfolios'][pname][sname]
    px=q.ask if side=='BUY' else q.bid
    if qty<=0:return
    if side=='BUY':
        assert symbol not in s['positions']
        debit=qty*px*(1+COST)
        if debit>s['cash']+1e-7 or qty>q.ask_qty:return
        s['cash']-=debit
        s['positions'][symbol]=dict(qty=qty,entry=px,mark=q.ltp,peak=q.ltp,entry_time=now.isoformat())
        realized=None
    else:
        pos=s['positions'][symbol]
        # All-or-none simulation: avoid faking a fill beyond displayed top level liquidity.
        if qty!=pos['qty'] or qty>q.bid_qty:return
        proceeds=qty*px*(1-COST)
        s['cash']+=proceeds
        del s['positions'][symbol];s['closed']+=1
        realized=proceeds-qty*pos['entry']*(1+COST)
    state['trades'].append(dict(paper_id=len(state['trades'])+1,mode="PAPER",portfolio=pname,sleeve=sname,side=side,symbol=symbol,
                                quantity=qty,price=px,fee=qty*px*COST,realized_pnl=realized,
                                time=now.isoformat(),reason=reason))

def step(state,sig,quotes,now,schedule,previous):
    """Apply one quote snapshot to both segregated, independent paper portfolios."""
    now=now.astimezone(IST); day=now.date(); clock=now.time().replace(tzinfo=None)
    if day not in schedule or not time(9,15)<=clock<time(15,15):return []
    if sig['asof']!=previous.isoformat():raise ValueError("Stale signal; expected preceding session")
    if day<=previous:raise ValueError("Invalid signal date")
    quotes={k:q for k,q in quotes.items() if q.symbol==k and q.valid(now)}
    # Guard against corporate action / mismapped symbol. Missing reference also blocks.
    quotes={k:q for k,q in quotes.items() if sig['raw_closes'].get(k,0)>0
            and abs(q.ltp/sig['raw_closes'][k]-1)<=.25}
    opening=time(9,15)<=clock<time(9,30)
    month_end=day==max(d for d in schedule if (d.year,d.month)==(day.year,day.month))
    closing=month_end and time(15,5)<=clock<time(15,15)
    n=sum(1 for d in schedule if d<day and (d.year,d.month)==(day.year,day.month))
    before=len(state['trades'])
    month_valid=update_month(state,day,schedule)
    for pname,ss in state['portfolios'].items():
        for sname,s in ss.items():
            slots,buffer=(10,5) if sname=='stock' else (1,0)
            # Prior official daily raw close, not intraday LTP, decides next session lock.
            if month_valid and s['last_mark']!=sig['asof'] and previous.strftime("%Y-%m")==state['month']:
                try:
                    eq=mark(s,sig['raw_closes'])
                    if not s['locked'] and eq>=s['start']*(1+TARGET) and s['closed']+len(s['positions'])>=MIN_TRADES:
                        s['pending_lock']=True
                    s['last_mark']=sig['asof']
                except ValueError:
                    # Failed to value all holdings; no new entries.
                    s['pending_lock']=True
                    state['events'].append(dict(time=now.isoformat(),event="missing prior close; liquidation-only",portfolio=pname,sleeve=sname))
            # Carryover or pending lock can retry throughout continuous session; no new buys.
            if not month_valid or closing or s['pending_lock'] or s['locked']:
                reason="carryover" if not month_valid else "month_end" if closing else "monthly_profit_lock"
                for sym,pos in list(s['positions'].items()):
                    if sym in quotes:order(state,pname,sname,'SELL',sym,quotes[sym],now,reason,pos['qty'])
                if s['pending_lock']:s['locked']=True
                continue
            # Original notebook had a 99% stop/trail and +1000% target: effectively no stop.
            for sym,pos in list(s['positions'].items()):
                if sym not in quotes:continue
                q=quotes[sym]; prior_peak=pos['peak']
                if q.ltp<=max(pos['entry']*.01,prior_peak*.01) or q.ltp>=pos['entry']*11:
                    order(state,pname,sname,'SELL',sym,q,now,"extreme_stop_or_target",pos['qty'])
                elif sym in s['positions']:
                    pos['mark']=q.ltp;pos['peak']=max(prior_peak,q.ltp)
            if not opening or n%REVIEW or s['reviewed']==day.isoformat():continue
            rank=ranks_for(sname,sig)
            desired=[k for k in rank[:slots+buffer] if k in s['positions']]
            desired += [k for k in rank if k not in desired][:max(0,slots-len(desired))]
            # Require every holding and every desired candidate before the review. Retry if stale.
            if not set(s['positions']).union(desired).issubset(quotes):continue
            for sym,pos in list(s['positions'].items()):
                if sym not in desired:order(state,pname,sname,'SELL',sym,quotes[sym],now,"rebalance",pos['qty'])
            if any(k not in desired for k in s['positions']):continue
            eq=mark(s,{k:q.bid for k,q in quotes.items()})
            vacancies=max(0,slots-len(s['positions']))
            stake=min(eq/slots,s['cash']/max(1,vacancies))
            for sym in desired:
                if sym in s['positions'] or vacancies<=0:continue
                q=quotes[sym]; qty=math.floor(min(stake,s['cash'])/(q.ask*(1+COST)))
                if qty<=q.ask_qty:order(state,pname,sname,'BUY',sym,q,now,"scheduled_rebalance",qty)
                if qty<=0 or qty>q.ask_qty:state['events'].append(dict(time=now.isoformat(),event="buy skipped: insufficient cash or displayed quantity",portfolio=pname,sleeve=sname,symbol=sym))
                if sym in s['positions']:vacancies-=1
            s['reviewed']=day.isoformat()
    state['last_processed_session']=day.isoformat()
    return state['trades'][before:]

def save_json(p,state):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(state,indent=2,allow_nan=False));tmp.replace(p)
