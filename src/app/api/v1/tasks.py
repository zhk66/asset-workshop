from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models.asset import Asset
from app.models.auth import User, UserRole
from app.models.task import AssetClaim, Task
from app.schemas.api import TaskCreateRequest, TaskOut, TaskSubmitOutputRequest, TaskUpdateRequest
from app.services.claim_lock import claim_task_with_idempotent_lock, release_task_claim
from app.services.compliance_guardrails import load_guardrails_summary_for_prompt
from app.services.prompt_templates import generate_batch_prompts

router = APIRouter(prefix="/tasks", tags=["tasks"])


async def _enrich_tasks(db: AsyncSession, tasks: list[Task]) -> list[TaskOut]:
    if not tasks:
        return []
    asset_ids = list({t.asset_id for t in tasks} | {t.output_asset_id for t in tasks if t.output_asset_id is not None})
    user_ids = list({t.assigned_to for t in tasks if t.assigned_to is not None})

    assets_map: dict[int, Asset] = {}
    a_res = await db.execute(select(Asset).where(Asset.id.in_(asset_ids)))
    for a in a_res.scalars().all():
        assets_map[a.id] = a

    users_map: dict[int, str] = {}
    if user_ids:
        u_res = await db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids)))
        users_map = {row[0]: row[1] for row in u_res.all()}

    source_asset_ids = list({t.asset_id for t in tasks})
    c_res = await db.execute(
        select(AssetClaim.asset_id, func.count(AssetClaim.id))
        .where(AssetClaim.asset_id.in_(source_asset_ids), AssetClaim.status == "active")
        .group_by(AssetClaim.asset_id)
    )
    claim_counts = {row[0]: int(row[1]) for row in c_res.all()}

    results: list[TaskOut] = []
    for t in tasks:
        asset = assets_map.get(t.asset_id)
        out_asset = assets_map.get(t.output_asset_id) if t.output_asset_id else None
        out = TaskOut.model_validate(t)
        out.asset_title = asset.title if asset else None
        out.asset_product_name = asset.product_name if asset else None
        out.output_asset_title = out_asset.title if out_asset else None
        out.generated_prompts = list(t.generated_prompts_json or [])
        out.assigned_name = users_map.get(t.assigned_to) if t.assigned_to else None
        out.active_asset_claims = claim_counts.get(t.asset_id, 0)
        out.max_asset_claims = asset.max_concurrent_claims if asset else 2
        results.append(out)
    return results


