import tempfile
import unittest
from pathlib import Path

from station_collapse.features import (
    EARLY_DETECTION_BAND,
    build_feature_rows,
    load_panel,
    utilisation_features,
)


class FeatureTest(unittest.TestCase):
    def _tmp(self, content: str, suffix: str = ".csv") -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=suffix, delete=False
        )
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def _panel_csv(self, rows: list[tuple[str, int, object]]) -> Path:
        body = "station_id,station_name,fiscal_year,riders,published,missing_reason,source_url\n"
        for station_id, year, riders in rows:
            published = 0 if riders == "" else 1
            body += f"{station_id},X,{year},{riders},{published},,\n"
        return self._tmp(body)

    def test_unpublished_years_are_absent_not_zero(self):
        path = self._panel_csv([("JRE_0001", 2000, 10), ("JRE_0001", 2001, "")])
        series = load_panel(path)
        self.assertEqual(series["JRE_0001"], {2000: 10})

    def test_returns_none_when_history_is_short(self):
        by_year = {2003: 100, 2004: 100}
        totals = {year: 1000 for year in range(1999, 2020)}
        self.assertIsNone(utilisation_features(by_year, totals, 2004))

    def test_features_use_no_data_after_the_base_year(self):
        """A change after t must not move any feature computed at t."""
        totals = {year: 10_000 for year in range(1999, 2020)}
        history = {2001: 100, 2002: 100, 2003: 100, 2004: 100}
        before = utilisation_features(dict(history), totals, 2004)
        after = utilisation_features({**history, 2005: 1, 2006: 1}, totals, 2004)
        self.assertEqual(before, after)

    def test_flat_station_is_flagged_for_early_detection(self):
        totals = {year: 10_000 for year in range(1999, 2020)}
        flat = utilisation_features({2001: 100, 2002: 101, 2003: 99, 2004: 102}, totals, 2004)
        self.assertEqual(flat["is_early_detection"], 1.0)
        self.assertLessEqual(abs(flat["change_rate_3y"]), EARLY_DETECTION_BAND)

    def test_declining_station_is_not_flagged_for_early_detection(self):
        totals = {year: 10_000 for year in range(1999, 2020)}
        falling = utilisation_features({2001: 100, 2002: 90, 2003: 80, 2004: 70}, totals, 2004)
        self.assertEqual(falling["is_early_detection"], 0.0)
        self.assertEqual(falling["decline_streak"], 3.0)
        self.assertLess(falling["riders_trend3"], 0)

    def test_growing_station_has_positive_trend_and_no_streak(self):
        totals = {year: 10_000 for year in range(1999, 2020)}
        rising = utilisation_features({2001: 70, 2002: 80, 2003: 90, 2004: 100}, totals, 2004)
        self.assertGreater(rising["riders_trend3"], 0)
        self.assertEqual(rising["decline_streak"], 0.0)

    def test_build_rows_skips_stations_without_enough_history(self):
        panel = self._panel_csv(
            [("JRE_0001", year, 100) for year in range(1999, 2006)]
            + [("JRE_0002", 2005, 100)]
        )
        master = self._tmp(
            "station_id,station_name,line_name,pref,lat,lon\n"
            "JRE_0001,A,中央本線|山手線,東京都,35,139\n"
            "JRE_0002,B,中央本線,東京都,35,139\n"
        )
        rows, skipped = build_feature_rows(panel, master, [2004, 2005])

        self.assertEqual({row["station_id"] for row in rows}, {"JRE_0001"})
        self.assertEqual(rows[0]["line_count"], 2.0)
        self.assertEqual(
            {(row["station_id"], row["base_year"]) for row in skipped},
            {("JRE_0002", 2004), ("JRE_0002", 2005)},
        )

    def test_include_all_stations_uses_absent_utilisation_when_history_is_short(self):
        panel = self._panel_csv(
            [("JRE_0001", year, 100) for year in range(1999, 2006)]
            + [("JRE_0002", 2005, 100)]
        )
        master = self._tmp(
            "station_id,station_name,line_name,pref,lat,lon\n"
            "JRE_0001,A,中央本線,東京都,35,139\n"
            "JRE_0002,B,中央本線,東京都,35,139\n"
        )
        rows, skipped = build_feature_rows(
            panel,
            master,
            [2004],
            include_all_stations=True,
            allow_missing_utilisation=True,
        )

        self.assertEqual({row["station_id"] for row in rows}, {"JRE_0001", "JRE_0002"})
        self.assertEqual(skipped, [])
        absent = next(row for row in rows if row["station_id"] == "JRE_0002")
        self.assertEqual(absent["riders_t"], 0.0)
        self.assertEqual(absent["is_early_detection"], 0.0)


if __name__ == "__main__":
    unittest.main()
