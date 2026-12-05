import os
from datetime import datetime
from typing import Any, Dict
from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from app.schemas import (
    SensorReadingInput, PredictionOutput,
    AIChatRequest, AIChatResponse,
    WorkOrderRequest, WorkOrderResponse
)
from app.engine import engine_registry
from app.rul_model import rul_registry
from app.database import (
    init_db,
    check_db_health,
    hydrate_registries_from_db,
    save_telemetry_and_inference,
    save_work_order,
    save_chat_log,
)
from app.db_router import router as db_router
from app.config import MODEL_CONFIG, WARNING_THRESHOLD, CRITICAL_THRESHOLD
from rag_engine import ask_ai_assistant, generate_work_order, get_groq_api_key, get_gemini_api_key

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("=== AgriPulse Predictive Maintenance Service Starting ===")
    print(f"Operational Warning Threshold: {WARNING_THRESHOLD} | Critical Threshold: {CRITICAL_THRESHOLD}")
    init_db()
    hydrated = hydrate_registries_from_db(engine_registry, rul_registry)
    print(f"Database ready | Hydrated pumps: {hydrated}")
    yield
    print("=== AgriPulse Predictive Maintenance Service Shutting Down ===")

app = FastAPI(
    title="AgriPulse - Centrifugal Pump Predictive Maintenance Service",
    description="Causal Time-Series Anomaly Detection & Statistical Attribution for Industrial Irrigation Pumping Systems.",
    version="2.1.0",
    lifespan=lifespan
)

ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)

@app.get("/health", tags=["Monitoring"])
def health_check():
    """Returns dynamic service health, model load state, and active thresholds."""
    is_loaded = engine_registry.loaded_model is not None
    service_status = "HEALTHY" if is_loaded else "DEGRADED"

    rag_ready = bool(get_gemini_api_key() or get_groq_api_key())

    return {
        "status": service_status,
        "service": "agripulse-integrated-service",
        "model_loaded": is_loaded,
        "rag_available": rag_ready,
        "active_pumps_tracked": len(engine_registry.engines),
        "calibrated_thresholds": {
            "warning": WARNING_THRESHOLD,
            "critical": CRITICAL_THRESHOLD
        },
        "database": check_db_health(),
    }

@app.post("/predict", response_model=PredictionOutput, tags=["Inference"])
def predict_pump_health(payload: SensorReadingInput):
    """
    Ingests 1-minute telemetry packet, maintains 65-min causal rolling memory,
    and returns real-time risk score, health index, and statistical anomaly attribution.
    """
    try:
        engine = engine_registry.get_or_create(payload.pump_id)
        reading_dict = payload.model_dump()
        result = engine.process_reading(reading_dict)
        save_telemetry_and_inference(reading_dict, pred=result, endpoint_source="predict")
        return result
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Inference error processing telemetry: {str(e)}"
        )

@app.post("/ai/chat", response_model=AIChatResponse, tags=["AI Assistant"])
def chat_with_assistant(payload: AIChatRequest):
    """
    Interactive technical assistant for pump engineers and field technicians.
    Combines live telemetry diagnosis with retrieved ISO/ANSI/FMEA engineering standards.
    """
    try:
        response_text = ask_ai_assistant(
            user_query=payload.user_query,
            sensor_diagnostics=payload.sensor_diagnostics
        )
        model_name = "gemini" if get_gemini_api_key() else os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
        save_chat_log(payload.pump_id, payload.user_query, response_text, model_used=model_name)
        return {
            "response": response_text,
            "timestamp": datetime.utcnow(),
            "model": model_name
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"AI Assistant query error: {str(e)}"
        )

@app.post("/ai/work-order", response_model=WorkOrderResponse, tags=["Work Orders"])
def create_work_order(payload: WorkOrderRequest):
    """
    Generates a formal, production-ready Maintenance Work Order JSON payload.
    Uses RAG context (FMEA, LOTO safety checklist, spare parts, torque specs)
    with guaranteed deterministic fallback if LLM is offline.
    """
    try:
        wo = generate_work_order(payload.sensor_diagnostics)
        save_work_order(wo)
        return wo
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Work Order generation error: {str(e)}"
        )

