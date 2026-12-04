"""
Differentiated Prompt Templates for 'remix' (混剪) vs 'generate' (AI 生成复刻),
with multi-granularity batch generation (1-20 prompts across coarse/medium/fine levels)
that automatically injects the latest deduplicated compliance guardrails.
"""

PROMPT_TEMPLATES = [
    # === 混剪专属模板 (production_mode == "remix") ===
    {
        "code": "remix_hook_swap",
        "production_mode": "remix",
        "name": "混剪 · 固钩换身（保爆款前 3 秒，换中后段组合）",
        "description": "保留已验证高点击率的 01 号位开头片段，3–7 段组合替换中后段实拍与演示，严控同产品一致与 100s–180s 总长。",
        "slot_focus": "01固定 + 02~07多候选",
    },
    {
        "code": "remix_cross_pool_3to5",
        "production_mode": "remix",
        "name": "混剪 · 3–5 段快节奏跨池重组（同产品多画面防重）",
        "description": "从同一产品素材库自由挑选 3–5 段 20–35s 片段重组叙事（如效果前置/产品前置），配合汉明距离防重与自选 BGM。",
        "slot_focus": "3~5段自由跨池",
    },
    {
        "code": "remix_tail_anchor",
        "production_mode": "remix",
        "name": "混剪 · 固尾换前（保高转化收口，测多版痛点开头）",
        "description": "固定高 CVR 结尾促单段，批量测试多版不同人群痛点与反差开场，适合放量测前 3 秒停留。",
        "slot_focus": "前段多变 + 尾段固定",
    },
    # === AI 生成/复刻专属模板 (production_mode == "generate") ===
    {
        "code": "gen_scene_bg_replace",
        "production_mode": "generate",
        "name": "生成 · 参考视频换场景与背景（防查重限流）",
        "description": "保留参考爆款的构图节奏与口播逻辑，批量生成不同家居/户外/办公背景与光线色调指令，规避平台视觉指纹查重。",
        "slot_focus": "人物不变/场景与光影全改",
    },
    {
        "code": "gen_avatar_product_swap",
        "production_mode": "generate",
        "name": "生成 · 换人物穿搭 + 替换同品牌新品外观",
        "description": "对标参考视频分镜，细化更换出镜人物年龄/穿搭/景别及手持产品外观特写，配合同音轨对口型分段产出。",
        "slot_focus": "人物/服饰/产品特写全重绘",
    },
    {
        "code": "gen_camera_rhythm_clone",
        "production_mode": "generate",
        "name": "生成 · 运镜与分镜像素级复刻（高精细度）",
        "description": "逐段输出镜头焦距、推拉摇移、人物手势微动作、色温与风险警示条位置，直接喂给 Seedance/可灵/即梦。",
        "slot_focus": "运镜/景别/光影/合规像素级指令",
    },
]

SCENE_VARIANTS = [
    ("明亮北欧客厅自然窗光", "浅米色针织开衫", "中近景平视固定机位"),
    ("温馨暖光书房木质桌面", "藏青色休闲POLO衫", "微微俯拍45度特写切入"),
    ("清晨阳台绿植逆光柔焦", "简约白色棉麻衬衫", "缓慢前推镜头强化亲近感"),
    ("整洁现代厨房岛台实拍风", "浅灰居家卫衣", "双机位正反打切换"),
    ("柔和午后沙发居家场景", "米白马甲叠穿长袖", "手持轻微呼吸感写实运镜"),
    ("专业干净浅灰演播室柔光", "深蓝立领外套", "标准正对镜头口播景别"),
    ("公园林荫步道真实户外光", "休闲浅卡其夹克", "跟拍半身自然边走边说"),
]


def list_prompt_templates(production_mode: str | None = None) -> list[dict]:
    if production_mode:
        return [t for t in PROMPT_TEMPLATES if t["production_mode"] == production_mode]
    return list(PROMPT_TEMPLATES)


