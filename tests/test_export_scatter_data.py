import json
import unittest
from pathlib import Path

from scripts.export_scatter_data import build_scatter_payload

ROOT = Path(__file__).resolve().parents[1]


class ExportScatterDataTest(unittest.TestCase):
    def test_payload_matches_handoff_station_count(self):
        payload = build_scatter_payload(
            ROOT / "data/processed/pred.csv",
            ROOT / "data/processed/impact.csv",
            ROOT / "data/processed/station_master.csv",
        )
        self.assertEqual(payload["meta"]["station_count"], 1658)
        self.assertEqual(payload["meta"]["rank_cutoff"], 414)
        self.assertEqual(len(payload["points"]), 1658)
        self.assertGreater(payload["meta"]["blind_spot_count"], 0)
        sample = payload["points"][0]
        self.assertIn("lat", sample)
        self.assertIn("lon", sample)
        self.assertIsNotNone(sample["lat"])
        blind_ids = {row["station_id"] for row in payload["blind_spots"]}
        for point in payload["points"]:
            if point["is_blind_spot"]:
                self.assertIn(point["station_id"], blind_ids)

    def test_blind_spots_match_report_csv(self):
        import csv

        payload = build_scatter_payload(
            ROOT / "data/processed/pred.csv",
            ROOT / "data/processed/impact.csv",
            ROOT / "data/processed/station_master.csv",
        )
        report_path = ROOT / "artifacts/reports/blind_spot_stations.csv"
        if not report_path.exists():
            self.skipTest("blind_spot_stations.csv not generated yet")
        with report_path.open(encoding="utf-8-sig", newline="") as source:
            reported = {row["station_id"] for row in csv.DictReader(source)}
        exported = {row["station_id"] for row in payload["blind_spots"]}
        self.assertEqual(reported, exported)


if __name__ == "__main__":
    unittest.main()
