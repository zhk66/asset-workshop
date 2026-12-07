import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.core.storage import storage
from app.models.auth import User, UserRole
from app.models.workflow_v2 import OperatorProduct

router = APIRouter(prefix="/products", tags=["operator-products"])


class TopBannerTextPreset(BaseModel):
    badge: str = Field(default="正品保障", max_length=24)
    line1: str = Field(min_length=1, max_length=48)
    line2: str = Field(default="", max_length=64)


class ProductCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    primary_symptom: str | None = Field(default=None, max_length=64)
    category: str = Field(default="大健康", max_length=64)
    appearance_desc: str | None = None
    usage_desc: str | None = None
    efficacy_desc: str | None = None
    packaging_noun: str = Field(default="药盒", max_length=32)
    unit_noun: str = Field(default="胶囊", max_length=32)
    break_even_roi: float = Field(default=1.5, ge=0.1, le=50.0)
    bottom_compliance_png_key: str | None = None
    top_banner_png_keys: list[str] = Field(default_factory=list)
    top_banner_text_presets: list[TopBannerTextPreset] = Field(default_factory=list)
    reference_image_keys: list[str] = Field(default_factory=list)


class ProductUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    primary_symptom: str | None = None
    category: str | None = None
    appearance_desc: str | None = None
    usage_desc: str | None = None
    efficacy_desc: str | None = None
    packaging_noun: str | None = None
    unit_noun: str | None = None
    break_even_roi: float | None = Field(default=None, ge=0.1, le=50.0)
    bottom_compliance_png_key: str | None = None
    top_banner_png_keys: list[str] | None = None
    top_banner_text_presets: list[TopBannerTextPreset] | None = None
    reference_image_keys: list[str] | None = None


class ProductMediaUploadRequest(BaseModel):
    kind: str = Field(default="reference_image", pattern="^(bottom_compliance|top_banner|reference_image)$")
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="image/png", max_length=100)


def _serialize_product(p: OperatorProduct) -> dict:
    return {
        "id": p.id,
        "owner_id": p.owner_id,
        "name": p.name,
        "primary_symptom": p.primary_symptom,
        "category": p.category,
        "appearance_desc": p.appearance_desc,
        "usage_desc": p.usage_desc,
        "efficacy_desc": p.efficacy_desc,
        "packaging_noun": p.packaging_noun,
        "unit_noun": p.unit_noun,
        "break_even_roi": p.break_even_roi,
        "bottom_compliance_png_key": p.bottom_compliance_png_key,
        "bottom_compliance_png_url": (
            storage.generate_preview_url(p.bottom_compliance_png_key)
            if p.bottom_compliance_png_key
            else None
        ),
        "top_banner_png_keys": p.top_banner_png_keys or [],
        "top_banner_png_urls": [storage.generate_preview_url(k) for k in (p.top_banner_png_keys or [])],
        "top_banner_text_presets": p.top_banner_text_presets or [],
        "reference_image_keys": p.reference_image_keys or [],
        "reference_image_urls": [storage.generate_preview_url(k) for k in (p.reference_image_keys or [])],
        "created_at": p.created_at,
        "updated_at": p.updated_at,
    }


@router.post("/upload-media-url")
async def get_product_media_upload_url(
    payload: ProductMediaUploadRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
) -> dict:
    ext = payload.filename.rsplit(".", 1)[-1].lower() if "." in payload.filename else "png"
    if ext not in {"png", "jpg", "jpeg", "webp"}:
        ext = "png"
    object_key = f"team_{current_user.team_id}/products/op_{current_user.id}/{payload.kind}_{uuid.uuid4().hex[:10]}.{ext}"
    upload_url = storage.generate_upload_url(object_key, content_type=payload.content_type)
    return {
        "object_key": object_key,
        "upload_url": upload_url,
        "preview_url": storage.generate_preview_url(object_key),
    }


@router.get("")
async def list_my_products(
    include_all: bool = Query(default=False, description="仅运营主管可查看团队全部运营产品"),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List operator's private products (strictly isolated by owner_id; never shared across operators)."""
    stmt = select(OperatorProduct).where(OperatorProduct.team_id == current_user.team_id)
    if current_user.role != UserRole.ADMIN.value or not include_all:
        stmt = stmt.where(OperatorProduct.owner_id == current_user.id)
    res = await db.execute(stmt.order_by(OperatorProduct.updated_at.desc(), OperatorProduct.id.desc()))
    return [_serialize_product(p) for p in res.scalars().all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    product = OperatorProduct(
        team_id=current_user.team_id,
        owner_id=current_user.id,
        name=payload.name.strip(),
        primary_symptom=(payload.primary_symptom or "").strip() or None,
        category=payload.category.strip() or "大健康",
        appearance_desc=(payload.appearance_desc or "").strip() or None,
        usage_desc=(payload.usage_desc or "").strip() or None,
        efficacy_desc=(payload.efficacy_desc or "").strip() or None,
        packaging_noun=payload.packaging_noun.strip() or "药盒",
        unit_noun=payload.unit_noun.strip() or "胶囊",
        break_even_roi=payload.break_even_roi,
        bottom_compliance_png_key=payload.bottom_compliance_png_key,
        top_banner_png_keys=payload.top_banner_png_keys,
        top_banner_text_presets=[x.model_dump() for x in payload.top_banner_text_presets],
        reference_image_keys=payload.reference_image_keys,
    )
    db.add(product)
    await db.commit()
    await db.refresh(product)
    return _serialize_product(product)


@router.patch("/{product_id}")
async def update_product(
    product_id: int,
    payload: ProductUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(OperatorProduct).where(
            OperatorProduct.id == product_id,
            OperatorProduct.team_id == current_user.team_id,
        )
    )
    product = res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="产品档案不存在")
    if current_user.role != UserRole.ADMIN.value and product.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权修改其他运营的私有产品库")

    data = payload.model_dump(exclude_unset=True)
    if "top_banner_text_presets" in data and data["top_banner_text_presets"] is not None:
        data["top_banner_text_presets"] = [
            x.model_dump() if hasattr(x, "model_dump") else x for x in data["top_banner_text_presets"]
        ]
    for k, v in data.items():
        setattr(product, k, v)
    await db.commit()
    await db.refresh(product)
    return _serialize_product(product)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(
    product_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> None:
    res = await db.execute(
        select(OperatorProduct).where(
            OperatorProduct.id == product_id,
            OperatorProduct.team_id == current_user.team_id,
        )
    )
    product = res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="产品档案不存在")
    if current_user.role != UserRole.ADMIN.value and product.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权删除其他运营的私有产品库")
    await db.delete(product)
    await db.commit()
