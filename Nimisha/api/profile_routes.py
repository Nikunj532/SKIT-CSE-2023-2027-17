import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status

from Nimisha.schemas.profile import ProfileCreate, ProfileResponse, ProfileUpdate
from Nimisha.services.profile_service import ProfileService
from Nimisha.services.security import (
    ensure_profile_access,
    get_optional_or_configured_user,
)

logger = logging.getLogger("adhikar_setu.profile_routes")

router = APIRouter(prefix="/profile", tags=["Citizen Profile"])

# Default singleton service instance
_default_profile_service = ProfileService()


def get_profile_service() -> ProfileService:
    """FastAPI dependency provider for ProfileService."""
    return _default_profile_service


@router.post(
    "",
    response_model=ProfileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new citizen profile"
)
def create_profile(
    profile: ProfileCreate,
    service: ProfileService = Depends(get_profile_service),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    """
    Creates a new citizen profile with demographic, income, and location details.
    When authenticated, binds profile ownership to the signed-in citizen account.
    """
    owner_user_id = current_user.get("sub") if current_user else None
    try:
        return service.create_profile(profile, owner_user_id=owner_user_id)
    except Exception as e:
        logger.exception("Failed to create profile: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create citizen profile due to an internal server error."
        )


@router.get(
    "/{profile_id}",
    response_model=ProfileResponse,
    summary="Get citizen profile by ID"
)
def get_profile(
    profile_id: str,
    service: ProfileService = Depends(get_profile_service),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    """
    Retrieves an existing citizen profile by its unique profile ID.
    Enforces ownership checks for authenticated user profiles.
    """
    profile = service.get_profile(profile_id)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile with ID '{profile_id}' not found."
        )
    ensure_profile_access(profile.owner_user_id, current_user)
    return profile


@router.put(
    "/{profile_id}",
    response_model=ProfileResponse,
    summary="Update an existing citizen profile"
)
def update_profile(
    profile_id: str,
    profile_update: ProfileUpdate,
    service: ProfileService = Depends(get_profile_service),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    """
    Updates specific attributes of an existing citizen profile.
    Enforces ownership checks before applying updates.
    """
    existing = service.get_profile(profile_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile with ID '{profile_id}' not found."
        )
    ensure_profile_access(existing.owner_user_id, current_user)

    updated_profile = service.update_profile(profile_id, profile_update)
    if not updated_profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile with ID '{profile_id}' not found."
        )
    return updated_profile


@router.get(
    "",
    response_model=List[ProfileResponse],
    summary="List citizen profiles"
)
def list_profiles(
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(20, ge=1, le=100, description="Maximum number of records to return"),
    service: ProfileService = Depends(get_profile_service),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_or_configured_user),
):
    """
    Lists citizen profiles with pagination.
    When authenticated, returns only profiles belonging to the authenticated citizen.
    Anonymous callers never see privately owned user profiles.
    """
    if current_user is not None:
        return service.list_profiles(
            skip=skip,
            limit=limit,
            owner_user_id=current_user.get("sub"),
        )
    return service.list_profiles(
        skip=skip,
        limit=limit,
        include_unowned_only=True,
    )
