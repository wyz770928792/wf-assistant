# -*- coding: utf-8 -*-
"""商人售卖列表：虚空商人（Baro）/ Darvo 每日特惠 / 瓦兹娅（Prime Vault）"""
import json
import os
import re
import time
import requests

URL = "https://api.warframe.com/cdn/worldState.php"
HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/158.0.0.0", "Accept": "application/json"}

_ITEMS = {}


def _load_items():
    global _ITEMS
    if _ITEMS:
        return _ITEMS
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_items.json")
    try:
        with open(p, "r", encoding="utf-8-sig") as fp:
            _ITEMS = json.load(fp)
    except Exception:
        _ITEMS = {}
    return _ITEMS


def _specials(tail):
    """礼包路径 → 中文提示名"""
    m = {"SinglePack": "单包", "DualPack": "双包", "Pack": "礼包",
         "Single": "单件", "Dual": "双件", "Bundle": "礼包"}
    for k, v in m.items():
        if tail.endswith(k):
            head = tail[: -len(k)]
            head = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", head).strip()
            return f"{head}（{v}）"
    return tail


_REF_ZH = None


_ZH_MAP = None


def _load_zh():
    """加载官方中文导出（uniqueName → 中文名），首次调用时读文件"""
    global _ZH_MAP
    if _ZH_MAP is not None:
        return _ZH_MAP
    _ZH_MAP = {}
    import sys
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    # 优先用「更新数据」下载回来的版本，其次用程序自带的
    cands = [
        os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_zh.json"),
        os.path.join(base, "data_zh.json"),
    ]
    for fp in cands:
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
            if d:
                _ZH_MAP = d
                break
        except Exception:
            continue
    return _ZH_MAP


# 常见但 WM 没有的物品（路径尾名 → 中文）
# 英文名 → 官方中文名（Prime 配件/礼包；战甲名保留英文）
_EN_NAME_FIX = {
    "Navic Prime Sent Accessories": "Navic Prime 哨兵配件",
    "Navic Prime Mask": "Navic Prime 面具",
    "Navic Prime Tail": "Navic Prime 尾翼",
    "Navic Prime Wings": "Navic Prime 翼",
    "Spritsail Prime Armor Set": "斜帆 Prime 护甲套装",
    "Spritsail Prime Armor": "斜帆 Prime 护甲",
    "Sevagoth Hydroid Prime": "Sevagoth 与 Hydroid Prime",
}

_EXTRA_ZH = {
    "UtilityUnlocker": "战甲特殊功能槽连接器",
    "WeaponUtilityUnlocker": "武器特殊功能槽连接器",
    "OrokinCatalyst": "奥罗金催化剂",
    "OrokinReactor": "奥罗金反应堆",
    "FormaBlueprint": "Forma 蓝图",
    "ExilusAdapter": "特殊功能槽连接器",
}

# 虚空遗物纪元
RELIC_ERAS = {"T1": "古纪", "T2": "前纪", "T3": "中纪",
              "T4": "后纪", "T5": "安魂", "T6": "全能"}


def _relic_name(path):
    """虚空遗物路径 → 'T1 古纪 虚空遗物（A 组）'"""
    tail = (path or "").rsplit("/", 1)[-1]
    m = re.match(r"^(T\d)(?:Void)?Projection(.*)$", tail)
    if not m:
        return None
    tier, rest = m.groups()
    era = RELIC_ERAS.get(tier, tier)
    vm = re.search(r"Vault([A-Z])", rest)
    vault = f"（{vm.group(1)} 组）" if vm else ""
    return f"{tier} {era} 虚空遗物{vault}"


def _ref_zh():
    """游戏路径 → 中文名（来自 WM 物品的 gameRef）"""
    global _REF_ZH
    if _REF_ZH is not None:
        return _REF_ZH
    _REF_ZH = {}
    try:
        import match as _m
        _REF_ZH = _m.game_ref_map()
    except Exception:
        pass
    return _REF_ZH


