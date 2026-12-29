"""Unit tests for the historical adapter; fixtures never drive dashboard data."""
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from dashboard import replay

D = date.fromisoformat

class FixedNow(datetime):
    @classmethod
    def now(cls,tz=None):
        return datetime(2026,12,29,23,0,tzinfo=tz)

class Fixture:
    """Deterministic quotes/ranks, for test use only."""
    def __init__(self, days, lock=False):
        self.days = days
        self.lock = lock
        self.signaled = []
        self.stocks = [f"S{i}" for i in range(20)]
    def signal(self, day):
        self.signaled.append(day)
        # All fixture data come through prior session API; no future prices.
        ranked = self.stocks if day < D("2026-11-13") else list(reversed(self.stocks))
        price = 105.0 if self.lock and day >= D("2026-11-02") else 100.0
        return {"asof":day.isoformat(),"regime":"fixture","stocks":ranked,"etfs":["ETF"],
                "raw_closes":{s:price for s in self.stocks+["ETF"]},"coverage":1.0}
    def prices(self, day, symbols, phase):
        return {s:(105.0 if self.lock and day >= D("2026-11-03") else 100.0) for s in symbols}

class ReplayTests(unittest.TestCase):
    def setUp(self):
        first=D("2026-11-02");next_month=D("2026-12-01")
        self.days=[D("2026-10-30")]+[first+timedelta(days=i) for i in range((next_month-first).days+1)
                  if (first+timedelta(days=i)).weekday()<5]
        self.warm=first
    def simulate(self, selected, end, lock=False):
        f=Fixture(self.days,lock)
        result=replay._simulate(f,self.days,self.days,self.warm,D(selected),D(end),1_000_000)
        # Every replay day uses its immediately previous session score.
        expected=[self.days[i-1] for i,d in enumerate(self.days) if self.warm<=d<=D(end)]
        self.assertEqual(f.signaled,expected)
        return result
    def test_full_month_follows_buy_until_later_exit(self):
        r=self.simulate("2026-11-02","2026-11-30")
        self.assertEqual(len(r["selected_day_entries"]),21)
        self.assertTrue(all(x["status"]=="Closed" for x in r["selected_day_entries"]))
        self.assertTrue(all(x["sell_date"]>x["buy_date"] for x in r["selected_day_entries"]))
        self.assertTrue(all(math.isclose(x["net_return"],.998/1.002-1) for x in r["selected_day_entries"]))
        self.assertTrue(any(x["reason"]=="rebalance" for x in r["timeline"]))
        self.assertTrue(any(x["reason"]=="month_end" and x["phase"]=="Daily close proxy" for x in r["timeline"]))
        self.assertTrue(all("time" not in x for x in r["timeline"]))
        self.assertEqual(r["open_positions"],[])
    def test_short_interval_does_not_fake_month_end_liquidation(self):
        r=self.simulate("2026-11-02","2026-11-03")
        self.assertEqual(len(r["selected_day_entries"]),21)
        self.assertTrue(all(x["status"]=="Open" and x["sell_date"] is None for x in r["selected_day_entries"]))
        self.assertEqual(len(r["open_positions"]),21)
    def test_non_review_selected_day_has_no_entries(self):
        r=self.simulate("2026-11-05","2026-11-30")
        self.assertEqual(r["selected_day_entries"],[])
        self.assertEqual(r["selected_day_actions"],[])
        self.assertGreater(len(r["timeline"]),0)
    def test_original_monthly_profit_lock_reproduced(self):
        r=self.simulate("2026-11-02","2026-11-03",True)
        stock=[x for x in r["selected_day_entries"] if x["sleeve"]=="stock"]
        etf=[x for x in r["selected_day_entries"] if x["sleeve"]=="etf"]
        self.assertEqual(len(stock),20)
        self.assertTrue(all(x["status"]=="Closed" and x["sell_date"]=="2026-11-03" and x["sell_reason"]=="monthly_profit_lock" for x in stock))
        self.assertEqual(etf[0]["status"],"Open") # original ETF's independent exit-count rule
    def test_data_gap_never_fabricates_fill(self):
        f=Fixture(self.days)
        f.prices=lambda *a:{}
        r=replay._simulate(f,self.days,self.days,self.warm,self.warm,D("2026-11-30"),10000)
        self.assertEqual(r["timeline"],[])
        self.assertEqual(r["open_positions"],[])
    def test_run_uses_pre_month_cutoff_and_separate_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            runtime=p/"runtime"
            runtime.mkdir()
            existing=runtime/"paper_state.json"
            existing.write_text('{"existing_account":true}')
            (p/"sessions.csv").write_text("date,regular_session\n2026-12-01,1\n")
            f=Fixture(self.days)
            frame=pd.DataFrame(index=pd.to_datetime(self.days))
            cutoff="2026-10-30"
            metadata={"trained_through":cutoff,"training_latest_label":cutoff,
                      "model_path":"dashboard_data/dated_models/"+cutoff+".joblib"}
            with patch("dashboard.history.ensure_history",return_value=(p,"2026-11-30","test fixture")) as download, \
                 patch("dashboard.history.train_asof",return_value=metadata) as train, \
                 patch.object(replay.signals,"read_price",return_value=frame), \
                 patch.object(replay,"datetime",FixedNow), \
                 patch.object(replay,"HistoricalSignals",return_value=f) as input_data:
                r=replay.run(p,"2026-11-05","2026-11-30",10000)
            download.assert_called_once_with(p,"2026-11-30")
            train.assert_called_once_with(p,cutoff,cache=p,source="test fixture")
            input_data.assert_called_once_with(p,p/metadata["model_path"],"2026-11-30")
            self.assertEqual(r["simulation_start"],"2026-11-02")
            self.assertEqual(r["selected_date"],"2026-11-05")
            self.assertEqual(json.loads((p/"dashboard_data"/"replay_result.json").read_text()),r)
            self.assertEqual(existing.read_text(),'{"existing_account":true}')

    def test_non_session_rejected_and_month_end_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"sessions.csv").write_text("date,regular_session\n2026-12-01,1\n")
            frame=pd.DataFrame(index=pd.to_datetime(self.days))
            with patch.object(replay.signals,"read_price",return_value=frame):
                with self.assertRaisesRegex(ValueError,"not an observed"):
                    replay._prepare_schedule(p,p,D("2026-11-08"),D("2026-11-10"))
                sched,_,warm,prev,end=replay._prepare_schedule(p,p,D("2026-11-05"),D("2026-11-08"))
            self.assertEqual(end,D("2026-11-06"))
            self.assertEqual(warm,D("2026-11-02"))
            self.assertEqual(prev,D("2026-10-30"))
            self.assertIn(D("2026-11-30"),sched)

if __name__=="__main__":
    unittest.main()
