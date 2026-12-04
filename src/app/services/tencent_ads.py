import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.ad import AdDailyMetric, AdRejectLog
from app.models.asset import BannedWord


def _clean_id(val: str | None) -> str:
    """Convert Excel scientific notation (e.g. '1.4814641778E10') to exact integer string."""
    if val is None:
        return ""
    s = str(val).strip()
    if not s or s == "-":
        return ""
    try:
        if "e" in s.lower() or s.endswith(".0"):
            return str(int(Decimal(s)))
    except Exception:
        pass
    return s


def _parse_float(val: str | None) -> float:
    if val is None:
        return 0.0
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s or s == "-":
        return 0.0
    try:
        return float(s)
    except Exception:
        return 0.0


def _parse_int(val: str | None) -> int:
    return int(round(_parse_float(val)))


def _normalize_trigger_point(reason: str) -> str:
    """Distill a verbose Tencent Ads rejection message into a clean trigger label for probability stats."""
    cleaned = re.sub(r"https?://\S+", "", reason)
    cleaned = re.sub(r"[，,。；;：:]\s*(请修改|请删改|请重新上传.*|规则.*|避免误导用户.*)$", "", cleaned).strip()
    cleaned = cleaned.rstrip("，,。；;：: ")
    return cleaned[:100] if cleaned else reason[:100]


def _unpack_reasons(raw_reason: str) -> list[str]:
    s = (raw_reason or "").strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(item).strip() for item in arr if str(item).strip()]
        except Exception:
            pass
    return [s]


def parse_tencent_reject_xlsx(file_bytes: bytes) -> list[dict]:
    """
    Parse Tencent Ads governance rejection XLSX (`计量治理明细数据_*.xlsx`).
    Strictly keeps ONLY the core locating IDs, reason, and timestamp (drops all 11 red-boxed noise columns).
    """
    ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("a:si", ns):
                strings.append("".join(t.text or "" for t in si.findall(".//a:t", ns)))

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet"))
            if not sheets:
                return []
            sheet_name = sheets[0]

        sheet = ET.fromstring(zf.read(sheet_name))
        rows_raw: list[list[str]] = []
        for row in sheet.findall(".//a:sheetData/a:row", ns):
            vals: list[str] = []
            for c in row.findall("a:c", ns):
                t = c.attrib.get("t")
                v = c.find("a:v", ns)
                is_el = c.find("a:is", ns)
                if t == "s" and v is not None and v.text is not None:
                    vals.append(strings[int(v.text)])
                elif t == "inlineStr" and is_el is not None:
                    vals.append("".join(x.text or "" for x in is_el.findall(".//a:t", ns)))
                elif v is not None and v.text is not None:
                    vals.append(v.text)
                else:
                    vals.append("")
            rows_raw.append(vals)

    if len(rows_raw) < 2:
        return []

    header = [h.strip() for h in rows_raw[0]]
    col_idx = {name: i for i, name in enumerate(header)}

    def _get(row: list[str], *names: str) -> str:
        for n in names:
            idx = col_idx.get(n)
            if idx is not None and idx < len(row):
                return row[idx].strip()
        return ""

    records: list[dict] = []
    for row in rows_raw[1:]:
        uid = _clean_id(_get(row, "UID", "账户ID"))
        aid = _clean_id(_get(row, "AID", "广告ID"))
        dcid = _clean_id(_get(row, "DCID", "创意ID"))
        comp_id = _clean_id(_get(row, "组件ID", "创意组件ID"))
        customer = _get(row, "客户名称", "账户名称")
        el_type = _get(row, "元素类型")
        reviewed_str = _get(row, "最后审核时间", "审核时间")
        appeal_str = _get(row, "是否有申诉记录")
        raw_reason = _get(row, "拒绝原因", "拒审原因")

        reasons = _unpack_reasons(raw_reason)
        if not reasons or not (dcid or comp_id or uid):
            continue

        reviewed_at: datetime | None = None
        report_dt = date.today()
        if reviewed_str:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    dt_naive = datetime.strptime(reviewed_str, fmt)
                    reviewed_at = dt_naive.replace(tzinfo=timezone.utc)
                    report_dt = dt_naive.date()
                    break
                except ValueError:
                    continue

        for reason in reasons:
            records.append(
                {
                    "account_uid": uid,
                    "account_name": customer or None,
                    "ad_id": aid or None,
                    "creative_id": dcid or comp_id or "UNKNOWN",
                    "component_id": comp_id or None,
                    "element_type": el_type or None,
                    "reviewed_at": reviewed_at,
                    "report_date": report_dt,
                    "reject_reason": reason,
                    "trigger_point": _normalize_trigger_point(reason),
                    "has_appeal": appeal_str in ("是", "true", "True", "1"),
                }
            )
    return records


