# -*- coding: utf-8 -*-
"""行情榜（v1.4.0）：近 4 小时全站新挂单 + 各物品成交统计 → 热销排行 / 涨跌榜 / 新挂单榜 / 我的销售排行

数据来源（warframe.market 官方公开接口，无需登录）：
  GET https://api.warframe.market/v2/orders/recent         最近 4 小时新挂单（最多 500 条，1 分钟缓存）
  GET https://api.warframe.market/v1/items/{slug}/statistics  单物品成交统计（48hours 小时线 + 90days 日线）
限速：沿用 api._throttle（≤3 次/秒）；结果缓存 20 分钟（market_rank.json）。
"""
import os
import json
import time
from datetime import datetime

import api
import config
import match
import history

BASE = "https://api.warframe.market"
CACHE_FILE = os.path.join(config.CONFIG_DIR, "market_rank.json")
CACHE_TTL = 20 * 60          # 20 分钟
CACHE_SCHEMA = 2             # 缓存结构版本（2 = 含 vol7 / 等级 by_rank）
INITIAL_CANDIDATES = 24      # 首屏：拉成交统计的候选数（近 4h 新挂单最多的物品）
FULL_CANDIDATES = 100        # 「查看详细」：拉 Top 100 的成交统计
TOP_CANDIDATES = INITIAL_CANDIDATES


def _read_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("ts") else None
    except Exception:
        return None


