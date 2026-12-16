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
