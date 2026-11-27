"""
AgriPulse — Hybrid Physics-Informed & Telemetry-Driven Remaining Useful Life (RUL) Model.

Standalone, non-intrusive module that estimates the remaining useful life (العمر الافتراضي)
of the Two-Stage Centrifugal Pumping System (and 12V DC Benchtop Prototype) without modifying
any existing files in the repository.

Grounded in AgriPulse Engineering Documentation & Standards:
- models/model_config.json (Core-7 sensors, calibrated thresholds 0.3017 / 0.3691, 61-min warmup)
- docs/AI_Technical_Architecture.md & docs/Target_Machine_and_Sensor_Instrumentation_Guide.pdf
- docs/Hardware_Team_Reference.md & docs/Hardware_Procurement_Report.md (12V DC prototype scale)
- docs/fmea/*.md (8 FMEA failure modes, thermal/vibration limits, directional signatures)
- data_docs/ISO-10816-3-2009.pdf (Vibration severity zones)
- data_docs/Handbook_of_Reliability_Prediction_Procedures_for_Mechanical_Equipment_15_May_2011_pp_235.pdf
- data_docs/AMME-Volume 15...pdf (FMEA-FTA Reliability-Centered Maintenance series model)
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BASE_DIR / "models" / "model_config.json"
DEFAULT_FMEA_DIR = BASE_DIR / "docs" / "fmea"

CORE_SENSORS: Tuple[str, ...] = (
    "sensor_00",  # Motor Drive-End Bearing Radial Vibration
    "sensor_04",  # Motor Shaft Rotational Speed
    "sensor_05",  # Motor Stator Current Phase A (or DC current)
    "sensor_11",  # Motor Stator Current Phase B (or replicated DC)
    "sensor_13",  # Flexible Shaft Coupling Vibration Velocity
    "sensor_28",  # Stage-2 Impeller Speed (or prototype flow rate)
    "sensor_40",  # Thrust Bearing Housing Temperature
)


@dataclass(frozen=True)
class SubsystemSpec:
    """Design reliability specification for a pump subsystem mapped to FMEA & NSWC standards."""

    key: str
    name: str
    industrial_design_life_hours: float
    prototype_design_life_hours: float
    weibull_shape_beta: float
    primary_sensors: Tuple[str, ...]
    fmea_reference: str
    standard_reference: str


# Subsystem catalog derived from Handbook of Reliability Prediction (Table 10-1),
# AMME FMEA-FTA RCM paper, ISO 10816-3, SKF/IEC/ANSI-HI limits, and docs/fmea/*.md.
SUBSYSTEM_SPECS: Dict[str, SubsystemSpec] = {
    "bearing_de": SubsystemSpec(
        key="bearing_de",
        name="Motor Drive-End Bearing Assembly",
        industrial_design_life_hours=35000.0,
        prototype_design_life_hours=3500.0,
        weibull_shape_beta=2.2,
        primary_sensors=("sensor_00", "sensor_40"),
        fmea_reference="fmea_centrifugal_pump_bearings.md",
        standard_reference="ISO 10816-3 Class II / ISO 281 L10",
    ),
    "thrust_bearing": SubsystemSpec(
        key="thrust_bearing",
        name="Thrust Bearing Housing & Lubrication",
        industrial_design_life_hours=35000.0,
        prototype_design_life_hours=3500.0,
        weibull_shape_beta=2.1,
        primary_sensors=("sensor_40", "sensor_00"),
        fmea_reference="fmea_centrifugal_pump_bearings.md",
        standard_reference="SKF Bearing Temp Limit (<80°C) / FMEA",
    ),
    "coupling": SubsystemSpec(
        key="coupling",
        name="Flexible Shaft Coupling Assembly",
        industrial_design_life_hours=25000.0,
        prototype_design_life_hours=2800.0,
        weibull_shape_beta=2.0,
        primary_sensors=("sensor_13", "sensor_00"),
        fmea_reference="fmea_coupling_misalignment_and_wear.md",
        standard_reference="ISO 10816-3 Zone C/D / ANSI/HI 9.6.5",
    ),
    "impeller_hydraulics": SubsystemSpec(
        key="impeller_hydraulics",
        name="Two-Stage Impeller & Hydraulic Volute",
        industrial_design_life_hours=45000.0,
        prototype_design_life_hours=4000.0,
        weibull_shape_beta=2.4,
        primary_sensors=("sensor_28", "sensor_05", "sensor_00"),
        fmea_reference="fmea_hydraulic_cavitation_and_clogging.md",
        standard_reference="ANSI/HI 9.6.1 NPSH Margin",
    ),
    "mechanical_seal": SubsystemSpec(
        key="mechanical_seal",
        name="Mechanical Seal & Suction Prime Assembly",
        industrial_design_life_hours=22000.0,
        prototype_design_life_hours=2500.0,
        weibull_shape_beta=1.9,
        primary_sensors=("sensor_05", "sensor_40", "sensor_48"),
        fmea_reference="fmea_dry_running_and_loss_of_prime.md",
        standard_reference="ISO 21049 / API 682 / ANSI/HI 9.6.3",
    ),
    "motor_stator": SubsystemSpec(
        key="motor_stator",
        name="Motor Stator Windings & Drive Shaft",
        industrial_design_life_hours=60000.0,
        prototype_design_life_hours=5000.0,
        weibull_shape_beta=2.5,
        primary_sensors=("sensor_05", "sensor_11", "sensor_04"),
        fmea_reference="fmea_motor_overload_and_electrical.md",
        standard_reference="IEC 60034-1 / NEMA MG 1 / IEEE 519",
    ),
}


# Industrial nominal operating baselines & FMEA limits from docs and app/diagnostics.py
INDUSTRIAL_NOMINALS: Dict[str, Dict[str, float]] = {
    "sensor_00": {"low": 1.1, "nominal": 1.8, "high": 2.5, "critical": 4.5},
    "sensor_04": {"low": 625.0, "nominal": 634.0, "high": 645.0, "critical": 580.0},
    "sensor_05": {"low": 70.0, "nominal": 76.0, "high": 82.0, "critical": 94.0},
    "sensor_11": {"low": 44.0, "nominal": 48.0, "high": 56.0, "critical": 64.0},
    "sensor_13": {"low": 1.4, "nominal": 2.0, "high": 3.2, "critical": 4.5},
    "sensor_28": {"low": 1020.0, "nominal": 1055.0, "high": 1080.0, "critical": 740.0},
    "sensor_40": {"low": 45.0, "nominal": 55.0, "high": 65.0, "warning": 75.0, "skf_limit": 80.0, "critical": 85.0},
}


# 12V DC Benchtop Prototype normal ranges from docs/Hardware_Team_Reference.md
PROTOTYPE_DEFAULTS: Dict[str, Dict[str, float]] = {
    "sensor_00": {"low": 0.10, "nominal": 0.30, "high": 0.80},
    "sensor_04": {"low": 1800.0, "nominal": 2500.0, "high": 3200.0},
    "sensor_05": {"low": 1.80, "nominal": 2.50, "high": 3.50},
    "sensor_11": {"low": 1.80, "nominal": 2.50, "high": 3.50},
    "sensor_13": {"low": 0.05, "nominal": 0.20, "high": 0.50},
    "sensor_28": {"low": 3.00, "nominal": 5.00, "high": 7.50},
    "sensor_40": {"low": 25.0, "nominal": 35.0, "high": 45.0},
}


@dataclass
class SubsystemState:
    """Tracks cumulative Miner's damage and smoothed acceleration factor for one subsystem."""

    spec: SubsystemSpec
    design_life_hours: float
    effective_age_hours: float = 0.0
    smoothed_af: float = 1.0
    last_af: float = 1.0

    def remaining_hours(self) -> float:
        rem_design = max(0.0, self.design_life_hours - self.effective_age_hours)
        denom = max(1.0, self.smoothed_af)
        return rem_design / denom

    def remaining_pct(self) -> float:
        if self.design_life_hours <= 0:
            return 0.0
        return max(0.0, min(100.0, (1.0 - self.effective_age_hours / self.design_life_hours) * 100.0))


