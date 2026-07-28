import tempfile
import unittest
from pathlib import Path

from station_collapse.geography import build_geography_features


class GeographyTest(unittest.TestCase):
    def _master(self, rows: str) -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".csv", delete=False
        )
        temporary.write("station_id,station_name,line_name,pref,lat,lon\n" + rows)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def test_next_station_uses_a_neighbour_on_the_same_line(self):
        master = self._master(
            "JRE_0001,A,山手線,東京都,35.6800,139.7670\n"
            "JRE_0002,B,山手線,東京都,35.6900,139.7670\n"
            "JRE_0003,東京,山手線|中央本線,東京都,35.6812,139.7671\n"
            # Same coordinates as A but on a different line: must be ignored.
            "JRE_0004,C,常磐線,東京都,35.6801,139.7670\n"
        )
        rows = {row["station_id"]: row for row in build_geography_features(master)}

        self.assertAlmostEqual(rows["JRE_0001"]["next_station_m"], 138.0, delta=40)
        self.assertEqual(rows["JRE_0001"]["next_station_missing"], 0.0)

    def test_isolated_station_is_flagged_not_given_a_made_up_distance(self):
        master = self._master(
            "JRE_0001,A,只見線,福島県,37.0,139.5\n"
            "JRE_0002,B,山手線,東京都,35.68,139.767\n"
        )
        rows = {row["station_id"]: row for row in build_geography_features(master)}
        self.assertEqual(rows["JRE_0001"]["next_station_missing"], 1.0)
        self.assertEqual(rows["JRE_0001"]["next_station_m"], 0.0)

    def test_distance_to_tokyo_grows_with_real_separation(self):
        master = self._master(
            "JRE_0001,東京,山手線,東京都,35.6812,139.7671\n"
            "JRE_0002,横浜,東海道本線,神奈川県,35.4657,139.6222\n"
            "JRE_0003,青森,奥羽本線,青森県,40.8280,140.7340\n"
        )
        rows = {row["station_id"]: row for row in build_geography_features(master)}

        self.assertAlmostEqual(rows["JRE_0001"]["distance_to_tokyo_km"], 0.0, places=3)
        self.assertAlmostEqual(rows["JRE_0002"]["distance_to_tokyo_km"], 27.0, delta=4)
        self.assertGreater(rows["JRE_0003"]["distance_to_tokyo_km"], 550)

    def test_distance_to_centre_uses_the_stations_own_prefecture(self):
        master = self._master(
            "JRE_0001,青森,奥羽本線,青森県,40.8280,140.7340\n"
            "JRE_0002,弘前,奥羽本線,青森県,40.6030,140.4730\n"
            "JRE_0003,東京,山手線,東京都,35.6812,139.7671\n"
        )
        rows = {row["station_id"]: row for row in build_geography_features(master)}
        self.assertAlmostEqual(rows["JRE_0001"]["distance_to_centre_km"], 0.0, places=3)
        self.assertAlmostEqual(rows["JRE_0002"]["distance_to_centre_km"], 34.0, delta=6)


if __name__ == "__main__":
    unittest.main()
