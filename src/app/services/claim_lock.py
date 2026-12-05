from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import distributed_lock
from app.models.asset import Asset
from app.models.auth import User
from app.models.task import AssetClaim, Task


async def claim_task_with_idempotent_lock(
    db: AsyncSession,
    task_id: int,
    user: User,
) -> tuple[Task, AssetClaim]:
    """
    Two-layer concurrent idempotent lock (Redis lock + PostgreSQL SELECT FOR UPDATE):
    - Prevents the same user from claiming the same source asset twice.
    - Allows up to `asset.max_concurrent_claims` (default 2) editors to work on the same source asset concurrently.
    - Blocks the 3rd+ editor with a clear 409 Conflict listing current active holders.
    """
    task_pre = await db.get(Task, task_id)
    if task_pre is None or task_pre.team_id != user.team_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")

    lock_key = f"aw:claim_lock:asset:{task_pre.asset_id}"
    async with distributed_lock(lock_key, ttl_seconds=10) as acquired:
        if not acquired:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该素材正在被其他人抢单处理中，请稍后重试",
            )

        # Row-level DB lock on the source asset ensures correctness even if Redis restarts
        asset_res = await db.execute(
            select(Asset)
            .where(Asset.id == task_pre.asset_id, Asset.team_id == user.team_id)
            .with_for_update()
        )
        asset = asset_res.scalar_one_or_none()
        if asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联素材不存在")

        task_res = await db.execute(
            select(Task)
            .where(Task.id == task_id, Task.team_id == user.team_id)
            .with_for_update()
        )
        task = task_res.scalar_one()

        if task.status not in ("open", "in_progress"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"任务当前状态为 {task.status}，无法领取",
            )
        # Only private 'assigned' tasks are restricted to a single assignee;
        # 'open' pool tasks allow up to `asset.max_concurrent_claims` (default 2) editors concurrently!
        if task.task_mode == "assigned" and task.assigned_to is not None and task.assigned_to != user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该任务已被其他成员领取或指派",
            )

        # Fetch active claims for this source asset
        active_claims_res = await db.execute(
            select(AssetClaim, User.display_name)
            .join(User, User.id == AssetClaim.user_id)
            .where(
                AssetClaim.asset_id == asset.id,
                AssetClaim.status == "active",
            )
        )
        active_rows = active_claims_res.all()

        # Idempotent check: if this user already holds an active claim on this asset
        for claim_obj, _ in active_rows:
            if claim_obj.user_id == user.id:
                if claim_obj.task_id == task.id:
                    return task, claim_obj
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="你已经正在制作该源素材，请勿重复领取",
                )

        # Enforce max concurrent claims (default 2: prevents 3rd+ duplicate work)
        if len(active_rows) >= asset.max_concurrent_claims:
            holders = "、".join(name for _, name in active_rows)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"并发幂等锁拦截：该素材最多允许 {asset.max_concurrent_claims} 人同时制作，"
                    f"当前占用人：{holders}"
                ),
            )

        claim = AssetClaim(
            team_id=user.team_id,
            asset_id=asset.id,
            task_id=task.id,
            user_id=user.id,
            status="active",
        )
        db.add(claim)
        if task.task_mode == "assigned" or task.assigned_to is None:
            task.assigned_to = user.id
        task.status = "in_progress"
        await db.commit()
        await db.refresh(task)
        await db.refresh(claim)
        return task, claim


async def release_task_claim(
    db: AsyncSession,
    task_id: int,
    user: User,
    complete: bool = False,
    output_asset_id: int | None = None,
) -> Task:
    task_res = await db.execute(
        select(Task)
        .where(Task.id == task_id, Task.team_id == user.team_id)
        .with_for_update()
    )
    task = task_res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")

    # Find active claims on this task (supports multiple editors claiming the same open-pool task)
    all_active_res = await db.execute(
        select(AssetClaim).where(
            AssetClaim.task_id == task.id,
            AssetClaim.status == "active",
        )
    )
    all_active = list(all_active_res.scalars().all())
    my_active = [c for c in all_active if c.user_id == user.id]

    if user.role != "admin" and not my_active and task.assigned_to != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能释放或提交自己的任务")

    if not my_active:
        if user.role == "admin" and all_active:
            target_claims = all_active
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"当前没有进行中的领单记录可释放或提交（任务状态：{task.status}）",
            )
    else:
        target_claims = my_active

    if output_asset_id is not None:
        out_res = await db.execute(
            select(Asset).where(Asset.id == output_asset_id, Asset.team_id == user.team_id)
        )
        if out_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="提交的成片素材不存在")
        task.output_asset_id = output_asset_id

    now = datetime.now(timezone.utc)
    target_ids = {c.id for c in target_claims}
    for claim in target_claims:
        claim.status = "completed" if complete else "released"
        claim.released_at = now

    remaining_active = [c for c in all_active if c.id not in target_ids]

    if complete:
        asset_res = await db.execute(
            select(Asset).where(Asset.id == task.asset_id).with_for_update()
        )
        asset = asset_res.scalar_one_or_none()
        if asset is not None:
            asset.usage_count += 1
        task.status = "in_progress" if remaining_active else "submitted"
    else:
        if remaining_active:
            task.status = "in_progress"
            if task.task_mode == "open":
                task.assigned_to = remaining_active[0].user_id
        else:
            task.status = "open"
            if task.task_mode == "open":
                task.assigned_to = None

    await db.commit()
    await db.refresh(task)
    return task
