"""Explicitly opted-in cloud review of locally calculated climate actions."""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from horticalc.science_reference.climate_core.manual_entry import ManualClimateReading, analyze_manual

router = APIRouter()
PROVIDERS = {
    "nemotron": (
        "https://openrouter.ai/api/v1/chat/completions",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "AGRINEST_OPENROUTER_API_KEY",
    ),
    "gpt_oss": (
        "https://api.groq.com/openai/v1/chat/completions",
        "openai/gpt-oss-120b",
        "AGRINEST_GROQ_API_KEY",
    ),
}


class CloudRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["nemotron", "gpt_oss", "both"]
    consent: Literal[True]
    reading: ManualClimateReading


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@router.get("/climate/cloud/capabilities")
def cloud_capabilities() -> dict:
    return {
        "providers": {
            name: {"model": model, "configured": sys.platform != "emscripten" and bool(os.environ.get(key))}
            for name, (_, model, key) in PROVIDERS.items()
        },
        "requires_consent": True,
        "offline_calculation_available": True,
        "automatic_actuator_commands": [],
    }


def _validate_choice(output, actions):
    if not isinstance(output, dict) or set(output) != {"action_index"}:
        raise ValueError("Invalid cloud selection")
    index = output["action_index"]
    if type(index) is not int or not 0 <= index < len(actions):
        raise ValueError("Invalid cloud selection")
    if actions[index]["priority"] != min(a["priority"] for a in actions):
        raise ValueError("Cloud selection violated local priority")
    return index


def _remote_choice(provider, key, actions, diagnoses):
    endpoint, model, _ = PROVIDERS[provider]
    # No identifiers, timestamps, calibration text, user notes or full raw reports.
    data = {"actions": actions, "diagnoses": diagnoses}
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Choose the best first action from these greenhouse actions, "
                    "respecting lowest numerical priority first. Return only JSON "
                    'with one key "action_index" (zero-based integer). '
                    "Do not invent settings or issue hardware commands."
                ),
            },
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
        "max_completion_tokens": 2048,
        "temperature": 0.1,
    }
    if provider == "gpt_oss":
        body["reasoning_effort"] = "medium"
        body["response_format"] = {"type": "json_object"}
    else:
        body["provider"] = {"allow_fallbacks": False, "data_collection": "deny"}
    req = Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(NoRedirect()).open(req, timeout=30) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("Oversized response")
        decoded = json.loads(raw)
        output = json.loads(decoded["choices"][0]["message"]["content"])
        return _validate_choice(output, actions)
    except HTTPError as exc:
        status = 429 if exc.code == 429 else 502
        raise HTTPException(status, detail="Cloud provider rejected the request") from exc
    except (URLError, TimeoutError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(502, detail="Cloud response unavailable or invalid") from exc


def _review(provider, actions, diagnoses):
    _, model, env = PROVIDERS[provider]
    key = os.environ.get(env)
    if not key:
        return {"provider": provider, "model": model, "status": "not_configured"}
    try:
        index = _remote_choice(provider, key, actions, diagnoses)
    except HTTPException as exc:
        status = "rate_limited" if exc.status_code == 429 else "unavailable"
        return {"provider": provider, "model": model, "status": status}
    return {
        "provider": provider,
        "model": model,
        "status": "received",
        "action_index": index,
        "selected_action": actions[index],
    }


@router.post("/climate/cloud/analyze")
def cloud_analyze(payload: CloudRequest) -> dict:
    if sys.platform == "emscripten":
        raise HTTPException(503, detail="Cloud analysis requires a configured server")
    providers = list(PROVIDERS) if payload.provider == "both" else [payload.provider]
    if not any(os.environ.get(PROVIDERS[p][2]) for p in providers):
        raise HTTPException(503, detail="Configure the provider API key on the server")
    expert = analyze_manual(payload.reading)["expert"]
    actions = expert["actions"]
    if not actions:
        return {"reviews": [], "agreement": None, "cloud_called": False, "automatic_actuator_commands": []}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_review, p, actions, expert["diagnoses"]) for p in providers]
        reviews = [future.result() for future in futures]
    valid = [review for review in reviews if review["status"] == "received"]
    agreement = valid[0]["action_index"] == valid[1]["action_index"] if len(valid) == 2 else None
    return {
        "reviews": reviews,
        "agreement": agreement,
        "cloud_called": any(r["status"] != "not_configured" for r in reviews),
        "automatic_actuator_commands": [],
    }
