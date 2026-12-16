# -*- coding: utf-8 -*-
"""截图批量上架流水线：截图 → OCR → 匹配物品 → 查价 → 批量挂单

原则：**识别到的文字全部保留**——能对上物品的给价格；对不上的也作为"未匹配行"
返回（带 OCR 原文和"可能是"提示），绝不再静默丢弃。
"""
import os
import re
import time

import screenshot_ocr as so
import match as matcher
import api

# OCR 行清理：末尾数量（x3 / ×2）、开头标记、状态后缀
_CLEAN_PATTERNS = [
    (re.compile(r"[（(]?\s*[xX×]\s*\d+\s*[)）]?\s*$"), ""),
    (re.compile(r"^\s*[✓✔√·•\-—]+\s*"), ""),
    (re.compile(r"\s*(已拥有|已装备|已入库|已制作)\s*$"), ""),
]


def _clean_line(t):
    s = (t or "").strip()
    for pat, rep in _CLEAN_PATTERNS:
        s = pat.sub(rep, s).strip()
    return s


def _norm_str(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (s or "").lower())


def _norm_len(s):
    return len(_norm_str(s))


def _match_text(txt):
    """一行文字 → 匹配物品；返回 ((score, slug, item_id, zh, en), 用于匹配的文字) 或 None"""
    best = None
    for cand in (_clean_line(txt), (txt or "").strip()):
        if not cand:
            continue
        m = matcher._best_for(cand)
        if not m:
            continue
        nlen = _norm_len(cand)
        need = 0.86 if nlen >= 8 else 0.90      # 长名字放宽到 86%，短名字 90%
        if m[0] < need:
            continue
        if best is None or m[0] > best[0][0]:
            best = (m, cand)
    return best


def _suggest_text(txt):
    """未匹配时的候选提示（OCR 认错字时大概率能猜出来）"""
    try:
        sug = matcher.suggest(_clean_line(txt) or txt, 3)
        names = []
        for s in sug:
            if len(s) > 1 and s[1] and s[1] not in names:
                names.append(s[1])
        return names[:3]
    except Exception:
        return []


