# -*- coding: utf-8 -*-
"""世界状态：解析官方 worldState.php（突击 / 仲裁 / 裂隙 / 入侵）"""
import time
import requests

URL = "https://api.warframe.com/cdn/worldState.php"
HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/158.0.0.0", "Accept": "application/json"}

MISSION = {
    # 官方中文任务名（warframe-worldstate-data 中文数据 + 官方更新公告，已转简体）
    "MT_SURVIVAL": "生存",
    "MT_DEFENSE": "防御",
    "MT_MOBILE_DEFENSE": "移动防御",
    "MT_EXCAVATE": "挖掘",
    "MT_RESCUE": "救援",
    "MT_SABOTAGE": "破坏",
    "MT_CAPTURE": "捕获",
    "MT_EXTERMINATION": "歼灭",
    "MT_TERRITORY": "拦截",
    "MT_RETRIEVAL": "劫持",
    "MT_INTEL": "间谍",
    "MT_HIVE": "清巢",
    "MT_ASSAULT": "强袭",
    "MT_DISRUPTION": "中断",
    "MT_ARTIFACT": "中断",
    "MT_ASSASSINATION": "刺杀",
    "MT_ALCHEMY": "元素转换",
    "MT_ARENA": "竞技场",
    "MT_EVACUATION": "叛逃",
    "MT_PURIFY": "Infested资源回收",
    "MT_SECTOR": "黑暗地带",
    "MT_PVP": "武形秘仪",
    "MT_LANDSCAPE": "自由探索",
    "MT_VOID_CASCADE": "虚空覆涌",
    "MT_CORRUPTION": "虚空洪流",
    "MT_ENDLESS_CAPTURE": "传承种收割",
    "MT_ASCENSION": "扬升",
    "MT_CONVOY_DEFENSE": "车队",
    "MT_HELL_SCRUB": "地狱净化",
    "MT_DEFAULT": "未知",
}

_NODES = {}


def _load_nodes():
    global _NODES
    if _NODES:
        return _NODES
    try:
        import json, os
        # 优先用自动更新过的数据（%LOCALAPPDATA%\WF助手\data_nodes.json）
        cands = [
            os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_nodes.json"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_nodes.json"),
        ]
        for p in cands:
            try:
                with open(p, "r", encoding="utf-8-sig") as fp:
                    _NODES = json.load(fp)
                if _NODES:
                    break
            except Exception:
                continue
    except Exception:
        _NODES = {}
    return _NODES


def reset_cache():
    global _NODES
    _NODES = {}


def node_label(node_id):
    """节点 ID → '星球·节点名'（官方中文星球名 + 节点名）"""
    if not node_id:
        return None
    d = _load_nodes().get(node_id)
    if not d:
        return None
    planet, node = (d + ["", ""])[:2]
    if planet and node:
        return f"{planet}·{node}"
    return planet or node or None


def mission_name(code):
    """任务代码 → 名称；未知代码显示原始名（不编造）"""
    if not code:
        return "未知"
    c = str(code)
    if c in MISSION:
        return MISSION[c]
    if ("MT_" + c) in MISSION:
        return MISSION["MT_" + c]
    return c.replace("MT_", "", 1)

