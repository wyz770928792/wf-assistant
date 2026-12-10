# -*- coding: utf-8 -*-
"""赏金任务：官方 worldState 当前赏金 + 本地轮次奖励表"""
import json
import os
import re
import sys
import time

import requests

WORLD_STATE = "https://api.warframe.com/cdn/worldState.php"
UA = {"User-Agent": "WF-Assistant/1.1 (+https://github.com/wyz770928792/wf-assistant)",
      "Accept": "application/json"}

# 集团 Tag → 本地世界 key
TAG_MAP = {
    "CetusSyndicate": "cetus",
    "SolarisSyndicate": "solaris",
    "EntratiSyndicate": "deimos",
    "EntratiLabSyndicate": "entrati_lab",
    "HexSyndicate": "hex",
    "ZarimanSyndicate": "zariman",
    "TauFornaxSyndicate": "tau",
}

# 无轮换任务的世界的默认显示档位（静态奖励）
STATIC_WORLDS = {"entrati_lab", "hex", "zariman", "tau"}

_BOUNTY = None


def _base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def load_bounty_data():
    """加载本地赏金奖励表（优先用更新过的）"""
    global _BOUNTY
    if _BOUNTY is not None:
        return _BOUNTY
    _BOUNTY = {}
    cands = [
        os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_bounty.json"),
        os.path.join(_base_dir(), "data_bounty.json"),
    ]
    for fp in cands:
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("worlds"):
                _BOUNTY = d
                break
        except Exception:
            continue
    return _BOUNTY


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


def _rotation(deck_path):
    """从奖励表路径解析轮次：TierATableBRewards → B"""
    tail = (deck_path or "").rsplit("/", 1)[-1]
    m = re.search(r"Table([ABC])Rewards", tail)
    return m.group(1) if m else None


def _find_tier(tiers, levels):
    """按等级区间找档位"""
    lv = (levels or "").strip()
    for t in tiers:
        if t.get("levels") == lv:
            return t
    # 模糊：解析数字数量接近
    try:
        a, b = [int(x) for x in lv.split("-")]
    except Exception:
        return None
    best, best_d = None, 999
    for t in tiers:
        try:
            x, y = [int(v) for v in t.get("levels", "").split("-")]
        except Exception:
            continue
        d = abs(x - a) + abs(y - b)
        if d < best_d:
            best, best_d = t, d
    return best


def fetch():
    """返回赏金数据：{worlds: [{key,name,left,jobs:[{levels,rotation,rewards:[...]}]}], updated}"""
    data = load_bounty_data()
    worlds_data = (data or {}).get("worlds") or {}
    try:
        d = requests.get(WORLD_STATE, headers=UA, timeout=30).json()
    except Exception as e:
        return {"worlds": [], "error": f"世界状态获取失败：{e}", "updated": time.time()}
    out = []
    for s in (d.get("SyndicateMissions") or []):
        tag = s.get("Tag") or ""
        key = TAG_MAP.get(tag)
        if not key:
            continue
        wd = worlds_data.get(key) or {}
        exp = _ts(s.get("Expiry"))
        jobs = []
        for j in (s.get("Jobs") or []):
            min_lv = j.get("minEnemyLevel")
            max_lv = j.get("maxEnemyLevel")
            levels = f"{min_lv}-{max_lv}" if min_lv is not None and max_lv is not None else ""
            deck = j.get("rewards") or ""
            rot = _rotation(deck)
            tier = _find_tier(wd.get("tiers") or [], levels)
            rewards = []
            if tier:
                if rot and tier.get(rot):
                    rewards = tier[rot]
                else:
                    # 静态世界：合并所有轮次
                    pool = []
                    for r2 in ("A", "B", "C"):
                        pool.extend(tier.get(r2) or [])
                    rewards = pool
            jobs.append({
                "levels": levels,
                "rotation": rot,
                "deck": deck.rsplit("/", 1)[-1],
                "min_level": min_lv,
                "max_level": max_lv,
                "mastery": j.get("masteryReq"),
                "rewards": rewards,
            })
        # 静态世界没 jobs：直接把本地档位都列出来
        if not jobs and key in STATIC_WORLDS and wd.get("tiers"):
            for t in wd.get("tiers"):
                pool = []
                for r2 in ("A", "B", "C"):
                    pool.extend(t.get(r2) or [])
                if pool:
                    jobs.append({"levels": t.get("levels", ""), "rotation": None,
                                 "deck": "", "rewards": pool,
                                 "min_level": None, "max_level": None, "mastery": None})
        out.append({
            "key": key,
            "name": wd.get("name") or key,
            "left": _remain(exp),
            "jobs": jobs,
            "has_data": bool(wd.get("tiers")) or bool(wd.get("hubs")),
            "hubs": wd.get("hubs") or [],
            "tier_info": wd.get("tier_info") or {},
            "note": wd.get("note") or "",
        })
    # 排序：有数据的在前
    out.sort(key=lambda x: (not x["has_data"], x["key"] != "cetus"))
    return {"worlds": out, "updated": time.time()}


if __name__ == "__main__":
    r = fetch()
    for w in r["worlds"]:
        print(f"{w['name']}: {len(w['jobs'])} 个赏金（剩余 {w['left']}）")
        for j in w["jobs"][:3]:
            print(f"   {j['levels']} 级 轮次={j['rotation']} 奖励={len(j['rewards'])} 条")