def item_name(path):
    """内部路径 → 物品名；优先中文（WM gameRef 映射），其次英文表/礼包规则"""
    if not path:
        return None
    # ⓪ 官方中文导出（最全，覆盖所有游戏物品）
    try:
        zh_map = _load_zh()
        if zh_map:
            cands = [path]
            n1 = path
            for seg in ("/Types/Game/StoreItems/", "/Types/Game/", "/StoreItems/"):
                n1 = n1.replace(seg, "/")
            if n1 != path:
                cands.append(n1)
            alt = path.replace("/StoreItems", "")
            if alt not in cands:
                cands.append(alt)
            for c in cands:
                if c in zh_map:
                    return zh_map[c]
    except Exception:
        pass
    # ① 虚空遗物 / 特殊物品
    relic = _relic_name(path)
    if relic:
        return relic
    tail0 = path.rsplit("/", 1)[-1]
    if tail0 in _EXTRA_ZH:
        return _EXTRA_ZH[tail0]
    # ① 中文优先：WM 物品的 gameRef 映射（先归一化 Baro 的 /Types/Game/StoreItems 前缀）
    try:
        refs = _ref_zh()
        norm = path
        for seg in ("/Types/Game/StoreItems/", "/Types/Game/", "/StoreItems/"):
            norm = norm.replace(seg, "/")
        for cand in (path, path.replace("/StoreItems", ""), norm,
                     norm.replace("/Types/Game/", "/")):
            if cand in refs:
                return refs[cand]
    except Exception:
        pass
    d = _load_items()
    if path in d:
        return d[path]
    alt = path.replace("/StoreItems", "")
    if alt in d:
        return d[alt]
    tail = path.rsplit("/", 1)[-1]
    for k, v in d.items():
        if k.endswith("/" + tail):
            return v
    # 尾名转 slug 查 WM 中文名（PrimedContinuity → primed_continuity → 持久力 Prime）
    try:
        import match as _m
        slug = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", tail).lower()
        meta = _m.item_meta(slug)
        if meta and meta[0]:
            return meta[0]
    except Exception:
        pass
    if tail.startswith("MPV"):
        s = _specials(tail[3:])
        if s == tail[3:]:
            s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
        return _EN_NAME_FIX.get(s, s)
    out = _specials(tail)
    # 未匹配到的名字：拆驼峰（SevagothPrime → Sevagoth Prime）
    if out == tail:
        out = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", tail)
    return _EN_NAME_FIX.get(out, out)


def _ts(v):
    try:
        return int(v["$date"]["$numberLong"]) / 1000.0
    except Exception:
        return None


