from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import BannedWord, BgmTrack, Framework
from app.models.auth import Team, User, UserRole

BUILTIN_FRAMEWORKS = [
    # 大健康 4 套
    {
        "category": "大健康",
        "name": "痛点养护型",
        "slots": {"01": "痛点场景", "02": "放大危害", "03": "抛出方案", "04": "对比优势", "05": "使用展示", "06": "改善效果", "07": "引导下单"},
        "description": "经典痛点切入，适合强症状共鸣的大健康口播与混剪",
    },
    {
        "category": "大健康",
        "name": "结果体感型",
        "slots": {"01": "效果前置", "02": "还原困扰", "03": "踩坑转折", "04": "揭秘原理", "05": "过程演示", "06": "体感对比", "07": "福利促单"},
        "description": "先把体感变化前置抓停留，再回溯困扰与原理",
    },
    {
        "category": "大健康",
        "name": "避坑科普型",
        "slots": {"01": "抛出误区", "02": "拆解危害", "03": "科普标准", "04": "正反对比", "05": "干货佐证", "06": "长期好处", "07": "建议转化"},
        "description": "专家/科普口吻建立信任，合规表达更稳妥",
    },
    {
        "category": "大健康",
        "name": "过来人分享型",
        "slots": {"01": "抛出问题", "02": "踩坑经历", "03": "拆解根源", "04": "市面短板", "05": "自用感受", "06": "长远价值", "07": "选购引导"},
        "description": "第一人称真实经历代入，降低防御心理",
    },
    # 快消品 4 套
    {
        "category": "快消品",
        "name": "痛点直给型",
        "slots": {"01": "糟心场景", "02": "踩坑罗列", "03": "核心卖点", "04": "效果对比", "05": "实测展示", "06": "性价比", "07": "福利催单"},
        "description": "直击日常糟心场景，快节奏给出核心卖点与实测",
    },
    {
        "category": "快消品",
        "name": "效果反差型",
        "slots": {"01": "反差开场", "02": "糟糕状态", "03": "踩雷经历", "04": "产品转折", "05": "对比实测", "06": "价值收益", "07": "引导下单"},
        "description": "强视觉反差抓 3 秒留存，适合高点击率测试",
    },
    {
        "category": "快消品",
        "name": "场景代入型",
        "slots": {"01": "日常场景", "02": "具体麻烦", "03": "错误方式", "04": "解决转折", "05": "操作展示", "06": "状态改善", "07": "降低门槛"},
        "description": "贴近生活日常细节，自然引出解决方案",
    },
    {
        "category": "快消品",
        "name": "福利驱动型",
        "slots": {"01": "福利钩子", "02": "活动背景", "03": "核心卖点", "04": "错过损失", "05": "品质佐证", "06": "优惠价值", "07": "限时催单"},
        "description": "促销节点与机制放量专用框架",
    },
]

DEFAULT_BANNED_WORDS = [
    ("根治", "医疗夸大", "high", "改用“日常舒缓/辅助调理”"),
    ("绝对有效", "绝对化用语", "high", "删除绝对化表述，改为真实体验描述"),
    ("100%见效", "虚假承诺", "high", "改用“多数反馈体验良好”"),
    ("国家级", "极限词", "medium", "删除违禁极限词"),
    ("秒杀全网", "绝对化用语", "medium", "改用“高性价比之选”"),
]

DEFAULT_BGM_TRACKS = [
    ("轻快科普钢琴底乐", "痛点养护", "温和信任", 180.0),
    ("悬念节拍开场鼓点", "效果反差", "紧凑抓人", 150.0),
    ("温暖生活吉他伴奏", "场景代入", "轻松治愈", 165.0),
    ("高节奏促单电子律动", "福利驱动", "紧迫转化", 140.0),
    ("专家访谈低频氛围音", "避坑科普", "专业克制", 180.0),
]


async def seed_initial_data(db: AsyncSession) -> None:
    """Idempotent seed for default team, 3 RBAC demo accounts, 8 A-G frameworks, and sample banned words."""
    team_res = await db.execute(select(Team).where(Team.code == "default"))
    team = team_res.scalar_one_or_none()
    if team is None:
        team = Team(name="默认投放团队", code="default")
        db.add(team)
        await db.flush()

    demo_users = [
        ("admin", "运营主管", UserRole.ADMIN.value, "admin123", "运营主管"),
        ("operator", "投放运营-小王", UserRole.OPERATOR.value, "operator123", "运营一组"),
        ("editor1", "剪辑师-小李", UserRole.EDITOR.value, "editor123", "运营一组"),
        ("editor2", "剪辑师-小张", UserRole.EDITOR.value, "editor123", "运营一组"),
        ("editor3", "剪辑师-小陈", UserRole.EDITOR.value, "editor123", "运营一组"),
    ]
    for username, display_name, role, raw_pwd, group_name in demo_users:
        u_res = await db.execute(select(User).where(User.username == username))
        if u_res.scalar_one_or_none() is None:
            db.add(
                User(
                    team_id=team.id,
                    username=username,
                    display_name=display_name,
                    password_hash=hash_password(raw_pwd),
                    role=role,
                    group_name=group_name,
                )
            )

    for fw in BUILTIN_FRAMEWORKS:
        f_res = await db.execute(
            select(Framework).where(
                Framework.team_id == team.id,
                Framework.category == fw["category"],
                Framework.name == fw["name"],
            )
        )
        if f_res.scalar_one_or_none() is None:
            db.add(
                Framework(
                    team_id=team.id,
                    category=fw["category"],
                    name=fw["name"],
                    slots_definition=fw["slots"],
                    description=fw["description"],
                    is_builtin=True,
                )
            )

    for term, category, severity, suggestion in DEFAULT_BANNED_WORDS:
        b_res = await db.execute(
            select(BannedWord).where(BannedWord.team_id == team.id, BannedWord.term == term)
        )
        if b_res.scalar_one_or_none() is None:
            db.add(
                BannedWord(
                    team_id=team.id,
                    term=term,
                    category=category,
                    severity=severity,
                    source="manual",
                    suggestion=suggestion,
                )
            )

    for title, video_type, mood, dur in DEFAULT_BGM_TRACKS:
        m_res = await db.execute(
            select(BgmTrack).where(BgmTrack.team_id == team.id, BgmTrack.title == title)
        )
        if m_res.scalar_one_or_none() is None:
            db.add(
                BgmTrack(
                    team_id=team.id,
                    title=title,
                    object_key=f"team_{team.id}/bgm/demo_{title}.mp3",
                    video_type=video_type,
                    mood=mood,
                    duration_sec=dur,
                    rights_verified=True,
                )
            )

    await db.commit()
