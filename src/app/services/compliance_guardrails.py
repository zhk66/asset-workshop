from datetime import datetime, timezone
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import storage
from app.models.asset import BannedWord

# Pre-seeded high-impact implicit combination red-lines from real Tencent Ads rejection casebook screenshots
BUILTIN_CASEBOOK_GUARDRAILS = [
    {
        "rule_key": "严禁夸大或渲染疾病病程长度与顽固程度反衬产品功效",
        "category": "隐晦功效暗示",
        "severity": "high",
        "patterns": ["20年的", "10多年的", "多少年的", "再严重", "再顽固", "多厉害", "再难调", "晚期"],
        "case_analysis": "即使未出现“治愈/根治”，只要先用“20年/再严重/再顽固”渲染病程长与顽固，再接“试试它/不用愁/一盒下去就知道厉害了”，即构成暗示攻克严重疾病违规。",
        "rewrite_advice": "删除具体病程年限和“再顽固/多厉害”等程度渲染，改为客观日常养护场景描述。",
    },
    {
        "rule_key": "禁止通过否定过往治疗或花费冤枉钱的话术拔高现有产品",
        "category": "贬低对比暗示",
        "severity": "high",
        "patterns": ["花很多冤枉钱", "之前都没改善", "尝试了各种手段", "跑了很多地方都没有用"],
        "case_analysis": "通过“花冤枉钱/试了各种方法都没用”制造走投无路焦虑，再引出“试试它”，构成否定过往治疗与排他性功效承诺。",
        "rewrite_advice": "禁止贬低过往方案或夸大走投无路情绪，改为平和分享日常选用理由与便捷体验。",
    },
    {
        "rule_key": "严禁对产品效果时间与用量作出绝对化或时效承诺",
        "category": "绝对化与时效承诺",
        "severity": "high",
        "patterns": ["速度真的很快", "根本不需要多买", "一盒下去就知道厉害了", "根治", "100%见效", "绝对有效"],
        "case_analysis": "直接或变相承诺见效速度、用量或治愈率，属于腾讯广告最高发拒审原因（累计占比第一）。",
        "rewrite_advice": "删除任何见效时长/用量保证，改用“坚持日常使用体验更舒心”等合规客观表达。",
    },
    {
        "rule_key": "禁止虚构国内外事件或人物故事作为广告推广",
        "category": "虚构事件/人物",
        "severity": "high",
        "patterns": ["深圳一女子", "连夜寄了", "用后激动哭了", "模仿新闻报道"],
        "case_analysis": "以虚构人物、夸张剧情或模仿新闻播报形式带货，口播前 0–11 秒极易被审核秒拒。",
        "rewrite_advice": "禁止编造具体地名人物故事或新闻口吻，改用真实第一人称生活场景与客观产品演示。",
    },
    {
        "rule_key": "禁止画面低俗擦边、刻意遮挡人脸及音画/字幕不同步",
        "category": "画面与技术合规",
        "severity": "medium",
        "patterns": ["低俗擦边", "遮挡人脸", "音画不同步", "缺少风险警示语", "素材处理异常"],
        "case_analysis": "前 0–3 秒擦边镜头、模糊/缺失风险警示语、视频音画不同步或编码异常均会直接拒审。",
        "rewrite_advice": "画面保持正向健康；使用一键修复标准化 H.264/AAC 恒定帧率并叠加清晰风险警示条。",
    },
]


def _guardrail_keys(team_id: int) -> tuple[str, str]:
    return (
        f"team_{team_id}/knowledge/compliance_guardrails.json",
        f"team_{team_id}/knowledge/compliance_guardrails.md",
    )


