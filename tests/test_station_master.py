import csv
import json
import tempfile
import unittest
from pathlib import Path

from station_collapse.station_master import build_station_master


class StationMasterTest(unittest.TestCase):
    def _geojson(self, features):
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", delete=False
        )
        json.dump({"type": "FeatureCollection", "features": features}, temporary)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def test_groups_multiple_lines_at_one_physical_station(self):
        def station(line, coordinates):
            return {
                "type": "Feature",
                "properties": {
                    "N02_003": line,
                    "N02_004": "東日本旅客鉄道",
                    "N02_005": "試験",
                    "N02_005c": "001",
                    "N02_005g": "001",
                },
                "geometry": {"type": "LineString", "coordinates": coordinates},
            }

        stations = self._geojson(
            [
                station("甲線", [[139.0, 35.0], [139.001, 35.0]]),
                station("乙線", [[139.0, 35.0], [139.0, 35.001]]),
            ]
        )
        boundaries = self._geojson(
            [
                {
                    "type": "Feature",
                    "properties": {"N03_001": "東京都"},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [138.0, 34.0],
                                [140.0, 34.0],
                                [140.0, 36.0],
                                [138.0, 36.0],
                                [138.0, 34.0],
                            ]
                        ],
                    },
                }
            ]
        )

        rows = build_station_master(stations, [boundaries])

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["station_id"], "JRE_0001")
        self.assertEqual(rows[0]["line_name"], "乙線|甲線")
        self.assertEqual(rows[0]["pref"], "東京都")

    def test_committed_aliases_reference_the_station_master(self):
        root = Path(__file__).resolve().parents[1]
        with (root / "data/processed/station_master.csv").open(
            encoding="utf-8", newline=""
        ) as source:
            station_rows = list(csv.DictReader(source))
            stations = {row["station_id"]: row["station_name"] for row in station_rows}
        with (root / "data/reference/station_name_aliases.csv").open(
            encoding="utf-8", newline=""
        ) as source:
            aliases = list(csv.DictReader(source))

        self.assertEqual(len({row["source_name"] for row in aliases}), len(aliases))
        for alias in aliases:
            self.assertEqual(
                stations.get(alias["station_id"]),
                alias["canonical_name"],
                alias["source_name"],
            )

        station_names = set(stations.values())
        self.assertIn("佐貫", station_names)
        self.assertNotIn("高輪ゲートウェイ", station_names)


if __name__ == "__main__":
    unittest.main()
