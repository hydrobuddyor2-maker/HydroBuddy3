from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List

import numpy as np

from .chemistry import (
    ALLOWED_TARGET_KEYS,
    DEFAULT_PORTFOLIO_MACRO_KEYS,
    DEFAULT_PORTFOLIO_MICRO_KEYS,
    FERTILIZER_N_FORM_OUTPUT_KEYS,
    N_FORM_KEYS,
    OTHER_ELEMENT_FORMS,
    OXIDE_ELEMENT_FORMS,
)
from .core import (
    _form_to_element,
    _oxide_to_element,
    compute_solution,
    saved_recipe_water,
)
from .data_io import (
    Fertilizer,
    load_fertilizers,
    load_molar_masses,
    load_recipe,
    load_water_profile_data,
)
from .material_quality import audit_materials, validate_assay_mass
from .nutrient_diagnostics import assess_target_feasibility, build_nutrient_diagnostics, normalize_nutrient_bounds
from .paths import resolve_water_profile_name
from .priority_solver import InfeasiblePriorityProblem, solve_hierarchical_priorities
from .solver_config import (
    DEFAULT_TARGET_PRIORITY,
    NITROGEN_OBJECTIVE_MODES,
    SOLVER_CONFIG_DEFAULTS,
    resolve_solver_config,
)
from .validation import non_negative_float, percentage_float, positive_float, unique_strings
from .water_evidence import WaterValue, validate_water_values

ALWAYS_IGNORED_TARGETS = {"NA", "CL"}
S_TARGETS = {"S"}
DEFAULT_SOLVER_CONFIG = dict(SOLVER_CONFIG_DEFAULTS)
SOLVER_OUTPUT_DOSE_EPSILON = 1e-10


@dataclass
class SolveResult:
    liters: float
    solver_model: str
    fertilizers: List[Dict[str, float | str]]
    objective_elements: List[str]
    ignored_elements: List[str]
    target_priorities: Dict[str, Dict[str, int]]
    priority_stages: List[Dict[str, int | float]]
    targets_mg_l: Dict[str, float]
    achieved_elements_mg_l: Dict[str, float]
    errors_mg_l: Dict[str, float]
    errors_percent: Dict[str, float]
    nutrient_diagnostics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "liters": self.liters,
            "solver_model": self.solver_model,
            "fertilizers": self.fertilizers,
            "objective_elements": self.objective_elements,
            "ignored_elements": self.ignored_elements,
            "target_priorities": self.target_priorities,
            "priority_stages": self.priority_stages,
            "targets_mg_per_l": self.targets_mg_l,
            "achieved_elements_mg_per_l": self.achieved_elements_mg_l,
            "errors_mg_per_l": self.errors_mg_l,
            "errors_percent": self.errors_percent,
            "nutrient_diagnostics": self.nutrient_diagnostics,
        }


def _nnls(A: np.ndarray, b: np.ndarray, tol: float = 1e-10, max_iter: int = 500) -> np.ndarray:
    m, n = A.shape
    x = np.zeros(n)
    passive = np.zeros(n, dtype=bool)
    w = A.T @ (b - A @ x)
    iters = 0
    while np.any(w > tol) and iters < max_iter:
        t = int(np.argmax(w))
        passive[t] = True
        while True:
            Ap = A[:, passive]
            if Ap.size == 0:
                break
            z = np.zeros(n)
            z_passive, *_ = np.linalg.lstsq(Ap, b, rcond=None)
            z[passive] = z_passive
            if np.all(z[passive] > tol):
                x = z
                break
            negative = (z <= tol) & passive
            alpha = np.min(x[negative] / (x[negative] - z[negative]))
            x = x + alpha * (z - x)
            passive[(np.abs(x) <= tol) & passive] = False
        w = A.T @ (b - A @ x)
        iters += 1
    return x


def _bounded_nnls(
    A: np.ndarray,
    b: np.ndarray,
    upper_bounds: np.ndarray,
    *,
    tol: float = 1e-10,
    max_iter: int = 10000,
) -> np.ndarray:
    """Solve non-negative least squares with optional per-column upper bounds."""
    if A.size == 0:
        return np.zeros(A.shape[1])
    upper = np.asarray(upper_bounds, dtype=float)
    if upper.shape != (A.shape[1],):
        raise ValueError("upper_bounds must match the number of fertilizer columns")
    if np.any(np.isnan(upper)) or np.any(upper < 0.0):
        raise ValueError("upper_bounds must be non-negative")
    if np.all(np.isinf(upper)):
        return _nnls(A, b, tol=tol)

    unconstrained = _nnls(A, b, tol=tol)
    x = np.clip(unconstrained, 0.0, upper)
    spectral_norm = float(np.linalg.norm(A, ord=2))
    if spectral_norm <= tol:
        return np.zeros(A.shape[1])
    step = 1.0 / (spectral_norm * spectral_norm)
    y = x.copy()
    momentum = 1.0
    for _ in range(max_iter):
        gradient = A.T @ (A @ y - b)
        updated = np.clip(y - step * gradient, 0.0, upper)
        if np.max(np.abs(updated - x), initial=0.0) <= tol * max(
            1.0,
            np.max(np.abs(x), initial=0.0),
        ):
            x = updated
            break
        next_momentum = (1.0 + np.sqrt(1.0 + 4.0 * momentum * momentum)) / 2.0
        y = updated + ((momentum - 1.0) / next_momentum) * (updated - x)
        x = updated
        momentum = next_momentum
    return np.clip(x, 0.0, upper)


def _normalize_targets(targets: Dict[str, float]) -> Dict[str, float]:
    cleaned: Dict[str, float] = {}
    for key, value in (targets or {}).items():
        if key is None:
            continue
        key_text = str(key)
        if key_text not in ALLOWED_TARGET_KEYS:
            raise ValueError(f"Invalid target key: {key_text}")
        target_value = non_negative_float(value, f"target {key_text}")
        cleaned[key_text] = target_value
    return cleaned


def _objective_keys(
    targets: Dict[str, float],
    *,
    nitrogen_objective_mode: str = "as_targets",
    s_objective_enabled: bool = False,
    include_zero_n_forms: bool = False,
) -> List[str]:
    if nitrogen_objective_mode not in NITROGEN_OBJECTIVE_MODES:
        allowed = ", ".join(sorted(NITROGEN_OBJECTIVE_MODES))
        raise ValueError(f"Unknown nitrogen_objective_mode: {nitrogen_objective_mode!r}; expected one of {allowed}")
    keys = []
    for key, val in targets.items():
        include_zero_n_form = (nitrogen_objective_mode == "n_forms_only" or include_zero_n_forms) and key in N_FORM_KEYS
        if val == 0 and not include_zero_n_form:
            continue
        key_upper = key.upper()
        if key_upper in ALWAYS_IGNORED_TARGETS:
            continue
        if key_upper in S_TARGETS and not s_objective_enabled:
            continue
        keys.append(key)
    if nitrogen_objective_mode == "n_total_only":
        return [key for key in keys if key not in N_FORM_KEYS]
    if nitrogen_objective_mode == "n_forms_only":
        return [key for key in keys if key != "N_total"]
    return keys


def _fertilizer_element_contrib_per_g(
    fert: Fertilizer, mm: Dict[str, float], *, urea_as_nh4: bool = False
) -> Dict[str, float]:
    validate_assay_mass(fert.comp, mm)
    elements: Dict[str, float] = {}
    wf = float(fert.weight_factor or 1.0)

    def add(key: str, value: float) -> None:
        if value == 0:
            return
        elements[key] = elements.get(key, 0.0) + value

    for form, frac in fert.comp.items():
        mg_per_g = float(frac) * 1000.0 * wf
        n_form_key = FERTILIZER_N_FORM_OUTPUT_KEYS.get("NH4" if form == "UREA" and urea_as_nh4 else form)
        if n_form_key is not None:
            add("N_total", mg_per_g)
            add(n_form_key, mg_per_g)
            continue
        if form in OXIDE_ELEMENT_FORMS:
            element, mg_el = _oxide_to_element(mg_per_g, mm, form)
            add(element, mg_el)
            continue
        if form in OTHER_ELEMENT_FORMS:
            element, mg_el = _form_to_element(mg_per_g, mm, form)
            add(element, mg_el)
            continue
        if form == "HCO3":
            add("HCO3", mg_per_g)
            continue

    return elements


def _build_row_scales(
    objective_keys: List[str],
    targets_raw: Dict[str, float],
    b: np.ndarray,
    *,
    eps_mg_per_l: float = 1.0,
) -> np.ndarray:
    scales = np.zeros(len(objective_keys))
    for idx, key in enumerate(objective_keys):
        target_i = abs(float(targets_raw.get(key, 0.0)))
        b_i = abs(float(b[idx]))
        scales[idx] = max(target_i, b_i, eps_mg_per_l)
    return scales


def _nnls_weighted_irls(
    A: np.ndarray,
    b: np.ndarray,
    *,
    scales: np.ndarray,
    priority_factors: np.ndarray | None,
    overshoot_only_weights: np.ndarray | None,
    overshoot_penalty: float,
    max_outer_iter: int,
    tol: float,
    rtol: float,
    upper_bounds: np.ndarray,
    dose_fit: Callable = _bounded_nnls,
) -> np.ndarray:
    if A.size == 0:
        return np.array([])
    if priority_factors is None:
        priority_factors = np.ones_like(scales)
    base_w = priority_factors / np.maximum(scales, tol)
    overshoot_only = overshoot_only_weights
    if overshoot_only is None:
        overshoot_only = np.zeros_like(base_w)
    A_weighted = A * base_w[:, None]
    b_weighted = b * base_w
    x = dose_fit(A_weighted, b_weighted, upper_bounds, tol=tol)
    for _ in range(max_outer_iter - 1):
        r = A @ x - b
        w = base_w * (1.0 + overshoot_penalty * (r > 0)) + overshoot_only * (r > 0)
        A_weighted = A * w[:, None]
        b_weighted = b * w
        x_new = dose_fit(A_weighted, b_weighted, upper_bounds, tol=tol)
        if np.max(np.abs(x_new - x)) <= rtol * max(1.0, np.max(np.abs(x))):
            x = x_new
            break
        x = x_new
    return x


