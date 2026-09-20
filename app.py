import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent / "src"))

from jev_quant_lab.analysis.baselines import BaselineModelConfig
from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixBuilder
from jev_quant_lab.analysis.cohorts import CohortAnalyzer
from jev_quant_lab.analysis.conditional import CohortCondition
from jev_quant_lab.analysis.matrix import MatrixFeatureSpec, ObservationMatrixBuilder
from jev_quant_lab.analysis.overhead import OverheadResistanceService
from jev_quant_lab.analysis.targets import TargetFactory
from jev_quant_lab.analysis.validation import ResamplingConfig
from jev_quant_lab.config import settings
from jev_quant_lab.data.quality import build_quality_report
from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.registry import DEFAULT_FEATURE_REGISTRY
from jev_quant_lab.features.service import FeatureService, MemoryFeatureCache
from jev_quant_lab.research.baseline_experiments import BaselineExperimentRunner
from jev_quant_lab.research.diagnostics import ExperimentDiagnostics
from jev_quant_lab.research.experiments import (
    ConditionalExperimentRunner,
    ExperimentRegistry,
)
from jev_quant_lab.research.jev import MockJevAdapter
from jev_quant_lab.research.orchestrator import ResearchOrchestrator
from jev_quant_lab.services.context import build_context
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder

CONDITIONAL_SCALAR_FEATURES = [
    "move_from_prev_close_pct",
    "cumulative_volume_since_0400",
    "session_peak_move_pct_so_far",
    "pm_high_so_far",
    "pm_low_so_far",
    "hod_so_far",
    "lod_so_far",
    "distance_to_pmh_pct",
    "vwap_session_m1",
    "distance_to_vwap_pct",
    "vwap_slope",
    "return_pct",
    "rsi",
    "atr",
    "adr_pct",
    "volume_zscore",
    "volume_acceleration",
    "volume_window",
    "dollar_volume",
    "transaction_count",
    "shares_outstanding_pit",
    "float_shares_pit",
    "market_cap_pit",
    "float_rotation",
    "os_rotation",
    "float_to_os_pct",
    "non_float_pct",
    "runway_months_proxy",
]

st.set_page_config(page_title="Jev Quant Lab", layout="wide")
st.title("Jev Quant Lab")
st.caption(
    "Massive → RAW/Bronze/Silver/Gold → Runner o Gapper PIT → Feature Service auditable"
)


@st.cache_resource
def load_demo_store():
    return demo_pit_store()


page = st.sidebar.radio(
    "Workspace",
    [
        "Research Workbench",
        "Feature Catalog",
        "Baseline Models",
        "Materialized Research",
        "Experiment Audit",
        "Architecture",
    ],
)
data_source = st.sidebar.selectbox(
    "Data source", ["Synthetic PIT demo", "Local Massive lake"]
)
if data_source == "Synthetic PIT demo":
    st.sidebar.info(
        "Demo sintética: está etiquetada como demo y no representa valores de mercado reales."
    )
else:
    st.sidebar.info(f"Local lake: {Path(settings.data_dir).resolve()}")


def make_spec(mode, dates, values):
    start_date, end_date = dates
    shared = {
        "security_types": ["CS", "ADR"],
        "exchanges": ["XNAS", "XNYS", "XASE"],
        "min_price": values["min_price"],
        "max_price": values["max_price"],
        "max_market_cap": values["max_market_cap"],
    }
    if mode == "Runner":
        filters = {
            **shared,
            "mode": "runner",
            "min_move_from_prev_close_pct": values["move"],
            "min_cumulative_volume": values["volume"],
        }
        return UniverseSpec(
            name="ui_runner",
            start_date=start_date,
            end_date=end_date,
            kind="runner_events",
            filters=filters,
            policy={"mode": "runner"},
            metadata_policy={
                "point_in_time": True,
                "allow_missing_market_cap": False,
                "max_market_cap_age_days": values["max_reference_age_days"],
            },
        )
    filters = {
        **shared,
        "mode": "gapper",
        "min_rth_open_gap_pct": values["move"],
        "min_preopen_cumulative_volume": values["volume"],
    }
    return UniverseSpec(
        name="ui_gapper",
        start_date=start_date,
        end_date=end_date,
        kind="gapper_events",
        filters=filters,
        policy={"mode": "gapper"},
        metadata_policy={
            "point_in_time": True,
            "allow_missing_market_cap": False,
            "max_market_cap_age_days": values["max_reference_age_days"],
        },
    )


