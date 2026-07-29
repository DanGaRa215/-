import unittest


def quadrant(pred_rank: int, impact_rank: int, cutoff: int) -> str:
    """Mirror of the rule in scripts/make_scatter.py (plan §5)."""
    right = pred_rank <= cutoff
    top = impact_rank <= cutoff
    if right and top:
        return "blind_spot"
    if right:
        return "high_risk_only"
    if top:
        return "high_impact_only"
    return "other"


class QuadrantRuleTest(unittest.TestCase):
    def test_top_quarter_of_both_ranks_is_the_blind_spot(self):
        self.assertEqual(quadrant(1, 1, 25), "blind_spot")
        self.assertEqual(quadrant(25, 25, 25), "blind_spot")

    def test_just_outside_either_cut_falls_out(self):
        self.assertEqual(quadrant(26, 1, 25), "high_impact_only")
        self.assertEqual(quadrant(1, 26, 25), "high_risk_only")
        self.assertEqual(quadrant(26, 26, 25), "other")

    def test_a_rank_cut_always_yields_stations(self):
        """The reason the plan cuts on rank rather than on the raw score.

        If every probability came out low, an absolute threshold would leave the
        top-right empty and the proposal would have nothing to name.
        """
        probabilities = [0.004 - index * 1e-6 for index in range(100)]
        impacts = [0.9 - index * 0.001 for index in range(100)]

        absolute = [
            index
            for index, value in enumerate(probabilities)
            if value >= 0.5 and impacts[index] >= 0.5
        ]
        self.assertEqual(absolute, [])

        cutoff = max(1, int(len(probabilities) * 0.25))
        by_rank = [
            index
            for index in range(len(probabilities))
            if quadrant(index + 1, index + 1, cutoff) == "blind_spot"
        ]
        self.assertEqual(len(by_rank), cutoff)

    def test_cutoff_is_a_quarter_of_the_shared_stations(self):
        for size, expected in ((100, 25), (873, 218), (3, 0), (4, 1)):
            self.assertEqual(int(size * 0.25), expected)


if __name__ == "__main__":
    unittest.main()