async def sync_rejection_records_and_update_probs(
    db: AsyncSession,
    team_id: int,
    records: list[dict],
    source: str = "xlsx_import",
) -> dict:
    """Insert streamlined rejection rows and recalculate dynamic rejection probability per trigger point."""
    inserted = 0
    for rec in records:
        db.add(
            AdRejectLog(
                team_id=team_id,
                account_uid=rec["account_uid"],
                account_name=rec.get("account_name"),
                ad_id=rec.get("ad_id"),
                creative_id=rec["creative_id"],
                component_id=rec.get("component_id"),
                element_type=rec.get("element_type"),
                reviewed_at=rec.get("reviewed_at"),
                report_date=rec["report_date"],
                reject_reason=rec["reject_reason"],
                trigger_point=rec.get("trigger_point") or _normalize_trigger_point(rec["reject_reason"]),
                has_appeal=bool(rec.get("has_appeal", False)),
                reject_count=int(rec.get("reject_count", 1)),
                source=source,
            )
        )
        inserted += 1

    await db.flush()

    # Recompute trigger-point frequencies and sync top rejection triggers into BannedWord
    agg_res = await db.execute(
        select(
            AdRejectLog.trigger_point,
            func.sum(AdRejectLog.reject_count).label("cnt"),
        )
        .where(AdRejectLog.team_id == team_id, AdRejectLog.trigger_point.is_not(None))
        .group_by(AdRejectLog.trigger_point)
        .order_by(func.sum(AdRejectLog.reject_count).desc())
    )
    rows = agg_res.all()
    total_rejects = sum(int(r.cnt or 0) for r in rows) or 1

    updated_triggers = 0
    for r in rows[:50]:
        tp = (r.trigger_point or "").strip()
        if not tp:
            continue
        cnt = int(r.cnt or 0)
        prob = round(cnt / total_rejects, 4)
        bw_res = await db.execute(
            select(BannedWord).where(BannedWord.team_id == team_id, BannedWord.term == tp)
        )
        bw = bw_res.scalar_one_or_none()
        if bw is None:
            db.add(
                BannedWord(
                    team_id=team_id,
                    term=tp,
                    category="腾讯广告拒审点",
                    severity="high" if prob >= 0.05 else "medium",
                    source="tencent_reject",
                    suggestion="高发拒审点，请在脚本和画面中规避",
                    submitted_count=total_rejects,
                    rejected_count=cnt,
                    reject_probability=prob,
                )
            )
        else:
            bw.submitted_count = total_rejects
            bw.rejected_count = cnt
            bw.reject_probability = prob
        updated_triggers += 1

    await db.commit()
    return {
        "inserted_records": inserted,
        "total_team_rejects": total_rejects,
        "updated_trigger_points": updated_triggers,
    }


