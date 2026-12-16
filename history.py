# -*- coding: utf-8 -*-
"""查价历史：记录每次查询的最低价 → 近 7 天最低 / 均价（判断是不是好价）"""
import json
import os
import time

CONFIG_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
FILE = os.path.join(CONFIG_DIR, "price_history.json")
_KEEP_DAYS = 90
_MAX_POINTS = 400
_CACHE = None


def _key(slug, rank, subtype):
    return f"{slug or ''}|{'' if rank is None else int(rank)}|{subtype or ''}"


def _load():
    global _CACHE
    if _CACHE is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                _CACHE = json.load(f) or {}
        except Exception:
            _CACHE = {}
    return _CACHE


def _save():
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(FILE, "w", encoding="utf-8") as f:
            json.dump(_CACHE, f, ensure_ascii=False)
    except Exception:
        pass


def record(slug, rank, subtype, min_sell, avg_sell=None):
    """记录一次查价结果（同一 key 10 分钟内只更新最后一条，不重复记）"""
    if min_sell is None or not slug:
        return
    try:
        d = _load()
        k = _key(slug, rank, subtype)
        now = int(time.time())
        lst = d.get(k) or []
        if lst and now - int(lst[-1][0]) < 600:
            lst[-1] = [now, int(min_sell), (float(avg_sell) if avg_sell is not None else None)]
        else:
            lst.append([now, int(min_sell), (float(avg_sell) if avg_sell is not None else None)])
        cutoff = now - _KEEP_DAYS * 86400
        lst = [x for x in lst if int(x[0]) >= cutoff][-_MAX_POINTS:]
        d[k] = lst
        _save()
    except Exception:
        pass


def stats(slug, rank, subtype, days=7):
    """近 N 天统计 → {"min":, "avg":, "n":, "days":} 或 None"""
    try:
        d = _load()
        lst = d.get(_key(slug, rank, subtype)) or []
        cutoff = time.time() - days * 86400
        vals = [int(x[1]) for x in lst if int(x[0]) >= cutoff]
        if not vals:
            return None
        return {"min": min(vals), "avg": round(sum(vals) / len(vals), 1),
                "n": len(vals), "days": days}
    except Exception:
        return None


def clear():
    global _CACHE
    _CACHE = {}
    try:
        os.remove(FILE)
    except Exception:
        pass


# ==================== 成交 / 下架记录 ====================
TRADE_FILE = os.path.join(CONFIG_DIR, "trades.json")


def _load_trades():
    try:
        with open(TRADE_FILE, encoding="utf-8") as f:
            return json.load(f) or []
    except Exception:
        return []


def record_trade(order, name=""):
    """订单从「我的订单」消失（被买走 / 网页下架）时记一笔"""
    try:
        o = order or {}
        item = {"ts": int(time.time()), "type": o.get("type") or "sell",
                "name": name or (o.get("itemId") or "?")[:8],
                "sub": o.get("subtype"), "rank": o.get("rank"),
                "price": int(o.get("platinum") or 0), "qty": int(o.get("quantity") or 1)}
        lst = _load_trades()
        lst.insert(0, item)
        with open(TRADE_FILE, "w", encoding="utf-8") as f:
            json.dump(lst[:300], f, ensure_ascii=False)
    except Exception:
        pass


def list_trades(limit=40):
    return _load_trades()[:limit]


def clear_trades():
    try:
        os.remove(TRADE_FILE)
    except Exception:
        pass


def today_stats():
    """今日：总单数 / 总白金；出售单数与白金"""
    today = time.strftime("%Y-%m-%d")
    n = total = sell_n = sell_total = 0
    for t in _load_trades():
        try:
            if time.strftime("%Y-%m-%d", time.localtime(int(t.get("ts") or 0))) != today:
                continue
            amt = int(t.get("price") or 0) * int(t.get("qty") or 1)
            n += 1
            total += amt
            if t.get("type") == "sell":
                sell_n += 1
                sell_total += amt
        except Exception:
            continue
    return {"n": n, "total": total, "sell_n": sell_n, "sell_total": sell_total}
