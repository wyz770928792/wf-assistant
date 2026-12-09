# -*- coding: utf-8 -*-
"""warframe.market API 封装（全部纯 HTTP，带 JWT，遵守 3 请求/秒）"""
import time, json, re
import requests
import auth

API = "https://api.warframe.market/v2"
_last = [0.0]


def _throttle():
    """官方限制 3 请求/秒"""
    now = time.time()
    dt = now - _last[0]
    if dt < 0.34:
        time.sleep(0.34 - dt)
    _last[0] = time.time()


def slugify(name):
    return re.sub(r'[^a-z0-9]+', '_', name.strip().lower()).strip('_')


def query_price(name_or_slug, rank=None):
    """查价，返回 dict：
    slug / min_sell / max_sell / avg_sell / n_sell / min_buy / basis
    ranks（可选等级列表）/ by_rank（各等级统计）
    rank 参数：只看该等级的订单（mod 0-10、赋能 0-5）；None=全部
    支持中文名、英文名、slug 三种输入。
    价格来源：优先「游戏中」卖家，其次「在线」，最后「全部」。"""
    _throttle()
    name = name_or_slug.strip()
    slug = None
    # 1) 看起来就是 slug（全小写字母数字下划线）→ 直接用
    if re.fullmatch(r'[a-z0-9_]+', name) and "_" in name:
        slug = name
    # 2) 否则用物品表匹配（支持中英文名/昵称/拼写小错）
    if not slug:
        try:
            import match as matcher
            m = matcher._best_for(name)
            if m and m[0] >= 0.68:
                slug = m[1]
        except Exception:
            pass
    # 3) 兜底：转成下划线格式（只在含字母数字时才有意义）
    if not slug:
        candidate = slugify(name)
        if re.search(r'[a-z0-9]', candidate):
            slug = candidate
        else:
            raise ValueError("没找到这个物品，试试下面的候选，或换个写法")
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    d = requests.get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    if not data:
        raise ValueError("未找到该物品，请换个写法（中英文名都行，如 Nova Prime 一套 / nova_prime_set）")
    sells_all = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    buys = [o for o in data if o.get("type") == "buy" and o.get("visible")]

    def st(o):
        return (o.get("user") or {}).get("status", "")

    def _rank(o):
        r = o.get("rank")
        return 0 if r is None else int(r)

    # 各等级统计（mod/赋能才有多等级）
    ranks = sorted({_rank(o) for o in sells_all})
    by_rank = {}
    for rr in ranks:
        sub = [o for o in sells_all if _rank(o) == rr]
        if not sub:
            continue
        ing = [o["platinum"] for o in sub if st(o) == "ingame"]
        onl = [o["platinum"] for o in sub if st(o) == "online"]
        allp = [o["platinum"] for o in sub]
        lst = ing or onl or allp
        by_rank[rr] = {
            "min": min(lst) if lst else None,
            "max": max(lst) if lst else None,
            "avg": round(sum(lst) / len(lst), 1) if lst else None,
            "n": len(sub),
            "basis": "游戏中" if ing else ("在线" if onl else "全部"),
        }

    sells = sells_all if rank is None else [o for o in sells_all if _rank(o) == rank]

    ingame = [o["platinum"] for o in sells if st(o) == "ingame"]
    online = [o["platinum"] for o in sells if st(o) == "online"]
    allp = [o["platinum"] for o in sells]
    if ingame:
        basis, lst = "游戏中", ingame
    elif online:
        basis, lst = "在线", online
    else:
        basis, lst = "全部", allp
    if lst:
        mn, mx, avg = min(lst), max(lst), round(sum(lst) / len(lst), 1)
    else:
        mn, mx, avg = None, None, None
    return {
        "slug": slug,
        "min_sell": mn, "max_sell": mx, "avg_sell": avg,
        "n_sell": len(sells), "n_basis": len(lst),
        "min_buy": min((o["platinum"] for o in buys), default=None),
        "basis": basis,
        "ranks": ranks,
        "by_rank": by_rank,
        "rank": rank,
    }


def create_order(item_id, price, quantity=1, rank=None):
    """挂卖单。返回 (成功?, 消息)
    rank：mod/赋能必须指定（不传会被 API 拒绝 400 app.field.required）"""
    _throttle()
    body = {"itemId": item_id, "type": "sell", "platinum": int(price),
            "quantity": int(quantity), "visible": True}
    if rank is not None:
        body["rank"] = int(rank)
    try:
        r = requests.post(f"{API}/order", headers=auth.headers(), json=body, timeout=20)
        if r.status_code in (200, 201):
            oid = ((r.json().get("data") or {}).get("id")) or ""
            return True, oid
        return False, f"{r.status_code}|{r.text[:120]}"
    except Exception as e:
        return False, f"exception|{str(e)[:80]}"


