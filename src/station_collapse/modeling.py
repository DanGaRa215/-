"""Model candidates, time-ordered evaluation, and the early-detection comparison.

The split is by base year, never at random: a station's own past would otherwise
appear in training while its future sits in the test set.

    train        base years 2000-2009
    tune_search  base year  2010        hyper-parameter search
    tune_select  base year  2011        model choice and probability calibration
    eval         base years 2012-2014   touched once, for the final numbers

Class imbalance is handled with balanced class weights. SMOTE is not used: it
would invent stations that never existed.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

TARGET = "y_collapse30"
SPLITS = ("train", "tune_search", "tune_select", "eval")
TOP_K = 100
# HistGradientBoosting is benchmarked, but sklearn does not expose impurity
# feature_importances_ for it. The plan requires an impurity-importance figure
# for the main tree slot, so it cannot represent that slot.
MAIN_TABLE_EXCLUSIONS = {"hist_gradient_boosting"}


@dataclass
class Dataset:
    X: Any
    y: Any
    station_ids: list[str]
    base_years: list[int]
    early_detection: Any
    columns: list[str]


@dataclass
class CandidateResult:
    name: str
    family: str
    pr_auc: float
    recall_at_k: float
    hits_at_k: int
    roc_auc: float
    accuracy: float
    fit_seconds: float
    predict_seconds: float
    selection_pr_auc: float | None = None
    early_pr_auc: float | None = None
    early_positives: int = 0
    early_samples: int = 0
    notes: list[str] = field(default_factory=list)


def load_labels(path: str | Path) -> dict[tuple[str, int], dict[str, Any]]:
    labels: dict[tuple[str, int], dict[str, Any]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            labels[(row["station_id"], int(row["base_year"]))] = row
    return labels


def build_datasets(
    feature_rows: list[dict[str, Any]],
    labels: dict[tuple[str, int], dict[str, Any]],
    feature_columns: list[str],
    target: str = TARGET,
    keep: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Dataset]:
    """Join features to labels and bucket the result by time split.

    `target` selects which of the label definitions to predict, and `keep` can
    drop label rows (used to re-run without the earthquake-affected lines).
    """
    import numpy as np

    buckets: dict[str, dict[str, list]] = {
        split: {"X": [], "y": [], "ids": [], "years": [], "early": []} for split in SPLITS
    }
    for row in feature_rows:
        key = (row["station_id"], row["base_year"])
        label = labels.get(key)
        if label is None:
            continue
        if keep is not None and not keep(label):
            continue
        split = label["split"]
        if split not in buckets:
            continue
        bucket = buckets[split]
        bucket["X"].append([float(row[column]) for column in feature_columns])
        bucket["y"].append(int(label[target]))
        bucket["ids"].append(row["station_id"])
        bucket["years"].append(row["base_year"])
        bucket["early"].append(bool(row.get("is_early_detection", 0.0)))

    return {
        split: Dataset(
            X=np.asarray(bucket["X"], dtype=float).reshape(len(bucket["X"]), -1),
            y=np.asarray(bucket["y"], dtype=int),
            station_ids=bucket["ids"],
            base_years=bucket["years"],
            early_detection=np.asarray(bucket["early"], dtype=bool),
            columns=feature_columns,
        )
        for split, bucket in buckets.items()
    }


def recall_at_k(y_true: Any, scores: Any, k: int = TOP_K) -> tuple[float, int]:
    """How many真の崩壊駅 land in the k highest-scoring samples."""
    import numpy as np

    positives = int(y_true.sum())
    if positives == 0 or len(scores) == 0:
        return 0.0, 0
    order = np.argsort(-scores, kind="stable")[: min(k, len(scores))]
    hits = int(y_true[order].sum())
    return hits / positives, hits


def trend_rule_scores(dataset: Dataset) -> Any:
    """Model 0: rank stations by how steeply their ridership was already falling."""
    index = dataset.columns.index("riders_trend3")
    return -dataset.X[:, index]


def candidate_factories() -> dict[str, tuple[str, Callable[[], Any]]]:
    """The candidate line-up, grouped by family.

    Boosting libraries that are not installed are reported by the caller rather
    than silently dropped.
    """
    from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC

    def scaled(estimator: Any) -> Any:
        return Pipeline([("scale", StandardScaler()), ("model", estimator)])

    candidates: dict[str, tuple[str, Callable[[], Any]]] = {
        "logreg_l1": (
            "linear",
            lambda: scaled(
                LogisticRegression(
                    penalty="l1", solver="saga", C=0.1, max_iter=5000,
                    class_weight="balanced", random_state=0,
                )
            ),
        ),
        "logreg_l2": (
            "linear",
            lambda: scaled(
                LogisticRegression(
                    penalty="l2", solver="lbfgs", C=1.0, max_iter=5000,
                    class_weight="balanced", random_state=0,
                )
            ),
        ),
        "logreg_elasticnet": (
            "linear",
            lambda: scaled(
                LogisticRegression(
                    penalty="elasticnet", solver="saga", C=0.5, l1_ratio=0.5,
                    max_iter=5000, class_weight="balanced", random_state=0,
                )
            ),
        ),
        "random_forest": (
            "tree",
            lambda: RandomForestClassifier(
                n_estimators=500, min_samples_leaf=5, n_jobs=-1,
                class_weight="balanced", random_state=0,
            ),
        ),
        "extra_trees": (
            "tree",
            lambda: ExtraTreesClassifier(
                n_estimators=500, min_samples_leaf=5, n_jobs=-1,
                class_weight="balanced", random_state=0,
            ),
        ),
        "hist_gradient_boosting": (
            "tree",
            lambda: HistGradientBoostingClassifier(
                max_iter=300, learning_rate=0.05,
                class_weight="balanced", random_state=0,
            ),
        ),
        "rbf_svm": (
            "other",
            lambda: scaled(
                SVC(kernel="rbf", C=1.0, gamma="scale",
                    class_weight="balanced", probability=False, random_state=0)
            ),
        ),
        "mlp": (
            "other",
            lambda: scaled(
                MLPClassifier(
                    hidden_layer_sizes=(32, 16), max_iter=2000,
                    early_stopping=True, random_state=0,
                )
            ),
        ),
    }

    try:
        from lightgbm import LGBMClassifier

        candidates["lightgbm"] = (
            "tree",
            lambda: LGBMClassifier(
                n_estimators=500, learning_rate=0.05, num_leaves=31,
                class_weight="balanced", random_state=0, verbose=-1, n_jobs=-1,
            ),
        )
    except ImportError:
        pass

    try:
        from xgboost import XGBClassifier

        candidates["xgboost"] = (
            "tree",
            lambda: XGBClassifier(
                n_estimators=500, learning_rate=0.05, max_depth=6,
                eval_metric="aucpr", random_state=0, n_jobs=-1,
                tree_method="hist",
            ),
        )
    except ImportError:
        pass

    try:
        from catboost import CatBoostClassifier

        candidates["catboost"] = (
            "tree",
            lambda: CatBoostClassifier(
                iterations=500, learning_rate=0.05, depth=6,
                auto_class_weights="Balanced", random_seed=0, verbose=0,
            ),
        )
    except ImportError:
        pass

    return candidates


# Small grids searched on the 2010 split only. They are deliberately short: the
# tuning split is one base year, so a large grid would just fit its noise.
PARAM_GRIDS: dict[str, list[dict[str, Any]]] = {
    "logreg_l1": [{"model__C": c} for c in (0.01, 0.1, 1.0)],
    "logreg_l2": [{"model__C": c} for c in (0.01, 0.1, 1.0, 10.0)],
    "logreg_elasticnet": [
        {"model__C": c, "model__l1_ratio": r} for c in (0.1, 1.0) for r in (0.2, 0.5, 0.8)
    ],
    "random_forest": [
        {"min_samples_leaf": leaf, "max_features": features}
        for leaf in (2, 5, 20)
        for features in ("sqrt", None)
    ],
    "extra_trees": [{"min_samples_leaf": leaf} for leaf in (2, 5, 20)],
    "hist_gradient_boosting": [
        {"learning_rate": rate, "max_leaf_nodes": nodes}
        for rate in (0.03, 0.1)
        for nodes in (15, 31)
    ],
    "lightgbm": [
        {"learning_rate": rate, "num_leaves": leaves}
        for rate in (0.03, 0.1)
        for leaves in (15, 31)
    ],
    "xgboost": [
        {"learning_rate": rate, "max_depth": depth}
        for rate in (0.03, 0.1)
        for depth in (3, 6)
    ],
    "catboost": [
        {"learning_rate": rate, "depth": depth}
        for rate in (0.03, 0.1)
        for depth in (4, 6)
    ],
    "rbf_svm": [
        {"model__C": c, "model__gamma": g} for c in (0.5, 1.0, 10.0) for g in ("scale",)
    ],
    "mlp": [
        {"model__hidden_layer_sizes": size, "model__alpha": alpha}
        for size in ((32, 16), (64,))
        for alpha in (1e-4, 1e-2)
    ],
}


def search_hyperparameters(
    name: str,
    factory: Callable[[], Any],
    train: Dataset,
    tune_search: Dataset,
) -> tuple[dict[str, Any], float]:
    """Pick hyper-parameters on the 2010 split, never on the evaluation years."""
    import numpy as np
    from sklearn.metrics import average_precision_score

    grid = PARAM_GRIDS.get(name, [])
    if not grid or len(tune_search.y) == 0 or len(np.unique(tune_search.y)) < 2:
        return {}, float("nan")

    best_params: dict[str, Any] = {}
    best_score = -1.0
    for params in grid:
        model = factory()
        try:
            model.set_params(**params)
            X, y = train.X, train.y
            if name == "mlp":
                X, y, _ = _balance_by_repetition(train.X, train.y)
            if name == "xgboost":
                positives = max(int(train.y.sum()), 1)
                model.set_params(
                    scale_pos_weight=(len(train.y) - positives) / positives
                )
            model.fit(X, y)
            scores = _positive_scores(model, tune_search.X)
            score = float(average_precision_score(tune_search.y, scores))
        except Exception:  # noqa: BLE001 - a bad combination just loses the search
            continue
        if score > best_score:
            best_score, best_params = score, params
    return best_params, best_score if best_score >= 0 else float("nan")


def _balance_by_repetition(X: Any, y: Any) -> tuple[Any, Any, int]:
    """Repeat minority rows so the classes are roughly even.

    Only existing rows are duplicated. Nothing is interpolated, so this stays
    inside the plan's ban on synthetic minority oversampling.
    """
    import numpy as np

    positives = int(y.sum())
    negatives = len(y) - positives
    if positives == 0 or negatives == 0:
        return X, y, 1
    repeat = max(int(round(negatives / positives)), 1)
    if repeat == 1:
        return X, y, 1
    positive_index = np.flatnonzero(y == 1)
    extra = np.repeat(positive_index, repeat - 1)
    order = np.concatenate([np.arange(len(y)), extra])
    return X[order], y[order], repeat


def _positive_scores(model: Any, X: Any) -> Any:
    if hasattr(model, "predict_proba"):
        return model.predict_proba(X)[:, 1]
    return model.decision_function(X)


def fit_candidate(
    name: str,
    factory: Callable[[], Any],
    train: Dataset,
    tune: Dataset,
    params: dict[str, Any] | None = None,
    *,
    calibrate: bool = True,
) -> tuple[Any, list[str]]:
    """Fit one candidate, optionally calibrating the SVM on tune data."""
    import numpy as np
    from sklearn.calibration import CalibratedClassifierCV

    notes: list[str] = []
    model = factory()
    if params:
        model.set_params(**params)
        notes.append("tuned:" + ",".join(f"{k}={v}" for k, v in sorted(params.items())))
    X, y = train.X, train.y

    if name == "xgboost":
        positives = max(int(train.y.sum()), 1)
        negatives = max(len(train.y) - positives, 1)
        # XGBoost has no class_weight; scale_pos_weight is the equivalent knob.
        model.set_params(scale_pos_weight=negatives / positives)

    if name == "mlp":
        # MLPClassifier accepts neither class_weight nor sample_weight, so the
        # minority rows are repeated instead. Repeating existing samples is the
        # discrete equivalent of a balanced weight; no synthetic points are
        # created, so this is not SMOTE.
        X, y, repeat = _balance_by_repetition(train.X, train.y)
        notes.append(f"balanced_by_repeating_positives_x{repeat}")

    model.fit(X, y)

    if name == "rbf_svm" and calibrate:
        # SVC has no probabilities. Calibrate on the held-out tune split so the
        # score is comparable with the other candidates' collapse_prob.
        if len(np.unique(tune.y)) < 2:
            notes.append("calibration_skipped_single_class_tune_split")
        else:
            try:
                from sklearn.frozen import FrozenEstimator

                calibrated = CalibratedClassifierCV(
                    FrozenEstimator(model), method="sigmoid"
                )
            except ImportError:  # scikit-learn < 1.6
                calibrated = CalibratedClassifierCV(model, method="sigmoid", cv="prefit")
            calibrated.fit(tune.X, tune.y)
            model = calibrated
            notes.append("calibrated_on_tune_select")
    return model, notes


def evaluate_scores(
    name: str, family: str, y_true: Any, scores: Any, early_mask: Any,
    fit_seconds: float, predict_seconds: float, notes: list[str],
) -> CandidateResult:
    import numpy as np
    from sklearn.metrics import accuracy_score, average_precision_score, roc_auc_score

    def safe(metric: Callable[[], float]) -> float:
        try:
            return float(metric())
        except ValueError:
            return float("nan")

    recall, hits = recall_at_k(y_true, scores)
    threshold = np.median(scores) if len(scores) else 0.0
    result = CandidateResult(
        name=name,
        family=family,
        pr_auc=safe(lambda: average_precision_score(y_true, scores)),
        recall_at_k=recall,
        hits_at_k=hits,
        roc_auc=safe(lambda: roc_auc_score(y_true, scores)),
        accuracy=safe(lambda: accuracy_score(y_true, (scores > threshold).astype(int))),
        fit_seconds=fit_seconds,
        predict_seconds=predict_seconds,
        notes=notes,
    )

    subset_y, subset_scores = y_true[early_mask], scores[early_mask]
    result.early_samples = int(early_mask.sum())
    result.early_positives = int(subset_y.sum()) if len(subset_y) else 0
    if result.early_positives:
        result.early_pr_auc = safe(lambda: average_precision_score(subset_y, subset_scores))
    return result


def select_main_table(results: list[CandidateResult]) -> dict[str, CandidateResult | None]:
    """Choose the four presentation slots using tune-select scores only."""

    def best(family: str) -> CandidateResult | None:
        members = [
            result
            for result in results
            if result.family == family
            and result.name not in MAIN_TABLE_EXCLUSIONS
            and result.selection_pr_auc is not None
            and result.selection_pr_auc == result.selection_pr_auc
        ]
        return (
            max(members, key=lambda result: result.selection_pr_auc)
            if members
            else None
        )

    return {
        "model0_trend_rule": next((r for r in results if r.name == "trend_rule"), None),
        "model1_best_linear": best("linear"),
        "model2_best_tree": best("tree"),
        "model3_best_other": best("other"),
    }