def _write_cache(d):
    try:
        os.makedirs(config.CONFIG_DIR, exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def fetch_recent(timeout=30):
    api._throttle()
    r = api._get(f"{BASE}/v2/orders/recent", timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"最近挂单接口 HTTP {r.status_code}")
    return (r.json() or {}).get("data") or []


def fetch_stats(slug, timeout=30):
    api._throttle()
    r = api._get(f"{BASE}/v1/items/{slug}/statistics", timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"成交统计 HTTP {r.status_code}")
    return (r.json() or {}).get("payload") or {}


def _id_map():
    """itemId → (slug, 中文名, 英文名, maxRank)"""
    out = {}
    try:
        for _k, tup in match.load_items().items():
            try:
                slug, iid, zh, en = tup[0], tup[1], tup[2], tup[3]
                mr = int(tup[4] or 0) if len(tup) > 4 else 0
            except Exception:
                continue
            if iid and iid not in out:
                out[iid] = (slug, zh or en or slug, en or "", mr)
    except Exception:
        pass
    return out


def _dt(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _points(arr, rank=None):
    """成交点 → [(时间戳, 均价, 成交量)]；rank 指定时只取该等级（mod_rank）"""
    out = []
    for p in (arr or []):
        if rank is not None:
            mr = p.get("mod_rank")
            if mr is None:
                continue
            try:
                if int(mr) != int(rank):
                    continue
            except Exception:
                continue
        t = _dt(p.get("datetime"))
        if t is None:
            continue
        try:
            a = float(p.get("avg_price") or p.get("closed_price") or p.get("wa_price") or 0)
        except Exception:
            a = 0.0
        try:
            v = int(p.get("volume") or 0)
        except Exception:
            v = 0
        out.append((t, a, v))
    out.sort()
    return out


def _vol_avg(pts):
    pts = [x for x in pts if x[2] > 0 and x[1] > 0]
    if not pts:
        return None, None
    v = sum(x[2] for x in pts)
    return v, sum(x[1] * x[2] for x in pts) / v


def summarize_stats(payload, rank=None):
    """把 statistics 归一成排行/详情用的数字；rank 指定时只统计该等级（mod_rank）"""
    sc = (payload or {}).get("statistics_closed") or {}
    hp = _points(sc.get("48hours"), rank)
    dp = _points(sc.get("90days"), rank)
    ref = hp[-1][0] if hp else (dp[-1][0] if dp else time.time())
    v48, a48 = _vol_avg(hp)
    r24 = [x for x in hp if x[0] >= ref - 86400]
    p24 = [x for x in hp if ref - 2 * 86400 <= x[0] < ref - 86400]
    vr, ar = _vol_avg(r24)
    vp, ap = _vol_avg(p24)
    chg = None
    if ar is not None and ap is not None and ap > 0:
        chg = (ar - ap) / ap * 100.0
    last = None
    for x in reversed(hp):
        if x[2] > 0 and x[1] > 0:
            last = x[1]
            break
    v90, a90 = _vol_avg(dp)
    d7 = [x for x in dp if x[0] >= ref - 7 * 86400]
    v7, a7 = _vol_avg(d7)
    hi = None
    lo = None
    for x in dp:
        if x[2] > 0 and x[1] > 0:
            hi = x[1] if hi is None else max(hi, x[1])
            lo = x[1] if lo is None else min(lo, x[1])
    return {
        "vol48": v48, "avg48": round(a48, 1) if a48 is not None else None,
        "vol24": vr, "avg24": round(ar, 1) if ar is not None else None,
        "avg_prev24": round(ap, 1) if ap is not None else None,
        "chg24": round(chg, 1) if chg is not None else None,
        "last": round(last, 1) if last is not None else None,
        "vol90": v90, "avg90": round(a90, 1) if a90 is not None else None,
        "vol7": v7, "avg7": round(a7, 1) if a7 is not None else None,
        "hi90": round(hi, 1) if hi is not None else None,
        "lo90": round(lo, 1) if lo is not None else None,
    }


def closed_ranks(payload):
    """成交统计里出现过的等级（mod_rank）；无等级返回 []"""
    sc = (payload or {}).get("statistics_closed") or {}
    rs = set()
    for k in ("48hours", "90days"):
        for p in sc.get(k) or []:
            r = p.get("mod_rank")
            if r is not None:
                try:
                    rs.add(int(r))
                except Exception:
                    pass
    return sorted(rs)


def trend_series(payload, rank=None):
    """90 天日线（有成交的日子）：→ [{'t': 时间戳, 'date': 'MM-DD', 'avg': 均价, 'vol': 成交量}]；rank 指定只取该等级"""
    sc = (payload or {}).get("statistics_closed") or {}
    dp = _points(sc.get("90days"), rank)
    out = []
    for t, a, v in dp:
        if v <= 0 or a <= 0:
            continue
        out.append({"t": t, "date": time.strftime("%m-%d", time.localtime(t)),
                    "avg": round(a, 1), "vol": v})
    return out


def build_rank(progress=None, force=False, limit=None):
    """构建行情榜（带缓存）。

    limit: 拉成交统计的候选数（默认 INITIAL_CANDIDATES=24；「查看详细」传 100）
    返回 {ts, orders_total, recent, cands, top_n, limit}
    缓存 market_rank.json：{ts, orders_total, recent, stats:{slug: 汇总或None}}
    """
    prog = progress or (lambda *a: None)
    try:
        lim = int(limit or INITIAL_CANDIDATES)
    except Exception:
        lim = INITIAL_CANDIDATES
    lim = max(1, min(lim, FULL_CANDIDATES))
    cache = _read_cache() or {}
    now = time.time()
    fresh = (bool(cache) and (now - float(cache.get("ts") or 0) < CACHE_TTL) and not force
             and int(cache.get("schema") or 0) == CACHE_SCHEMA)
    recent = cache.get("recent") if fresh else None
    orders_total = int(cache.get("orders_total") or 0) if fresh else 0
    stats = dict(cache.get("stats") or {}) if fresh else {}
    if fresh and stats and not any(isinstance(v, dict) and "vol7" in v for v in stats.values()):
        stats = {}      # 旧版缓存（缺 vol7 等新字段）→ 重新拉成交统计（保留 recent，不重复拉新挂单）
    if not recent:
        prog("拉取最近 4 小时新挂单…", 0, 1)
        data = fetch_recent()
        idmap = _id_map()
        agg = {}
        for o in data:
            iid = o.get("itemId") or ""
            a = agg.get(iid)
            if a is None:
                a = agg[iid] = {"orders": 0, "sell": 0, "buy": 0, "qty": 0,
                                "sellers": set(), "sell_min": None, "buy_max": None}
            a["orders"] += 1
            try:
                q = int(o.get("quantity") or 1)
                p = int(o.get("platinum") or 0)
            except Exception:
                q, p = 1, 0
            a["qty"] += q
            if o.get("type") == "sell":
                a["sell"] += 1
                if a["sell_min"] is None or p < a["sell_min"]:
                    a["sell_min"] = p
            else:
                a["buy"] += 1
                if a["buy_max"] is None or p > a["buy_max"]:
                    a["buy_max"] = p
            u = o.get("user") or {}
            a["sellers"].add(u.get("id") or u.get("ingameName") or "")
        recent = []
        for iid, a in agg.items():
            slug, zh, en, mr = idmap.get(iid, ("", "", "", 0))
            if not slug:
                continue
            recent.append({"iid": iid, "slug": slug, "zh": zh, "en": en, "mr": mr,
                           "orders": a["orders"], "sell": a["sell"], "buy": a["buy"],
                           "qty": a["qty"], "sellers": len(a["sellers"]),
                           "sell_min": a["sell_min"], "buy_max": a["buy_max"]})
        recent.sort(key=lambda x: (-x["orders"], -x["qty"]))
        orders_total = len(data)
        stats = {}
    cands = recent[:lim]
    # 只重试「还没有统计」或上次失败（None）的；成功的直接用缓存
    need = [it for it in cands if not isinstance(stats.get(it["slug"]), dict)]
    n = len(need)
    for i, it in enumerate(need):
        prog(f"拉取成交统计 {i + 1}/{n}：{it['zh']}", i + 1, n)
        try:
            payload = fetch_stats(it["slug"])
            s = summarize_stats(payload)
            rks = closed_ranks(payload)
            if rks:
                s["ranks"] = rks
                s["by_rank"] = {str(r): summarize_stats(payload, rank=r) for r in rks}
            stats[it["slug"]] = s
        except Exception as e:
            try:
                config.log.warning(f"行情统计失败 {it['slug']}: {str(e)[:80]}")
            except Exception:
                pass
            stats[it["slug"]] = None
    try:
        tags = get_tags()
    except Exception:
        tags = {}
    out_cands = []
    for it in cands:
        c = dict(it)
        s = stats.get(it["slug"])
        if s:
            c.update(s)
        else:
            c.setdefault("vol48", None)
            c.setdefault("chg24", None)
            c.setdefault("avg48", None)
            c.setdefault("avg24", None)
        c["cat"] = category_of(it.get("iid"), tags)
        out_cands.append(c)
    out = {"ts": now, "orders_total": orders_total, "recent": recent,
           "cands": out_cands, "top_n": len(out_cands), "limit": lim,
           "stats": stats}
    _write_cache({"schema": CACHE_SCHEMA, "ts": now, "orders_total": orders_total, "recent": recent, "stats": stats})
    return out


def hot_rank(data, limit=20):
    """热销排行：候选里按近 48h 成交量降序（没成交的排最后，这样 Top 100 能展示满 100 条）"""
    arr = list(data.get("cands") or [])
    arr.sort(key=lambda x: (-(x.get("vol48") or 0), -(x.get("vol90") or 0)))
    return arr[:limit]


def movers(data, limit=10):
    """涨跌榜（24h 涨跌%）→ (涨幅 list, 跌幅 list)"""
    arr = [c for c in (data.get("cands") or []) if c.get("chg24") is not None and (c.get("vol48") or 0) >= 2]
    up = sorted(arr, key=lambda x: -x["chg24"])[:limit]
    down = sorted(arr, key=lambda x: x["chg24"])[:limit]
    return up, down


# ==================== 类型（tags）& 榜单（v1.5.0） ====================
TAGS_FILE = os.path.join(config.CONFIG_DIR, "item_tags.json")
CATEGORY_ORDER = [("all", "总榜"), ("mod", "Mod"), ("arcane", "赋能"), ("warframe", "战甲"),
                  ("weapon", "武器"), ("relic", "遗物"), ("other", "其他")]


def get_tags(force=False):
    """itemId → tags（/v2/items，缓存 7 天）"""
    try:
        with open(TAGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if not force and d.get("tags") and time.time() - float(d.get("ts") or 0) < 7 * 86400:
            return d["tags"]
    except Exception:
        pass
    try:
        api._throttle()
        r = api._get("https://api.warframe.market/v2/items", timeout=40)
        items = (r.json() or {}).get("data") or []
        tags = {it.get("id"): (it.get("tags") or []) for it in items if it.get("id")}
        if tags:
            try:
                with open(TAGS_FILE, "w", encoding="utf-8") as f:
                    json.dump({"ts": time.time(), "tags": tags}, f)
            except Exception:
                pass
        return tags
    except Exception:
        return {}


def category_of(iid, tags=None):
    """物品类型：mod / arcane / warframe / weapon / relic / other"""
    tg = set((tags or {}).get(iid) or [])
    if "mod" in tg:
        return "mod"
    if "arcane_enhancement" in tg:
        return "arcane"
    if "relic" in tg:
        return "relic"
    if "warframe" in tg:
        return "warframe"
    if "weapon" in tg:
        return "weapon"
    return "other"


def price_of(c):
    """价格榜用的价格：优先 7 天成交均价 → 48h 均价 → 最新成交价"""
    for k in ("avg7", "avg48", "last"):
        v = c.get(k)
        if v is not None:
            return v
    return None


def rank_entries(data):
    """把候选展开成「物品 + 等级」条目：有等级的（Mod / 赋能…）每个等级单独一条（rank=等级）；
    没等级的 rank=None。每条都带该等级的 vol7/avg7/chg24 等（来自官方 statistics 的 mod_rank 分组）。"""
    out = []
    for c in (data.get("cands") or []):
        by = c.get("by_rank")
        if isinstance(by, dict) and by:
            for rk_s, rs in by.items():
                try:
                    rk = int(rk_s)
                except Exception:
                    rk = rk_s
                e = dict(c)
                e["rank"] = rk
                for k in ("vol7", "avg7", "vol48", "avg48", "vol90", "avg90", "vol24", "avg24",
                          "avg_prev24", "chg24", "last", "hi90", "lo90"):
                    e[k] = (rs or {}).get(k)
                out.append(e)
        else:
            e = dict(c)
            e["rank"] = None
            out.append(e)
    return out


def disp_name(e):
    """榜单显示名：有等级的注明「（X级）」"""
    zh = e.get("zh") or e.get("slug") or "?"
    rk = e.get("rank")
    if rk is None:
        return zh
    return f"{zh}（{rk}级）"


def week_rank(data, limit=20):
    """一周销量榜：按（物品+等级）的近 7 天成交量降序"""
    arr = [e for e in rank_entries(data) if (e.get("vol7") or 0) > 0]
    arr.sort(key=lambda e: (-(e.get("vol7") or 0), -(e.get("vol48") or 0), -(e.get("vol90") or 0)))
    return arr[:limit]


def price_rank(data, cat="all", desc=True, limit=20):
    """价格榜：按类型筛选（all=总榜），只按价格排序（默认从高到低）
    有等级的分等级各占一行（价格 = 该等级的 7 天均价 → 48h 均价 → 最新价）"""
    arr = [e for e in rank_entries(data)
           if (cat == "all" or e.get("cat") == cat) and price_of(e) is not None]
    arr.sort(key=lambda e: -price_of(e) if desc else price_of(e))
    return arr[:limit]


def my_sales(limit=8):
    """我的销售排行（本地 成交/下架 记录，按收入排序）→ [{name, n, qty, total, last}]"""
    try:
        trades = history.list_trades(300)
    except Exception:
        return []
    agg = {}
    for t in trades:
        try:
            if (t.get("type") or "sell") != "sell":
                continue
            nm = (t.get("name") or "?").strip() or "?"
            a = agg.get(nm)
            if a is None:
                a = agg[nm] = {"name": nm, "n": 0, "qty": 0, "total": 0, "last": 0}
            a["n"] += 1
            a["qty"] += int(t.get("qty") or 1)
            a["total"] += int(t.get("price") or 0) * int(t.get("qty") or 1)
            a["last"] = max(a["last"], int(t.get("ts") or 0))
        except Exception:
            continue
    arr = sorted(agg.values(), key=lambda x: (-x["total"], -x["n"]))
    return arr[:limit], len(arr), len(trades)