def scan_region(img, region):
    """OCR 图片的指定区域（l,t,r,b）→ 匹配物品 → 查价并行。

    返回 (items, msg)：
      items = 匹配到的物品（含价格等字段）
            + 未匹配上的行 {"unmatched": True, "line": 原文, "suggest": [可能是…]}
    """
    from concurrent.futures import ThreadPoolExecutor
    l, t, r, b = region
    if r - l < 20 or b - t < 20:
        return None, "框选区域太小，请重新框选"
    crop = img.crop((l, t, r, b))

    # 多个缩放比例各跑一次（大图也跑一次 ≥1.6x，补小字/漏字）
    scales = [1.0]
    up = max(1.6, min(2.5, 2560.0 / max(1, crop.width)))
    scales.append(round(up, 2))
    if crop.width < 1400:
        scales.append(round(min(3.0, 2560.0 / max(1, crop.width)), 2))
    lines, raw_blocks = [], []
    for sc in scales:
        try:
            raw_blocks += so.ocr_blocks(crop, scale=sc)
            lines += so.ocr_items(crop, scale=sc)
        except Exception:
            continue

    def _dedupe(seq):
        out, seen = [], set()
        for x in seq:
            k = re.sub(r"\s+", "", (x or "").lower())
            if not k or k in seen:
                continue
            seen.add(k)
            out.append(x)
        return out

    lines = _dedupe(lines)
    raw_texts = _dedupe([blk.get("text") for blk in raw_blocks])

    matched = []       # (slug, item_id, name, en, score, txt)
    unmatched = []     # {"line", "conf", "suggest"}
    seen = set()

    def _add_matched(m, txt, raw_line=None):
        """True=已处理（新增/合并/重复）；False=被规则拒绝 → 交给未匹配列表展示"""
        score, slug, item_id, zh, en = m
        name = zh or en
        t_norm, z_norm = _norm_str(txt), _norm_str(name)
        # —— 规则拒绝先于去重判断：避免残缺行被当成"重复"静默吞掉 ——
        # 残缺帧名（没有"套"）不匹配成套装 → 留到未匹配里提示
        if (name or "").endswith("一套") and "套" not in (txt or ""):
            return False
        # OCR 只读到前半截（如只读到 "Nova Prime" 缺 "一套/蓝图"）→ 不硬配，进未匹配让人核对
        if t_norm and z_norm != t_norm and z_norm.startswith(t_norm) and len(z_norm) - len(t_norm) >= 2:
            return False
        if _norm_len(txt) < 6 and score < 1.0:          # 短噪声词（Prime/蓝图）不匹配
            return False
        if slug in seen:
            return True
        # 近重复合并：部件歧义（上/下弓臂等）只留置信度高的那个
        for j, ex in enumerate(matched):
            if (matcher._similar(name, ex[2]) > 0.90 and name[:4] == ex[2][:4]
                    and abs(len(name) - len(ex[2])) <= 1):
                if score > ex[4]:
                    seen.discard(matched[j][0])
                    matched[j] = (slug, item_id, name, en, score, raw_line or txt)
                    seen.add(slug)
                return True
        # 子串包含去重：如「Lavos Prime 蓝图」是「Lavos Prime 头部神经光元 蓝图」的片段
        txt_n = (raw_line or txt or "").strip()
        for j, ex in enumerate(matched):
            ex_n = (ex[5] or "").strip()
            if not txt_n or not ex_n:
                continue
            if (txt_n in ex_n or ex_n in txt_n) and abs(len(txt_n) - len(ex_n)) <= 4:
                if len(txt_n) > len(ex_n) or (len(txt_n) == len(ex_n) and score > ex[4]):
                    seen.discard(matched[j][0])
                    matched.pop(j)
                    matched.append((slug, item_id, name, en, score, raw_line or txt))
                    seen.add(slug)
                return True
        seen.add(slug)
        matched.append((slug, item_id, name, en, score, raw_line or txt))
        return True

    def _add_unmatched(txt, conf=None):
        t = (txt or "").strip()
        compact = re.sub(r"\s+", "", t)
        if not t or len(compact) < 3:
            return
        if re.fullmatch(r"[\d,.\s%:：/|+\-]+", t):
            return
        if re.fullmatch(r"[xX×]?\d+件?", t):          # 纯数量（x3、2件）
            return
        if any(u["line"] == t for u in unmatched):
            return
        unmatched.append({"line": t, "conf": conf, "suggest": _suggest_text(t)})

    # 第一轮：合并后的行
    for txt in lines:
        r = _match_text(txt)
        if r and _add_matched(r[0], r[1], raw_line=txt):
            continue
        _add_unmatched(txt)

    # 第二轮：未合并的单个文字块（防止跨行误合并导致漏识别；只处理没被已处理行覆盖的块）
    processed_norm = [re.sub(r"\s+", "", (x or "").lower()) for x in lines]
    for txt in raw_texts:
        n = re.sub(r"\s+", "", (txt or "").lower())
        if len(n) < 3:
            continue
        if any(n in p for p in processed_norm):
            continue
        r = _match_text(txt)
        if r and _add_matched(r[0], r[1], raw_line=txt):
            processed_norm.append(n)
        else:
            _add_unmatched(txt)

    # 并行查价（16 路）
    def price_of(t):
        slug, item_id, name, en, conf, ln = t
        try:
            info = api.query_price(slug)
            # 多等级物品（mod/赋能）默认看 0 级（和查价/手动上架一致）
            sel_rank = None
            ranks = info.get("ranks") or []
            if len(ranks) > 1:
                sel_rank = 0 if 0 in ranks else min(ranks)
                try:
                    info = api.query_price(slug, sel_rank)
                except Exception:
                    pass
            min_sell = info["min_sell"]
            suggest = min_sell if min_sell else None   # 默认 = 当前最低价
            try:
                meta = matcher.item_meta(slug)
                maxr = meta[3] if meta else 0
            except Exception:
                maxr = 0
            try:
                duc = matcher.ducats_for_slug(slug)
            except Exception:
                duc = None
            try:
                sts = api.item_subtypes(slug)
            except Exception:
                sts = []
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf,
                    "min_sell": min_sell, "max_sell": info["max_sell"], "avg_sell": info["avg_sell"],
                    "n_sell": info["n_sell"], "suggest": suggest, "basis": info["basis"],
                    "max_rank": maxr, "ducats": duc, "rank": sel_rank,
                    "subtypes": sts, "subtype": (info.get("subtype") or (sts[0] if sts else None))}
        except Exception:
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf, "max_rank": 0,
                    "min_sell": None, "max_sell": None, "avg_sell": None, "rank": None,
                    "n_sell": 0, "suggest": None, "basis": "-", "subtypes": [], "subtype": None}

    with ThreadPoolExecutor(max_workers=16) as ex:
        items = list(ex.map(price_of, matched))

    # 未匹配行：补「可能是」候选（OCR 认错字时能猜出来）
    for u in unmatched:
        if not u.get("suggest"):
            r = _match_text(u["line"])
            if r:
                m = r[0]
                u["suggest"] = [m[3] or m[4]]
                u["conf"] = round(m[0], 2)
        items.append({"unmatched": True, "name": u["line"], "line": u["line"],
                      "conf": u.get("conf"), "suggest": u.get("suggest") or []})

    msg = f"识别到 {len(matched)} 个物品"
    if unmatched:
        msg += f"；另有 {len(unmatched)} 行没对上（原文见下方，可手动处理）"
    return items, msg


def capture_game():
    """截取游戏全屏，返回 PIL Image 或 None"""
    img, rect = so.capture_warframe()
    return img


def do_list(item, price, quantity=1):
    return False, "请用批量上架"
