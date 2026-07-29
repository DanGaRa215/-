import tempfile
import unittest
from pathlib import Path

from station_collapse.ridership import (
    BASE_YEARS,
    build_labels,
    build_panel,
    decode_html,
    load_passenger_records_from_csv,
    parse_passenger_html,
    yearly_totals,
)


class RidershipParserTest(unittest.TestCase):
    def _tmp(self, content: str, suffix: str = ".csv") -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=suffix, delete=False
        )
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def _bytes_tmp(self, content: bytes, suffix: str = ".html") -> Path:
        temporary = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def test_reads_total_column_of_split_layout(self):
        """The published 合計 wins, not the largest number on the row."""
        html = self._tmp(
            """
            <table>
              <tr><th>順位</th><th>駅名</th><th>1日平均</th></tr>
              <tr><th>定期外</th><th>定期</th><th>合計</th><th>前年比</th></tr>
              <tr><td>1</td><td>東京</td><td>10</td><td>20</td><td>30</td><td>△ 1.8</td></tr>
              <tr><td>八千穂</td><td>32</td><td>83</td><td>116</td></tr>
            </table>
            """,
            suffix=".html",
        )
        records, issues = parse_passenger_html(html, 2019)
        self.assertEqual(
            [(r.source_name, r.riders) for r in records], [("東京", 30), ("八千穂", 116)]
        )
        # 32 + 83 = 115 against a published 116 is ordinary rounding, not an error.
        self.assertEqual(issues, [])

    def test_reads_single_total_layout(self):
        html = self._tmp(
            """
            <table>
              <tr><th>順位</th><th>駅名</th><th>平均乗車人員</th></tr>
              <tr><td>1</td><td>新宿</td><td>756,772</td></tr>
            </table>
            <table>
              <tr><th>駅名</th><th>1日平均</th></tr>
              <tr><td>菊名</td><td>40,035</td></tr>
            </table>
            """,
            suffix=".html",
        )
        records, issues = parse_passenger_html(html, 1999)
        self.assertEqual(
            [(r.source_name, r.riders) for r in records],
            [("新宿", 756772), ("菊名", 40035)],
        )
        self.assertEqual(issues, [])

    def test_reports_split_total_mismatch_instead_of_guessing(self):
        html = self._tmp(
            """
            <table>
              <tr><th>駅名</th><th>定期外</th><th>定期</th><th>合計</th></tr>
              <tr><td>変な駅</td><td>10</td><td>20</td><td>999</td></tr>
            </table>
            """,
            suffix=".html",
        )
        records, issues = parse_passenger_html(html, 2010)
        self.assertEqual(records[0].riders, 999)
        self.assertEqual([issue.detail for issue in issues], ["split_total_mismatch"])

    def test_reports_pages_without_a_passenger_table(self):
        html = self._tmp("<html><body><p>Access Denied</p></body></html>", suffix=".html")
        records, issues = parse_passenger_html(html, 2010)
        self.assertEqual(records, [])
        self.assertEqual(
            [issue.detail for issue in issues], ["no_recognised_passenger_table"]
        )

    def test_ignores_surrounding_layout_tables(self):
        html = self._tmp(
            """
            <table><tr><td>各駅の乗車人員（2000年度）</td></tr></table>
            <table>
              <tr><th>駅名</th><th>1日平均</th></tr>
              <tr><td>菊名</td><td>40,035</td></tr>
            </table>
            <table><tr><td>｜JR東日本トップ｜サイトマップ｜</td></tr></table>
            """,
            suffix=".html",
        )
        records, _ = parse_passenger_html(html, 2000)
        self.assertEqual([(r.source_name, r.riders) for r in records], [("菊名", 40035)])

    def test_decodes_cp932_and_utf8_pages(self):
        body = "<html><head><meta charset=Shift_JIS></head><body>鶴ヶ坂</body></html>"
        self.assertIn("鶴ヶ坂", decode_html(body.encode("cp932")))
        self.assertIn("鶴ヶ坂", decode_html(body.replace("Shift_JIS", "UTF-8").encode("utf-8")))

    def test_parses_cp932_page_end_to_end(self):
        page = (
            "<html><head><meta http-equiv='Content-Type' "
            "content='text/html; charset=Shift_JIS'></head><body>"
            "<table><tr><th>駅名</th><th>1日平均</th></tr>"
            "<tr><td>鰺ケ沢</td><td>1,234</td></tr></table></body></html>"
        )
        path = self._bytes_tmp(page.encode("cp932"))
        records, issues = parse_passenger_html(path, 2005)
        self.assertEqual([(r.source_name, r.riders) for r in records], [("鰺ケ沢", 1234)])
        self.assertEqual(issues, [])


class CsvLoaderTest(unittest.TestCase):
    def test_loads_annual_csv_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "2019.csv").write_text(
                "year,rank,station,non_commuter,commuter,total,source\n"
                "2019,1,新宿,1,2,3,https://example.test/2019.html\n"
                "2019,2,東京,4,5,9,https://example.test/2019.html\n",
                encoding="utf-8",
            )
            records, issues = load_passenger_records_from_csv(root)
            self.assertEqual(
                [(record.source_name, record.riders) for record in records],
                [("新宿", 3), ("東京", 9)],
            )
            self.assertEqual(issues, [])


