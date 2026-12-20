# -*- coding: utf-8 -*-
"""赏金任务：官方 worldState 当前赏金（任务类型/等级/轮次/段位/无尽/经验）+ 本地分阶段奖励表"""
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

# 中文维基「赏金」页的任务类型（玩家熟悉的叫法；每个世界可出现的类型）
# 单阶段标准赏金：直接是标准任务类型；多阶段赏金：每期随机 3~5 个阶段，从下列类型里组合
TASK_TYPES = {
    "cetus": ["护送无人机", "刺杀", "救援", "捕获", "破坏补给", "防御重甲金库",
              "解放营地", "寻找储藏舱", "消灭一定数量的敌人"],
    "solaris": ["刺杀", "间谍", "挖掘", "拦截物资", "停用无人机", "伏击线圈滚轮",
                "搜寻索拉里斯营地", "寻找储藏舱", "消灭一定数量的敌人"],
    "deimos": ["挖掘", "破坏囊巢", "收集区域样本", "刺杀高危感染体", "寻找资源舱",
               "帮助幸存Grineer小队击杀敌人", "帮助Corpus研究员收集数据", "区域防御"],
    "entrati_lab": ["歼灭", "元素转换", "刺杀", "镜像防御", "中断", "生存"],
    "hex": ["歼灭", "地狱净化", "传承种收割", "舞台防御", "刺杀"],
    "zariman": ["歼灭", "移动防御", "虚空覆涌", "虚空洪流", "虚空决战"],
}


def task_types(world_key):
    """该世界赏金可能出现的任务类型（中文维基「赏金」页）"""
    return list(TASK_TYPES.get(world_key) or [])


# 阶段中文名（官方掉落表 stage 字段）
STAGE_ZH = {
    "Stage 1": "阶段 1",
    "Stage 2, Stage 3 of 4, and Stage 3 of 5": "阶段 2 / 阶段 3（4 阶段赏金）/ 阶段 3（5 阶段赏金）",
    "Stage 4 of 5": "阶段 4（5 阶段赏金）",
    "Final Stage": "最终阶段",
    "Final stage": "最终阶段",
    "First Completion": "首次完成",
    "Subsequent Completions": "后续完成",
}
STAGE_ORDER = ["Stage 1", "Stage 2, Stage 3 of 4, and Stage 3 of 5", "Stage 4 of 5",
               "Final Stage", "Final stage", "First Completion", "Subsequent Completions"]
RARITY_ZH = {"Common": "普通", "Uncommon": "非普通", "Rare": "稀有", "Legendary": "传说"}


def stage_zh(s):
    s = (s or "").strip()
    return STAGE_ZH.get(s, s or "阶段奖励")


def stage_rank(s):
    try:
        return STAGE_ORDER.index((s or "").strip())
    except ValueError:
        return 99


# jobType（worldState 内部任务名）→ 每个赏金卡片上显示的「任务类型」
# 标准任务用中文维基「任务」页的叫法（刺杀/破坏补给/救援/挖掘/防御/生存/歼灭…）；
# 开放地形专属赏金用游戏内维基「赏金」页 / 隔离库页的叫法（无尽净化/区域防御/钥匙部件/回收神器/资源保护/隔离库…）
JOB_TYPE_ZH = [
    ("EndlessPurify", "无尽净化"),
    ("AreaDefense", "区域防御"),
    ("KeyPieces", "钥匙部件"),
    ("ArtifactJobRecovery", "回收神器"),
    ("ArtifactJobExcavation", "挖掘"),
    ("WetworkJobAssassinate", "刺杀"),
    ("PreservationJobDefense", "防御"),
    ("PreservationJobResource", "资源保护"),
    ("TheftJobExcavation", "挖掘"),
    ("ReclamationBountyTheft", "回收"),
    ("ReclamationBountyCache", "寻找储藏舱"),
    ("SabotageBountySab", "破坏补给"),
    ("AssassinateBountyAss", "刺杀"),
    ("AssassinateBountyCap", "刺杀"),
    ("RescueBountyResc", "救援"),
    ("AttritionBountyLib", "解放营地"),
    ("NarmerVenusCull", "歼灭"),
    ("Assassinate", "刺杀"),
    ("Sabotage", "破坏"),
    ("Rescue", "救援"),
    ("Excavation", "挖掘"),
    ("Excavate", "挖掘"),
    ("Defense", "防御"),
    ("Survivor", "生存"),
    ("Exterminate", "歼灭"),
    ("Cull", "歼灭"),
    ("Reclamation", "回收"),
    ("Attrition", "消耗"),
]


def job_type_zh(job_type="", deck="", raw=""):
    """每个赏金的任务类型：按 jobType（必要时看奖励表名）映射成玩家熟悉的类型名。
    识别不了时回退：合一众赏金 / 隔离库赏金 / 赏金。"""
    s = ((job_type or "") + " " + (deck or "")).lower()
    out = ""
    for key, zh in JOB_TYPE_ZH:
        if key.lower() in s:
            out = zh
            break
    if not out:
        if "vault" in s:
            out = "隔离库赏金"
        elif "narmer" in s:
            out = "合一众赏金"
        else:
            out = "赏金"
    if "narmer" in s and "合一众" not in out:
        out += "（合一众）"
    return out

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


