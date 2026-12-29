"""Date-bound training and automatically acquired history regression tests."""
import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from dashboard import history
from engine import IST


def _response(days, horizon):
    """Small format-only fixture; never shipped or used as market data."""
    n = len(days)
    stamp = [int(datetime.combine(d.date(), datetime.min.time(), IST).timestamp())
             for d in pd.to_datetime(days)]
    return dict(timestamp=stamp, indicators={
        'quote':[{'open':[100]*n,'high':[101]*n,'low':[99]*n,'close':[100]*n,'volume':[1000]*n}],
        'adjclose':[{'adjclose':[100]*n}]},
        _paper_cache_asof=horizon,_paper_cache_full=True)


class HistoricalTrainingTests(unittest.TestCase):
    def test_unfinished_cutoff_resolves_and_future_rejected(self):
        before = datetime(2026,12,29,15,30,tzinfo=IST)
        self.assertEqual(str(history._validate_request('2026-12-29',before)), '2026-12-28')
        with self.assertRaises(ValueError):
            history._validate_request('2026-12-30',before)
        self.assertEqual(str(history._validate_request('2026-12-28',before)), '2026-12-28')
        after = datetime(2026,12,29,18,0,tzinfo=IST)
        self.assertEqual(str(history._validate_request('2026-12-29',after)), '2026-12-29')

    def test_auto_download_then_cache_and_weekend_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = ('2015-01-02','2024-06-13','2024-06-14','2024-06-17')
            def fake_download(cache, asof, full=False):
                self.assertTrue(full)
                for name in ('TEST.json','^NSEI.json'):
                    (cache/name).write_text(json.dumps(_response(days,asof)))
            with patch.object(history,'SYMBOL_FILES',('TEST.json','^NSEI.json')), \
                 patch.object(history,'_latest_allowed',return_value=history._date('2024-06-17')), \
                 patch.object(history.core,'fetch_history',side_effect=fake_download) as fetch:
                cache,actual,source = history.ensure_history(root,'2024-06-16')
                self.assertEqual(actual,'2024-06-14')
                self.assertIn('auto-downloaded',source)
                self.assertEqual(fetch.call_count,1)
                cache2,actual2,source2 = history.ensure_history(root,'2024-06-13')
                self.assertEqual((cache2,actual2),(cache,'2024-06-13'))
                self.assertIn('Cached',source2)
                self.assertEqual(fetch.call_count,1)
                (cache/'TEST.json').write_text('{}')
                _,actual3,_ = history.ensure_history(root,'2024-06-17')
                self.assertEqual(actual3,'2024-06-17')
                self.assertEqual(fetch.call_count,2)

    def test_known_calendar_missing_session_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'^NSEI.json').write_text(json.dumps(_response(('2015-01-02','2026-12-01'),'2026-12-02')))
            (root/'sessions.csv').write_text('date,regular_session\n2026-12-01,1\n2026-12-02,1\n')
            with self.assertRaisesRegex(RuntimeError,'missing.*2026-12-02'):
                history._calendar(root,root,history._date('2026-12-02'))

    def test_cutoff_preserves_model_and_writes_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); original=root/'models.joblib';original.write_bytes(b'original model')
            def fake_fit(cache,actual,output):
                self.assertEqual(actual,'2024-06-14')
                output.write_bytes(b'trained model')
                return dict(training_latest_feature='2024-05-30',training_latest_label='2024-06-14',
                            training_first_feature='2016-01-01',training_samples=900)
            with patch.object(history,'ensure_history',return_value=(root,'2024-06-14','Yahoo fixture')), \
                 patch.object(history,'_fit_cutoff',side_effect=fake_fit):
                meta=history.train_asof(root,'2024-06-16')
            self.assertEqual(original.read_bytes(),b'original model')
            self.assertEqual(meta['actual_cutoff'],'2024-06-14')
            self.assertEqual(meta['requested_cutoff'],'2024-06-16')
            self.assertEqual(meta['latest_label_date'],'2024-06-14')
            artifact=root/meta['artifact']
            self.assertEqual(meta['sha256'],hashlib.sha256(artifact.read_bytes()).hexdigest())
            self.assertEqual(json.loads(artifact.with_suffix('.json').read_text()),meta)

    def test_fit_uses_only_mature_labels_and_original_recipe(self):
        rng=np.random.default_rng(7)
        cal = pd.bdate_range('2015-01-02', '2016-03-31')
        n=len(cal); stocks=30
        names=list(history.core.IND_FEATURES)+['other']
        features=np.zeros((n,stocks,len(names)),dtype=np.float32)
        # Encode original date index in regressor and classifier features to verify
        # sample selection precisely. In tests only, not actual financial inputs.
        features[:,:,0]=np.arange(n)[:,None]
        opens=pd.DataFrame(np.cumprod(1+rng.uniform(-.01,.01,size=(n,stocks)),axis=0),index=cal)
        payload=dict(X=features,o=opens,valid=np.ones((n,stocks),dtype=bool),
                     calendar=cal,feature_dict={k:None for k in names})
        calls=[]
        class MockEstimator:
            def __init__(self,**kw):self.kw=kw
            def fit(self,x,y):
                calls.append((self.kw,x.copy(),y.copy()))
        last=cal[-1].date().isoformat()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(history.core,'features',return_value=payload), \
             patch.object(history,'HistGradientBoostingRegressor',MockEstimator), \
             patch.object(history,'HistGradientBoostingClassifier',MockEstimator), \
             patch.object(history.joblib,'dump'):
            stats=history._fit_cutoff(Path(tmp),last,Path(tmp)/'out.joblib')
        self.assertEqual(len(calls),2)
        for kw,x,y in calls:
            self.assertEqual(kw['max_leaf_nodes'],15)
            self.assertEqual(kw['min_samples_leaf'],400)
            self.assertEqual(kw['l2_regularization'],30.)
            self.assertEqual(kw['learning_rate'],.075)
            self.assertEqual(kw['random_state'],42)
            self.assertTrue((x[:,0] %2 == 0).all())
            self.assertTrue((x[:,0] >= cal.searchsorted('2016-01-01')).all())
            self.assertTrue((x[:,0]+11 <= n-1).all())
        self.assertEqual(calls[0][0]['max_iter'],45)
        self.assertEqual(calls[1][0]['max_iter'],50)
        self.assertLessEqual(stats['training_latest_label'],last)
        self.assertEqual(stats['training_latest_label'],cal[int(calls[1][1][:,0].max())+11].date().isoformat())


if __name__=='__main__':
    unittest.main()