MODIFIER = {
    # 官方中文词缀（warframe-worldstate-data 中文数据，已转简体）
    "SORTIE_MODIFIER_HAZARD_MAGNETIC": "电磁异常",
    "SORTIE_MODIFIER_HAZARD_RADIATION": "辐射灾害",
    "SORTIE_MODIFIER_HAZARD_FIRE": "环境危害：火灾",
    "SORTIE_MODIFIER_HAZARD_COLD": "极度寒冷",
    "SORTIE_MODIFIER_HAZARD_ICE": "低温外泄",
    "SORTIE_MODIFIER_HAZARD_FOG": "浓雾",
    "SORTIE_MODIFIER_HAZARD_ELECTRICITY": "电击灾害",
    "SORTIE_MODIFIER_HAZARD_TOXIN": "毒素灾害",
    "SORTIE_MODIFIER_ARMOR": "敌人护甲强化",
    "SORTIE_MODIFIER_SHIELDS": "敌人护盾强化",
    "SORTIE_MODIFIER_EXIMUS": "卓越者大本营",
    "SORTIE_MODIFIER_LOW_ENERGY": "能量减少",
    "SORTIE_MODIFIER_ENERGY": "能量消耗",
    "SORTIE_MODIFIER_MAGNETIC": "敌人元素强化（磁力）",
    "SORTIE_MODIFIER_CORROSIVE": "敌人元素强化（腐蚀）",
    "SORTIE_MODIFIER_VIRAL": "敌人元素强化（病毒）",
    "SORTIE_MODIFIER_ELECTRICITY": "敌人元素强化（电击）",
    "SORTIE_MODIFIER_RADIATION": "敌人元素强化（辐射）",
    "SORTIE_MODIFIER_GAS": "敌人元素强化（毒气）",
    "SORTIE_MODIFIER_FIRE": "敌人元素强化（火焰）",
    "SORTIE_MODIFIER_EXPLOSION": "敌人元素强化（爆炸）",
    "SORTIE_MODIFIER_FREEZE": "敌人元素强化（冰冻）",
    "SORTIE_MODIFIER_TOXIN": "敌人元素强化（毒素）",
    "SORTIE_MODIFIER_POISON": "敌人元素强化（毒素）",
    "SORTIE_MODIFIER_IMPACT": "敌人物理强化（冲击）",
    "SORTIE_MODIFIER_SLASH": "敌人物理强化（切割）",
    "SORTIE_MODIFIER_PUNCTURE": "敌人物理强化（穿刺）",
    "SORTIE_MODIFIER_SECONDARY_ONLY": "次要武器限定",
    "SORTIE_MODIFIER_SHOTGUN_ONLY": "霰弹枪限定",
    "SORTIE_MODIFIER_SNIPER_ONLY": "狙击枪限定",
    "SORTIE_MODIFIER_RIFLE_ONLY": "突击步枪限定",
    "SORTIE_MODIFIER_MELEE_ONLY": "近战限定",
    "SORTIE_MODIFIER_BOW_ONLY": "弓箭限定",
    "SORTIE_MODIFIER_TIME_LIMIT": "时限",
    "SORTIE_MODIFIER_HYDRAULIC": "液压",
}

VOID_TIER = {
    "VoidT1": "古纪", "VoidT2": "前纪", "VoidT3": "中纪",
    "VoidT4": "后纪", "VoidT5": "安魂", "VoidT6": "全能",
}

BOSS = {
    # 官方中文（官服/国际服沿用英文头目名 + 中文称谓）
    "SORTIE_BOSS_JACKAL": "豺狼",
    "SORTIE_BOSS_VOR": "Vor 上尉",
    "SORTIE_BOSS_KRIL": "Lech Kril 中尉",
    "SORTIE_BOSS_AMBULAS": "Ambulas",
    "SORTIE_BOSS_TYL": "Tyl Regor",
    "SORTIE_BOSS_TYL_REGOR": "Tyl Regor",
    "SORTIE_BOSS_RAPTOR": "猛禽",
    "SORTIE_BOSS_LEPHANTIS": "Lephantis",
    "SORTIE_BOSS_HEK": "Vay Hek 委员",
    "SORTIE_BOSS_VAY_HEK": "Vay Hek 委员",
    "SORTIE_BOSS_KELA": "Kela De Thaym",
    "SORTIE_BOSS_KELA_DE_THAYM": "Kela De Thaym",
    "SORTIE_BOSS_ALAD": "Alad V",
    "SORTIE_BOSS_ALAD_V": "Alad V",
    "SORTIE_BOSS_NEF": "Nef Anyo",
    "SORTIE_BOSS_THE_SERGEANT": "中士",
    "SORTIE_BOSS_HYENA": "鬣狗群",
    "SORTIE_BOSS_RUK": "Sargas Ruk 将军",
    "SORTIE_BOSS_PHORID": "Phorid",
    "SORTIE_BOSS_INFALAD": "异融者 Alad V",
    "SORTIE_BOSS_CORRUPTED_VOR": "堕落 Vor",
    "SORTIE_BOSS_BOREAL": "诡文枭主",
    "SORTIE_BOSS_AMAR": "欺谋狼主",
    "SORTIE_BOSS_NIRA": "混沌蛇主",
    "SORTIE_BOSS_PAAZUL": "帕祖",
    "SORTIE_BOSS_SPRAG": "斯普拉格",
    "SORTIE_BOSS_SPRAG_AND_VEN'KRA": "斯普拉格与温克拉",
}


def _ts(v):
    """解 date 结构 → 秒"""
    try:
        return int(v["$date"]["$numberLong"]) / 1000.0
    except Exception:
        return None


