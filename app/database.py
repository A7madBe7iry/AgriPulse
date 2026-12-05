"""
AgriPulse Database Layer (PostgreSQL for Railway / SQLite fallback for local dev).

Persists:
- Pump assets & duty-cycle configuration (`pumps`)
- 1-minute sensor telemetry packets (`telemetry_readings`)
- Model 1 + 2 + 3 inference & RUL history (`inference_records`)
- Cumulative subsystem wear age for RUL continuity across restarts (`pump_subsystem_state`)
- Generated Maintenance Work Orders (`work_orders`)
- AI Copilot Q&A audit logs (`ai_chat_logs`)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    desc,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

logger = logging.getLogger("agripulse.db")


def _preferred_pg_scheme() -> str:
    """Chooses installed PostgreSQL DBAPI driver compatible with SQLAlchemy 2.0 & 2.1+."""
    try:
        import psycopg  # noqa: F401
        return "postgresql+psycopg://"
    except ImportError:
        pass
    try:
        import psycopg2  # noqa: F401
        return "postgresql+psycopg2://"
    except ImportError:
        pass
    return "postgresql+psycopg2://"


def _sanitize_url(raw: str) -> str:
    val = raw.strip().strip('"').strip("'")
    # Ignore unresolved template placeholders such as ${{Postgres.DATABASE_URL}}
    if not val or "${{" in val or "}}" in val:
        return ""
    if val.startswith("postgres://"):
        val = "postgresql://" + val[len("postgres://") :]
    if val.startswith("postgresql://"):
        val = _preferred_pg_scheme() + val[len("postgresql://") :]
    return val


def _resolve_database_url() -> str:
    for env_key in ("DATABASE_URL", "DATABASE_PRIVATE_URL", "DATABASE_PUBLIC_URL", "POSTGRES_URL"):
        cleaned = _sanitize_url(os.getenv(env_key, ""))
        if cleaned:
            return cleaned

    # Fallback: build PostgreSQL URI from standard PG* environment variables if present
    pg_host = os.getenv("PGHOST", "").strip()
    pg_user = os.getenv("PGUSER", "").strip()
    pg_pass = os.getenv("PGPASSWORD", "").strip()
    pg_db = os.getenv("PGDATABASE", "").strip()
    pg_port = os.getenv("PGPORT", "5432").strip() or "5432"
    if pg_host and pg_user and pg_db and "${{" not in pg_host:
        from urllib.parse import quote_plus

        return f"{_preferred_pg_scheme()}{quote_plus(pg_user)}:{quote_plus(pg_pass)}@{pg_host}:{pg_port}/{pg_db}"

    return "sqlite:///./agripulse_local.db"


DATABASE_URL = _resolve_database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite")
_DB_CONFIG_ERROR: Optional[str] = None


def _build_engine():
    global DATABASE_URL, IS_SQLITE, _DB_CONFIG_ERROR
    kwargs: Dict[str, Any] = {"pool_pre_ping": True}
    if IS_SQLITE:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["connect_args"] = {"connect_timeout": 5}

    try:
        return create_engine(DATABASE_URL, **kwargs)
    except Exception as exc:
        _DB_CONFIG_ERROR = f"Invalid DATABASE_URL ({exc}); falling back to local SQLite."
        logger.error(_DB_CONFIG_ERROR)
        DATABASE_URL = "sqlite:///./agripulse_local.db"
        IS_SQLITE = True
        return create_engine(
            DATABASE_URL,
            pool_pre_ping=True,
            connect_args={"check_same_thread": False},
        )


engine = _build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val.replace(tzinfo=None) if val.tzinfo else val
    if isinstance(val, str) and val.strip():
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt.replace(tzinfo=None) if dt.tzinfo else dt
        except Exception:
            pass
    return _utcnow()


# ---------------------------------------------------------------------------
# ORM Models
# ---------------------------------------------------------------------------


class PumpAsset(Base):
    __tablename__ = "pumps"

    pump_id = Column(String(64), primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    mode = Column(String(32), nullable=False, default="industrial")
    daily_operating_hours = Column(Float, nullable=False, default=8.0)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class TelemetryReading(Base):
    __tablename__ = "telemetry_readings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pump_id = Column(String(64), ForeignKey("pumps.pump_id", ondelete="CASCADE"), nullable=False, index=True)
    timestamp = Column(DateTime, nullable=False, index=True)
    mode = Column(String(32), nullable=False, default="industrial")
    sensor_00 = Column(Float, nullable=False)
    sensor_04 = Column(Float, nullable=False)
    sensor_05 = Column(Float, nullable=False)
    sensor_11 = Column(Float, nullable=False)
    sensor_13 = Column(Float, nullable=False)
    sensor_28 = Column(Float, nullable=False)
    sensor_40 = Column(Float, nullable=False)
    sensor_48 = Column(Float, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class InferenceRecord(Base):
    __tablename__ = "inference_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pump_id = Column(String(64), ForeignKey("pumps.pump_id", ondelete="CASCADE"), nullable=False, index=True)
    timestamp = Column(DateTime, nullable=False, index=True)
    endpoint_source = Column(String(16), nullable=False, default="predict")
    status = Column(String(32), nullable=False)
    health_index_pct = Column(Float, nullable=False)
    risk_score = Column(Float, nullable=True)
    smooth_risk_score = Column(Float, nullable=True)
    attributed_sensor = Column(String(32), nullable=True)
    fault_category = Column(String(128), nullable=True)
    hypothesis_title = Column(String(256), nullable=True)
    rul_hours = Column(Float, nullable=True)
    rul_calendar_years = Column(Float, nullable=True)
    bottleneck_subsystem = Column(String(64), nullable=True)
    active_fault_code = Column(String(64), nullable=True)
    maintenance_urgency = Column(String(64), nullable=True)
    wear_acceleration_factor = Column(Float, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class SubsystemWearState(Base):
    __tablename__ = "pump_subsystem_state"
    __table_args__ = (UniqueConstraint("pump_id", "subsystem_key", name="uq_pump_subsystem"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    pump_id = Column(String(64), ForeignKey("pumps.pump_id", ondelete="CASCADE"), nullable=False, index=True)
    subsystem_key = Column(String(64), nullable=False, index=True)
    subsystem_name = Column(String(128), nullable=False)
    design_life_hours = Column(Float, nullable=False)
    effective_age_hours = Column(Float, nullable=False, default=0.0)
    remaining_life_hours = Column(Float, nullable=False, default=0.0)
    remaining_life_pct = Column(Float, nullable=False, default=100.0)
    smoothed_af = Column(Float, nullable=False, default=1.0)
    last_maintenance_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class WorkOrderRecord(Base):
    __tablename__ = "work_orders"

    work_order_id = Column(String(64), primary_key=True, index=True)
    pump_id = Column(String(64), ForeignKey("pumps.pump_id", ondelete="CASCADE"), nullable=False, index=True)
    urgency = Column(String(128), nullable=False)
    failure_diagnosis = Column(Text, nullable=False)
    standards_reference = Column(String(256), nullable=False)
    immediate_mitigation_json = Column(Text, nullable=False)
    loto_safety_steps_json = Column(Text, nullable=False)
    inspection_checklist_json = Column(Text, nullable=False)
    required_parts_and_tools_json = Column(Text, nullable=False)
    estimated_downtime_hours = Column(Float, nullable=False, default=1.5)
    llm_generated = Column(Boolean, nullable=False, default=False)
    status = Column(String(32), nullable=False, default="OPEN", index=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class AIChatLog(Base):
    __tablename__ = "ai_chat_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pump_id = Column(String(64), nullable=True, index=True)
    user_query = Column(Text, nullable=False)
    ai_response = Column(Text, nullable=False)
    model_used = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


# ---------------------------------------------------------------------------
# Lifecycle & Health Helpers
# ---------------------------------------------------------------------------


def init_db() -> bool:
    """Creates all database tables if they do not exist."""
    try:
        Base.metadata.create_all(bind=engine)
        logger.info("Database tables verified/created successfully (%s)", "SQLite" if IS_SQLITE else "PostgreSQL")
        return True
    except Exception as exc:
        logger.error("Database initialization failed: %s", exc)
        return False


def check_db_health() -> Dict[str, Any]:
    """Tests live DB connectivity without leaking credentials."""
    dialect = "sqlite" if IS_SQLITE else "postgresql"
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            pumps_count = db.query(PumpAsset).count()
        res: Dict[str, Any] = {"connected": True, "backend": dialect, "persisted_pumps": pumps_count}
        if _DB_CONFIG_ERROR:
            res["warning"] = _DB_CONFIG_ERROR
        return res
    except Exception as exc:
        res = {"connected": False, "backend": dialect, "error": str(exc)}
        if _DB_CONFIG_ERROR:
            res["warning"] = _DB_CONFIG_ERROR
        return res


def _ensure_pump_in_session(
    db: Session,
    pump_id: str,
    name: Optional[str] = None,
    mode: str = "industrial",
    daily_operating_hours: Optional[float] = None,
) -> PumpAsset:
    pump = db.query(PumpAsset).filter(PumpAsset.pump_id == pump_id).first()
    if pump is None:
        pump = PumpAsset(
            pump_id=pump_id,
            name=name or pump_id,
            mode=mode or "industrial",
            daily_operating_hours=float(daily_operating_hours or 8.0),
        )
        db.add(pump)
        db.flush()
    else:
        if name:
            pump.name = name
        if mode:
            pump.mode = mode
        if daily_operating_hours is not None:
            pump.daily_operating_hours = float(daily_operating_hours)
        pump.updated_at = _utcnow()
    return pump


def upsert_pump(
    pump_id: str,
    name: Optional[str] = None,
    mode: str = "industrial",
    daily_operating_hours: float = 8.0,
) -> Dict[str, Any]:
    with SessionLocal() as db:
        pump = _ensure_pump_in_session(
            db,
            pump_id=pump_id,
            name=name,
            mode=mode,
            daily_operating_hours=daily_operating_hours,
        )
        db.commit()
        db.refresh(pump)
        return {
            "pump_id": pump.pump_id,
            "name": pump.name,
            "mode": pump.mode,
            "daily_operating_hours": pump.daily_operating_hours,
            "created_at": pump.created_at.isoformat(),
            "updated_at": pump.updated_at.isoformat(),
        }


# ---------------------------------------------------------------------------
# Persistence Write Hooks (Fault-Tolerant)
# ---------------------------------------------------------------------------


def save_telemetry_and_inference(
    reading: Dict[str, Any],
    pred: Optional[Dict[str, Any]] = None,
    rul: Optional[Dict[str, Any]] = None,
    endpoint_source: str = "predict",
) -> None:
    """Persists incoming sensor packet, ML/RUL inference snapshot, and subsystem wear."""
    pump_id = str(reading.get("pump_id", "PUMP_001"))
    mode = str(reading.get("mode") or "industrial")
    ts = _parse_dt(reading.get("timestamp"))
    daily_hrs = float(rul.get("daily_duty_hours", 8.0)) if rul else None

    try:
        with SessionLocal() as db:
            _ensure_pump_in_session(db, pump_id=pump_id, mode=mode, daily_operating_hours=daily_hrs)

            tel = TelemetryReading(
                pump_id=pump_id,
                timestamp=ts,
                mode=mode,
                sensor_00=float(reading.get("sensor_00", 0.0)),
                sensor_04=float(reading.get("sensor_04", 0.0)),
                sensor_05=float(reading.get("sensor_05", 0.0)),
                sensor_11=float(reading.get("sensor_11", 0.0)),
                sensor_13=float(reading.get("sensor_13", 0.0)),
                sensor_28=float(reading.get("sensor_28", 0.0)),
                sensor_40=float(reading.get("sensor_40", 0.0)),
                sensor_48=float(reading["sensor_48"]) if reading.get("sensor_48") is not None else None,
            )
            db.add(tel)

            summary = (pred or {}).get("attribution_summary") or {}
            if not isinstance(summary, dict):
                summary = {}

            inf = InferenceRecord(
                pump_id=pump_id,
                timestamp=ts,
                endpoint_source=endpoint_source,
                status=str((pred or {}).get("status") or (rul or {}).get("maintenance_urgency") or "UNKNOWN"),
                health_index_pct=float(
                    (rul or {}).get("health_index_pct", (pred or {}).get("health_index_pct", 100.0))
                ),
                risk_score=float(pred["risk_score"]) if pred and pred.get("risk_score") is not None else None,
                smooth_risk_score=(
                    float(pred["smooth_risk_score"]) if pred and pred.get("smooth_risk_score") is not None else None
                ),
                attributed_sensor=(pred or {}).get("attributed_sensor"),
                fault_category=summary.get("fault_category"),
                hypothesis_title=summary.get("hypothesis_title") or (rul or {}).get("active_fault_hypothesis"),
                rul_hours=float(rul["rul_hours"]) if rul and rul.get("rul_hours") is not None else None,
                rul_calendar_years=(
                    float(rul["rul_calendar_years"]) if rul and rul.get("rul_calendar_years") is not None else None
                ),
                bottleneck_subsystem=(rul or {}).get("bottleneck_subsystem"),
                active_fault_code=(rul or {}).get("active_fault_code"),
                maintenance_urgency=(rul or {}).get("maintenance_urgency"),
                wear_acceleration_factor=(
                    float(rul["overall_wear_acceleration_factor"])
                    if rul and rul.get("overall_wear_acceleration_factor") is not None
                    else None
                ),
            )
            db.add(inf)

            if rul:
                breakdown = rul.get("subsystem_rul_breakdown") or rul.get("subsystem_breakdown") or {}
                for sub_key, detail in breakdown.items():
                    row = (
                        db.query(SubsystemWearState)
                        .filter(
                            SubsystemWearState.pump_id == pump_id,
                            SubsystemWearState.subsystem_key == sub_key,
                        )
                        .first()
                    )
                    if row is None:
                        row = SubsystemWearState(
                            pump_id=pump_id,
                            subsystem_key=sub_key,
                            subsystem_name=str(detail.get("name", sub_key)),
                            design_life_hours=float(detail.get("design_life_hours", 0.0)),
                            effective_age_hours=float(detail.get("effective_age_hours", 0.0)),
                            remaining_life_hours=float(detail.get("remaining_life_hours", 0.0)),
                            remaining_life_pct=float(detail.get("remaining_life_pct", 100.0)),
                            smoothed_af=float(detail.get("stress_acceleration_factor", 1.0)),
                        )
                        db.add(row)
                    else:
                        row.subsystem_name = str(detail.get("name", sub_key))
                        row.design_life_hours = float(detail.get("design_life_hours", row.design_life_hours))
                        row.effective_age_hours = float(detail.get("effective_age_hours", row.effective_age_hours))
                        row.remaining_life_hours = float(detail.get("remaining_life_hours", row.remaining_life_hours))
                        row.remaining_life_pct = float(detail.get("remaining_life_pct", row.remaining_life_pct))
                        row.smoothed_af = float(detail.get("stress_acceleration_factor", row.smoothed_af))
                        row.updated_at = _utcnow()

            db.commit()
    except Exception as exc:
        logger.warning("Failed to persist telemetry/inference for %s: %s", pump_id, exc)


def save_work_order(wo: Dict[str, Any]) -> None:
    pump_id = str(wo.get("pump_id", "PUMP_001"))
    wo_id = str(wo.get("work_order_id", f"WO-{pump_id}-{_utcnow().strftime('%Y%m%d%H%M%S')}"))
    try:
        with SessionLocal() as db:
            _ensure_pump_in_session(db, pump_id=pump_id)
            existing = db.query(WorkOrderRecord).filter(WorkOrderRecord.work_order_id == wo_id).first()
            if existing is None:
                rec = WorkOrderRecord(
                    work_order_id=wo_id,
                    pump_id=pump_id,
                    urgency=str(wo.get("urgency", "WARNING")),
                    failure_diagnosis=str(wo.get("failure_diagnosis", "")),
                    standards_reference=str(wo.get("standards_reference", "ISO 10816-3")),
                    immediate_mitigation_json=json.dumps(wo.get("immediate_mitigation", []), ensure_ascii=False),
                    loto_safety_steps_json=json.dumps(wo.get("loto_safety_steps", []), ensure_ascii=False),
                    inspection_checklist_json=json.dumps(wo.get("inspection_checklist", []), ensure_ascii=False),
                    required_parts_and_tools_json=json.dumps(wo.get("required_parts_and_tools", []), ensure_ascii=False),
                    estimated_downtime_hours=float(wo.get("estimated_downtime_hours", 1.5)),
                    llm_generated=bool(wo.get("llm_generated", False)),
                    status="OPEN",
                )
                db.add(rec)
                db.commit()
    except Exception as exc:
        logger.warning("Failed to persist work order %s: %s", wo_id, exc)


def save_chat_log(pump_id: Optional[str], user_query: str, ai_response: str, model_used: str = "") -> None:
    try:
        with SessionLocal() as db:
            log_row = AIChatLog(
                pump_id=pump_id or "PUMP_001",
                user_query=user_query,
                ai_response=ai_response,
                model_used=model_used,
            )
            db.add(log_row)
            db.commit()
    except Exception as exc:
        logger.warning("Failed to persist AI chat log: %s", exc)


# ---------------------------------------------------------------------------
# Startup Hydration (Survives Railway Redeploys / Restarts)
# ---------------------------------------------------------------------------


def hydrate_registries_from_db(engine_registry: Any, rul_registry: Any) -> int:
    """
    Restores registered pumps, last 65 telemetry readings (warm-up buffer),
    and cumulative RUL subsystem wear ages from DB into active memory registries.
    """
    restored = 0
    try:
        with SessionLocal() as db:
            pumps = db.query(PumpAsset).all()
            for p in pumps:
                ml_eng = engine_registry.get_or_create(p.pump_id)
                rul_eng = rul_registry.get_or_create(
                    p.pump_id,
                    mode=p.mode or "industrial",
                    daily_operating_hours=float(p.daily_operating_hours or 8.0),
                )

                # Restore cumulative subsystem wear ages before replaying buffer
                sub_rows = (
                    db.query(SubsystemWearState)
                    .filter(SubsystemWearState.pump_id == p.pump_id)
                    .all()
                )
                saved_ages: Dict[str, tuple] = {
                    sr.subsystem_key: (float(sr.effective_age_hours), float(sr.smoothed_af))
                    for sr in sub_rows
                }

                # Replay last 65 readings chronologically for rolling window warm-up
                recent = (
                    db.query(TelemetryReading)
                    .filter(TelemetryReading.pump_id == p.pump_id)
                    .order_by(desc(TelemetryReading.timestamp), desc(TelemetryReading.id))
                    .limit(65)
                    .all()
                )
                recent.reverse()

                for r in recent:
                    pkt: Dict[str, Any] = {
                        "pump_id": r.pump_id,
                        "timestamp": r.timestamp.isoformat(),
                        "mode": r.mode,
                        "sensor_00": r.sensor_00,
                        "sensor_04": r.sensor_04,
                        "sensor_05": r.sensor_05,
                        "sensor_11": r.sensor_11,
                        "sensor_13": r.sensor_13,
                        "sensor_28": r.sensor_28,
                        "sensor_40": r.sensor_40,
                        "sensor_48": r.sensor_48,
                    }
                    pred = ml_eng.process_reading(pkt)
                    ml_ready = pred.get("buffer_ready", False) is True
                    rul_eng.update(pkt, predict_output=pred if ml_ready else None)

                # Pin effective ages to persisted values so replay doesn't double-age
                for k, (age_hrs, smooth_af) in saved_ages.items():
                    if k in rul_eng.subsystems:
                        rul_eng.subsystems[k].effective_age_hours = min(
                            rul_eng.subsystems[k].design_life_hours, max(0.0, age_hrs)
                        )
                        rul_eng.subsystems[k].smoothed_af = max(1.0, smooth_af)

                restored += 1
        logger.info("Hydrated %d pump(s) from database.", restored)
    except Exception as exc:
        logger.warning("Database hydration skipped: %s", exc)
    return restored


# ---------------------------------------------------------------------------
# Read & Management Queries (for Dashboard / Frontend APIs)
# ---------------------------------------------------------------------------


def list_pumps() -> List[Dict[str, Any]]:
    with SessionLocal() as db:
        pumps = db.query(PumpAsset).order_by(PumpAsset.pump_id.asc()).all()
        out: List[Dict[str, Any]] = []
        for p in pumps:
            latest_inf = (
                db.query(InferenceRecord)
                .filter(InferenceRecord.pump_id == p.pump_id)
                .order_by(desc(InferenceRecord.id))
                .first()
            )
            tel_count = db.query(TelemetryReading).filter(TelemetryReading.pump_id == p.pump_id).count()
            out.append(
                {
                    "pump_id": p.pump_id,
                    "name": p.name,
                    "mode": p.mode,
                    "daily_operating_hours": p.daily_operating_hours,
                    "telemetry_count": tel_count,
                    "latest_status": latest_inf.status if latest_inf else "NO_DATA",
                    "latest_health_index_pct": latest_inf.health_index_pct if latest_inf else None,
                    "latest_rul_hours": latest_inf.rul_hours if latest_inf else None,
                    "latest_rul_calendar_years": latest_inf.rul_calendar_years if latest_inf else None,
                    "bottleneck_subsystem": latest_inf.bottleneck_subsystem if latest_inf else None,
                    "last_seen": latest_inf.timestamp.isoformat() if latest_inf else None,
                }
            )
        return out


def get_pump_history(pump_id: str, limit: int = 100) -> Dict[str, Any]:
    safe_limit = max(1, min(1000, int(limit)))
    with SessionLocal() as db:
        tel_rows = (
            db.query(TelemetryReading)
            .filter(TelemetryReading.pump_id == pump_id)
            .order_by(desc(TelemetryReading.id))
            .limit(safe_limit)
            .all()
        )
        inf_rows = (
            db.query(InferenceRecord)
            .filter(InferenceRecord.pump_id == pump_id)
            .order_by(desc(InferenceRecord.id))
            .limit(safe_limit)
            .all()
        )
        tel_rows.reverse()
        inf_rows.reverse()
        return {
            "pump_id": pump_id,
            "count": len(inf_rows),
            "telemetry": [
                {
                    "timestamp": r.timestamp.isoformat(),
                    "mode": r.mode,
                    "sensor_00": r.sensor_00,
                    "sensor_04": r.sensor_04,
                    "sensor_05": r.sensor_05,
                    "sensor_11": r.sensor_11,
                    "sensor_13": r.sensor_13,
                    "sensor_28": r.sensor_28,
                    "sensor_40": r.sensor_40,
                    "sensor_48": r.sensor_48,
                }
                for r in tel_rows
            ],
            "inferences": [
                {
                    "timestamp": r.timestamp.isoformat(),
                    "source": r.endpoint_source,
                    "status": r.status,
                    "health_index_pct": r.health_index_pct,
                    "risk_score": r.risk_score,
                    "smooth_risk_score": r.smooth_risk_score,
                    "attributed_sensor": r.attributed_sensor,
                    "rul_hours": r.rul_hours,
                    "rul_calendar_years": r.rul_calendar_years,
                    "bottleneck_subsystem": r.bottleneck_subsystem,
                    "active_fault_code": r.active_fault_code,
                    "maintenance_urgency": r.maintenance_urgency,
                }
                for r in inf_rows
            ],
        }


def get_pump_subsystems(pump_id: str) -> List[Dict[str, Any]]:
    with SessionLocal() as db:
        rows = (
            db.query(SubsystemWearState)
            .filter(SubsystemWearState.pump_id == pump_id)
            .order_by(SubsystemWearState.remaining_life_hours.asc())
            .all()
        )
        return [
            {
                "subsystem_key": r.subsystem_key,
                "subsystem_name": r.subsystem_name,
                "design_life_hours": r.design_life_hours,
                "effective_age_hours": round(r.effective_age_hours, 2),
                "remaining_life_hours": round(r.remaining_life_hours, 2),
                "remaining_life_pct": round(r.remaining_life_pct, 2),
                "smoothed_af": round(r.smoothed_af, 2),
                "last_maintenance_at": r.last_maintenance_at.isoformat() if r.last_maintenance_at else None,
                "updated_at": r.updated_at.isoformat(),
            }
            for r in rows
        ]


def reset_subsystem_wear(pump_id: str, subsystem_key: str, rul_registry: Any) -> List[str]:
    """Resets effective wear age to 0 for one subsystem (or 'all') in both DB and memory."""
    now = _utcnow()
    reset_keys: List[str] = []

    if pump_id in rul_registry.models:
        rul_eng = rul_registry.models[pump_id]
        targets = list(rul_eng.subsystems.keys()) if subsystem_key == "all" else [subsystem_key]
        for k in targets:
            if k in rul_eng.subsystems:
                rul_eng.subsystems[k].effective_age_hours = 0.0
                rul_eng.subsystems[k].smoothed_af = 1.0
                rul_eng.subsystems[k].last_af = 1.0

    with SessionLocal() as db:
        q = db.query(SubsystemWearState).filter(SubsystemWearState.pump_id == pump_id)
        if subsystem_key != "all":
            q = q.filter(SubsystemWearState.subsystem_key == subsystem_key)
        rows = q.all()
        for row in rows:
            row.effective_age_hours = 0.0
            row.remaining_life_hours = row.design_life_hours
            row.remaining_life_pct = 100.0
            row.smoothed_af = 1.0
            row.last_maintenance_at = now
            row.updated_at = now
            reset_keys.append(row.subsystem_key)
        db.commit()
    return reset_keys


def list_work_orders(
    pump_id: Optional[str] = None, wo_status: Optional[str] = None, limit: int = 50
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(500, int(limit)))
    with SessionLocal() as db:
        q = db.query(WorkOrderRecord)
        if pump_id:
            q = q.filter(WorkOrderRecord.pump_id == pump_id)
        if wo_status:
            q = q.filter(WorkOrderRecord.status == wo_status.upper())
        rows = q.order_by(desc(WorkOrderRecord.created_at)).limit(safe_limit).all()
        return [
            {
                "work_order_id": r.work_order_id,
                "pump_id": r.pump_id,
                "urgency": r.urgency,
                "failure_diagnosis": r.failure_diagnosis,
                "standards_reference": r.standards_reference,
                "immediate_mitigation": json.loads(r.immediate_mitigation_json),
                "loto_safety_steps": json.loads(r.loto_safety_steps_json),
                "inspection_checklist": json.loads(r.inspection_checklist_json),
                "required_parts_and_tools": json.loads(r.required_parts_and_tools_json),
                "estimated_downtime_hours": r.estimated_downtime_hours,
                "llm_generated": r.llm_generated,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "updated_at": r.updated_at.isoformat(),
            }
            for r in rows
        ]


def update_work_order_status(work_order_id: str, new_status: str) -> Optional[Dict[str, Any]]:
    allowed = {"OPEN", "IN_PROGRESS", "CLOSED"}
    norm = new_status.strip().upper()
    if norm not in allowed:
        raise ValueError(f"Invalid status '{new_status}'. Allowed: {sorted(allowed)}")

    with SessionLocal() as db:
        row = db.query(WorkOrderRecord).filter(WorkOrderRecord.work_order_id == work_order_id).first()
        if row is None:
            return None
        row.status = norm
        row.updated_at = _utcnow()
        db.commit()
        db.refresh(row)
        return {
            "work_order_id": row.work_order_id,
            "pump_id": row.pump_id,
            "status": row.status,
            "updated_at": row.updated_at.isoformat(),
        }


def list_chat_logs(pump_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(500, int(limit)))
    with SessionLocal() as db:
        q = db.query(AIChatLog)
        if pump_id:
            q = q.filter(AIChatLog.pump_id == pump_id)
        rows = q.order_by(desc(AIChatLog.created_at)).limit(safe_limit).all()
        return [
            {
                "id": r.id,
                "pump_id": r.pump_id,
                "user_query": r.user_query,
                "ai_response": r.ai_response,
                "model_used": r.model_used,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
