import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.storage import storage
from app.models.auth import User, UserRole
from app.models.workflow_v2 import OperatorProduct, ProductMaster
from app.services.notifications import create_and_push_notification, get_team_admin_ids

router = APIRouter(prefix="/products", tags=["operator-products"])


class TopBannerTextPreset(BaseModel):
    badge: str = Field(default="正品保障", max_length=24)
    line1: str = Field(min_length=1, max_length=48)
    line2: str = Field(default="", max_length=64)


class ProductMasterCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="大健康", max_length=64)
    primary_symptom: str | None = Field(default=None, max_length=64)
    break_even_roi: float = Field(default=1.5, ge=0.1, le=50.0)
    bottom_compliance_png_key: str | None = None


class ProductMasterUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    category: str | None = None
    primary_symptom: str | None = None
    break_even_roi: float | None = Field(default=None, ge=0.1, le=50.0)
    bottom_compliance_png_key: str | None = None


class CompliancePngApprovalRequest(BaseModel):
    approve: bool = True
    note: str | None = None


class ProductCreateRequest(BaseModel):
    master_product_id: int | None = None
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
    prompt_templates: list[str] = Field(default_factory=list)
    reference_image_keys: list[str] = Field(default_factory=list)


class ProductUpdateRequest(BaseModel):
    master_product_id: int | None = None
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
    prompt_templates: list[str] | None = None
    reference_image_keys: list[str] | None = None


class ProductMediaUploadRequest(BaseModel):
    kind: str = Field(default="reference_image", pattern="^(bottom_compliance|top_banner|reference_image)$")
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="image/png", max_length=100)


def _serialize_master(m: ProductMaster) -> dict:
    return {
        "id": m.id,
        "name": m.name,
        "category": m.category,
        "primary_symptom": m.primary_symptom,
        "break_even_roi": m.break_even_roi,
        "bottom_compliance_png_key": m.bottom_compliance_png_key,
        "bottom_compliance_png_url": (
            storage.generate_preview_url(m.bottom_compliance_png_key)
            if m.bottom_compliance_png_key
            else None
        ),
        "pending_compliance_png_key": m.pending_compliance_png_key,
        "pending_compliance_png_url": (
            storage.generate_preview_url(m.pending_compliance_png_key)
            if m.pending_compliance_png_key
            else None
        ),
        "compliance_png_status": m.compliance_png_status,
        "created_at": m.created_at,
        "updated_at": m.updated_at,
    }