def generate_batch_prompts(
    target_title: str,
    product_name: str,
    production_mode: str,
    template_code: str | None,
    count: int,
    granularities: list[str],
    compliance_rules: list[str],
    extra_notes: str | None = None,
) -> list[dict]:
    """
    Generate 1..20 selectable prompts across requested granularities (coarse / medium / fine),
    explicitly adapted to `remix` vs `generate` and grounded in deduplicated compliance red-lines.
    """
    clamped_count = max(1, min(20, count))
    valid_grans = [g for g in granularities if g in ("coarse", "medium", "fine")] or ["coarse", "medium", "fine"]
    tpl = next((t for t in PROMPT_TEMPLATES if t["code"] == template_code), None)
    if tpl is None:
        mode_tpls = list_prompt_templates(production_mode)
        tpl = mode_tpls[0] if mode_tpls else PROMPT_TEMPLATES[0]

    prod = (product_name or "当前主力产品").strip()
    top_redlines = "；".join(compliance_rules[:3]) if compliance_rules else "严禁夸大疗效、渲染长病程、虚构事件或音画不同步"
    note_line = f"补充指令：{extra_notes.strip()}。" if extra_notes and extra_notes.strip() else ""

    results: list[dict] = []
    for idx in range(clamped_count):
        gran = valid_grans[idx % len(valid_grans)]
        scene, outfit, cam = SCENE_VARIANTS[idx % len(SCENE_VARIANTS)]
        var_no = idx + 1

        if production_mode == "remix":
            if gran == "coarse":
                text = (
                    f"【混剪-粗粒度 #{var_no}｜{tpl['name']}】围绕参考爆款《{target_title}》对【{prod}】做 3–5 段跨池重组："
                    f"保留强共鸣开场节奏，中段切入同产品实拍演示与日常场景，尾段自然引导了解；成片总长严控 1分40秒–3分钟。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )
            elif gran == "medium":
                text = (
                    f"【混剪-中粒度 #{var_no}｜{tpl['name']}】目标产品【{prod}】，严格只选同一产品素材："
                    f"第1段（20–25s）选用生活痛点共鸣镜头（避开擦边与病程年限渲染）；"
                    f"第2段（25–30s）切入产品近景开箱与核心细节展示；"
                    f"第3段（25–30s）演示真实日常使用动作与场景降阻；"
                    f"第4段（25–30s）客观总结实用价值与下单入口。搭配温和 BGM（音量压至 18%），叠加微暖滤镜与清晰警示条。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )
            else:
                text = (
                    f"【混剪-细粒度 #{var_no}｜{tpl['name']}】目标【{prod}】精细剪辑单（防平台查重+防拒审）："
                    f"1) 片段池：选 4 段不同 MD5 同产品素材（每段 25–30s，总长 110–130s，汉明距离≥3）；"
                    f"2) 画面去重：统一转码 1080×1920 30fps CFR H.264，轻度色温微调（{scene}风格调色）+ 2% 边缘微裁；"
                    f"3) 音画对齐：母音轨按 SRT 句停顿切分，音频响度标准化 -16 LUFS，杜绝音画/字幕错位；"
                    f"4) 合规贴片：底部固定清晰可读的风险警示语，严禁出现“20年/再严重/花冤枉钱/根治”等组合表达。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )
        else:
            if gran == "coarse":
                text = (
                    f"【AI生成-粗粒度 #{var_no}｜{tpl['name']}】以《{target_title}》为结构参考，为【{prod}】生成防查重复刻版："
                    f"背景替换为「{scene}」，人物改穿「{outfit}」，保持自然真诚的口播分享节奏，按 15–30s 分段生成后拼接至 100s–180s。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )
            elif gran == "medium":
                text = (
                    f"【AI生成-中粒度 #{var_no}｜{tpl['name']}】参考视频《{target_title}》复刻指令（产品：【{prod}】）："
                    f"人物：自然亲切、面容清晰无遮挡，身穿{outfit}；"
                    f"场景：替换为{scene}，景深柔和突出主体；"
                    f"镜头：{cam}，前 3 秒用生活困扰场景抓停留，中段安排双手清晰展示【{prod}】外包装与质地特写（3–5秒）；"
                    f"口型与字幕：按母音轨 SRT 逐句对齐，情绪自然克制不夸张。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )
            else:
                text = (
                    f"【AI生成-细粒度 #{var_no}｜{tpl['name']}】像素/运镜级复刻 Prompt（可直接喂给 Seedance/可灵/对口型管道）："
                    f"9:16 竖屏高清实拍质感，30fps 恒定帧率，色温 5200K 自然柔光；"
                    f"主体：真实中青年/长辈生活形象，穿{outfit}，正脸清晰无马赛克或刻意遮挡，微表情与眨眼自然；"
                    f"环境：{scene}，背景道具干净无无关品牌 Logo 与低俗元素；"
                    f"运镜与动作：{cam}，0–3s 轻微前推建立眼神交流，4–18s 配合口播自然手势，19–30s 切 45° 近景特写清晰呈现【{prod}】细节与使用演示；"
                    f"合规硬约束：画面与字幕严禁夸张前后效果对比、严禁虚构新闻/人物故事、底部预留清晰风险警示语安全区。"
                    f"{note_line}【必守合规】{top_redlines}。"
                )

        results.append(
            {
                "id": f"p_{var_no}",
                "granularity": gran,
                "granularity_label": {"coarse": "粗粒度", "medium": "中粒度", "fine": "细粒度"}[gran],
                "production_mode": production_mode,
                "template_code": tpl["code"],
                "template_name": tpl["name"],
                "scene_tag": scene,
                "prompt_text": text,
                "selected": var_no <= 3,
            }
        )
    return results
