"""Read-only view models and reporting from existing persisted core outputs."""
import csv, json, math, re, threading, fcntl
from pathlib import Path
from datetime import datetime, date, time, timedelta
from engine import IST, COST, TARGET, MIN_TRADES, mark
from trade import get_sessions, asof_for_next
from universe import SYMBOLS, ETF_SYMBOLS, INDUSTRIES
from dashboard.storage import inventory

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=ROOT/'runtime'
UI=ROOT/'dashboard_data'
PORTS={'stock_only':'Stock-only','stock_etf':'90% stocks / 10% ETF'}
SYMS=set(SYMBOLS+ETF_SYMBOLS)
OBS_LOCK=threading.RLock()
def read_json(path, fallback=None):
    try:return json.loads(Path(path).read_text())
    except (OSError, ValueError):return fallback
def stamp(path):
    try:return datetime.fromtimestamp(Path(path).stat().st_mtime,IST).isoformat()
    except OSError:return None
def now_ist():return datetime.now(IST)
def atomic(path,d):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp');temp.write_text(json.dumps(d,allow_nan=False));temp.replace(path)
def is_number(x):return isinstance(x,(float,int)) and math.isfinite(x)
def day_of(ts):
    try:return datetime.fromisoformat(ts).astimezone(IST).date().isoformat()
    except (TypeError,ValueError):return str(ts or '')[:10]
def latest_signal():
    research=UI/'research_signal.json'
    r=read_json(research)
    if isinstance(r,dict) and all(k in r for k in ('asof','stocks','etfs','raw_closes','regime')):
        return r, 'Research ranking · model through '+str(r.get('model_cutoff','N/A')), r.get('generated_at') or stamp(research)
    paths=sorted((RUNTIME/'signals').glob('*.json'),reverse=True)
    paths += sorted(ROOT.glob('Latest_Verified_Scan_*.json'),reverse=True)
    for p in paths:
        d=read_json(p)
        if isinstance(d,dict) and all(k in d for k in ('asof','stocks','etfs','raw_closes','regime')):
            return d, ('Runtime prediction' if p.parent.name=='signals' else 'Bundled verified daily scan'), stamp(p) if p.parent.name=='signals' else None
    return None,None,None

def market_status(now=None):
    now=now or now_ist()
    try: ss=get_sessions(); known=min(ss)<=now.date()<=max(ss); current=now.date() in ss
    except (OSError,ValueError):return {'state':'Unknown','detail':'NSE calendar unavailable','expected_signal':None}
    expected=None
    try:
        if known:expected=asof_for_next(ss,now).isoformat()
    except RuntimeError:pass
    if not known:return {'state':'Unknown','detail':'Bundled calendar expired or not yet covered','expected_signal':expected}
    clock=now.time().replace(tzinfo=None)
    if not current:return {'state':'Closed','detail':'No scheduled regular NSE session','expected_signal':expected}
    if time(9,15)<=clock<time(15,15):return {'state':'Open','detail':'Scheduled core paper-trading window (not exchange-confirmed)','expected_signal':expected}
    if time(15,15)<=clock<time(16):return {'state':'Paper window closed','detail':'Core stops at 15:15 IST; exchange closing phases may continue','expected_signal':expected}
    return {'state':'Closed','detail':'Outside core regular session','expected_signal':expected}

def latest_quotes():
    q=read_json(UI/'quotes.json',{}) or {}
    now=now_ist()
    for s,v in q.get('quotes',{}).items():
        try:
            age=(now-datetime.fromisoformat(v['feed_time'])).total_seconds()
            trade_age=(now-datetime.fromisoformat(v['trade_time'])).total_seconds()
            v['fresh']=bool(v.get('valid') and 0<=age<=90 and 0<=trade_age<=90 and market_status(now)['state']=='Open')
        except (ValueError,TypeError,KeyError):v['fresh']=False
    return q

def join_trades(rows,p):
    """Use the actual full-position BUY and SELL records, never projected exits."""
    open_entries={}; closed=[]; enriched=[]
    for row in rows:
        if row.get('portfolio')!=p:continue
        r=dict(row); key=(r['sleeve'],r['symbol'])
        if r['side']=='BUY':
            open_entries[key]=r
            r.update(entry_price=r['price'],exit_price=None,entry_time=r['time'],exit_time=None)
        elif r['side']=='SELL':
            b=open_entries.pop(key,None)
            r.update(entry_price=b['price'] if b else None,exit_price=r['price'],entry_time=b['time'] if b else None,exit_time=r['time'])
            closed.append(dict(r,entry_fee=b.get('fee') if b else None,invested=(b['quantity']*b['price']+b['fee']) if b else None))
        enriched.append(r)
    return enriched,closed

