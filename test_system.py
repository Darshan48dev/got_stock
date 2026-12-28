import unittest, json, tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from engine import *
from angel_feed import AngelFeed,timestamp

BASE=Path(__file__).parent
S=json.loads((BASE/"demo_signals.json").read_text())
D=date(2026,12,1); PREV=date(2026,11,30)
CAL=[PREV]+[date(2026,12,d) for d in range(1,32) if date(2026,12,d).weekday()<5 and d!=25]+[date(2027,1,1)]
def qs(s,state,now,scale=1,stale=False):
    def one(k):
        px=s['raw_closes'][k]*scale
        t=now-timedelta(seconds=120) if stale else now
        return Quote(k,px,px*.999,px*1.001,t,t,100000,100000)
    return {k:one(k) for k in required_symbols(state,s)}
class Tests(unittest.TestCase):
    def test_open_no_duplicate(self):
        a=new_state(1e6);t=datetime.combine(D,time(9,16),IST)
        self.assertEqual(len(step(a,S,qs(S,a,t),t,CAL,PREV)),21)
        self.assertEqual(step(a,S,qs(S,a,t),t,CAL,PREV),[])
        for p in a['portfolios'].values():
            for s in p.values():
                self.assertGreaterEqual(s['cash'],-1e-6)
                self.assertTrue(all(isinstance(x['qty'],int) for x in s['positions'].values()))
    def test_stale_and_closed_and_missing(self):
        a=new_state(1e6);t=datetime.combine(D,time(9,16),IST)
        self.assertEqual(step(a,S,qs(S,a,t,stale=True),t,CAL,PREV),[])
        self.assertEqual(step(a,S,{},t,CAL,PREV),[])
        late=datetime.combine(D,time(15,16),IST)
        self.assertEqual(step(a,S,qs(S,a,late),late,CAL,PREV),[])
        with self.assertRaises(ValueError):step(a,dict(S,asof='2026-11-27'),{},t,CAL,PREV)
    def test_lock_and_month_end(self):
        a=new_state(1e6);t=datetime.combine(D,time(9,16),IST)
        step(a,S,qs(S,a,t),t,CAL,PREV)
        D2=date(2026,12,2);s2=dict(S,asof=str(D),raw_closes={k:v*1.05 for k,v in S['raw_closes'].items()})
        t2=datetime.combine(D2,time(9,16),IST)
        out=step(a,s2,qs(s2,a,t2),t2,CAL,D)
        self.assertEqual(len(out),20)
        self.assertTrue(a['portfolios']['stock_only']['stock']['locked'])
        self.assertFalse(a['portfolios']['stock_etf']['etf']['locked'])
        end=date(2026,12,31);prev=date(2026,12,30);s3=dict(s2,asof=str(prev))
        te=datetime.combine(end,time(15,6),IST)
        out=step(a,s3,qs(s3,a,te),te,CAL,prev)
        self.assertEqual(len(out),1)
        self.assertFalse(any(s['positions'] for p in a['portfolios'].values() for s in p.values()))
        new=date(2027,1,1);sn=dict(s3,asof=str(end))
        tn=datetime.combine(new,time(9,16),IST)
        step(a,sn,qs(sn,a,tn),tn,CAL,end)
        self.assertEqual(len(a['monthly']),2)
        self.assertEqual(a['portfolios']['stock_etf']['stock']['start']/sum(s['start'] for s in a['portfolios']['stock_etf'].values()),.9)
    def test_unfilled_month_end_blocks_next_month(self):
        a=new_state(1e6);t=datetime.combine(D,time(9,16),IST)
        step(a,S,qs(S,a,t),t,CAL,PREV)
        next_day=date(2027,1,1);prev=date(2026,12,31)
        sig=dict(S,asof=str(prev))
        tn=datetime.combine(next_day,time(9,16),IST)
        out=step(a,sig,qs(sig,a,tn),tn,CAL,prev)
        self.assertEqual(len(out),21)
        self.assertTrue(all(x["side"]=="SELL" for x in out))
        self.assertEqual(a["blocked_month"],"2027-01")
        self.assertEqual(step(a,sig,qs(sig,a,tn),tn,CAL,prev),[])
    def test_midmonth_no_entries(self):
        a=new_state(1e6);d=date(2026,12,2);t=datetime.combine(d,time(9,16),IST)
        sig=dict(S,asof=str(D))
        self.assertEqual(step(a,sig,qs(sig,a,t),t,CAL,D),[])
    def test_depth_and_time(self):
        now=datetime.combine(D,time(9,16),IST)
        a=new_state(1e6);q=qs(S,a,now)
        k=S["stocks"][0];orig=q[k]
        q[k]=Quote(k,orig.ltp,orig.bid,orig.ask,orig.time,orig.trade_time,100000,1)
        step(a,S,q,now,CAL,PREV)
        self.assertNotIn(k,a['portfolios']['stock_only']['stock']['positions'])
        self.assertEqual(timestamp('01-Dec-2026 09:16:00'),now)
    def test_angel_mock(self):
        now=datetime.combine(D,time(9,16),IST);a=AngelFeed.__new__(AngelFeed)
        a.tokens={'SBIN':'3045'};a.last_request=0
        def post(path,payload):
            self.assertEqual(path,'/rest/secure/angelbroking/market/v1/quote/')
            self.assertEqual(payload,{'mode':'FULL','exchangeTokens':{'NSE':['3045']}})
            return {'data':{'fetched':[dict(symbolToken='3045',tradingSymbol='SBIN-EQ',ltp=500,
                exchFeedTime='01-Dec-2026 09:16:00',exchTradeTime='01-Dec-2026 09:15:59',
                depth={'buy':[{'price':499.9,'quantity':100}],'sell':[{'price':500.1,'quantity':100}]})]}}
        a._post=post
        self.assertTrue(a.quotes(['SBIN'])['SBIN'].valid(now))
    def test_state_roundtrip(self):
        a=new_state(1e6);t=datetime.combine(D,time(9,16),IST)
        step(a,S,qs(S,a,t),t,CAL,PREV)
        with tempfile.TemporaryDirectory() as p:
            f=Path(p)/'state.json';save_json(f,a);b=json.loads(f.read_text())
            self.assertEqual(step(b,S,qs(S,b,t),t,CAL,PREV),[])
if __name__=='__main__':unittest.main()
