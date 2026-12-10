# -*- coding: utf-8 -*-
"""虚空遗物查询：部件 → 遗物 → 获取地点"""
import json
import os
import re
import sys

_DATA = None


def _base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def load():
    global _DATA
    if _DATA is not None:
        return _DATA
    _DATA = {"relics": {}, "by_item": {}}
    cands = [
        os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_relics.json"),
        os.path.join(_base_dir(), "data_relics.json"),
    ]
    for fp in cands:
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("relics"):
                _DATA = d
                break
        except Exception:
            continue
    return _DATA


def norm(s):
    s = (s or "").lower()
    s = s.replace("遗物", "").replace("relic", "")
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", s)


_ZH = None


def _item_zh_index():
    """by_item 英文名 → 中文名 索引"""
    global _ZH
    if _ZH is not None:
        return _ZH
    _ZH = {}
    try:
        import json as _j
        import os as _o
        cands = [
            _o.path.join(_o.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_en2zh.json"),
            _o.path.join(_base_dir(), "data_en2zh.json"),
        ]
        m = {}
        for fp in cands:
            try:
                with open(fp, encoding="utf-8") as f:
                    m = _j.load(f)
                break
            except Exception:
                continue
        for en in (load().get("by_item") or {}):
            _ZH[en] = m.get(en) or en
    except Exception:
        pass
    return _ZH


def search_item(q, limit=8):
    """按部件中文/英文名模糊搜索（支持俗称）→ [(英文名, 中文名, 遗物列表)]"""
    try:
        import match as _mt
        q = _mt.apply_aliases(q)
    except Exception:
        pass
    qn = norm(q)
    if not qn:
        return []
    import difflib
    d = load()
    zhmap = _item_zh_index()
    exact, fuzzy = [], []
    for en in (d.get("by_item") or {}):
        zh = zhmap.get(en) or en
        nz, ne = norm(zh), norm(en)
        if qn in nz or qn in ne:
            exact.append((en, zh, for_item(en)))
            if len(exact) >= limit:
                return exact
            continue
        ratio = max(difflib.SequenceMatcher(None, qn, nz).ratio(),
                    difflib.SequenceMatcher(None, qn, ne).ratio())
        if ratio >= 0.6:
            fuzzy.append((ratio, en, zh))
    fuzzy.sort(key=lambda x: -x[0])
    out = list(exact)
    for _, en, zh in fuzzy[:max(0, limit - len(out))]:
        out.append((en, zh, for_item(en)))
    return out


def for_item(item_en_name):
    """部件英文名 → 遗物列表 [{relic, zh, rarity, chance, vaulted, where}]"""
    d = load()
    out = []
    for rw in (d.get("by_item") or {}).get(item_en_name) or []:
        rec = (d.get("relics") or {}).get(rw["relic"])
        if not rec:
            continue
        out.append({
            "relic": rw["relic"],
            "zh": rec.get("zh") or rw["relic"],
            "rarity": rw.get("rarity"),
            "chance": rw.get("chance"),
            "vaulted": rec.get("vaulted", True),
            "where": rec.get("where") or [],
        })
    out.sort(key=lambda x: (x["vaulted"], x["relic"]))
    return out


def get(base):
    """按英文基础名取遗物详情"""
    return (load().get("relics") or {}).get(base)


def search(q, limit=8):
    """按中文名/英文名/编号模糊搜遗物 → [(base, record)]"""
    q2 = norm(q)
    if not q2:
        return []
    import difflib
    exact, fuzzy = [], []
    for base, rec in (load().get("relics") or {}).items():
        zh = rec.get("zh") or ""
        nz, nb = norm(zh), norm(base)
        if q2 in nz or q2 in nb:
            exact.append((base, rec))
            if len(exact) >= limit:
                return exact
            continue
        ratio = max(difflib.SequenceMatcher(None, q2, nz).ratio(),
                    difflib.SequenceMatcher(None, q2, nb).ratio())
        # 短查询要求更严格，避免 "nova" 误配 "neoa1"
        thr = 0.72 if len(q2) >= 4 else 0.85
        if ratio >= thr:
            fuzzy.append((ratio, base, rec))
    fuzzy.sort(key=lambda x: -x[0])
    out = list(exact)
    for _, base, rec in fuzzy[:max(0, limit - len(out))]:
        out.append((base, rec))
    return out


def relic_view(base):
    """遗物详情 → 结构化数据（供渲染）"""
    rec = get(base)
    if not rec:
        return None
    where = rec.get("where") or []
    return {
        "base": base,
        "zh": rec.get("zh") or base,
        "vaulted": rec.get("vaulted", True),
        "rewards": rec.get("rewards") or [],
        "where": where,
    }
