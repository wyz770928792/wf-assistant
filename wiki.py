# -*- coding: utf-8 -*-
"""内置百科：物品搜索 + 详情（数据来自 @wfcd/items + 官方中文名）"""
import json
import os
import re
from urllib.parse import quote
import sys

_DATA = None
_INDEX = None


def _base():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def load():
    global _DATA
    if _DATA is not None:
        return _DATA
    _DATA = []
    cands = [
        os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_wiki.json"),
        os.path.join(_base(), "data_wiki.json"),
    ]
    for fp in cands:
        try:
            with open(fp, encoding="utf-8") as f:
                _DATA = json.load(f).get("items") or []
            break
        except Exception:
            continue
    return _DATA


def _norm(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (s or "").lower())


def _build_index():
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    _INDEX = []
    for it in load():
        _INDEX.append((_norm(it.get("z")), _norm(it.get("n")), it))
    return _INDEX


def _apply_aliases(q):
    try:
        import match as _mt
        return _mt.apply_aliases(q)
    except Exception:
        return q


def search(q, limit=12):
    """按中文/英文/部分匹配搜索（支持俗称别名）"""
    _orig = q
    q = _apply_aliases(q)
    _alias_used = q != _orig
    q2 = _norm(q)
    if not q2:
        return []
    exact, prefix, contains = [], [], []
    for zn, en, it in _build_index():
        if (zn and zn == q2) or (en and en == q2):
            exact.append(it)
        elif (zn and zn.startswith(q2)) or (en and en.startswith(q2)):
            prefix.append(it)
        elif q2 in zn or q2 in en:
            contains.append(it)
    out, seen = [], set()
    for it in exact + prefix + contains:
        u = it.get("u")
        if u in seen:
            continue
        seen.add(u)
        out.append(it)
        if len(out) >= limit:
            break
    # 模糊兜底：前缀/包含没有结果时按相似度补（别名已命中则不补噪声）
    if len(out) < limit and not (_alias_used and out):
        import difflib
        scored = []
        for zn, en, it in _build_index():
            u = it.get("u")
            if u in seen:
                continue
            r = max(difflib.SequenceMatcher(None, q2, zn).ratio() if zn else 0,
                    difflib.SequenceMatcher(None, q2, en).ratio() if en else 0)
            if r >= 0.55:
                scored.append((r, it))
        scored.sort(key=lambda x: -x[0])
        for _r, it in scored:
            u = it.get("u")
            if u in seen:
                continue
            seen.add(u)
            out.append(it)
            if len(out) >= limit:
                break
    # 遗物也参与搜索
    try:
        import relics as _rl
        for base, rec in _rl.search(q, max(0, limit - len(out))):
            if any(o.get("base") == base for o in out):
                continue
            out.append({"is_relic": True, "base": base,
                        "z": rec.get("zh") or base, "n": base})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def huiji_url(it):
    """灰机中文 wiki 链接（只做跳转，不抓数据）"""
    if not it:
        return ""
    name = it.get("z") or it.get("n") or ""
    if not name:
        return ""
    return "https://warframe.huijiwiki.com/wiki/" + quote(name, safe="")


def display_name(it):
    z = it.get("z") or ""
    n = it.get("n") or ""
    if z and z != n:
        return f"{z}（{n}）"
    return n or z


CAT_ZH = {
    "Warframes": "战甲", "Primary": "主武器", "Secondary": "副武器", "Melee": "近战",
    "Arch-Gun": "空战主武器", "Arch-Melee": "空战近战", "Archwing": "空战翅膀",
    "Mods": "Mod", "Arcanes": "赋能", "Resources": "资源", "Gear": "道具",
    "Pets": "宠物", "Sentinels": "守护", "SentinelWeapons": "守护武器",
    "Components": "部件", "Relics": "遗物",
}


def cat_zh(cat):
    return CAT_ZH.get(cat, cat or "")
