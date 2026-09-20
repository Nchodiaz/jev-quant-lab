from __future__ import annotations

import math
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    log_loss,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from jev_quant_lab.analysis.conditional import ResearchObservation
from jev_quant_lab.analysis.statistics import distribution_summary


class BaselineModelConfig(BaseModel):
    task: Literal["regression", "classification"]
    folds: int = Field(default=3, ge=2, le=10)
    minimum_train_observations: int = Field(default=20, ge=2)
    minimum_test_observations: int = Field(default=5, ge=1)
    classification_threshold: float = 0.0
    ridge_alpha: float = Field(default=1.0, gt=0)
    logistic_c: float = Field(default=1.0, gt=0)


class TemporalBaselineEvaluator:
    """Fixed-model, expanding-window evaluation with no hyperparameter search."""

    def evaluate(
        self,
        observations: list[ResearchObservation],
        *,
        feature_names: list[str],
        outcome: str,
        config: BaselineModelConfig,
    ) -> dict[str, Any]:
        if not observations:
            raise ValueError("Baseline evaluation requires observations")
        if not feature_names or len(feature_names) != len(set(feature_names)):
            raise ValueError("feature_names must be a non-empty unique list")
        rows = sorted(
            observations,
            key=lambda row: (row.trade_date, row.anchor_ts_utc, row.identity_id),
        )
        self._validate_rows(rows, feature_names, outcome)
        dates = sorted({row.trade_date for row in rows})
        if len(dates) < config.folds + 1:
            raise ValueError(
                f"Temporal evaluation requires at least {config.folds + 1} trade dates"
            )
        date_blocks = self._split_ordered(dates, config.folds + 1)
        fold_results = []
        predictions = []
        skipped_folds = []
        for fold_index in range(1, len(date_blocks)):
            train_dates = {
                value for block in date_blocks[:fold_index] for value in block
            }
            test_dates = set(date_blocks[fold_index])
            train = [row for row in rows if row.trade_date in train_dates]
            test = [row for row in rows if row.trade_date in test_dates]
            reason = self._fold_skip_reason(train, test, outcome, config)
            if reason:
                skipped_folds.append(
                    {
                        "fold": fold_index,
                        "train_start_date": min(train_dates).isoformat(),
                        "train_end_date": max(train_dates).isoformat(),
                        "test_start_date": min(test_dates).isoformat(),
                        "test_end_date": max(test_dates).isoformat(),
                        "reason": reason,
                    }
                )
                continue
            fold, fold_predictions = self._fit_fold(
                fold_index,
                train,
                test,
                feature_names=feature_names,
                outcome=outcome,
                config=config,
            )
            fold_results.append(fold)
            predictions.extend(fold_predictions)
        if not fold_results:
            raise ValueError(
                "No temporal fold meets sample and class requirements; "
                f"skipped={skipped_folds}"
            )
        aggregate = self._aggregate(predictions, config)
        feature_versions = {
            name: min({row.feature_formula_versions[name] for row in rows})
            for name in feature_names
        }
        outcome_version = min(
            {row.outcome_formula_versions[outcome] for row in rows}
        )
        return {
            "task": config.task,
            "model": "ridge" if config.task == "regression" else "logistic_regression",
            "dummy_model": "mean" if config.task == "regression" else "prior",
            "feature_names": feature_names,
            "feature_formula_versions": feature_versions,
            "outcome": outcome,
            "outcome_formula_version": outcome_version,
            "hyperparameters": {
                "ridge_alpha": config.ridge_alpha,
                "logistic_c": config.logistic_c,
                "classification_threshold": config.classification_threshold,
            },
            "temporal_scheme": "expanding_window_by_trade_date",
            "requested_folds": config.folds,
            "completed_folds": len(fold_results),
            "skipped_folds": skipped_folds,
            "aggregate": aggregate,
            "folds": fold_results,
            "predictions": predictions,
            "model_selection_performed": False,
            "point_in_time_verified": True,
            "formula_version": f"fixed_{config.task}_baseline_v1",
        }

    def _fit_fold(
        self,
        fold_index: int,
        train: list[ResearchObservation],
        test: list[ResearchObservation],
        *,
        feature_names: list[str],
        outcome: str,
        config: BaselineModelConfig,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        x_train = np.asarray(
            [[float(row.features[name]) for name in feature_names] for row in train]
        )
        x_test = np.asarray(
            [[float(row.features[name]) for name in feature_names] for row in test]
        )
        raw_train = np.asarray([float(row.outcomes[outcome]) for row in train])
        raw_test = np.asarray([float(row.outcomes[outcome]) for row in test])
        if config.task == "regression":
            model = Pipeline(
                [("scale", StandardScaler()), ("model", Ridge(alpha=config.ridge_alpha))]
            )
            dummy = DummyRegressor(strategy="mean")
            y_train, y_test = raw_train, raw_test
            model.fit(x_train, y_train)
            dummy.fit(x_train, y_train)
            model_prediction = model.predict(x_test)
            dummy_prediction = dummy.predict(x_test)
            metrics = self._regression_metrics(
                y_test, model_prediction, dummy_prediction
            )
        else:
            y_train = (raw_train > config.classification_threshold).astype(int)
            y_test = (raw_test > config.classification_threshold).astype(int)
            model = Pipeline(
                [
                    ("scale", StandardScaler()),
                    (
                        "model",
                        LogisticRegression(
                            C=config.logistic_c,
                            solver="lbfgs",
                            random_state=0,
                        ),
                    ),
                ]
            )
            dummy = DummyClassifier(strategy="prior")
            model.fit(x_train, y_train)
            dummy.fit(x_train, y_train)
            model_prediction = model.predict_proba(x_test)[:, 1]
            dummy_prediction = dummy.predict_proba(x_test)[:, 1]
            metrics = self._classification_metrics(
                y_test, model_prediction, dummy_prediction
            )
        prediction_rows = [
            {
                "identity_id": row.identity_id,
                "ticker": row.ticker,
                "trade_date": row.trade_date.isoformat(),
                "anchor_ts_utc": row.anchor_ts_utc.isoformat(),
                "fold": fold_index,
                "actual": float(actual),
                "model_prediction": float(prediction),
                "dummy_prediction": float(dummy_value),
            }
            for row, actual, prediction, dummy_value in zip(
                test, y_test, model_prediction, dummy_prediction, strict=True
            )
        ]
        coefficients = model.named_steps["model"].coef_
        if np.ndim(coefficients) > 1:
            coefficients = coefficients[0]
        return (
            {
                "fold": fold_index,
                "train_start_date": min(row.trade_date for row in train).isoformat(),
                "train_end_date": max(row.trade_date for row in train).isoformat(),
                "test_start_date": min(row.trade_date for row in test).isoformat(),
                "test_end_date": max(row.trade_date for row in test).isoformat(),
                "train_observations": len(train),
                "test_observations": len(test),
                "metrics": metrics,
                "scaled_coefficients": {
                    name: float(value)
                    for name, value in zip(feature_names, coefficients, strict=True)
                },
            },
            prediction_rows,
        )

    def _aggregate(
        self, predictions: list[dict[str, Any]], config: BaselineModelConfig
    ) -> dict[str, Any]:
        actual = np.asarray([row["actual"] for row in predictions])
        model = np.asarray([row["model_prediction"] for row in predictions])
        dummy = np.asarray([row["dummy_prediction"] for row in predictions])
        if config.task == "regression":
            metrics = self._regression_metrics(actual, model, dummy)
            errors = [
                float(predicted - observed)
                for observed, predicted in zip(actual, model, strict=True)
            ]
        else:
            metrics = self._classification_metrics(actual, model, dummy)
            errors = [
                float(predicted - observed)
                for observed, predicted in zip(actual, model, strict=True)
            ]
        return {
            **metrics,
            "prediction_count": len(predictions),
            "model_error_summary": distribution_summary(errors),
        }

    @staticmethod
    def _regression_metrics(actual, model, dummy) -> dict[str, float | None]:
        model_mae = float(mean_absolute_error(actual, model))
        dummy_mae = float(mean_absolute_error(actual, dummy))
        return {
            "model_mae": model_mae,
            "dummy_mae": dummy_mae,
            "mae_improvement": dummy_mae - model_mae,
            "mae_skill_pct": 100.0 * (1.0 - model_mae / dummy_mae)
            if dummy_mae
            else None,
            "model_rmse": math.sqrt(float(mean_squared_error(actual, model))),
            "dummy_rmse": math.sqrt(float(mean_squared_error(actual, dummy))),
            "model_r2": float(r2_score(actual, model)) if len(actual) >= 2 else None,
        }

    @staticmethod
    def _classification_metrics(actual, model, dummy) -> dict[str, float | None]:
        model_label = (model >= 0.5).astype(int)
        dummy_label = (dummy >= 0.5).astype(int)
        both_classes = len(set(actual.tolist())) == 2
        return {
            "model_log_loss": float(log_loss(actual, model, labels=[0, 1])),
            "dummy_log_loss": float(log_loss(actual, dummy, labels=[0, 1])),
            "model_accuracy": float(accuracy_score(actual, model_label)),
            "dummy_accuracy": float(accuracy_score(actual, dummy_label)),
            "model_balanced_accuracy": float(
                balanced_accuracy_score(actual, model_label)
            ),
            "dummy_balanced_accuracy": float(
                balanced_accuracy_score(actual, dummy_label)
            ),
            "model_roc_auc": float(roc_auc_score(actual, model))
            if both_classes
            else None,
            "dummy_roc_auc": float(roc_auc_score(actual, dummy))
            if both_classes
            else None,
        }

    @staticmethod
    def _validate_rows(
        rows: list[ResearchObservation], feature_names: list[str], outcome: str
    ) -> None:
        for name in feature_names:
            missing = [row for row in rows if name not in row.features]
            if missing:
                raise ValueError(f"Feature missing from {len(missing)} observations: {name}")
            values = [row.features[name] for row in rows]
            if any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in values
            ):
                raise ValueError(f"Baseline feature must be numeric: {name}")
            versions = {row.feature_formula_versions[name] for row in rows}
            if len(versions) != 1:
                raise ValueError(f"Mixed feature formula versions: {name}")
        if any(outcome not in row.outcomes for row in rows):
            raise ValueError(f"Outcome missing from one or more observations: {outcome}")
        versions = {row.outcome_formula_versions[outcome] for row in rows}
        if len(versions) != 1:
            raise ValueError(f"Mixed outcome formula versions: {outcome}")

    @staticmethod
    def _fold_skip_reason(
        train: list[ResearchObservation],
        test: list[ResearchObservation],
        outcome: str,
        config: BaselineModelConfig,
    ) -> str | None:
        if len(train) < config.minimum_train_observations:
            return "insufficient_train_observations"
        if len(test) < config.minimum_test_observations:
            return "insufficient_test_observations"
        if config.task == "classification":
            labels = {
                float(row.outcomes[outcome]) > config.classification_threshold
                for row in train
            }
            if len(labels) < 2:
                return "single_class_training_fold"
        return None

    @staticmethod
    def _split_ordered(values: list, parts: int) -> list[list]:
        quotient, remainder = divmod(len(values), parts)
        output = []
        start = 0
        for index in range(parts):
            size = quotient + (1 if index < remainder else 0)
            output.append(values[start : start + size])
            start += size
        return output
