import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from station_collapse.contracts import validate_csv
from station_collapse.impact import (
    IMPACT_INPUT_COLUMNS,
    _largest_eigenvector,
    build_impact_scores,
    compare_upper_right_quadrants,
    write_impact_csv,
)


class ImpactScoreTest(unittest.TestCase):
    def _indicator(self, station_id, level, **overrides):
        patterns = (
            {
                "has_alternative_bus": 1,
                "has_parallel_road": 1,
                "parallel_road_crosses_hazard_zone": 0,
                "has_emergency_transport_road_connection": 0,
                "distance_to_parallel_road_m": 100,
                "has_freight_service": 0,
                "has_freight_or_port_connection": 0,
                "truck_substitution_possible": 1,
            },
            {
                "has_alternative_bus": 1,
                "has_parallel_road": 1,
                "parallel_road_crosses_hazard_zone": 0,
                "has_emergency_transport_road_connection": 1,
                "distance_to_parallel_road_m": 400,
                "has_freight_service": 0,
                "has_freight_or_port_connection": 1,
                "truck_substitution_possible": 1,
            },
            {
                "has_alternative_bus": 0,
                "has_parallel_road": 1,
                "parallel_road_crosses_hazard_zone": 1,
                "has_emergency_transport_road_connection": 0,
                "distance_to_parallel_road_m": 600,
                "has_freight_service": 1,
                "has_freight_or_port_connection": 0,
                "truck_substitution_possible": 0,
            },
            {
                "has_alternative_bus": 0,
                "has_parallel_road": 0,
                "parallel_road_crosses_hazard_zone": 1,
                "has_emergency_transport_road_connection": 1,
                "distance_to_parallel_road_m": "",
                "has_freight_service": 1,
                "has_freight_or_port_connection": 1,
                "truck_substitution_possible": 0,
            },
        )
        row = {
            "station_id": station_id,
            "elderly_population_1km": level * 10,
            "student_population_1km": level * 20,
            "next_station_distance_m": level * 1000,
            "evacuation_shelter_count_1km": level,
            "hospital_count_1km": level * 2,
            "administrative_facility_count_1km": level * 3,
            **patterns[level],
        }
        row.update(overrides)
        self.assertEqual(set(row), set(IMPACT_INPUT_COLUMNS))
        return row

    def _rows(self):
        return [
            self._indicator("JRE_0001", 0),
            self._indicator("JRE_0002", 1),
            self._indicator("JRE_0003", 2),
            self._indicator("JRE_0004", 3),
        ]

    @staticmethod
    def _by_id(rows):
        return {row["station_id"]: row for row in rows}

    def test_primary_score_uses_oriented_category_means(self):
        result = build_impact_scores(
            self._rows(),
            expected_station_ids=[f"JRE_{number:04d}" for number in range(1, 5)],
        )
        rows = self._by_id(result.simple_rows)

        self.assertEqual(rows["JRE_0001"]["impact_life"], 0)
        self.assertEqual(rows["JRE_0001"]["impact_disaster"], 0)
        self.assertEqual(rows["JRE_0001"]["impact_logistics"], 0)
        self.assertEqual(rows["JRE_0001"]["impact_score"], 0)
        self.assertEqual(rows["JRE_0004"]["impact_life"], 1)
        self.assertEqual(rows["JRE_0004"]["impact_disaster"], 1)
        self.assertEqual(rows["JRE_0004"]["impact_logistics"], 1)
        self.assertEqual(rows["JRE_0004"]["impact_score"], 1)
        self.assertEqual(rows["JRE_0004"]["impact_rank"], 1)

    def test_three_facility_counts_form_one_disaster_item(self):
        rows = self._rows()
        rows[0].update(
            {
                "evacuation_shelter_count_1km": 30,
                "hospital_count_1km": 30,
                "administrative_facility_count_1km": 30,
            }
        )

        target = self._by_id(build_impact_scores(rows).simple_rows)["JRE_0001"]

        self.assertAlmostEqual(target["impact_disaster"], 0.2)
        self.assertAlmostEqual(target["impact_score"], 0.2 / 3)

    def test_route_independence_threshold_is_strictly_over_500_metres(self):
        at_threshold = self._rows()
        over_threshold = self._rows()
        at_threshold[1]["distance_to_parallel_road_m"] = 500
        over_threshold[1]["distance_to_parallel_road_m"] = 500.001

        score_at = self._by_id(build_impact_scores(at_threshold).simple_rows)[
            "JRE_0002"
        ]
        score_over = self._by_id(build_impact_scores(over_threshold).simple_rows)[
            "JRE_0002"
        ]

        self.assertAlmostEqual(
            score_over["impact_disaster"] - score_at["impact_disaster"], 0.2
        )

    def test_no_parallel_road_uses_empty_distance_and_is_independent(self):
        result = self._by_id(build_impact_scores(self._rows()).simple_rows)
        self.assertEqual(result["JRE_0004"]["impact_disaster"], 1)

        for invalid_distance in (0, 501):
            with self.subTest(invalid_distance=invalid_distance):
                rows = self._rows()
                rows[3]["distance_to_parallel_road_m"] = invalid_distance
                with self.assertRaisesRegex(ValueError, "must be empty"):
                    build_impact_scores(rows)

        rows = self._rows()
        rows[0]["distance_to_parallel_road_m"] = ""
        with self.assertRaisesRegex(ValueError, "finite non-negative"):
            build_impact_scores(rows)

    def test_pca_is_separate_bounded_and_oriented_to_higher_impact(self):
        result = build_impact_scores(self._rows())
        pca = self._by_id(result.pca_rows)

        self.assertEqual(pca["JRE_0001"]["impact_score"], 0)
        self.assertEqual(pca["JRE_0004"]["impact_score"], 1)
        self.assertEqual(pca["JRE_0004"]["impact_rank"], 1)
        self.assertTrue(
            all(0 <= float(row["impact_score"]) <= 1 for row in result.pca_rows)
        )
        self.assertEqual(
            [row["impact_life"] for row in result.simple_rows],
            [row["impact_life"] for row in result.pca_rows],
        )
        self.assertTrue(all(loading >= 0 for loading in result.pca_loadings))
        self.assertGreater(result.pca_explained_variance_ratio, 0)

    def test_output_is_independent_of_input_row_order(self):
        forward = build_impact_scores(self._rows())
        reverse = build_impact_scores(reversed(self._rows()))
        self.assertEqual(forward, reverse)

    def test_equal_scores_use_station_id_as_deterministic_tie_breaker(self):
        rows = [
            self._indicator("JRE_0001", 0),
            self._indicator("JRE_0002", 1),
            self._indicator("JRE_0003", 1),
            self._indicator("JRE_0004", 2),
            self._indicator("JRE_0005", 3),
        ]

        result = self._by_id(build_impact_scores(reversed(rows)).simple_rows)

        self.assertEqual(
            result["JRE_0002"]["impact_score"],
            result["JRE_0003"]["impact_score"],
        )
        self.assertEqual(
            result["JRE_0003"]["impact_rank"],
            result["JRE_0002"]["impact_rank"] + 1,
        )

    def test_rejects_invalid_binary_values(self):
        for invalid in (-1, 0.5, 2, "False", "", "0.5"):
            with self.subTest(invalid=invalid):
                rows = self._rows()
                rows[0]["has_alternative_bus"] = invalid
                with self.assertRaisesRegex(ValueError, "exactly 0 or 1"):
                    build_impact_scores(rows)

    def test_rejects_negative_nonfinite_and_missing_values(self):
        for invalid in (-1, float("nan"), float("inf"), ""):
            with self.subTest(invalid=invalid):
                rows = self._rows()
                rows[0]["elderly_population_1km"] = invalid
                with self.assertRaisesRegex(ValueError, "finite non-negative"):
                    build_impact_scores(rows)

        rows = self._rows()
        del rows[0]["student_population_1km"]
        with self.assertRaisesRegex(ValueError, "columns do not match"):
            build_impact_scores(rows)

    def test_rejects_duplicate_and_incomplete_station_sets(self):
        duplicate = self._rows()
        duplicate[1]["station_id"] = duplicate[0]["station_id"]
        with self.assertRaisesRegex(ValueError, "duplicate station_id"):
            build_impact_scores(duplicate)

        with self.assertRaisesRegex(ValueError, "must exactly match"):
            build_impact_scores(
                self._rows(), expected_station_ids=["JRE_0001", "JRE_9999"]
            )

        for invalid in (None, 1, ""):
            with self.subTest(station_id=invalid):
                rows = self._rows()
                rows[0]["station_id"] = invalid
                with self.assertRaisesRegex(ValueError, "non-empty string"):
                    build_impact_scores(rows)

    def test_rejects_empty_singleton_and_constant_continuous_input(self):
        with self.assertRaisesRegex(ValueError, "at least two"):
            build_impact_scores([])
        with self.assertRaisesRegex(ValueError, "at least two"):
            build_impact_scores([self._indicator("JRE_0001", 0)])

        rows = self._rows()
        for row in rows:
            row["next_station_distance_m"] = 100
        with self.assertRaisesRegex(ValueError, "constant"):
            build_impact_scores(rows)

    def test_rejects_non_unique_first_principal_component(self):
        with self.assertRaisesRegex(ValueError, "not unique"):
            _largest_eigenvector(
                (
                    (1.0, 0.0, 0.0),
                    (0.0, 1.0, 0.0),
                    (0.0, 0.0, 0.5),
                )
            )

    def test_writes_fixed_contract_and_refuses_overwrite(self):
        result = build_impact_scores(self._rows())
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        output = Path(temporary_directory.name) / "impact.csv"
        station_master = Path(temporary_directory.name) / "stations.csv"
        with station_master.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=("station_id",))
            writer.writeheader()
            writer.writerows(
                {"station_id": f"JRE_{number:04d}"} for number in range(1, 5)
            )

        self.assertEqual(write_impact_csv(result.simple_rows, output), 4)
        self.assertEqual(
            validate_csv(output, "impact", station_master=station_master), 4
        )
        with output.open(encoding="utf-8", newline="") as source:
            self.assertEqual(
                tuple(csv.DictReader(source).fieldnames or ()),
                (
                    "station_id",
                    "impact_score",
                    "impact_rank",
                    "impact_life",
                    "impact_disaster",
                    "impact_logistics",
                ),
            )
        with self.assertRaises(FileExistsError):
            write_impact_csv(result.simple_rows, output)

    def test_invalid_output_is_rejected_before_a_file_is_created(self):
        result = build_impact_scores(self._rows())
        invalid = [dict(row) for row in result.simple_rows]
        invalid[0]["impact_life"] = float("nan")
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        output = Path(temporary_directory.name) / "impact.csv"

        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            write_impact_csv(invalid, output)

        self.assertFalse(output.exists())

    def test_build_cli_validates_station_coverage_and_both_outputs(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        directory = Path(temporary_directory.name)
        stations = directory / "stations.csv"
        indicators = directory / "indicators.csv"
        primary = directory / "impact.csv"
        pca = directory / "impact_pca.csv"
        with stations.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=("station_id",))
            writer.writeheader()
            writer.writerows(
                {"station_id": f"JRE_{number:04d}"} for number in range(1, 5)
            )
        with indicators.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=IMPACT_INPUT_COLUMNS)
            writer.writeheader()
            writer.writerows(self._rows())

        root = Path(__file__).resolve().parents[1]
        command = (
            sys.executable,
            str(root / "scripts/build_impact.py"),
            "--stations",
            str(stations),
            "--indicators",
            str(indicators),
            "--output",
            str(primary),
            "--pca-output",
            str(pca),
        )
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

        completed = subprocess.run(
            command,
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            validate_csv(primary, "impact", station_master=stations), 4
        )
        self.assertEqual(validate_csv(pca, "impact", station_master=stations), 4)
        repeated = subprocess.run(
            command,
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(repeated.returncode, 0)
        self.assertIn("already exists", repeated.stderr)

    def test_build_cli_leaves_no_partial_outputs_on_invalid_input(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        directory = Path(temporary_directory.name)
        stations = directory / "stations.csv"
        indicators = directory / "indicators.csv"
        primary = directory / "impact.csv"
        pca = directory / "impact_pca.csv"
        with stations.open("w", encoding="utf-8", newline="") as destination:
            destination.write("station_id\nJRE_0001\nJRE_0002\n")
        with indicators.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=IMPACT_INPUT_COLUMNS)
            writer.writeheader()
            writer.writerow(self._indicator("JRE_0001", 0))

        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            (
                sys.executable,
                str(root / "scripts/build_impact.py"),
                "--stations",
                str(stations),
                "--indicators",
                str(indicators),
                "--output",
                str(primary),
                "--pca-output",
                str(pca),
            ),
            cwd=root,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(primary.exists())
        self.assertFalse(pca.exists())


class QuadrantComparisonTest(unittest.TestCase):
    def test_compares_partial_overlap_with_same_top_quarter_rule(self):
        station_ids = [f"JRE_{number:04d}" for number in range(1, 9)]
        predictions = [
            {
                "station_id": station_id,
                "collapse_prob": 1 - rank / 10,
                "pred_rank": rank,
            }
            for rank, station_id in enumerate(station_ids, start=1)
        ]
        simple_order = [station_ids[0], station_ids[2], *station_ids[1:2], *station_ids[3:]]
        pca_order = [station_ids[1], station_ids[3], station_ids[0], station_ids[2], *station_ids[4:]]
        simple = [
            {
                "station_id": station_id,
                "impact_score": 1 - rank / 10,
                "impact_rank": rank,
            }
            for rank, station_id in enumerate(simple_order, start=1)
        ]
        pca = [
            {
                "station_id": station_id,
                "impact_score": 1 - rank / 10,
                "impact_rank": rank,
            }
            for rank, station_id in enumerate(pca_order, start=1)
        ]

        comparison = compare_upper_right_quadrants(predictions, simple, pca)

        self.assertEqual(comparison.rank_cutoff, 2)
        self.assertEqual(comparison.simple_station_ids, ("JRE_0001",))
        self.assertEqual(comparison.pca_station_ids, ("JRE_0002",))
        self.assertEqual(comparison.overlap_count, 0)
        self.assertEqual(comparison.union_count, 2)
        self.assertEqual(comparison.jaccard, 0)

    def test_rejects_mismatched_station_sets(self):
        with self.assertRaisesRegex(ValueError, "must match exactly"):
            compare_upper_right_quadrants(
                [
                    {
                        "station_id": "JRE_0001",
                        "collapse_prob": 0.9,
                        "pred_rank": 1,
                    }
                ],
                [
                    {
                        "station_id": "JRE_0001",
                        "impact_score": 0.9,
                        "impact_rank": 1,
                    }
                ],
                [
                    {
                        "station_id": "JRE_0002",
                        "impact_score": 0.9,
                        "impact_rank": 1,
                    }
                ],
            )

    def test_rejects_rank_inconsistent_with_descending_score(self):
        station_ids = [f"JRE_{number:04d}" for number in range(1, 5)]
        predictions = [
            {
                "station_id": station_id,
                "collapse_prob": 1 - rank / 10,
                "pred_rank": 1,
            }
            for rank, station_id in enumerate(station_ids, start=1)
        ]
        impacts = [
            {
                "station_id": station_id,
                "impact_score": 1 - rank / 10,
                "impact_rank": rank,
            }
            for rank, station_id in enumerate(station_ids, start=1)
        ]

        with self.assertRaisesRegex(ValueError, "inconsistent with descending"):
            compare_upper_right_quadrants(predictions, impacts, impacts)


if __name__ == "__main__":
    unittest.main()
