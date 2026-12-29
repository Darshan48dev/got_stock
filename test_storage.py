"""Persistence and cache-selection tests, using isolated filesystem fixtures."""
import csv,json,tempfile,unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch
from dashboard import storage,history,jobs

class StorageTests(unittest.TestCase):
    def test_inventory_partial_download_then_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ui=root/'dashboard_data';runtime=root/'runtime'
            folder=ui/'history_full'/'2025-01-02';folder.mkdir(parents=True)
            (folder/'A.json').write_text('{}')
            with patch.object(storage,'FILES',{'A.json','B.json'}):
                partial=storage.inventory(root,ui,runtime)
                self.assertEqual(partial['records'][0]['files'],1)
                self.assertEqual(partial['ready_count'],0)
                (folder/'B.json').write_text('{}')
                (folder/'_verified.json').write_text(json.dumps({'files':{'A.json':'a','B.json':'b'},'available_through':'2025-01-02','download_through':'2025-01-02'}))
                saved=storage.inventory(root,ui,runtime)
                self.assertEqual(saved['ready_count'],1)
                self.assertEqual(saved['latest_available'],'2025-01-02')
                self.assertEqual(saved['records'][0]['bytes'],4)
                (folder/'B.json').unlink()
                self.assertEqual(storage.inventory(root,ui,runtime)['ready_count'],0)

    def test_verified_calendar_cache_reuse_on_closed_days(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d);(path/'sessions.csv').write_text('date,regular_session\n2025-01-03,1\n2025-01-06,1\n')
            self.assertTrue(history._covers_requested(path,'2025-01-03',date(2025,1,5)))
            self.assertFalse(history._covers_requested(path,'2025-01-03',date(2025,1,6)))
            self.assertFalse(history._covers_requested(path,'2025-01-03',date(2025,1,7)))

    def test_request_validation_for_storage_and_live_mode(self):
        m=jobs.Manager()
        with self.assertRaises(ValueError):m.start('history',{'through':'2999-01-01'})
        with self.assertRaises(ValueError):m.start('prediction',{'mode':'live','asof':'2025-01-02'})
        with self.assertRaises(ValueError):m.start('prediction',{'mode':'unknown'})

    def test_cache_ready_requires_every_manifest_file(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ui=root/'dashboard_data';runtime=root/'runtime';folder=ui/'history_full'/'2025-01-02';folder.mkdir(parents=True)
            (folder/'A.json').write_text('{}');(folder/'B.json').write_text('{}')
            (folder/'_verified.json').write_text(json.dumps({'files':{'A.json':'a'},'available_through':'2025-01-02'}))
            with patch.object(storage,'FILES',{'A.json','B.json'}): self.assertEqual(storage.inventory(root,ui,runtime)['ready_count'],0)
if __name__=='__main__':unittest.main()