def update_order(order_id, platinum):
    _throttle()
    try:
        r = requests.patch(f"{API}/order/{order_id}", headers=auth.headers(),
                           json={"platinum": int(platinum)}, timeout=20)
        return r.status_code in (200, 201), str(r.status_code)
    except Exception as e:
        return False, str(e)[:80]


def delete_order(order_id):
    _throttle()
    try:
        r = requests.delete(f"{API}/order/{order_id}", headers=auth.headers(), timeout=20)
        return r.status_code in (200, 201, 204), str(r.status_code)
    except Exception as e:
        return False, str(e)[:80]


def close_order(order_id):
    """标记订单已售/关闭（记录交易）"""
    _throttle()
    try:
        r = requests.post(f"{API}/order/{order_id}/close", headers=auth.headers(),
                          json={}, timeout=20)
        return r.status_code in (200, 201), str(r.status_code)
    except Exception as e:
        return False, str(e)[:80]


def order_book(slug, limit=20):
    """卖单列表（游戏中优先，按价格升序）"""
    _throttle()
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    try:
        d = requests.get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    except Exception:
        return []
    data = d.get("data") or []
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]

    def st(o):
        return (o.get("user") or {}).get("status", "")
    order_rank = {"ingame": 0, "online": 1}
    sells.sort(key=lambda o: (order_rank.get(st(o), 2), o.get("platinum", 99999)))
    return sells[:limit]


def buy_message(item_en_name, seller, price, rank=None):
    """生成购买私聊（WM 标准格式）"""
    if rank is not None:
        item_txt = f"{item_en_name} (rank {rank})"
    else:
        item_txt = f"{item_en_name}"
    return f'/w {seller} Hi! I want to buy: "{item_txt}" for {price} platinum. (warframe.market)'


def my_orders():
    _throttle()
    try:
        r = requests.get(f"{API}/orders/my", headers=auth.headers(), timeout=20)
        if r.status_code == 200:
            return r.json().get("data") or []
    except Exception:
        pass
    return []


def price_by_status(slug, rank=None):
    """按卖家状态分组统计卖价：{ingame/online/offline: {min, avg, n}}"""
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    _throttle()
    d = requests.get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    if rank is not None:
        sells = [o for o in sells
                 if (0 if o.get("rank") is None else int(o.get("rank"))) == int(rank)]
    out = {}
    for key in ("ingame", "online", "offline"):
        sub = []
        for o in sells:
            st2 = (o.get("user") or {}).get("status") or ""
            if st2 == key:
                sub.append(o["platinum"])
        if sub:
            out[key] = {"min": min(sub), "avg": round(sum(sub) / len(sub), 1), "n": len(sub)}
        else:
            out[key] = {"min": None, "avg": None, "n": 0}
    return out


def sell_price_list(slug, rank=None):
    """返回卖单价格列表（游戏中优先，其次在线，最后全部）"""
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    _throttle()
    d = requests.get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    if rank is not None:
        sells = [o for o in sells
                 if (0 if o.get("rank") is None else int(o.get("rank"))) == int(rank)]
    def st(o):
        return (o.get("user") or {}).get("status", "")
    ing = [o["platinum"] for o in sells if st(o) == "ingame"]
    onl = [o["platinum"] for o in sells if st(o) == "online"]
    return ing or onl or [o["platinum"] for o in sells]