def _serialize_product(p: OperatorProduct, master: ProductMaster | None = None) -> dict:
    effective_roi = master.break_even_roi if master is not None else p.break_even_roi
    effective_png = (
        master.bottom_compliance_png_key
        if (master is not None and master.bottom_compliance_png_key)
        else p.bottom_compliance_png_key
    )
    return {
        "id": p.id,
        "owner_id": p.owner_id,
        "group_name": p.group_name,
        "master_product_id": p.master_product_id,
        "master_name": master.name if master else None,
        "name": p.name,
        "primary_symptom": p.primary_symptom,
        "category": p.category,
        "appearance_desc": p.appearance_desc,
        "usage_desc": p.usage_desc,
        "efficacy_desc": p.efficacy_desc,
        "packaging_noun": p.packaging_noun,
        "unit_noun": p.unit_noun,
        "break_even_roi": effective_roi,
        "bottom_compliance_png_key": effective_png,
        "bottom_compliance_png_url": (
            storage.generate_preview_url(effective_png) if effective_png else None
        ),
        "pending_compliance_png_key": p.pending_compliance_png_key,
        "pending_compliance_png_url": (
            storage.generate_preview_url(p.pending_compliance_png_key)
            if p.pending_compliance_png_key
            else None
        ),
        "compliance_png_status": p.compliance_png_status,
        "top_banner_png_keys": p.top_banner_png_keys or [],
        "top_banner_png_urls": [storage.generate_preview_url(k) for k in (p.top_banner_png_keys or [])],
        "top_banner_text_presets": p.top_banner_text_presets or [],
        "prompt_templates": p.prompt_templates or [],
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


# ---------------------------------------------------------------------------
# Tier-1 Product Masters (Admin locked: unique bottom compliance PNG + ROI)
# ---------------------------------------------------------------------------
@router.get("/masters")
async def list_product_masters(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    res = await db.execute(
        select(ProductMaster)
        .where(ProductMaster.team_id == current_user.team_id)
        .order_by(ProductMaster.updated_at.desc(), ProductMaster.id.desc())
    )
    return [_serialize_master(m) for m in res.scalars().all()]


@router.post("/masters", status_code=status.HTTP_201_CREATED)
async def create_product_master(
    payload: ProductMasterCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    name = payload.name.strip()
    dup = await db.execute(
        select(ProductMaster).where(
            ProductMaster.team_id == current_user.team_id,
            ProductMaster.name == name,
        )
    )
    if dup.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="同名产品主档案已存在")
    m = ProductMaster(
        team_id=current_user.team_id,
        name=name,
        category=payload.category.strip() or "大健康",
        primary_symptom=(payload.primary_symptom or "").strip() or None,
        break_even_roi=payload.break_even_roi,
        bottom_compliance_png_key=payload.bottom_compliance_png_key,
        compliance_png_status="approved",
        created_by=current_user.id,
        approved_by=current_user.id,
    )
    db.add(m)
    await db.commit()
    await db.refresh(m)
    return _serialize_master(m)


@router.patch("/masters/{master_id}")
async def update_product_master(
    master_id: int,
    payload: ProductMasterUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(ProductMaster).where(
            ProductMaster.id == master_id,
            ProductMaster.team_id == current_user.team_id,
        )
    )
    m = res.scalar_one_or_none()
    if m is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="产品主档案不存在")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(m, k, v)
    if payload.bottom_compliance_png_key is not None:
        m.compliance_png_status = "approved"
        m.approved_by = current_user.id
        m.pending_compliance_png_key = None
    await db.commit()
    await db.refresh(m)
    return _serialize_master(m)


@router.get("/top-banners")
async def list_top_banner_library(
    product_name: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Top banner library (no approval needed) selectable by editors during 1080p oral composition."""
    stmt = select(OperatorProduct).where(OperatorProduct.team_id == current_user.team_id)
    if current_user.role != UserRole.ADMIN.value:
        stmt = stmt.where(OperatorProduct.group_name == current_user.group_name)
    if product_name and product_name.strip():
        stmt = stmt.where(OperatorProduct.name == product_name.strip())
    res = await db.execute(stmt.order_by(OperatorProduct.updated_at.desc()))
    items: list[dict] = []
    for p in res.scalars().all():
        items.append(
            {
                "product_id": p.id,
                "product_name": p.name,
                "group_name": p.group_name,
                "top_banner_png_keys": p.top_banner_png_keys or [],
                "top_banner_png_urls": [storage.generate_preview_url(k) for k in (p.top_banner_png_keys or [])],
                "top_banner_text_presets": p.top_banner_text_presets or [],
            }
        )
    return items


# ---------------------------------------------------------------------------
# Tier-2 Operator Private Products (strictly isolated by owner_id)
# ---------------------------------------------------------------------------
@router.get("")
async def list_my_products(
    include_all: bool = Query(default=False, description="仅运营主管可查看团队全部运营产品"),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(OperatorProduct).where(OperatorProduct.team_id == current_user.team_id)
    if current_user.role != UserRole.ADMIN.value or not include_all:
        stmt = stmt.where(OperatorProduct.owner_id == current_user.id)
    res = await db.execute(stmt.order_by(OperatorProduct.updated_at.desc(), OperatorProduct.id.desc()))
    products = list(res.scalars().all())
    master_ids = {p.master_product_id for p in products if p.master_product_id}
    masters_map: dict[int, ProductMaster] = {}
    if master_ids:
        m_res = await db.execute(select(ProductMaster).where(ProductMaster.id.in_(master_ids)))
        masters_map = {m.id: m for m in m_res.scalars().all()}
    return [_serialize_product(p, masters_map.get(p.master_product_id)) for p in products]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    master: ProductMaster | None = None
    if payload.master_product_id is not None:
        m_res = await db.execute(
            select(ProductMaster).where(
                ProductMaster.id == payload.master_product_id,
                ProductMaster.team_id == current_user.team_id,
            )
        )
        master = m_res.scalar_one_or_none()
        if master is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联的产品主档案不存在")

    is_admin = current_user.role == UserRole.ADMIN.value
    # Admin upload takes effect immediately; Operator upload of bottom compliance PNG requires Admin approval
    active_png = payload.bottom_compliance_png_key if is_admin else None
    pending_png = None if is_admin else payload.bottom_compliance_png_key
    png_status = "pending_review" if pending_png else "approved"

    product = OperatorProduct(
        team_id=current_user.team_id,
        owner_id=current_user.id,
        master_product_id=master.id if master else None,
        group_name=current_user.group_name,
        name=(master.name if master else payload.name).strip(),
        primary_symptom=(payload.primary_symptom or (master.primary_symptom if master else "") or "").strip() or None,
        category=(master.category if master else payload.category).strip() or "大健康",
        appearance_desc=(payload.appearance_desc or "").strip() or None,
        usage_desc=(payload.usage_desc or "").strip() or None,
        efficacy_desc=(payload.efficacy_desc or "").strip() or None,
        packaging_noun=payload.packaging_noun.strip() or "药盒",
        unit_noun=payload.unit_noun.strip() or "胶囊",
        break_even_roi=master.break_even_roi if master else payload.break_even_roi,
        bottom_compliance_png_key=active_png,
        pending_compliance_png_key=pending_png,
        compliance_png_status=png_status,
        top_banner_png_keys=payload.top_banner_png_keys,
        top_banner_text_presets=[x.model_dump() for x in payload.top_banner_text_presets],
        prompt_templates=[t.strip() for t in payload.prompt_templates if t.strip()],
        reference_image_keys=payload.reference_image_keys,
    )
    db.add(product)
    await db.flush()

    if pending_png:
        admin_ids = await get_team_admin_ids(db, current_user.team_id)
        await create_and_push_notification(
            db=db,
            team_id=current_user.team_id,
            recipient_ids=admin_ids,
            event_type="compliance_png_review",
            title=f"底部广审 PNG 待审核：{product.name}",
            content=f"{current_user.display_name}（{current_user.group_name}）上传了产品「{product.name}」的底部广审 PNG，请主管审核生效。",
            related_type="operator_product",
            related_id=product.id,
        )

    await db.commit()
    await db.refresh(product)
    return _serialize_product(product, master)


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

    # Operator changing bottom_compliance_png_key goes to pending_review; Admin applies immediately
    new_png = data.pop("bottom_compliance_png_key", None)
    png_needs_notify = False
    if new_png is not None:
        if current_user.role == UserRole.ADMIN.value:
            product.bottom_compliance_png_key = new_png
            product.pending_compliance_png_key = None
            product.compliance_png_status = "approved"
        else:
            product.pending_compliance_png_key = new_png
            product.compliance_png_status = "pending_review"
            png_needs_notify = True

    for k, v in data.items():
        setattr(product, k, v)

    if png_needs_notify:
        admin_ids = await get_team_admin_ids(db, current_user.team_id)
        await create_and_push_notification(
            db=db,
            team_id=current_user.team_id,
            recipient_ids=admin_ids,
            event_type="compliance_png_review",
            title=f"底部广审 PNG 更新待审核：{product.name}",
            content=f"{current_user.display_name} 更新了「{product.name}」的底部广审 PNG，请主管审核生效。",
            related_type="operator_product",
            related_id=product.id,
        )

    await db.commit()
    await db.refresh(product)
    master = None
    if product.master_product_id:
        m_res = await db.execute(select(ProductMaster).where(ProductMaster.id == product.master_product_id))
        master = m_res.scalar_one_or_none()
    return _serialize_product(product, master)


@router.post("/{product_id}/approve-compliance-png")
async def approve_product_compliance_png(
    product_id: int,
    payload: CompliancePngApprovalRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin approves or rejects an operator-submitted bottom compliance PNG."""
    res = await db.execute(
        select(OperatorProduct).where(
            OperatorProduct.id == product_id,
            OperatorProduct.team_id == current_user.team_id,
        )
    )
    product = res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="产品档案不存在")
    if not product.pending_compliance_png_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该产品当前无待审核的广审 PNG")

    if payload.approve:
        product.bottom_compliance_png_key = product.pending_compliance_png_key
        product.pending_compliance_png_key = None
        product.compliance_png_status = "approved"
    else:
        product.pending_compliance_png_key = None
        product.compliance_png_status = "rejected"

    await create_and_push_notification(
        db=db,
        team_id=current_user.team_id,
        recipient_ids=[product.owner_id],
        event_type="compliance_png_review",
        title=f"广审 PNG 审核{'通过' if payload.approve else '驳回'}：{product.name}",
        content=payload.note or ("主管已批准生效" if payload.approve else "主管驳回，请重新上传合规广审 PNG"),
        related_type="operator_product",
        related_id=product.id,
    )
    await db.commit()
    await db.refresh(product)
    master = None
    if product.master_product_id:
        m_res = await db.execute(select(ProductMaster).where(ProductMaster.id == product.master_product_id))
        master = m_res.scalar_one_or_none()
    return _serialize_product(product, master)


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