if page == "Research Workbench":
    st.subheader("1. Build a point-in-time universe")
    with st.form("universe_form"):
        mode = st.radio("Universe Mode", ["Runner", "Gapper"], horizontal=True)
        if data_source == "Synthetic PIT demo":
            dates = st.date_input(
                "Date range",
                value=(DEMO_DATE, DEMO_DATE),
                min_value=DEMO_DATE,
                max_value=DEMO_DATE,
            )
        else:
            today = datetime.now(UTC).date()
            dates = st.date_input("Date range", value=(today, today))
        a, b, c, d = st.columns(4)
        min_price = a.number_input("Min price ($)", value=0.30, min_value=0.01)
        max_price = b.number_input("Max price ($)", value=20.0, min_value=0.02)
        max_market_cap = c.number_input(
            "Max market cap ($)", value=200_000_000, min_value=1, step=10_000_000
        )
        move = d.number_input(
            "Min move / gap (%)", value=20.0, min_value=0.0, step=1.0
        )
        volume = st.number_input(
            "Min cumulative volume (strict >)", value=1_000_000, min_value=0, step=100_000
        )
        max_reference_age_days = st.number_input(
            "Max market-cap/reference age (days)", value=7, min_value=0, step=1
        )
        submitted = st.form_submit_button("Build universe", type="primary")

    if submitted:
        date_pair = dates if isinstance(dates, tuple) and len(dates) == 2 else (dates, dates)
        spec = make_spec(
            mode,
            date_pair,
            {
                "min_price": min_price,
                "max_price": max_price,
                "max_market_cap": max_market_cap,
                "move": move,
                "volume": volume,
                "max_reference_age_days": max_reference_age_days,
            },
        )
        active_store = (
            load_demo_store()
            if data_source == "Synthetic PIT demo"
            else LakePITRepository(LocalStore()).load(*date_pair)
        )
        events = UniverseBuilder(active_store).build(spec)
        if data_source == "Local Massive lake":
            LocalStore().persist_universe_events(spec, events)
        st.session_state["universe_spec"] = spec
        st.session_state["events"] = events
        st.session_state["active_store"] = active_store
        st.session_state["event_data_source"] = data_source
        st.session_state["feature_service"] = FeatureService(
            StoreFeatureProvider(active_store, events),
            DEFAULT_CALCULATORS,
            cache=MemoryFeatureCache(),
        )

    events = (
        st.session_state.get("events", [])
        if st.session_state.get("event_data_source") == data_source
        else []
    )
    if "universe_spec" not in st.session_state:
        st.info("Configure los filtros y pulse Build universe.")
    elif not events:
        st.warning("No hay candidatos con esos filtros. No se rellenan casos ni valores artificialmente.")
    else:
        event_rows = []
        for event in events:
            event_rows.append(
                {
                    "ticker": event.ticker,
                    "date": event.trade_date,
                    "eligibility_ts": event.eligibility_ts_utc,
                    "first_executable_ts": event.first_executable_ts_utc,
                    "eligibility reason": event.eligibility_reason,
                    "price": event.qualification_price,
                    "move %": event.move_from_prev_close_pct_at_eligibility
                    if event.universe_kind == "runner_events"
                    else event.official_rth_gap_pct,
                    "cumulative volume": event.cumulative_volume_at_eligibility,
                    "market cap": event.market_cap_asof,
                }
            )
        st.dataframe(pd.DataFrame(event_rows), width="stretch", hide_index=True)

        st.subheader("2. Select event and as_of")
        labels = [
            f"{event.ticker} | {event.trade_date} | {event.eligibility_ts_utc.isoformat()}"
            for event in events
        ]
        selected_index = st.selectbox(
            "Ticker + event", range(len(events)), format_func=lambda index: labels[index]
        )
        event = events[selected_index]
        default_as_of = event.first_executable_ts_utc.isoformat()
        as_of_text = st.text_input(
            "as_of (ISO-8601 with timezone)", value=default_as_of, key=f"asof_{selected_index}"
        )
        try:
            as_of = datetime.fromisoformat(as_of_text)
            if as_of.tzinfo is None:
                raise ValueError("timezone is required")
        except ValueError as exc:
            st.error(f"Invalid as_of: {exc}")
            st.stop()

        service = st.session_state["feature_service"]
        active_store = st.session_state["active_store"]
        quality = build_quality_report(
            active_store,
            ticker=event.ticker,
            as_of_utc=as_of,
            max_reference_age_days=st.session_state["universe_spec"].metadata_policy.max_market_cap_age_days,
        )
        st.subheader("3. Data quality")
        st.write(f"Research eligible: **{quality.research_eligible}**")
        st.dataframe(
            pd.DataFrame([issue.model_dump() for issue in quality.issues]),
            width="stretch",
            hide_index=True,
        )
        st.subheader("4. Classified context")
        context = build_context(
            service,
            ticker=event.ticker,
            as_of_utc=as_of,
            universe_event_id=event.identity_id,
        )
        tabs = st.tabs(list(context))
        for tab, (_, rows) in zip(tabs, context.items()):
            with tab:
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
                if any(row["value"] == "N/A" for row in rows):
                    st.caption("N/A significa ausente, aún no disponible en as_of o calculator planificado.")

        st.subheader("5. Phase 2 historical analytics")
        historical_events = [
            row
            for row in events
            if row.universe_kind == event.universe_kind and row.trade_date < event.trade_date
        ]
        cohort_result = None
        cohort_parameters = {}
        if historical_events:
            analyzer = CohortAnalyzer(active_store)
            if event.universe_kind == "runner_events":
                close_scope = st.selectbox("Runner close scope", ["rth", "extended"])
                cohort_parameters = {"close_scope": close_scope}
                cohort_result = analyzer.runner_stats(
                    historical_events, close_scope=close_scope
                )
            else:
                cohort_result = analyzer.gapper_stats(historical_events)
            st.json(cohort_result)
            cohort_partition = st.selectbox(
                "Cohort output partition",
                ["discovery", "validation"],
                key="cohort_partition",
            )
            if st.button("Persist versioned cohort analysis"):
                path = LocalStore().persist_cohort_analysis(
                    st.session_state["universe_spec"],
                    historical_events,
                    cohort_result,
                    partition=cohort_partition,
                    caller="quant_engine",
                    parameters=cohort_parameters,
                )
                st.success(f"Persisted cohort analysis to {path}")

            with st.expander("Conditional cohort explorer"):
                hypothesis = st.text_input(
                    "Hypothesis",
                    value="The declared PIT condition changes the selected future outcome.",
                    key="conditional_hypothesis",
                )
                target_name = st.selectbox(
                    "Future target",
                    ["forward_return_pct", "mfe_pct", "mae_pct"],
                    key="conditional_target",
                )
                target_horizon = st.number_input(
                    "Target horizon (minutes)",
                    min_value=1,
                    value=60,
                    key="conditional_horizon",
                )
                condition_count = st.number_input(
                    "Manually declared conditions",
                    min_value=1,
                    max_value=8,
                    value=1,
                    key="conditional_condition_count",
                )
                declared_conditions = []
                for condition_index in range(int(condition_count)):
                    st.markdown(f"**Condition {condition_index + 1}**")
                    feature_column, operator_column = st.columns(2)
                    declared_feature = feature_column.selectbox(
                        "PIT feature",
                        CONDITIONAL_SCALAR_FEATURES,
                        key=f"conditional_feature_{condition_index}",
                    )
                    declared_operator = operator_column.selectbox(
                        "Operator",
                        ["gte", "gt", "lte", "lt", "between"],
                        key=f"conditional_operator_{condition_index}",
                    )
                    threshold_column, upper_column = st.columns(2)
                    declared_threshold = threshold_column.number_input(
                        "Threshold",
                        value=0.0,
                        key=f"conditional_threshold_{condition_index}",
                    )
                    declared_upper = None
                    if declared_operator == "between":
                        declared_upper = upper_column.number_input(
                            "Upper threshold",
                            value=1.0,
                            key=f"conditional_upper_threshold_{condition_index}",
                        )
                    declared_conditions.append(
                        {
                            "feature": declared_feature,
                            "operator": declared_operator,
                            "value": declared_threshold,
                            "second_value": declared_upper,
                        }
                    )
                st.caption(
                    "Conditions are user-declared and combined with AND. The app does "
                    "not generate, rank or search interactions."
                )
                minimum_sample = st.number_input(
                    "Minimum matched sample",
                    min_value=1,
                    value=20,
                    key="conditional_minimum_sample",
                )
                expected_direction = st.selectbox(
                    "Expected outcome direction",
                    ["higher", "lower"],
                    key="conditional_expected_direction",
                )
                run_robustness = st.checkbox(
                    "Run temporal and cluster robustness",
                    value=True,
                    key="conditional_run_robustness",
                )
                cluster_by = "month"
                bootstrap_iterations = 500
                confidence_level = 0.95
                time_slices = 3
                if run_robustness:
                    cluster_by = st.selectbox(
                        "Bootstrap cluster",
                        ["month", "ticker"],
                        key="conditional_bootstrap_cluster",
                    )
                    bootstrap_iterations = st.number_input(
                        "Bootstrap iterations",
                        min_value=100,
                        max_value=20_000,
                        value=500,
                        step=100,
                        key="conditional_bootstrap_iterations",
                    )
                    confidence_level = st.number_input(
                        "Bootstrap confidence level",
                        min_value=0.51,
                        max_value=0.999,
                        value=0.95,
                        step=0.01,
                        key="conditional_confidence_level",
                    )
                    time_slices = st.number_input(
                        "Chronological slices",
                        min_value=2,
                        max_value=20,
                        value=3,
                        key="conditional_time_slices",
                    )
                conditional_partition = st.selectbox(
                    "Conditional output partition",
                    ["discovery", "validation"],
                    key="conditional_partition",
                )
                experiment_store = LocalStore()
                st.caption(
                    "Every executed comparison is registered, including failures. "
                    f"Current counts: {ExperimentRegistry(experiment_store).status_counts(partition=conditional_partition)}"
                )
                if st.button("Run conditional comparison"):
                    try:
                        conditions = [
                            CohortCondition.model_validate(row)
                            for row in declared_conditions
                        ]
                        feature_names = list(
                            dict.fromkeys(row.feature for row in conditions)
                        )
                        outcome_key = f"{target_name}_{int(target_horizon)}m"
                        execution = ConditionalExperimentRunner(
                            experiment_store,
                            ObservationMatrixBuilder(
                                service, TargetFactory(active_store)
                            ),
                        ).run(
                            spec=st.session_state["universe_spec"],
                            events=historical_events,
                            features=[
                                MatrixFeatureSpec(name=name) for name in feature_names
                            ],
                            horizons_minutes=(int(target_horizon),),
                            target_names=(target_name,),
                            outcome=outcome_key,
                            conditions=conditions,
                            hypothesis=hypothesis,
                            minimum_sample=int(minimum_sample),
                            partition=conditional_partition,
                            expected_direction=expected_direction,
                            resampling=(
                                ResamplingConfig(
                                    iterations=int(bootstrap_iterations),
                                    confidence_level=float(confidence_level),
                                    cluster_by=cluster_by,
                                )
                                if run_robustness
                                else None
                            ),
                            time_slices=int(time_slices),
                        )
                        st.write(
                            f"Experiment `{execution.experiment_id}`: **{execution.status}**"
                        )
                        if execution.skipped:
                            st.dataframe(
                                pd.DataFrame(
                                    [
                                        row.model_dump(mode="json")
                                        for row in execution.skipped
                                    ]
                                ),
                                width="stretch",
                                hide_index=True,
                            )
                        if execution.status == "completed":
                            st.json(execution.result)
                            st.success(
                                f"Immutable analysis persisted to {execution.artifact_path}"
                            )
                        else:
                            st.error(f"Experiment failed and was recorded: {execution.error}")
                    except (TypeError, ValueError) as exc:
                        st.error(f"Invalid experiment definition: {exc}")
        else:
            st.info("N/A: no completed prior events exist in the selected range.")
        overhead = OverheadResistanceService(active_store).candidates(
            ticker=event.ticker, as_of_utc=as_of
        )
        st.markdown("**Overhead Resistance**")
        st.dataframe(
            pd.DataFrame([row.model_dump() for row in overhead]),
            width="stretch",
            hide_index=True,
        )
        target_partition = st.selectbox("Target output partition", ["discovery", "validation"])
        if st.button("Generate future targets for selected event"):
            targets = TargetFactory(active_store).for_event(event)
            if targets:
                path = LocalStore().persist_targets(
                    targets, partition=target_partition, caller="quant_engine"
                )
                st.success(f"Persisted {len(targets)} target rows to {path}")
            else:
                st.warning("No completed future bars exist for the configured horizons.")

        st.subheader("6. On-demand feature request")
        implemented = sorted(DEFAULT_CALCULATORS)
        feature_name = st.selectbox("Feature", implemented)
        definition = DEFAULT_FEATURE_REGISTRY.get(feature_name)
        st.caption(
            f"Family: {definition.family} · Formula: {definition.formula_version} · "
            f"Parameter schema: {definition.parameter_schema or '{}'}"
        )
        params_text = st.text_input("Parameters (JSON)", value="{}")
        timeframe = st.selectbox("Timeframe", ["1m", "5m", "15m", "daily"])
        session_scope = st.selectbox(
            "Session scope", ["auto", "extended", "premarket", "rth", "afterhours", "daily"]
        )
        if st.button("Compute feature"):
            try:
                params = json.loads(params_text)
                result = service.compute(
                    FeatureRequest(
                        feature=feature_name,
                        ticker=event.ticker,
                        as_of_utc=as_of,
                        params=params,
                        timeframe=timeframe,
                        session_scope=session_scope,
                        universe_event_id=event.identity_id,
                        requested_by="ui",
                    )
                )
                st.json(result.model_dump(mode="json"))
            except (KeyError, NotImplementedError, TypeError, ValueError) as exc:
                st.error(f"Feature unavailable: {exc}")

