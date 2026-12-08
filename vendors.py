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


def item_name(path):
    """内部路径 → 物品名；找不到就按礼包规则美化"""
    if not path:
        return None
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
    if tail.startswith("MPV"):
        return _specials(tail[3:])
    out = _specials(tail)
    # 未匹配到的名字：拆驼峰（SevagothPrime → Sevagoth Prime）
    if out == tail:
        out = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", tail)
    return out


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
            items.append({
                "name": item_name(m.get("ItemType")),
                "price": m.get("PrimePrice") or m.get("RegularPrice"),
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
