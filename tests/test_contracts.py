import tempfile
import unittest
from pathlib import Path

from station_collapse.contracts import rank_by_descending_score, validate_csv, validate_handoff


class ContractTest(unittest.TestCase):
    def _csv(self, content: str) -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", delete=False
        )
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def _station_master(self, *station_ids: str) -> Path:
        return self._csv(
            "station_id\n" + "".join(f"{station_id}\n" for station_id in station_ids)
        )

    def test_accepts_valid_prediction_contract(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0001,0.9,1\n"
            "JRE_0002,0.2,2\n"
        )
        station_master = self._station_master("JRE_0001", "JRE_0002")
        self.assertEqual(
            validate_csv(path, "pred", station_master=station_master), 2
        )

    def test_rejects_valid_subset_of_station_master(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_0001,0.9,1\n"
        )
        station_master = self._station_master("JRE_0001", "JRE_0002")
        with self.assertRaisesRegex(ValueError, "every station"):
            validate_csv(path, "pred", station_master=station_master)

    def test_rejects_duplicate_or_gapped_ranks_even_when_scores_tie(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0001,0.9,1\n"
            "JRE_0002,0.9,1\n"
        )
        station_master = self._station_master("JRE_0001", "JRE_0002")
        with self.assertRaisesRegex(ValueError, "consecutive descending"):
            validate_csv(path, "pred", station_master=station_master)

    def test_rejects_extra_column(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank,extra\nJRE_0001,0.9,1,x\n"
        )
        with self.assertRaisesRegex(ValueError, "columns must be exactly"):
            validate_csv(path, "pred")

    def test_rejects_non_positive_ranks(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_0001,0.9,0\n"
        )
        with self.assertRaisesRegex(ValueError, "positive"):
            validate_csv(path, "pred")

    def test_rejects_rank_above_row_count(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_0001,0.9,2\n"
        )
        with self.assertRaisesRegex(ValueError, "row count"):
            validate_csv(path, "pred")

    def test_rejects_rank_that_disagrees_with_descending_score(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0001,0.9,2\n"
            "JRE_0002,0.2,1\n"
        )
        with self.assertRaisesRegex(ValueError, "descending collapse_prob"):
            validate_csv(path, "pred")

    def test_accepts_tied_scores_ranked_by_station_id(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0002,0.500000,2\n"
            "JRE_0001,0.500000,1\n"
        )
        station_master = self._station_master("JRE_0001", "JRE_0002")
        self.assertEqual(
            validate_csv(path, "pred", station_master=station_master), 2
        )

    def test_rank_by_descending_score_breaks_ties_on_station_id(self):
        ranks = rank_by_descending_score(
            [("JRE_0002", 0.5), ("JRE_0001", 0.5), ("JRE_0003", 0.9)]
        )
        self.assertEqual(ranks, {"JRE_0003": 1, "JRE_0001": 2, "JRE_0002": 3})

    def test_rejects_ranks_that_do_not_start_at_one(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0001,0.9,2\n"
            "JRE_0002,0.9,2\n"
        )
        with self.assertRaisesRegex(ValueError, "start at 1"):
            validate_csv(path, "pred")

    def test_rejects_unknown_or_whitespace_station_id(self):
        unknown = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_9999,0.9,1\n"
        )
        with self.assertRaisesRegex(ValueError, "unknown station_id"):
            validate_csv(unknown, "pred")

        whitespace = self._csv(
            "station_id,collapse_prob,pred_rank\n JRE_0001,0.9,1\n"
        )
        with self.assertRaisesRegex(ValueError, "whitespace"):
            validate_csv(whitespace, "pred")

    def test_rejects_header_only_and_extra_row_cells(self):
        header_only = self._csv("station_id,collapse_prob,pred_rank\n")
        with self.assertRaisesRegex(ValueError, "at least one"):
            validate_csv(header_only, "pred")

        extra_cell = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_0001,0.9,1,extra\n"
        )
        with self.assertRaisesRegex(ValueError, "more or fewer fields"):
            validate_csv(extra_cell, "pred")

    def test_rejects_impact_components_outside_zero_to_one(self):
        path = self._csv(
            "station_id,impact_score,impact_rank,impact_life,"
            "impact_disaster,impact_logistics\n"
            "JRE_0001,0.5,1,1.1,0.4,0.3\n"
        )
        with self.assertRaisesRegex(ValueError, "impact_life must be between"):
            validate_csv(path, "impact")

    def test_handoff_requires_the_same_station_set(self):
        pred = self._csv(
            "station_id,collapse_prob,pred_rank\nJRE_0001,0.9,1\n"
        )
        impact = self._csv(
            "station_id,impact_score,impact_rank,impact_life,"
            "impact_disaster,impact_logistics\n"
            "JRE_0002,0.5,1,0.5,0.4,0.3\n"
        )
        with self.assertRaisesRegex(ValueError, "station sets differ"):
            validate_handoff(pred, impact)


if __name__ == "__main__":
    unittest.main()