@router.get("", response_model=list[TaskOut])
async def list_tasks(
    scope: str = "all",  # all | mine | open_pool
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[TaskOut]:
    # Fetch tasks where current user holds an active or completed claim (for multi-editor open pool!)
    my_claims_res = await db.execute(
        select(AssetClaim.task_id, AssetClaim.status).where(
            AssetClaim.team_id == current_user.team_id,
            AssetClaim.user_id == current_user.id,
            AssetClaim.status.in_(("active", "completed")),
        )
    )
    my_claim_status: dict[int, str] = {}
    for tid, st in my_claims_res.all():
        if tid is not None:
            # Prefer 'active' if user has multiple historical records
            if my_claim_status.get(tid) != "active":
                my_claim_status[int(tid)] = st

    my_claimed_task_ids = list(my_claim_status.keys())

    stmt = select(Task).where(Task.team_id == current_user.team_id)
    if scope == "mine":
        if my_claimed_task_ids:
            stmt = stmt.where(or_(Task.assigned_to == current_user.id, Task.id.in_(my_claimed_task_ids)))
        else:
            stmt = stmt.where(Task.assigned_to == current_user.id)
    elif scope == "open_pool":
        # Open-pool tasks stay visible in the hall while concurrent seats remain (< max_concurrent_claims)!
        stmt = stmt.where(Task.task_mode == "open", Task.status.in_(("open", "in_progress")))
    elif current_user.role == UserRole.EDITOR.value:
        conds = [
            Task.assigned_to == current_user.id,
            (Task.task_mode == "open") & (Task.status.in_(("open", "in_progress"))),
        ]
        if my_claimed_task_ids:
            conds.append(Task.id.in_(my_claimed_task_ids))
        stmt = stmt.where(or_(*conds))

    stmt = stmt.order_by(Task.priority_stars.desc(), Task.created_at.desc(), Task.id.desc()).limit(100)
    tasks = (await db.execute(stmt)).scalars().all()
    enriched = await _enrich_tasks(db, list(tasks))

    if scope == "open_pool":
        # Hide tasks that THIS user is already actively working on (they live in '我的任务'),
        # while keeping tasks with remaining seats visible for OTHER editors (e.g. 1/2 -> still claimable!)
        enriched = [
            t for t in enriched
            if my_claim_status.get(t.id) != "active"
        ]
    elif scope == "mine":
        # Reflect per-editor personal status accurately when sharing an open-pool task
        for t in enriched:
            cst = my_claim_status.get(t.id)
            if cst == "active":
                t.status = "in_progress"
            elif cst == "completed":
                t.status = "submitted"
    return enriched


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    asset_res = await db.execute(
        select(Asset).where(Asset.id == payload.asset_id, Asset.team_id == current_user.team_id)
    )
    target_asset = asset_res.scalar_one_or_none()
    if target_asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联目标视频不存在")

    if payload.task_mode == "assigned":
        if payload.assigned_to is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="指派模式必须指定剪辑人员")
        assignee_res = await db.execute(
            select(User).where(
                User.id == payload.assigned_to,
                User.team_id == current_user.team_id,
                User.is_active.is_(True),
            )
        )
        if assignee_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="被指派成员不存在、已停用或不属于当前团队")

    # Automatically generate mode-specific prompts grounded in deduplicated compliance red-lines
    redlines = await load_guardrails_summary_for_prompt(db, current_user.team_id)
    prod_name = payload.product_name or target_asset.product_name or ""
    auto_prompts = generate_batch_prompts(
        target_title=target_asset.title,
        product_name=prod_name,
        production_mode=payload.production_mode,
        template_code=payload.prompt_template_code,
        count=payload.prompt_count,
        granularities=["coarse", "medium", "fine"],
        compliance_rules=redlines,
        extra_notes=payload.description,
    )

    task = Task(
        team_id=current_user.team_id,
        title=payload.title,
        description=payload.description,
        asset_id=payload.asset_id,
        task_mode=payload.task_mode,
        priority_stars=payload.priority_stars,
        production_mode=payload.production_mode,
        prompt_template_code=payload.prompt_template_code or auto_prompts[0]["template_code"],
        generated_prompts_json=auto_prompts,
        status="open",
        created_by=current_user.id,
        assigned_to=payload.assigned_to if payload.task_mode == "assigned" else None,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    enriched = await _enrich_tasks(db, [task])
    return enriched[0]


@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: int,
    payload: TaskUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    """Only admin & operator may modify tasks; others receive explicit 403 权限不足."""
    if current_user.role not in (UserRole.ADMIN.value, UserRole.OPERATOR.value):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：仅运营主管和投放运营可修改任务",
        )

    res = await db.execute(
        select(Task).where(Task.id == task_id, Task.team_id == current_user.team_id)
    )
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")

    if payload.title is not None:
        task.title = payload.title.strip()
    if payload.description is not None:
        task.description = payload.description
    if payload.priority_stars is not None:
        task.priority_stars = payload.priority_stars
    if payload.production_mode is not None:
        task.production_mode = payload.production_mode
    if payload.task_mode is not None:
        task.task_mode = payload.task_mode
        if payload.task_mode == "open":
            task.assigned_to = None
    if payload.assigned_to is not None and task.task_mode == "assigned":
        task.assigned_to = payload.assigned_to

    await db.commit()
    await db.refresh(task)
    enriched = await _enrich_tasks(db, [task])
    return enriched[0]


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Only admin & operator may delete tasks; others receive explicit 403 权限不足."""
    if current_user.role not in (UserRole.ADMIN.value, UserRole.OPERATOR.value):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：仅运营主管和投放运营可删除任务",
        )

    res = await db.execute(
        select(Task).where(Task.id == task_id, Task.team_id == current_user.team_id)
    )
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")

    await db.execute(delete(AssetClaim).where(AssetClaim.task_id == task.id))
    await db.delete(task)
    await db.commit()


@router.post("/{task_id}/claim", response_model=TaskOut)
async def claim_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    task, _ = await claim_task_with_idempotent_lock(db, task_id=task_id, user=current_user)
    enriched = await _enrich_tasks(db, [task])
    return enriched[0]


@router.post("/{task_id}/release", response_model=TaskOut)
async def release_task(
    task_id: int,
    complete: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    task = await release_task_claim(db, task_id=task_id, user=current_user, complete=complete)
    enriched = await _enrich_tasks(db, [task])
    return enriched[0]


@router.post("/{task_id}/submit-output", response_model=TaskOut)
async def submit_task_output(
    task_id: int,
    payload: TaskSubmitOutputRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    """Editor binds an uploaded finished MP4 asset to the task, submits it, and releases the claim lock."""
    task = await release_task_claim(
        db,
        task_id=task_id,
        user=current_user,
        complete=True,
        output_asset_id=payload.output_asset_id,
    )
    enriched = await _enrich_tasks(db, [task])
    return enriched[0]
