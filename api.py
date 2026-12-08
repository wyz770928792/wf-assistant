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


def query_price(name_or_slug):
    """查价，返回 dict：
    slug / min_sell / max_sell / avg_sell / n_sell / min_buy / basis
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
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    buys = [o for o in data if o.get("type") == "buy" and o.get("visible")]

    def st(o):
        return (o.get("user") or {}).get("status", "")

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
    }


def create_order(item_id, price, quantity=1):
    """挂卖单。返回 (成功?, 消息)"""
    _throttle()
    body = {"itemId": item_id, "type": "sell", "platinum": int(price),
            "quantity": int(quantity), "visible": True}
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
            ms = query_price(slug)["min_sell"]
        except Exception:
            continue
        if not ms:
            continue
        target = max(1, ms - 1)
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


def _query_riven_auctions(weapon_slug, positive_stats=None, negative_stats=None):
    _throttle()
    url = (f"{V1_API}/auctions/search?type=riven&weapon_url_name={weapon_slug}"
           f"&sort_by=price_asc")
    if positive_stats:
        url += "&positive_stats=" + ",".join(positive_stats)
    if negative_stats:
        url += "&negative_stats=" + ",".join(negative_stats)
    try:
        d = requests.get(url, headers=auth.headers(), timeout=20).json()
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
    return out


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
        d = requests.get(url, headers=auth.headers(), timeout=20).json()
        return d.get("payload", {}).get("auctions", []) or []
    except Exception:
        return []
