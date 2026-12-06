from __future__ import annotations

import json
import logging
import math
import os
import sys
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

import yaml
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, FiniteFloat, StrictBool, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.plant_tissue import router as plant_tissue_router
from api.science_modules import router as science_router
from horticalc import __version__
from horticalc.activation import (
    ActivationUnavailable,
    InvalidActivationToken,
    activation_token_configured,
    configure_activation_token,
    request_activation,
    validate_activation_token,
)
from horticalc.chemistry import ALLOWED_TARGET_KEYS, COMP_COLS
from horticalc.core import (
    augment_water_profile_with_elements,
    compute_solution,
    normalize_water_profile,
    saved_recipe_water,
)
from horticalc.data_io import (
    Fertilizer,
    fertilizer_name_key,
    load_fertilizers,
    load_molar_masses,
    load_nutrient_solution_data,
    load_recipe,
    load_user_preferences,
    load_water_profile_data,
    resource_listing_loader,
    safe_load_yaml,
    save_fertilizers,
    save_nutrient_solution,
    save_recipe,
    save_user_preferences,
    save_water_profile,
    validate_catalogue_namespace,
)
from horticalc.fertilizer_migration import convert_catalogue_references, migrate_recipe_references
from horticalc.industrial_runner import ConnectionProbeConfig, WiredMonitorRequest, probe_connection, read_wired_monitor
from horticalc.injection_equipment import EquipmentProfile, FlowmeterSample
from horticalc.injection_session import (
    GatewayAcceptRequest,
    GatewayReviewRequest,
    SessionPreviewSettings,
    SimulationRequestTransfer,
    WindowsBLEProbeRequest,
    accept_gateway_frame,
    preview_injection_session,
    review_gateway_frame,
    simulation_request_transfer,
)
from horticalc.injection_trace import SessionTraceSettings, preview_session_trace
from horticalc.inventory_uncertainty import validate_inventory_options
from horticalc.lab_nutrition import LabNutritionContext, apply_lab_priorities, mark_lab_draft, restrict_lab_proposal
from horticalc.material_quality import (
    active_catalogue_reference_map,
    audit_material,
    chemical_catalogue_identity,
    fertilizer_catalogue_id,
    is_custom_catalogue_id,
    material_families,
    material_family,
    new_custom_catalogue_id,
    normalize_label_percent,
    reference_identities,
    validate_assay_mass,
    validate_catalogue_id,
    validate_identity_declaration,
    validate_label_metadata,
)
from horticalc.modbus_read import ModbusReadRequest, review_modbus_read
from horticalc.nutrient_profiles import normalize_nutrient_solution_data, nutrient_solution_has_setup
from horticalc.paths import (
    PortableLayout,
    app_root,
    default_recipe_path,
    ensure_portable_layout,
    resolve_layered_yaml_path,
    shipped_nutrient_solutions_dir,
    shipped_recipes_dir,
    shipped_water_profiles_dir,
    user_solver_history_path,
)
from horticalc.plant_tissue import TissueRequest, calculate_tissue
from horticalc.recommendation import recommend_fertilizers, review_solved_delivery
from horticalc.solution_chemistry import validate_solution_chemistry_schema
from horticalc.solver import screen_fertilizer_selection, solve_recipe_data
from horticalc.solver_config import SOLVER_CONFIG_DEFINITIONS, validate_solver_config
from horticalc.solver_history import (
    DEFAULT_SOLVER_HISTORY_LIMIT,
    MAX_SOLVER_HISTORY_LIMIT,
    SOLVER_HISTORY_SCHEMA_VERSION,
    SolverHistoryReadError,
    accept_solver_snapshot,
    append_solver_history,
    clear_solver_history,
    compare_solver_snapshots,
    set_solver_history_pinned,
    snapshot_fingerprint,
    solver_history_entry,
    solver_history_summaries,
    trim_solver_history,
)
from horticalc.stock_solutions import (
    AcidProduct,
    InjectionSettings,
    StockSettings,
    StockWater,
    SupplementalAcidProduct,
    material_fingerprint,
    migrate_stock_settings,
    plan_stock_injection,
    plan_stock_solutions,
    stock_material_solubility_evidence,
    verify_prepared_acid_receipt,
)
from horticalc.units import (
    CANONICAL_LIQUID_DOSE_UNIT,
    CANONICAL_SOLID_DOSE_UNIT,
    CANONICAL_VOLUME_UNIT,
    LIQUID_VOLUME_UNIT_KEYS,
    MASS_UNIT_KEYS,
    VOLUME_UNIT_KEYS,
    liquid_volume_units_schema,
    mass_units_schema,
    volume_units_schema,
)
from horticalc.validation import non_negative_float, percentage_float, unique_strings
from horticalc.water_evidence import WaterValue, WaterValueError, validate_water_values

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 1_048_576
MAX_COLLECTION_ITEMS = 1_000
MAX_MAPPING_ITEMS = 256
MAX_NAME_LENGTH = 200
MAX_TEXT_LENGTH = 4_000
SESSION_COOKIE_NAME = "horticalc_session"
SESSION_TOKEN_ENV = "HORTICALC_SESSION_TOKEN"
DESKTOP_ROUTE_PREFIXES = (
    "/preferences",
    "/solver-history",
    "/fertilizers",
    "/water-profiles",
    "/nutrient-solutions",
    "/molar-masses",
    "/recipes",
    "/stock-solutions",
    "/plant-tissue",
    "/soil-test",
    "/water-test",
    "/climate",
)


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_bytes:
                    await self._reject(send)
                    return
            except ValueError:
                pass

        messages: list[Message] = []
        received = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    await self._reject(send)
                    return
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                break

        message_index = 0

        async def replay_receive() -> Message:
            nonlocal message_index
            if message_index >= len(messages):
                return await receive()
            message = messages[message_index]
            message_index += 1
            return message

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _reject(send: Send) -> None:
        body = json.dumps({"detail": "Request body is too large"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


@asynccontextmanager
async def lifespan(_app: FastAPI):
    test_session_token = os.environ.get(SESSION_TOKEN_ENV)
    if test_session_token and not activation_token_configured():
        configure_activation_token(test_session_token)
    load_app_data()
    yield


app = FastAPI(title="Agrinest NutriLab API", version=__version__, lifespan=lifespan)
app.add_middleware(RequestBodyLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def _is_desktop_route(path: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in DESKTOP_ROUTE_PREFIXES)


@app.middleware("http")
async def desktop_session(request: Request, call_next):
    if request.method == "GET" and request.url.path == "/" and "session" in request.query_params:
        if not validate_activation_token(request.query_params["session"]):
            return JSONResponse(status_code=403, content={"detail": "Invalid desktop session"})
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(
            SESSION_COOKIE_NAME,
            request.query_params["session"],
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    if _is_desktop_route(request.url.path):
        if not validate_activation_token(request.cookies.get(SESSION_COOKIE_NAME, "")):
            return JSONResponse(status_code=403, content={"detail": "Desktop session required"})
        origin = request.headers.get("origin")
        expected_origin = f"{request.url.scheme}://{request.url.netloc}"
        if origin is not None and origin != expected_origin:
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request rejected"})
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    if request.method in {"GET", "HEAD"} and (
        request.url.path in {"/", "/index.html", "/request_gate.js"}
        or request.url.path.startswith(("/app/", "/i18n/", "/styles/"))
    ):
        response.headers["Cache-Control"] = "no-cache"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self' https://earth-search.aws.element84.com https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com https://planetarycomputer.microsoft.com https://maps.isric.org https://titiler.terrascope.be https://api.explorer.eopf.copernicus.eu; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def _validation_details(errors: list[dict]) -> list[dict]:
    def safe_value(value: Any) -> Any:
        if isinstance(value, ValueError) or isinstance(value, float) and not math.isfinite(value):
            return str(value)
        if isinstance(value, dict):
            return {key: safe_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [safe_value(item) for item in value]
        return value

    return [safe_value(error) for error in errors]


@app.exception_handler(RequestValidationError)
async def request_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": _validation_details(exc.errors())})


FERTILIZERS: Dict[str, Fertilizer] = {}
MOLAR_MASSES: Dict[str, float] = {}
PORTABLE_LAYOUT: PortableLayout | None = None
_preferences_lock = threading.RLock()
FRONTEND_DIR = app_root() / "frontend"


class FertilizerEntry(BaseModel):
    name: str = Field(max_length=MAX_NAME_LENGTH)
    grams: FiniteFloat = Field(ge=0)


class FertilizerPayload(BaseModel):
    name: str = Field(max_length=MAX_NAME_LENGTH)
    liquid: bool
    weight_factor: float | None = None
    comp: Dict[str, float] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    solver_max_dose_per_l: FiniteFloat | None = Field(default=None, ge=0)
    chemistry_identity: Dict[str, Any] | None = Field(default=None, max_length=3)
    family_id: str | None = Field(default=None, max_length=MAX_NAME_LENGTH)
    label_source: str | None = Field(default=None, max_length=4000)
    label_percent: Dict[str, FiniteFloat] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    catalogue_id: str | None = Field(default=None, max_length=MAX_NAME_LENGTH)


class PreferencesPayload(BaseModel):
    theme: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    locale: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    ui_scale: Optional[int] = None
    default_liters: Optional[FiniteFloat] = Field(default=None, gt=0)
    volume_unit: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    solid_dose_unit: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    liquid_dose_unit: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    solver_config: Optional[Dict[str, Any]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    last_water_profile: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    solver_history_limit: Optional[int] = Field(default=None, ge=0, le=MAX_SOLVER_HISTORY_LIMIT)
    favorite_recipes: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    favorite_nutrient_solutions: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)


class SolverHistoryPinPayload(BaseModel):
    pinned: bool


class RecipeRequest(BaseModel):
    ph_adjuster_names: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    inventory_uncertainty: Dict[str, Any] | None = Field(default=None, max_length=4)
    solution_chemistry: Dict[str, Any] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    liters: FiniteFloat = Field(default=10.0, gt=0)
    fertilizers: List[FertilizerEntry] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    urea_as_nh4: bool = False
    water_profile_name: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    water_profile: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    stock_solution: StockSettings | None = None
    water_mg_l: Optional[Dict[str, WaterValue]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    ro_mg_per_l: Dict[str, WaterValue] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    osmosis_percent: FiniteFloat | None = Field(default=None, ge=0, le=100)


class CalculationResponse(BaseModel):
    inventory_uncertainty: Dict[str, Any] | None = None
    solution_chemistry: Dict[str, Any] | None = None
    liters: float
    elements_mg_per_l: Dict[str, float]
    oxides_mg_per_l: Dict[str, float]
    ions_mmol_per_l: Dict[str, float]
    ions_meq_per_l: Dict[str, float]
    ion_balance: Dict[str, float | str]
    fertilizer_elements_mg_per_l: Dict[str, float]
    fertilizer_contributions_mg_per_l: Dict[str, Dict[str, float]]
    contribution_balance: Dict[str, Any]
    fertilizer_oxides_mg_per_l: Dict[str, float]
    fertilizer_ions_mmol_per_l: Dict[str, float]
    fertilizer_ions_meq_per_l: Dict[str, float]
    fertilizer_ion_balance: Dict[str, float | str]
    ec_fertilizer: Dict[str, Any]
    water_elements_mg_per_l: Dict[str, float]
    water_data_status: Dict[str, str]
    water_evidence: Dict[str, Any]
    water_calculation_provisional: bool
    water_elements_verified_mg_per_l: Dict[str, float | None]
    final_elements_verified_mg_per_l: Dict[str, float | None]
    water_oxides_mg_per_l: Dict[str, float]
    water_ions_mmol_per_l: Dict[str, float]
    water_ions_meq_per_l: Dict[str, float]
    water_ion_balance: Dict[str, float | str]
    ec: Dict[str, Any]
    ec_water: Dict[str, Any]
    npk_metrics: Dict[str, Any]
    sluijsmann: Dict[str, Any]
    water_blend: Dict[str, Any]
    osmosis_percent: float


class SolveRequest(BaseModel):
    tissue_wue: TissueRequest | None = None
    lab_context: LabNutritionContext | None = None
    stock_settings: StockSettings | None = None
    ph_adjuster_names: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    inventory_uncertainty: Dict[str, Any] | None = Field(default=None, max_length=4)
    evaluate_remedies: bool = False
    advisory_nutrient_bounds: bool = False
    solution_chemistry: Dict[str, Any] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    fertilizer_stock_kg: Dict[str, FiniteFloat] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    fertilizer_prices_per_kg: Dict[str, FiniteFloat] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    targets: Dict[str, float] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)
    nutrient_bounds_mg_per_l: Dict[str, Dict[str, Any]] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    liters: FiniteFloat = Field(default=10.0, gt=0)
    water_profile: Optional[Dict[str, Any]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    fertilizers_allowed: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    fixed_grams: Dict[str, FiniteFloat] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)
    urea_as_nh4: bool = False
    solver_config: Dict[str, Any] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)


class RecommendationRequest(SolveRequest):
    pass


class SolveFertilizerEntry(BaseModel):
    name: str = Field(max_length=MAX_NAME_LENGTH)
    grams: float


class SolveResponse(BaseModel):
    liters: float
    solver_model: str
    fertilizers: List[SolveFertilizerEntry]
    objective_elements: List[str]
    ignored_elements: List[str]
    target_priorities: Dict[str, Dict[str, int]]
    priority_stages: List[Dict[str, int | float]]
    targets_mg_per_l: Dict[str, float]
    achieved_elements_mg_per_l: Dict[str, float]
    errors_mg_per_l: Dict[str, float]
    errors_percent: Dict[str, float]
    nutrient_diagnostics: Dict[str, Any]
    delivery_plan: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    delivery_error: str | None = Field(default=None, exclude_if=lambda value: value is None)
    delivery_checks: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)


class WaterProfilePayload(BaseModel):
    name: str = Field(max_length=MAX_NAME_LENGTH)
    source: Optional[str] = Field(default="", max_length=MAX_TEXT_LENGTH)
    mg_per_l: Dict[str, WaterValue] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)
    ro_mg_per_l: Dict[str, WaterValue] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    osmosis_percent: FiniteFloat | None = Field(default=0, ge=0, le=100)


class NutrientSolutionPayload(BaseModel):
    name: str = Field(max_length=MAX_NAME_LENGTH)
    source: Optional[str] = Field(default="", max_length=MAX_TEXT_LENGTH)
    targets_mg_per_l: Dict[str, float] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)
    liters: Optional[FiniteFloat] = Field(default=None, gt=0)
    water_profile: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    water_mg_l: Dict[str, WaterValue] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    ro_mg_per_l: Dict[str, WaterValue] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    osmosis_percent: Optional[FiniteFloat] = Field(default=None, ge=0, le=100)
    fertilizers_allowed: Optional[List[str]] = Field(default=None, max_length=MAX_COLLECTION_ITEMS)
    fixed_grams: Optional[Dict[str, FiniteFloat]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    ph_adjuster_names: Optional[List[str]] = Field(default=None, max_length=MAX_COLLECTION_ITEMS)
    urea_as_nh4: Optional[bool] = None
    solver_config: Optional[Dict[str, Any]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    nutrient_bounds_mg_per_l: Dict[str, Dict[str, Any]] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    inventory_uncertainty: Dict[str, Any] | None = Field(default=None, max_length=4)
    solution_chemistry: Dict[str, Any] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    fertilizer_stock_kg: Dict[str, FiniteFloat] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    fertilizer_prices_per_kg: Dict[str, FiniteFloat] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    stock_solution: StockSettings | None = None
    advisory_nutrient_bounds: StrictBool | None = None
    overwrite: bool = False


class RecipePayload(BaseModel):
    ph_adjuster_names: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    name: str = Field(max_length=MAX_NAME_LENGTH)
    liters: FiniteFloat = Field(default=10.0, gt=0)
    fertilizers: List[FertilizerEntry] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    fertilizers_allowed: List[str] = Field(default_factory=list, max_length=MAX_COLLECTION_ITEMS)
    urea_as_nh4: bool = False
    water_profile: Optional[str] = Field(default=None, max_length=MAX_NAME_LENGTH)
    water_mg_l: Optional[Dict[str, WaterValue]] = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    ro_mg_per_l: Dict[str, WaterValue] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)
    osmosis_percent: FiniteFloat | None = Field(default=None, ge=0, le=100)
    solver_config: Dict[str, Any] = Field(default_factory=dict, max_length=MAX_MAPPING_ITEMS)
    stock_solution: StockSettings | None = None
    inventory_uncertainty: Dict[str, Any] | None = Field(default=None, max_length=4)
    solution_chemistry: Dict[str, Any] | None = Field(default=None, max_length=MAX_MAPPING_ITEMS)


class StockPlanRequest(BaseModel):
    recipe: RecipeRequest
    settings: StockSettings = Field(default_factory=StockSettings)
    suggest_assignments: bool = False
    assess_chemistry: bool = True
    preview_separation: bool = False
    preview_dilution: bool = False
    injection: InjectionSettings | None = None
    session_preview: SessionPreviewSettings | None = None
    session_trace: SessionTraceSettings | None = None
    acid_receipt_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class StockSettingsMigrationRequest(BaseModel):
    settings: Dict[str, Any] = Field(max_length=MAX_MAPPING_ITEMS)


class StockPlanResponse(BaseModel):
    liters: FiniteFloat
    mode: str
    delivery: Dict[str, Any]
    ingredients: List[Dict[str, Any]]
    tanks: List[Dict[str, Any]]
    complete: bool
    exportable: bool
    makeup_water_liters: FiniteFloat
    findings: List[Dict[str, Any]]
    settings: StockSettings
    final_solution: CalculationResponse | None
    separation_preview: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    dilution_preview: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    precipitation_chemistry: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    injection_plan: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    session_preview: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    session_trace: Dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)


async def _parse_request_payload(request: Request) -> dict:
    content_type = (request.headers.get("content-type") or "").partition(";")[0].strip().lower()
    if content_type not in {"application/json", "application/yaml", "application/x-yaml", "text/yaml"}:
        raise HTTPException(status_code=415, detail="Content-Type must be JSON or YAML")
    try:
        if content_type != "application/json":
            raw_body = await request.body()
            payload = safe_load_yaml(raw_body.decode("utf-8"))
            if payload is None:
                payload = {}
        else:
            payload = await request.json()
    except (UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=400, detail="Invalid request payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request payload must be an object")
    return payload


def _validated_request_model(model_type: type[BaseModel], payload: dict) -> BaseModel:
    try:
        return model_type.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_details(exc.errors(include_url=False))) from exc