def reprice_all():
    """把所有卖单改成「游戏中」最低价-1。返回 (改动数, 明细)"""
    import match as matcher
    id2slug = {}
    try:
        for k, v in matcher.load_items().items():
            if v[1]:
                id2slug[v[1]] = v[0]
    except Exception:
        pass
    orders = my_orders()
    changed, details = 0, []
    for o in orders:
        if o.get("type") != "sell" or not o.get("visible"):
            continue
        slug = id2slug.get(o.get("itemId"))
        if not slug:
            continue
        try:
            prices = sell_price_list(slug, o.get("rank"))
        except Exception:
            continue
        if not prices:
            continue
        # 防「1p 害人」：按中位价过滤异常低价，再设绝对下限 5p
        sp = sorted(prices)
        median = sp[len(sp) // 2]
        floor_price = max(5, int(median * 0.4))
        valid = [p for p in prices if p >= floor_price]
        if not valid:
            continue
        target = max(floor_price, min(valid) - 1)
        if o["platinum"] == target:
            continue
        ok, st = update_order(o["id"], target)
        if ok:
            changed += 1
            details.append(f"{slug}: {o['platinum']} -> {target}")
    return changed, details


# ==================== 紫卡 / 玄骸 拍卖 ====================
V1_API = "https://api.warframe.market/v1"
_CACHE = {}

# 显示语言（zh / en），影响物品名、词条、元素
LANG = "zh-hans"


def set_lang(lang):
    global LANG
    LANG = "en" if str(lang).startswith("en") else "zh-hans"


def weapon_name(item, lang=None):
    """从 i18n 结构取名字"""
    lang = lang or LANG
    i18n = item.get("i18n") or {}
    return ((i18n.get(lang) or {}).get("name")
            or (i18n.get("en") or {}).get("name")
            or item.get("slug", ""))


ELEMENTS_ZH = {
    "heat": "火焰", "toxin": "毒素", "cold": "冰冻",
    "electric": "电击", "electricity": "电击",
    "radiation": "辐射", "impact": "冲击", "magnetic": "磁力", "blast": "爆炸",
    "gas": "毒气", "corrosive": "腐蚀", "viral": "病毒", "slash": "切割",
    "puncture": "穿刺", "true": "真实", "void": "虚空",
}


def element_name(el, lang=None):
    lang = lang or LANG
    if not el:
        return "-"
    if lang == "en":
        return str(el).capitalize()
    return ELEMENTS_ZH.get(str(el).lower(), str(el).capitalize())


def _weapon_name_by_slug(slug, kind):
    """按 slug 找武器中英文名 (zh, en)"""
    try:
        if kind == "riven":
            lst = riven_weapons()
        elif kind == "lich":
            lst = lich_weapons()
        else:
            lst = sister_weapons()
        for w in lst:
            if w.get("slug") == slug:
                return weapon_name(w, "zh-hans"), weapon_name(w, "en")
    except Exception:
        pass
    return slug, slug


_DIST_CACHE = {}   # weapon_slug -> (时间戳, [价格...])


def _weapon_distribution(weapon_slug):
    """该武器紫卡价格分布：最便宜100 + 最贵100 合并去重，缓存 10 分钟"""
    now = time.time()
    hit = _DIST_CACHE.get(weapon_slug)
    if hit and now - hit[0] < 600:
        return hit[1]
    seen = {}
    for sb in ("price_asc", "price_desc"):
        for a in _query_riven_auctions(weapon_slug, sort_by=sb):
            if a.get("is_direct_sell") and a.get("buyout_price"):
                seen[a.get("id") or id(a)] = a["buyout_price"]
    vals = sorted(seen.values())
    _DIST_CACHE[weapon_slug] = (now, vals)
    return vals


def _query_riven_auctions(weapon_slug, positive_stats=None, negative_stats=None,
                          sort_by="price_asc"):
    _throttle()
    url = (f"{V1_API}/auctions/search?type=riven&weapon_url_name={weapon_slug}"
           f"&sort_by={sort_by}")
    if positive_stats:
        url += "&positive_stats=" + ",".join(positive_stats)
    if negative_stats:
        url += "&negative_stats=" + ",".join(negative_stats)
    try:
        r = requests.get(url, headers=auth.headers(), timeout=20)
        if r.status_code == 429:          # 被限流：等 2 秒重试一次
            time.sleep(2.0)
            r = requests.get(url, headers=auth.headers(), timeout=20)
        d = r.json()
        return d.get("payload", {}).get("auctions", []) or []
    except Exception:
        return []


def riven_price_ref(weapon_slug, positive_stats=None, negative_stats=None):
    """紫卡行情：优先同武器+同正词条+同负词条；不够就逐级放宽（basis 标注）
    basis: exact / pos_only / similar
    """
    aucs = None
    basis = "exact"
    if positive_stats:
        aucs = _query_riven_auctions(weapon_slug, positive_stats, negative_stats)
        if len(aucs) < 3:
            aucs2 = _query_riven_auctions(weapon_slug, positive_stats)
            if len(aucs2) > len(aucs or []):
                aucs, basis = aucs2, "pos_only"
    if aucs is None or len(aucs) < 3:
        aucs3 = _query_riven_auctions(weapon_slug)
        if aucs3:
            aucs, basis = aucs3, "similar"
    if not aucs:
        return None
    direct = sorted(a["buyout_price"] for a in aucs
                    if a.get("is_direct_sell") and a.get("buyout_price"))
    bids = [a.get("top_bid") for a in aucs
            if (not a.get("is_direct_sell")) and a.get("top_bid")]
    out = {"n": len(aucs), "n_direct": len(direct), "n_bid": len(bids),
           "basis": basis}
    if direct:
        out["buyout_min"] = direct[0]
        out["buyout_max"] = direct[-1]
        out["buyout_med"] = direct[len(direct) // 2]
    if bids:
        out["bid_max"] = max(bids)
    # 该武器紫卡行情分布（带缓存，10 分钟内不重复拉）
    try:
        all_direct = _weapon_distribution(weapon_slug)
        if all_direct:
            out["weapon_n"] = len(all_direct)
            out["weapon_med"] = all_direct[len(all_direct) // 2]
            out["weapon_min"] = all_direct[0]
            out["weapon_max"] = all_direct[-1]
            out["weapon_prices"] = all_direct
    except Exception:
        pass
    return out


def riven_market_rating(pref):
    """市场评级：这张卡的参考价超过该武器多少比例的在售紫卡（百分位）。
    返回 (评级, 颜色, 说明, 百分位, 参考价)"""
    if not pref:
        return ("未知", "#6b7280", "没有行情数据", None, None)
    base = pref.get("recommend") or pref.get("buyout_med")
    prices = pref.get("weapon_prices") or []
    if not base:
        return ("未知", "#6b7280", "没有可比价格", None, None)
    if len(prices) < 5:
        return ("未评级", "#6b7280", "该武器行情样本不足", None, base)
    pct = sum(1 for x in prices if x <= base) / len(prices) * 100
    tip = f"超过该武器 {pct:.0f}% 的在售紫卡（样本 {len(prices)} 条）"
    if pct >= 97:
        return ("顶级", "#dc2626", tip, pct, base)
    if pct >= 85:
        return ("高端", "#ea580c", tip, pct, base)
    if pct >= 60:
        return ("中上", "#ca8a04", tip, pct, base)
    if pct >= 30:
        return ("普通", "#16a34a", tip, pct, base)
    return ("冷门", "#6b7280", tip, pct, base)


def contact_message(auction, kind):
    """生成 warframe.market 标准交易私聊文本（中英双语）
    格式：/w 卖家 Hi! I want to buy: "物品 (rank N)" for X platinum. (warframe.market)
    """
    it = auction.get("item") or {}
    owner = auction.get("owner") or {}
    seller = owner.get("ingame_name", "")
    price = (auction.get("buyout_price") or auction.get("top_bid")
             or auction.get("starting_price") or "?")
    slug = it.get("weapon_url_name", "")
    zh_name, en_name = _weapon_name_by_slug(slug, kind)
    if kind == "riven":
        raw = it.get("name") or ""
        name = "-".join(p[:1].upper() + p[1:] for p in raw.split("-")) if raw else ""
        mod_rank = it.get("mod_rank", 0)
        item_en = f"{name} (rank {mod_rank})"
        item_zh = f"紫卡 {name}（等级{mod_rank}，武器 {zh_name}）"
    else:
        dmg = it.get("damage", "?")
        el_en = str(it.get("element", "")).capitalize()
        el_zh = ELEMENTS_ZH.get(str(it.get("element", "")).lower(), el_en)
        item_en = f"{en_name} ({dmg}% {el_en})"
        item_zh = f"{zh_name}（{dmg}% {el_zh}）"
    item_txt = f"{item_en} / {item_zh}"
    return f'/w {seller} Hi! I want to buy: "{item_txt}" for {price} platinum. (warframe.market)'


def _cached(key, url):
    if key not in _CACHE:
        _throttle()
        d = requests.get(url, headers=auth.headers(), timeout=30).json()
        _CACHE[key] = d.get("data", []) or []
    return _CACHE[key]


def riven_weapons():
    """可洗紫卡的武器列表 [{slug, group, rivenType, i18n}]"""
    return _cached("riven_weapons", f"{API}/riven/weapons")


def lich_weapons():
    return _cached("lich_weapons", f"{API}/lich/weapons")


def sister_weapons():
    return _cached("sister_weapons", f"{API}/sister/weapons")


def riven_attributes():
    """紫卡词条表 [{slug, i18n, unit}]"""
    return _cached("riven_attributes", f"{API}/riven/attributes")


def search_auctions(kind, weapon_slug, sort_by="price_asc", having_ephemera=False,
                    element=None, positive_stats=None, negative_stats=None):
    """搜索拍卖。kind: riven / lich / sister → 拍卖列表"""
    _throttle()
    url = f"{V1_API}/auctions/search?type={kind}&weapon_url_name={weapon_slug}"
    if sort_by:
        url += f"&sort_by={sort_by}"
    if having_ephemera:
        url += "&having_ephemera=true"
    if element:
        url += f"&element={element}"
    if positive_stats:
        url += "&positive_stats=" + ",".join(positive_stats)
    if negative_stats:
        url += "&negative_stats=" + ",".join(negative_stats)
    try:
        r = requests.get(url, headers=auth.headers(), timeout=20)
        if r.status_code == 429:          # 被限流：等 2 秒重试一次
            time.sleep(2.0)
            r = requests.get(url, headers=auth.headers(), timeout=20)
        d = r.json()
        return d.get("payload", {}).get("auctions", []) or []
    except Exception:
        return []
