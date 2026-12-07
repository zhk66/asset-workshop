import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.auth import User, UserRole
from app.models.workflow_v2 import Notification


async def send_feishu_webhook(title: str, content: str) -> tuple[bool, str | None]:
    """Send a concise message to Feishu group bot webhook when configured; never raise."""
    settings = get_settings()
    url = (settings.feishu_webhook_url or "").strip()
    if not url:
        return False, None
    payload = {
        "msg_type": "text",
        "content": {"text": f"【Asset Workshop】{title}\n{content}".strip()},
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(url, json=payload)
            if 200 <= resp.status_code < 300:
                return True, None
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        return False, str(exc)[:200]


async def create_and_push_notification(
    db: AsyncSession,
    team_id: int,
    recipient_ids: list[int],
    event_type: str,
    title: str,
    content: str,
    related_type: str | None = None,
    related_id: int | None = None,
) -> list[Notification]:
    """Create in-app unread notification rows for recipients and push once to Feishu webhook if enabled."""
    unique_ids = list(dict.fromkeys(rid for rid in recipient_ids if rid))
    if not unique_ids:
        return []

    feishu_sent, feishu_error = await send_feishu_webhook(title, content)
    created: list[Notification] = []
    for rid in unique_ids:
        row = Notification(
            team_id=team_id,
            recipient_id=rid,
            event_type=event_type,
            title=title[:200],
            content=content,
            related_type=related_type,
            related_id=related_id,
            is_read=False,
            feishu_sent=feishu_sent,
            feishu_error=feishu_error,
        )
        db.add(row)
        created.append(row)
    await db.flush()
    return created


async def get_team_admin_ids(db: AsyncSession, team_id: int) -> list[int]:
    res = await db.execute(
        select(User.id).where(
            User.team_id == team_id,
            User.role == UserRole.ADMIN.value,
            User.is_active.is_(True),
        )
    )
    return [r[0] for r in res.all()]
