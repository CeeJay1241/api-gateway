"""API-key management — create, list, revoke."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_access_token, generate_api_key
from app.models import ApiKey
from app.schemas import ApiKeyResponse, CreateKeyRequest
from app.routers._deps import get_current_account_id

router = APIRouter(prefix="/keys", tags=["keys"])


@router.post("/", response_model=ApiKeyResponse, status_code=status.HTTP_201_CREATED)
async def create_key(
    body: CreateKeyRequest,
    account_id: UUID = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db),
):
    """Generate a new API key for the authenticated account."""
    key = ApiKey(
        key=generate_api_key(),
        label=body.label,
        tier=body.tier,
        account_id=account_id,
    )
    db.add(key)
    await db.commit()
    await db.refresh(key)
    return key


@router.get("/", response_model=list[ApiKeyResponse])
async def list_keys(
    account_id: UUID = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db),
):
    """List all API keys belonging to the authenticated account."""
    result = await db.execute(
        select(ApiKey).where(ApiKey.account_id == account_id).order_by(ApiKey.created_at.desc())
    )
    return result.scalars().all()


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_key(
    key_id: UUID,
    account_id: UUID = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db),
):
    """Deactivate (soft-delete) an API key."""
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.account_id == account_id)
    )
    key = result.scalar_one_or_none()
    if not key:
        raise HTTPException(status_code=404, detail="Key not found")
    key.is_active = False
    await db.commit()