def _build_base_priority(
    objective_keys: List[str],
    *,
    n_form_priority_weights: Dict[str, float],
) -> np.ndarray:
    base_priority = np.ones(len(objective_keys), dtype=float)
    for idx, key in enumerate(objective_keys):
        if key in n_form_priority_weights:
            base_priority[idx] *= max(0.0, float(n_form_priority_weights[key]))
    n_total_priority = None
    for idx, key in enumerate(objective_keys):
        if key == "N_total":
            n_total_priority = base_priority[idx]
            break
    if n_total_priority is not None:
        for idx, key in enumerate(objective_keys):
            if key in ("N_NO3", "N_NH4", "N_UREA"):
                base_priority[idx] = min(base_priority[idx], n_total_priority)
    return base_priority


def _build_matrix(
    fertilizers: List[Fertilizer],
    mm: Dict[str, float],
    keys: List[str],
    liters: float,
    *,
    urea_as_nh4: bool = False,
) -> np.ndarray:
    matrix = np.zeros((len(keys), len(fertilizers)))
    for col, fert in enumerate(fertilizers):
        contrib = _fertilizer_element_contrib_per_g(fert, mm, urea_as_nh4=urea_as_nh4)
        for row, key in enumerate(keys):
            matrix[row, col] = contrib.get(key, 0.0) / liters
    return matrix


def _build_n_total_overshoot_weights(
    objective_keys: List[str],
    scales: np.ndarray,
    base_priority: np.ndarray,
    governor_weight: float,
) -> np.ndarray:
    weights = np.zeros(len(objective_keys), dtype=float)
    for idx, key in enumerate(objective_keys):
        if key == "N_total":
            scale = max(scales[idx], 1e-12)
            weights[idx] = (base_priority[idx] / scale) * max(0.0, float(governor_weight))
    return weights


def _solve_weights(
    A: np.ndarray,
    b: np.ndarray,
    fixed: np.ndarray,
    variable_mask: np.ndarray,
    *,
    relative_weighting: bool = False,
    objective_keys: List[str] | None = None,
    targets_raw: Dict[str, float] | None = None,
    n_form_priority_weights: Dict[str, float] | None = None,
    n_total_governor_enabled: bool = False,
    n_total_governor_weight: float = 1.0,
    overshoot_penalty: float = 1.0,
    irls_max_outer_iter: int = 4,
    scale_eps_mg_per_l: float = 1.0,
    upper_bounds: np.ndarray | None = None,
    dose_fit: Callable = _bounded_nnls,
) -> np.ndarray:
    if A.size == 0:
        return np.array([])
    if fixed.size:
        b = b - A @ fixed
    A_var = A[:, variable_mask]
    if A_var.size == 0:
        return np.zeros(int(variable_mask.sum()))
    variable_upper_bounds = (
        np.full(A_var.shape[1], np.inf)
        if upper_bounds is None
        else np.asarray(upper_bounds, dtype=float)[variable_mask]
    )
    if not relative_weighting:
        return dose_fit(A_var, b, variable_upper_bounds)
    if objective_keys is None or targets_raw is None:
        raise ValueError("objective_keys and targets_raw are required when relative_weighting is enabled")
    scales = _build_row_scales(objective_keys, targets_raw, b, eps_mg_per_l=scale_eps_mg_per_l)
    base_priority = _build_base_priority(
        objective_keys,
        n_form_priority_weights=n_form_priority_weights or {},
    )
    overshoot_only_weights = None
    if n_total_governor_enabled:
        overshoot_only_weights = _build_n_total_overshoot_weights(
            objective_keys,
            scales,
            base_priority,
            n_total_governor_weight,
        )
    return _nnls_weighted_irls(
        A_var,
        b,
        scales=scales,
        priority_factors=base_priority,
        overshoot_only_weights=overshoot_only_weights,
        overshoot_penalty=overshoot_penalty,
        max_outer_iter=irls_max_outer_iter,
        tol=1e-10,
        rtol=1e-6,
        upper_bounds=variable_upper_bounds,
        dose_fit=dose_fit,
    )


