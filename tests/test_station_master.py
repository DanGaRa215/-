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

    def _text_file(self, content):
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", delete=False
        )
        temporary.write(content)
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

    def test_legacy_groups_same_physical_station_up_to_600_metres(self):
        def station(line, lon):
            return {
                "type": "Feature",
                "properties": {
                    "N02_003": line,
                    "N02_004": "東日本旅客鉄道",
                    "N02_005": "試験",
                },
                "geometry": {"type": "Point", "coordinates": [lon, 35.0]},
            }

        stations = self._geojson(
            [station("甲線", 139.0), station("乙線", 139.0055)]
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
        self.assertEqual(rows[0]["line_name"], "乙線|甲線")

    def test_id_registry_preserves_lower_id_when_old_rows_are_merged(self):
        stations = self._geojson(
            [
                {
                    "type": "Feature",
                    "properties": {
                        "N02_003": "甲線",
                        "N02_004": "東日本旅客鉄道",
                        "N02_005": "試験",
                    },
                    "geometry": {
                        "type": "Point",
                        "coordinates": [139.0, 35.0],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {
                        "N02_003": "乙線",
                        "N02_004": "東日本旅客鉄道",
                        "N02_005": "試験",
                    },
                    "geometry": {
                        "type": "Point",
                        "coordinates": [139.0055, 35.0],
                    },
                }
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
        registry = self._text_file(
            "station_id,station_name,line_name,pref,lat,lon\n"
            "JRE_0042,試験,甲線,東京都,35.0,139.0\n"
            "JRE_0043,試験,乙線,東京都,35.0,139.0055\n"
        )

        rows = build_station_master(stations, [boundaries], registry)

        self.assertEqual(rows[0]["station_id"], "JRE_0042")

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

        grouped = {}
        for row in station_rows:
            grouped.setdefault(row["station_name"], []).append(row)
        self.assertEqual(len(grouped["土合"]), 1)
        self.assertEqual(len(grouped["東京"]), 1)
        self.assertEqual(len(grouped["武蔵小杉"]), 1)
        self.assertEqual(
            grouped["東京"][0]["line_name"],
            "京葉線|東北新幹線|東北線|東海道線|総武線",
        )

    def test_historical_rider_names_have_an_explicit_disposition(self):
        root = Path(__file__).resolve().parents[1]
        with (root / "data/processed/station_master.csv").open(
            encoding="utf-8", newline=""
        ) as source:
            stations = {
                row["station_id"]: row["station_name"] for row in csv.DictReader(source)
            }
        with (root / "data/reference/historical_station_crosswalk.csv").open(
            encoding="utf-8", newline=""
        ) as source:
            crosswalk = {row["source_name"]: row for row in csv.DictReader(source)}

        official_unresolved_names = {
            "一戸", "三戸", "三才", "三沢", "上北町", "下田", "乙供", "二本木",
            "剣吉", "北長野", "厨川", "古間", "大槌", "奥中山", "妙高高原",
            "宮古", "小湊", "岩手川口", "岩手船越", "岩泉", "川尻", "御堂",
            "新井", "春日山", "沼宮内", "津軽石", "浅虫温泉", "渋民", "滝沢",
            "牟礼", "空港第２ビル", "脇野田", "金田一温泉", "関山", "陸中山田",
            "高田", "鵜住居", "黒姫", "（奥）大久保",
        }
        self.assertEqual(set(crosswalk), official_unresolved_names)
        for source_name, row in crosswalk.items():
            if row["disposition"] == "mapped_to_2019_master":
                self.assertEqual(stations.get(row["station_id"]), row["canonical_name"])
            else:
                self.assertEqual(
                    row["disposition"],
                    "excluded_not_in_2019_jr_east_master",
                    source_name,
                )
                self.assertEqual(row["station_id"], "")


if __name__ == "__main__":
    unittest.main()