@app.get("/config", tags=["Configuration"])
def get_service_config():
    """Returns active model metadata, sensor list, and validation metrics."""
    return MODEL_CONFIG



from app.rul_model import rul_registry
from app.schemas import RULPredictionOutput, SubsystemRULDetail  

@app.post("/rul", response_model=RULPredictionOutput, tags=["RUL"])
def predict_rul(payload: SensorReadingInput, daily_hours: float = 8.0):
    """
    **Model 3 — Hybrid Physics-Informed Remaining Useful Life (RUL)**

    Pipeline: Model-1 (ExtraTrees Risk) → Model-2 (Attribution) → Model-3 (RUL).

    - `daily_hours`: operating hours per calendar day (default 8 for irrigation schedule).
      Pass `daily_hours=24` for continuous industrial duty.
    - Returns per-subsystem Weibull wear breakdown, bottleneck component,
      maintenance urgency, and calendar-year life estimate.
    - Requires the same 61-min warm-up buffer as `/predict`; returns physics-only
      RUL (no ML blending) until `buffer_ready=true`.
    """
    try:
        reading_dict = payload.model_dump()

        ml_engine = engine_registry.get_or_create(payload.pump_id)
        pred = ml_engine.process_reading(reading_dict)

        ml_ready = pred.get("buffer_ready", False) is True
        rul_engine = rul_registry.get_or_create(
            payload.pump_id,
            mode=str(payload.mode or "industrial"),
            daily_operating_hours=float(daily_hours),
        )
        rul = rul_engine.update(reading_dict, predict_output=pred if ml_ready else None)
        save_telemetry_and_inference(reading_dict, pred=pred, rul=rul, endpoint_source="rul")

        ci = rul.get("rul_confidence_interval_hours", {})
        sub_raw: Dict[str, Any] = rul.get("subsystem_rul_breakdown") or rul.get("subsystem_breakdown") or {}
        sub_out: Dict[str, SubsystemRULDetail] = {
            k: SubsystemRULDetail(
                name=v["name"],
                design_life_hours=v["design_life_hours"],
                effective_age_hours=v["effective_age_hours"],
                remaining_life_hours=v["remaining_life_hours"],
                remaining_life_pct=v["remaining_life_pct"],
                stress_acceleration_factor=v["stress_acceleration_factor"],
                fmea_reference=v["fmea_reference"],
            )
            for k, v in sub_raw.items()
        }

        return RULPredictionOutput(
            pump_id=rul["pump_id"],
            timestamp=str(rul.get("timestamp", "")),
            mode=rul["mode"],
            buffer_ready=rul["buffer_ready"],
            buffer_samples=rul["buffer_samples"],
            total_monitored_hours=rul["total_monitored_hours"],
            estimation_basis=rul["estimation_basis"],
            rul_hours=rul["rul_hours"],
            rul_days=rul["rul_days"],
            rul_calendar_years=rul["rul_calendar_years"],
            daily_duty_hours=rul["daily_duty_hours"],
            rul_minutes=rul["rul_minutes"],
            rul_p10_conservative_hours=ci.get("p10_conservative", rul["rul_hours"] * 0.80),
            rul_p50_median_hours=ci.get("p50_median", rul["rul_hours"]),
            rul_p90_optimistic_hours=ci.get("p90_optimistic", rul["rul_hours"] * 1.20),
            health_index_pct=rul["health_index_pct"],
            remaining_life_pct=rul["remaining_life_pct"],
            overall_wear_acceleration_factor=rul["overall_wear_acceleration_factor"],
            confidence_score=rul["confidence_score"],
            bottleneck_subsystem=rul["bottleneck_subsystem"],
            bottleneck_subsystem_name=rul["bottleneck_subsystem_name"],
            active_fault_code=rul["active_fault_code"],
            active_fault_hypothesis=rul["active_fault_hypothesis"],
            maintenance_urgency=rul["maintenance_urgency"],
            recommended_action=rul["recommended_action"],
            fmea_reference=rul["fmea_reference"],
            subsystem_breakdown=sub_out,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"RUL inference error: {str(exc)}",
        )


app.include_router(db_router)