def observe(state,source_time,portfolios,record=True):
    if not state or not source_time:return {}
    try:key=datetime.fromisoformat(source_time).astimezone(IST).date().isoformat()
    except ValueError:return {}
    # Observations are explicitly dashboard-collected marks, not backfilled data.
    if not record:return {}
    with OBS_LOCK:
        f=UI/'equity_observations.json'; out=read_json(f,{}) or {}
        if state.get('month') and state.get('last_processed_session')==key:
            for p,v in portfolios.items():
                if v['equity'] is not None:
                    out.setdefault(p,{})[key]={'date':key,'equity':v['equity'],'observed_at':source_time}
            atomic(f,out)
        return out
def portfolio_views(state,source_time,quotes):
    views={}
    q=quotes.get('quotes',{})
    for p,label in PORTS.items():
        blank={'name':label,'capital':None,'invested':None,'equity':None,'pnl':None,'today_pnl':None,'cash':None,'positions_count':None,'buy_count':None,'sell_count':None,'hold_count':None,'holdings':[],'history':[],'closed':[],'monthly':[],'allocation':[],'equity_series':[],'daily_series':[],'win_rate':None,'win':None,'loss':None,'breakeven':None,'realized':None,'month_return':None,'month':None,'sleeves':[]}
        if not state:views[p]=blank;continue
        ss=state.get('portfolios',{}).get(p)
        if not ss:views[p]=blank;continue
        rows,closed=join_trades(state.get('trades',[]),p)
        holdings=[];allocation=[];sleeves=[];cash=0;invested=0;equity=0
        for sleeve,s in ss.items():
            cash+=s['cash'];equity+=mark(s,{},False)
            sleeve_value=0
            for symbol,pos in s['positions'].items():
                basis=pos['qty']*pos['entry']*(1+COST)
                net=pos['qty']*pos['mark']*(1-COST)
                live=q.get(symbol,{})
                invested+=basis;sleeve_value+=net
                holdings.append({'symbol':symbol,'sleeve':sleeve,'status':'Open','entry_time':pos.get('entry_time'),'entry_price':pos['entry'],'quantity':pos['qty'],'invested':basis,'mark':pos['mark'],'market_price':live.get('ltp') if live.get('fresh') else None,'quote_time':live.get('trade_time'),'current_value':net,'pnl':net-basis,'return_pct':(net/basis-1)*100,'recommendation':None,'target':pos['entry']*11,'stop':max(pos['entry']*.01,pos['peak']*.01),'target_status':None,'stop_status':None,'mark_time':source_time})
            allocation.append({'label':sleeve.capitalize()+' holdings','value':sleeve_value})
            sleeves.append({'name':sleeve,'cash':s['cash'],'equity':mark(s,{},False),'start':s['start'],'closed':s['closed'],'locked':s['locked'],'pending_lock':s['pending_lock'],'reviewed':s.get('reviewed')})
        allocation.append({'label':'Available cash','value':cash})
        wins=sum(1 for r in closed if r.get('realized_pnl',0)>0);loss=sum(1 for r in closed if r.get('realized_pnl',0)<0)
        for r in closed:
            holdings.append({'symbol':r['symbol'],'sleeve':r['sleeve'],'status':'Closed','entry_time':r['entry_time'],'entry_price':r['entry_price'],'quantity':r['quantity'],'invested':r['invested'],'mark':None,'market_price':None,'current_value':None,'pnl':r.get('realized_pnl'),'return_pct':r['realized_pnl']/r['invested']*100 if r['invested'] else None,'recommendation':None,'target':None,'stop':None,'target_status':None,'stop_status':None,'exit_time':r['time'],'exit_price':r['price']})
        # Actual SELL timestamps for calendar scorecard, including invalid carryover months.
        month_counts={};realized_days={}
        for r in closed:
            d=day_of(r.get('time'));m=d[:7]
            month_counts[m]=month_counts.get(m,0)+1
            realized_days[d]=realized_days.get(d,0)+r['realized_pnl']
        monthly=[]
        for r in state.get('monthly',[]):
            if r['portfolio']!=p:continue
            row=dict(r);row['calendar_closed_trades']=month_counts.get(r['month'],0)
            row['passes']=bool(r.get('valid_month_end') and is_number(r.get('net_return')) and r['net_return']>=TARGET and row['calendar_closed_trades']>=MIN_TRADES)
            monthly.append(row)
        start=sum(s['start'] for s in ss.values())
        blank.update(capital=state['capital_per_portfolio'],invested=invested,equity=equity,pnl=equity-state['capital_per_portfolio'],cash=cash,positions_count=sum(len(s['positions']) for s in ss.values()),buy_count=sum(r['side']=='BUY' for r in rows),sell_count=len(closed),holdings=holdings,history=rows,closed=closed,monthly=monthly,allocation=allocation,win_rate=wins/len(closed)*100 if closed else None,win=wins,loss=loss,breakeven=len(closed)-wins-loss,realized=sum(r['realized_pnl'] for r in closed),daily_realized=[{'date':d,'value':v} for d,v in sorted(realized_days.items())],month_return=(equity/start-1)*100 if state.get('month') and start else None,month=state.get('month'),sleeves=sleeves)
        views[p]=blank
    return views

