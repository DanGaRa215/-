import unittest

from station_collapse.population import (
    CENSUS_AVAILABLE_FROM,
    census_for_base_year,
    code_in_force,
    indicator_features,
    population_features,
    previous_census,
)


class MunicipalIndicatorTest(unittest.TestCase):
    def _indicators(self):
        return {
            ("01111", 2004): {"primary_schools": 12.0, "hospitals": 3.0},
            ("01111", 2008): {"primary_schools": 10.0, "hospitals": 2.0, "clinics": 20.0},
            ("01111", 2009): {"establishments_census": 900.0},
            ("01111", 2005): {"establishments_survey": 1000.0},
        }

    def test_uses_the_latest_year_that_was_already_published(self):
        """Annual figures for year y appear during y+1, so t can see up to t-1."""
        features = indicator_features(self._indicators(), {2000: "01111"}, 2009)
        self.assertEqual(features["primary_schools"], 10.0)
        self.assertEqual(features["primary_schools_missing"], 0.0)

    def test_does_not_reach_forward_past_the_base_year(self):
        features = indicator_features(self._indicators(), {2000: "01111"}, 2006)
        self.assertEqual(features["primary_schools"], 12.0)

    def test_absent_indicator_is_flagged_rather_than_read_as_zero(self):
        features = indicator_features(self._indicators(), {2000: "01111"}, 2006)
        self.assertEqual(features["junior_high_schools"], 0.0)
        self.assertEqual(features["junior_high_schools_missing"], 1.0)

    def test_a_stale_value_is_not_carried_forward_indefinitely(self):
        sparse = {("01111", 1996): {"hospitals": 5.0}}
        features = indicator_features(sparse, {1995: "01111"}, 2010, lookback=6)
        self.assertEqual(features["hospitals_missing"], 1.0)

    def test_the_two_establishment_series_are_merged(self):
        survey = indicator_features(self._indicators(), {2000: "01111"}, 2006)
        census = indicator_features(self._indicators(), {2000: "01111"}, 2010)
        self.assertEqual(survey["establishments"], 1000.0)
        self.assertEqual(census["establishments"], 900.0)

    def test_code_in_force_takes_the_latest_snapshot_at_or_before_the_base_year(self):
        codes = {1995: "01111", 2000: "01111", 2005: "01222", 2010: "01222"}
        self.assertEqual(code_in_force(codes, 1999), "01111")
        self.assertEqual(code_in_force(codes, 2004), "01111")
        self.assertEqual(code_in_force(codes, 2007), "01222")
        self.assertIsNone(code_in_force({2005: "01222"}, 1999))


class CensusVintageTest(unittest.TestCase):
    def test_uses_the_latest_census_already_published(self):
        self.assertEqual(census_for_base_year(2011), 2010)
        self.assertEqual(census_for_base_year(2014), 2010)
        self.assertEqual(census_for_base_year(2006), 2005)

    def test_a_census_is_not_used_in_the_year_it_was_taken(self):
        """The 2010 count is published in 2011, so base year 2010 cannot see it."""
        self.assertEqual(census_for_base_year(2010), 2005)
        self.assertEqual(census_for_base_year(2005), 2000)

    def test_no_census_is_available_before_the_first_one_is_published(self):
        self.assertIsNone(census_for_base_year(1995))
        self.assertEqual(census_for_base_year(1996), 1995)

    def test_every_base_year_maps_to_a_census_no_later_than_itself(self):
        for base_year in range(1999, 2015):
            census = census_for_base_year(base_year)
            self.assertIsNotNone(census)
            self.assertLessEqual(CENSUS_AVAILABLE_FROM[census], base_year)

    def test_previous_census_steps_back_one_round(self):
        self.assertEqual(previous_census(2010), 2005)
        self.assertIsNone(previous_census(1995))


class PopulationFeatureTest(unittest.TestCase):
    def _table(self):
        return {
            ("13101", 2000): {"total": 1000.0, "young": 100.0, "working": 700.0, "elderly": 200.0},
            ("13101", 2005): {"total": 900.0, "young": 80.0, "working": 620.0, "elderly": 200.0},
            ("13101", 2010): {"total": 810.0, "young": 70.0, "working": 540.0, "elderly": 200.0},
        }

    def test_ratios_and_decline_come_from_the_usable_census(self):
        features = population_features(self._table(), "13101", 2011)
        self.assertEqual(features["pop_total"], 810.0)
        self.assertAlmostEqual(features["pop_elderly_ratio"], 200 / 810)
        self.assertAlmostEqual(features["pop_change_rate"], 810 / 900 - 1)

    def test_a_later_census_cannot_reach_an_earlier_base_year(self):
        earlier = population_features(self._table(), "13101", 2008)
        later = population_features(self._table(), "13101", 2011)
        self.assertEqual(earlier["pop_total"], 900.0)
        self.assertEqual(later["pop_total"], 810.0)
        self.assertNotEqual(earlier["pop_total"], later["pop_total"])

    def test_missing_previous_census_is_flagged_not_silently_zero(self):
        table = {("13101", 1995): {"total": 500.0, "young": 50.0, "working": 350.0, "elderly": 100.0}}
        features = population_features(table, "13101", 1999)
        self.assertEqual(features["pop_change_rate_missing"], 1.0)
        self.assertEqual(features["pop_change_rate"], 0.0)

    def test_unknown_municipality_returns_nothing(self):
        self.assertIsNone(population_features(self._table(), "99999", 2011))

    def test_change_rate_is_withheld_when_the_municipality_merged(self):
        """A merger changes the area, so the two totals are not comparable."""
        table = {
            ("01111", 2005): {"total": 900.0, "young": 80.0, "working": 620.0, "elderly": 200.0},
            ("01222", 2010): {"total": 2000.0, "young": 150.0, "working": 1250.0, "elderly": 600.0},
        }
        merged = population_features(table, {2005: "01111", 2010: "01222"}, 2011)

        self.assertEqual(merged["pop_total"], 2000.0)
        self.assertEqual(merged["pop_change_rate_missing"], 1.0)
        self.assertEqual(merged["pop_change_rate"], 0.0)

    def test_change_rate_is_used_when_the_code_is_unchanged(self):
        table = {
            ("01111", 2005): {"total": 1000.0, "young": 80.0, "working": 620.0, "elderly": 300.0},
            ("01111", 2010): {"total": 900.0, "young": 70.0, "working": 530.0, "elderly": 300.0},
        }
        stable = population_features(table, {2005: "01111", 2010: "01111"}, 2011)
        self.assertEqual(stable["pop_change_rate_missing"], 0.0)
        self.assertAlmostEqual(stable["pop_change_rate"], -0.1)

    def test_a_station_uses_the_code_in_force_at_that_census(self):
        table = {
            ("01111", 2000): {"total": 500.0, "young": 60.0, "working": 340.0, "elderly": 100.0},
            ("01222", 2010): {"total": 2000.0, "young": 150.0, "working": 1250.0, "elderly": 600.0},
        }
        codes = {2000: "01111", 2010: "01222"}
        self.assertEqual(population_features(table, codes, 2004)["pop_total"], 500.0)
        self.assertEqual(population_features(table, codes, 2011)["pop_total"], 2000.0)


if __name__ == "__main__":
    unittest.main()
