import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from scalpkit.engines import snd, snd_runner
from scalpkit.report.chart_svg import render
from scalpkit.report.render_text import render_snd
from tests.synth import random_walk
from tests.test_snapshot import snap


class TestRunnerOnSnapshot(unittest.TestCase):
    def test_runs_on_fake_snapshot(self):
        s, cfg, fake = snap(only=["XAUUSD", "EURUSD"])
        out = Path(tempfile.mkdtemp())
        res = snd_runner.run(s, cfg, out_dir=out, charts=True)
        self.assertEqual(res["mode"], "MARKET_INTELLIGENCE")
        self.assertEqual([e["canonical"] for e in res["symbols"]], ["XAUUSD", "EURUSD"])
        for e in res["symbols"]:
            for tf, b in e["timeframes"].items():
                self.assertEqual(b["forming_dropped"], 1, tf)   # the live forming bar is never analysed
                self.assertTrue((out / "snd" / f"{e['canonical']}_{tf}.json").exists())
                ET.parse(out / "charts" / f"{e['canonical']}_{tf}.svg")  # well-formed SVG
        self.assertIn("Supply & demand zones", render_snd(res))
        self.assertEqual(fake.trading_calls, [])

    def test_result_hash_reproducible(self):
        s, cfg, _ = snap(only=["XAUUSD"])
        a = snd_runner.run(s, cfg)
        b = snd_runner.run(s, cfg)
        ha = [b_["result_hash"] for e in a["symbols"] for b_ in e["timeframes"].values()]
        hb = [b_["result_hash"] for e in b["symbols"] for b_ in e["timeframes"].values()]
        self.assertEqual(ha, hb)


class TestChart(unittest.TestCase):
    def test_chart_draws_zones_and_markers(self):
        P = snd.prepare(random_walk(500), "SYN", "M15")
        zones = snd.analyze(P)
        svg = render(P, zones, "SYN M15", bid=P.c[-1], ask=P.c[-1] + 0.1, window=500)
        ET.fromstring(svg)
        self.assertIn("Demand zone", svg)
        self.assertIn("bid ", svg)
        self.assertGreater(svg.count("<rect"), 500)  # candles + zones


class TestAnalysisRunner(unittest.TestCase):
    def test_full_analysis_on_fake_snapshot(self):
        from scalpkit.engines import analysis_runner
        s, cfg, fake = snap(only=["XAUUSD", "EURUSD", "GBPUSD"])
        out = Path(tempfile.mkdtemp())
        res = analysis_runner.run(s, cfg, out_dir=out, charts=True)
        by = {x["canonical"]: x for x in res["symbols"]}
        self.assertEqual(by["XAUUSD"]["status"], "OK")
        self.assertEqual(by["GBPUSD"]["status"], "NO_DATA")  # not on the fake broker
        for tf in ("H1", "M15", "M5"):
            ET.parse(out / "charts3" / f"XAUUSD_{tf}.svg")
            html = (out / "charts3" / f"XAUUSD_{tf}.html").read_text(encoding="utf-8")
            self.assertIn("data-layer", html)
            self.assertIn("Market Intelligence mode", html)
        self.assertTrue((out / "analysis" / "XAUUSD.json").exists())
        self.assertIn("Phase 3 analysis", analysis_runner.render_text(res))
        self.assertEqual(fake.trading_calls, [])
        again = analysis_runner.run(s, cfg)
        self.assertEqual([x.get("result_hash") for x in res["symbols"]], [x.get("result_hash") for x in again["symbols"]])
