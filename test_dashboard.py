"""Offline adapter tests. Synthetic figures are confined to tests, not served by production."""
import json, unittest, tempfile, math
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,date,time
from dashboard import data
from engine import new_state,mark,step,IST
from test_system import S, D, PREV, CAL, qs
class DashboardTests(unittest.TestCase):
    def test_empty_state_no_invented_values(self):
        p=data.portfolio_views(None,None,{})
        for v in p.values():
            self.assertIsNone(v['equity']);self.assertIsNone(v['pnl']);self.assertIsNone(v['hold_count'])
            self.assertEqual(v['holdings'],[])
        sig,_,_=data.latest_signal()
        self.assertEqual(sig['asof'],'2026-12-24')
    def test_engine_marks_unchanged_and_separate(self):
        state=new_state(1e6);now=datetime.combine(D,time(9,16),IST)
        step(state,S,qs(S,state,now),now,CAL,PREV)
        v=data.portfolio_views(state,now.isoformat(),{})
        for name,ss in state['portfolios'].items():
            self.assertEqual(v[name]['equity'],sum(mark(s,{},False) for s in ss.values()))
            self.assertEqual(v[name]['positions_count'],sum(len(s['positions']) for s in ss.values()))
            self.assertEqual(v[name]['cash'],sum(s['cash'] for s in ss.values()))
        self.assertEqual(v['stock_only']['buy_count'],10)
        self.assertEqual(v['stock_etf']['buy_count'],11)
        self.assertTrue(all(x['market_price'] is None for x in v['stock_only']['holdings']))
    def test_closed_trade_pairing_and_profit(self):
        st=new_state(1e6);t=datetime.combine(D,time(9,16),IST);step(st,S,qs(S,st,t),t,CAL,PREV)
        d2=date(2026,12,2);s2=dict(S,asof=str(D),raw_closes={k:v*1.05 for k,v in S['raw_closes'].items()});t2=datetime.combine(d2,time(9,16),IST);step(st,s2,qs(s2,st,t2),t2,CAL,D)
        v=data.portfolio_views(st,t2.isoformat(),{})
        for name in v:
            sells=[r for r in st['trades'] if r['portfolio']==name and r['side']=='SELL']
            self.assertEqual(v[name]['realized'],sum(r['realized_pnl'] for r in sells))
            self.assertEqual(v[name]['sell_count'],len(sells))
            self.assertTrue(all(r['entry_price'] for r in v[name]['closed']))
    def test_monthly_pass_not_lock_flag_and_incomplete(self):
        st=new_state(100000)
        st['monthly']=[dict(portfolio='stock_only',month='2026-12',net_return=.0285,closed_trades=11,valid_month_end=True),dict(portfolio='stock_etf',month='2026-12',net_return=.0296,closed_trades=11,valid_month_end=True),dict(portfolio='stock_only',month='2027-01',net_return=None,closed_trades=10,valid_month_end=False)]
        for p in ('stock_only','stock_etf'):
            # Explicit test-only ledger: one completed position per synthetic sell.
            for i in range(10):
                st['trades'].append(dict(portfolio=p,sleeve='stock',symbol='TEST',side='SELL',price=100.,quantity=1,fee=.2,realized_pnl=1.,time='2026-12-31T15:06:00+05:30'))
        v=data.portfolio_views(st,None,{})
        self.assertFalse(v['stock_only']['monthly'][0]['passes']);self.assertFalse(v['stock_etf']['monthly'][0]['passes']);self.assertFalse(v['stock_only']['monthly'][1]['passes'])
        st['monthly'][0]['net_return']=.031
        self.assertTrue(data.portfolio_views(st,None,{})['stock_only']['monthly'][0]['passes'])
    def test_calendar_status(self):
        self.assertEqual(data.market_status(datetime(2027,1,26,10,tzinfo=IST))['state'],'Closed')
        self.assertEqual(data.market_status(datetime(2027,1,15,10,tzinfo=IST))['state'],'Open')
    def test_candle_missing_and_invalid_symbol(self):
        with tempfile.TemporaryDirectory() as f,patch.object(data,'RUNTIME',Path(f)),patch.object(data,'UI',Path(f)):
            self.assertEqual(data.candles('RELIANCE')['rows'],[])
            with self.assertRaises(ValueError):data.candles('../bad')
    def test_history_and_model_metrics_provenance(self):
        m=data.model_info();self.assertIsNone(m['accuracy']);self.assertEqual(m['performance'][-1]['value'],13)
if __name__=='__main__':unittest.main()
