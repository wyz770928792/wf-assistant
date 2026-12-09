# -*- coding: utf-8 -*-
"""截图批量上架流水线：截图 → OCR → 匹配物品 → 查价 → 批量挂单"""
import os, re, time
import screenshot_ocr as so
import match as matcher
import api

def scan_region(img, region):
    """OCR 图片的指定区域（l,t,r,b），返回匹配到的物品清单（查价并行）"""
    from concurrent.futures import ThreadPoolExecutor
    l, t, r, b = region
    if r - l < 20 or b - t < 20:
        return None, "框选区域太小，请重新框选"
    crop = img.crop((l, t, r, b))
    # 两个缩放比例各跑一次再合并，消除"上/弓身"这类漏字
    lines = so.ocr_items(crop, scale=1.0)
    if crop.width < 2400:            # 实机 2560 宽不用放大，小图才放
        up_scale = min(2.5, 2560 / crop.width)
        lines += so.ocr_items(crop, scale=up_scale)
    # 逐个匹配 + 去重
    matched = []
    seen = set()
    for txt in lines:
        m = matcher._best_for(txt)
        if not m or m[0] < 0.90:      # 阈值 90%，过滤弱匹配/误匹配
            continue
        # 短噪声词（如「Prime」「蓝图」）误匹配：少于 6 个有效字符且不是精确匹配 → 丢弃
        _norm_len = len(re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (txt or "").lower()))
        if _norm_len < 6 and m[0] < 1.0:
            continue
        score, slug, item_id, zh, en = m
        # 残缺帧名（没有"一套"）不许匹配成套装，避免多出重复项
        if (zh or "").endswith("一套") and "一套" not in txt:
            continue
        if slug in seen:
            continue
        # 近重复合并：上/下弓臂、枪管/枪机这类 OCR 歧义，只保留置信度高的
        name = zh or en
        dup = None
        for j, ex in enumerate(matched):
            if (matcher._similar(name, ex[2]) > 0.90
                    and name[:4] == ex[2][:4]
                    and abs(len(name) - len(ex[2])) <= 1):
                dup = j
                break
        if dup is not None:
            if score > matched[dup][4]:
                seen.discard(matched[dup][0])
                matched[dup] = (slug, item_id, name, en, score, txt)
                seen.add(slug)
            continue
        # 子串包含去重：如「Lavos Prime 蓝图」是「Lavos Prime 头部神经光元 蓝图」的片段
        # → 视为同一行，保留更具体（更长/置信度更高）的那个
        txt_n = (txt or "").strip()
        drop = False
        for j, ex in enumerate(matched):
            ex_n = (ex[5] or "").strip()
            if not txt_n or not ex_n:
                continue
            if (txt_n in ex_n or ex_n in txt_n) and abs(len(txt_n) - len(ex_n)) <= 4:
                if len(txt_n) > len(ex_n) or (len(txt_n) == len(ex_n) and score > ex[4]):
                    seen.discard(matched[j][0])
                    matched.pop(j)
                else:
                    drop = True
                break
        if drop:
            continue
        seen.add(slug)
        matched.append((slug, item_id, name, en, score, txt))
    # 并行查价（16 路），把 18 次串行请求压成几秒
    def price_of(t):
        slug, item_id, name, en, conf, ln = t
        try:
            info = api.query_price(slug)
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
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf,
                    "min_sell": min_sell, "max_sell": info["max_sell"], "avg_sell": info["avg_sell"],
                    "n_sell": info["n_sell"], "suggest": suggest, "basis": info["basis"],
                    "max_rank": maxr, "ducats": duc}
        except Exception:
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf, "max_rank": 0,
                    "min_sell": None, "max_sell": None, "avg_sell": None,
                    "n_sell": 0, "suggest": None, "basis": "-"}
    with ThreadPoolExecutor(max_workers=16) as ex:
        items = list(ex.map(price_of, matched))
    return items, f"识别到 {len(items)} 个物品"

def capture_game():
    """截取游戏全屏，返回 PIL Image 或 None"""
    img, rect = so.capture_warframe()
    return img

def do_list(item, price, quantity=1):
    return False, "请用批量上架"

if __name__ == "__main__":
    items, msg = scan_and_list()
    print(msg)
    for it in items or []:
        print(f"  {it['name']:30} 最低卖 {it['min_sell']} | 建议挂 {it['suggest']} | 置信 {it['conf']:.0%}")