class PanelAndLabelTest(unittest.TestCase):
    def _tmp(self, content: str, suffix: str = ".csv") -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=suffix, delete=False
        )
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def _master(self) -> Path:
        return self._tmp(
            "station_id,station_name,line_name,pref,lat,lon\n"
            "JRE_0001,A,常磐線,福島県,35,140\n"
            "JRE_0002,B,中央本線,東京都,35,139\n"
        )

    def _panel(self, riders_by_station: dict[str, dict[int, int]]) -> list[dict]:
        rows = []
        for station_id, by_year in riders_by_station.items():
            for year in range(1999, 2020):
                value = by_year.get(year, "")
                rows.append(
                    {
                        "station_id": station_id,
                        "fiscal_year": year,
                        "riders": value,
                    }
                )
        return rows

    def test_unpublished_years_stay_empty_rather_than_zero(self):
        station_master = self._tmp(
            "station_id,station_name,line_name,pref,lat,lon\n"
            "JRE_0001,空港第2ビル,成田線,千葉県,35,140\n"
        )
        aliases = self._tmp(
            "source_name,station_id,canonical_name,note\n"
            "空港第２ビル,JRE_0001,空港第2ビル,全角数字\n"
        )
        historical = self._tmp("source_name,station_id,canonical_name,disposition,note\n")
        html = self._tmp(
            "<table><tr><th>駅名</th><th>1日平均</th></tr>"
            "<tr><td>空港第２ビル</td><td>7</td></tr></table>",
            suffix=".html",
        )
        records, _ = parse_passenger_html(html, 2019)

        panel, audit = build_panel(records, station_master, aliases, historical)

        self.assertFalse(audit)
        published = [row for row in panel if row["fiscal_year"] == 2019][0]
        unpublished = [row for row in panel if row["fiscal_year"] == 2018][0]
        self.assertEqual(published["riders"], 7)
        self.assertEqual(unpublished["riders"], "")
        self.assertEqual(unpublished["published"], 0)
        self.assertNotIn(0, [row["riders"] for row in panel])

    def test_share_collapse_label_and_disaster_flag(self):
        panel = self._panel(
            {
                "JRE_0001": {year: (100 if year == 2000 else 50) for year in range(1999, 2020)},
                "JRE_0002": {year: 100 for year in range(1999, 2020)},
            }
        )
        labels, exclusions = build_labels(
            panel, self._master(), self._tmp("line_name,note\n常磐線,test\n")
        )
        label = next(
            row
            for row in labels
            if row["station_id"] == "JRE_0001" and row["base_year"] == 2000
        )
        self.assertEqual(label["y_collapse30"], 1)
        self.assertEqual(label["disaster_flag"], 1)
        self.assertFalse(
            [
                row
                for row in exclusions
                if row["reason"] != "incomplete_share_denominator"
            ]
        )

    def test_incomplete_1999_denominator_is_excluded_from_base_years(self):
        self.assertEqual(list(BASE_YEARS), list(range(2000, 2015)))
        panel = self._panel(
            {
                "JRE_0001": {year: 100 for year in range(1999, 2020)},
                "JRE_0002": {year: 200 for year in range(1999, 2020)},
            }
        )
        labels, exclusions = build_labels(
            panel, self._master(), self._tmp("line_name,note\n")
        )
        self.assertNotIn(1999, {row["base_year"] for row in labels})
        excluded_1999 = [
            row
            for row in exclusions
            if row["base_year"] == 1999
            and row["reason"] == "incomplete_share_denominator"
        ]
        self.assertEqual(len(excluded_1999), 2)
        self.assertIn(2000, {row["base_year"] for row in labels})

    def test_station_transferred_away_is_excluded_not_labelled_as_collapse(self):
        """A station that leaves JR East stops being published.

        Filling those years with zero would label every transferred station as a
        collapse, so every window that touches the gap must be dropped instead.
        """
        transferred = {year: 500 for year in range(1999, 2010)}
        panel = self._panel(
            {
                "JRE_0001": transferred,
                "JRE_0002": {year: 100 for year in range(1999, 2020)},
            }
        )
        labels, exclusions = build_labels(panel, self._master(), self._tmp("line_name,note\n"))

        labelled_years = {
            row["base_year"] for row in labels if row["station_id"] == "JRE_0001"
        }
        self.assertEqual(labelled_years, {2000, 2001, 2002, 2003, 2004})
        dropped = {
            row["base_year"]
            for row in exclusions
            if row["station_id"] == "JRE_0001"
            and row["reason"] == "missing_riders_in_label_window"
        }
        self.assertEqual(dropped, set(range(2005, 2015)))
        self.assertNotIn(1, [row["y_collapse30"] for row in labels if row["station_id"] == "JRE_0001"])

    def test_suspended_years_drop_every_window_that_touches_them(self):
        riders = {year: 100 for year in range(1999, 2020)}
        del riders[2011]
        panel = self._panel(
            {
                "JRE_0001": riders,
                "JRE_0002": {year: 100 for year in range(1999, 2020)},
            }
        )
        labels, exclusions = build_labels(panel, self._master(), self._tmp("line_name,note\n"))
        affected = {
            row["base_year"]
            for row in exclusions
            if row["station_id"] == "JRE_0001"
            and row["reason"] == "missing_riders_in_label_window"
        }
        self.assertEqual(affected, set(range(2006, 2012)))
        self.assertFalse(
            {row["base_year"] for row in labels if row["station_id"] == "JRE_0001"}
            & affected
        )

    def test_yearly_totals_expose_changing_denominator(self):
        panel = self._panel(
            {
                "JRE_0001": {1999: 10},
                "JRE_0002": {1999: 20, 2000: 30},
            }
        )
        totals = yearly_totals(panel)
        self.assertEqual(totals[1999], {"published_stations": 2, "total_riders": 30})
        self.assertEqual(totals[2000], {"published_stations": 1, "total_riders": 30})


if __name__ == "__main__":
    unittest.main()
