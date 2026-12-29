"""UI integration guardrails; data fixtures only in tests."""
import json, tempfile, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from dashboard import data, jobs
from datetime import date

class V2Integration(unittest.TestCase):
    def test_request_validation(self):
        m=jobs.Manager()
        for kind,b in [('training',{'cutoff':'2999-01-01'}),('prediction',{'model':'../bad'}),('prediction',{'asof':'2999-01-01'}),('replay',{'start_date':'2025-01-02','end_date':'2025-01-01','capital':1000}),('replay',{'start_date':'2025-01-02','end_date':'2025-02-01','capital':0})]:
            with self.subTest(kind=kind,body=b),self.assertRaises(ValueError):m.start(kind,b)
    def test_dated_prediction_no_future_training(self):
        proc=subprocess.run([sys.executable,'-m','dashboard.worker'],input=json.dumps({'kind':'prediction','model':'original','asof':'2024-01-01'})+'\n',text=True,capture_output=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertIn('trained after',proc.stdout)
    def test_historical_separate(self):
        with tempfile.TemporaryDirectory() as d, patch.object(data,'UI',Path(d)),patch.object(data,'RUNTIME',Path(d)/'runtime'):
            result={'selected_date':'2025-01-02','status':'Complete','timeline':[]}
            data.atomic(Path(d)/'replay_result.json',result)
            snap=data.make_snapshot(record=False)
            self.assertEqual(result,snap['replay'])
            self.assertFalse(snap['state_exists'])
            self.assertIsNone(snap['portfolios']['stock_only']['pnl'])
    def test_research_chart_does_not_show_future_bars(self):
        from datetime import datetime
        from engine import IST
        with tempfile.TemporaryDirectory() as d, patch.object(data,'UI',Path(d)),patch.object(data,'RUNTIME',Path(d)/'runtime'):
            root=Path(d)
            data.atomic(root/'research_signal.json',{'asof':'2025-01-02'})
            data.atomic(root/'history_full'/'verified'/'_verified.json',{})
            data.atomic(root/'history_full'/'verified'/'RELIANCE.json',{'timestamp':[int(datetime(2025,1,i,9,15,tzinfo=IST).timestamp()) for i in (2,3)],'indicators':{'quote':[{'open':[100,110],'high':[102,112],'low':[99,109],'close':[101,111]}]}})
            self.assertEqual([x['date'] for x in data.candles('RELIANCE')['rows']],['2025-01-02'])
    def test_models_available_only_if_file_exists(self):
        with tempfile.TemporaryDirectory() as d,patch.object(data,'UI',Path(d)):
            model=Path(d)/'dated_models'/'2024-11-29.json'
            data.atomic(model,{'trained_through':'2024-11-29','latest_label_date':'2024-11-29'})
            self.assertEqual(data.model_info()['dated_models'],[])
            model.with_suffix('.joblib').touch()
            self.assertEqual(data.model_info()['dated_models'][0]['cutoff'],'2024-11-29')

if __name__=='__main__':unittest.main()
