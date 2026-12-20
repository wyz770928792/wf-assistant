# -*- coding: utf-8 -*-
"""WF-Assistant 群聊机器人核心：自然语言意图识别 + 回答生成

不依赖任何 QQ 协议库——只做「文本 → 回复文本」，可单独测试，
也可被 bot.py（OneBot 11 / NapCat）或其他平台复用。
"""
import re
import time

HELP_TEXT = """🤖 WF-Assistant 群助手
直接 @我 说人话就行，例如：
· 持久力 Prime 多少钱
· 刀哥 什么价
· 地球赏金 / 熔城赏金
· Kullervo 遗物 / 后纪 K14 在哪
· 世界状态 / 裂隙 / 突击
· Excalibur 属性
· Baro 卖什么 / 每日特惠
· 信条武器 / 终幕武器（当前轮换元素加成）
· 信条·集议 / 终幕·噬轮 什么价
· 帮助"""

# 世界别名（赏金）
WORLD_ALIASES = [
    ("cetus", ["地球", "希图斯", "夜灵", "平原"]),
    ("solaris", ["金星", "福尔图娜", "奥布山谷"]),
    ("deimos", ["火卫二", "魔胎"]),
    ("entrati_lab", ["解剖圣所", "实验室", "圣所"]),
    ("hex", ["霍瓦尼亚", "1999", "六人组", "霍瓦", "霍勒"]),
    ("zariman", ["扎里曼"]),
    ("tau", ["熔城", "tau", "fornax", "福纳克斯"]),
]

STRIP_WORDS = [
    "帮我", "请问", "查一下", "查价", "查", "看看", "一下", "查查",
    "价格", "多少钱", "多少", "几p", "几P", "最低价", "最低", "报价",
    "卖多少", "买多少", "价值", "现在", "目前",
    "什么价", "啥价", "价钱", "价位", "行情", "怎么卖", "多少p", "多少P", "几多", "啥价格",
    "在哪刷", "在哪掉", "哪里出", "在哪获得", "怎么获得", "在哪", "掉落",
    "遗物", "核桃", "属性", "技能", "被动", "介绍", "资料", "百科", "怎么样", "强不强",
    "的", "呢", "吗", "啊", "呀", "吧", "呗", "？", "?", "。", "，", "！", "!", "、",
]

HELP_WORDS = ["帮助", "菜单", "怎么用", "你能做什么", "能做什么", "功能", "help", "命令", "有什么能"]
WORLD_WORDS = ["世界状态", "裂隙", "裂缝", "突击", "入侵", "周期", "天气", "平原时间", "夜灵时间"]
VENDOR_WORDS = ["商人", "baro", "虚空商人", "巴洛", "瓦奇娅", "瓦兹娅", "varzia", "特惠",
                "darvo", "达尔沃", "泰辛", "言录使"]
ROTATION_WORDS = ["轮换", "ergo", "glast", "埃莉诺", "终幕武器", "信条武器", "coda", "tenet",
                  "本周信条", "本周终幕", "信条轮换", "终幕轮换"]
WIKI_WORDS = ["属性", "技能", "被动", "资料", "百科", "介绍", "怎么样", "强不强", "是什么"]
RELIC_NAME_RE = re.compile(r"(古纪|前纪|中纪|后纪|安魂)\s*[A-Za-z]?\d*|\b(lith|meso|neo|axi)\b", re.I)


