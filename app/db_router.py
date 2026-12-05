"""
AgriPulse Database Management & History API Router.

Exposes REST endpoints for persisted pump assets, telemetry/inference history,
subsystem RUL wear tracking, maintenance resets, work orders, and AI chat logs.
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.database import (
    get_pump_history,
    get_pump_subsystems,
    list_chat_logs,
    list_pumps,
    list_work_orders,
    reset_subsystem_wear,
    update_work_order_status,
    upsert_pump,
)
from app.engine import engine_registry
from app.rul_model import rul_registry

router = APIRouter()


class PumpRegisterRequest(BaseModel):
    pump_id: str = Field(..., description="Unique pump identifier, e.g. PUMP_001")
    name: Optional[str] = Field(default=None, description="Human-readable pump name")
    mode: str = Field(default="industrial", description="'industrial' or 'prototype'")
    daily_operating_hours: float = Field(default=8.0, ge=0.5, le=24.0)


class MaintenanceResetRequest(BaseModel):
    subsystem_key: str = Field(
        default="mechanical_seal",
        description="Subsystem key (e.g. mechanical_seal, bearing_de, coupling) or 'all'",
    )


class WorkOrderStatusUpdate(BaseModel):
    status: str = Field(..., description="One of: OPEN, IN_PROGRESS, CLOSED")


@router.get("/pumps", tags=["Database & Assets"])
def get_all_pumps():
    """Lists all persisted pumps with their latest health, status, and RUL snapshot."""
    return {"pumps": list_pumps()}


@router.post("/pumps", tags=["Database & Assets"])
def register_or_update_pump(payload: PumpRegisterRequest):
    """Registers or updates a pump in PostgreSQL and initializes its runtime engine."""
    record = upsert_pump(
        pump_id=payload.pump_id,
        name=payload.name,
        mode=payload.mode,
        daily_operating_hours=payload.daily_operating_hours,
    )
    engine_registry.get_or_create(payload.pump_id)
    rul_registry.get_or_create(
        payload.pump_id,
        mode=payload.mode,
        daily_operating_hours=payload.daily_operating_hours,
    )
    return record


@router.get("/pumps/{pump_id}/history", tags=["Database & Assets"])
def read_pump_history(pump_id: str, limit: int = Query(default=100, ge=1, le=1000)):
    """Returns persisted telemetry and Model 1+2+3 inference timeline for charts."""
    return get_pump_history(pump_id=pump_id, limit=limit)


@router.get("/pumps/{pump_id}/subsystems", tags=["Database & Assets"])
def read_pump_subsystems(pump_id: str):
    """Returns persisted RUL effective age and remaining life per pump subsystem."""
    return {"pump_id": pump_id, "subsystems": get_pump_subsystems(pump_id=pump_id)}


@router.post("/pumps/{pump_id}/maintenance-reset", tags=["Database & Assets"])
def perform_maintenance_reset(pump_id: str, payload: MaintenanceResetRequest):
    """Resets cumulative wear age after physical part replacement (saved in DB & RAM)."""
    reset_keys = reset_subsystem_wear(
        pump_id=pump_id,
        subsystem_key=payload.subsystem_key,
        rul_registry=rul_registry,
    )
    return {
        "pump_id": pump_id,
        "reset_subsystems": reset_keys,
        "requested": payload.subsystem_key,
    }


@router.get("/work-orders", tags=["Work Orders"])
def get_work_orders(
    pump_id: Optional[str] = None,
    wo_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
):
    """Lists persisted Maintenance Work Orders (optionally filtered by pump_id or status)."""
    return {"work_orders": list_work_orders(pump_id=pump_id, wo_status=wo_status, limit=limit)}


@router.patch("/work-orders/{work_order_id}", tags=["Work Orders"])
def patch_work_order_status(work_order_id: str, payload: WorkOrderStatusUpdate):
    """Updates work order lifecycle status (OPEN -> IN_PROGRESS -> CLOSED)."""
    try:
        updated = update_work_order_status(work_order_id=work_order_id, new_status=payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Work order '{work_order_id}' not found.",
        )
    return updated


@router.get("/ai/history", tags=["AI Assistant"])
def get_ai_chat_history(pump_id: Optional[str] = None, limit: int = Query(default=50, ge=1, le=500)):
    """Returns persisted AI Assistant Q&A audit logs."""
    return {"history": list_chat_logs(pump_id=pump_id, limit=limit)}