def _tier_hint_terms(job_type, deck):
    """根据 jobType / 奖励表名，推断应优先匹配的档位 raw 关键字。
    （同一等级可能有多个档位：如 30-40 同时有 魔胎之境赏金 / 隔离库 / 奥罗金隔离库）"""
    s = ((job_type or "") + " " + (deck or "")).lower()
    if "arcana" in s:
        return ["arcana isolation vault"]
    if "vault" in s:
        return ["isolation vault"]
    if "ghoul" in s:
        return ["ghoul bounty"]
    if "plague" in s:
        return ["plague star"]
    if "profit" in s:
        return ["profit-taker"]
    if any(k in s for k in ("keypieces", "areadefense", "endlesspurify", "survivor", "excavate", "cambion")):
        return ["cambion drift bounty"]
    if any(k in s for k in ("cetus", "reclamation", "assassinatebounty", "sabotagebounty",
                            "rescuebounty", "attritionbounty")):
        return ["cetus bounty"]
    if any(k in s for k in ("venus", "orbvallis", "artifact", "wetwork", "preservation", "theft")):
        return ["orb vallis bounty"]
    return []


def _find_tier(tiers, levels, job_type="", deck=""):
    """按等级区间 + 任务类型/奖励表名 找档位（等级重名时用 hint 区分）"""
    lv = (levels or "").strip()
    cands = [t for t in tiers if t.get("levels") == lv]
    if not cands:
        # 模糊：解析数字数量接近
        try:
            a, b = [int(x) for x in lv.split("-")]
        except Exception:
            return None
        best_d = 999
        for t in tiers:
            try:
                x, y = [int(v) for v in t.get("levels", "").split("-")]
            except Exception:
                continue
            d = abs(x - a) + abs(y - b)
            if d < best_d:
                best_d = d
                cands = [t]
            elif d == best_d:
                cands.append(t)
    if not cands:
        return None
    hints = _tier_hint_terms(job_type, deck)
    if hints:
        for t in cands:
            raw = (t.get("raw") or "").lower()
            if any(h in raw for h in hints):
                return t
    # 没有提示：优先普通赏金档位，避开活动 / 特殊档位
    for t in cands:
        raw = (t.get("raw") or "").lower()
        if "bounty" in raw and not any(k in raw for k in ("ghoul", "plague", "profit-taker", "isolation vault")):
            return t
    return cands[0]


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
            job_type = j.get("jobType") or ""
            rot = _rotation(deck)
            tier = _find_tier(wd.get("tiers") or [], levels, job_type, deck)
            rewards = []
            rot_fallback = False
            if tier:
                if rot and tier.get(rot):
                    rewards = tier[rot]
                elif rot:
                    # 该档位没有这一轮的掉落表：合并已有轮次并标记（界面会提示可能含其他轮次）
                    rot_fallback = True
                    pool = []
                    for r2 in ("A", "B", "C"):
                        pool.extend(tier.get(r2) or [])
                    rewards = pool
                else:
                    rot_fallback = True
                    pool = []
                    for r2 in ("A", "B", "C"):
                        pool.extend(tier.get(r2) or [])
                    rewards = pool
            all_rot = {}
            if tier:
                for r2 in ("A", "B", "C"):
                    if tier.get(r2):
                        all_rot[r2] = tier[r2]
            jobs.append({
                "levels": levels,
                "rotation": rot,
                "rotation_fallback": rot_fallback,
                "all": all_rot,
                "deck": deck.rsplit("/", 1)[-1],
                "job_type": job_type.rsplit("/", 1)[-1],
                "job_type_zh": job_type_zh(job_type, deck, (tier or {}).get("raw") or ""),
                "tier_raw": (tier or {}).get("raw") or "",
                "min_level": min_lv,
                "max_level": max_lv,
                "mastery": j.get("masteryReq"),
                "endless": bool(j.get("endless")),
                "xp": j.get("xpAmounts") or [],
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
                                 "rotation_fallback": False,
                                 "deck": "", "job_type": "",
                                 "job_type_zh": " / ".join(task_types(key)),
                                 "all": {"固定": pool},
                                 "tier_raw": t.get("raw", ""),
                                 "rewards": pool,
                                 "min_level": None, "max_level": None, "mastery": None,
                                 "endless": False, "xp": []})
        out.append({
            "key": key,
            "name": wd.get("name") or key,
            "left": _remain(exp),
            "task_types": task_types(key),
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
            print(f"   {j.get('job_type_zh','')} {j['levels']} 级 轮次={j['rotation']} 档位={j.get('tier_raw','')} 奖励={len(j['rewards'])} 条")
