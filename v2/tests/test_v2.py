"""Targeted regressions for prefix integrity and live stage transitions; no FFmpeg."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import monitor
from pilot import EVENTS, configs, load
from extract_v22 import rebin

class PrefixTests(unittest.TestCase):
    def streams(self, intervals):
        return {(0,k):list(intervals) for k in EVENTS.values()}

    def test_flush_and_crossing_intervals_are_excluded(self):
        data=self.streams([(0,500_000_000,100),(500_000_000,1_000_000_000,100),(1_000_000_000,1_500_000_000,999999)])
        series,q=rebin(data,{0},1_000_000_000)
        self.assertEqual(series['cycles_per_s'],[200,200]); self.assertEqual(q['coverage_fraction'],1)
        _,q=rebin(self.streams([(0,600_000_000,100),(600_000_000,1_100_000_000,100)]),{0},1_000_000_000)
        self.assertEqual(q['bins'],1)  # Crossing-prefix interval is entirely discarded.

    def test_missing_counter_is_not_zero_filled(self):
        data=self.streams([(0,500_000_000,100)])
        del data[(0,'instructions')]
        series,q=rebin(data,{0},500_000_000)
        self.assertFalse(series); self.assertEqual(q['coverage_fraction'],0)

    def test_overlapping_intervals_rejected(self):
        with self.assertRaisesRegex(ValueError,'Overlapping'):
            rebin(self.streams([(0,500_000_000,1),(100_000_000,600_000_000,1)]),{0},1_000_000_000)

    def test_manifest_matrix_is_frozen(self):
        manifest=load(Path(__file__).resolve().parents[1]/'assets/manifest.json')
        self.assertEqual(manifest['workloads'],configs()); self.assertEqual(len(configs()),48)
        self.assertTrue(all(w['threads']=='auto' and w['crf']==23 for w in configs()))

class MonitorTests(unittest.TestCase):
    def test_follows_cell_and_distinguishes_flush_export_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); d=root/'P20_N'/'D01'; d.mkdir(parents=True)
            (root/'run_config.json').write_text(json.dumps({'seconds':35,'ground_repeats':3}))
            (root/'collector_state.json').write_text(json.dumps({'id':'P20_N','cell':'D01','collector_pid':999,'stage':'collecting'}))
            (d/'audit_progress.txt').write_text('frame=600\nfps=30\nprogress=continue\n')
            (d/'worker_state.json').write_text(json.dumps({'stage':'encoding','start_monotonic_ns':1_000_000_000}))
            with patch.object(monitor,'processes',return_value=([(123,d)],[])), patch.object(monitor,'alive',return_value=True), patch.object(monitor,'proc_sample',return_value=[100,100]), patch.object(monitor.time,'monotonic_ns',return_value=21_000_000_000):
                s=monitor.snapshot(root)
                self.assertEqual((s['id'],s['cell']),('P20_N','D01'))
                self.assertEqual(s['stage'],'ffmpeg_encoding'); self.assertEqual(s['estimated_remaining_s'],15)
                (d/'worker_state.json').write_text(json.dumps({'stage':'encoder_flush'}))
                s=monitor.snapshot(root)
                self.assertEqual(s['stage'],'encoder_flush'); self.assertIsNone(s['estimated_remaining_s'])
            # A real summary is written before Nsight export completes.
            (d/'summary.json').write_text('{"status":"planned_stop"}')
            with patch.object(monitor,'processes',return_value=([],[456])),patch.object(monitor,'alive',return_value=True):
                self.assertEqual(monitor.snapshot(root)['stage'],'nsight_export')
            with patch.object(monitor,'processes',return_value=([],[])),patch.object(monitor,'alive',return_value=False):
                self.assertEqual(monitor.snapshot(root)['stage'],'stopped')
                self.assertEqual(monitor.snapshot(root)['remaining_cells'],192)
                (root/'collector_state.json').write_text(json.dumps({'stage':'selection_complete','collector_pid':999}))
                self.assertEqual(monitor.snapshot(root)['stage'],'selection_complete')

if __name__=='__main__': unittest.main()