def _safe_filename(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name).strip("_")


def _yaml_filename(name: str) -> str:
    stem = name[:-4] if name.endswith(".yml") else name
    return f"{_safe_filename(stem)}.yml"


def _required_name(value: str, detail: str) -> str:
    name = value.strip()
    if not name:
        raise HTTPException(status_code=400, detail=detail)
    return name


def _saved_yaml_path(directory: Path, name: str, empty_name_detail: str) -> Path:
    safe_name = _safe_filename(name)
    if not safe_name:
        raise HTTPException(status_code=400, detail=empty_name_detail)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{safe_name}.yml"


def _named_yaml_entries(
    directories: Path | tuple[Path, ...],
    loader: Callable[[Path], dict],
    skip: Callable[[Path], bool] | None = None,
    deletable_directory: Path | None = None,
) -> List[dict]:
    resource_dirs = (directories,) if isinstance(directories, Path) else directories
    deletable_root = deletable_directory.resolve() if deletable_directory is not None else None
    resources: dict[str, Path] = {}
    for directory in resource_dirs:
        if directory.exists():
            resources.update({path.name: path for path in directory.glob("*.yml")})
    entries = []
    for path in sorted(resources.values(), key=lambda resource: resource.name.casefold()):
        if skip and skip(path):
            continue
        try:
            data = loader(path)
        except (AttributeError, OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            logger.warning("Skipping invalid YAML resource %s: %s", path, exc)
            continue
        entry: dict[str, Any] = {
            "name": data.get("name") or path.stem,
            "filename": path.name,
        }
        if deletable_root is not None:
            entry["deletable"] = path.parent.resolve() == deletable_root
        entries.append(entry)
    return entries


def _delete_user_yaml_resource(directory: Path, name: str, not_found_detail: str) -> dict[str, str]:
    resource_path = directory / _yaml_filename(name)
    try:
        resource_path.unlink()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=not_found_detail) from exc
    except OSError as exc:
        logger.exception("Unable to delete user YAML resource %s", resource_path)
        raise HTTPException(status_code=500, detail="Unable to delete saved profile") from exc
    return {"status": "ok", "filename": resource_path.name}


