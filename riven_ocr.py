# -*- coding: utf-8 -*-
"""紫卡截图识别：OCR 出词条、武器、段位"""
import re
import api

_RAPID = None

STAT_RE = re.compile(r'([+\-]?)\s*([\d.]+)\s*%\s*(.+)')
MULT_RE = re.compile(r'[xX×]\s*([\d.]+)\s*(.+)')
MR_RE = re.compile(r'段位\s*(\d+)')

# 游戏里的中文词条名 → WM 词条 slug（两边叫法不同时用）
SYNONYMS = {
    "暴击几率": "critical_chance", "暴击率": "critical_chance",
    "暴击伤害": "critical_damage",
    "伤害": "base_damage_/_melee_damage",
    "基础伤害": "base_damage_/_melee_damage",
    "多重射击": "multishot", "多重": "multishot",
    "射速": "fire_rate_/_attack_speed",
    "攻击速度": "fire_rate_/_attack_speed",
    "射速/攻击速度": "fire_rate_/_attack_speed",
    "触发几率": "status_chance", "触发时间": "status_duration",
    "攻击范围": "range", "范围": "range",
    "装填速度": "reload_speed", "弹匣容量": "magazine_capacity",
    "穿透": "punch_through", "后坐力": "recoil", "变焦": "zoom",
    "弹药最大值": "ammo_maximum", "连击持续时间": "combo_duration",
    "毒素伤害": "toxin_damage", "冰冻伤害": "cold_damage",
    "火焰伤害": "heat_damage", "电击伤害": "electric_damage",
    "冲击伤害": "impact_damage", "切割伤害": "slash_damage",
    "穿刺伤害": "puncture_damage", "腐蚀伤害": "corrosive",
    "病毒伤害": "viral", "辐射伤害": "radiation", "毒气伤害": "gas",
    "磁力伤害": "magnetic", "爆炸伤害": "blast",
    "对grineer的伤害": "damage_vs_grineer",
    "对corpus的伤害": "damage_vs_corpus",
    "对infested的伤害": "damage_vs_infested",
    "处决伤害": "finisher_damage", "重击效率": "channeling_efficiency",
    "初始连击": "channeling_damage", "投射物速度": "projectile_speed",
    "弹药效率": "ammo_efficiency", "异常状态伤害": "status_damage",
    "重击准备速度": "heavy_attack_wind_up_speed",
    "震地攻击伤害": "slam_attack_damage",
    "削弱暴击几率": "weak_point_critical_chance",
    "削弱伤害": "weak_point_damage",
}


def _engine():
    global _RAPID
    if _RAPID is None:
        from rapidocr_onnxruntime import RapidOCR
        _RAPID = RapidOCR()
    return _RAPID


def ocr_lines(img):
    """返回 [(x1,y1,x2,y2,text,score)]，按从上到下排序。先放大 2x 再识别"""
    from PIL import Image
    eng = _engine()
    im2 = img.resize((int(img.width * 2), int(img.height * 2)), Image.LANCZOS)
    result, _ = eng(im2)
    out = []
    for box, text, score in (result or []):
        xs = [p[0] / 2 for p in box]
        ys = [p[1] / 2 for p in box]
        t = (text or "").strip()
        if t:
            out.append((min(xs), min(ys), max(xs), max(ys), t, score))
    out.sort(key=lambda b: (b[1], b[0]))
    return out


def _match_attr(name):
    """中文词条名 → (slug, 中文名)"""
    n = name.replace(" ", "").strip()
    if not n:
        return None
    # 1) 同义词表精确匹配
    low = n.lower()
    for k, slug in SYNONYMS.items():
        if low == k:
            try:
                for a in api.riven_attributes():
                    if a.get("slug") == slug:
                        return slug, api.weapon_name(a, "zh-hans")
            except Exception:
                pass
            return slug, n
    # 2) 与 WM 中文名比对
    try:
        attrs = api.riven_attributes()
    except Exception:
        return None
    best = None
    for a in attrs:
        zh = api.weapon_name(a, "zh-hans").replace(" ", "")
        if not zh:
            continue
        if zh == n:
            score = 9
        elif zh in n:
            score = 6 - abs(len(zh) - len(n)) * 0.5
        elif n in zh:
            score = 5 - abs(len(zh) - len(n)) * 0.5
        else:
            continue
        if best is None or score > best[0]:
            best = (score, a.get("slug"), api.weapon_name(a, "zh-hans"))
    if best:
        return best[1], best[2]
    return None


def _match_weapon(text):
    """从"舍杜 Critatis"这类行里找武器中文名 → (slug, 中文名)"""
    try:
        ws = api.riven_weapons()
    except Exception:
        return None
    best = None
    for w in ws:
        zh = api.weapon_name(w, "zh-hans").replace(" ", "")
        if not zh or len(zh) < 2:
            continue
        if zh in text.replace(" ", ""):
            if best is None or len(zh) > len(best[2]):
                best = (w.get("slug"), api.weapon_name(w, "zh-hans"), zh)
    if best:
        return best[0], best[1]
    return None


def parse(img):
    """识别紫卡截图 → dict(weapon, stats, mr, lines)"""
    lines = ocr_lines(img)
    stats = []
    mr = None
    weapon = None
    riven_name = None
    for (x1, y1, x2, y2, text, score) in lines:
        t = text.strip()
        m = MR_RE.search(t)
        if m:
            mr = int(m.group(1))
            continue
        mm = STAT_RE.search(t)
        if mm:
            sign = mm.group(1) or "+"
            try:
                val = float(mm.group(2))
            except Exception:
                continue
            stat_name = mm.group(3).strip()
            # 去掉括号说明，如 "射速（弓类武器效果加倍）" → "射速"
            stat_name = re.split(r'[（(\[【]', stat_name)[0]
            # 去掉尾巴的多余字符
            stat_name = re.sub(r'[^\u4e00-\u9fffA-Za-z/]+$', '', stat_name)
            attr = _match_attr(stat_name)
            if attr and len(stat_name) >= 2:
                stats.append({"slug": attr[0], "zh": attr[1],
                              "value": val, "positive": sign != "-"})
                continue
            # 百分比词条没匹配上，继续尝试倍率格式
        # 倍率词条：x1.71 对 Grineer 的伤害
        mm2 = MULT_RE.search(t)
        if mm2:
            try:
                val = float(mm2.group(1))
            except Exception:
                val = None
            if val is not None:
                stat_name = mm2.group(2).strip()
                stat_name = re.split(r'[（(\[【]', stat_name)[0]
                stat_name = re.sub(r'[^\u4e00-\u9fffA-Za-z/]+$', '', stat_name)
                attr = _match_attr(stat_name)
                if attr and len(stat_name) >= 2:
                    stats.append({"slug": attr[0], "zh": attr[1],
                                  "value": val, "positive": True, "mult": True})
                    continue
        # 紫卡英文名：单独一行、纯英文、无数字
        if riven_name is None and re.fullmatch(r"[A-Za-z][A-Za-z'\- ]{3,24}", t) \
                and not re.search(r"\d", t):
            riven_name = t.strip()
            continue
        # 武器名行（含中文且不是词条）
        if re.search(r'[\u4e00-\u9fff]', t) and len(t) <= 24 and not t.startswith("段位"):
            w = _match_weapon(t)
            if w:
                weapon = {"slug": w[0], "zh": w[1]}
                lat = re.findall(r"[A-Za-z][A-Za-z\-]*", t)
                if lat and riven_name is None:
                    riven_name = " ".join(lat)
    return {"weapon": weapon, "stats": stats, "mr": mr,
            "riven_name": riven_name, "lines": lines}
