# -*- coding: utf-8 -*-
"""遗物兑换路径：官方 worldState 瓦齐娅轮换 + 官方页面确认的兑换方式"""
import json
import os
import sys
import time

# 官方页面确认的兑换方式（来源：warframe.com Prime Resurgence / Prime Legends 页）
EXCHANGE_PATHS = [
    ("瓦齐娅（Prime 重生）", "用精华（Aya）兑换当前轮换的 Vault 遗物"),
    ("集团遗物包", "用集团声望购买遗物包（随机遗物，不能指定）"),
    ("游戏内商城", "用白金购买遗物包（随机遗物，不能指定）"),
    ("卡图拉斯特（佩里塔）", "用切割之刃集团声望购买遗物（轮换库存）"),
    ("玩家交易", "遗物可与其他玩家交易（火星 Maroo 市集 / 道场）"),
]

_VARZIA = {"ts": 0, "relics": set()}


def _base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _load_relic_un():
    for fp in [os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_relic_un.json"),
               os.path.join(_base_dir(), "data_relic_un.json")]:
        try:
            with open(fp, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return {}


def varzia_relics(ttl=600):
    """当前瓦齐娅轮换可兑换的遗物基础名集合（带缓存）"""
    if time.time() - _VARZIA["ts"] < ttl and _VARZIA["relics"]:
        return _VARZIA["relics"]
    relics = set()
    try:
        import requests
        d = requests.get("https://api.warframe.com/cdn/worldState.php",
                         headers={"User-Agent": "WF-Assistant"}, timeout=20).json()
        un_map = _load_relic_un()
        for t in (d.get("PrimeVaultTraders") or []):
            for m in (t.get("Manifest") or []):
                un = m.get("ItemType") or ""
                if "VoidProjection" not in un:
                    continue
                # 路径前缀差异：/Lotus/StoreItems/... vs /Lotus/...
                un2 = un.replace("/Lotus/StoreItems/", "/Lotus/")
                base = un_map.get(un) or un_map.get(un2)
                if base:
                    relics.add(base)
    except Exception:
        pass
    _VARZIA["ts"] = time.time()
    _VARZIA["relics"] = relics
    return relics


def exchange_info(base, vaulted):
    """遗物兑换信息 → {paths, varzia, note}"""
    paths = list(EXCHANGE_PATHS)
    varzia_hit = False
    try:
        cur = varzia_relics()
        if cur and base in cur:
            varzia_hit = True
    except Exception:
        pass
    if varzia_hit:
        note = "该遗物当前在瓦齐娅轮换中 → 可用精华兑换（确认于官方 worldState）"
    elif vaulted:
        note = "已绝版：未在本次瓦齐娅轮换中 → 兑换途径：无（只能等轮换或玩家交易）"
    else:
        note = "当前版本遗物：任务可掉落；兑换途径：无（遗物包只能随机开出）"
    return {"paths": paths, "varzia": varzia_hit, "note": note}