async def import_tencent_metrics_csv(
    db: AsyncSession,
    team_id: int,
    file_bytes: bytes,
    max_rows: int | None = None,
) -> dict:
    """
    Streamlined parser for Tencent Ads creative-component CSV (`【新版】工作台报表-创意组件-*.csv`).
    Extracts ONLY core metrics (date, account_uid, component_id, creative_id, name, cost, ROI, conversions, CTR, CVR).
    Uses batched PostgreSQL ON CONFLICT DO UPDATE for idempotent, high-speed imports.
    """
    text_content: str | None = None
    for enc in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            text_content = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text_content is None:
        raise ValueError("无法识别 CSV 文件编码，请导出为 UTF-8 或 GBK CSV")

    reader = csv.DictReader(io.StringIO(text_content))
    if not reader.fieldnames:
        return {"imported_rows": 0, "skipped_rows": 0}

    # Deduplicate within the same CSV payload before batch upsert
    dedup_map: dict[tuple, dict] = {}
    skipped = 0
    processed = 0

    for row in reader:
        if max_rows is not None and processed >= max_rows:
            break
        processed += 1

        date_str = (row.get("日期") or row.get("统计日期") or "").strip()
        uid = _clean_id(row.get("账户ID") or row.get("UID"))
        comp_id = _clean_id(row.get("创意组件ID") or row.get("组件ID"))
        dcid = _clean_id(row.get("创意ID") or row.get("DCID"))
        ad_id = _clean_id(row.get("广告ID") or row.get("AID"))
        comp_name = (row.get("创意组件名称") or row.get("素材名称") or "").strip()

        if not date_str or not uid or not (comp_id or dcid):
            skipped += 1
            continue

        try:
            stat_dt = date.fromisoformat(date_str[:10])
        except ValueError:
            skipped += 1
            continue

        cost = round(_parse_float(row.get("花费") or row.get("消耗")), 2)
        roi = round(_parse_float(row.get("下单ROI") or row.get("ROI")), 4)
        conversions = _parse_int(row.get("目标转化量") or row.get("转化量") or row.get("下单次数"))
        revenue = round(_parse_float(row.get("下单金额") or row.get("成交金额")), 2)
        impressions = _parse_int(row.get("曝光次数") or row.get("曝光量"))
        ctr = round(_parse_float(row.get("点击率")), 4)
        cvr = round(_parse_float(row.get("目标转化率") or row.get("转化率")), 4)
        clicks = int(round(impressions * ctr / 100.0)) if impressions > 0 and ctr > 0 else 0

        key = (team_id, uid, comp_id, dcid, stat_dt)
        dedup_map[key] = {
            "team_id": team_id,
            "account_uid": uid,
            "ad_id": ad_id or None,
            "creative_id": dcid,
            "component_id": comp_id,
            "component_name": comp_name[:200] if comp_name else None,
            "stat_date": stat_dt,
            "impressions": impressions,
            "clicks": clicks,
            "conversions": conversions,
            "cost": cost,
            "revenue": revenue,
            "ctr": ctr,
            "cvr": cvr,
            "roi": roi,
            "three_sec_retention": 0.0,
        }

    records = list(dedup_map.values())
    chunk_size = 500
    for i in range(0, len(records), chunk_size):
        chunk = records[i : i + chunk_size]
        stmt = pg_insert(AdDailyMetric).values(chunk)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_ad_daily_team_uid_comp_dcid_date",
            set_={
                "ad_id": stmt.excluded.ad_id,
                "component_name": stmt.excluded.component_name,
                "impressions": stmt.excluded.impressions,
                "clicks": stmt.excluded.clicks,
                "conversions": stmt.excluded.conversions,
                "cost": stmt.excluded.cost,
                "revenue": stmt.excluded.revenue,
                "ctr": stmt.excluded.ctr,
                "cvr": stmt.excluded.cvr,
                "roi": stmt.excluded.roi,
            },
        )
        await db.execute(stmt)

    await db.commit()
    return {
        "imported_rows": len(records),
        "skipped_rows": skipped,
    }


def verify_tencent_webhook_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Official Tencent Ads Webhook signature rule: sha1(post_body + secret)."""
    expected = hashlib.sha1(raw_body + secret.encode("utf-8")).hexdigest()
    return hmac.compare_digest(expected.lower(), (signature or "").strip().lower())


async def poll_tencent_v3_review_results(
    account_id: str,
    dynamic_creative_ids: list[str],
) -> dict:
    """
    Ready-to-use Tencent Ads Marketing API v3.0 client for `/v3.0/dynamic_creative_review_results/get`.
    Once `TENCENT_ADS_ACCESS_TOKEN` is configured in `.env`, this pulls live rejection details.
    """
    settings = get_settings()
    if not settings.tencent_ads_access_token:
        return {
            "configured": False,
            "message": "尚未配置 TENCENT_ADS_ACCESS_TOKEN，当前处于离线/导入模式；填好凭证后即可 5 分钟自动轮询。",
            "items": [],
        }

    params = {
        "access_token": settings.tencent_ads_access_token,
        "account_id": account_id,
        "dynamic_creative_id_list": json.dumps([int(x) for x in dynamic_creative_ids if x.isdigit()]),
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get("https://api.e.qq.com/v3.0/dynamic_creative_review_results/get", params=params)
        resp.raise_for_status()
        data = resp.json()
        return {"configured": True, "raw": data, "items": data.get("data", {}).get("list", [])}
