import unittest

try:
    import numpy as np

    HAS_NUMPY = True
except ImportError:  # pragma: no cover - modelling extras are optional
    HAS_NUMPY = False

from station_collapse.modeling import (
    CandidateResult,
    build_datasets,
    recall_at_k,
    select_main_table,
    trend_rule_scores,
)

if HAS_NUMPY:
    from station_collapse.modeling import _balance_by_repetition


def _result(
    name: str,
    family: str,
    pr_auc: float,
    selection_pr_auc: float | None = None,
) -> CandidateResult:
    return CandidateResult(
        name=name, family=family, pr_auc=pr_auc, recall_at_k=0.0, hits_at_k=0,
        roc_auc=0.0, accuracy=0.0, fit_seconds=0.0, predict_seconds=0.0,
        selection_pr_auc=(
            pr_auc if selection_pr_auc is None else selection_pr_auc
        ),
    )


@unittest.skipUnless(HAS_NUMPY, "numpy is required for the modelling helpers")
class ModelingTest(unittest.TestCase):
    def _rows(self):
        rows = []
        for index, (station, year, trend, early) in enumerate(
            [
                ("JRE_0001", 2005, -0.5, 0.0),
                ("JRE_0002", 2005, 0.1, 1.0),
                ("JRE_0003", 2010, -0.2, 1.0),
                ("JRE_0004", 2011, -0.3, 0.0),
                ("JRE_0005", 2013, -0.9, 0.0),
                ("JRE_0006", 2013, 0.4, 1.0),
            ]
        ):
            rows.append(
                {
                    "station_id": station,
                    "base_year": year,
                    "riders_trend3": trend,
                    "riders_t": 100.0 + index,
                    "is_early_detection": early,
                }
            )
        return rows

    def _labels(self):
        return {
            ("JRE_0001", 2005): {"y_collapse30": "1", "split": "train"},
            ("JRE_0002", 2005): {"y_collapse30": "0", "split": "train"},
            ("JRE_0003", 2010): {"y_collapse30": "1", "split": "tune_search"},
            ("JRE_0004", 2011): {"y_collapse30": "0", "split": "tune_select"},
            ("JRE_0005", 2013): {"y_collapse30": "1", "split": "eval"},
            ("JRE_0006", 2013): {"y_collapse30": "0", "split": "eval"},
        }

    def test_datasets_are_split_by_base_year_not_at_random(self):
        datasets = build_datasets(
            self._rows(), self._labels(), ["riders_t", "riders_trend3"]
        )
        self.assertEqual(datasets["train"].base_years, [2005, 2005])
        self.assertEqual(datasets["eval"].base_years, [2013, 2013])
        self.assertEqual(datasets["tune_select"].station_ids, ["JRE_0004"])
        # No station-year appears in more than one split.
        seen = [
            (station, year)
            for dataset in datasets.values()
            for station, year in zip(dataset.station_ids, dataset.base_years)
        ]
        self.assertEqual(len(seen), len(set(seen)))

    def test_trend_rule_ranks_the_steepest_decline_first(self):
        datasets = build_datasets(
            self._rows(), self._labels(), ["riders_t", "riders_trend3"]
        )
        evaluation = datasets["eval"]
        scores = trend_rule_scores(evaluation)
        best = evaluation.station_ids[int(np.argmax(scores))]
        self.assertEqual(best, "JRE_0005")

    def test_recall_at_k_counts_positives_inside_the_top_k(self):
        y = np.array([1, 0, 1, 0, 1])
        scores = np.array([0.9, 0.8, 0.7, 0.6, 0.1])
        recall, hits = recall_at_k(y, scores, k=3)
        self.assertEqual(hits, 2)
        self.assertAlmostEqual(recall, 2 / 3)

    def test_recall_at_k_is_zero_without_positives(self):
        self.assertEqual(recall_at_k(np.zeros(4, dtype=int), np.arange(4.0), k=2), (0.0, 0))

    def test_balancing_only_repeats_existing_rows(self):
        """The minority class is duplicated, never interpolated."""
        X = np.array([[0.0], [1.0], [2.0], [3.0], [4.0], [5.0]])
        y = np.array([0, 0, 0, 0, 0, 1])
        balanced_X, balanced_y, repeat = _balance_by_repetition(X, y)

        self.assertEqual(repeat, 5)
        self.assertEqual(int((balanced_y == 1).sum()), 5)
        original = {tuple(row) for row in X}
        self.assertTrue({tuple(row) for row in balanced_X} <= original)

    def test_balancing_leaves_a_single_class_untouched(self):
        X = np.array([[0.0], [1.0]])
        y = np.array([0, 0])
        balanced_X, balanced_y, repeat = _balance_by_repetition(X, y)
        self.assertEqual(repeat, 1)
        self.assertEqual(len(balanced_y), 2)

    def test_main_table_takes_the_best_of_each_family(self):
        results = [
            _result("trend_rule", "baseline", 0.10),
            _result("logreg_l1", "linear", 0.20),
            _result("logreg_l2", "linear", 0.30),
            _result("random_forest", "tree", 0.25),
            _result("lightgbm", "tree", 0.40),
            _result("rbf_svm", "other", 0.15),
            _result("mlp", "other", 0.35),
        ]
        table = select_main_table(results)
        self.assertEqual(table["model0_trend_rule"].name, "trend_rule")
        self.assertEqual(table["model1_best_linear"].name, "logreg_l2")
        self.assertEqual(table["model2_best_tree"].name, "lightgbm")
        self.assertEqual(table["model3_best_other"].name, "mlp")

    def test_main_table_uses_tune_select_not_eval_score(self):
        results = [
            _result("random_forest", "tree", pr_auc=0.90, selection_pr_auc=0.20),
            _result("extra_trees", "tree", pr_auc=0.30, selection_pr_auc=0.40),
        ]
        table = select_main_table(results)
        self.assertEqual(table["model2_best_tree"].name, "extra_trees")

    def test_main_tree_excludes_model_without_impurity_importance(self):
        results = [
            _result(
                "hist_gradient_boosting",
                "tree",
                pr_auc=0.90,
                selection_pr_auc=0.80,
            ),
            _result(
                "lightgbm", "tree", pr_auc=0.30, selection_pr_auc=0.40
            ),
        ]
        table = select_main_table(results)
        self.assertEqual(table["model2_best_tree"].name, "lightgbm")

    def test_search_returns_nothing_when_the_tuning_split_has_one_class(self):
        """Without both classes there is no signal to pick parameters from."""
        from station_collapse.modeling import Dataset, search_hyperparameters
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        def factory():
            return Pipeline(
                [("scale", StandardScaler()), ("model", LogisticRegression())]
            )

        def make(y_values):
            y = np.asarray(y_values)
            return Dataset(
                X=np.arange(len(y) * 2, dtype=float).reshape(len(y), 2),
                y=y,
                station_ids=[f"JRE_{i:04d}" for i in range(len(y))],
                base_years=[2005] * len(y),
                early_detection=np.zeros(len(y), dtype=bool),
                columns=["a", "b"],
            )

        params, score = search_hyperparameters(
            "logreg_l2", factory, make([0, 1, 0, 1]), make([0, 0, 0, 0])
        )
        self.assertEqual(params, {})
        self.assertNotEqual(score, score)  # nan

    def test_search_picks_a_parameter_set_from_the_grid(self):
        from station_collapse.modeling import PARAM_GRIDS, Dataset, search_hyperparameters
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        rng = np.random.default_rng(0)

        def make(n):
            X = rng.normal(size=(n, 3))
            y = (X[:, 0] + rng.normal(scale=0.3, size=n) > 0.8).astype(int)
            return Dataset(
                X=X, y=y,
                station_ids=[f"JRE_{i:04d}" for i in range(n)],
                base_years=[2005] * n,
                early_detection=np.zeros(n, dtype=bool),
                columns=["a", "b", "c"],
            )

        def factory():
            return Pipeline(
                [
                    ("scale", StandardScaler()),
                    ("model", LogisticRegression(max_iter=1000, class_weight="balanced")),
                ]
            )

        params, score = search_hyperparameters("logreg_l2", factory, make(400), make(200))
        self.assertIn(params, PARAM_GRIDS["logreg_l2"])
        self.assertGreater(score, 0.0)

    def test_main_table_ignores_candidates_that_failed_to_score(self):
        results = [
            _result(
                "lightgbm", "tree", float("nan"), selection_pr_auc=float("nan")
            ),
            _result("random_forest", "tree", 0.22),
        ]
        self.assertEqual(select_main_table(results)["model2_best_tree"].name, "random_forest")


if __name__ == "__main__":
    unittest.main()
