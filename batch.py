# -*- coding: utf-8 -*-
"""截图批量上架流水线：截图 → OCR → 匹配物品 → 查价 → 批量挂单"""
import os, time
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
            if matcher._similar(name, ex[2]) > 0.90 and name[:4] == ex[2][:4]:
                dup = j
                break
        if dup is not None:
            if score > matched[dup][4]:
                seen.discard(matched[dup][0])
                matched[dup] = (slug, item_id, name, en, score, txt)
                seen.add(slug)
            continue
        seen.add(slug)
        matched.append((slug, item_id, name, en, score, txt))
    # 并行查价（16 路），把 18 次串行请求压成几秒
    def price_of(t):
        slug, item_id, name, en, conf, ln = t
        try:
            info = api.query_price(slug)
            min_sell = info["min_sell"]
            suggest = max(1, min_sell - 1) if min_sell else None
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf,
                    "min_sell": min_sell, "max_sell": info["max_sell"], "avg_sell": info["avg_sell"],
                    "n_sell": info["n_sell"], "suggest": suggest, "basis": info["basis"]}
        except Exception:
            return {"line": ln, "name": name, "slug": slug, "item_id": item_id, "conf": conf,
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
