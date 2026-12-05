"""Authenticated, transport-independent plant tissue and commercial calculation API."""

from fastapi import APIRouter, HTTPException

from horticalc.plant_tissue import (
    CommercialRequest,
    TissueRequest,
    calculate_commercial,
    calculate_tissue,
    reference_profiles,
)
from horticalc.tissue_diagnosis import DiagnosisRequest, diagnose, references

router = APIRouter(prefix="/plant-tissue")


@router.get("/profiles")
def profiles() -> dict:
    return reference_profiles()


@router.post("/calculate")
def tissue(payload: TissueRequest) -> dict:
    try:
        return calculate_tissue(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/commercial")
def commercial(payload: CommercialRequest) -> dict:
    try:
        return calculate_commercial(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/diagnosis-references")
def diagnostic_profiles() -> dict:
    return references()


@router.post("/diagnose")
def diagnostic_result(payload: DiagnosisRequest) -> dict:
    try:
        return diagnose(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