def _validated_float_mapping(
    values: Dict[str, Any],
    allowed_keys: set[str],
    invalid_key_prefix: str,
) -> Dict[str, float]:
    result: Dict[str, float] = {}
    for key, value in values.items():
        if key not in allowed_keys:
            raise HTTPException(status_code=400, detail=f"{invalid_key_prefix}: {key}")
        try:
            numeric_value = non_negative_float(value, key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid value for {key}") from exc
        result[key] = numeric_value
    return result


def _validated_water_mg_l(values: Dict[str, Any]) -> Dict[str, WaterValue]:
    try:
        return validate_water_values(values)
    except WaterValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid value for {exc.key}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validated_osmosis_percent(value: Any) -> float:
    try:
        return percentage_float(0 if value is None else value, "osmosis_percent")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid osmosis_percent value") from exc


def _validated_solver_config(
    values: Dict[str, Any],
    *,
    allow_advanced: bool = True,
) -> Dict[str, Any]:
    try:
        return validate_solver_config(values, allow_advanced=allow_advanced)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validated_unique_names(values: List[str], *, field_name: str) -> List[str]:
    try:
        return unique_strings(values, field_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validated_yaml_filenames(values: List[str], *, field_name: str) -> List[str]:
    filenames = _validated_unique_names(values, field_name=field_name)
    for filename in filenames:
        if not filename or Path(filename).name != filename or _yaml_filename(filename) != filename:
            raise HTTPException(status_code=400, detail=f"Invalid {field_name} filename: {filename}")
    return filenames


def _portable_layout() -> PortableLayout:
    _ensure_initialized()
    if PORTABLE_LAYOUT is None:
        raise RuntimeError("Portable layout has not been initialized")
    return PORTABLE_LAYOUT


def _ensure_initialized() -> None:
    if not MOLAR_MASSES or PORTABLE_LAYOUT is None:
        load_app_data()


def load_app_data() -> None:
    layout = ensure_portable_layout()
    global FERTILIZERS, MOLAR_MASSES, PORTABLE_LAYOUT
    FERTILIZERS = load_fertilizers()
    MOLAR_MASSES = load_molar_masses()
    PORTABLE_LAYOUT = layout


app.include_router(plant_tissue_router)
app.include_router(science_router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.post("/_launcher/activate", status_code=204, include_in_schema=False)
def activate_launcher(
    request: Request,
    activation_token: str = Header(default="", alias="X-Horticalc-Activation"),
) -> Response:
    if request.client is None or request.client.host not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(status_code=403, detail="Local activation only")
    try:
        request_activation(activation_token)
    except InvalidActivationToken as exc:
        raise HTTPException(status_code=403, detail="Invalid activation token") from exc
    except ActivationUnavailable as exc:
        raise HTTPException(status_code=503, detail="Desktop window is not ready") from exc
    return Response(status_code=204)


@app.get("/schema/fertilizer-comp-keys")
def fertilizer_comp_keys() -> dict:
    return {"keys": COMP_COLS}


@app.get("/schema/solver-config")
def solver_config_schema() -> dict:
    return {"definitions": list(SOLVER_CONFIG_DEFINITIONS)}


@app.get("/schema/preferences")
def preference_schema() -> dict[str, Any]:
    return PREFERENCE_OPTIONS


@app.get("/schema/units")
def units_schema() -> dict:
    return {
        "canonical_volume_unit": CANONICAL_VOLUME_UNIT,
        "canonical_solid_dose_unit": CANONICAL_SOLID_DOSE_UNIT,
        "canonical_liquid_dose_unit": CANONICAL_LIQUID_DOSE_UNIT,
        "volume_units": volume_units_schema(),
        "mass_units": mass_units_schema(),
        "liquid_volume_units": liquid_volume_units_schema(),
    }


def _load_preference_options() -> dict[str, Any]:
    try:
        data = json.loads((FRONTEND_DIR / "preferences.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Unable to load frontend preference options") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Frontend preference options must be an object")
    themes = data.get("themes")
    locales = data.get("locales")
    default_theme = data.get("default_theme")
    ui_scales = data.get("ui_scales")
    default_ui_scale = data.get("default_ui_scale")
    if (
        not isinstance(default_theme, str)
        or not isinstance(themes, list)
        or not themes
        or any(not isinstance(theme, str) for theme in themes)
        or default_theme not in themes
        or not isinstance(locales, list)
        or not locales
        or any(not isinstance(locale, str) for locale in locales)
        or not isinstance(ui_scales, list)
        or not ui_scales
        or any(isinstance(scale, bool) or not isinstance(scale, int) or scale <= 0 for scale in ui_scales)
        or not isinstance(default_ui_scale, int)
        or isinstance(default_ui_scale, bool)
        or default_ui_scale not in ui_scales
    ):
        raise RuntimeError("Frontend preference options are invalid")
    return {
        "default_theme": default_theme,
        "default_ui_scale": default_ui_scale,
        "themes": themes,
        "ui_scales": ui_scales,
        "locales": locales,
    }


PREFERENCE_OPTIONS = _load_preference_options()
THEME_OPTIONS = frozenset(PREFERENCE_OPTIONS["themes"])
LOCALE_OPTIONS = frozenset(PREFERENCE_OPTIONS["locales"])
UI_SCALE_OPTIONS = frozenset(PREFERENCE_OPTIONS["ui_scales"])


def _solver_history_path() -> Path:
    return user_solver_history_path(_portable_layout().root)


def _effective_solver_history_limit(preferences_data: dict[str, Any] | None = None) -> int:
    values = preferences_data if preferences_data is not None else load_user_preferences()
    value = values.get("solver_history_limit", DEFAULT_SOLVER_HISTORY_LIMIT)
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_SOLVER_HISTORY_LIMIT
    if value < 0 or value > MAX_SOLVER_HISTORY_LIMIT:
        return DEFAULT_SOLVER_HISTORY_LIMIT
    return value


@app.get("/preferences")
def preferences() -> dict[str, Any]:
    return load_user_preferences()


@app.put("/preferences")
def put_preferences(payload: PreferencesPayload) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    if "theme" in updates and payload.theme not in THEME_OPTIONS:
        raise HTTPException(status_code=400, detail="Unknown theme")
    if "locale" in updates and payload.locale not in LOCALE_OPTIONS:
        raise HTTPException(status_code=400, detail="Unknown locale")
    if "ui_scale" in updates and payload.ui_scale not in UI_SCALE_OPTIONS:
        raise HTTPException(status_code=400, detail="Unknown UI scale")
    if "volume_unit" in updates and payload.volume_unit not in VOLUME_UNIT_KEYS:
        raise HTTPException(status_code=400, detail="Unknown volume unit")
    if "solid_dose_unit" in updates and payload.solid_dose_unit not in MASS_UNIT_KEYS:
        raise HTTPException(status_code=400, detail="Unknown solid dose unit")
    if "liquid_dose_unit" in updates and payload.liquid_dose_unit not in LIQUID_VOLUME_UNIT_KEYS:
        raise HTTPException(status_code=400, detail="Unknown liquid dose unit")
    if payload.default_liters is not None and not math.isfinite(payload.default_liters):
        raise HTTPException(status_code=400, detail="Invalid default liters")
    if payload.last_water_profile is not None:
        profile_name = payload.last_water_profile.strip()
        if not profile_name or Path(profile_name).name != profile_name:
            raise HTTPException(status_code=400, detail="Invalid water profile")
        updates["last_water_profile"] = profile_name
    if payload.solver_config is not None:
        updates["solver_config"] = _validated_solver_config(
            payload.solver_config,
            allow_advanced=False,
        )
    if "solver_history_limit" in updates:
        updates["solver_history_limit"] = (
            DEFAULT_SOLVER_HISTORY_LIMIT if payload.solver_history_limit is None else int(payload.solver_history_limit)
        )
    for field_name in ("favorite_recipes", "favorite_nutrient_solutions"):
        if field_name in updates:
            updates[field_name] = _validated_yaml_filenames(
                updates[field_name],
                field_name=field_name,
            )
    with _preferences_lock:
        preferences = load_user_preferences()
        preferences.update(updates)
        save_user_preferences(preferences)
        if "solver_history_limit" in updates:
            try:
                trim_solver_history(_solver_history_path(), _effective_solver_history_limit(preferences))
            except SolverHistoryReadError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
    return preferences


@app.get("/solver-history")
def solver_history() -> dict[str, Any]:
    return {
        "entries": solver_history_summaries(_solver_history_path()),
        "limit": _effective_solver_history_limit(),
    }


def _solver_history_restore_evidence(entry: dict[str, Any]) -> dict[str, Any]:
    snapshot = entry.get("snapshot")
    if snapshot is None:
        return {"status": "legacy", "materials": []}
    try:
        if not isinstance(snapshot, dict) or snapshot_fingerprint(snapshot) != entry.get("fingerprint"):
            return {"status": "unverifiable", "materials": []}
        assays = snapshot["fertilizer_assays"]
        if set(assays) != set(entry["setup"]["fertilizers_allowed"]) or entry["setup"] != snapshot["setup"]:
            return {"status": "unverifiable", "materials": []}
        _ensure_initialized()
        changed = []
        for name, definition in assays.items():
            current = FERTILIZERS.get(name)
            archived = Fertilizer(**definition)
            if (
                current is None
                or material_fingerprint(current) != material_fingerprint(archived)
                or current.solver_max_dose_per_l != archived.solver_max_dose_per_l
            ):
                changed.append(name)
        return {"status": "changed" if changed else "matched", "materials": sorted(changed)}
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"status": "unverifiable", "materials": []}


@app.get("/solver-history/{entry_id}")
def solver_history_detail(entry_id: str) -> dict[str, Any]:
    entry = solver_history_entry(_solver_history_path(), entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Solver history entry not found")
    return {**entry, "restore_evidence": _solver_history_restore_evidence(entry)}


@app.put("/solver-history/{entry_id}")
def put_solver_history_entry(entry_id: str, payload: SolverHistoryPinPayload) -> dict[str, Any]:
    try:
        updated = set_solver_history_pinned(
            _solver_history_path(),
            entry_id,
            payload.pinned,
            _effective_solver_history_limit(),
        )
    except SolverHistoryReadError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Solver history entry not found")
    return {"status": "ok", "pinned": payload.pinned}


class SolverAcceptancePayload(BaseModel):
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)


@app.post("/solver-history/{entry_id}/accept")
def accept_solver_history(entry_id: str, payload: SolverAcceptancePayload) -> dict:
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Acceptance requires a reason")
    try:
        acceptance = accept_solver_snapshot(
            _solver_history_path(), entry_id, payload.fingerprint, reason, datetime.now(timezone.utc).isoformat()
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if acceptance is None:
        raise HTTPException(status_code=404, detail="Solver history entry not found")
    return acceptance


@app.get("/solver-history/{entry_id}/compare/{other_id}")
def compare_solver_history(entry_id: str, other_id: str) -> dict:
    path = _solver_history_path()
    before = solver_history_entry(path, entry_id)
    after = solver_history_entry(path, other_id)
    if before is None or after is None:
        raise HTTPException(status_code=404, detail="Solver history entry not found")
    if not isinstance(before.get("snapshot"), dict) or not isinstance(after.get("snapshot"), dict):
        raise HTTPException(status_code=409, detail="Both entries require a recorded snapshot")
    return {
        "before_fingerprint": snapshot_fingerprint(before["snapshot"]),
        "after_fingerprint": snapshot_fingerprint(after["snapshot"]),
        "changes": compare_solver_snapshots(before["snapshot"], after["snapshot"]),
    }


@app.delete("/solver-history")
def delete_solver_history() -> dict[str, str]:
    try:
        clear_solver_history(_solver_history_path())
    except SolverHistoryReadError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "ok"}


@app.get("/fertilizers")
def fertilizers() -> List[dict]:
    _ensure_initialized()
    return [
        {
            "name": fert.name,
            "catalogue_id": fertilizer_catalogue_id(fert),
            "liquid": fert.liquid,
            "weight_factor": fert.weight_factor,
            "comp": fert.comp,
            "solver_max_dose_per_l": fert.solver_max_dose_per_l,
            "chemistry_identity": fert.chemistry_identity,
            "family_id": fert.family_id,
            "material_family": material_family(fert),
            "chemical_catalogue_identity": chemical_catalogue_identity(fert),
            "label_source": fert.label_source,
            "material_quality": audit_material(fert, MOLAR_MASSES),
            "solubility_evidence": stock_material_solubility_evidence(fert, MOLAR_MASSES),
        }
        for fert in FERTILIZERS.values()
    ]


@app.post("/fertilizers/browser-references")
def browser_fertilizer_references(payload: dict[str, Any]) -> dict:
    """Convert editable browser snapshots without modifying server resources."""
    _ensure_initialized()
    try:
        stable = convert_catalogue_references(payload, FERTILIZERS)
        restored = convert_catalogue_references(stable, FERTILIZERS, restore=True)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"stable": stable, "restored": restored}


@app.get("/fertilizers/families")
def fertilizer_families() -> list[dict]:
    return material_families()


@app.get("/fertilizers/chemistry-identities")
def fertilizer_chemistry_identities() -> list[dict]:
    return reference_identities()


_catalogue_write_lock = threading.RLock()


class AcidCatalogueRequest(BaseModel):
    products: list[AcidProduct | SupplementalAcidProduct] = Field(min_length=1, max_length=13)


@app.post("/fertilizers/acid-products")
def register_acid_products(payload: AcidCatalogueRequest) -> dict:
    """Explicitly confirmed nominal acid products use the existing user catalogue."""
    global FERTILIZERS
    _ensure_initialized()
    with _catalogue_write_lock:
        updated = dict(FERTILIZERS)
        names = []
        try:
            for declaration in payload.products:
                name = declaration.matching_product(updated, MOLAR_MASSES)
                if name is None:
                    material = declaration.catalogue_material(MOLAR_MASSES)
                    if any(fertilizer_name_key(key) == fertilizer_name_key(material.name) for key in updated):
                        raise ValueError("Declared acid name conflicts with an existing material; review the catalogue")
                    name = material.name
                    updated[name] = material
                names.append(name)
            if updated != FERTILIZERS:
                validate_catalogue_namespace(updated)
                save_fertilizers(updated)
                FERTILIZERS = updated
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"names": names, "count": len(updated)}


@app.put("/fertilizers")
def put_fertilizers(payload: List[FertilizerPayload]) -> dict:
    with _catalogue_write_lock:
        return _replace_fertilizers(payload)


def _replace_fertilizers(payload: List[FertilizerPayload]) -> dict:
    global FERTILIZERS
    _ensure_initialized()
    new_ferts: Dict[str, Fertilizer] = {}
    existing_by_id = {fertilizer_catalogue_id(material): material for material in FERTILIZERS.values()}
    modern_catalogue = not FERTILIZERS or any(material.catalogue_id for material in FERTILIZERS.values())
    seen_names: set[str] = set()
    seen_ids: set[str] = set()
    for entry in payload:
        name = entry.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Fertilizer name must not be empty")
        name_key = fertilizer_name_key(name)
        if name_key in seen_names:
            raise HTTPException(status_code=400, detail="Fertilizer names must be unique")
        seen_names.add(name_key)

        weight = entry.weight_factor if entry.weight_factor is not None else 1.0
        if not math.isfinite(weight) or weight <= 0:
            raise HTTPException(status_code=400, detail="Invalid weight value")

        comp: Dict[str, float] = {}
        if entry.comp:
            for key, value in entry.comp.items():
                if not math.isfinite(value) or value < 0 or key not in COMP_COLS:
                    raise HTTPException(status_code=400, detail="Invalid nutrient value")
                if value == 0 and entry.label_source is None:
                    continue
                comp[key] = value

        existing = FERTILIZERS.get(name)
        identifier = entry.catalogue_id or (fertilizer_catalogue_id(existing) if existing else None)
        aliases = ()
        try:
            validate_catalogue_id(identifier)
            if is_custom_catalogue_id(identifier):
                prior = existing_by_id.get(identifier)
                if prior is None:
                    raise ValueError("Unknown custom fertilizer identifier")
                aliases = tuple(sorted({*prior.catalogue_aliases, prior.name} - {name}))
            elif identifier is None and modern_catalogue:
                identifier = new_custom_catalogue_id()

            if identifier is not None:
                if identifier in seen_ids:
                    raise ValueError("Duplicate fertilizer identifier")
                seen_ids.add(identifier)
            validate_identity_declaration(entry.chemistry_identity)
            validate_label_metadata(entry.family_id, entry.label_source)
            if entry.label_percent is not None:
                if entry.comp or entry.chemistry_identity is not None:
                    raise ValueError("Label entry must not mix assay fractions or inherit chemical identity")
                if not entry.family_id or not entry.label_source:
                    raise ValueError("Choose a material family and enter the label source")
                if name_key in {fertilizer_name_key(existing) for existing in FERTILIZERS}:
                    raise ValueError("Save the label assay under a new fertilizer name")
                if entry.liquid and entry.weight_factor is None:
                    raise ValueError("Liquid label entry requires density in g/mL")
                if not entry.liquid and weight != 1:
                    raise ValueError("Solid label mass percentages require a factor of 1")
                comp = normalize_label_percent(entry.label_percent, MOLAR_MASSES)
            validate_assay_mass(comp, MOLAR_MASSES)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        new_ferts[name] = Fertilizer(
            name=name,
            liquid=entry.liquid,
            weight_factor=weight,
            comp=comp,
            solver_max_dose_per_l=entry.solver_max_dose_per_l,
            chemistry_identity=entry.chemistry_identity,
            family_id=entry.family_id,
            label_source=entry.label_source,
            catalogue_id=identifier,
            catalogue_aliases=aliases,
        )
        family = material_family(new_ferts[name])
        if entry.label_source is not None and family and family["manual_only"]:
            new_ferts[name] = Fertilizer(
                name,
                entry.liquid,
                weight,
                comp,
                0,
                entry.chemistry_identity,
                entry.family_id,
                entry.label_source,
                identifier,
                aliases,
            )

    try:
        validate_catalogue_namespace(new_ferts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_fertilizers(new_ferts)
    FERTILIZERS = new_ferts
    return {"count": len(new_ferts)}


@app.get("/water-profiles")
def water_profiles() -> List[dict]:
    layout = _portable_layout()
    return _named_yaml_entries(
        (shipped_water_profiles_dir(layout.root), layout.water_profiles),
        load_water_profile_data,
    )


@app.get("/water-profiles/{profile_name}")
def water_profile(profile_name: str) -> dict:
    layout = _portable_layout()
    profile_path = resolve_layered_yaml_path(
        _yaml_filename(profile_name),
        layout.water_profiles,
        shipped_water_profiles_dir(layout.root),
    )
    if not profile_path.exists():
        raise HTTPException(status_code=404, detail="Water profile not found")
    try:
        data = load_water_profile_data(profile_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    mg_per_l = _validated_water_mg_l(data["mg_per_l"])
    data["mg_per_l"] = mg_per_l
    try:
        normalized = normalize_water_profile(MOLAR_MASSES, mg_per_l)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["normalized_mg_per_l"] = augment_water_profile_with_elements(MOLAR_MASSES, normalized)
    return data


@app.get("/nutrient-solutions")
def nutrient_solutions() -> List[dict]:
    layout = _portable_layout()
    return _named_yaml_entries(
        (shipped_nutrient_solutions_dir(layout.root), layout.nutrient_solutions),
        resource_listing_loader(load_nutrient_solution_data),
        deletable_directory=layout.nutrient_solutions,
    )


@app.get("/nutrient-solutions/{solution_name}")
def nutrient_solution(solution_name: str) -> dict:
    layout = _portable_layout()
    solution_path = resolve_layered_yaml_path(
        _yaml_filename(solution_name),
        layout.nutrient_solutions,
        shipped_nutrient_solutions_dir(layout.root),
    )
    if not solution_path.exists():
        raise HTTPException(status_code=404, detail="Nutrient Solution not found")
    return load_nutrient_solution_data(solution_path)


@app.delete("/nutrient-solutions/{solution_name}")
def delete_nutrient_solution_profile(solution_name: str) -> dict[str, str]:
    return _delete_user_yaml_resource(
        _portable_layout().nutrient_solutions,
        solution_name,
        "Saved nutrient solution not found",
    )


@app.post("/water-profiles")
@app.put("/water-profiles")
async def save_profile(request: Request) -> dict:
    payload = await _parse_request_payload(request)

    profile = _validated_request_model(WaterProfilePayload, payload)
    name = _required_name(profile.name, "Profile name is required")

    mg_per_l = _validated_water_mg_l(profile.mg_per_l)
    ro_mg_per_l = _validated_water_mg_l(profile.ro_mg_per_l) if profile.ro_mg_per_l is not None else None
    try:
        normalize_water_profile(MOLAR_MASSES, mg_per_l)
        if ro_mg_per_l is not None:
            normalize_water_profile(MOLAR_MASSES, ro_mg_per_l)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    osmosis_percent = _validated_osmosis_percent(profile.osmosis_percent)
    water_profiles_dir = _portable_layout().water_profiles
    profile_path = _saved_yaml_path(water_profiles_dir, name, "Profile name results in empty filename")
    save_water_profile(
        profile_path,
        name=name,
        source=profile.source or "",
        mg_per_l=mg_per_l,
        osmosis_percent=osmosis_percent,
        ro_mg_per_l=ro_mg_per_l,
    )
    return {"status": "ok", "filename": profile_path.name}


@app.post("/nutrient-solutions")
@app.put("/nutrient-solutions")
async def save_nutrient_solution_profile(request: Request) -> dict:
    payload = await _parse_request_payload(request)

    solution = _validated_request_model(NutrientSolutionPayload, payload)
    name = _required_name(solution.name, "Nutrient Solution name is required")

    solution_data = solution.model_dump(exclude_unset=True)
    solution_data.pop("overwrite", None)
    solution_data["name"] = name
    try:
        normalized = normalize_nutrient_solution_data(solution_data)
        for field in ("water_mg_l", "ro_mg_per_l"):
            if field in normalized:
                normalize_water_profile(MOLAR_MASSES, normalized[field])
        normalized = _resolve_active_catalogue_references(normalized)
    except ValueError as exc:
        detail = str(exc)
        target_value_prefix = "targets_mg_per_l."
        if detail.startswith(target_value_prefix):
            target_key = detail.removeprefix(target_value_prefix).split(" ", 1)[0]
            detail = f"Invalid value for {target_key}"
        raise HTTPException(status_code=400, detail=detail) from exc

    layout = _portable_layout()
    nutrient_solutions_dir = layout.nutrient_solutions
    solution_path = _saved_yaml_path(
        nutrient_solutions_dir,
        name,
        "Nutrient Solution name results in empty filename",
    )
    existing_path = resolve_layered_yaml_path(
        solution_path.name,
        layout.nutrient_solutions,
        shipped_nutrient_solutions_dir(layout.root),
    )
    if existing_path.exists() and not solution.overwrite:
        existing_name = existing_path.stem
        existing_has_setup = False
        try:
            existing = load_nutrient_solution_data(existing_path)
            existing_name = existing["name"]
            existing_has_setup = nutrient_solution_has_setup(existing)
        except (AttributeError, OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            logger.warning("Unable to inspect existing nutrient solution %s: %s", existing_path, exc)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "nutrient_solution_exists",
                "name": existing_name,
                "filename": solution_path.name,
                "has_solver_setup": existing_has_setup,
            },
        )

    save_nutrient_solution(solution_path, **normalized)
    return {"status": "ok", "filename": solution_path.name}


@app.get("/molar-masses")
def molar_masses() -> Dict[str, float]:
    _ensure_initialized()
    return MOLAR_MASSES


@app.get("/recipes/default")
def default_recipe() -> dict:
    recipe_path = default_recipe_path(_portable_layout().root)
    if not recipe_path.exists():
        raise HTTPException(status_code=404, detail="Default recipe not found")
    return load_recipe(recipe_path)


@app.get("/recipes")
def recipes() -> List[dict]:
    layout = _portable_layout()
    return _named_yaml_entries(
        (shipped_recipes_dir(layout.root), layout.recipes),
        resource_listing_loader(load_recipe),
        skip=lambda path: path.name == "default.yml",
        deletable_directory=layout.recipes,
    )


@app.get("/recipes/{recipe_name}")
def recipe(recipe_name: str) -> dict:
    layout = _portable_layout()
    recipe_path = resolve_layered_yaml_path(
        _yaml_filename(recipe_name),
        layout.recipes,
        shipped_recipes_dir(layout.root),
    )
    if not recipe_path.exists():
        raise HTTPException(status_code=404, detail="Recipe not found")
    try:
        return load_recipe(recipe_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/recipes/{recipe_name}")
def delete_recipe_profile(recipe_name: str) -> dict[str, str]:
    return _delete_user_yaml_resource(
        _portable_layout().recipes,
        recipe_name,
        "Saved recipe not found",
    )


@app.post("/recipes")
@app.put("/recipes")
async def save_recipe_profile(request: Request) -> dict:
    payload = await _parse_request_payload(request)

    recipe = _validated_request_model(RecipePayload, payload)
    name = _required_name(recipe.name, "Recipe name is required")
    solver_config = _validated_solver_config(recipe.solver_config)
    fertilizers_allowed = _validated_unique_names(
        [str(entry) for entry in recipe.fertilizers_allowed if str(entry).strip()],
        field_name="fertilizers_allowed",
    )

    payload_out = {
        "name": name,
        "liters": recipe.liters,
        "fertilizers": [entry.model_dump() for entry in recipe.fertilizers],
        "fertilizers_allowed": fertilizers_allowed,
        "urea_as_nh4": recipe.urea_as_nh4,
    }
    if recipe.ph_adjuster_names:
        payload_out["ph_adjuster_names"] = _validated_unique_names(
            recipe.ph_adjuster_names, field_name="ph_adjuster_names"
        )
    if solver_config:
        payload_out["solver_config"] = solver_config
    if recipe.water_profile:
        if recipe.water_mg_l is not None or recipe.ro_mg_per_l is not None:
            raise HTTPException(status_code=400, detail="Choose a saved water profile or inline water analysis")
        payload_out["water_profile"] = recipe.water_profile
    if recipe.water_mg_l is not None:
        payload_out["water_mg_l"] = _validated_water_mg_l(recipe.water_mg_l)
    if recipe.ro_mg_per_l is not None:
        payload_out["ro_mg_per_l"] = _validated_water_mg_l(recipe.ro_mg_per_l)
    if recipe.osmosis_percent is not None:
        payload_out["osmosis_percent"] = recipe.osmosis_percent
    if recipe.stock_solution is not None:
        attachment = recipe.stock_solution
        if recipe.water_mg_l is not None or recipe.ro_mg_per_l is not None:
            source = StockWater(
                mg_per_l=payload_out.get("water_mg_l", {}),
                ro_mg_per_l=payload_out.get("ro_mg_per_l"),
                osmosis_percent=recipe.osmosis_percent or 0,
            )
            attachment = attachment.model_copy(update={"source_water": source})
        payload_out["stock_solution"] = attachment.model_dump()
    if recipe.inventory_uncertainty is not None:
        try:
            payload_out["inventory_uncertainty"] = validate_inventory_options(
                recipe.inventory_uncertainty, recipe.liters
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if recipe.solution_chemistry is not None:
        try:
            payload_out["solution_chemistry"] = validate_solution_chemistry_schema(recipe.solution_chemistry)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    recipes_dir = _portable_layout().recipes
    recipe_path = _saved_yaml_path(recipes_dir, name, "Recipe name results in empty filename")
    save_recipe(recipe_path, _resolve_active_catalogue_references(payload_out))
    return {"status": "ok", "filename": recipe_path.name}


def _resolve_active_catalogue_references(recipe: dict) -> dict:
    """Accept stable catalogue IDs and legacy names at the public API boundary."""
    _ensure_initialized()
    try:
        if any(material.catalogue_id for material in FERTILIZERS.values()):
            return convert_catalogue_references(recipe, FERTILIZERS, restore=True)
        mapping = active_catalogue_reference_map(FERTILIZERS)
        return migrate_recipe_references(recipe, mapping, {}, FERTILIZERS)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _calculation_inputs(
    payload: RecipeRequest,
) -> tuple[dict, dict[str, WaterValue], float, dict[str, WaterValue] | None]:
    water_mg_l: Dict[str, WaterValue] = {}
    osmosis_percent = 0.0
    ro_mg_per_l = None
    if payload.water_profile and payload.water_profile_name and payload.water_profile != payload.water_profile_name:
        raise HTTPException(status_code=400, detail="Conflicting saved water profile references")
    water_reference = payload.water_profile_name or payload.water_profile
    if water_reference and (payload.water_mg_l is not None or payload.ro_mg_per_l is not None):
        raise HTTPException(status_code=400, detail="Choose a saved water profile or inline water analysis")
    frozen = saved_recipe_water(payload.model_dump())
    if frozen is not None:
        water_mg_l = _validated_water_mg_l(frozen["mg_per_l"])
        ro = frozen.get("ro_mg_per_l")
        ro_mg_per_l = _validated_water_mg_l(ro) if ro is not None else None
        osmosis_percent = _validated_osmosis_percent(frozen.get("osmosis_percent"))
    elif water_reference:
        layout = _portable_layout()
        profile_path = resolve_layered_yaml_path(
            _yaml_filename(water_reference),
            layout.water_profiles,
            shipped_water_profiles_dir(layout.root),
        )
        if not profile_path.exists():
            raise HTTPException(status_code=404, detail="Water profile not found")
        try:
            profile = load_water_profile_data(profile_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        mg_per_l = profile["mg_per_l"]
        ro_mg_per_l = profile.get("ro_mg_per_l")
        water_mg_l = _validated_water_mg_l(mg_per_l)
        override = payload.osmosis_percent
        osmosis_percent = _validated_osmosis_percent(profile.get("osmosis_percent") if override is None else override)

    recipe = {
        "liters": payload.liters,
        "solution_chemistry": payload.solution_chemistry,
        "inventory_uncertainty": payload.inventory_uncertainty,
        "fertilizers": [entry.model_dump() for entry in payload.fertilizers],
        "ph_adjuster_names": payload.ph_adjuster_names,
        "urea_as_nh4": payload.urea_as_nh4,
    }
    return _resolve_active_catalogue_references(recipe), water_mg_l, osmosis_percent, ro_mg_per_l


@app.post("/stock-solutions/migrate-settings", response_model=StockSettings)
def stock_settings_migration(payload: StockSettingsMigrationRequest) -> StockSettings:
    try:
        return migrate_stock_settings(payload.settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/stock-solutions/equipment-profile/validate")
def validate_equipment_profile(payload: EquipmentProfile) -> dict:
    return payload.descriptor()


_wired_probe_lock = threading.Lock()


@app.post("/stock-solutions/modbus/connection-probe")
def modbus_connection_probe(payload: ConnectionProbeConfig, request: Request) -> dict:
    if sys.platform == "emscripten":
        raise HTTPException(status_code=501, detail="Wired diagnostics require the local desktop runtime")
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Local desktop connection probe only")
    if not _wired_probe_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another wired connection probe is active")
    try:
        return probe_connection(payload)
    except (OSError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _wired_probe_lock.release()


@app.post("/stock-solutions/modbus/monitor")
def modbus_monitor(payload: WiredMonitorRequest, request: Request) -> dict:
    if sys.platform == "emscripten":
        raise HTTPException(status_code=501, detail="Wired monitoring requires the local desktop runtime")
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Local desktop monitoring only")
    try:
        return read_wired_monitor(payload)
    except (OSError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/stock-solutions/modbus/read-preview")
def modbus_read_preview(payload: ModbusReadRequest) -> dict:
    try:
        return review_modbus_read(payload)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_windows_ble_lock = threading.Lock()


@app.post("/stock-solutions/gateway/windows-receipt-probe")
def windows_ble_receipt_probe(payload: WindowsBLEProbeRequest, request: Request) -> dict:
    if sys.platform != "win32":
        raise HTTPException(status_code=501, detail="Native BLE receipt transport requires Windows")
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Local desktop BLE only")
    from horticalc.windows_ble import exchange_windows_receipt_probe

    if not _windows_ble_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another Windows BLE transaction is active")
    try:
        return exchange_windows_receipt_probe(payload)
    except (OSError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _windows_ble_lock.release()


@app.post("/stock-solutions/gateway/simulation-request")
def prepare_simulation_request(payload: SimulationRequestTransfer) -> dict:
    try:
        return simulation_request_transfer(payload)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/stock-solutions/gateway/review")
def review_ble_gateway(payload: GatewayReviewRequest) -> dict:
    return review_gateway_frame(payload)


@app.post("/stock-solutions/gateway/accept")
def accept_ble_gateway(payload: GatewayAcceptRequest) -> dict:
    try:
        return accept_gateway_frame(payload)
    except (OSError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/stock-solutions/flowmeter/convert")
def convert_flowmeter_sample(payload: FlowmeterSample) -> dict:
    try:
        return payload.convert()
    except (ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def build_stock_plan(payload: StockPlanRequest) -> dict:
    _ensure_initialized()
    recipe, water_mg_l, osmosis_percent, ro_mg_per_l = _calculation_inputs(payload.recipe)
    try:
        result = plan_stock_solutions(
            recipe,
            StockWater(mg_per_l=water_mg_l, osmosis_percent=osmosis_percent, ro_mg_per_l=ro_mg_per_l),
            StockSettings(
                **_resolve_active_catalogue_references({"stock_solution": payload.settings.model_dump()})[
                    "stock_solution"
                ]
            ),
            FERTILIZERS,
            MOLAR_MASSES,
            suggest_assignments=payload.suggest_assignments,
            assess_chemistry=payload.assess_chemistry,
            preview_separation=payload.preview_separation,
            preview_dilution=payload.preview_dilution,
        )
        if payload.acid_receipt_fingerprint is not None:
            result["delivery"]["confirmed_acid_receipt_fingerprint"] = verify_prepared_acid_receipt(
                result, payload.acid_receipt_fingerprint
            )
        if sum(item is not None for item in (payload.injection, payload.session_preview, payload.session_trace)) > 1:
            raise ValueError("Choose manual injection planning, session preview or session trace")
        if payload.injection is not None:
            result["injection_plan"] = plan_stock_injection(result, payload.injection)
        if payload.session_preview is not None:
            result["session_preview"] = preview_injection_session(result, payload.session_preview)
        if payload.session_trace is not None:
            result["session_trace"] = preview_session_trace(result, payload.session_trace)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@app.post("/stock-solutions/plan", response_model=StockPlanResponse)
def stock_plan(payload: StockPlanRequest) -> StockPlanResponse:
    return StockPlanResponse(**build_stock_plan(payload))


@app.post("/calculate", response_model=CalculationResponse)
def calculate(payload: RecipeRequest) -> CalculationResponse:
    _ensure_initialized()
    recipe, water_mg_l, osmosis_percent, ro_mg_per_l = _calculation_inputs(payload)

    try:
        result = compute_solution(
            recipe,
            FERTILIZERS,
            MOLAR_MASSES,
            water_mg_l=water_mg_l,
            osmosis_percent=osmosis_percent,
            ro_water_mg_l=ro_mg_per_l,
        )
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return CalculationResponse(**result.to_dict())


def _solve_inputs(payload: SolveRequest) -> tuple[dict, dict | None]:
    _ensure_initialized()
    water_profile_data: Dict[str, Any] | None = None
    if payload.water_profile:
        water_profile_data = dict(payload.water_profile)
        raw_mg_per_l = water_profile_data.get("mg_per_l")
        if raw_mg_per_l is None:
            mg_per_l = {}
        elif isinstance(raw_mg_per_l, dict):
            mg_per_l = raw_mg_per_l
        else:
            raise HTTPException(
                status_code=400,
                detail="water_profile.mg_per_l must be an object",
            )
        water_profile_data["mg_per_l"] = _validated_water_mg_l(mg_per_l)
        if water_profile_data.get("ro_mg_per_l") is not None:
            if not isinstance(water_profile_data["ro_mg_per_l"], dict):
                raise HTTPException(status_code=400, detail="water_profile.ro_mg_per_l must be an object")
            water_profile_data["ro_mg_per_l"] = _validated_water_mg_l(water_profile_data["ro_mg_per_l"])
        water_profile_data["osmosis_percent"] = _validated_osmosis_percent(water_profile_data.get("osmosis_percent"))

    fertilizers_allowed = _validated_unique_names(
        payload.fertilizers_allowed,
        field_name="fertilizers_allowed",
    )
    targets = payload.targets
    if payload.tissue_wue is not None:
        try:
            derived = calculate_tissue(payload.tissue_wue)["targets_mg_per_l"]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        derived = {key: value for key, value in derived.items() if value is not None}
        if targets and targets != derived:
            raise HTTPException(status_code=400, detail="WUE targets must match the measured composition and WUE")
        targets = derived
    recipe = {
        "liters": payload.liters,
        "targets": _validated_float_mapping(targets, ALLOWED_TARGET_KEYS, "Invalid target key"),
        "fertilizers_allowed": fertilizers_allowed,
        "nutrient_bounds_mg_per_l": payload.nutrient_bounds_mg_per_l,
        "fertilizer_prices_per_kg": payload.fertilizer_prices_per_kg,
        "fertilizer_stock_kg": payload.fertilizer_stock_kg,
        "solution_chemistry": payload.solution_chemistry,
        "inventory_uncertainty": payload.inventory_uncertainty,
        "fixed_grams": payload.fixed_grams,
        "ph_adjuster_names": payload.ph_adjuster_names,
        "urea_as_nh4": payload.urea_as_nh4,
        "solver_config": _validated_solver_config(payload.solver_config),
    }

    if payload.lab_context is not None and (
        payload.lab_context.soil is not None or payload.lab_context.tissue is not None
    ):
        try:
            recipe["_lab_priority_review"] = apply_lab_priorities(recipe, payload.lab_context)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _resolve_active_catalogue_references(recipe), water_profile_data


def _mark_tissue_wue_draft(result_data: dict[str, Any], source: TissueRequest) -> None:
    # Preserve the numerical solver result and record why it is not a field prescription.
    diagnostics = result_data["nutrient_diagnostics"]
    feasibility = diagnostics["feasibility"]
    if "tissue_wue_draft" not in diagnostics:
        diagnostics["tissue_wue_draft"] = {
            "method": "hydrobuddy-tissue-wue-dry-mass",
            "input": source.model_dump(),
            "field_use_approved": False,
            "mathematical_application_status": feasibility["application_status"],
        }
    if feasibility["application_status"] == "verified_targets":
        feasibility["application_status"] = "draft_only"
    if diagnostics.get("manual_nutrient_limits") is not None:
        diagnostics["manual_nutrient_limits"]["can_export_with_warning"] = False


def _restrict_tissue_wue_proposal(proposal: dict[str, Any], source: TissueRequest) -> None:
    _mark_tissue_wue_draft(proposal["result"], source)
    for result in (proposal.get("comparison") or {}).values():
        if isinstance(result, dict) and "nutrient_diagnostics" in result:
            _mark_tissue_wue_draft(result, source)
    checks = [proposal["delivery_checks"]]
    checks.extend(item["delivery_checks"] for item in proposal.get("alternatives", {}).values())
    for check in checks:
        check["can_apply"] = False
        check["can_export_manual"] = False
        check["blocking_reasons"] = sorted({*check["blocking_reasons"], "scientific_wue_draft"})
    proposal["delivery_plan"] = None
    proposal["physical_approval"] = False


@app.post("/solve/fertilizer-screen")
def fertilizer_screen(payload: SolveRequest) -> dict:
    recipe, water_profile_data = _solve_inputs(payload)
    try:
        screen = screen_fertilizer_selection(
            recipe, ferts=FERTILIZERS, mm=MOLAR_MASSES, water_profile_data=water_profile_data
        )
        if "_lab_priority_review" in recipe:
            screen["lab_priority_review"] = recipe["_lab_priority_review"]
        return screen
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/solve/recommend")
def recommend(payload: RecommendationRequest) -> dict:
    recipe, water_profile_data = _solve_inputs(payload)
    try:
        settings = (
            StockSettings(
                **_resolve_active_catalogue_references({"stock_solution": payload.stock_settings.model_dump()})[
                    "stock_solution"
                ]
            )
            if payload.stock_settings is not None
            else None
        )
        proposal = recommend_fertilizers(
            recipe, ferts=FERTILIZERS, mm=MOLAR_MASSES, water_profile_data=water_profile_data, stock_settings=settings
        )
        if payload.tissue_wue is not None:
            _restrict_tissue_wue_proposal(proposal, payload.tissue_wue)
        if "_lab_priority_review" in recipe:
            restrict_lab_proposal(proposal, recipe["_lab_priority_review"])
        return proposal
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/solve", response_model=SolveResponse)
def solve(payload: SolveRequest) -> SolveResponse:
    recipe, water_profile_data = _solve_inputs(payload)
    if payload.advisory_nutrient_bounds:
        recipe["advisory_nutrient_bounds"] = True
    try:
        result = solve_recipe_data(
            recipe,
            ferts=FERTILIZERS,
            mm=MOLAR_MASSES,
            water_profile_data=water_profile_data,
            evaluate_remedies=payload.evaluate_remedies
            and payload.tissue_wue is None
            and "_lab_priority_review" not in recipe,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result_data = result.to_dict()
    if payload.tissue_wue is not None:
        _mark_tissue_wue_draft(result_data, payload.tissue_wue)
    if "_lab_priority_review" in recipe:
        mark_lab_draft(result_data, recipe["_lab_priority_review"])
    if payload.tissue_wue is not None or "_lab_priority_review" in recipe:
        # No delivery plan or ordinary restorable/acceptable solver history for a scientific draft.
        return SolveResponse(**result_data)

    if payload.stock_settings is not None:
        settings = StockSettings(
            **_resolve_active_catalogue_references({"stock_solution": payload.stock_settings.model_dump()})[
                "stock_solution"
            ]
        )
        recipe["stock_settings"] = settings.model_dump()
        source_water = StockWater(**_resolved_history_water_profile(water_profile_data))
        result_data.update(
            review_solved_delivery(recipe, result_data, settings, source_water, FERTILIZERS, MOLAR_MASSES)
        )
    try:
        history_result = dict(result_data)
        history_result["nutrient_diagnostics"] = {
            key: value for key, value in result_data["nutrient_diagnostics"].items() if key != "evaluated_remedies"
        }
        _record_solver_history(recipe, history_result, water_profile_data)
    except Exception:
        logger.exception("Unable to record successful solver run")
    return SolveResponse(**result_data)


def _resolved_history_water_profile(water_profile_data: dict[str, Any] | None) -> dict[str, Any]:
    if water_profile_data is not None:
        return {
            **(
                {"ro_mg_per_l": water_profile_data["ro_mg_per_l"]}
                if water_profile_data.get("ro_mg_per_l") is not None
                else {}
            ),
            "mg_per_l": dict(water_profile_data.get("mg_per_l") or {}),
            "osmosis_percent": float(water_profile_data.get("osmosis_percent", 0)),
        }
    layout = _portable_layout()
    default_path = resolve_layered_yaml_path(
        "default.yml",
        layout.water_profiles,
        shipped_water_profiles_dir(layout.root),
    )
    profile = load_water_profile_data(default_path)
    return {
        **({"ro_mg_per_l": profile["ro_mg_per_l"]} if profile.get("ro_mg_per_l") is not None else {}),
        "mg_per_l": dict(profile.get("mg_per_l") or {}),
        "osmosis_percent": float(profile.get("osmosis_percent", 0)),
    }


def _history_calculation_snapshot(
    result_data: dict[str, Any],
    water_profile: dict[str, Any],
    *,
    urea_as_nh4: bool,
    ph_adjuster_names: list[str] | None = None,
) -> dict[str, Any]:
    calculation = compute_solution(
        {
            "liters": result_data["liters"],
            "fertilizers": result_data.get("fertilizers") or [],
            "ph_adjuster_names": ph_adjuster_names or [],
            "urea_as_nh4": urea_as_nh4,
        },
        FERTILIZERS,
        MOLAR_MASSES,
        water_mg_l=dict(water_profile.get("mg_per_l") or {}),
        osmosis_percent=float(water_profile.get("osmosis_percent", 0)),
        ro_water_mg_l=water_profile.get("ro_mg_per_l"),
    ).to_dict()
    return {
        "npk_metrics": calculation.get("npk_metrics") or {},
        "ec": calculation.get("ec") or {},
        "elements_mg_per_l": calculation.get("elements_mg_per_l") or {},
        "final_elements_verified_mg_per_l": calculation.get("final_elements_verified_mg_per_l") or {},
        "water_calculation_provisional": calculation.get("water_calculation_provisional", True),
    }


def _record_solver_history(
    recipe: dict[str, Any],
    result_data: dict[str, Any],
    water_profile_data: dict[str, Any] | None,
) -> None:
    if os.environ.get("HORTICALC_TEST_DISABLE_SOLVER_HISTORY") == "1":
        return None
    limit = _effective_solver_history_limit()
    if limit == 0:
        return None
    water_profile = _resolved_history_water_profile(water_profile_data)
    try:
        calculation = (result_data.get("delivery_plan") or {}).get("final_solution") or _history_calculation_snapshot(
            result_data,
            water_profile,
            urea_as_nh4=bool(recipe.get("urea_as_nh4")),
            ph_adjuster_names=recipe.get("ph_adjuster_names"),
        )
    except Exception:
        logger.exception("Unable to build printable calculation snapshot for solver history")
        calculation = {}

    fertilizer_kinds = {}
    for fertilizer in result_data.get("fertilizers") or []:
        name = str(fertilizer.get("name") or "")
        definition = FERTILIZERS.get(name)
        fertilizer_kinds[name] = "liquid" if definition is not None and definition.liquid else "solid"

    entry = {
        "schema_version": SOLVER_HISTORY_SCHEMA_VERSION,
        "id": str(uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "setup": {
            "liters": float(recipe.get("liters", result_data.get("liters", 10))),
            "targets": dict(recipe.get("targets") or {}),
            "water_profile": water_profile,
            "fertilizers_allowed": list(recipe.get("fertilizers_allowed") or []),
            "fixed_grams": dict(recipe.get("fixed_grams") or {}),
            "urea_as_nh4": bool(recipe.get("urea_as_nh4")),
            "solver_config": dict(recipe.get("solver_config") or {}),
        },
        "result": result_data,
        "fertilizer_kinds": fertilizer_kinds,
        "calculation": calculation,
    }
    if recipe.get("ph_adjuster_names"):
        entry["setup"]["ph_adjuster_names"] = list(recipe["ph_adjuster_names"])
    if recipe.get("stock_settings") is not None:
        entry["setup"]["stock_settings"] = recipe["stock_settings"]
    if recipe.get("solution_chemistry") is not None:
        entry["setup"]["solution_chemistry"] = recipe["solution_chemistry"]
    if recipe.get("inventory_uncertainty") is not None:
        entry["setup"]["inventory_uncertainty"] = recipe["inventory_uncertainty"]
    if recipe.get("fertilizer_prices_per_kg") is not None:
        entry["setup"]["fertilizer_prices_per_kg"] = recipe["fertilizer_prices_per_kg"]
    if recipe.get("fertilizer_stock_kg") is not None:
        entry["setup"]["fertilizer_stock_kg"] = recipe["fertilizer_stock_kg"]
    if recipe.get("nutrient_bounds_mg_per_l"):
        entry["setup"]["nutrient_bounds_mg_per_l"] = recipe["nutrient_bounds_mg_per_l"]
    if recipe.get("advisory_nutrient_bounds"):
        entry["setup"]["advisory_nutrient_bounds"] = True
    snapshot = {
        "engine_version": __version__,
        "setup": entry["setup"],
        "fertilizer_assays": {
            name: asdict(FERTILIZERS[name]) for name in sorted(entry["setup"]["fertilizers_allowed"])
        },
        "molar_masses": MOLAR_MASSES,
        "doses": result_data.get("fertilizers") or [],
        "application_status": result_data["nutrient_diagnostics"].get("feasibility", {}).get("application_status"),
    }
    entry["snapshot"] = snapshot
    fingerprint = snapshot_fingerprint(snapshot)
    entry["fingerprint"] = fingerprint
    append_solver_history(_solver_history_path(), entry, limit)


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