def _score_percent_errors(
    objective_keys: List[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
    *,
    scale_eps_mg_per_l: float = 1.0,
) -> tuple[float, ...]:
    errors = _objective_percent_errors(
        objective_keys, targets_raw, achieved_elements, scale_eps_mg_per_l=scale_eps_mg_per_l
    )
    return (max(errors, default=0.0),)


def _signed_percent_error(target: float, achieved: float) -> float:
    return 0.0 if target == 0.0 else (achieved - target) / target * 100.0


def _objective_percent_errors(
    objective_keys: List[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
    *,
    scale_eps_mg_per_l: float = 1.0,
) -> tuple[float, ...]:
    errors: list[float] = []
    for key in objective_keys:
        target = float(targets_raw.get(key, 0.0))
        achieved_val = float(achieved_elements.get(key, 0.0))
        error = (
            achieved_val / scale_eps_mg_per_l * 100.0 if target == 0.0 else _signed_percent_error(target, achieved_val)
        )
        errors.append(abs(error))
    return tuple(errors)


def _solver_config_value_matches_default(key: str, value: object) -> bool:
    if key not in DEFAULT_SOLVER_CONFIG:
        return False
    default_value = DEFAULT_SOLVER_CONFIG[key]
    if isinstance(default_value, bool):
        return bool(value) is default_value
    if isinstance(default_value, int) and not isinstance(default_value, bool):
        try:
            return int(value) == default_value
        except (TypeError, ValueError):
            return False
    if isinstance(default_value, float):
        try:
            return abs(float(value) - default_value) <= 1e-12
        except (TypeError, ValueError):
            return False
    return str(value) == str(default_value)


def _uses_default_solver_portfolio(solver_config: Dict[str, object]) -> bool:
    if not solver_config:
        return True
    return all(_solver_config_value_matches_default(str(key), value) for key, value in solver_config.items())


def _percent_errors(
    keys: list[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
) -> list[float]:
    errors: list[float] = []
    for key in keys:
        target_value = float(targets_raw.get(key, 0.0))
        if target_value == 0.0:
            continue
        achieved_value = float(achieved_elements.get(key, 0.0))
        errors.append(_signed_percent_error(target_value, achieved_value))
    return errors


def _rms_percent_error(
    keys: list[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
) -> float:
    errors = _percent_errors(keys, targets_raw, achieved_elements)
    if not errors:
        return 0.0
    squared_errors = [error**2 for error in errors]
    return float(np.sqrt(sum(squared_errors) / len(squared_errors)))


def _max_percent_error(
    keys: list[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
) -> float:
    return max((abs(error) for error in _percent_errors(keys, targets_raw, achieved_elements)), default=0.0)


def _default_portfolio_score(
    objective_keys: List[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
) -> tuple[float, ...]:
    objective_key_set = set(objective_keys)
    n_total_error = _max_percent_error(["N_total"], targets_raw, achieved_elements)
    macro_keys = [key for key in DEFAULT_PORTFOLIO_MACRO_KEYS if key in objective_key_set]
    micro_keys = [key for key in DEFAULT_PORTFOLIO_MICRO_KEYS if key in objective_key_set]
    other_keys = [
        key
        for key in objective_keys
        if key not in {"N_total", *DEFAULT_PORTFOLIO_MACRO_KEYS, *DEFAULT_PORTFOLIO_MICRO_KEYS, *N_FORM_KEYS}
    ]
    return (
        n_total_error,
        _max_percent_error(macro_keys, targets_raw, achieved_elements),
        _rms_percent_error(macro_keys, targets_raw, achieved_elements),
        _rms_percent_error(micro_keys, targets_raw, achieved_elements),
        _max_percent_error(micro_keys, targets_raw, achieved_elements),
        _rms_percent_error(other_keys, targets_raw, achieved_elements),
    )


def _singleton_supplier_pass(
    *,
    A: np.ndarray,
    x_full: np.ndarray,
    variable_mask_full: np.ndarray,
    objective_keys: List[str],
    targets_raw: Dict[str, float],
    achieved_elements: Dict[str, float],
    share_threshold: float,
    max_regress_pp: float,
    skip_keys: set[str] | None,
    recompute_achieved_fn: Callable[[np.ndarray], Dict[str, float]],
    mode: str = "overshoot",
    use_potential_share: bool = False,
    upper_bounds_full: np.ndarray | None = None,
    scale_eps_mg_per_l: float = 1.0,
) -> tuple[np.ndarray, Dict[str, float]]:
    adjusted = x_full.copy()
    skip = skip_keys or set()
    for row, key in enumerate(objective_keys):
        if key in skip:
            continue
        contrib_row = A[row, :] * adjusted
        sum_row = float(np.sum(contrib_row))
        potential_row = np.clip(A[row, :], 0.0, None)
        sum_potential = float(np.sum(potential_row))
        if sum_potential <= 0:
            continue
        if use_potential_share or sum_row <= 0:
            base_row = potential_row
            share_denominator = sum_potential
        else:
            base_row = contrib_row
            share_denominator = sum_row
        j_star = int(np.argmax(base_row))
        share = base_row[j_star] / share_denominator if share_denominator > 0 else 0.0
        if share < share_threshold:
            continue
        if not variable_mask_full[j_star]:
            continue
        if A[row, j_star] <= 0:
            continue
        target_value = float(targets_raw.get(key, 0.0))
        achieved_value = float(achieved_elements.get(key, 0.0))
        delta_mg_l = achieved_value - target_value
        if mode == "overshoot":
            if delta_mg_l <= 0:
                continue
            delta_g = delta_mg_l / A[row, j_star]
            if delta_g <= 0:
                continue
            proposed = adjusted.copy()
            proposed[j_star] = max(0.0, adjusted[j_star] - delta_g)
        elif mode == "underfill":
            if delta_mg_l >= 0:
                continue
            delta_g = (-delta_mg_l) / A[row, j_star]
            if delta_g <= 0:
                continue
            proposed = adjusted.copy()
            proposed[j_star] = adjusted[j_star] + delta_g
            if upper_bounds_full is not None:
                proposed[j_star] = min(proposed[j_star], upper_bounds_full[j_star])
        else:
            raise ValueError(f"Unknown singleton supplier mode: {mode}")
        achieved_new = recompute_achieved_fn(proposed)
        score_fn = _objective_percent_errors if mode == "overshoot" else _score_percent_errors
        old_score = score_fn(objective_keys, targets_raw, achieved_elements, scale_eps_mg_per_l=scale_eps_mg_per_l)
        new_score = score_fn(objective_keys, targets_raw, achieved_new, scale_eps_mg_per_l=scale_eps_mg_per_l)
        improves = (mode == "overshoot" and achieved_new.get(key, 0.0) <= achieved_elements.get(key, 0.0)) or (
            mode == "underfill" and achieved_new.get(key, 0.0) >= achieved_elements.get(key, 0.0)
        )
        regression_ok = all(
            new_val <= old_val + max_regress_pp for new_val, old_val in zip(new_score, old_score, strict=True)
        )
        if improves and regression_ok:
            adjusted = proposed
            achieved_elements = achieved_new
    return adjusted, achieved_elements


def _build_solution_payload(
    *,
    weights: np.ndarray,
    allowed: List[Fertilizer],
    liters: float,
    recipe: dict,
) -> tuple[list[dict[str, float | str]], dict]:
    ferts_out: list[dict[str, float | str]] = []
    for idx, fert in enumerate(allowed):
        grams = float(weights[idx])
        if grams > SOLVER_OUTPUT_DOSE_EPSILON:
            ferts_out.append({"name": fert.name, "grams": grams})
    recipe_payload = {
        "liters": liters,
        "fertilizers": ferts_out,
        "urea_as_nh4": bool(recipe.get("urea_as_nh4", False)),
    }
    return ferts_out, recipe_payload


def _resolve_water_profile(
    recipe: dict,
    water_profile_data: dict | None,
    water_profile_path: Path | None,
) -> dict:
    if water_profile_data is not None:
        return water_profile_data
    if water_profile_path is not None:
        return load_water_profile_data(water_profile_path)
    frozen = saved_recipe_water(recipe)
    if frozen is not None:
        return frozen
    water_profile_value = recipe.get("water_profile")
    if isinstance(water_profile_value, dict):
        return water_profile_value
    if not water_profile_value:
        water_profile_value = "default"
    return load_water_profile_data(resolve_water_profile_name(str(water_profile_value)))


@dataclass
class _PreparedProblem:
    recipe: dict
    fertilizers: Dict[str, Fertilizer]
    molar_masses: Dict[str, float]
    liters: float
    water_mg_l: Dict[str, WaterValue]
    water_elements_mg_l: Dict[str, float]
    ro_water_mg_l: Dict[str, WaterValue] | None
    water_blend: dict[str, Any]
    osmosis_percent: float
    targets: Dict[str, float]
    objective_keys: List[str]
    ignored_elements: List[str]
    target_priorities: Dict[str, Dict[str, int]]
    allowed: List[Fertilizer]
    fixed_weights: np.ndarray
    variable_mask: np.ndarray
    upper_bounds: np.ndarray
    matrix: np.ndarray
    remaining_targets: np.ndarray
    solver_config: dict[str, Any]
    dose_constraints: _DoseConstraints | None = None


@dataclass(frozen=True)
class _DoseConstraints:
    matrix: np.ndarray
    rhs: np.ndarray
    scales: np.ndarray
    seed: np.ndarray | None

    def accepts(self, doses: np.ndarray) -> bool:
        return bool(np.all(self.matrix @ doses <= self.rhs + 1e-8 * self.scales))


def _declared_dose_constraints(problem: _PreparedProblem) -> _DoseConstraints | None:
    from scipy.optimize import linprog

    scope = normalize_nutrient_bounds(problem.recipe.get("nutrient_bounds_mg_per_l"))
    if not scope:
        return None
    # An explicit zero target retains its existing absolute tolerance.
    for key, target in problem.targets.items():
        if target == 0:
            limits = scope.setdefault(key, {})
            limits["maximum"] = min(limits.get("maximum", 1e-7), 1e-7)
    keys = list(scope)
    full = _build_matrix(
        problem.allowed,
        problem.molar_masses,
        keys,
        problem.liters,
        urea_as_nh4=bool(problem.recipe.get("urea_as_nh4", False)),
    )
    base = full @ problem.fixed_weights + np.array([problem.water_elements_mg_l.get(key, 0.0) for key in keys])
    variable = full[:, problem.variable_mask]
    rows, rhs, scales = [], [], []
    for i, key in enumerate(keys):
        for side, sign in (("maximum", 1.0), ("minimum", -1.0)):
            if side in scope[key]:
                limit = scope[key][side]
                rows.append(sign * variable[i])
                rhs.append(sign * (limit - base[i]))
                scales.append(max(1.0, limit))
    matrix, rhs, scales = np.asarray(rows), np.asarray(rhs), np.asarray(scales)
    caps = problem.upper_bounds[problem.variable_mask]
    if not len(caps):
        seed = np.zeros(0) if np.all(rhs >= -1e-8 * scales) else None
    else:
        fit = linprog(
            np.zeros(len(caps)),
            A_ub=matrix / scales[:, None],
            b_ub=rhs / scales,
            bounds=[(0.0, None if np.isinf(cap) else float(cap)) for cap in caps],
            method="highs",
            options={"primal_feasibility_tolerance": 1e-9, "dual_feasibility_tolerance": 1e-9},
        )
        if not fit.success and fit.status != 2:
            raise ValueError(f"Nutrient constraint feasibility could not be determined: {fit.message}")
        seed = np.clip(fit.x, 0.0, caps) if fit.success else None
    result = _DoseConstraints(matrix, rhs, scales, seed)
    if seed is not None and not result.accepts(seed):
        raise ValueError("Nutrient constraint feasibility certificate failed independent review")
    return result


def _constrained_nnls(A, b, caps, *, constraints: _DoseConstraints, tol=1e-10):
    """Minimize the existing weighted squared error over the declared polytope."""
    from scipy.optimize import Bounds, LinearConstraint, minimize

    initial = _bounded_nnls(A, b, caps, tol=tol)
    if constraints.accepts(initial):
        return initial
    seed = constraints.seed
    if seed is None:
        raise ValueError("Declared nutrient constraints are infeasible")
    scale = np.maximum(1.0, np.maximum(initial, seed))
    design = A * scale
    normalizer = max(1.0, float(np.linalg.norm(b)), float(np.linalg.norm(A @ seed)))
    design, target = design / normalizer, b / normalizer
    # Positive column scaling improves conditioning; the physical dose and bounds are unchanged.
    matrix = constraints.matrix * scale / constraints.scales[:, None]
    rhs = constraints.rhs / constraints.scales

    def objective(x):
        residual = design @ x - target
        return float(0.5 * (residual @ residual))

    def gradient(x):
        return design.T @ (design @ x - target)

    fit = minimize(
        objective,
        seed / scale,
        jac=gradient,
        method="SLSQP",
        bounds=Bounds(np.zeros(len(caps)), caps / scale),
        constraints=[LinearConstraint(matrix, -np.inf, rhs)],
        options={"ftol": 1e-13, "maxiter": 2000},
    )
    doses = np.clip(fit.x * scale, 0.0, caps)
    if not fit.success or not np.all(np.isfinite(doses)) or not constraints.accepts(doses):
        raise ValueError(f"Constrained least squares could not be verified: {fit.message}")
    return doses


def _minimum_violation_result(problem: _PreparedProblem, constraints: _DoseConstraints) -> SolveResult:
    """Diagnostic-only fallback: minimize normalized bound violations, then target error.

    Physical dose/stock bounds and fixed doses are never relaxed. Original nutrient
    limits and targets remain unchanged for the independent final audit.
    """
    from scipy.optimize import linprog

    caps = problem.upper_bounds[problem.variable_mask]
    n, m = len(caps), len(constraints.rhs)
    weights = problem.fixed_weights.copy()
    if n:
        hard = constraints.matrix / constraints.scales[:, None]
        budget = constraints.rhs / constraints.scales
        bounds = [(0.0, None if np.isinf(cap) else float(cap)) for cap in caps]
        first = linprog(
            np.r_[np.zeros(n), np.ones(m)],
            A_ub=np.c_[hard, -np.eye(m)],
            b_ub=budget,
            bounds=bounds + [(0.0, None)] * m,
            method="highs",
        )
        if not first.success:
            raise ValueError(f"Minimum nutrient violation could not be determined: {first.message}")
        keys = problem.objective_keys
        scales = np.array([max(abs(problem.targets[key]), problem.solver_config["scale_eps_mg_per_l"]) for key in keys])
        design = problem.matrix[:, problem.variable_mask] / scales[:, None]
        target = (problem.remaining_targets - problem.matrix @ problem.fixed_weights) / scales
        k = len(keys)
        rows = np.vstack(
            [
                np.c_[hard, -np.eye(m), np.zeros((m, k))],
                np.r_[np.zeros(n), np.ones(m), np.zeros(k)][None, :],
                np.c_[design, np.zeros((k, m)), -np.eye(k)],
                np.c_[-design, np.zeros((k, m)), -np.eye(k)],
            ]
        )
        second = linprog(
            np.r_[np.zeros(n + m), np.ones(k)],
            A_ub=rows,
            b_ub=np.r_[budget, first.fun, target, -target],
            bounds=bounds + [(0.0, None)] * (m + k),
            method="highs",
        )
        if not second.success:
            raise ValueError(f"Diagnostic nutrient fit could not be verified: {second.message}")
        doses = np.clip(second.x[:n], 0.0, caps)
        violation = np.maximum(hard @ doses - budget, 0.0).sum()
        if not np.all(np.isfinite(doses)) or violation > first.fun + 1e-7:
            raise ValueError("Minimum-violation dose failed independent review")
        weights[problem.variable_mask] += doses
    result = _build_solve_result(
        problem, _VariantRunner(problem)._build_solution_for_weights(weights), verify_economics=False
    )
    diagnostics = result.nutrient_diagnostics
    diagnostics["feasibility"]["application_status"] = "draft_only"
    diagnostics["constraint_fit"] = {
        "status": "constraints_infeasible",
        "objective": "minimum_normalized_bound_violation_then_relative_target_error",
        "normalized_violation": float(
            np.maximum(
                (constraints.matrix @ weights[problem.variable_mask] - constraints.rhs) / constraints.scales, 0.0
            ).sum()
        ),
    }
    if problem.solver_config["solver_model"] == "relative_minimax":
        diagnostics["relative_minimax"] = {"status": "constraints_infeasible", "stages": []}
    elif problem.solver_config["balanced_nutrients"]:
        screening = _screen_fertilizer_selection(problem)
        diagnostics["balanced_nutrients"] = {
            "status": "constraints_infeasible",
            "ammonium_source_options": screening["ammonium_source_options"],
            "fertilizer_screen": screening,
        }
    prices = problem.recipe.get("fertilizer_prices_per_kg")
    if prices is not None:
        diagnostics["economics"] = _price_result(
            result.fertilizers, _costs_per_dose_unit(problem, prices), problem.liters, "not_optimized_in_this_mode"
        )
    return result


_Variant = tuple[bool, bool, bool]
_VariantResult = tuple[list[dict[str, float | str]], dict[str, float]]


class _VariantRunner:
    def __init__(self, problem: _PreparedProblem) -> None:
        self.problem = problem
        self._solved_variants: dict[_Variant, _VariantResult] = {}

    def _build_solution_for_weights(self, weights: np.ndarray) -> _VariantResult:
        problem = self.problem
        fertilizers_out, recipe_payload = _build_solution_payload(
            weights=weights,
            allowed=problem.allowed,
            liters=problem.liters,
            recipe=problem.recipe,
        )
        achieved_solution = compute_solution(
            recipe_payload,
            problem.fertilizers,
            problem.molar_masses,
            problem.water_mg_l,
            osmosis_percent=problem.osmosis_percent,
            ro_water_mg_l=problem.ro_water_mg_l,
        )
        return fertilizers_out, achieved_solution.elements_mg_l

    def _achieved_for_weights(self, weights: np.ndarray) -> Dict[str, float]:
        return self._build_solution_for_weights(weights)[1]

    def _apply_singleton_pass(
        self,
        weights: np.ndarray,
        achieved_elements: Dict[str, float],
        *,
        mode: str,
        share_threshold: float,
        use_potential_share: bool,
    ) -> tuple[np.ndarray, Dict[str, float], bool]:
        problem = self.problem
        skip_keys = {"N_total"} if problem.solver_config["n_total_governor_enabled"] else None
        updated_weights, updated_elements = _singleton_supplier_pass(
            A=problem.matrix,
            x_full=weights,
            variable_mask_full=problem.variable_mask,
            objective_keys=problem.objective_keys,
            targets_raw=problem.targets,
            achieved_elements=achieved_elements,
            share_threshold=share_threshold,
            max_regress_pp=problem.solver_config["singleton_max_regress_pp"],
            skip_keys=skip_keys,
            recompute_achieved_fn=self._achieved_for_weights,
            mode=mode,
            use_potential_share=use_potential_share,
            upper_bounds_full=problem.upper_bounds,
            scale_eps_mg_per_l=problem.solver_config["scale_eps_mg_per_l"],
        )
        if problem.dose_constraints is not None and not problem.dose_constraints.accepts(
            updated_weights[problem.variable_mask]
        ):
            return weights, achieved_elements, False
        changed = bool(np.any(np.abs(updated_weights - weights) > 1e-12))
        return updated_weights, updated_elements, changed

    def _solve_once(self, variant: _Variant) -> _VariantResult:
        cached = self._solved_variants.get(variant)
        if cached is not None:
            return cached

        use_relative_weighting, supplier_enabled, underfill_enabled = variant
        problem = self.problem
        config = problem.solver_config

        def fit_doses(A, b, upper_bounds, *, tol=1e-10):
            if problem.dose_constraints is None:
                return _bounded_nnls(A, b, upper_bounds, tol=tol)
            return _constrained_nnls(A, b, upper_bounds, constraints=problem.dose_constraints, tol=tol)

        solved_weights = _solve_weights(
            problem.matrix,
            problem.remaining_targets,
            problem.fixed_weights,
            problem.variable_mask,
            relative_weighting=use_relative_weighting,
            objective_keys=problem.objective_keys,
            targets_raw=problem.targets,
            n_form_priority_weights=config["n_form_priority_weights"],
            n_total_governor_enabled=config["n_total_governor_enabled"],
            n_total_governor_weight=config["n_total_governor_weight"],
            overshoot_penalty=config["overshoot_penalty"],
            irls_max_outer_iter=config["irls_max_outer_iter"],
            scale_eps_mg_per_l=config["scale_eps_mg_per_l"],
            upper_bounds=problem.upper_bounds,
            dose_fit=fit_doses,
        )
        weights = problem.fixed_weights.copy()
        weights[problem.variable_mask] += solved_weights
        achieved_elements = self._achieved_for_weights(weights)

        if supplier_enabled:
            weights, achieved_elements, _ = self._apply_singleton_pass(
                weights,
                achieved_elements,
                mode="overshoot",
                share_threshold=config["singleton_share_threshold"],
                use_potential_share=False,
            )

        if underfill_enabled:
            for _ in range(config["singleton_underfill_max_iter"]):
                weights, achieved_elements, changed = self._apply_singleton_pass(
                    weights,
                    achieved_elements,
                    mode="underfill",
                    share_threshold=config["singleton_underfill_share_threshold"],
                    use_potential_share=True,
                )
                if not changed:
                    break

        fertilizers_out, _ = _build_solution_payload(
            weights=weights,
            allowed=problem.allowed,
            liters=problem.liters,
            recipe=problem.recipe,
        )
        result = fertilizers_out, achieved_elements
        self._solved_variants[variant] = result
        return result

    def solve(self, variant: _Variant) -> _VariantResult:
        result = self._solve_once(variant)
        use_relative_weighting, supplier_enabled, underfill_enabled = variant
        config = self.problem.solver_config
        if use_relative_weighting and not (config["n_total_governor_enabled"] or config["n_form_priority_weights"]):
            unweighted = self._solve_once((False, supplier_enabled, underfill_enabled))
            weighted_score = _score_percent_errors(
                self.problem.objective_keys,
                self.problem.targets,
                result[1],
                scale_eps_mg_per_l=config["scale_eps_mg_per_l"],
            )
            unweighted_score = _score_percent_errors(
                self.problem.objective_keys,
                self.problem.targets,
                unweighted[1],
                scale_eps_mg_per_l=config["scale_eps_mg_per_l"],
            )
            if unweighted_score < weighted_score:
                return unweighted
        return result


def _fertilizer_stock_kg(values, fertilizers) -> dict[str, float]:
    if values is None:
        return {}
    if not isinstance(values, dict) or set(values) - fertilizers.keys():
        raise ValueError("Fertilizer stock must map known products to kilograms")
    return {name: non_negative_float(kg, f"stock kilograms for {name}") for name, kg in values.items()}


def _stock_dose_cap(fertilizer: Fertilizer, stock: dict[str, float]) -> float:
    return stock.get(fertilizer.name, float("inf")) * 1000 / float(fertilizer.weight_factor or 1.0)


def _prepare_solve_problem(
    recipe: dict,
    *,
    ferts: Dict[str, Fertilizer] | None,
    mm: Dict[str, float] | None,
    water_profile_data: dict | None,
    water_profile_path: Path | None,
) -> _PreparedProblem:
    fertilizers = load_fertilizers() if ferts is None else ferts
    molar_masses = load_molar_masses() if mm is None else mm

    liters_value = recipe.get("liters", 10.0)
    liters = positive_float(10.0 if liters_value is None else liters_value, "liters")
    water_profile = _resolve_water_profile(recipe, water_profile_data, water_profile_path)
    frozen = saved_recipe_water(recipe) if water_profile_data is None and water_profile_path is None else None
    osmosis_value = None if frozen is not None else recipe.get("osmosis_percent")
    if osmosis_value is None:
        osmosis_value = water_profile.get("osmosis_percent", 0.0)
    osmosis_percent = percentage_float(osmosis_value, "osmosis_percent")
    water_mg_l = validate_water_values(water_profile.get("mg_per_l") or {})
    ro_water_mg_l = water_profile.get("ro_mg_per_l")
    if ro_water_mg_l is not None:
        ro_water_mg_l = validate_water_values(ro_water_mg_l)

    targets = _normalize_targets(recipe.get("targets") or recipe.get("targets_mg_per_l") or {})
    requested_config = recipe.get("solver_config")
    solver_config = resolve_solver_config(requested_config)
    objective_config = requested_config or {}
    uses_mass_objective = solver_config["solver_model"] in {"mass_nnls", "hierarchical"}
    # FlahaX fits each declared nitrogen form independently. An explicit
    # selection must reach every solver; preserve defaults for old recipes.
    nitrogen_mode = solver_config["nitrogen_objective_mode"]
    sulfur_enabled = solver_config["s_objective_enabled"]
    if uses_mass_objective:
        if "nitrogen_objective_mode" not in objective_config and targets.get("N_total", 0.0) == 0.0:
            nitrogen_mode = "as_targets"
        if "s_objective_enabled" not in objective_config:
            sulfur_enabled = True
    if solver_config["balanced_nutrients"]:
        nitrogen_mode = "n_forms_only" if any(targets.get(key, 0) > 0 for key in N_FORM_KEYS) else "n_total_only"
        sulfur_enabled = True
    if solver_config["solver_model"] == "relative_minimax":
        nitrogen_mode = objective_config.get("nitrogen_objective_mode", "as_targets")
        sulfur_enabled = objective_config.get("s_objective_enabled", True)
    objective_keys = _objective_keys(
        targets,
        nitrogen_objective_mode=nitrogen_mode,
        s_objective_enabled=sulfur_enabled,
        include_zero_n_forms=solver_config["solver_model"] == "relative_minimax",
    )
    configured_ignored_elements = list(solver_config["ignored_elements"])
    ignored_element_set = set(configured_ignored_elements)
    target_priorities: dict[str, dict[str, int]] = {}
    if solver_config["solver_model"] in {"hierarchical", "relative_minimax"}:
        configured_priorities = solver_config["target_priorities"]
        active_objective_keys: list[str] = []
        ignored_elements: list[str] = []
        for key in objective_keys:
            configured = configured_priorities.get(key, {})
            under = int(configured.get("under", DEFAULT_TARGET_PRIORITY))
            over = int(configured.get("over", DEFAULT_TARGET_PRIORITY))
            if key in ignored_element_set:
                under = 0
                over = 0
            target_priorities[key] = {"under": under, "over": over}
            if under > 0 or over > 0:
                active_objective_keys.append(key)
            else:
                ignored_elements.append(key)
        objective_keys = active_objective_keys
    else:
        ignored_elements = configured_ignored_elements
        objective_keys = [key for key in objective_keys if key not in ignored_element_set]
    if not objective_keys:
        raise ValueError(
            "No solvable targets defined (all active targets are ignored, report-only, or disabled for this model)."
        )

    allowed_names = unique_strings(
        recipe.get("fertilizers_allowed", []),
        "fertilizers_allowed",
    )
    if not allowed_names:
        raise ValueError("fertilizers_allowed must list at least one fertilizer")
    allowed: list[Fertilizer] = []
    for name in allowed_names:
        if name not in fertilizers:
            raise KeyError(f"Unknown fertilizer in fertilizers_allowed: '{name}'")
        allowed.append(fertilizers[name])

    fixed_grams: dict[str, float] = {}
    for raw_name, value in (recipe.get("fixed_grams") or {}).items():
        name = str(raw_name)
        try:
            fixed_grams[name] = non_negative_float(value, "fixed_grams")
        except ValueError as exc:
            raise ValueError(f"{exc}: {name}") from exc
    adjusters = recipe.get("ph_adjuster_names", [])
    if not isinstance(adjusters, list) or not all(isinstance(name, str) for name in adjusters):
        raise ValueError("ph_adjuster_names must be a list of product names")
    if set(unique_strings(adjusters, "ph_adjuster_names")) - fixed_grams.keys():
        raise ValueError("ph_adjuster_names must be fixed doses in the solver")
    unknown_fixed = sorted(set(fixed_grams) - {fert.name for fert in allowed})
    if unknown_fixed:
        raise ValueError(f"fixed_grams not in fertilizers_allowed: {unknown_fixed}")

    fixed_weights = np.array(
        [fixed_grams.get(fert.name, 0.0) for fert in allowed],
        dtype=float,
    )
    stock = _fertilizer_stock_kg(recipe.get("fertilizer_stock_kg"), fertilizers)
    stock_caps = np.array([_stock_dose_cap(fert, stock) for fert in allowed], dtype=float)
    for fert, fixed, stock_cap in zip(allowed, fixed_weights, stock_caps, strict=True):
        if fixed > stock_cap:
            raise ValueError(f"Fixed dose exceeds declared stock for {fert.name}")
    upper_bounds = np.minimum(
        stock_caps,
        np.array(
            [
                np.inf
                if fert.name in fixed_grams or fert.solver_max_dose_per_l is None
                else non_negative_float(fert.solver_max_dose_per_l, f"solver_max_dose_per_l for {fert.name}") * liters
                for fert in allowed
            ],
            dtype=float,
        ),
    )
    variable_mask = np.array(
        [fert.name not in fixed_grams and cap > 0 for fert, cap in zip(allowed, upper_bounds, strict=True)],
        dtype=bool,
    )

    water_only_recipe = {
        "liters": liters,
        "fertilizers": [],
        "urea_as_nh4": bool(recipe.get("urea_as_nh4", False)),
    }
    water_only = compute_solution(
        water_only_recipe,
        fertilizers,
        molar_masses,
        water_mg_l,
        osmosis_percent=osmosis_percent,
        ro_water_mg_l=ro_water_mg_l,
    )
    remaining_targets = np.array(
        [targets.get(key, 0.0) - water_only.elements_mg_l.get(key, 0.0) for key in objective_keys],
        dtype=float,
    )
    matrix = _build_matrix(
        allowed, molar_masses, objective_keys, liters, urea_as_nh4=bool(recipe.get("urea_as_nh4", False))
    )

    return _PreparedProblem(
        recipe=recipe,
        fertilizers=fertilizers,
        molar_masses=molar_masses,
        liters=liters,
        water_mg_l=water_mg_l,
        water_elements_mg_l=water_only.elements_mg_l,
        ro_water_mg_l=ro_water_mg_l,
        water_blend=water_only.water_blend_report(),
        osmosis_percent=osmosis_percent,
        targets=targets,
        objective_keys=objective_keys,
        ignored_elements=ignored_elements,
        target_priorities=target_priorities,
        allowed=allowed,
        fixed_weights=fixed_weights,
        variable_mask=variable_mask,
        upper_bounds=upper_bounds,
        matrix=matrix,
        remaining_targets=remaining_targets,
        solver_config=solver_config,
    )


def _select_solver_variant(problem: _PreparedProblem, runner: _VariantRunner) -> _VariantResult:
    config = problem.solver_config
    current_variant = (
        config["relative_weighting"],
        config["singleton_supplier_enabled"],
        config["singleton_underfill_enabled"],
    )
    best_result = runner.solve(current_variant)
    if config["nitrogen_objective_mode"] != "n_total_only" or not _uses_default_solver_portfolio(config):
        return best_result

    variants = (
        current_variant,
        (True, False, current_variant[2]),
        (False, current_variant[1], current_variant[2]),
        (False, False, current_variant[2]),
    )
    best_score = _default_portfolio_score(
        problem.objective_keys,
        problem.targets,
        best_result[1],
    )
    for candidate in dict.fromkeys(variants):
        if candidate == current_variant:
            continue
        candidate_result = runner.solve(candidate)
        candidate_score = _default_portfolio_score(
            problem.objective_keys,
            problem.targets,
            candidate_result[1],
        )
        if candidate_score < best_score:
            best_result = candidate_result
            best_score = candidate_score
    return best_result


def _nutrient_ratios(rows: dict) -> dict:
    def ratio(numerator, denominator):
        if numerator is None or denominator is None or denominator <= 0:
            return None
        result = numerator / denominator
        return result if np.isfinite(result) else None

    pairs = {
        "nitrate_ammonium": ("N_NO3", "N_NH4"),
        "potassium_calcium": ("K", "Ca"),
        "calcium_magnesium": ("Ca", "Mg"),
        "nitrogen_potassium": ("N_total", "K"),
        "potassium_magnesium": ("K", "Mg"),
        "nitrogen_sulfur": ("N_total", "S"),
        "nitrogen_phosphorus": ("N_total", "P"),
    }
    return {
        name: {
            "target": ratio(rows[left]["target_mg_per_l"], rows[right]["target_mg_per_l"]),
            "final": ratio(rows[left]["final_mg_per_l"], rows[right]["final_mg_per_l"]),
        }
        for name, (left, right) in pairs.items()
    }


def _costs_per_dose_unit(problem: _PreparedProblem, prices) -> dict[str, float]:
    if not isinstance(prices, dict) or set(prices) != {fert.name for fert in problem.allowed}:
        raise ValueError("A price per kg is required for every allowed fertilizer")
    return {
        fert.name: non_negative_float(prices[fert.name], f"price per kg for {fert.name}")
        * float(fert.weight_factor or 1.0)
        / 1000
        for fert in problem.allowed
    }


def _price_result(doses, costs: dict[str, float], liters: float, status: str) -> dict:
    total = sum(float(item["grams"]) * costs[item["name"]] for item in doses)
    return {"status": status, "total_cost": total, "cost_per_m3": total * 1000 / liters}


def _build_solve_result(
    problem: _PreparedProblem,
    variant_result: _VariantResult,
    *,
    priority_stages: List[Dict[str, int | float]] | None = None,
    verify_economics: bool = True,
) -> SolveResult:
    fertilizers_out, achieved_elements = variant_result
    errors_mg_l: dict[str, float] = {}
    errors_percent: dict[str, float] = {}
    for key in problem.objective_keys:
        target = problem.targets.get(key, 0.0)
        achieved = achieved_elements.get(key, 0.0)
        errors_mg_l[key] = achieved - target
        errors_percent[key] = _signed_percent_error(target, achieved)

    independent = compute_solution(
        {
            "liters": problem.liters,
            "fertilizers": fertilizers_out,
            "ph_adjuster_names": problem.recipe.get("ph_adjuster_names", []),
            "inventory_uncertainty": problem.recipe.get("inventory_uncertainty"),
            "urea_as_nh4": bool(problem.recipe.get("urea_as_nh4", False)),
        },
        problem.fertilizers,
        problem.molar_masses,
        problem.water_mg_l,
        osmosis_percent=problem.osmosis_percent,
        ro_water_mg_l=problem.ro_water_mg_l,
    )
    diagnostics = build_nutrient_diagnostics(
        problem.targets,
        problem.water_mg_l,
        problem.water_elements_mg_l,
        achieved_elements,
        problem.osmosis_percent,
        fertilizer_elements=independent.fertilizer_elements_mg_l,
        ro_water_input=problem.ro_water_mg_l,
    )
    diagnostics["water_blend"] = problem.water_blend
    diagnostics["fertilizer_contributions_mg_per_l"] = independent.fertilizer_contributions()
    diagnostics["contribution_balance"] = independent.contribution_balance(achieved_elements)
    if independent.inventory_uncertainty is not None:
        diagnostics["inventory_uncertainty"] = independent.inventory_uncertainty
    diagnostics["material_quality"] = audit_materials(independent.used_materials, problem.molar_masses)
    rows = diagnostics["elements"]
    diagnostics["nutrient_ratios"] = _nutrient_ratios(rows)
    nutrient_bounds = normalize_nutrient_bounds(problem.recipe.get("nutrient_bounds_mg_per_l"))
    report_keys = [key for key, row in rows.items() if row["target_mg_per_l"] is not None or key in nutrient_bounds]
    report_matrix = _build_matrix(
        problem.allowed,
        problem.molar_masses,
        report_keys,
        problem.liters,
        urea_as_nh4=bool(problem.recipe.get("urea_as_nh4", False)),
    )
    prices = problem.recipe.get("fertilizer_prices_per_kg") if verify_economics else None
    cost_vector = None
    costs_per_dose_unit: dict[str, float] = {}
    economic_weights: list[float] = []
    if prices is not None:
        costs_per_dose_unit = _costs_per_dose_unit(problem, prices)
        cost_vector = np.array([costs_per_dose_unit[fert.name] for fert in problem.allowed])
    diagnostics["feasibility"] = assess_target_feasibility(
        rows,
        report_matrix,
        problem.fixed_weights,
        problem.variable_mask,
        problem.upper_bounds,
        nutrient_bounds,
        dose_costs=cost_vector,
        economic_weights=economic_weights,
    )
    if prices is not None:
        baseline_cost = sum(float(item["grams"]) * costs_per_dose_unit[item["name"]] for item in fertilizers_out)
        economics = {
            "status": "no_verified_improvement",
            "total_cost": baseline_cost,
            "cost_per_m3": baseline_cost * 1000 / problem.liters,
        }
        if economic_weights and diagnostics["feasibility"]["status"] == "feasible":
            candidate = _build_solve_result(
                problem,
                _VariantRunner(problem)._build_solution_for_weights(np.asarray(economic_weights)),
                verify_economics=False,
            )
            cost = sum(float(item["grams"]) * costs_per_dose_unit[item["name"]] for item in candidate.fertilizers)
            if candidate.nutrient_diagnostics["feasibility"]["application_status"] == "verified_targets" and (
                diagnostics["feasibility"]["application_status"] != "verified_targets" or cost <= baseline_cost + 1e-12
            ):
                candidate.nutrient_diagnostics["economics"] = {
                    "status": "cost_optimized",
                    "total_cost": cost,
                    "cost_per_m3": cost * 1000 / problem.liters,
                    "baseline_cost": baseline_cost,
                }
                return candidate
        diagnostics["economics"] = economics
    if problem.recipe.get("solution_chemistry") is not None:
        final = compute_solution(
            {
                "liters": problem.liters,
                "fertilizers": fertilizers_out,
                "urea_as_nh4": bool(problem.recipe.get("urea_as_nh4", False)),
                "solution_chemistry": problem.recipe["solution_chemistry"],
            },
            problem.fertilizers,
            problem.molar_masses,
            problem.water_mg_l,
            osmosis_percent=problem.osmosis_percent,
            ro_water_mg_l=problem.ro_water_mg_l,
        )
        diagnostics["solution_chemistry"] = final.solution_chemistry
    return SolveResult(
        liters=problem.liters,
        solver_model=str(problem.solver_config["solver_model"]),
        fertilizers=fertilizers_out,
        objective_elements=problem.objective_keys,
        ignored_elements=problem.ignored_elements,
        target_priorities=problem.target_priorities,
        priority_stages=priority_stages or [],
        targets_mg_l=problem.targets,
        achieved_elements_mg_l=achieved_elements,
        errors_mg_l=errors_mg_l,
        errors_percent=errors_percent,
        nutrient_diagnostics=diagnostics,
    )


def _validate_solve_result(result: SolveResult) -> SolveResult:
    values = (
        *(float(item["grams"]) for item in result.fertilizers),
        *result.achieved_elements_mg_l.values(),
        *result.errors_mg_l.values(),
    )
    model_label = {
        "mass_nnls": "Mass NNLS",
        "hierarchical": "Hierarchical solver",
        "nnls_tuning": "NNLS + tuning solver",
    }.get(result.solver_model, f"Solver model {result.solver_model!r}")
    if not all(np.isfinite(value) for value in values):
        raise ValueError(f"{model_label} produced a non-finite result")
    if any(float(item["grams"]) < 0.0 for item in result.fertilizers):
        raise ValueError(f"{model_label} produced a negative fertilizer dose")
    return result


def _solve_mass_nnls(problem: _PreparedProblem) -> SolveResult:
    """Minimize the unweighted squared elemental error in canonical mg/L."""
    return _build_solve_result(problem, _VariantRunner(problem).solve((False, False, False)))


def _solve_relative_minimax(problem: _PreparedProblem) -> SolveResult:
    """Reuse the staged HiGHS LP; optimize preventable relative deviations."""
    keys = problem.objective_keys
    variable = problem.matrix[:, problem.variable_mask]
    targets = np.asarray([problem.targets[key] for key in keys], dtype=float)
    water = np.asarray([problem.water_elements_mg_l.get(key, 0.0) for key in keys], dtype=float)
    base = water + problem.matrix @ problem.fixed_weights
    # Remove only the mathematically unavoidable error from the optimization.
    # The original targets remain unchanged in the result and diagnostics.
    effective = np.maximum(targets, base)
    scales = np.where(targets > 0, targets, problem.solver_config["scale_eps_mg_per_l"])
    net = (effective - base) / scales
    scope = normalize_nutrient_bounds(problem.recipe.get("nutrient_bounds_mg_per_l"))
    hard_rows = []
    hard_rhs = []
    if scope:
        scope_keys = list(scope)
        matrix = _build_matrix(
            problem.allowed,
            problem.molar_masses,
            scope_keys,
            problem.liters,
            urea_as_nh4=bool(problem.recipe.get("urea_as_nh4", False)),
        )
        scope_base = matrix @ problem.fixed_weights + np.asarray(
            [problem.water_elements_mg_l.get(key, 0.0) for key in scope_keys]
        )
        for i, key in enumerate(scope_keys):
            limits = scope[key]
            row = matrix[i, problem.variable_mask]
            if "maximum" in limits:
                hard_rows.append(row)
                hard_rhs.append(limits["maximum"] - scope_base[i])
            if "minimum" in limits:
                hard_rows.append(-row)
                hard_rhs.append(scope_base[i] - limits["minimum"])
    cols = variable.shape[1]
    weights = problem.fixed_weights.copy()
    stages = []
    status = "optimized"
    prices = problem.recipe.get("fertilizer_prices_per_kg")
    costs = _costs_per_dose_unit(problem, prices) if prices is not None else None
    dose_costs = (
        np.asarray([costs[fert.name] for fert, use in zip(problem.allowed, problem.variable_mask, strict=True) if use])
        if costs is not None
        else None
    )
    try:
        fit = solve_hierarchical_priorities(
            variable / scales[:, None],
            net,
            problem.upper_bounds[problem.variable_mask],
            [(problem.target_priorities[key]["under"], problem.target_priorities[key]["over"]) for key in keys],
            np.asarray(
                [
                    float(fertilizer.weight_factor or 1.0)
                    for fertilizer, use in zip(problem.allowed, problem.variable_mask, strict=True)
                    if use
                ],
                dtype=float,
            ),
            hard_matrix=problem.dose_constraints.matrix
            if problem.dose_constraints is not None
            else np.asarray(hard_rows, dtype=float).reshape((len(hard_rows), cols)),
            hard_targets=problem.dose_constraints.rhs
            if problem.dose_constraints is not None
            else np.asarray(hard_rhs, dtype=float),
            dose_costs=dose_costs,
        )
        weights[problem.variable_mask] += fit.doses
        stages = [
            {
                "priority": stage.priority,
                "max_scaled_error": stage.max_error_mg_per_l,
                "total_scaled_error": stage.total_error_mg_per_l,
            }
            for stage in fit.stages
        ]
    except InfeasiblePriorityProblem:
        status = "constraints_infeasible"
    result = _build_solve_result(
        problem, _VariantRunner(problem)._build_solution_for_weights(weights), verify_economics=False
    )
    diagnostics = result.nutrient_diagnostics
    rows = diagnostics["elements"]
    if status != "optimized" or any(
        rows[key]["final_known_contribution_mg_per_l"] > limits.get("maximum", float("inf")) + 1e-7
        or (
            "minimum" in limits
            and (rows[key]["final_mg_per_l"] is None or rows[key]["final_mg_per_l"] < limits["minimum"] - 1e-7)
        )
        for key, limits in scope.items()
    ):
        diagnostics["feasibility"]["application_status"] = "draft_only"
        if status == "optimized":
            status = "candidate_unverified"
    diagnostics["relative_minimax"] = {
        "status": status,
        "objective": "lexicographic_max_then_sum_scaled_preventable_error",
        "stages": stages,
        "unavoidable_water_excess_mg_per_l": {
            key: float(water[i] - targets[i]) for i, key in enumerate(keys) if water[i] > targets[i]
        },
        "unavoidable_fixed_and_water_excess_mg_per_l": {
            key: float(base[i] - targets[i]) for i, key in enumerate(keys) if base[i] > targets[i]
        },
        "additional_above_baseline_mg_per_l": {
            key: max(0.0, result.achieved_elements_mg_l.get(key, 0.0) - float(base[i]))
            for i, key in enumerate(keys)
            if base[i] > targets[i]
        },
        "zero_target_scale_mg_per_l": problem.solver_config["scale_eps_mg_per_l"],
    }
    if costs is not None:
        if status != "optimized":
            economic_status = "no_verified_improvement"
        elif not np.any(problem.variable_mask & (problem.upper_bounds > 0)):
            economic_status = "no_variable_doses"
        else:
            economic_status = "cost_optimized"
        diagnostics["relative_minimax"]["economics_status"] = economic_status
        diagnostics["economics"] = _price_result(result.fertilizers, costs, problem.liters, economic_status)
    return result


def _solve_hierarchical(problem: _PreparedProblem) -> SolveResult:
    variable_matrix = problem.matrix[:, problem.variable_mask]
    variable_upper_bounds = problem.upper_bounds[problem.variable_mask]
    remaining_targets = problem.remaining_targets - problem.matrix @ problem.fixed_weights
    variable_fertilizers = [
        fertilizer for fertilizer, variable in zip(problem.allowed, problem.variable_mask, strict=True) if variable
    ]
    priority_result = solve_hierarchical_priorities(
        variable_matrix,
        remaining_targets,
        variable_upper_bounds,
        [
            (
                problem.target_priorities[key]["under"],
                problem.target_priorities[key]["over"],
            )
            for key in problem.objective_keys
        ],
        np.asarray([float(fertilizer.weight_factor or 1.0) for fertilizer in variable_fertilizers], dtype=float),
        hard_matrix=problem.dose_constraints.matrix if problem.dose_constraints is not None else None,
        hard_targets=problem.dose_constraints.rhs if problem.dose_constraints is not None else None,
    )
    weights = problem.fixed_weights.copy()
    weights[problem.variable_mask] += priority_result.doses
    variant_result = _VariantRunner(problem)._build_solution_for_weights(weights)
    return _build_solve_result(
        problem,
        variant_result,
        priority_stages=[
            {
                "priority": stage.priority,
                "max_error_mg_per_l": stage.max_error_mg_per_l,
                "total_error_mg_per_l": stage.total_error_mg_per_l,
            }
            for stage in priority_result.stages
        ],
    )


def _screen_fertilizer_selection(problem: _PreparedProblem) -> dict:
    """Show unused bank entries that can contribute NH4 without carrying Ca.

    Screen against water and fixed additions only so a competing, adjustable
    fertilizer (for example MKP) can be reallocated on the next solve.
    """
    target = problem.targets.get("N_NH4", 0.0)
    if target <= 0:
        return {"status": "no_ammonium_target", "ammonium_source_options": []}
    allowed = {fert.name for fert in problem.allowed}
    limits = normalize_nutrient_bounds(problem.recipe.get("nutrient_bounds_mg_per_l"))
    fixed_keys = list(dict.fromkeys([*problem.targets, *limits]))
    fixed_matrix = _build_matrix(
        problem.allowed,
        problem.molar_masses,
        fixed_keys,
        problem.liters,
        urea_as_nh4=bool(problem.recipe.get("urea_as_nh4", False)),
    )
    fixed = dict(zip(fixed_keys, fixed_matrix @ problem.fixed_weights, strict=True))
    # Each product is screened independently. Adding these individual bounds
    # can overestimate joint supply, so only a shortfall is conclusive under
    # the stated ceilings and the quantified water inventory.
    bases = {key: problem.water_elements_mg_l.get(key, 0.0) + fixed.get(key, 0.0) for key in fixed_keys}
    bases["N_NH4"] = problem.water_elements_mg_l.get("N_NH4", 0.0) + fixed.get("N_NH4", 0.0)
    urea_as_nh4 = bool(problem.recipe.get("urea_as_nh4", False))

    def available_ammonium(assay: dict, max_dose: float) -> tuple[float, str | None]:
        limiting = None
        for key, contribution in assay.items():
            if key in {"N_NH4", "N_total"} or contribution <= 0:
                continue
            ceiling = limits.get(key, {}).get("maximum", problem.targets.get(key))
            if ceiling is None:
                continue
            room = max(0.0, ceiling - bases.get(key, 0.0))
            dose = room / contribution
            if dose < max_dose:
                max_dose, limiting = dose, key
        return max_dose * assay["N_NH4"], limiting

    upper = bases["N_NH4"]
    for fert, variable, cap in zip(problem.allowed, problem.variable_mask, problem.upper_bounds, strict=True):
        if not variable:
            continue
        assay = _fertilizer_element_contrib_per_g(fert, problem.molar_masses, urea_as_nh4=urea_as_nh4)
        if assay.get("N_NH4", 0.0) > 0:
            amount, _ = available_ammonium(assay, cap / problem.liters)
            upper += amount

    options = []
    stock = _fertilizer_stock_kg(problem.recipe.get("fertilizer_stock_kg"), problem.fertilizers)
    for fert in problem.fertilizers.values():
        if fert.name in allowed or fert.solver_max_dose_per_l == 0 or not fert.comp.get("NH4"):
            continue
        assay = _fertilizer_element_contrib_per_g(fert, problem.molar_masses)
        ammonium = assay.get("N_NH4", 0.0)
        if ammonium <= 0 or assay.get("Ca", 0.0) > 0:
            continue
        cap = float("inf") if fert.solver_max_dose_per_l is None else fert.solver_max_dose_per_l
        stock_cap = _stock_dose_cap(fert, stock) / problem.liters
        amount, limiting = available_ammonium(assay, min(cap, stock_cap, target / ammonium))
        if amount <= 0:
            continue
        options.append(
            {
                "name": fert.name,
                "co_nutrients": sorted(key for key in assay if key not in {"N_NH4", "N_total"}),
                "limiting_nutrient": limiting,
                "fraction_of_ammonium_target_screened": amount / target,
            }
        )
    options.sort(key=lambda row: (len(row["co_nutrients"]), -row["fraction_of_ammonium_target_screened"], row["name"]))
    return {
        "status": "shortfall_on_quantified_inputs" if upper < 0.998 * target else "shortfall_not_established",
        "target_ammonium_mg_per_l": target,
        "selected_ammonium_upper_bound_mg_per_l": float(upper) if np.isfinite(upper) else None,
        "ammonium_source_options": options[:12],
    }


def screen_fertilizer_selection(recipe: dict, *, ferts=None, mm=None, water_profile_data=None) -> dict:
    problem = _prepare_solve_problem(
        recipe,
        ferts=ferts,
        mm=mm,
        water_profile_data=water_profile_data,
        water_profile_path=None,
    )
    return _screen_fertilizer_selection(problem)


def _solve_balanced_nutrients(problem: _PreparedProblem) -> SolveResult:
    """Fit relative nutrient deviations within explicitly declared limits."""
    from scipy.optimize import linprog

    screening = _screen_fertilizer_selection(problem)
    keys = [key for key in problem.objective_keys if problem.targets[key] > 0]
    scope = normalize_nutrient_bounds(problem.recipe.get("nutrient_bounds_mg_per_l"))
    for key, target in problem.targets.items():
        if target == 0:
            scope.setdefault(key, {})["maximum"] = 0.0

    all_keys = list(dict.fromkeys([*keys, *scope]))
    matrix = _build_matrix(
        problem.allowed,
        problem.molar_masses,
        all_keys,
        problem.liters,
        urea_as_nh4=bool(problem.recipe.get("urea_as_nh4", False)),
    )
    base = matrix @ problem.fixed_weights + [problem.water_elements_mg_l.get(key, 0.0) for key in all_keys]
    variable = matrix[:, problem.variable_mask]
    columns = variable.shape[1]
    relative_rows = np.asarray([problem.targets[key] for key in keys])
    scaled = variable[: len(keys)] / relative_rows[:, None]
    net_target = (relative_rows - base[: len(keys)]) / relative_rows
    identity = np.eye(len(keys))
    inequalities = [*np.column_stack((scaled, -identity)), *np.column_stack((-scaled, -identity))]
    rhs = [*net_target, *-net_target]
    if problem.dose_constraints is not None:
        for row, limit in zip(problem.dose_constraints.matrix, problem.dose_constraints.rhs, strict=True):
            inequalities.append(np.r_[row, np.zeros(len(keys))])
            rhs.append(limit)
    else:
        for i, key in enumerate(all_keys):
            if key not in scope:
                continue
            row = np.r_[variable[i], np.zeros(len(keys))]
            limits = scope[key]
            if "maximum" in limits:
                inequalities.append(row)
                rhs.append(limits["maximum"] - base[i])
            if "minimum" in limits:
                inequalities.append(-row)
                rhs.append(base[i] - limits["minimum"])

    caps = problem.upper_bounds[problem.variable_mask]
    weights = problem.fixed_weights.copy()
    if columns and inequalities:
        fit = linprog(
            np.r_[np.zeros(columns), np.ones(len(keys))],
            A_ub=np.asarray(inequalities),
            b_ub=np.asarray(rhs),
            bounds=[(0.0, None if np.isinf(cap) else float(cap)) for cap in caps] + [(0.0, None)] * len(keys),
            method="highs",
        )
        if fit.success:
            doses = fit.x[:columns]
            if not (np.all(np.isfinite(doses)) and np.all(doses >= 0) and np.all(doses <= caps)):
                raise ValueError("Balanced nutrient fit returned an invalid dose")
            weights[problem.variable_mask] += doses
        status = "optimized" if fit.success else "constraints_infeasible" if fit.status == 2 else "undetermined"
    else:
        status = "fixed_doses_only"

    result = _build_solve_result(problem, _VariantRunner(problem)._build_solution_for_weights(weights))
    diagnostics = result.nutrient_diagnostics
    final = diagnostics["elements"]
    if status in {"constraints_infeasible", "undetermined"}:
        diagnostics["feasibility"]["application_status"] = "draft_only"
    if any(
        final[key]["final_known_contribution_mg_per_l"] > limits.get("maximum", float("inf")) + 1e-7
        or (
            "minimum" in limits
            and (final[key]["final_mg_per_l"] is None or final[key]["final_mg_per_l"] < limits["minimum"] - 1e-7)
        )
        for key, limits in scope.items()
    ):
        status = "constraints_infeasible" if status == "constraints_infeasible" else "candidate_unverified"
        diagnostics["feasibility"]["application_status"] = "draft_only"
    diagnostics["balanced_nutrients"] = {
        "status": status,
        "objective": "sum_absolute_relative_deviations",
        "objective_elements": keys,
        "ammonium_source_options": screening["ammonium_source_options"],
        "fertilizer_screen": screening,
    }
    return result


def _evaluate_ammonium_remedies(problem: _PreparedProblem, baseline: SolveResult) -> dict:
    """Adapt FlahaX evaluated_remedies: re-solve independent catalogue additions.

    Only the existing solver and acceptance checks decide the outcome.
    Missing water stays unknown; lower-bound differences are conditional.
    """
    screen = _screen_fertilizer_selection(problem)
    options = screen["ammonium_source_options"]
    old = baseline.nutrient_diagnostics
    target = problem.targets.get("N_NH4", 0.0)
    nh4 = old["elements"]["N_NH4"]
    report = {
        "status": "not_needed",
        "scope": "single_screened_catalogue_additions",
        "requires_user_confirmation": True,
        "evaluations": 0,
        "max_evaluations": 12,
        "options": [],
    }
    if target <= 0 or nh4["final_known_contribution_mg_per_l"] >= target * 0.998:
        return report
    report["status"] = "evaluated" if options else "no_screened_options"
    old_checks = old["feasibility"].get("constraint_checks", {})
    unresolved = {key for key, check in old_checks.items() if check["status"] != "within"}
    for option in options[: report["max_evaluations"]]:
        name = option["name"]
        trial = {
            "name": name,
            "status": "not_evaluated",
            "requires_user_confirmation": True,
        }
        report["options"].append(trial)
        if problem.recipe.get("fertilizer_prices_per_kg") is not None:
            trial["reason"] = "additional_product_price_required"
            report["status"] = "search_incomplete"
            continue
        candidate_recipe = deepcopy(problem.recipe)
        candidate_recipe["fertilizers_allowed"] = [fert.name for fert in problem.allowed] + [name]
        report["evaluations"] += 1
        try:
            candidate = solve_recipe_data(
                candidate_recipe,
                ferts=problem.fertilizers,
                mm=problem.molar_masses,
                water_profile_data={
                    "mg_per_l": problem.water_mg_l,
                    "ro_mg_per_l": problem.ro_water_mg_l,
                    "osmosis_percent": problem.osmosis_percent,
                },
            )
        except (ValueError, OverflowError) as exc:
            trial.update(status="evaluation_failed", reason=str(exc))
            report["status"] = "search_incomplete"
            continue
        new = candidate.nutrient_diagnostics
        checks = new["feasibility"].get("constraint_checks", {})
        remaining = {key for key, check in checks.items() if check["status"] != "within"}
        rows = {}
        for key in sorted(set(old_checks) | set(checks)):
            before, after = old["elements"][key], new["elements"][key]
            known = before["final_mg_per_l"] is not None and after["final_mg_per_l"] is not None
            old_value = before["final_known_contribution_mg_per_l"]
            new_value = after["final_known_contribution_mg_per_l"]
            goal = before["target_mg_per_l"]
            improvement = None if goal is None else abs(old_value - goal) - abs(new_value - goal)
            rows[key] = {
                "target_mg_per_l": goal,
                "baseline_mg_per_l": old_value,
                "candidate_mg_per_l": new_value,
                "basis": "quantified" if known else "known_contribution_only",
                "absolute_error_reduction_mg_per_l": improvement,
                "baseline_constraint": old_checks.get(key),
                "candidate_constraint": checks.get(key),
            }
        trial.update(
            status="evaluated_candidate",
            candidate_fertilizers=candidate.fertilizers,
            comparison=rows,
            resolved_constraints=sorted(unresolved - remaining),
            remaining_constraints=sorted(remaining),
            introduced_constraints=sorted(remaining - unresolved),
            feasibility=new["feasibility"],
        )
    return report


def _review_manual_report(result: SolveResult) -> None:
    """Eligibility for a manual diagnostic prescription never authorizes application."""
    diagnostics = result.nutrient_diagnostics
    feasibility = diagnostics["feasibility"]
    checks = feasibility.get("constraint_checks", {})
    violations = [key for key, check in checks.items() if check["basis"] == "declared" and check["status"] == "outside"]
    deviations = feasibility.get("target_deviations", [])
    known = bool(checks) and all(
        check["status"] != "unknown" and check["final_mg_per_l"] is not None for check in checks.values()
    )
    # Declared limits may be feasible even when the requested nutritional target is not attained.
    if deviations or violations:
        feasibility["application_status"] = "draft_only"
    diagnostics["manual_nutrient_limits"] = {
        "status": "outside" if violations else "unknown" if not known else "within",
        "violations": violations,
        "target_deviations": deviations,
        "can_export_with_warning": bool(
            known
            and (deviations or violations)
            and feasibility["application_status"] == "draft_only"
            and feasibility["status"] != "undetermined"
        ),
    }


def solve_recipe_data(
    recipe: dict,
    *,
    ferts: Dict[str, Fertilizer] | None = None,
    mm: Dict[str, float] | None = None,
    water_profile_data: dict | None = None,
    water_profile_path: Path | None = None,
    evaluate_remedies: bool = False,
) -> SolveResult:
    problem = _prepare_solve_problem(
        recipe,
        ferts=ferts,
        mm=mm,
        water_profile_data=water_profile_data,
        water_profile_path=water_profile_path,
    )
    problem.dose_constraints = _declared_dose_constraints(problem)
    if problem.dose_constraints is not None and problem.dose_constraints.seed is None:
        result = _minimum_violation_result(problem, problem.dose_constraints)
    elif problem.solver_config["solver_model"] == "relative_minimax":
        result = _solve_relative_minimax(problem)
    elif problem.solver_config["balanced_nutrients"]:
        result = _solve_balanced_nutrients(problem)
    elif problem.solver_config["solver_model"] == "mass_nnls":
        result = _solve_mass_nnls(problem)
    elif problem.solver_config["solver_model"] == "hierarchical":
        result = _solve_hierarchical(problem)
    else:
        result = _build_solve_result(problem, _select_solver_variant(problem, _VariantRunner(problem)))
    result = _validate_solve_result(result)
    if evaluate_remedies:
        result.nutrient_diagnostics["evaluated_remedies"] = _evaluate_ammonium_remedies(problem, result)
    _review_manual_report(result)
    return result


def solve_recipe(
    recipe_path: Path,
    water_profile_path: Path | None = None,
    solver_config_overrides: dict | None = None,
) -> SolveResult:
    recipe = load_recipe(recipe_path)
    if solver_config_overrides:
        recipe = dict(recipe)
        solver_config = dict(recipe.get("solver_config") or {})
        solver_config.update(solver_config_overrides)
        recipe["solver_config"] = solver_config
    return solve_recipe_data(recipe, water_profile_path=water_profile_path)
