import tempfile
import unittest
from pathlib import Path

from station_collapse.contracts import validate_csv


class ContractTest(unittest.TestCase):
    def _csv(self, content: str) -> Path:
        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", delete=False
        )
        temporary.write(content)
        temporary.close()
        self.addCleanup(Path(temporary.name).unlink)
        return Path(temporary.name)

    def test_accepts_valid_prediction_contract(self):
        path = self._csv(
            "station_id,collapse_prob,pred_rank\n"
            "JRE_0001,0.9,1\n"
            "JRE_0002,0.2,2\n"
        )
        self.assertEqual(validate_csv(path, "pred"), 2)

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


if __name__ == "__main__":
    unittest.main()
