import csv
from datetime import date, datetime, timedelta, timezone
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
from app.core.storage import storage
from app.models.ad import AdDailyMetric, AdRejectLog
from app.models.asset import BannedWord
from app.services.compliance_guardrails import sync_deduplicated_guardrails_file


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
    incoming_rules: list[dict] = []
    for rec in records:
        tp = rec.get("trigger_point") or _normalize_trigger_point(rec["reject_reason"])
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
                trigger_point=tp,
                violation_time_ranges=rec.get("violation_time_ranges"),
                violation_speech=rec.get("violation_speech"),
                has_appeal=bool(rec.get("has_appeal", False)),
                reject_count=int(rec.get("reject_count", 1)),
                source=source,
            )
        )
        incoming_rules.append(
            {
                "rule_key": tp,
                "violation_time_ranges": rec.get("violation_time_ranges") or "",
                "case_analysis": rec.get("violation_speech") or rec["reject_reason"],
                "hit_count": int(rec.get("reject_count", 1)),
                "source": source,
            }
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
    guardrail_sync = await sync_deduplicated_guardrails_file(
        db=db,
        team_id=team_id,
        new_rules=incoming_rules,
    )
    return {
        "inserted_records": inserted,
        "total_team_rejects": total_rejects,
        "updated_trigger_points": updated_triggers,
        "guardrail_unique_rules": guardrail_sync["total_unique_rules"],
        "guardrail_md_url": guardrail_sync["md_url"],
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


def _advice_for_rejection(reason: str) -> str:
    if any(k in reason for k in ("疗效", "治愈", "绝对化", "承诺", "夸大")):
        return "删除疗效/治愈/时效承诺词及长病程渲染，改用客观温和日常体验描述"
    if any(k in reason for k in ("虚构", "新闻", "事件", "人物")):
        return "删除虚构地名/人物剧情与新闻播报口吻，改为真实生活场景分享"
    if any(k in reason for k in ("擦边", "低俗", "隐私", "遮挡")):
        return "使用「拒审视频一键修复」裁除违规秒数区间，替换为干净实拍或产品特写镜头"
    if any(k in reason for k in ("警示语", "审查表", "资质")):
        return "核对广审表范围并叠加清晰可读的风险警示条，确保落地页与外层素材一致"
    if any(k in reason for k in ("处理异常", "音画不同步", "声音异常", "马赛克")):
        return "直接走「拒审视频一键修复」重编为 H.264/30fps/AAC44.1kHz 并标准化音频响度"
    return "按违规秒数定位原片，删除或替换高风险口播/画面后重新提审"


def _advice_for_metric(cost: float, roi: float, ctr: float, cvr: float) -> str:
    if cost >= 500 and roi < 1.0:
        return "高消耗低ROI：优先排查人群/落地页承接，替换中后段演示与促单片段"
    if cost >= 300 and roi >= 1.5:
        return "核心正样本爆款：建议保留01号位钩子，用「固钩换身」裂变 5–10 条不同画面放量"
    if cost < 300 and roi >= 1.5:
        return "高ROI潜力样本：可适当放预算观察，或复刻同框架测试新开场"
    if ctr < 1.5 and cvr >= 2.0:
        return "低CTR高CVR：后端转化好，重点优化前 3 秒钩子画面与开头提问话术"
    if ctr >= 3.0 and cvr < 1.0:
        return "高CTR低CVR：点击好但承接弱，检查中后段卖点说服力与价格锚点"
    return "持续观察，按周期结合样本量迭代"


async def build_and_archive_daily_report(
    db: AsyncSession,
    team_id: int,
    target_date: date | None = None,
) -> dict:
    """
    Archive a full day's data (defaults to yesterday) into MinIO/NAS under:
      `team_{team_id}/daily_archive/{YYYY-MM-DD}/`
    and generate a structured UTF-8-BOM CSV report with actionable rejection & spend advice.
    """
    day = target_date or (date.today() - timedelta(days=1))
    day_str = day.isoformat()
    prefix = f"team_{team_id}/daily_archive/{day_str}"

    # 1. Fetch day's rejections
    rej_res = await db.execute(
        select(AdRejectLog)
        .where(AdRejectLog.team_id == team_id, AdRejectLog.report_date == day)
        .order_by(AdRejectLog.reviewed_at.desc().nullslast(), AdRejectLog.id.desc())
    )
    rej_rows = list(rej_res.scalars().all())

    # 2. Fetch day's core metrics
    met_res = await db.execute(
        select(AdDailyMetric)
        .where(AdDailyMetric.team_id == team_id, AdDailyMetric.stat_date == day)
        .order_by(AdDailyMetric.cost.desc())
    )
    met_rows = list(met_res.scalars().all())

    total_cost = round(sum(float(m.cost or 0) for m in met_rows), 2)
    total_revenue = round(sum(float(m.revenue or 0) for m in met_rows), 2)
    total_conv = sum(int(m.conversions or 0) for m in met_rows)
    overall_roi = round(total_revenue / total_cost, 4) if total_cost > 0 else 0.0
    total_rejects = sum(int(r.reject_count or 1) for r in rej_rows)

    # Group rejections by trigger_point for structured advice summary
    rej_by_tp: dict[str, dict] = {}
    for r in rej_rows:
        tp = r.trigger_point or _normalize_trigger_point(r.reject_reason)
        if tp not in rej_by_tp:
            rej_by_tp[tp] = {
                "trigger_point": tp,
                "reason": r.reject_reason,
                "count": 0,
                "uids": set(),
                "dcids": set(),
                "seconds": set(),
                "speeches": [],
            }
        b = rej_by_tp[tp]
        b["count"] += int(r.reject_count or 1)
        if r.account_uid:
            b["uids"].add(r.account_uid)
        if r.creative_id:
            b["dcids"].add(r.creative_id)
        if r.violation_time_ranges:
            b["seconds"].add(r.violation_time_ranges)
        if r.violation_speech and len(b["speeches"]) < 2:
            b["speeches"].append(r.violation_speech)

    top_rej_list = sorted(rej_by_tp.values(), key=lambda x: -x["count"])

    # Build structured master CSV (UTF-8-BOM so Excel opens Chinese cleanly on Windows!)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["=== 一、每日大盘概览 ===", day_str])
    writer.writerow(["统计日期", "总消耗(元)", "总成交额(元)", "总转化数", "综合ROI", "总拒审次数", "涉及拒审规则数"])
    writer.writerow([day_str, total_cost, total_revenue, total_conv, overall_roi, total_rejects, len(top_rej_list)])
    writer.writerow([])

    writer.writerow(["=== 二、拒审结构化复盘与修改建议 ==="])
    writer.writerow(["规则要点", "拒审次数", "占比", "违规秒数", "违规口播示例", "定位UID(抽样)", "定位DCID(抽样)", "可执行修改建议"])
    denom = total_rejects or 1
    structured_advice: list[dict] = []
    for item in top_rej_list:
        prob = round(item["count"] / denom, 4)
        advice = _advice_for_rejection(item["reason"])
        sec_str = "; ".join(sorted(item["seconds"])[:3])
        speech_str = " | ".join(item["speeches"])
        uid_str = ", ".join(sorted(item["uids"])[:3])
        dcid_str = ", ".join(sorted(item["dcids"])[:3])
        writer.writerow([
            item["trigger_point"],
            item["count"],
            f"{prob * 100:.1f}%",
            sec_str or "-",
            speech_str or "-",
            uid_str or "-",
            dcid_str or "-",
            advice,
        ])
        structured_advice.append(
            {
                "rule": item["trigger_point"],
                "count": item["count"],
                "probability": prob,
                "violation_seconds": sec_str,
                "advice": advice,
            }
        )
    writer.writerow([])

    writer.writerow(["=== 三、当日核心投放表现与优化建议（Top 100） ==="])
    writer.writerow(["账户UID", "创意ID", "组件ID", "组件名称", "消耗(元)", "转化数", "ROI", "CTR%", "CVR%", "优化动作建议"])
    for m in met_rows[:100]:
        advice = _advice_for_metric(float(m.cost or 0), float(m.roi or 0), float(m.ctr or 0), float(m.cvr or 0))
        writer.writerow([
            m.account_uid,
            m.creative_id,
            m.component_id,
            m.component_name or "",
            float(m.cost or 0),
            m.conversions,
            m.roi,
            m.ctr,
            m.cvr,
            advice,
        ])

    master_csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")

    # Build raw daily rejections CSV & metrics CSV for strict per-day NAS archive
    rej_buf = io.StringIO()
    rw = csv.writer(rej_buf)
    rw.writerow(["最后审核时间", "UID", "客户名称", "AID", "DCID", "组件ID", "元素类型", "违规秒数", "违规口播", "拒绝原因", "申诉"])
    for r in rej_rows:
        rw.writerow([
            r.reviewed_at.isoformat() if r.reviewed_at else day_str,
            r.account_uid,
            r.account_name or "",
            r.ad_id or "",
            r.creative_id,
            r.component_id or "",
            r.element_type or "",
            r.violation_time_ranges or "",
            r.violation_speech or "",
            r.reject_reason,
            "是" if r.has_appeal else "否",
        ])

    met_buf = io.StringIO()
    mw = csv.writer(met_buf)
    mw.writerow(["日期", "账户UID", "创意ID", "组件ID", "组件名称", "花费", "下单ROI", "目标转化量", "点击率", "目标转化率"])
    for m in met_rows:
        mw.writerow([day_str, m.account_uid, m.creative_id, m.component_id, m.component_name or "", float(m.cost or 0), m.roi, m.conversions, m.ctr, m.cvr])

    guardrails = await sync_deduplicated_guardrails_file(db, team_id)

    report_key = f"{prefix}/daily_report_{day_str}.csv"
    rej_key = f"{prefix}/rejections.csv"
    met_key = f"{prefix}/metrics.csv"
    gr_key = f"{prefix}/compliance_guardrails.md"

    storage.put_bytes(report_key, master_csv_bytes, "text/csv; charset=utf-8")
    storage.put_bytes(rej_key, ("\ufeff" + rej_buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8")
    storage.put_bytes(met_key, ("\ufeff" + met_buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8")
    storage.put_bytes(gr_key, guardrails["markdown"].encode("utf-8"), "text/markdown; charset=utf-8")

    return {
        "date": day_str,
        "archive_prefix": prefix,
        "report_key": report_key,
        "download_url": storage.generate_preview_url(report_key, expires_in=3600),
        "summary": {
            "total_cost": total_cost,
            "total_revenue": total_revenue,
            "total_conversions": total_conv,
            "overall_roi": overall_roi,
            "total_rejects": total_rejects,
            "metric_rows": len(met_rows),
            "rejection_rows": len(rej_rows),
        },
        "top_advice": structured_advice[:10],
        "csv_bytes": master_csv_bytes,
    }