def _remain(sec):
    if not sec:
        return "-"
    left = sec - time.time()
    if left <= 0:
        return "已结束"
    h = int(left // 3600)
    m = int((left % 3600) // 60)
    return f"{h}小时{m}分" if h else f"{m}分钟"


def market_price(en_name):
    """查 WM 最低卖价（白金）；查不到返回 None"""
    try:
        import api
        import match as matcher
        m = matcher._best_for(en_name)
        if not m:
            return None
        info = api.query_price(m[1])
        return info.get("min_sell")
    except Exception:
        return None


def _judge(mp):
    """按市场价给建议"""
    if mp is None:
        return "未知", "#9ca3af"
    if mp >= 100:
        return "很赚", "#16a34a"
    if mp >= 40:
        return "值得", "#22c55e"
    if mp >= 15:
        return "一般", "#f59e0b"
    return "无所谓", "#9ca3af"


def _judge_baro(mp, ducats):
    """虚空商人：杜卡德成本 vs 市场价"""
    if mp is None or not ducats:
        return "未知", "#9ca3af"
    ratio = mp / float(ducats)
    if ratio >= 0.8:
        return "很赚", "#16a34a"
    if ratio >= 0.45:
        return "值得", "#22c55e"
    if ratio >= 0.25:
        return "一般", "#f59e0b"
    return "无所谓", "#9ca3af"


def _judge_darvo(sale, mp):
    """Darvo：售价 vs 市场价"""
    if mp is None or not sale:
        return "未知", "#9ca3af"
    if sale <= mp * 0.7:
        return "值得买", "#16a34a"
    if sale <= mp * 0.95:
        return "一般", "#22c55e"
    return "不划算", "#dc2626"


_STEEL = {}


def _load_steel():
    global _STEEL
    if _STEEL:
        return _STEEL
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_steelpath.json")
    try:
        with open(p, "r", encoding="utf-8-sig") as fp:
            _STEEL = json.load(fp)
    except Exception:
        _STEEL = {}
    return _STEEL


def teshin_steel():
    """言录使（Teshin）钢铁之路：8 周轮换 + 常驻"""
    d = _load_steel()
    rot = d.get("rotation") or []
    if not rot:
        return None
    # 轮换算法（来自官方解析库）：2020-11-16 起 8 周循环
    import datetime
    start = datetime.datetime(2020, 11, 16, tzinfo=datetime.timezone.utc).timestamp()
    now = time.time()
    eight_weeks = 4838400
    seven_days = 604800
    ind = int(((now - start) % eight_weeks) // seven_days)
    ind = max(0, min(ind, len(rot) - 1))
    # 本周重置时间（周一 00:00 UTC ~ 周日 23:59:59 UTC）
    dt = datetime.datetime.now(datetime.timezone.utc)
    monday = dt - datetime.timedelta(days=dt.weekday())
    monday = monday.replace(hour=0, minute=0, second=0, microsecond=0)
    expiry = monday + datetime.timedelta(days=7)
    return {
        "current": rot[ind],
        "rotation": rot,
        "evergreen": d.get("evergreen") or [],
        "left": _remain(expiry.timestamp()),
    }


# ============ 言录使（Acrithis，苦栓商店） ============
# 商品池（每周随机 5 件）；名称/价格来自 wiki 数据
ACRITHIS_POOL = [
    ("Orokin 反应堆蓝图", 20),
    ("Orokin 催化剂蓝图", 20),
    ("战甲特殊功能槽连接器", 20),
    ("武器特殊功能槽连接器", 20),
    ("主要武器赋能槽连接器", 25),
    ("次要武器赋能槽连接器", 25),
    ("Forma 蓝图", 10),
    ("近战裂罅 Mod", 15),
    ("手枪裂罅 Mod", 15),
    ("步枪裂罅 Mod", 15),
    ("组合枪裂罅 Mod", 15),
    ("Zaw 裂罅 Mod", 15),
    ("霰弹枪裂罅 Mod", 15),
    ("同伴武器裂罅 Mod", 20),
    ("10,000 赤毒", 10),
]

# 本周轮换（wiki 记录，每周一 0:00 UTC 刷新；拿不到最新时显示这个）
ACRITHIS_LAST = {
    "observed": "2026-12-07",
    "items": ["主要武器赋能槽连接器", "次要武器赋能槽连接器", "Forma 蓝图",
              "10,000 赤毒", "手枪裂罅 Mod"],
}


def acrithis():
    """言录使（苦栓）：商品池 + 本周轮换"""
    pool = {n: c for n, c in ACRITHIS_POOL}
    cur = []
    for n in ACRITHIS_LAST["items"]:
        cur.append({"name": n, "cost": pool.get(n, "?")})
    return {
        "pool": [{"name": n, "cost": c} for n, c in ACRITHIS_POOL],
        "current": cur,
        "observed": ACRITHIS_LAST["observed"],
    }


def fetch(with_price=True):
    d = requests.get(URL, headers=HEADERS, timeout=25).json()
    now = time.time()
    out = {"baro": None, "darvo": None, "varzia": None, "teshin": None, "acrithis": None}

    # 虚空商人
    for vt in (d.get("VoidTraders") or []):
        act = _ts(vt.get("Activation"))
        exp = _ts(vt.get("Expiry"))
        if not (act and exp):
            continue
        if now < act:
            out["baro"] = {"status": "即将到达", "left": _remain(act), "items": []}
        elif now < exp:
            items = []
            for m in (vt.get("Manifest") or []):
                items.append({
                    "name": item_name(m.get("ItemType")),
                    "ducats": m.get("PrimePrice"),
                    "credits": m.get("RegularPrice"),
                    "path": m.get("ItemType"),
                })
            out["baro"] = {"status": "已到达", "left": _remain(exp), "items": items}
        break

    # Darvo 每日特惠
    for dd in (d.get("DailyDeals") or []):
        exp = _ts(dd.get("Expiry"))
        if exp and exp < now:
            continue
        out["darvo"] = {
            "name": item_name(dd.get("StoreItem")),
            "discount": dd.get("Discount"),
            "original": dd.get("OriginalPrice"),
            "sale": dd.get("SalePrice"),
            "left": _remain(exp),
            "path": dd.get("StoreItem"),
        }
        break

    # 瓦兹娅（Prime Vault）
    for vt in (d.get("PrimeVaultTraders") or []):
        act = _ts(vt.get("Activation"))
        exp = _ts(vt.get("Expiry"))
        if exp and exp < now:
            continue
        items = []
        for m in (vt.get("Manifest") or []):
            pp = m.get("PrimePrice")
            rp = m.get("RegularPrice")
            if pp is not None:
                price, cur = pp, "御品"
            else:
                price, cur = rp, "精华"
            items.append({
                "name": item_name(m.get("ItemType")),
                "price": price,
                "currency": cur,
                "path": m.get("ItemType"),
            })
        out["varzia"] = {"left": _remain(exp), "items": items}
        break

    # 泰辛（Teshin）钢铁之路（钢铁精华）
    try:
        out["teshin"] = teshin_steel()
    except Exception:
        out["teshin"] = None

    # 言录使（Acrithis，苦栓商店）
    try:
        out["acrithis"] = acrithis()
    except Exception:
        out["acrithis"] = None

    # 市场价对比
    if with_price:
        for it in (out["baro"] or {}).get("items", []):
            it["market"] = market_price(it["name"])
            it["judge"], it["color"] = _judge_baro(it["market"], it.get("ducats"))
        if out["darvo"]:
            dv = out["darvo"]
            dv["market"] = market_price(dv["name"])
            dv["judge"], dv["color"] = _judge_darvo(dv.get("sale"), dv["market"])
    return out
