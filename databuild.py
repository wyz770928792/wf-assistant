# -*- coding: utf-8 -*-
"""文库数据构建与自动更新

数据源（全部公开、无需登录）：
- 官方中文名导出：calamity-inc/warframe-public-export（GitHub / jsDelivr 镜像）
- 物品库 / i18n 中文描述：npm @wfcd/items
- 官方掉落表：WFCD/warframe-drop-data（遗物、赏金、任务奖励）
- 节点表：WFCD/warframe-worldstate-data

输出到 %LOCALAPPDATA%\\WF助手\\（优先于程序自带数据）
"""
import io
import json
import os
import re
import tarfile
import time

import requests

UA = {"User-Agent": "WF-Assistant/1.3 (+https://github.com/wyz770928792/wf-assistant)"}
NPM_ITEMS = "https://registry.npmjs.org/@wfcd/items"
DD_SOURCES = [
    "https://raw.githubusercontent.com/WFCD/warframe-drop-data/main/data/",
    "https://cdn.jsdelivr.net/gh/WFCD/warframe-drop-data@main/data/",
    "https://fastly.jsdelivr.net/gh/WFCD/warframe-drop-data@main/data/",
    "https://gcore.jsdelivr.net/gh/WFCD/warframe-drop-data@main/data/",
]
WD_SOURCES = [
    "https://raw.githubusercontent.com/WFCD/warframe-worldstate-data/master/data/",
    "https://cdn.jsdelivr.net/gh/WFCD/warframe-worldstate-data@master/data/",
    "https://fastly.jsdelivr.net/gh/WFCD/warframe-worldstate-data@master/data/",
]

QUALITIES = ["Intact", "Exceptional", "Flawless", "Radiant"]
TIER_ZH = {"Lith": "古纪", "Meso": "前纪", "Neo": "中纪", "Axi": "后纪", "Requiem": "安魂"}
PLANET_ZH = {
    "Mercury": "水星", "Venus": "金星", "Earth": "地球", "Mars": "火星",
    "Jupiter": "木星", "Saturn": "土星", "Uranus": "天王星", "Neptune": "海王星",
    "Pluto": "冥王星", "Ceres": "谷神星", "Eris": "阋神星", "Sedna": "赛德娜",
    "Europa": "欧罗巴", "Lua": "月球", "Deimos": "火卫二", "Void": "虚空",
    "Phobos": "火卫一", "Zariman": "扎里曼号",
    "Höllvania": "霍瓦尼亚", "Hollvania": "霍瓦尼亚",
    "Kuva Fortress": "赤毒要塞", "Duviri": "双衍王境", "Fornax": "熔城",
    "Perita": "佩里塔", "Tau": "陶",
    "Eris Mortem": "阋神星", "Sanctuary": "圣殿",
    "Dark Refractory, Deimos": "火卫二·Dark Refractory",
    "Veil Proxima": "面纱比邻星域", "Earth Proxima": "地球比邻星域",
    "Venus Proxima": "金星比邻星域", "Saturn Proxima": "土星比邻星域",
    "Neptune Proxima": "海王星比邻星域", "Pluto Proxima": "冥王星比邻星域",
}
# 官方中文任务类型（来自 warframe-worldstate-data 中文数据 + 官方更新公告）
MODE_ZH = {
    "Survival": "生存", "Capture": "捕获", "Defense": "防御", "Interception": "拦截",
    "Excavation": "挖掘", "Spy": "间谍", "Exterminate": "歼灭", "Sabotage": "破坏",
    "Mobile Defense": "移动防御", "Hijack": "劫持", "Disruption": "中断",
    "Defection": "叛逃", "Assassination": "刺杀", "Rescue": "救援",
    "Arena": "竞技场", "Void Cascade": "虚空覆涌", "Alchemy": "元素转换",
    "Mirror Defense": "镜像防御", "Hive": "清巢", "Pursuit": "追击",
    "Rush": "突袭", "Landscape": "自由探索", "Void Flood": "虚空洪流",
    "Assault": "强袭", "Infested Salvage": "Infested资源回收", "Conclave": "武形秘仪",
    "Sanctuary Onslaught": "圣殿突袭", "Skirmish": "前哨战", "The Circuit": "无尽回廊",
    "Void Armageddon": "虚空决战", "Shrine Defense": "祈运坛防御",
    "Ascension": "扬升", "Convoy": "车队", "Legacyte Harvest": "传承种收割",
    "The Perita Rebellion": "佩里塔叛乱", "Follie's Hunt": "Follie 的狩猎",
    "Caches": "藏匿物", "Normal": "普通", "Hard": "钢铁之路",
    "Mayhem": "Mayhem", "Racket": "Racket",
}

MARK = ".data_updated"