def _load_model_config(config_path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """Reads models/model_config.json safely without altering it."""
    if config_path.exists():
        try:
            with config_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "calibrated_thresholds": {"warning_threshold": 0.3017, "critical_threshold": 0.3691},
        "sensor_configuration": {
            "sensors_list": list(CORE_SENSORS),
            "buffer_warmup_minutes": 61,
            "smoothing_window_minutes": 15,
        },
    }


def _parse_timestamp(ts: Any) -> Optional[datetime]:
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except Exception:
            return None
    return None


def _linear_slope(values: List[float]) -> float:
    """Ordinary least-squares slope per sample index."""
    n = len(values)
    if n < 3:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    num = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(values))
    den = sum((i - x_mean) ** 2 for i in range(n))
    return num / den if den > 1e-12 else 0.0


class MachineRULModel:
    """
    Hybrid Remaining Useful Life (RUL) Prognostic Model for AgriPulse Pumps.

    Combines:
    1. Component Design Life & Series System Reliability (NSWC / Weibull / FMEA).
    2. Real-Time Physics-Informed Stress Acceleration Factors (L10 Vibration Fatigue,
       Arrhenius 10°C Thermal Aging, I^2 Electrical Overload, Cavitation & Dry-Running).
    3. Causal Rolling Baseline & Z-Score Deviation (supporting both 'industrial' and
       12V DC 'prototype' modes, plus Event-5 flatline/stagnation detection).
    4. Short-Term Prognostic Trend Extrapolation (Time-to-Trip horizon when active
       degradation or high ML risk_score is observed).
    """

    def __init__(
        self,
        pump_id: str = "PUMP_001",
        mode: str = "industrial",
        initial_operating_hours: float = 0.0,
        daily_operating_hours: float = 8.0,
        subsystem_age_overrides: Optional[Dict[str, float]] = None,
        config_path: Path = DEFAULT_CONFIG_PATH,
        fmea_dir: Path = DEFAULT_FMEA_DIR,
    ):
        self.pump_id = pump_id
        self.default_mode = mode
        self.daily_operating_hours = max(0.5, min(24.0, float(daily_operating_hours)))
        self.config = _load_model_config(config_path)
        self.fmea_dir = fmea_dir

        cal = self.config.get("calibrated_thresholds", {})
        scfg = self.config.get("sensor_configuration", {})
        self.warning_threshold = float(cal.get("warning_threshold", 0.3017))
        self.critical_threshold = float(cal.get("critical_threshold", 0.3691))
        self.warmup_minutes = int(scfg.get("buffer_warmup_minutes", 61))
        self.smooth_window = int(scfg.get("smoothing_window_minutes", 15))
        self.sensors: Tuple[str, ...] = tuple(scfg.get("sensors_list", list(CORE_SENSORS)))

        self.subsystems: Dict[str, SubsystemState] = {}
        age_overrides = subsystem_age_overrides or {}
        for key, spec in SUBSYSTEM_SPECS.items():
            design_life = (
                spec.prototype_design_life_hours
                if mode == "prototype"
                else spec.industrial_design_life_hours
            )
            init_age = float(age_overrides.get(key, initial_operating_hours))
            self.subsystems[key] = SubsystemState(
                spec=spec,
                design_life_hours=design_life,
                effective_age_hours=min(design_life, max(0.0, init_age)),
            )

        self.buffer: List[Dict[str, float]] = []
        self.max_buffer_len = max(65, self.warmup_minutes + 4)
        self.prototype_baseline: Dict[str, float] = {}
        self.health_history: List[float] = []
        self.risk_history: List[float] = []
        self.last_timestamp: Optional[datetime] = None
        self.total_monitored_hours: float = initial_operating_hours

    def reset_subsystem_after_maintenance(self, subsystem_key: str) -> None:
        """Resets effective age of a replaced component (e.g., after Work Order completion)."""
        if subsystem_key in self.subsystems:
            self.subsystems[subsystem_key].effective_age_hours = 0.0
            self.subsystems[subsystem_key].smoothed_af = 1.0

    def _compute_dt_hours(self, reading_ts: Optional[datetime]) -> float:
        """Determines elapsed operating hours since previous telemetry packet (defaults to 1 min)."""
        if reading_ts is None or self.last_timestamp is None:
            dt_hours = 1.0 / 60.0
        else:
            delta_sec = (reading_ts - self.last_timestamp).total_seconds()
            if 0.0 < delta_sec <= 3600.0:
                dt_hours = delta_sec / 3600.0
            else:
                dt_hours = 1.0 / 60.0
        if reading_ts is not None:
            self.last_timestamp = reading_ts
        return dt_hours

    def _compute_causal_stats(
        self, current: Dict[str, float], mode: str = "industrial"
    ) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
        """Computes 60-min causal rolling mean, raw std (ddof=1), and noise-guarded signed Z-scores."""
        means_60: Dict[str, float] = {}
        stds_60: Dict[str, float] = {}
        z_scores: Dict[str, float] = {}

        past_rows = self.buffer[:-1]
        for s in self.sensors:
            if len(past_rows) >= 2:
                window = [r[s] for r in past_rows[-60:]]
                mu = statistics.fmean(window)
                sd = statistics.stdev(window)
            else:
                mu = current[s]
                sd = 0.0
            means_60[s] = mu
            stds_60[s] = sd

            if sd < 1e-3:
                z_scores[s] = 0.0
            else:
                if mode == "industrial" and s in INDUSTRIAL_NOMINALS:
                    band = INDUSTRIAL_NOMINALS[s]["high"] - INDUSTRIAL_NOMINALS[s]["low"]
                    eff_sd = max(sd, band * 0.25)
                else:
                    eff_sd = max(sd, abs(mu) * 0.03, 1e-3)
                z_scores[s] = (current[s] - mu) / eff_sd

        return means_60, stds_60, z_scores

    def _detect_stagnation(
        self, current: Dict[str, float], stds_60: Dict[str, float]
    ) -> List[Dict[str, Any]]:
        """Detects Event-5 style sensor decoupling or flatlining once warm-up has completed."""
        alerts: List[Dict[str, Any]] = []
        if len(self.buffer) < self.warmup_minutes:
            return alerts
        for s in self.sensors:
            sd = stds_60.get(s, 0.0)
            val = current.get(s, 0.0)
            if sd < 1e-4 or (val == 0.0 and s in ("sensor_04", "sensor_05", "sensor_28")):
                alerts.append(
                    {
                        "sensor_id": s,
                        "reason": "Zero-variance flatline (std_60 < 1e-4) or hard-zero signal drop",
                    }
                )
        return alerts

    def _ratio_to_nominal(
        self, sensor: str, value: float, mode: str, z_val: float
    ) -> float:
        """Computes normalized load ratio relative to healthy nominal baseline."""
        if mode == "prototype":
            base = self.prototype_baseline.get(sensor)
            if base is None or base <= 1e-6:
                base = PROTOTYPE_DEFAULTS[sensor]["nominal"]
            ratio = value / base
            # Combine relative ratio with Z-score sensitivity for miniature scales
            z_boost = max(0.0, z_val - 1.5) * 0.20
            return max(0.0, ratio + z_boost)

        nom = INDUSTRIAL_NOMINALS[sensor]["nominal"]
        return max(0.0, value / nom)

    def _compute_acceleration_factors(
        self,
        current: Dict[str, float],
        z_scores: Dict[str, float],
        mode: str,
        stagnation_alerts: List[Dict[str, Any]],
    ) -> Tuple[Dict[str, float], str, str, str]:
        """
        Computes physics-informed Stress Acceleration Factors (AF >= 1.0) per subsystem
        and identifies the dominant active degradation mechanism from docs/fmea/*.md.
        """
        z_00 = z_scores.get("sensor_00", 0.0)
        z_04 = z_scores.get("sensor_04", 0.0)
        z_05 = z_scores.get("sensor_05", 0.0)
        z_11 = z_scores.get("sensor_11", 0.0)
        z_13 = z_scores.get("sensor_13", 0.0)
        z_28 = z_scores.get("sensor_28", 0.0)
        z_40 = z_scores.get("sensor_40", 0.0)

        r_00 = self._ratio_to_nominal("sensor_00", current["sensor_00"], mode, z_00)
        r_13 = self._ratio_to_nominal("sensor_13", current["sensor_13"], mode, z_13)
        r_05 = self._ratio_to_nominal("sensor_05", current["sensor_05"], mode, z_05)
        r_11 = self._ratio_to_nominal("sensor_11", current["sensor_11"], mode, z_11)

        # 1. Bearing DE (L10 Vibration Fatigue: Life ~ (1 / Vibration)^3)
        vib_de_ratio = max(1.0, r_00 / 1.25 if mode == "industrial" else r_00 / 1.4)
        af_bearing_de = vib_de_ratio ** 3.0
        if z_00 > 2.0:
            af_bearing_de = max(af_bearing_de, 1.0 + min(15.0, z_00 - 1.5) ** 2.0)
        af_bearing_de = min(200.0, af_bearing_de)

        # 2. Thrust Bearing & Lubrication (Arrhenius 10°C Thermal Rule + Axial Shock)
        temp_c = current["sensor_40"]
        if mode == "industrial":
            excess_c = max(0.0, temp_c - INDUSTRIAL_NOMINALS["sensor_40"]["high"])  # > 65°C
            af_temp = 2.0 ** (excess_c / 10.0)
            if temp_c >= 80.0:  # SKF Operating Limit exceeded
                af_temp *= 2.5
            if temp_c >= 85.0:  # FMEA Critical bearing temp
                af_temp *= 2.0
        else:
            proto_base_t = self.prototype_baseline.get("sensor_40", PROTOTYPE_DEFAULTS["sensor_40"]["nominal"])
            excess_c = max(0.0, temp_c - (proto_base_t + 10.0))
            af_temp = 2.0 ** (excess_c / 10.0)
        if z_40 > 1.8:
            af_temp = max(af_temp, 1.0 + min(20.0, z_40 - 1.0) * 2.5)
        af_thrust = min(250.0, af_temp * (1.0 + 0.25 * min(10.0, max(0.0, z_00 - 1.5))))

        # 3. Flexible Coupling (Coupling Axial Vibration L10 + Foundation Looseness)
        vib_cpl_ratio = max(1.0, r_13 / 1.35 if mode == "industrial" else r_13 / 1.4)
        af_coupling = vib_cpl_ratio ** 3.0
        if z_13 > 2.0:
            af_coupling = max(af_coupling, 1.0 + min(15.0, z_13 - 1.2) ** 2.1)
        af_coupling = min(250.0, af_coupling)
        if z_00 > 2.5 and z_13 > 2.5 and z_04 < -1.0:
            # Structural looseness multiplies coupling & bearing fatigue
            af_coupling = min(300.0, af_coupling * 1.8)
            af_bearing_de = min(300.0, af_bearing_de * 1.8)

        # 4. Impeller & Hydraulics (Cavitation & Clogging)
        af_impeller = 1.0
        if mode == "industrial":
            drop_28 = max(0.0, (INDUSTRIAL_NOMINALS["sensor_28"]["low"] - current["sensor_28"]) / INDUSTRIAL_NOMINALS["sensor_28"]["nominal"])
        else:
            base_28 = self.prototype_baseline.get("sensor_28", PROTOTYPE_DEFAULTS["sensor_28"]["nominal"])
            drop_28 = max(0.0, (base_28 * 0.80 - current["sensor_28"]) / max(1e-6, base_28))
        if drop_28 > 0.0:
            af_impeller += (drop_28 * 12.0) ** 2.0
        if z_28 < -2.0 and z_00 > 1.8:
            # Hydraulic cavitation micro-jet pitting
            af_impeller = max(af_impeller, 15.0 + abs(z_28) * 5.0)
        if z_05 > 2.0 and (z_28 < -1.5 or z_04 < -1.5):
            # Impeller binding / clogging
            af_impeller = max(af_impeller, 12.0 + z_05 * 4.0)
        if current.get("sensor_48") is not None and current["sensor_48"] < 0.0 and abs(current["sensor_48"]) > 0.4:
            # Suction vacuum exceeds 0.4 bar limit from fmea_hydraulic_cavitation_and_clogging.md
            af_impeller *= 1.5
        af_impeller = min(200.0, af_impeller)

        # 5. Mechanical Seal (Dry Running / Loss of Prime -> 60-90s critical burnout)
        af_seal = 1.0 + 0.15 * max(0.0, excess_c / 10.0)
        is_dry_running = (
            (z_05 <= -2.0 and z_40 >= 1.5)
            or (mode == "industrial" and current["sensor_05"] < 35.0 and current["sensor_40"] > 68.0)
        )
        if is_dry_running:
            # Dry running destroys mechanical seal within ~60-90s -> extreme acceleration factor
            af_seal = 5000.0

        # 6. Motor Stator Windings (I^2 Thermal Stress + Phase Imbalance)
        curr_stress = max(1.0, max(r_05, r_11) / 1.15)
        phase_asym = abs(z_05 - z_11)
        af_stator = curr_stress ** 2.2
        if phase_asym > 2.0 and max(z_05, z_11) > 1.8:
            af_stator = max(af_stator, 4.0 + phase_asym * 2.5)
        af_stator = min(150.0, af_stator)

        afs = {
            "bearing_de": af_bearing_de,
            "thrust_bearing": af_thrust,
            "coupling": af_coupling,
            "impeller_hydraulics": af_impeller,
            "mechanical_seal": af_seal,
            "motor_stator": af_stator,
        }

        # Identify dominant failure mode & FMEA reference
        if stagnation_alerts:
            s_id = stagnation_alerts[0]["sensor_id"]
            return (
                afs,
                "HARDWARE_INSTRUMENTATION_FAULT",
                f"Sensor Flatline / Decoupling detected on {s_id} (Event 5 guard)",
                "fmea_sensor_stagnation_and_decoupling.md",
            )
        if is_dry_running:
            return (
                afs,
                "HYDRAULIC_DRY_RUNNING",
                "Dry Running / Loss of Suction Prime (Severe Mechanical Seal Thermal Distress)",
                "fmea_dry_running_and_loss_of_prime.md",
            )
        if z_00 > 2.5 and z_13 > 2.5 and z_04 < -1.0:
            return (
                afs,
                "STRUCTURAL_FOUNDATION_LOOSENESS",
                "Structural Baseplate / Foundation Anchor Looseness",
                "fmea_structural_foundation_looseness.md",
            )
        if z_13 > 2.0 or af_coupling >= max(afs.values()) and af_coupling > 2.5:
            return (
                afs,
                "MECHANICAL_COUPLING_ALIGNMENT",
                "Flexible Coupling Misalignment / Elastomeric Spider Wear",
                "fmea_coupling_misalignment_and_wear.md",
            )
        if z_28 < -2.0 and z_00 > 1.8:
            return (
                afs,
                "HYDRAULIC_CAVITATION_EROSION",
                "Hydraulic Cavitation / Suction Restriction",
                "fmea_hydraulic_cavitation_and_clogging.md",
            )
        if z_05 > 2.0 and (z_28 < -1.5 or z_04 < -1.5):
            return (
                afs,
                "ELECTRICAL_HYDRAULIC_BINDING",
                "Hydraulic Impeller Clogging / Mechanical Binding",
                "fmea_hydraulic_cavitation_and_clogging.md",
            )
        if phase_asym > 2.0 and max(z_05, z_11) > 1.8:
            return (
                afs,
                "ELECTRICAL_PHASE_IMBALANCE",
                "Three-Phase Supply Imbalance / Motor Stator Stress",
                "fmea_motor_overload_and_electrical.md",
            )
        if z_40 > 2.0 and abs(z_00) < 1.8:
            return (
                afs,
                "BEARING_LUBRICATION_STARVATION",
                "Thrust Bearing Lubrication Starvation / Thermal Aging",
                "fmea_centrifugal_pump_bearings.md",
            )
        if z_00 > 2.0 and abs(z_13) < 1.5:
            return (
                afs,
                "MECHANICAL_ROTOR_UNBALANCE",
                "Dynamic Rotor Unbalance / Impeller Wear",
                "fmea_dynamic_rotor_unbalance.md",
            )

        bottleneck = max(afs, key=lambda k: afs[k])
        if afs[bottleneck] <= 1.5:
            return (
                afs,
                "NORMAL_AGING",
                "Normal Steady-State Operational Wear",
                SUBSYSTEM_SPECS[bottleneck].fmea_reference,
            )
        return (
            afs,
            "PROGRESSIVE_DEGRADATION",
            f"Elevated Stress on {SUBSYSTEM_SPECS[bottleneck].name}",
            SUBSYSTEM_SPECS[bottleneck].fmea_reference,
        )

    def _compute_composite_health(
        self,
        afs: Dict[str, float],
        external_risk: Optional[float],
        stagnation_alerts: Optional[List[Dict[str, Any]]] = None,
    ) -> float:
        """
        Computes a smooth 0–100% Machine Health Index.
        Uses external ML risk_score when provided, blended with physics stress severity,
        and penalizes observability loss during sensor flatline/stagnation faults.
        """
        max_af = max(afs.values())
        # Map acceleration factor smoothly to stress penalty: AF=1 -> 0%, AF=10 -> ~33%, AF=100 -> ~67%
        physics_penalty = min(95.0, 28.0 * math.log10(max(1.0, max_af)) * 1.15)
        physics_health = max(0.0, 100.0 - physics_penalty)

        if external_risk is not None:
            ml_health = max(0.0, min(100.0, (1.0 - float(external_risk)) * 100.0))
            health = min(physics_health, ml_health) if external_risk >= self.warning_threshold else 0.5 * physics_health + 0.5 * ml_health
        else:
            health = physics_health

        if stagnation_alerts:
            # Event-5 guard: never display 100% healthy when telemetry channels are dead/flatlined
            health = min(health, 45.0)
        return health

    def _estimate_short_term_trip_hours(
        self,
        health_index: float,
        external_risk: Optional[float],
        stagnation_alerts: Optional[List[Dict[str, Any]]] = None,
        fault_code: str = "",
    ) -> Optional[float]:
        """
        Extrapolates active degradation velocity (slope over smoothing window) to estimate
        short-term Time-to-Trip when health is actively dropping or ML risk is elevated.
        """
        if stagnation_alerts:
            # Do not extrapolate artificial health-drop slope from instrumentation flatline
            return None

        if fault_code == "HYDRAULIC_DRY_RUNNING":
            # Per fmea_dry_running_and_loss_of_prime.md: seal faces overheat within 60-90 seconds
            return 0.03  # ~1.8 minutes

        trip_health_floor = 25.0
        if health_index <= trip_health_floor:
            return 0.10  # ~6 minutes (severe active distress beyond trip floor)

        if len(self.health_history) < 5:
            return None

        recent_health = self.health_history[-self.smooth_window :]
        slope_per_min = _linear_slope(recent_health)

        horizons: List[float] = []

        if slope_per_min < -0.05:
            mins_to_floor = (health_index - trip_health_floor) / abs(slope_per_min)
            horizons.append(max(0.05, mins_to_floor / 60.0))

        if external_risk is not None and len(self.risk_history) >= 5:
            risk_slope = _linear_slope(self.risk_history[-self.smooth_window :])
            if external_risk >= self.critical_threshold:
                # Already past critical cutoff (~46-70 min historical operational window)
                horizons.append(0.75)
            elif external_risk >= self.warning_threshold and risk_slope > 1e-4:
                mins_to_crit = (self.critical_threshold - external_risk) / risk_slope
                horizons.append(max(0.1, (mins_to_crit + 45.0) / 60.0))

        return min(horizons) if horizons else None

    def _classify_urgency(
        self, rul_hours: float, stagnation_alerts: List[Dict[str, Any]], fault_code: str
    ) -> Tuple[str, str]:
        if stagnation_alerts:
            return "CRITICAL_SENSOR_FAULT", "Immediate transducer & wiring inspection (Event 5 flatline protection)."
        if fault_code == "HYDRAULIC_DRY_RUNNING" or rul_hours <= 2.0:
            return "CRITICAL_IMMINENT", "Stop pump immediately / execute emergency LOTO maintenance."
        if rul_hours <= 48.0:
            return "CRITICAL_URGENT", "Schedule immediate corrective maintenance within current shift (< 48h)."
        if rul_hours <= 336.0:  # 14 days
            return "WARNING_PLAN_MAINTENANCE", "Generate maintenance work order and prepare spare parts within 14 days."
        if rul_hours <= 2160.0:  # 90 days
            return "ADVISORY_MONITOR", "Continue condition monitoring; schedule preventive check at next service interval."
        return "HEALTHY_NORMAL", "Operating within nominal design life envelope."

    def update(
        self,
        reading: Dict[str, Any],
        predict_output: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Ingests one telemetry reading (and optional /predict output from StrictPumpRealTimeEngine)
        and returns a comprehensive Remaining Useful Life (RUL) assessment.
        """
        mode = str(reading.get("mode", self.default_mode))
        ts = _parse_timestamp(reading.get("timestamp"))
        dt_hours = self._compute_dt_hours(ts)
        self.total_monitored_hours += dt_hours

        current: Dict[str, float] = {}
        for s in self.sensors:
            current[s] = float(reading.get(s, 0.0))
        if reading.get("sensor_48") is not None:
            current["sensor_48"] = float(reading["sensor_48"])

        self.buffer.append(current)
        if len(self.buffer) > self.max_buffer_len:
            self.buffer.pop(0)

        # Establish prototype self-calibrating baseline once warm-up buffer reaches readiness
        if mode == "prototype" and len(self.buffer) >= min(15, self.warmup_minutes) and not self.prototype_baseline:
            for s in self.sensors:
                vals = [r[s] for r in self.buffer]
                self.prototype_baseline[s] = max(1e-6, statistics.median(vals))

        _, stds_60, z_scores = self._compute_causal_stats(current, mode=mode)
        stagnation_alerts = self._detect_stagnation(current, stds_60)
        afs, fault_code, fault_title, fmea_ref = self._compute_acceleration_factors(
            current=current,
            z_scores=z_scores,
            mode=mode,
            stagnation_alerts=stagnation_alerts,
        )

        external_risk: Optional[float] = None
        if predict_output is not None:
            external_risk = float(
                predict_output.get("smooth_risk_score", predict_output.get("risk_score", 0.0))
            )
            self.risk_history.append(external_risk)
            if len(self.risk_history) > self.max_buffer_len:
                self.risk_history.pop(0)

        # Accumulate Miner's effective wear age for every subsystem
        alpha = 2.0 / (self.smooth_window + 1.0)
        for key, state in self.subsystems.items():
            af = afs[key]
            state.last_af = af
            state.smoothed_af = alpha * af + (1.0 - alpha) * state.smoothed_af
            state.effective_age_hours = min(
                state.design_life_hours,
                state.effective_age_hours + dt_hours * af,
            )

        health_index = self._compute_composite_health(afs, external_risk, stagnation_alerts)
        buffer_ready = len(self.buffer) >= self.warmup_minutes
        if buffer_ready:
            self.health_history.append(health_index)
            if len(self.health_history) > self.max_buffer_len:
                self.health_history.pop(0)

        # Series System Reliability via Weibull Competing-Risks Wear-Out Model:
        # Solves sum_k (t / RUL_k)^(beta_k) = 1 so heterogeneous wear-out exponents remain
        # strictly unit-consistent and avoid artificial exponential-model (beta=1) shrinkage.
        subsystem_ruls = {k: st.remaining_hours() for k, st in self.subsystems.items()}
        bottleneck_key = min(subsystem_ruls, key=lambda k: subsystem_ruls[k])
        wear_rul_hours = subsystem_ruls[bottleneck_key]

        if wear_rul_hours <= 1e-3:
            series_rul_hours = 0.0
        else:
            lo, hi = 0.0, wear_rul_hours
            for _ in range(28):
                mid = 0.5 * (lo + hi)
                cum_risk = sum(
                    (mid / max(1e-6, subsystem_ruls[k])) ** st.spec.weibull_shape_beta
                    for k, st in self.subsystems.items()
                )
                if cum_risk < 1.0:
                    lo = mid
                else:
                    hi = mid
            series_rul_hours = 0.5 * (lo + hi)

        short_term_hours = None
        if max(afs.values()) > 1.5 or (external_risk is not None and external_risk >= self.warning_threshold):
            short_term_hours = self._estimate_short_term_trip_hours(
                health_index,
                external_risk,
                stagnation_alerts=stagnation_alerts,
                fault_code=fault_code,
            )

        if short_term_hours is not None:
            estimated_rul_hours = min(wear_rul_hours, series_rul_hours, short_term_hours)
            estimation_basis = "hybrid_wear_and_active_degradation_trend"
        else:
            estimated_rul_hours = min(wear_rul_hours, series_rul_hours)
            estimation_basis = "weibull_physics_informed_wear"

        # Uncertainty interval (P10 conservative, P50 median, P90 optimistic)
        spread = 0.20 if buffer_ready else 0.35
        if stagnation_alerts:
            spread = 0.50

        rul_p50 = max(0.0, estimated_rul_hours)
        rul_p10 = max(0.0, rul_p50 * (1.0 - spread))
        rul_p90 = max(rul_p50, rul_p50 * (1.0 + spread))

        # Confidence score (0-1)
        confidence = 0.88 if buffer_ready else round(0.45 + 0.40 * (len(self.buffer) / max(1, self.warmup_minutes)), 2)
        if external_risk is not None:
            confidence = min(0.95, confidence + 0.05)
        if stagnation_alerts:
            confidence = round(min(confidence, 0.35), 2)

        bottleneck_state = self.subsystems[bottleneck_key]
        urgency, action = self._classify_urgency(rul_p50, stagnation_alerts, fault_code)

        subsystem_breakdown = {
            k: {
                "name": st.spec.name,
                "design_life_hours": round(st.design_life_hours, 1),
                "effective_age_hours": round(st.effective_age_hours, 2),
                "remaining_life_hours": round(subsystem_ruls[k], 1),
                "remaining_life_pct": round(st.remaining_pct(), 2),
                "stress_acceleration_factor": round(st.smoothed_af, 2),
                "fmea_reference": st.spec.fmea_reference,
            }
            for k, st in self.subsystems.items()
        }

        return {
            "pump_id": self.pump_id,
            "timestamp": ts.isoformat() if ts else reading.get("timestamp"),
            "mode": mode,
            "buffer_ready": buffer_ready,
            "buffer_samples": len(self.buffer),
            "total_monitored_hours": round(self.total_monitored_hours, 3),
            "estimation_basis": estimation_basis,
            "rul_hours": round(rul_p50, 2),
            "rul_days": round(rul_p50 / 24.0, 2),
            "rul_calendar_years": round(rul_p50 / (self.daily_operating_hours * 365.0), 2),
            "daily_duty_hours": self.daily_operating_hours,
            "rul_minutes": round(rul_p50 * 60.0, 1),
            "rul_confidence_interval_hours": {
                "p10_conservative": round(rul_p10, 2),
                "p50_median": round(rul_p50, 2),
                "p90_optimistic": round(rul_p90, 2),
            },
            "remaining_life_pct": round(
                min(100.0, (rul_p50 / max(1.0, bottleneck_state.design_life_hours)) * 100.0), 2
            ),
            "health_index_pct": round(health_index, 1),
            "overall_wear_acceleration_factor": round(
                max(st.smoothed_af for st in self.subsystems.values()), 2
            ),
            "bottleneck_subsystem": bottleneck_key,
            "bottleneck_subsystem_name": bottleneck_state.spec.name,
            "active_fault_code": fault_code,
            "active_fault_hypothesis": fault_title,
            "fmea_reference": fmea_ref,
            "standard_reference": bottleneck_state.spec.standard_reference,
            "maintenance_urgency": urgency,
            "recommended_action": action,
            "confidence_score": round(confidence, 2),
            "stagnation_alerts": stagnation_alerts,
            "subsystem_rul_breakdown": subsystem_breakdown,
        }


class RULModelRegistry:
    """Multi-asset registry managing independent RUL estimators per pump_id."""

    def __init__(self):
        self.models: Dict[str, MachineRULModel] = {}

    def get_or_create(
        self,
        pump_id: str,
        mode: str = "industrial",
        initial_operating_hours: float = 0.0,
        daily_operating_hours: float = 8.0,
    ) -> MachineRULModel:
        if pump_id not in self.models:
            self.models[pump_id] = MachineRULModel(
                pump_id=pump_id,
                mode=mode,
                initial_operating_hours=initial_operating_hours,
                daily_operating_hours=daily_operating_hours,
            )
        else:
            self.models[pump_id].daily_operating_hours = max(0.5, min(24.0, float(daily_operating_hours)))
        return self.models[pump_id]


rul_registry = RULModelRegistry()


def _run_self_verification() -> None:
    """Runs self-contained verification scenarios matching AgriPulse documentation."""
    from datetime import timedelta

    base_time = datetime(2024, 3, 15, 10, 0, 0)

    # Scenario 1: Normal Industrial Operation (realistic micro-jitter on all live sensors)
    m1 = MachineRULModel(pump_id="PUMP_NORMAL_01", mode="industrial", initial_operating_hours=1200.0)
    for i in range(65):
        res_normal = m1.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 1.55 + 0.03 * (i % 3),
            "sensor_04": 634.0 + 0.25 * (i % 4),
            "sensor_05": 76.0 + 0.2 * (i % 3),
            "sensor_11": 48.0 + 0.15 * (i % 3),
            "sensor_13": 2.0 + 0.04 * (i % 3),
            "sensor_28": 1055.0 + 0.5 * (i % 4),
            "sensor_40": 55.0 + 0.1 * (i % 4),
        })

    # Scenario 2: Event 6 Coupling Misalignment Ramp (with simulated ML /predict risk score)
    m2 = MachineRULModel(pump_id="PUMP_EVENT6_01", mode="industrial", initial_operating_hours=5000.0)
    for i in range(62):
        m2.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 1.5 + 0.02 * (i % 3), "sensor_04": 634.0 + 0.2 * (i % 3),
            "sensor_05": 76.0 + 0.2 * (i % 2), "sensor_11": 48.0 + 0.1 * (i % 3),
            "sensor_13": 2.0 + 0.03 * (i % 3), "sensor_28": 1055.0 + 0.4 * (i % 3),
            "sensor_40": 55.0 + 0.1 * (i % 3),
        })
    for i in range(62, 110):
        prog = min(1.0, (i - 62) / 40.0)
        res_ev6 = m2.update(
            {
                "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
                "sensor_00": 1.5 + 2.2 * prog,
                "sensor_04": 634.0 - 15.0 * prog,
                "sensor_05": 76.0 + 6.0 * prog,
                "sensor_11": 48.0 + 3.0 * prog,
                "sensor_13": 2.0 + 7.5 * prog,
                "sensor_28": 1055.0 - 15.0 * prog,
                "sensor_40": 55.0 + 18.0 * prog,
            },
            predict_output={"smooth_risk_score": 0.10 + 0.30 * prog},
        )

    # Scenario 3: Event 5 Sensor Flatline / Decoupling
    m3 = MachineRULModel(pump_id="PUMP_FLATLINE_01", mode="industrial")
    for i in range(62):
        m3.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 1.5 + 0.05 * (i % 3), "sensor_04": 634.0 + 0.2 * (i % 3),
            "sensor_05": 76.0 + 0.2 * (i % 3), "sensor_11": 48.0 + 0.1 * (i % 3),
            "sensor_13": 2.0 + 0.05 * (i % 2), "sensor_28": 1055.0 + 0.5 * (i % 3),
            "sensor_40": 55.0 + 0.1 * (i % 3),
        })
    for i in range(62, 70):
        res_ev5 = m3.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 0.4, "sensor_04": 202.0, "sensor_05": 0.0,
            "sensor_11": 48.0, "sensor_13": 0.0, "sensor_28": 1055.0, "sensor_40": 35.0,
        })

    # Scenario 4: 12V DC Prototype Benchtop Rig (hydraulic valve throttling)
    m4 = MachineRULModel(pump_id="PUMP_PROTO_12V", mode="prototype", initial_operating_hours=50.0)
    for i in range(62):
        m4.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "mode": "prototype",
            "sensor_00": 0.25 + 0.02 * (i % 3), "sensor_04": 2500.0 + 5.0 * (i % 3),
            "sensor_05": 2.2 + 0.04 * (i % 3), "sensor_11": 2.2 + 0.04 * (i % 3),
            "sensor_13": 0.15 + 0.02 * (i % 2), "sensor_28": 5.2 + 0.08 * (i % 3),
            "sensor_40": 32.0 + 0.2 * (i % 3),
        })
    for i in range(62, 75):
        res_proto = m4.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "mode": "prototype",
            "sensor_00": 0.85 + 0.02 * (i % 2), "sensor_04": 2300.0 + 4.0 * (i % 2),
            "sensor_05": 3.8 + 0.05 * (i % 2), "sensor_11": 3.8 + 0.05 * (i % 2),
            "sensor_13": 0.75 + 0.02 * (i % 2), "sensor_28": 1.5 + 0.05 * (i % 2),
            "sensor_40": 39.0 + 0.2 * (i % 2),
        })

    # Scenario 5: Dry Running / Loss of Suction Prime
    m5 = MachineRULModel(pump_id="PUMP_DRYRUN_01", mode="industrial", initial_operating_hours=800.0)
    for i in range(62):
        m5.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 1.5 + 0.02 * (i % 3), "sensor_04": 634.0 + 0.2 * (i % 3),
            "sensor_05": 76.0 + 0.2 * (i % 3), "sensor_11": 48.0 + 0.1 * (i % 3),
            "sensor_13": 2.0 + 0.03 * (i % 3), "sensor_28": 1055.0 + 0.4 * (i % 3),
            "sensor_40": 55.0 + 0.1 * (i % 3),
        })
    for i in range(62, 66):
        res_dry = m5.update({
            "timestamp": (base_time + timedelta(minutes=i)).isoformat(),
            "sensor_00": 1.9, "sensor_04": 648.0, "sensor_05": 24.0,
            "sensor_11": 18.0, "sensor_13": 2.3, "sensor_28": 1060.0, "sensor_40": 74.0,
        })

    for label, res in [
        ("1. Normal Industrial", res_normal),
        ("2. Event 6 Coupling Degradation", res_ev6),
        ("3. Event 5 Sensor Flatline", res_ev5),
        ("4. 12V DC Prototype Blockage", res_proto),
        ("5. Dry Running / Loss of Prime", res_dry),
    ]:
        print(f"\n[{label}]")
        print(
            f"  RUL: {res['rul_hours']} hrs ({res['rul_days']} days / {res['rul_minutes']} min) "
            f"| P10-P90: {res['rul_confidence_interval_hours']['p10_conservative']} - {res['rul_confidence_interval_hours']['p90_optimistic']} hrs"
        )
        print(
            f"  Health: {res['health_index_pct']}% | Wear AF: {res['overall_wear_acceleration_factor']}x "
            f"| Bottleneck: {res['bottleneck_subsystem_name']}"
        )
        print(
            f"  Fault: {res['active_fault_code']} -> {res['active_fault_hypothesis']} "
            f"| Urgency: {res['maintenance_urgency']} | Confidence: {res['confidence_score']}"
        )


if __name__ == "__main__":
    _run_self_verification()
