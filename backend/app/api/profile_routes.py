from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException
from backend.app.schemas.profile import ProfileIn
from backend.app.repositories import sprint2_store as store
from Nimisha.services.security import (
    ensure_profile_access,
    get_optional_or_configured_user,
)

router = APIRouter(prefix="/api/v2/profile", tags=["Profile (Sprint 2)"])


def _to_dict(p: ProfileIn) -> dict:
    return p.model_dump() if hasattr(p, "model_dump") else p.dict()


@router.post("", status_code=201)
def create_profile(
    profile: ProfileIn,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    data = _to_dict(profile)
    if current_user is not None:
        data["owner_user_id"] = current_user.get("sub")
    return store.create_profile(data)


@router.put("/{profile_id}")
def update_profile(
    profile_id: str,
    profile: ProfileIn,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    existing = store.get_profile(profile_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Profile not found")
    ensure_profile_access(existing.get("owner_user_id"), current_user)
    data = _to_dict(profile)
    if existing.get("owner_user_id") is not None:
        data["owner_user_id"] = existing.get("owner_user_id")
    updated = store.update_profile(profile_id, data)
    if not updated:
        raise HTTPException(status_code=404, detail="Profile not found")
    return updated


@router.get("/{profile_id}")
def get_profile(
    profile_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    p = store.get_profile(profile_id)
    if not p:
        raise HTTPException(status_code=404, detail="Profile not found")
    ensure_profile_access(p.get("owner_user_id"), current_user)
    return p