def out_dir():
    d = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _app_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _get(url, timeout=60):
    try:
        r = requests.get(url, timeout=timeout, headers=UA)
        if r.status_code == 200 and len(r.content) > 100:
            return r.content
    except Exception:
        pass
    return None


def _get_multi(sources):
    for u in sources:
        b = _get(u, timeout=60)
        if b:
            return b
    return None


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _local_or_bundled(fn):
    for p in [os.path.join(out_dir(), fn), os.path.join(_app_dir(), fn)]:
        d = _load_json(p)
        if d:
            return d
    return None


# ---------------- 1) npm 物品包 ----------------
_TAR_CACHE = {"bytes": None}


def _items_pkg():
    """下载 @wfcd/items 包（同一次运行只下载一次）"""
    if _TAR_CACHE["bytes"]:
        try:
            return tarfile.open(fileobj=io.BytesIO(_TAR_CACHE["bytes"]), mode="r:gz")
        except Exception:
            _TAR_CACHE["bytes"] = None
    raw = _get(NPM_ITEMS)
    if not raw:
        return None
    try:
        meta = json.loads(raw.decode("utf-8"))
        latest = meta["dist-tags"]["latest"]
        tb = _get(meta["versions"][latest]["dist"]["tarball"], timeout=600)
        if not tb:
            return None
        _TAR_CACHE["bytes"] = tb
        return tarfile.open(fileobj=io.BytesIO(tb), mode="r:gz")
    except Exception:
        return None


def _tar_json(tf, name):
    """从 tar 里按文件名取 json"""
    for n in tf.getnames():
        if n.endswith("/data/json/" + name):
            try:
                return json.loads(tf.extractfile(n).read().decode("utf-8"))
            except Exception:
                return None
    return None


