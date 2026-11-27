"""
AgriPulse — Unified End-to-End Streamlit Test Bench (All 3 Models + RAG).

Standalone Streamlit application that tests the complete pipeline in one place
without modifying any existing repository files:
1. Model 1 (app/engine.py): StrictPumpRealTimeEngine + ExtraTreesClassifier + ISA-18.2 Debounce.
2. Model 2 (app/diagnostics.py): IndustrialDiagnosticEngine + Directional Patterns + Event-5 Flatline Guard.
3. Model 3 (app/rul_model.py): MachineRULModel (Hybrid Physics-Informed + Telemetry-Driven RUL).
4. RAG Engine (rag_engine.py): FMEA/ChromaDB Context Retrieval + Work Order Generator + AI Copilot Chat.

Run with:
    streamlit run test_all_models_streamlit.py
"""

import json
import os
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

# Ensure project root is on sys.path
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.engine import engine_registry
from app.rul_model import rul_registry
from rag_engine import (
    ask_ai_assistant,
    generate_work_order,
    get_context_for_diagnostics,
    get_gemini_api_key,
    get_groq_api_key,
)

st.set_page_config(
    page_title="AgriPulse — Full System Test Bench (3 Models + RAG)",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

PUMP_ID = "PUMP_FULL_TEST_01"

# --- Session State ---
if "history" not in st.session_state:
    st.session_state.history = []
if "last_pred" not in st.session_state:
    st.session_state.last_pred = None
if "last_rul" not in st.session_state:
    st.session_state.last_rul = None
if "current_minute" not in st.session_state:
    st.session_state.current_minute = 0
if "base_time" not in st.session_state:
    st.session_state.base_time = datetime(2026, 1, 1, 10, 0, 0)
if "active_wo" not in st.session_state:
    st.session_state.active_wo = None
if "rag_preview" not in st.session_state:
    st.session_state.rag_preview = ""
if "chat_messages" not in st.session_state:
    st.session_state.chat_messages = []


def _get_engines(mode: str, initial_hours: float, daily_hours: float = 8.0):
    ml_eng = engine_registry.get_or_create(PUMP_ID)
    rul_eng = rul_registry.get_or_create(
        PUMP_ID,
        mode=mode,
        initial_operating_hours=initial_hours,
        daily_operating_hours=daily_hours,
    )
    return ml_eng, rul_eng


def _step_pipeline(reading: dict, mode: str, initial_hours: float, daily_hours: float = 8.0):
    """Runs one reading sequentially through Model 1 + Model 2 -> Model 3."""
    ml_eng, rul_eng = _get_engines(mode, initial_hours, daily_hours)
    t0 = time.perf_counter()
    pred = ml_eng.process_reading(reading)
    rul = rul_eng.update(reading, predict_output=pred)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    pred["_latency_ms"] = elapsed_ms

    st.session_state.last_pred = pred
    st.session_state.last_rul = rul
    st.session_state.history.append(
        {
            "minute": st.session_state.current_minute,
            "status": pred["status"],
            "health_pct": pred["health_index_pct"],
            "risk_score": pred["smooth_risk_score"],
            "rul_hours": rul["rul_hours"],
            "wear_af": rul["overall_wear_acceleration_factor"],
        }
    )
    return pred, rul


def _jitter(val: float, pct: float = 0.01) -> float:
    return round(val * (1.0 + (random.random() - 0.5) * pct), 4)


def _baseline_reading(mode: str, minute_idx: int) -> dict:
    ts = (st.session_state.base_time + timedelta(minutes=minute_idx)).isoformat()
    if mode == "prototype":
        return {
            "pump_id": PUMP_ID,
            "timestamp": ts,
            "mode": "prototype",
            "sensor_00": _jitter(0.25, 0.04),
            "sensor_04": _jitter(2500.0, 0.01),
            "sensor_05": _jitter(2.20, 0.03),
            "sensor_11": _jitter(2.20, 0.03),
            "sensor_13": _jitter(0.15, 0.04),
            "sensor_28": _jitter(5.00, 0.03),
            "sensor_40": _jitter(32.0, 0.02),
        }
    return {
        "pump_id": PUMP_ID,
        "timestamp": ts,
        "mode": "industrial",
        "sensor_00": _jitter(1.50, 0.02),
        "sensor_04": _jitter(634.0, 0.005),
        "sensor_05": _jitter(76.0, 0.01),
        "sensor_11": _jitter(48.0, 0.01),
        "sensor_13": _jitter(2.00, 0.02),
        "sensor_28": _jitter(1055.0, 0.005),
        "sensor_40": _jitter(55.0, 0.01),
    }


def _build_reading_from_inputs(
    mode: str,
    minute_idx: int,
    s00: float,
    s04: float,
    s05: float,
    s11: float,
    s13: float,
    s28: float,
    s40: float,
    add_micro_noise: bool = True,
) -> dict:
    ts = (st.session_state.base_time + timedelta(minutes=minute_idx)).isoformat()
    j = 0.004 if add_micro_noise else 0.0
    # Avoid perturbing exact zero on flatline tests
    def _val(x: float) -> float:
        if x == 0.0 or not add_micro_noise:
            return float(x)
        return _jitter(float(x), j)

    return {
        "pump_id": PUMP_ID,
        "timestamp": ts,
        "mode": mode,
        "sensor_00": _val(s00),
        "sensor_04": _val(s04),
        "sensor_05": _val(s05),
        "sensor_11": _val(s11),
        "sensor_13": _val(s13),
        "sensor_28": _val(s28),
        "sensor_40": _val(s40),
    }


# --- SIDEBAR ---
st.sidebar.title("🎛️ Full System Test Controller")

operating_mode = st.sidebar.selectbox("Operating Mode", ["industrial", "prototype"])
initial_hours = st.sidebar.number_input(
    "Initial Operating Hours (for RUL)", min_value=0.0, max_value=30000.0, value=0.0, step=100.0
)
daily_hours = st.sidebar.number_input(
    "Daily Operating Hours (hrs/day)", min_value=1.0, max_value=24.0, value=8.0, step=1.0
)

import rag_engine

with st.sidebar.expander("🔑 Optional LLM & RAG Settings"):
    gem_input = st.text_input("GEMINI_API_KEY", type="password", placeholder="Paste key or leave empty")
    groq_input = st.text_input("GROQ_API_KEY", type="password", placeholder="Paste key or leave empty")
    use_chroma = st.checkbox(
        "Enable ChromaDB Vector Search (loads HuggingFace embeddings; slower on first run)",
        value=False,
    )
    if gem_input.strip():
        os.environ["GEMINI_API_KEY"] = gem_input.strip()
    if groq_input.strip():
        os.environ["GROQ_API_KEY"] = groq_input.strip()
    rag_engine.DB_DIR = str(ROOT_DIR / "chroma_db") if use_chroma else str(ROOT_DIR / "_chroma_disabled")

gem_active = bool(get_gemini_api_key())
groq_active = bool(get_groq_api_key())
if gem_active:
    st.sidebar.success("🤖 LLM Active: Google Gemini")
elif groq_active:
    st.sidebar.success("🤖 LLM Active: Groq LLaMA-3")
else:
    st.sidebar.info("ℹ️ LLM Offline: RAG Retrieval & Deterministic Work Order Fallback Active")

st.sidebar.markdown("---")
preset = st.sidebar.selectbox(
    "⚡ Scenario / Fault Preset",
    [
        "🟢 Normal Baseline",
        "🔴 Coupling Misalignment (Event 6)",
        "🔥 Bearing Overheating / Lubrication Starvation",
        "🟠 Impeller Binding / Clogging",
        "🟡 Hydraulic Cavitation",
        "🔵 Dry Running / Loss of Prime",
        "⚡ Electrical Phase Imbalance",
        "🟣 Sensor Flatline / Decoupling (Event 5)",
        "⚙️ Custom Manual Values",
    ],
)

if operating_mode == "industrial":
    PRESETS = {
        "Normal": {"s00": 1.50, "s04": 634.0, "s05": 76.0, "s11": 48.0, "s13": 2.00, "s28": 1055.0, "s40": 55.0},
        "Coupling": {"s00": 3.20, "s04": 631.0, "s05": 79.0, "s11": 50.0, "s13": 9.20, "s28": 1048.0, "s40": 66.0},
        "Overheating": {"s00": 1.70, "s04": 633.0, "s05": 77.0, "s11": 49.0, "s13": 2.10, "s28": 1052.0, "s40": 86.0},
        "Binding": {"s00": 1.85, "s04": 585.0, "s05": 95.0, "s11": 57.0, "s13": 2.30, "s28": 710.0, "s40": 69.0},
        "Cavitation": {"s00": 3.50, "s04": 631.0, "s05": 73.0, "s11": 47.0, "s13": 2.20, "s28": 670.0, "s40": 57.0},
        "Dry Running": {"s00": 1.80, "s04": 648.0, "s05": 24.0, "s11": 18.0, "s13": 2.10, "s28": 1060.0, "s40": 76.0},
        "Imbalance": {"s00": 1.70, "s04": 626.0, "s05": 92.0, "s11": 36.0, "s13": 2.10, "s28": 1040.0, "s40": 64.0},
        "Flatline": {"s00": 0.38, "s04": 202.0, "s05": 0.00, "s11": 48.0, "s13": 0.00, "s28": 233.0, "s40": 35.0},
    }
else:
    PRESETS = {
        "Normal": {"s00": 0.25, "s04": 2500.0, "s05": 2.20, "s11": 2.20, "s13": 0.15, "s28": 5.00, "s40": 32.0},
        "Coupling": {"s00": 0.85, "s04": 2300.0, "s05": 3.40, "s11": 3.40, "s13": 0.82, "s28": 3.80, "s40": 42.0},
        "Overheating": {"s00": 0.28, "s04": 2480.0, "s05": 2.30, "s11": 2.30, "s13": 0.18, "s28": 4.90, "s40": 58.0},
        "Binding": {"s00": 0.78, "s04": 2150.0, "s05": 3.90, "s11": 3.90, "s13": 0.45, "s28": 1.50, "s40": 41.0},
        "Cavitation": {"s00": 0.90, "s04": 2450.0, "s05": 2.00, "s11": 2.00, "s13": 0.22, "s28": 1.40, "s40": 34.0},
        "Dry Running": {"s00": 0.45, "s04": 2650.0, "s05": 0.60, "s11": 0.60, "s13": 0.20, "s28": 0.20, "s40": 54.0},
        "Imbalance": {"s00": 0.30, "s04": 2350.0, "s05": 3.80, "s11": 1.60, "s13": 0.18, "s28": 4.70, "s40": 39.0},
        "Flatline": {"s00": 0.00, "s04": 0.00, "s05": 0.00, "s11": 2.20, "s13": 0.00, "s28": 0.00, "s40": 25.0},
    }

vals = PRESETS["Normal"]
for key in PRESETS:
    if key in preset:
        vals = PRESETS[key]
        break

is_flatline_preset = "Flatline" in preset

s00 = st.sidebar.number_input("sensor_00 (Motor DE Vib)", value=float(vals["s00"]), step=0.1)
s04 = st.sidebar.number_input("sensor_04 (Motor Speed)", value=float(vals["s04"]), step=5.0)
s05 = st.sidebar.number_input("sensor_05 (Current A / DC)", value=float(vals["s05"]), step=0.5)
s11 = st.sidebar.number_input("sensor_11 (Current B / Tap)", value=float(vals["s11"]), step=0.5)
s13 = st.sidebar.number_input("sensor_13 (Coupling Vib)", value=float(vals["s13"]), step=0.2)
s28 = st.sidebar.number_input("sensor_28 (Stage-2 Speed / Flow)", value=float(vals["s28"]), step=5.0)
s40 = st.sidebar.number_input("sensor_40 (Thrust Bearing Temp °C)", value=float(vals["s40"]), step=1.0)

c1, c2 = st.sidebar.columns(2)
if c1.button("⏩ 61m Warmup", use_container_width=True):
    with st.spinner("Warming up all 3 models (61 mins baseline)..."):
        for _ in range(61):
            st.session_state.current_minute += 1
            r = _baseline_reading(operating_mode, st.session_state.current_minute)
            _step_pipeline(r, operating_mode, initial_hours, daily_hours)
        st.success("Warm-up complete! Ready for fault injection.")

if c2.button("▶️ Ingest 1-Min", use_container_width=True):
    st.session_state.current_minute += 1
    r = _build_reading_from_inputs(
        operating_mode, st.session_state.current_minute, s00, s04, s05, s11, s13, s28, s40,
        add_micro_noise=not is_flatline_preset,
    )
    _step_pipeline(r, operating_mode, initial_hours, daily_hours)

if st.sidebar.button("⏩⏩ Inject 10 Consecutive Mins (Pass ISA-18.2)", type="primary", use_container_width=True):
    with st.spinner("Streaming 10 consecutive minutes of selected telemetry..."):
        for _ in range(10):
            st.session_state.current_minute += 1
            r = _build_reading_from_inputs(
                operating_mode, st.session_state.current_minute, s00, s04, s05, s11, s13, s28, s40,
                add_micro_noise=not is_flatline_preset,
            )
            _step_pipeline(r, operating_mode, initial_hours, daily_hours)
    st.success("10 minutes ingested! Check WARNING/CRITICAL escalation & RUL.")

if st.sidebar.button("🔄 Reset Everything", use_container_width=True):
    st.session_state.history = []
    st.session_state.last_pred = None
    st.session_state.last_rul = None
    st.session_state.current_minute = 0
    st.session_state.active_wo = None
    st.session_state.rag_preview = ""
    st.session_state.chat_messages = []
    engine_registry.engines.pop(PUMP_ID, None)
    rul_registry.models.pop(PUMP_ID, None)
    st.rerun()


# --- MAIN PAGE ---
st.title("⚙️ AgriPulse — Unified End-to-End Test Bench")
st.caption("Model 1 (ExtraTrees Risk) + Model 2 (Directional Diagnostics) + Model 3 (Hybrid RUL) + RAG Copilot")

pred = st.session_state.last_pred
rul = st.session_state.last_rul

if not pred or not rul:
    st.info(
        "👈 ابدأ بالضغط على **'⏩ 61m Warmup'** في القائمة الجانبية لملء الـ 61 دقيقة الأساسية، "
        "ثم اختر أي عطل واضغط **'⏩⏩ Inject 10 Consecutive Mins'** لتجربة الـ 3 موديلات والـ RAG معاً."
    )
else:
    # --- TOP KPIs ---
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        st.metric("Model 1 Status", pred["status"], f"Debounce: {pred['persistence_active_mins']} min")
    with k2:
        st.metric("Risk Score (Smooth)", f"{pred['smooth_risk_score']:.4f}", f"ML Used: {pred['model_used']}")
    with k3:
        st.metric("Health Index", f"{rul['health_index_pct']:.1f}%", f"Wear AF: {rul['overall_wear_acceleration_factor']}x")
    with k4:
        if rul["rul_hours"] < 24:
            rul_display = f"{rul['rul_hours']} hrs ({rul['rul_minutes']} min)"
        elif rul.get("rul_calendar_years", 0) >= 1.0:
            rul_display = f"{rul['rul_calendar_years']} yrs ({int(rul['rul_hours'])} hrs)"
        else:
            rul_display = f"{rul['rul_hours']} hrs ({rul['rul_days']} d)"
        st.metric(f"Model 3 RUL ({int(daily_hours)}h/day)", rul_display, f"Conf: {int(rul['confidence_score']*100)}%")
    with k5:
        st.metric("Bottleneck Subsystem", rul["bottleneck_subsystem_name"], rul["maintenance_urgency"])

    st.markdown("---")

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "🧠 Model 1 & 2: Anomaly & Diagnostics",
            "⏳ Model 3: RUL & Subsystem Wear",
            "📚 RAG Retrieval & Work Order",
            "💬 AI Copilot Chat & Verification Guide",
        ]
    )

    # --- TAB 1: MODEL 1 & 2 ---
    with tab1:
        col_a, col_b = st.columns([6, 4])
        with col_a:
            st.subheader("📈 Live Trajectory (Health, Risk & RUL)")
            if len(st.session_state.history) > 1:
                df_h = pd.DataFrame(st.session_state.history).set_index("minute")
                st.line_chart(df_h[["health_pct"]])
                st.line_chart(df_h[["risk_score"]])
            else:
                st.info("Ingest more minutes to view timeline curves.")

            contribs = pred.get("sensor_contributions_pct")
            if contribs:
                st.subheader("📊 Model 2: Sensor Anomaly Contributions (%)")
                c_df = pd.DataFrame(list(contribs.items()), columns=["Sensor", "Contribution %"]).sort_values("Contribution %")
                st.bar_chart(c_df.set_index("Sensor"), horizontal=True)

        with col_b:
            st.subheader("🔬 Model 2: Diagnostic Attribution")
            if pred.get("stagnation_alerts"):
                st.error("⚠️ Event-5 Sensor Flatline / Decoupling Detected!")
                st.json(pred["stagnation_alerts"])

            if pred.get("attribution_summary"):
                st.json(pred["attribution_summary"])
            else:
                st.success("Model 1 status is NORMAL / INITIALIZING (no active alarm attribution triggered yet).")

            if pred.get("ranked_anomalies"):
                st.markdown("**Ranked Sensor Deviations:**")
                st.dataframe(pd.DataFrame(pred["ranked_anomalies"]), use_container_width=True)

    # --- TAB 2: MODEL 3 (RUL) ---
    with tab2:
        r_left, r_right = st.columns([6, 4])
        with r_left:
            st.subheader("⏳ Subsystem Remaining Useful Life Breakdown")
            rows = []
            for k, v in rul["subsystem_rul_breakdown"].items():
                rows.append(
                    {
                        "Key": k,
                        "Subsystem": v["name"],
                        "Design Life (h)": v["design_life_hours"],
                        "Effective Age (h)": v["effective_age_hours"],
                        "Remaining (h)": v["remaining_life_hours"],
                        "Remaining (%)": v["remaining_life_pct"],
                        "Stress AF": f"{v['stress_acceleration_factor']}x",
                        "FMEA": v["fmea_reference"],
                    }
                )
            df_sub = pd.DataFrame(rows)
            st.dataframe(df_sub, use_container_width=True)
            st.bar_chart(df_sub.set_index("Subsystem")["Remaining (%)"])

        with r_right:
            st.subheader("📐 RUL Prognostic Summary")
            ci = rul["rul_confidence_interval_hours"]
            st.markdown(
                f"""
- **Estimation Basis:** `{rul['estimation_basis']}`
- **Confidence Interval (P10 – P50 – P90):** `{ci['p10_conservative']}` – **`{ci['p50_median']}`** – `{ci['p90_optimistic']}` hours
- **Bottleneck Subsystem:** `{rul['bottleneck_subsystem_name']}`
- **Active Fault Code:** `{rul['active_fault_code']}`
- **Fault Hypothesis:** {rul['active_fault_hypothesis']}
- **FMEA Reference:** `{rul['fmea_reference']}`
- **Standard:** `{rul['standard_reference']}`
- **Recommended Action:** {rul['recommended_action']}
"""
            )
            if st.button(f"🛠️ Simulate Maintenance Reset on '{rul['bottleneck_subsystem']}'"):
                _, rul_eng = _get_engines(operating_mode, initial_hours, daily_hours)
                rul_eng.reset_subsystem_after_maintenance(rul["bottleneck_subsystem"])
                st.success(f"Reset effective age of {rul['bottleneck_subsystem_name']}! Ingest 1-Min to see updated RUL.")

    # --- TAB 3: RAG RETRIEVAL & WORK ORDER ---
    with tab3:
        st.subheader("📚 RAG Knowledge Retrieval + Autonomous Work Order")
        combined_diag = dict(pred)
        combined_diag["rul_hours"] = rul["rul_hours"]
        combined_diag["bottleneck_subsystem"] = rul["bottleneck_subsystem_name"]
        combined_diag["rul_urgency"] = rul["maintenance_urgency"]
        if not combined_diag.get("attribution_summary"):
            combined_diag["attribution_summary"] = {
                "fault_category": rul["active_fault_code"],
                "hypothesis_title": rul["active_fault_hypothesis"],
                "fmea_reference_file": rul["fmea_reference"],
                "recommended_primary_action": rul["recommended_action"],
            }

        col_rag1, col_rag2 = st.columns(2)
        with col_rag1:
            query_for_rag = st.text_input(
                "RAG Retrieval Query",
                value=f"{rul['active_fault_hypothesis']} {rul['fmea_reference']}",
            )
            if st.button("🔍 Test RAG Context Retrieval", use_container_width=True):
                with st.spinner("Querying FMEA docs & ChromaDB..."):
                    st.session_state.rag_preview = get_context_for_diagnostics(combined_diag, query_for_rag)
            if st.session_state.rag_preview:
                st.text_area("Retrieved Engineering Context (FMEA + ChromaDB)", st.session_state.rag_preview, height=350)

        with col_rag2:
            if st.button("⚡ Generate Maintenance Work Order", type="primary", use_container_width=True):
                with st.spinner("Generating Work Order via RAG..."):
                    st.session_state.active_wo = generate_work_order(combined_diag)
            if st.session_state.active_wo:
                st.json(st.session_state.active_wo)

    # --- TAB 4: AI COPILOT CHAT + VERIFICATION GUIDE ---
    with tab4:
        st.subheader("💬 AI Maintenance Copilot (All 3 Models + RAG Context)")
        with st.expander("✅ جرب تكتب إيه عشان تتأكد إن كل حاجة شغالة؟ (Verification Checklist)", expanded=True):
            st.markdown(
                """
1. اضغط **⏩ 61m Warmup** -> المفروض `Status = NORMAL`, `Health ≈ 100%`, `RUL ≈ 4970 hrs`.
2. اختار عطل **🔴 Coupling Misalignment (Event 6)** واضغط **⏩⏩ Inject 10 Consecutive Mins** -> المفروض:
   - **Model 1:** يتحول إلى `CRITICAL` و`Risk Score > 0.3691`
   - **Model 2:** يطلع `MECHANICAL_COUPLING_ALIGNMENT` على `sensor_13`
   - **Model 3 (RUL):** الـ `RUL` ينزل لأقل من ساعة والـ `Bottleneck` يبقى `Flexible Shaft Coupling Assembly`
3. ادخل تاب **📚 RAG Retrieval & Work Order** واضغط **Test RAG Context Retrieval** ثم **Generate Maintenance Work Order** -> هيرجعلك ملف `fmea_coupling_misalignment_and_wear.md` وخطوات LOTO كاملة.
4. اسأل الشات تحت سؤال زي: **`ما هي حالة الطلمبة الآن وكم العمر الافتراضي المتبقي وما سبب العطل وخطوات الصيانة حسب ISO 10816-3؟`**
"""
            )

        for m in st.session_state.chat_messages:
            with st.chat_message(m["role"]):
                st.markdown(m["content"])

        user_q = st.chat_input("اكتب سؤالك هنا للمساعد الهندسي...")
        if user_q:
            st.session_state.chat_messages.append({"role": "user", "content": user_q})
            with st.chat_message("user"):
                st.markdown(user_q)
            with st.chat_message("assistant"):
                with st.spinner("جاري استدعاء RAG + قراءات الموديلات الثلاثة..."):
                    enriched_diag = dict(pred)
                    enriched_diag["rul_assessment"] = {
                        "rul_hours": rul["rul_hours"],
                        "rul_days": rul["rul_days"],
                        "rul_minutes": rul["rul_minutes"],
                        "bottleneck_subsystem": rul["bottleneck_subsystem_name"],
                        "wear_acceleration_factor": rul["overall_wear_acceleration_factor"],
                        "active_fault": rul["active_fault_hypothesis"],
                        "fmea_reference": rul["fmea_reference"],
                    }
                    reply = ask_ai_assistant(user_q, enriched_diag)
                    st.markdown(reply)
                    st.session_state.chat_messages.append({"role": "assistant", "content": reply})