def external_bot_running():
    p=RUNTIME/'writer.lock'
    if not p.exists():return False
    try:
        with p.open('r+') as f:
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
            fcntl.flock(f,fcntl.LOCK_UN)
        return False
    except OSError:return None

def make_snapshot(record=True):
    state=read_json(RUNTIME/'paper_state.json');source_time=stamp(RUNTIME/'paper_state.json') if state else None
    sig,source,generated=latest_signal();q=latest_quotes();portfolios=portfolio_views(state,source_time,q)
    obs=observe(state,source_time,portfolios,record)
    if not record:obs=read_json(UI/'equity_observations.json',{}) or {}
    today=now_ist().date().isoformat()
    for p,v in portfolios.items():
        points=sorted(obs.get(p,{}).values(),key=lambda x:x['date'])
        v['equity_series']=points
        try:
            sessions=[x.isoformat() for x in get_sessions()]
            adjacent={(a,b) for a,b in zip(sessions,sessions[1:])}
        except (OSError,ValueError):adjacent=set()
        v['daily_series']=[{'date':b['date'],'value':b['equity']-a['equity']} for a,b in zip(points,points[1:]) if (a['date'],b['date']) in adjacent]
        if len(points)>1 and points[-1]['date']==today:
            try:
                prev=max(x for x in get_sessions() if x<date.fromisoformat(today))
                if points[-2]['date']==prev.isoformat():v['today_pnl']=points[-1]['equity']-points[-2]['equity']
            except (ValueError,OSError):pass
    srows=[]
    if sig:
        for category,items in [('stock',sig['stocks']),('etf',sig['etfs'])]:
            for i,symbol in enumerate(items,1):
                live=q.get('quotes',{}).get(symbol,{})
                srows.append({'symbol':symbol,'name':None,'category':category,'industry':INDUSTRIES.get(symbol),'rank':i,'asof':sig['asof'],'generated_at':generated,'reason':'Eligible ranked stock: '+sig['regime'] if category=='stock' else 'Eligible ETF: existing 3-session momentum, SMA50 and liquidity filters','previous_close':sig['raw_closes'].get(symbol),'market_price':live.get('ltp') if live.get('fresh') and not sig.get('model_cutoff') else None,'quote_time':live.get('trade_time') if not sig.get('model_cutoff') else None,'prediction_price':None,'confidence':None,'expected_profit':None,'entry_price':None,'target':None,'stop':None})
    actions=[]
    try:
        ledger={str(r['paper_id']):r for r in (state or {}).get('trades',[])}
        with open(RUNTIME/'orders_for_review.csv') as f:
            for row in csv.DictReader(f):
                if row.get('paper_id') in ledger:actions.append(ledger[row['paper_id']])
    except (OSError,KeyError):pass
    return {'writer_locked':external_bot_running(),'actions':actions,'market':market_status(),'asof':now_ist().isoformat(),'state_time':source_time,'state_exists':bool(state),'portfolios':portfolios,'signal':{'source':source,'date':sig['asof'] if sig else None,'regime':sig['regime'] if sig else None,'coverage':sig.get('coverage') if sig else None,'generated_at':generated,'rows':srows},'quotes':q,'events':(state or {}).get('events',[])[-150:],'flags':{k:(state or {}).get(k) for k in ('month','blocked_month','month_incomplete','last_processed_session')},'model':model_info(),'storage':inventory(ROOT,UI,RUNTIME),'replay':read_json(UI/'replay_result.json'),'research_signal':bool(sig and sig.get('model_cutoff'))}