def build_wiki(progress=None):
    """重建 data_wiki.json + data_en2zh.json"""
    if progress:
        progress("下载 @wfcd/items（约 10MB）…")
    tf = _items_pkg()
    if tf is None:
        return False
    zh = _local_or_bundled("data_zh.json") or {}
    i18n_zh = {}
    for n in tf.getnames():
        if n.endswith("/data/json/i18n/zh.json"):
            try:
                i18n_zh = json.loads(tf.extractfile(n).read().decode("utf-8"))
                break
            except Exception:
                pass
    FILES = ["Warframes.json", "Primary.json", "Secondary.json", "Melee.json",
             "Arch-Gun.json", "Arch-Melee.json", "Archwing.json", "Mods.json",
             "Arcanes.json", "Resources.json", "Gear.json", "Pets.json",
             "Sentinels.json", "SentinelWeapons.json", "Components.json", "Relics.json"]
    TYPE_ZH = {
        "Warframe": "战甲", "Warframe Mod": "战甲 Mod", "Primary Mod": "主武器 Mod",
        "Secondary Mod": "副武器 Mod", "Melee Mod": "近战 Mod", "Aura Mod": "光环 Mod",
        "Stance Mod": "架式 Mod", "Augment Mod": "强化 Mod", "Rifle": "步枪",
        "Shotgun": "霰弹枪", "Pistol": "手枪", "Bow": "弓", "Sniper": "狙击枪",
        "Staff": "长棍", "Sword": "剑", "Dagger": "匕首", "Polearm": "长柄武器",
        "Heavy Blade": "巨刃", "Glaive": "投掷武器", "Whip": "鞭", "Claws": "爪",
        "Fist": "拳套", "Sparring": "拳套", "Tonfa": "拐刃", "Warfan": "战扇",
        "Hammer": "巨锤", "Machete": "砍刀", "Rapier": "刺剑", "Nunchaku": "双节棍",
        "Gunblade": "枪刃", "Blade and Whip": "剑鞭", "Sword and Shield": "剑盾",
        "Dual Swords": "双剑", "Dual Daggers": "双匕首", "Dual Pistols": "双持手枪",
        "Thrown": "投掷", "Arch-Gun": "空战主武器", "Arch-Melee": "空战近战",
        "Archwing": "空战翅膀", "Sentinel": "守护", "Sentinel Weapon": "守护武器",
        "Kubrow": "库狛", "Kavat": "库娃", "MOA": "恐鸟", "Resource": "资源",
        "Gem": "宝石", "Arcane": "赋能", "Secondary Arcane": "副武器赋能",
        "Warframe Arcane": "战甲赋能", "Melee Arcane": "近战赋能",
        "Gear": "道具", "Relic": "遗物", "Prime Relic": "Prime 遗物",
    }
    POL_ZH = {"madurai": "Madurai", "vazarin": "Vazarin", "naramon": "Naramon",
              "zenurik": "Zenurik", "unairu": "Unairu", "penjaga": "Penjaga",
              "umbra": "Umbra", "aura": "光环"}
    DMG_ZH = {"impact": "冲击", "puncture": "穿刺", "slash": "切割", "heat": "火焰",
              "cold": "冰冻", "electricity": "电击", "toxin": "毒素", "blast": "爆炸",
              "corrosive": "腐蚀", "gas": "毒气", "magnetic": "磁力", "radiation": "辐射",
              "viral": "病毒", "true": "真实"}

    def clean(s, n=400):
        if not s:
            return ""
        return re.sub(r"\s+", " ", str(s)).strip()[:n]

    def weapon_stats(it):
        s = {}
        dmg = it.get("damage")
        if isinstance(dmg, dict):
            parts = [(k, v) for k, v in dmg.items() if isinstance(v, (int, float)) and v]
            parts.sort(key=lambda x: -x[1])
            if parts:
                s["伤害"] = "、".join(f"{DMG_ZH.get(k, k)} {v}" for k, v in parts[:5])
        elif isinstance(dmg, (int, float)):
            s["伤害"] = dmg
        for k, label in [("criticalChance", "暴击率"), ("criticalMultiplier", "暴击倍率"),
                         ("statusChance", "触发几率"), ("fireRate", "射速"),
                         ("reloadTime", "装填"), ("magazineSize", "弹匣"),
                         ("accuracy", "精准"), ("noise", "噪音")]:
            v = it.get(k)
            if isinstance(v, (int, float)):
                s[label] = round(v, 2) if isinstance(v, float) else v
        pol = it.get("polarities") or []
        if pol:
            s["极性"] = "、".join(POL_ZH.get(p, p) for p in pol)
        return s

    cn_name = dict(zh)
    for un, v in (i18n_zh or {}).items():
        if isinstance(v, dict) and v.get("name"):
            cn_name.setdefault(un, v["name"])
    items = []
    for fn in FILES:
        data = _tar_json(tf, fn)
        if not isinstance(data, list):
            continue
        cat = fn.replace(".json", "")
        for it in data:
            if not isinstance(it, dict) or not it.get("uniqueName") or not it.get("name"):
                continue
            un = it["uniqueName"]
            i18 = i18n_zh.get(un) or {}
            rec = {"u": un, "n": it["name"], "z": i18.get("name") or cn_name.get(un) or "",
                   "t": TYPE_ZH.get(it.get("type"), it.get("type") or ""), "c": cat}
            if it.get("masteryReq") is not None:
                rec["m"] = it["masteryReq"]
            desc = clean(i18.get("description")) or clean(it.get("description"))
            if desc:
                rec["d"] = desc
            s = {}
            if cat == "Warframes":
                for k, label in [("health", "生命"), ("shield", "护盾"), ("armor", "护甲"),
                                 ("power", "能量"), ("sprintSpeed", "冲刺")]:
                    v = it.get(k)
                    if isinstance(v, (int, float)):
                        s[label] = v
                ab = i18.get("abilities") or []
                if ab:
                    s["技能"] = "、".join(a.get("abilityName") or "" for a in ab if a.get("abilityName"))
                    ab_desc = [f"{a.get('abilityName')}：{clean(a.get('description'), 90)}"
                               for a in ab[:4] if a.get("abilityName")]
                    if ab_desc:
                        s["技能说明"] = "\n".join(ab_desc)
                pas = i18.get("passiveDescription")
                if pas:
                    s["被动"] = clean(pas, 140)
            elif cat in ("Primary", "Secondary", "Melee", "Arch-Gun", "Arch-Melee",
                         "Archwing", "SentinelWeapons", "Sentinels", "Pets"):
                s = weapon_stats(it)
            elif cat in ("Mods", "Arcanes"):
                for k, label in [("polarity", "极性"), ("rarity", "稀有度"),
                                 ("baseDrain", "基础消耗"), ("compatName", "适用")]:
                    v = it.get(k)
                    if v:
                        s[label] = POL_ZH.get(str(v).lower(), v) if k == "polarity" else v
                ls_i18 = i18.get("levelStats") or []
                ls_en = it.get("levelStats") or []
                src = ls_i18 if ls_i18 else ls_en
                if src and isinstance(src[-1], dict):
                    st = src[-1].get("stats") or []
                    if st:
                        s["满级效果"] = clean(st[0], 200)
                        if len(src) > 1:
                            s["最高等级"] = len(src) - 1
            if s:
                rec["s"] = s
            dr = it.get("drops") or []
            if dr:
                rec["dr"] = [[d.get("location"), d.get("chance")] for d in dr[:10]]
            cp = []
            for c in (it.get("components") or [])[:8]:
                cun = c.get("uniqueName") or ""
                cname = cn_name.get(cun) or c.get("name") or cun.rsplit("/", 1)[-1]
                if cname:
                    cp.append([cname, c.get("itemCount")])
            if cp:
                rec["cp"] = cp
            if it.get("tradable"):
                rec["tr"] = True
            if it.get("ducats"):
                rec["dc"] = it["ducats"]
            if it.get("marketCost"):
                rec["mk"] = it["marketCost"]
            if it.get("buildPrice"):
                rec["bp"] = it["buildPrice"]
            if it.get("wikiaUrl"):
                rec["w"] = it["wikiaUrl"]
            WIKI_EXTRA = {"Axi Relic": "后纪遗物", "Lith Relic": "古纪遗物",
                          "Meso Relic": "前纪遗物", "Neo Relic": "中纪遗物",
                          "Requiem Relic": "安魂遗物", "Void Relic": "虚空遗物"}
            if WIKI_EXTRA.get(rec.get("z") or ""):
                rec["z"] = WIKI_EXTRA[rec["z"]]
            if not rec.get("z"):
                rec["z"] = WIKI_EXTRA.get(rec.get("n") or "", "")
            if not rec.get("z"):
                continue   # 没有中文名的内部条目（组件/套装隐藏项）不收录
            items.append(rec)
    if not items:
        return False
    d = out_dir()
    with open(os.path.join(d, "data_wiki.json"), "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False)
    # 英文→中文对照（合并旧表，避免覆盖后大幅减少条目）
    en2zh = dict(_local_or_bundled("data_en2zh.json") or {})
    for it in items:
        if it.get("n") and it.get("z") and it["n"] != it["z"]:
            en2zh.setdefault(it["n"], it["z"])
    # 用最新中文名表补一层
    for un, z in (cn_name or {}).items():
        pass
    with open(os.path.join(d, "data_en2zh.json"), "w", encoding="utf-8") as f:
        json.dump(en2zh, f, ensure_ascii=False)
    if progress:
        progress(f"百科已更新：{len(items)} 条物品、{len(en2zh)} 条英中对照")
    return True


def build_relics(progress=None):
    """重建 data_relics.json + data_relic_un.json"""
    if progress:
        progress("下载官方掉落表（遗物）…")
    raw = _get_multi([u + "relics.json" for u in DD_SOURCES])
    if not raw:
        return False
    try:
        dd = json.loads(raw.decode("utf-8")).get("relics") or []
    except Exception:
        return False
    tf = _items_pkg()
    if tf is None:
        return False
    zsrc = _tar_json(tf, "Relics.json") or []
    zh = _local_or_bundled("data_zh.json") or {}
    en2zh = dict(_local_or_bundled("data_en2zh.json") or {})
    # 遗物奖励里常见但对照表缺的写法
    _EXTRA_ZH = {
        "Forma Blueprint": "Forma 蓝图",
        "Exilus Weapon Adapter Blueprint": "武器特殊功能槽连接器蓝图",
        "Exilus Warframe Adapter Blueprint": "战甲特殊功能槽连接器蓝图",
        "Kuva": "赤毒",
    }
    for _k, _v in _EXTRA_ZH.items():
        en2zh.setdefault(_k, _v)

    def rw_zh(item):
        if not item:
            return item
        if item in en2zh:
            return en2zh[item]
        m = re.match(r"^(\d+)X\s+(.+)$", item)
        if m:
            return f"{m.group(1)}× {en2zh.get(m.group(2)) or m.group(2)}"
        return item

    # 遗物 uniqueName → 基础名（给瓦奇娅轮换识别用）
    un_map = {}
    for it in zsrc:
        name = it.get("name") or ""
        base = name
        for q in QUALITIES:
            if name.endswith(" " + q):
                base = name[: -len(q) - 1]
                break
        if it.get("uniqueName") and base:
            un_map[it["uniqueName"]] = base
    with open(os.path.join(out_dir(), "data_relic_un.json"), "w", encoding="utf-8") as f:
        json.dump(un_map, f, ensure_ascii=False)

    relics = {}
    for it in dd:
        tier = it.get("tier") or ""
        num = it.get("relicName") or ""
        if not tier or not num:
            continue
        base = f"{tier} {num}"
        rec = relics.setdefault(base, {"tier": tier, "num": num, "zh": "",
                                       "vaulted": False, "rewards": [], "where": []})
        if it.get("state") == "Intact":
            rec["rewards"] = [{"item": rw.get("itemName"), "rarity": rw.get("rarity"),
                               "chance": rw.get("chance")}
                              for rw in (it.get("rewards") or []) if rw.get("itemName")]
    # 中文名 + 绝版
    for it in zsrc:
        name = it.get("name") or ""
        base = name
        for q in QUALITIES:
            if name.endswith(" " + q):
                base = name[: -len(q) - 1]
                break
        rec = relics.get(base)
        if rec is None:
            continue
        z = zh.get(it.get("uniqueName"))
        if z:
            rec["zh"] = z
        if it.get("vaulted") is False:
            rec["vaulted"] = False
    for base, rec in relics.items():
        if not rec["zh"]:
            rec["zh"] = f"{TIER_ZH.get(rec['tier'], rec['tier'])} {rec['num']} 遗物"

    # 获取地点
    if progress:
        progress("下载任务奖励表（获取地点）…")
    raw2 = _get_multi([u + "missionRewards.json" for u in DD_SOURCES])
    if raw2:
        try:
            mr = json.loads(raw2.decode("utf-8")).get("missionRewards") or {}
        except Exception:
            mr = {}

        def iter_rewards(info):
            rw = info.get("rewards")
            if isinstance(rw, dict):
                for rot, items in rw.items():
                    for it in items or []:
                        yield rot, it
            elif isinstance(rw, list):
                for it in rw:
                    yield None, it

        for planet, nodes in mr.items():
            for node, info in nodes.items():
                mode = info.get("gameMode") or ""
                for rot, it in iter_rewards(info):
                    nm = it.get("itemName") or ""
                    mm = re.match(r"^([A-Za-z]+ [A-Z]\d+)\s+Relic", nm)
                    if not mm:
                        continue
                    rec = relics.get(mm.group(1))
                    if not rec:
                        continue
                    rec["where"].append({"planet": PLANET_ZH.get(planet, planet),
                                         "node": node, "mode": MODE_ZH.get(mode, mode),
                                         "rotation": rot, "chance": it.get("chance")})

    out = {}
    by_item = {}
    for base, rec in relics.items():
        seen = set()
        where = []
        for w in rec["where"]:
            k = (w["planet"], w["node"], w["mode"], w["rotation"])
            if k in seen:
                continue
            seen.add(k)
            where.append(w)
        rewards = []
        for rw in rec["rewards"]:
            item = rw["item"]
            rewards.append({"item": item, "zh": rw_zh(item),
                            "rarity": rw.get("rarity"), "chance": rw.get("chance")})
            by_item.setdefault(item, []).append(
                {"relic": base, "rarity": rw.get("rarity"), "chance": rw.get("chance")})
        out[base] = {"zh": rec["zh"], "tier": rec["tier"], "num": rec["num"],
                     "vaulted": rec["vaulted"], "rewards": rewards, "where": where}
    with open(os.path.join(out_dir(), "data_relics.json"), "w", encoding="utf-8") as f:
        json.dump({"relics": out, "by_item": by_item}, f, ensure_ascii=False)
    with open(os.path.join(out_dir(), "data_en2zh.json"), "w", encoding="utf-8") as f:
        json.dump(en2zh, f, ensure_ascii=False)
    if progress:
        progress(f"遗物已更新：{len(out)} 个遗物、{len(by_item)} 个部件")
    return True


def build_bounty(progress=None):
    """重建 data_bounty.json（保留熔城静态信息）"""
    if progress:
        progress("下载赏金奖励表…")
    names = ["cetusBountyRewards.json", "solarisBountyRewards.json", "deimosRewards.json",
             "entratiLabRewards.json", "hexRewards.json", "zarimanRewards.json"]
    raw = {}
    for fn in names:
        b = _get_multi([u + fn for u in DD_SOURCES])
        if b:
            try:
                raw[fn.replace(".json", "")] = json.loads(b.decode("utf-8"))
            except Exception:
                pass
    if not raw:
        return False
    old = _local_or_bundled("data_bounty.json") or {}
    tau = (old.get("worlds") or {}).get("tau") or {}
    MANUAL = {
        "Credits": "信用点", "Credits Cache": "信用点缓存", "Endo": "内融核心",
        "Oxium": "氧化铁", "Iradite": "伊拉迪特", "Kuva": "赤毒",
        "Ayatan Amber Star": "亚亚特琥珀之星", "Ayatan Cyan Star": "亚亚特青色之星",
        "Cetus Wisp": "希图斯之灵", "Grotesque Splinter": "怪诞碎片",
        "Murmur Tome": "低语典籍", "Steel Essence": "钢铁精华",
        "Pathos Clamp": "苦栓", "Voidplume": "虚空羽", "Aya": "精华",
        "Riven Sliver": "裂罅碎片", "Riven Transmuter": "裂罅转化器",
        "Forma Blueprint": "Forma 蓝图", "Orokin Catalyst Blueprint": "奥罗金催化剂蓝图",
        "Orokin Reactor Blueprint": "奥罗金反应堆蓝图",
        "Exilus Warframe Adapter": "战甲特殊功能槽连接器",
        "Exilus Weapon Adapter": "武器特殊功能槽连接器",
        "Encrypted Journal Fragment": "加密的日记碎片",
    }
    en2zh = _local_or_bundled("data_en2zh.json") or {}

    QUALITY = {"Radiant": "光辉", "Intact": "完好", "Exceptional": "强化", "Flawless": "无瑕"}
    PARTS = {"Chassis": "机体", "Neuroptics": "头部神经光元", "Systems": "系统"}

    def zh_name(en, depth=0):
        if not en:
            return en
        if en in MANUAL:
            return MANUAL[en]
        if en in en2zh:
            return en2zh[en]
        if depth > 3:
            return en
        # 战甲部件蓝图：Gara Chassis Blueprint → Gara 机体 蓝图
        m5 = re.match(r"^(.+?)\s+(Chassis|Neuroptics|Systems)\s+Blueprint$", en)
        if m5:
            base = en2zh.get(m5.group(1)) or m5.group(1)
            return f"{base} {PARTS[m5.group(2)]} 蓝图"
        # 遗物品质后缀
        m = re.match(r"^(.+?)\s*\((Radiant|Intact|Exceptional|Flawless)\)$", en)
        if m:
            return zh_name(m.group(1), depth + 1) + f"（{QUALITY[m.group(2)]}）"
        # 遗物：Meso V21 Relic → 前纪 V21 遗物
        mrel = re.match(r"^(Lith|Meso|Neo|Axi|Requiem)\s+([A-Za-z]?\d+\w*)\s+Relic$", en)
        if mrel:
            return f"{TIER_ZH.get(mrel.group(1), mrel.group(1))} {mrel.group(2)} 遗物"
        # X Blueprint（战甲名等保留英文：Gyre Blueprint → Gyre 蓝图）
        m2 = re.match(r"^(.+?)\s+Blueprint$", en)
        if m2:
            b = zh_name(m2.group(1), depth + 1)
            return b + " 蓝图"
        # 数量前缀
        m3 = re.match(r"^(\d+)X\s+(.+)$", en)
        if m3:
            return m3.group(1) + "× " + zh_name(m3.group(2), depth + 1)
        m4 = re.match(r"^([\d,]+)\s+(.+)$", en)
        if m4:
            b = zh_name(m4.group(2), depth + 1)
            if b != m4.group(2):
                return m4.group(1) + " " + b
        return en

    WORLDS = [
        ("cetusBountyRewards", "cetus", "地球·希图斯（夜灵平野）"),
        ("solarisBountyRewards", "solaris", "金星·福尔图娜（奥布山谷）"),
        ("deimosRewards", "deimos", "火卫二·魔胎之境"),
        ("entratiLabRewards", "entrati_lab", "火卫二·解剖圣所"),
        ("hexRewards", "hex", "霍瓦尼亚（1999）"),
        ("zarimanRewards", "zariman", "扎里曼号"),
    ]

    def parse_levels(s):
        m = re.search(r"Level\s+(\d+)\s*-\s*(\d+)", s or "")
        return f"{m.group(1)}-{m.group(2)}" if m else (s or "")

    worlds = {}
    for raw_key, key, cn in WORLDS:
        blob = raw.get(raw_key) or {}
        lst = next((v for v in blob.values() if isinstance(v, list)), None)
        if not lst:
            continue
        tiers = []
        for b in lst:
            tier = {"levels": parse_levels(b.get("bountyLevel")), "raw": b.get("bountyLevel", "")}
            for rot in ("A", "B", "C"):
                items = [{"n": zh_name(it.get("itemName")), "p": it.get("chance"),
                          "r": it.get("rarity"), "s": it.get("stage")}
                         for it in ((b.get("rewards") or {}).get(rot) or [])]
                if items:
                    tier[rot] = items
            tiers.append(tier)
        worlds[key] = {"name": cn, "tiers": tiers}
    if tau:
        worlds["tau"] = tau
    with open(os.path.join(out_dir(), "data_bounty.json"), "w", encoding="utf-8") as f:
        json.dump({"worlds": worlds}, f, ensure_ascii=False)
    if progress:
        progress(f"赏金已更新：{len(worlds)} 个世界")
    return True


def build_sources(progress=None):
    """重建 data_sources.json：物品出处（任务掉落 + 赏金奖励）"""
    if progress:
        progress("下载任务奖励表（出处）…")
    out = {}

    def iter_rewards(info):
        rw = info.get("rewards")
        if isinstance(rw, dict):
            for rot, items in rw.items():
                for it in items or []:
                    yield rot, it
        elif isinstance(rw, list):
            for it in rw:
                yield None, it

    # 1) 任务掉落
    raw = _get_multi([u + "missionRewards.json" for u in DD_SOURCES])
    if raw:
        try:
            mr = json.loads(raw.decode("utf-8")).get("missionRewards") or {}
        except Exception:
            mr = {}
        for planet, nodes in mr.items():
            for node, info in nodes.items():
                mode = info.get("gameMode") or ""
                for rot, it in iter_rewards(info):
                    nm = it.get("itemName") or ""
                    if not nm:
                        continue
                    loc = f"{PLANET_ZH.get(planet, planet)}·{node}"
                    if mode:
                        loc += f"（{MODE_ZH.get(mode, mode)}）"
                    if rot:
                        loc += f" {rot} 轮"
                    out.setdefault(nm, []).append({"src": "任务", "where": loc,
                                                   "chance": it.get("chance")})

    # 2) 赏金奖励
    def parse_levels(s):
        m = re.search(r"Level\s+(\d+)\s*-\s*(\d+)", s or "")
        return f"{m.group(1)}-{m.group(2)}" if m else (s or "")

    bnames = [("cetusBountyRewards.json", "地球·希图斯"),
              ("solarisBountyRewards.json", "金星·福尔图娜"),
              ("deimosRewards.json", "火卫二·魔胎之境"),
              ("entratiLabRewards.json", "火卫二·解剖圣所"),
              ("hexRewards.json", "霍瓦尼亚"),
              ("zarimanRewards.json", "扎里曼号")]
    for fn, world in bnames:
        b = _get_multi([u + fn for u in DD_SOURCES])
        if not b:
            continue
        try:
            blob = json.loads(b.decode("utf-8"))
        except Exception:
            continue
        lst = next((v for v in blob.values() if isinstance(v, list)), None)
        if not lst:
            continue
        for bb in lst:
            tier = parse_levels(bb.get("bountyLevel"))
            for rot in ("A", "B", "C"):
                for it in ((bb.get("rewards") or {}).get(rot) or []):
                    nm = it.get("itemName") or ""
                    if not nm:
                        continue
                    out.setdefault(nm, []).append(
                        {"src": "赏金", "where": f"{world} {tier} {rot}轮",
                         "chance": it.get("chance")})

    # 去重 + 限条数（按概率降序）
    clean = {}
    for nm, lst in out.items():
        seen = set()
        arr = []
        for x in lst:
            k = (x.get("src"), x.get("where"))
            if k in seen:
                continue
            seen.add(k)
            arr.append(x)
        arr.sort(key=lambda x: -(x.get("chance") or 0))
        clean[nm] = arr[:12]
    if not clean:
        return False
    with open(os.path.join(out_dir(), "data_sources.json"), "w", encoding="utf-8") as f:
        json.dump({"by_item": clean}, f, ensure_ascii=False)
    if progress:
        progress(f"出处已更新：{len(clean)} 个物品")
    return True


NODE_PLANET_FIX = {
    "Deimos": "火卫二", "Kuva 要塞": "赤毒要塞", "Uranus": "天王星", "Venus": "金星",
    "歐羅巴": "欧罗巴", "火衛一": "火卫一", "穀神星": "谷神星", "賽德娜": "赛德娜",
    "鬩神星": "阋神星", "面纱": "面纱比邻星域", "扎里曼": "扎里曼号",
    "Tau": "陶", "Fornax": "熔城", "Perita": "佩里塔", "Eris Mortem": "阋神星",
    "Sanctuary": "圣殿", "Dark Refractory, Deimos": "火卫二·Dark Refractory",
    "Höllvania": "霍瓦尼亚", "Hollvania": "霍瓦尼亚", "Duviri": "双衍王境",
    "Lua": "月球", "Void": "虚空", "Zariman": "扎里曼号",
}
NODE_NAME_FIX = {
    "虛空": "虚空", "武形密儀": "武形秘仪", "武形密儀 奪取中樞": "武形秘仪 夺取中枢",
    "武形密儀 團隊殲奪": "武形秘仪 团队歼夺", "武形密儀 殲奪": "武形秘仪 歼夺",
    "指數之場": "指数之场", "指數之場 Pt 2": "指数之场 Pt 2",
    "指數之場：耐久": "指数之场：耐久",
    "戰術警報 : 雪球大戰!": "战术警报：雪球大战!",
    "突击 Boss: Phorid": "突击头目：Phorid",
    "Recall: Hunhullus": "回忆：Hunhullus",
    "Recall: Dactolyst": "回忆：Dactolyst",
    "Recall: Vanguard": "回忆：先锋",
    "The Guilty": "The Guilty",
    "Void Cascade": "虚空覆涌", "Survival": "生存", "Silica": "硅石", "Basalt": "玄武岩",
    "Olive": "橄榄石", "Pebble": "卵石", "Coral": "珊瑚石", "Garnet": "石榴石",
    "Assassination": "刺杀", "Exterminate": "歼灭", "Spy": "间谍", "Defense": "防御",
    "Capture": "捕获", "Rescue": "救援", "Interception": "拦截", "Sabotage": "破坏",
    "Disruption": "中断", "Mobile Defense": "移动防御", "Excavation": "挖掘",
}
NODE_PLANET_EXTRA = {"熔城", "佩里塔", "陶"}


def build_nodes(progress=None):
    """重建 data_nodes.json（官方中文星球 + 节点名；含 Tau 节点）"""
    if progress:
        progress("下载节点数据…")
    raw = _get_multi([u + "zh/solNodes.json" for u in WD_SOURCES])
    if not raw:
        return False
    try:
        zh = json.loads(raw.decode("utf-8"))
    except Exception:
        return False
    en = {}
    raw_en = _get_multi([u + "solNodes.json" for u in WD_SOURCES])
    if raw_en:
        try:
            en = json.loads(raw_en.decode("utf-8"))
        except Exception:
            en = {}
    src = dict(en or {})
    src.update(zh or {})
    TAU_NODES = {
        "TauNode104": ["熔城", "虚空覆涌"],
        "TauNode124": ["熔城", "生存"],
        "TauNode155": ["佩里塔", "硅石"],
        "TauNode156": ["佩里塔", "玄武岩"],
    }
    out = {}
    for k, v in src.items():
        if k in TAU_NODES:
            out[k] = TAU_NODES[k]
            continue
        val = (v or {}).get("value") or ""
        m = re.match(r"^(.+?)\s*[(（]([^)）]+)[)）]\s*$", val)
        if m:
            node, planet = m.group(1).strip(), m.group(2).strip()
        else:
            node, planet = val.strip(), ""
        planet = NODE_PLANET_FIX.get(planet, planet)
        node = NODE_NAME_FIX.get(node, node)
        if not planet and k.startswith("SolNode"):
            # 英文表兜底（如 Miranda）
            ev = (en.get(k) or {}).get("value") or ""
            m2 = re.match(r"^(.+?)\s*[(（]([^)）]+)[)）]\s*$", ev)
            if m2:
                node = NODE_NAME_FIX.get(m2.group(1).strip(), m2.group(1).strip())
                planet = NODE_PLANET_FIX.get(m2.group(2).strip(), m2.group(2).strip())
        if not planet and node in ("熔城", "佩里塔", "陶"):
            planet, node = node, ""
        if not planet and node:
            # 只有节点名的情况：尝试用英文表补星球
            pass
        out[k] = [planet, node]
    # 旧节点表缺失的新节点（Tau 星系 / Miranda）
    out.update(TAU_NODES)
    if "SolNode90" in out and not out["SolNode90"][0]:
        out["SolNode90"] = ["天王星", "Miranda"]
    if not out:
        return False
    with open(os.path.join(out_dir(), "data_nodes.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    if progress:
        progress(f"节点已更新：{len(out)} 个")
    return True


# ---------------- 总入口 ----------------
def update_all_data(progress=None, timeout_min=15):
    """更新全部文库数据。返回 {名称: 是否成功}"""
    started = time.time()
    res = {}

    def p(msg):
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    # 1) 官方中文名
    try:
        import datasync
        n, okf, badf = datasync.update_zh(progress=p)
        res["中文名"] = bool(n)
        p(f"中文名：{n} 条（{okf} 成功 / {badf} 失败）")
    except Exception as e:
        res["中文名"] = False
        p(f"中文名更新失败：{str(e)[:50]}")

    if time.time() - started < timeout_min * 60:
        try:
            res["节点"] = build_nodes(p)
        except Exception as e:
            res["节点"] = False
            p(f"节点更新失败：{str(e)[:50]}")
    if time.time() - started < timeout_min * 60:
        try:
            res["赏金"] = build_bounty(p)
        except Exception as e:
            res["赏金"] = False
            p(f"赏金更新失败：{str(e)[:50]}")
    if time.time() - started < timeout_min * 60:
        try:
            res["遗物"] = build_relics(p)
        except Exception as e:
            res["遗物"] = False
            p(f"遗物更新失败：{str(e)[:50]}")
    if time.time() - started < timeout_min * 60:
        try:
            res["出处"] = build_sources(p)
        except Exception as e:
            res["出处"] = False
            p(f"出处更新失败：{str(e)[:50]}")
    if time.time() - started < timeout_min * 60:
        try:
            res["百科"] = build_wiki(p)
        except Exception as e:
            res["百科"] = False
            p(f"百科更新失败：{str(e)[:50]}")

    if any(res.values()):
        mark_updated()
    p("数据更新完成：" + "、".join(f"{k}{'✓' if v else '✗'}" for k, v in res.items()))
    return res


def mark_updated():
    try:
        with open(os.path.join(out_dir(), MARK), "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except Exception:
        pass


def data_age_days():
    try:
        with open(os.path.join(out_dir(), MARK), encoding="utf-8") as f:
            ts = int(f.read().strip())
        return (time.time() - ts) / 86400.0
    except Exception:
        return 999.0