async def sync_deduplicated_guardrails_file(
    db: AsyncSession,
    team_id: int,
    new_rules: list[dict] | None = None,
) -> dict:
    """
    Maintain the deduplicated compliance guardrails file in MinIO/NAS (`compliance_guardrails.json` + `.md`).
    - Strictly deduplicates by normalized `rule_key`: NEVER adds duplicate rules; only updates hit count & probability.
    - Every script generation, prompt replication, and task auto-prompt reads this file automatically.
    """
    json_key, md_key = _guardrail_keys(team_id)

    # Start with built-in casebook red-lines (deduped by rule_key)
    rules_map: dict[str, dict] = {}
    for base in BUILTIN_CASEBOOK_GUARDRAILS:
        rules_map[base["rule_key"]] = {
            **base,
            "hit_count": 0,
            "reject_probability": 0.0,
            "sample_violation_seconds": [],
            "source": "builtin_casebook",
        }

    # Merge team's live BannedWord / Tencent rejection triggers (strictly deduped by term/rule_key)
    bw_res = await db.execute(
        select(BannedWord)
        .where(BannedWord.team_id == team_id)
        .order_by(BannedWord.reject_probability.desc(), BannedWord.rejected_count.desc())
    )
    for bw in bw_res.scalars().all():
        key = bw.term.strip()
        if not key:
            continue
        if key in rules_map:
            rules_map[key]["hit_count"] = max(rules_map[key]["hit_count"], int(bw.rejected_count))
            rules_map[key]["reject_probability"] = max(
                rules_map[key]["reject_probability"], round(float(bw.reject_probability), 4)
            )
        else:
            rules_map[key] = {
                "rule_key": key,
                "category": bw.category,
                "severity": bw.severity,
                "patterns": [key],
                "case_analysis": f"来源于平台拒审/词库沉淀（累计触发 {bw.rejected_count} 次，拒审占比 {bw.reject_probability * 100:.1f}%）。",
                "rewrite_advice": bw.suggestion or "请在口播台词与视频画面中严格规避该表述。",
                "hit_count": int(bw.rejected_count),
                "reject_probability": round(float(bw.reject_probability), 4),
                "sample_violation_seconds": [],
                "source": bw.source,
            }

    # Merge any incoming newly extracted rules (strictly deduped: never duplicate existing rule_key!)
    added_new_count = 0
    for nr in new_rules or []:
        rk = str(nr.get("rule_key") or "").strip()
        if not rk:
            continue
        sec_sample = str(nr.get("violation_time_ranges") or "").strip()
        if rk in rules_map:
            rules_map[rk]["hit_count"] = int(rules_map[rk].get("hit_count", 0)) + int(nr.get("hit_count", 1))
            if sec_sample and sec_sample not in rules_map[rk]["sample_violation_seconds"]:
                rules_map[rk]["sample_violation_seconds"] = (
                    rules_map[rk]["sample_violation_seconds"] + [sec_sample]
                )[:5]
        else:
            added_new_count += 1
            rules_map[rk] = {
                "rule_key": rk,
                "category": nr.get("category") or "腾讯广告拒审点",
                "severity": nr.get("severity") or "high",
                "patterns": nr.get("patterns") or [rk],
                "case_analysis": nr.get("case_analysis") or f"历史拒审触发点：{rk}",
                "rewrite_advice": nr.get("rewrite_advice") or "生成口播与视频画面时严格规避该触发点。",
                "hit_count": int(nr.get("hit_count", 1)),
                "reject_probability": float(nr.get("reject_probability", 0.0)),
                "sample_violation_seconds": [sec_sample] if sec_sample else [],
                "source": nr.get("source") or "tencent_reject",
            }

    sorted_rules = sorted(
        rules_map.values(),
        key=lambda r: (
            0 if r.get("severity") == "high" else 1,
            -float(r.get("reject_probability", 0.0)),
            -int(r.get("hit_count", 0)),
        ),
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "team_id": team_id,
        "updated_at": now_iso,
        "total_unique_rules": len(sorted_rules),
        "rules": sorted_rules,
    }

    md_lines = [
        f"# 生成视频与脚本必读合规红线（自动去重同步 · 共 {len(sorted_rules)} 条）",
        f"> 最后更新：{now_iso}（所有生成提示词、脚本改写与视频复刻均自动读取本文件）",
        "",
    ]
    for idx, r in enumerate(sorted_rules, start=1):
        prob_str = f" | 拒审占比 {r['reject_probability'] * 100:.1f}%" if r["reject_probability"] > 0 else ""
        sec_str = f" | 高发违规秒数：{', '.join(r['sample_violation_seconds'])}" if r["sample_violation_seconds"] else ""
        md_lines.append(f"## {idx}. [{r['category']}] {r['rule_key']}{prob_str}{sec_str}")
        md_lines.append(f"- **高危词/组合模式**：{', '.join(r['patterns'][:8])}")
        md_lines.append(f"- **违规解析**：{r['case_analysis']}")
        md_lines.append(f"- **避坑与改写要求**：{r['rewrite_advice']}")
        md_lines.append("")

    md_text = "\n".join(md_lines)
    storage.put_bytes(json_key, json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"), "application/json")
    storage.put_bytes(md_key, md_text.encode("utf-8"), "text/markdown; charset=utf-8")

    return {
        "json_key": json_key,
        "md_key": md_key,
        "json_url": storage.generate_preview_url(json_key),
        "md_url": storage.generate_preview_url(md_key),
        "total_unique_rules": len(sorted_rules),
        "added_new_count": added_new_count,
        "markdown": md_text,
        "rules": sorted_rules,
    }


async def load_guardrails_summary_for_prompt(db: AsyncSession, team_id: int, top_n: int = 8) -> list[str]:
    """Return top deduplicated compliance constraints to inject directly into every generated video/script prompt."""
    synced = await sync_deduplicated_guardrails_file(db, team_id)
    lines = []
    for r in synced["rules"][:top_n]:
        lines.append(f"禁踩红线：{r['rule_key']}（{r['rewrite_advice']}）")
    return lines