def _remain(expiry_sec):
    if not expiry_sec:
        return "-"
    left = expiry_sec - time.time()
    if left <= 0:
        return "已结束"
    h = int(left // 3600)
    m = int((left % 3600) // 60)
    return f"{h}小时{m}分" if h else f"{m}分钟"


def _fmt(sec):
    if sec is None:
        return "-"
    sec = int(max(0, sec))
    h, m = sec // 3600, (sec % 3600) // 60
    if h:
        return f"{h}小时{m}分"
    if m:
        return f"{m}分钟"
    return f"{sec}秒"


def _fmt_ms(ms):
    return _fmt(ms / 1000.0)


def cycles(d):
    """开放世界周期（算法来自 warframe-worldstate-parser）"""
    now = time.time()
    out = {}

    # 希图斯（夜灵平野）：赏金到期 = 夜晚结束
    cet_exp = None
    for sm in (d.get("SyndicateMissions") or []):
        if sm.get("Tag") == "CetusSyndicate":
            cet_exp = _ts(sm.get("Expiry"))
            break
    if cet_exp:
        to_night_end = int(cet_exp) - int(now)
        day = to_night_end > 3000          # 夜晚 50 分钟
        left = (to_night_end - 3000) if day else to_night_end
        out["cetus"] = {"state": "白天" if day else "夜晚", "left": _fmt(left)}
        # 魔胎之境：与希图斯同步，Fass = 白天
        out["cambion"] = {"state": "Fass（白天）" if day else "Vome（夜晚）", "left": _fmt(left)}

    # 奥布山谷：固定循环 26分40秒（温暖 6分40秒 + 寒冷 20分）
    lstart = 1770234408  # 2026-02-04T19:46:48Z
    loop, warm = 1600000, 400000
    since = ((now - lstart) * 1000) % loop
    to_full = loop - since
    cold = loop - warm
    is_warm = to_full > cold
    to_minor = to_full if to_full < cold else to_full - cold
    out["vallis"] = {"state": "温暖" if is_warm else "寒冷", "left": _fmt_ms(to_minor)}

    # 地球（8 小时循环，前 4 小时白天）
    cyc = int(now) % 28800
    day = cyc < 14400
    left = (14400 - cyc) if day else (28800 - cyc)
    out["earth"] = {"state": "白天" if day else "黑夜", "left": _fmt(left)}
    return out


def fetch():
    r = requests.get(URL, headers=HEADERS, timeout=25)
    d = r.json()

    out = {"sortie": None, "arbitration": None, "fissures": [], "invasion": 0}

    # 突击
    sorties = d.get("Sorties") or []
    if sorties:
        s = sorties[0]
        boss = BOSS.get(s.get("Boss"), s.get("Boss", ""))
        left = _remain(_ts(s.get("Expiry")))
        missions = []
        for v in (s.get("Variants") or []):
            mt = mission_name(v.get("missionType"))
            md = MODIFIER.get(v.get("modifierType"), v.get("modifierType", ""))
            place = node_label(v.get("node"))
            label = (f"{place} {mt}" if place else mt)
            missions.append(f"{label}（{md}）")
        out["sortie"] = {"boss": boss, "left": left, "missions": missions}

    # 仲裁
    arb = d.get("Arbitration")
    if arb:
        node = node_label(arb.get("Node", "")) or arb.get("Node", "")
        mt = mission_name(arb.get("MissionType"))
        left = _remain(_ts(arb.get("Expiry")))
        out["arbitration"] = {"node": node, "mission": mt, "left": left}

    # 裂隙
    for f in (d.get("ActiveMissions") or []):
        tier = VOID_TIER.get(f.get("Modifier", ""), f.get("Modifier", ""))
        mt = mission_name(f.get("MissionType"))
        left = _remain(_ts(f.get("Expiry")))
        out["fissures"].append({"tier": tier, "mission": mt, "left": left,
                                "place": node_label(f.get("Node", "")),
                                "hard": bool(f.get("Hard"))})

    out["invasion"] = len(d.get("Invasions") or [])

    try:
        out["cycles"] = cycles(d)
    except Exception:
        out["cycles"] = {}

    # 虚空商人（Baro）
    now = time.time()
    for vt in (d.get("VoidTraders") or []):
        act = _ts(vt.get("Activation"))
        exp = _ts(vt.get("Expiry"))
        if not (act and exp):
            continue
        if now < act:
            out["void_trader"] = {"status": "即将到达", "left": _remain(act)}
        elif now < exp:
            out["void_trader"] = {"status": "已到达", "left": _remain(exp)}
    return out