elif page == "Feature Catalog":
    st.subheader("Classified, bounded feature registry")
    rows = [
        {
            "name": feature.name,
            "family": feature.family,
            "formula_version": feature.formula_version,
            "sources": ", ".join(feature.required_sources),
            "parameters": json.dumps(feature.parameter_schema, sort_keys=True),
            "status": feature.implementation_status,
        }
        for feature in DEFAULT_FEATURE_REGISTRY.describe()
    ]
    family = st.selectbox("Family", ["All"] + sorted({row["family"] for row in rows}))
    if family != "All":
        rows = [row for row in rows if row["family"] == family]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.info("Unknown feature names are rejected; the backend never executes arbitrary Python or SQL.")

elif page == "Baseline Models":
    st.subheader("Fixed temporal baseline models")
    baseline_events = (
        st.session_state.get("events", [])
        if st.session_state.get("event_data_source") == data_source
        else []
    )
    if not baseline_events:
        st.info(
            "Build a universe in Research Workbench first. Baselines use its frozen events."
        )
    else:
        baseline_features = st.multiselect(
            "Numeric PIT features",
            CONDITIONAL_SCALAR_FEATURES,
            default=["move_from_prev_close_pct", "cumulative_volume_since_0400"],
            max_selections=8,
        )
        baseline_task = st.selectbox(
            "Task", ["regression", "classification"], key="baseline_task"
        )
        baseline_target = st.selectbox(
            "Future target",
            ["forward_return_pct", "mfe_pct", "mae_pct"],
            key="baseline_target",
        )
        baseline_horizon = st.number_input(
            "Target horizon (minutes)",
            min_value=1,
            value=60,
            key="baseline_horizon",
        )
        classification_threshold = 0.0
        if baseline_task == "classification":
            classification_threshold = st.number_input(
                "Positive-class outcome threshold",
                value=0.0,
                key="baseline_classification_threshold",
            )
        baseline_folds = st.number_input(
            "Expanding temporal folds",
            min_value=2,
            max_value=10,
            value=3,
            key="baseline_folds",
        )
        minimum_train = st.number_input(
            "Minimum training observations",
            min_value=2,
            value=20,
            key="baseline_minimum_train",
        )
        minimum_test = st.number_input(
            "Minimum test observations",
            min_value=1,
            value=5,
            key="baseline_minimum_test",
        )
        baseline_hypothesis = st.text_input(
            "Baseline hypothesis",
            value="The fixed model improves on the declared Dummy baseline out of time.",
            key="baseline_hypothesis",
        )
        baseline_partition = st.selectbox(
            "Baseline output partition",
            ["discovery", "validation"],
            key="baseline_partition",
        )
        st.caption(
            "No tuning: Ridge alpha=1.0 and Logistic C=1.0. Scaling is fitted inside "
            "each training fold; Final Holdout is unavailable from this workflow."
        )
        if st.button("Run registered temporal baseline"):
            if not baseline_features:
                st.error("Select at least one numeric PIT feature.")
            else:
                config = BaselineModelConfig(
                    task=baseline_task,
                    folds=int(baseline_folds),
                    minimum_train_observations=int(minimum_train),
                    minimum_test_observations=int(minimum_test),
                    classification_threshold=float(classification_threshold),
                )
                execution = BaselineExperimentRunner(
                    LocalStore(),
                    ObservationMatrixBuilder(
                        st.session_state["feature_service"],
                        TargetFactory(st.session_state["active_store"]),
                    ),
                ).run(
                    spec=st.session_state["universe_spec"],
                    events=baseline_events,
                    features=[
                        MatrixFeatureSpec(name=name) for name in baseline_features
                    ],
                    horizons_minutes=(int(baseline_horizon),),
                    target_name=baseline_target,
                    outcome=f"{baseline_target}_{int(baseline_horizon)}m",
                    hypothesis=baseline_hypothesis,
                    config=config,
                    partition=baseline_partition,
                )
                st.write(
                    f"Experiment `{execution.experiment_id}`: **{execution.status}**"
                )
                if execution.skipped:
                    st.dataframe(
                        pd.DataFrame(
                            [row.model_dump(mode="json") for row in execution.skipped]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                if execution.status == "completed":
                    st.json(execution.result["aggregate"])
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    **fold,
                                    "metrics": json.dumps(
                                        fold["metrics"], sort_keys=True
                                    ),
                                    "scaled_coefficients": json.dumps(
                                        fold["scaled_coefficients"], sort_keys=True
                                    ),
                                }
                                for fold in execution.result["folds"]
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                    st.dataframe(
                        pd.DataFrame(execution.result["predictions"]),
                        width="stretch",
                        hide_index=True,
                    )
                    st.success(f"Immutable baseline persisted to {execution.artifact_path}")
                else:
                    st.error(f"Baseline failed and was recorded: {execution.error}")

elif page == "Materialized Research":
    st.subheader("Research from immutable observation matrices")
    st.caption(
        "Load a hash-verified Gold matrix and run registered analysis without "
        "reloading M1 bars or recalculating features and targets."
    )
    materialized_partition = st.selectbox(
        "Matrix partition",
        ["discovery", "validation"],
        key="materialized_partition",
    )
    materialized_store = LocalStore()
    materialized_builder = BatchedObservationMatrixBuilder(
        LakePITRepository(materialized_store)
    )
    matrix_versions = materialized_builder.list_versions(
        partition=materialized_partition
    )
    if not matrix_versions:
        st.info(
            "No observation matrix is available in this partition. Run "
            "`materialize-observation-range` first."
        )
    else:
        version_by_label = {
            (
                f"{row['matrix_version']} · {row['observation_count']} rows · "
                f"{len(row['features'])} features"
            ): row
            for row in matrix_versions
        }
        selected_label = st.selectbox(
            "Immutable matrix version", list(version_by_label), key="matrix_version"
        )
        selected_summary = version_by_label[selected_label]
        if st.button("Load and verify matrix"):
            try:
                st.session_state["materialized_matrix"] = materialized_builder.load(
                    partition=materialized_partition,
                    matrix_version=selected_summary["matrix_version"],
                )
            except (KeyError, OSError, TypeError, ValueError) as exc:
                st.error(f"Matrix verification failed: {exc}")

        materialized_matrix = st.session_state.get("materialized_matrix")
        if (
            materialized_matrix is not None
            and materialized_matrix.matrix_version
            == selected_summary["matrix_version"]
            and materialized_matrix.definition["partition"]
            == materialized_partition
        ):
            a, b, c, d = st.columns(4)
            a.metric("Observations", len(materialized_matrix.observations))
            b.metric("Skipped", len(materialized_matrix.skipped))
            c.metric("Events", len(materialized_matrix.events))
            d.metric("Batches", len(materialized_matrix.batches))
            st.code(
                f"version={materialized_matrix.matrix_version}\n"
                f"output_hash={materialized_matrix.output_hash}",
                language="text",
            )
            matrix_features = [
                row["name"] for row in materialized_matrix.definition["features"]
            ]
            matrix_outcomes = [
                f"{name}_{horizon}m"
                for name in materialized_matrix.definition["target_names"]
                for horizon in materialized_matrix.definition["horizons_minutes"]
            ]
            materialized_mode = st.radio(
                "Registered analysis",
                ["Conditional cohort", "Fixed temporal baseline"],
                horizontal=True,
            )
            if materialized_mode == "Conditional cohort":
                condition_feature = st.selectbox(
                    "Condition feature", matrix_features, key="matrix_condition_feature"
                )
                condition_operator = st.selectbox(
                    "Operator",
                    ["gte", "gt", "lte", "lt", "eq", "ne", "between"],
                    key="matrix_condition_operator",
                )
                condition_value = st.number_input(
                    "Condition value", value=0.0, key="matrix_condition_value"
                )
                second_value = None
                if condition_operator == "between":
                    second_value = st.number_input(
                        "Upper bound", value=1.0, key="matrix_condition_upper"
                    )
                selected_outcome = st.selectbox(
                    "Outcome", matrix_outcomes, key="matrix_condition_outcome"
                )
                minimum_sample = st.number_input(
                    "Minimum matched sample",
                    min_value=1,
                    value=20,
                    key="matrix_condition_minimum_sample",
                )
                hypothesis = st.text_input(
                    "Conditional hypothesis",
                    value="The frozen condition changes the declared forward distribution.",
                    key="matrix_condition_hypothesis",
                )
                if st.button("Run registered materialized cohort"):
                    condition = CohortCondition(
                        feature=condition_feature,
                        operator=condition_operator,
                        value=float(condition_value),
                        second_value=(
                            float(second_value) if second_value is not None else None
                        ),
                    )
                    execution = ConditionalExperimentRunner(
                        materialized_store
                    ).run_materialized(
                        materialized_matrix,
                        outcome=selected_outcome,
                        conditions=[condition],
                        hypothesis=hypothesis,
                        minimum_sample=int(minimum_sample),
                        partition=materialized_partition,
                    )
                    st.write(
                        f"Experiment `{execution.experiment_id}`: **{execution.status}**"
                    )
                    if execution.status == "completed":
                        st.json(execution.result)
                        st.success(
                            "Completed directly from the immutable matrix; no source "
                            "bars were recalculated."
                        )
                    else:
                        st.error(
                            f"Experiment failed and was recorded: {execution.error}"
                        )
            else:
                baseline_features = st.multiselect(
                    "Matrix features",
                    matrix_features,
                    default=matrix_features[: min(2, len(matrix_features))],
                    max_selections=8,
                    key="matrix_baseline_features",
                )
                baseline_outcome = st.selectbox(
                    "Outcome", matrix_outcomes, key="matrix_baseline_outcome"
                )
                baseline_task = st.selectbox(
                    "Task",
                    ["regression", "classification"],
                    key="matrix_baseline_task",
                )
                baseline_folds = st.number_input(
                    "Expanding temporal folds",
                    min_value=2,
                    max_value=10,
                    value=3,
                    key="matrix_baseline_folds",
                )
                minimum_train = st.number_input(
                    "Minimum training observations",
                    min_value=2,
                    value=20,
                    key="matrix_baseline_minimum_train",
                )
                minimum_test = st.number_input(
                    "Minimum test observations",
                    min_value=1,
                    value=5,
                    key="matrix_baseline_minimum_test",
                )
                classification_threshold = 0.0
                if baseline_task == "classification":
                    classification_threshold = st.number_input(
                        "Positive-class outcome threshold",
                        value=0.0,
                        key="matrix_baseline_threshold",
                    )
                hypothesis = st.text_input(
                    "Baseline hypothesis",
                    value="The fixed model improves on its declared Dummy baseline out of time.",
                    key="matrix_baseline_hypothesis",
                )
                st.caption(
                    "Fixed Ridge alpha=1.0 / Logistic C=1.0; no tuning or model search."
                )
                if st.button("Run registered materialized baseline"):
                    if not baseline_features:
                        st.error("Select at least one matrix feature.")
                    else:
                        execution = BaselineExperimentRunner(
                            materialized_store
                        ).run_materialized(
                            materialized_matrix,
                            feature_names=baseline_features,
                            outcome=baseline_outcome,
                            hypothesis=hypothesis,
                            config=BaselineModelConfig(
                                task=baseline_task,
                                folds=int(baseline_folds),
                                minimum_train_observations=int(minimum_train),
                                minimum_test_observations=int(minimum_test),
                                classification_threshold=float(
                                    classification_threshold
                                ),
                            ),
                            partition=materialized_partition,
                        )
                        st.write(
                            f"Experiment `{execution.experiment_id}`: "
                            f"**{execution.status}**"
                        )
                        if execution.status == "completed":
                            st.json(execution.result["aggregate"])
                            st.success(
                                "Completed directly from the immutable matrix; no source "
                                "bars were recalculated."
                            )
                        else:
                            st.error(
                                f"Baseline failed and was recorded: {execution.error}"
                            )

elif page == "Experiment Audit":
    st.subheader("Experiment and selection-risk audit")
    audit_partition = st.selectbox(
        "Research partition",
        ["discovery", "validation", "final_holdout"],
        key="audit_partition",
    )
    nominal_alpha = st.number_input(
        "Nominal alpha (diagnostic only)",
        min_value=0.001,
        max_value=0.25,
        value=0.05,
        step=0.01,
    )
    audit_store = LocalStore()
    audit = ExperimentDiagnostics(audit_store).report(
        partition=audit_partition, nominal_alpha=float(nominal_alpha)
    )
    a, b, c, d = st.columns(4)
    a.metric("Registered attempts", audit["registered_attempt_count"])
    b.metric("Unique definitions", audit["unique_definition_count"])
    c.metric("Repeated attempts", audit["repeated_definition_attempt_count"])
    d.metric("Concentration warnings", audit["concentration_warning_count"])
    if audit["warnings"]:
        for warning in audit["warnings"]:
            st.warning(warning)
    else:
        st.info("No selection-risk warning is currently triggered in this partition.")
    resampling_fdr = audit["resampling_fdr"]
    st.markdown("**Cluster-permutation family correction**")
    e, f, g, h = st.columns(4)
    e.metric("Eligible permutation tests", resampling_fdr["eligible_test_count"])
    f.metric("Operational families", resampling_fdr["family_count"])
    g.metric(
        "BH discoveries",
        sum(row["bh_discovery_count"] for row in resampling_fdr["families"]),
    )
    h.metric(
        "BY discoveries",
        sum(row["by_discovery_count"] for row in resampling_fdr["families"]),
    )
    corrected_rows = [
        {
            "family": family["family_key"],
            **test,
        }
        for family in resampling_fdr["families"]
        for test in family["tests"]
    ]
    if corrected_rows:
        st.dataframe(pd.DataFrame(corrected_rows), width="stretch", hide_index=True)
    else:
        st.info(
            "No completed robustness experiment has a valid within-cluster "
            "permutation test in this partition."
        )
    st.caption(resampling_fdr["method_note"])
    st.json(audit)
    recent = ExperimentRegistry(audit_store).recent(
        partition=audit_partition, limit=100
    )
    st.markdown("**Recent registered attempts**")
    st.dataframe(pd.DataFrame(recent), width="stretch", hide_index=True)
    st.caption(audit["inferential_note"])

else:
    st.subheader("Architecture and Jev boundary")
    st.code(
        "Massive → immutable RAW → Bronze → Silver universe events → "
        "Feature Service/cache → Gold research datasets"
    )
    st.write(
        "Runner and Gapper remain distinct membership definitions. Both use the same feature vocabulary. "
        "Discovery, Validation and Final Holdout are separate partitions."
    )
    if st.button("Ask MockJev for a bounded direction"):
        state = {
            "universe_modes": ["runner_events", "gapper_events"],
            "feature_count": len(DEFAULT_FEATURE_REGISTRY.names()),
            "recent_experiments": [],
        }
        st.write(ResearchOrchestrator(MockJevAdapter()).propose_direction(state))
        st.caption("MockJev only: no real Jev/TypeSafe API is integrated in Phase 1.")