def clean_text(text):
    """去掉 @、CQ 码、多余空白"""
    t = (text or "").strip()
    t = re.sub(r"\[CQ:at,[^\]]+\]", " ", t)
    t = re.sub(r"@\S+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.strip(" ，。！？!?~～")


def app_dir():
    import os
    return os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")


def _world_key(t):
    low = t.lower()
    for key, kws in WORLD_ALIASES:
        for kw in kws:
            if kw in t or kw.lower() in low:
                return key
    return None


def _extract_item(t):
    s = t
    for w in STRIP_WORDS:
        s = s.replace(w, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _rank_label(rank, maxr):
    if rank is None:
        return "全部等级"
    return "满级" if rank == maxr else f"等级 {rank}"


def _fmt_num(x):
    try:
        x = float(x)
        return f"{x:g}"
    except Exception:
        return str(x)


def _alias_targets(item):
    """短名/俗称 → 候选 [(zh, en, slug)]，优先「一套」"""
    import match as matcher
    try:
        cands = matcher.search_items(item, 12)
    except Exception:
        return []
    if not cands:
        return []
    sets = [c for c in cands if (c[2] or "").endswith("_set") or (c[0] or "").endswith("一套")]
    if sets:
        return sets[:3]
    return cands[:5]


# ---------------- 查价 ----------------
def price_reply(item_text, disp=None):
    import api
    import match as matcher
    info = api.query_price(item_text)
    if not disp:
        disp = info["slug"].replace("_", " ").title()
        try:
            m = matcher._best_for(item_text)
            if m:
                disp = m[3] or m[4] or disp
        except Exception:
            pass
    ranks = info.get("ranks") or []
    sel_rank = None
    if len(ranks) > 1:
        sel_rank = 0 if 0 in ranks else min(ranks)
        try:
            info = api.query_price(info["slug"], sel_rank)
        except Exception:
            pass
    maxr = max(ranks) if ranks else 0
    subs = info.get("subtypes") or []
    sel_sub = info.get("subtype") if len(subs) > 1 else None
    _parts = []
    if sel_rank is not None:
        _parts.append(_rank_label(sel_rank, maxr))
    if sel_sub:
        _parts.append(api.subtype_zh(sel_sub))
    rtxt = ("（" + " · ".join(_parts) + "）") if _parts else ""
    lines = [f"🔍 {disp}{rtxt}"]
    mn = info.get("min_sell")
    if mn is not None:
        lines.append(f"最低 {mn}p ｜ 均价 {info['avg_sell']}p ｜ 最高 {info['max_sell']}p")
        lines.append(f"来源：{info.get('basis')}（{info.get('n_basis')} 个）｜ 在售 {info.get('n_sell')} 个")
        lines.append(f"建议上架：{max(1, mn - 1)}p")
    else:
        lines.append("目前没有卖单")
    if len(ranks) > 1:
        by = info.get("by_rank") or {}
        parts = []
        for r in ranks:
            d = by.get(r) or {}
            if d.get("min") is not None:
                parts.append(f"{'满级' if r == maxr else r}:{d['min']}p")
        if parts:
            lines.append("各等级：" + " ｜ ".join(parts))
    return "\n".join(lines)


# ---------------- 赏金 ----------------
def bounty_reply(world_key=None):
    import bounty
    d = bounty.fetch()
    worlds = d.get("worlds") or []
    if world_key:
        w = next((x for x in worlds if x.get("key") == world_key), None)
        if not w:
            return "没找到这个世界的赏金，可试：地球 / 金星 / 火卫二 / 解剖圣所 / 霍瓦尼亚 / 扎里曼 / 熔城"
        lines = [f"🎯 {w.get('name')} · 轮换剩余 {w.get('left', '-')}"]
        hubs = w.get("hubs") or []
        if hubs:
            for h in hubs:
                lines.append(f"· {h.get('name')}：{h.get('reward', '')}")
                if h.get("missions"):
                    lines.append("  任务类型：" + " / ".join(h["missions"]))
            ti = w.get("tier_info") or {}
            if ti.get("levels"):
                lines.append("档位：" + " ｜ ".join(ti["levels"]))
            if ti.get("standing"):
                lines.append("声望：" + " ｜ ".join(ti["standing"]))
        jobs = w.get("jobs") or []
        if jobs:
            for j in jobs:
                rot = f" · {j.get('rotation')} 轮" if j.get("rotation") else ""
                jt = j.get("job_type_zh") or ""
                head = (jt + " · " if jt else "") + f"{j.get('levels', '?')} 级{rot}"
                if j.get("endless"):
                    head += " · 无尽"
                if j.get("mastery"):
                    head += f" · 段位{j.get('mastery')}"
                if j.get("rotation_fallback"):
                    head += "（该轮次暂无表，奖励为参考）"
                lines.append(head)
                rw = j.get("rewards") or []
                if rw:
                    top = sorted(rw, key=lambda x: -(x.get("p") or 0))[:6]
                    txt = "、".join(f"{x.get('n')}({_fmt_num(x.get('p'))}%)" for x in top)
                    more = f" 等 {len(rw)} 件" if len(rw) > 6 else ""
                    lines.append("  " + txt + more)
        return "\n".join(lines)
    lines = ["🎯 当前赏金（说「地球赏金」这种可看详情）"]
    for w in worlds:
        if w.get("has_data"):
            n = len(w.get("jobs") or [])
            lines.append(f"· {w.get('name')}：{n} 个赏金 ｜ 剩余 {w.get('left', '-')}")
    return "\n".join(lines)


# ---------------- 遗物 ----------------
_RAR = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}


def _rar(s):
    return _RAR.get(s, s or "")


def _where(w):
    """掉落地点：星球·节点（任务）A轮（缺项省略）"""
    planet = w.get("planet") or ""
    node = w.get("node") or ""
    mode = w.get("mode") or ""
    rot = w.get("rotation")
    txt = f"{planet}·{node}" if planet else str(node)
    if mode:
        txt += f"（{mode}）"
    if rot:
        txt += f" {rot}轮"
    return txt


def _relic_detail_text(base):
    import relics
    import relic_exchange as rex
    rv = relics.relic_view(base)
    if not rv:
        return None
    lines = [f"💎 {rv['zh']}" + (" · 已绝版" if rv.get("vaulted") else "")]
    where = rv.get("where") or []
    if where:
        lines.append(f"掉落地点（{len(where)} 处）：")
        for w in where[:5]:
            lines.append(f"  {_where(w)} {_fmt_num(w.get('chance'))}%")
        if len(where) > 5:
            lines.append(f"  …还有 {len(where) - 5} 处")
    else:
        lines.append("任务掉落：无（已绝版）")
    try:
        info = rex.exchange_info(base, rv.get("vaulted", True))
        if info.get("varzia"):
            lines.append("兑换：瓦奇娅当前轮换中 → 可用精华兑换 ✓")
        else:
            lines.append("兑换：无（不在瓦奇娅轮换中）")
    except Exception:
        pass
    rw = rv.get("rewards") or []
    if rw:
        lines.append("掉落内容：")
        for x in rw[:6]:
            lines.append(f"  {_rar(x.get('rarity'))} {_fmt_num(x.get('chance'))}% {x.get('zh') or x.get('item')}")
    return "\n".join(lines)


def relic_reply(text):
    import relics
    # 1) 直接匹配遗物名
    rels = relics.search(text, 3)
    if rels:
        base = rels[0][0]
        r = _relic_detail_text(base)
        if r:
            return r
    # 2) 部件 → 遗物
    item = _extract_item(text)
    hits = relics.search_item(text, 3)
    if not hits and item:
        hits = relics.search_item(item, 3)
    if hits:
        lines = []
        for en, zh, rels2 in hits[:2]:
            lines.append(f"💎 {zh}")
            for rl in rels2[:6]:
                loc = ""
                if rl.get("where"):
                    loc = f" · 如 {_where(rl['where'][0])}"
                lines.append(f"  {rl['zh']} {_rar(rl.get('rarity'))} {_fmt_num(rl.get('chance'))}%{loc}"
                             + (" · 已绝版" if rl.get("vaulted") else ""))
            if len(rels2) > 6:
                lines.append(f"  …共 {len(rels2)} 个遗物")
        lines.append("（说「后纪 K14」可看该遗物的掉落和获取地点）")
        return "\n".join(lines)
    return None


# ---------------- 世界状态 ----------------
def world_reply(text=""):
    import world
    d = world.fetch()
    lines = ["🌍 世界状态"]
    want = text or ""
    show_all = not any(w in want for w in ("裂隙", "裂缝", "突击", "入侵", "周期", "天气", "时间"))
    if show_all or "突击" in want:
        s = d.get("sortie")
        if s:
            lines.append(f"▸ 突击（剩 {s.get('left')}）：{s.get('boss')}")
            for m in s.get("missions") or []:
                lines.append("  " + m)
        else:
            lines.append("▸ 突击：暂无")
    lines.append("▸ 仲裁：官方接口已移除该数据")
    if show_all or any(w in want for w in ("裂隙", "裂缝")):
        fis = d.get("fissures") or []
        if fis:
            lines.append(f"▸ 虚空裂隙（{len(fis)} 个）：")
            for f in fis[:8]:
                hp = " [钢铁]" if f.get("hard") else ""
                lines.append(f"  {f.get('tier')} {f.get('mission')} {f.get('place') or ''} 剩{f.get('left')}{hp}")
            if len(fis) > 8:
                lines.append(f"  …共 {len(fis)} 个")
        else:
            lines.append("▸ 虚空裂隙：暂无")
    if show_all or any(w in want for w in ("周期", "天气", "时间")):
        cyc = d.get("cycles") or {}
        parts = []
        if "cetus" in cyc:
            parts.append(f"希图斯 {cyc['cetus']['state']}（剩{cyc['cetus']['left']}）")
        if "vallis" in cyc:
            parts.append(f"奥布山谷 {cyc['vallis']['state']}（剩{cyc['vallis']['left']}）")
        if "cambion" in cyc:
            parts.append(f"魔胎 {cyc['cambion']['state']}（剩{cyc['cambion']['left']}）")
        if "earth" in cyc:
            parts.append(f"地球 {cyc['earth']['state']}（剩{cyc['earth']['left']}）")
        if parts:
            lines.append("▸ 周期：" + " ｜ ".join(parts))
    if show_all or "入侵" in want:
        n = d.get("invasion")
        if n:
            lines.append(f"▸ 入侵：{n} 个")
    vt = d.get("void_trader")
    if vt and show_all:
        lines.append(f"▸ 虚空商人：{vt.get('status')}（{vt.get('left')}）")
    return "\n".join(lines)


# ---------------- 商人 ----------------
def vendor_reply(text=""):
    import vendors
    try:
        data = vendors.fetch(with_price=False)
    except Exception:
        return "商人数据暂时获取失败，稍后再试"
    t = text or ""
    low = t.lower()
    if "baro" in low or "虚空商人" in t or "巴洛" in t:
        b = data.get("baro")
        if not b:
            return "目前没有虚空商人数据"
        lines = [f"🛒 虚空商人：{b.get('status')}（剩 {b.get('left')}）"]
        for it in (b.get("items") or [])[:15]:
            lines.append(f"· {it.get('name')}  杜卡德 {it.get('ducats')} / 现金 {it.get('credits')}")
        if len(b.get("items") or []) > 15:
            lines.append(f"…共 {len(b.get('items') or [])} 件")
        return "\n".join(lines)
    if "瓦奇娅" in t or "瓦兹娅" in t or "varzia" in low or "宝库" in t:
        v = data.get("varzia")
        if not v:
            return "目前没有瓦奇娅数据"
        items = v.get("items") or []
        lines = [f"🛒 瓦奇娅（Prime 宝库）· {len(items)} 件"]
        for it in items[:15]:
            lines.append(f"· {it.get('name')}  {it.get('price')}{it.get('cur', '')}")
        if len(items) > 15:
            lines.append(f"…共 {len(items)} 件")
        return "\n".join(lines)
    if "特惠" in t or "darvo" in low or "达尔沃" in t:
        d = data.get("darvo")
        if not d:
            return "目前没有每日特惠"
        return (f"🛒 每日特惠：{d.get('name')}\n"
                f"原价 {d.get('original')} → 现价 {d.get('sale')}（-{d.get('discount')}%）\n"
                f"剩余 {d.get('left')}")
    # 总览
    lines = ["🛒 商人"]
    b = data.get("baro")
    if b:
        lines.append(f"· 虚空商人：{b.get('status')}（剩 {b.get('left')}）")
    d = data.get("darvo")
    if d:
        lines.append(f"· 每日特惠：{d.get('name')} {d.get('original')}→{d.get('sale')}（-{d.get('discount')}%）")
    v = data.get("varzia")
    if v:
        lines.append(f"· 瓦奇娅：{len(v.get('items') or [])} 件")
    t2 = data.get("teshin")
    if t2:
        lines.append(f"· 泰辛钢铁之路：{len(t2.get('items') or [])} 件")
    lines.append("（说「Baro 卖什么」「每日特惠」「瓦奇娅」看详情）")
    return "\n".join(lines)


# ---------------- 百科 ----------------
def wiki_reply(text):
    import wiki
    import relics
    cands = wiki.search(text, 1)
    if not cands:
        return None
    it = cands[0]
    if it.get("is_relic") or it.get("c") == "Relics":
        base = it.get("base")
        if not base:
            nm = it.get("n") or ""
            base = nm
            for q in ("Intact", "Exceptional", "Flawless", "Radiant"):
                if nm.endswith(" " + q):
                    base = nm[: -len(q) - 1]
                    break
        r = _relic_detail_text(base)
        if r:
            return r
    lines = [f"📖 {it.get('z') or it.get('n')}"]
    lines.append(f"{wiki.cat_zh(it.get('c'))} · {it.get('t') or '-'}")
    if it.get("m") is not None:
        lines.append(f"段位要求：{it.get('m')}")
    if it.get("tr"):
        lines.append("可交易：是")
    if it.get("dc"):
        lines.append(f"杜卡德：{it.get('dc')}")
    for k, v in (it.get("s") or {}).items():
        lines.append(f"{k}：{v}")
    if it.get("d"):
        lines.append("说明：" + str(it["d"])[:150])
    try:
        rel = relics.for_item(it.get("n") or "")
    except Exception:
        rel = []
    if rel:
        lines.append("遗物来源：" + "、".join(f"{r['zh']}({r['rarity']})" for r in rel[:4]))
    return "\n".join(lines)


# ---------------- 总路由 ----------------
def adversary_reply(text):
    """信条·/终幕· 武器：本周轮换（元素+%）或 姐妹拍卖价；不是这类武器返回 None"""
    import rotation
    import api
    t = text or ""
    low = t.lower()
    if not ("信条" in t or "终幕" in t or "tenet" in low or "coda" in low):
        return None
    data = rotation.get()
    # 1) 当前轮换里有这把 → 直接报元素/加成 + 剩余时间
    if data:
        for which in ("tenet", "coda"):
            for w in rotation.weapons_sorted(which, data):
                names = [w.get("zh") or "", w.get("en") or ""]
                hit = any(n and (n in t or n.replace("·", "") in t.replace("·", "")) for n in names)
                if not hit:
                    continue
                dd = data.get(which) or {}
                left = rotation.remaining_text(dd.get("next") or 0)
                batch = f"第 {dd['batch']} 批 · " if dd.get("batch") else ""
                extra = "" if data.get("live") else "（⚠ 离线快照，可能过期）"
                return (f"🔫 {w['zh']}（{w['en']}）本周在轮换中{extra}\n"
                        f"元素：{w['element_zh']} {w['pct']:g}%\n"
                        f"商店：{rotation.shop_text(which, data)}\n"
                        f"剩余：{left}（{batch}每 4 天 00:00 UTC 换）")
    # 2) 姐妹（信条）武器 → 看 WFM 拍卖价
    try:
        sw = api.sister_weapons()
        hit = None
        for w in sw:
            zh = api.weapon_name(w, "zh-hans")
            en = api.weapon_name(w, "en")
            if (zh and (zh in t or zh.replace("·", "") in t.replace("·", ""))) or (en and en.lower() in low):
                hit = w
                break
        if hit:
            slug = hit.get("slug")
            zh = api.weapon_name(hit, "zh-hans")
            aucs = api.search_auctions("sister", slug, "price_asc")
            vis = [a for a in aucs if a.get("visible")]
            if not vis:
                return f"🔍 {zh}（姐妹·信条武器）\n暂时没有拍卖"
            directs = [a for a in vis if a.get("is_direct_sell") and a.get("buyout_price")]
            ing = [a for a in directs
                   if ((a.get("owner") or {}).get("status") or "").lower() == "ingame"]
            lines = [f"🔍 {zh}（姐妹·信条武器，WM 拍卖）"]
            if ing:
                lines.append(f"游戏中一口价最低：{min(a['buyout_price'] for a in ing)}p")
            if directs:
                lines.append(f"全部一口价最低：{min(a['buyout_price'] for a in directs)}p")
            lines.append(f"在拍 {len(vis)} 条")
            lines.append("（在「玄骸搜索」页搜这把武器，可按元素%/幻纹筛选并联系卖家）")
            return "\n".join(lines)
    except Exception:
        pass
    return None


def rotation_reply(text=""):
    """信条武器（Ergo Glast）/ 终幕武器（埃莉诺）轮换：武器 + 元素 + 加成%"""
    import rotation
    t = text or ""
    low = t.lower()
    data = rotation.get()
    if not data:
        return "轮换数据获取失败，稍后再试"
    which_list = []
    if "终幕" in t or "coda" in low or "埃莉诺" in t:
        which_list.append("coda")
    if "信条" in t or "tenet" in low or "ergo" in low or "glast" in low:
        which_list.append("tenet")
    if not which_list:
        which_list = ["tenet", "coda"]
    parts = [rotation.summary_text(w, data) for w in which_list]
    parts.append("（数据来自 wiki.warframe.com 玩家上报；每 4 天 00:00 UTC 轮换）")
    return "\n\n".join(parts)


def handle(text):
    """文本 → 回复文本"""
    t = clean_text(text)
    if not t:
        return HELP_TEXT
    low = t.lower()

    if any(w in t or w in low for w in HELP_WORDS):
        return HELP_TEXT

    if any(w in t for w in WORLD_WORDS):
        try:
            return world_reply(t)
        except Exception as e:
            return f"世界状态获取失败：{str(e)[:50]}"

    if "赏金" in t:
        try:
            return bounty_reply(_world_key(t))
        except Exception as e:
            return f"赏金获取失败：{str(e)[:50]}"

    if ("遗物" in t or "核桃" in t or RELIC_NAME_RE.search(t)):
        try:
            r = relic_reply(t)
        except Exception as e:
            r = None
        if r:
            return r
        # 没找到遗物 → 继续走下面的逻辑

    if any(w in t or w in low for w in VENDOR_WORDS):
        try:
            return vendor_reply(t)
        except Exception as e:
            return f"商人数据获取失败：{str(e)[:50]}"

    if (any(w in t or w in low for w in ROTATION_WORDS)
            or t.strip() in ("终幕", "信条", "终幕武器", "信条武器", "轮换商店")):
        try:
            return rotation_reply(t)
        except Exception as e:
            return f"轮换数据获取失败：{str(e)[:50]}"

    if "信条" in t or "终幕" in t or "tenet" in low or "coda" in low:
        try:
            r = adversary_reply(t)
        except Exception:
            r = None
        if r:
            return r

    if any(w in t for w in WIKI_WORDS):
        try:
            r = wiki_reply(t)
        except Exception as e:
            r = None
        if r:
            return r

    # 默认：查价
    item = _extract_item(t)
    if item:
        # 短名/俗称（如 刀哥、诺娃、摸尸、诺娃一套）→ 优先整套
        try:
            import match as matcher
            _alias_used = matcher.apply_aliases(item) != item
            base = item[:-2] if item.endswith("一套") else item
            if item.endswith("一套") or _alias_used:
                targets = _alias_targets(base)
                if targets:
                    zh, en, slug = targets[0]
                    return price_reply(slug, disp=zh)
        except Exception:
            pass
        try:
            return price_reply(item)
        except Exception:
            pass

    # 百科兜底
    try:
        r = wiki_reply(t)
    except Exception:
        r = None
    if r:
        return r

    # 给建议
    try:
        import match as matcher
        sug = matcher.suggest(t, 5)
    except Exception:
        sug = []
    if sug:
        names = [s[1] for s in sug if len(s) > 1]
        return "没找到「%s」，你是不是想找：\n%s\n（也可以直接问「帮助」）" % (
            t, "\n".join("· " + n for n in names[:5]))
    return "没听懂这个…\n" + HELP_TEXT