def model_info():
    meta=read_json(UI/'training_status.json',{}) or {}
    manifest=read_json(ROOT/'training_manifest.json',{}) or {}
    archive=UI/'training_input'
    # Metadata derives from the actual supplied artifact manifest, not model fitting UI estimates.
    paragraph=next((l for l in (ROOT/'README.md').read_text().splitlines() if 'original cached audit had' in l),'')
    m=re.search(r'original cached audit had (\d+)/(\d+) and (\d+)/(\d+) months reaching \+3%;.* reached (\d+)/(\d+) for each',paragraph)
    performance=None
    if m:
        a,b,c,d,e,f=map(int,m.groups());performance=[{'label':'Stock only · original audit','value':a,'total':b},{'label':'90/10 · original audit','value':c,'total':d},{'label':'Stock only · fresh rerun','value':e,'total':f},{'label':'90/10 · fresh rerun','value':e,'total':f}]
    dated=[]
    for p in sorted((UI/'dated_models').glob('*.json'),reverse=True):
        try:
            cutoff=date.fromisoformat(p.stem).isoformat()
        except ValueError:continue
        m=read_json(p)
        if isinstance(m,dict) and p.with_suffix('.joblib').exists():
            dated.append({'cutoff':cutoff,'finished_at':m.get('finished_at'),'source':m.get('source'),'latest_label_date':m.get('latest_label_date') or m.get('training_latest_label')})
    return {'dated_models':dated,'names':[{'name':'Industry-relative strength','type':'HistGradientBoostingRegressor','role':'Bull regime'},{'name':'Top-quartile probability','type':'HistGradientBoostingClassifier','role':'Bear regime'}],'training_window':'2016–2024 (original code)','accuracy':None,'confidence':None,'model_sha256':manifest.get('model_sha256'),'snapshot_ready':(archive/'verified.json').exists(),'training':meta,'historical_note':paragraph,'performance':performance}

def candles(symbol):
    if symbol not in SYMS and symbol!='^NSEI':raise ValueError('Select an existing NSE symbol.')
    research=read_json(UI/'research_signal.json',{}) or {}
    cutoff=research.get('asof')
    # A research chart must not show later sessions than the selected ranking.
    # Prefer verified full data, then the optional verified snapshot; regular
    # live-paper charts retain the original runtime history priority.
    full=[marker.parent/(symbol+'.json') for marker in sorted((UI/'history_full').glob('*/_verified.json'),reverse=True)]
    snapshot=UI/'training_input'/'history'/(symbol+'.json')
    runtime=RUNTIME/'history'/(symbol+'.json')
    candidates=full+[snapshot,runtime] if cutoff else [runtime]+full+[snapshot]
    p=next((candidate for candidate in candidates if candidate.is_file()),runtime)
    d=read_json(p)
    if not d:return {'rows':[],'source':None,'note':'No daily OHLC file for this symbol. Run Prediction to download using existing history source, or import the training snapshot.'}
    try:
        raw=d['indicators']['quote'][0];rows=[]
        for i,ts in enumerate(d['timestamp']):
            vals=[raw[k][i] for k in ('open','high','low','close')]
            date_str=datetime.fromtimestamp(ts,IST).date().isoformat()
            if (not cutoff or date_str<=cutoff) and all(is_number(v) and v>0 for v in vals):rows.append({'date':date_str,'open':vals[0],'high':vals[1],'low':vals[2],'close':vals[3]})
        return {'rows':rows[-120:],'source':'Existing Yahoo daily raw OHLC (not adjusted; aligns with paper fill prices)','note':None}
    except (IndexError,TypeError,KeyError,ValueError):return {'rows':[],'source':None,'note':'History is missing valid OHLC fields.'}
