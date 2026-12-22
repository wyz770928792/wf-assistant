# -*- coding: utf-8 -*-
"""warframe.market API 封装（全部纯 HTTP，带 JWT，遵守 3 请求/秒）"""
import time, json, re, os, threading, random
import requests
import auth
import config

API = "https://api.warframe.market/v2"
_last = [0.0]
_LOCK = threading.Lock()

AUTH_EXPIRED_MSG = "登录已过期或未登录：点右上角「登录 / 刷新令牌」重新登录"
APP_TAG = "[WF-Assistant]"

# 官方服务条款 §11：API ≤ 3 次/秒（_throttle 已串行限制）；拍卖相关请求 ≤ 10 次/分钟
AUCTION_LIMIT_PER_MIN = 9          # 留 1 次余量
_AUCTION_TS = []
_AUCTION_CACHE = {}


class AuthError(RuntimeError):
    """登录失效 / 未登录（401/403）"""


class RateLimitError(RuntimeError):
    """被限流（429/509）或拍卖请求超频，自动退避后仍失败"""


def _backoff_sleep(attempt):
    """429/509 退避（带抖动）：4s → 12s → 30s → 45s"""
    base = (4, 12, 30, 45)[min(attempt, 3)]
    time.sleep(base + random.uniform(0, 2))


def _get(url, headers=None, timeout=20, retries=2):
    """GET 封装：429/509 自动退避重试（最多 retries 次），网络异常只重试一次"""
    r = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=headers or auth.headers(), timeout=timeout)
        except Exception:
            if attempt >= 1:
                raise
            time.sleep(1.5 + random.uniform(0, 1))
            continue
        if r.status_code in (429, 509):
            if attempt < retries:
                try:
                    config.log.warning(f"被限流（{r.status_code}），退避重试 {attempt + 1}/2：{url[:70]}")
                except Exception:
                    pass
                _backoff_sleep(attempt)
                continue
            raise RateLimitError("被 warframe.market 限流了（429/509），已自动退避仍失败，过一会儿再试")
        return r
    return r


def _send(method, url, json_body=None, timeout=20, retries=2):
    """POST/PATCH/DELETE 封装：429/509 自动退避重试；网络异常不自动重试（避免重复下单）"""
    r = None
    for attempt in range(retries + 1):
        r = requests.request(method, url, headers=auth.headers(), json=json_body, timeout=timeout)
        if r.status_code in (429, 509):
            if attempt < retries:
                _backoff_sleep(attempt)
                continue
            raise RateLimitError("被 warframe.market 限流了（429/509），已自动退避仍失败，过一会儿再试")
        return r
    return r


def _auction_throttle():
    """拍卖相关请求限速：官方 TOS 规定 ≤ 10 次/分钟（留 1 次余量；仍受 3 次/秒总限制）"""
    while True:
        now = time.time()
        ts = [t for t in _AUCTION_TS if now - t < 60]
        _AUCTION_TS[:] = ts
        if len(ts) < AUCTION_LIMIT_PER_MIN:
            _AUCTION_TS.append(now)
            return
        wait = 60 - (now - ts[0]) + 0.5
        if wait > 20:
            raise RateLimitError(f"拍卖查询太频繁了（官方限制 10 次/分钟），请 {int(wait)} 秒后再试")
        time.sleep(wait)


def _friendly_err(r):
    """HTTP 错误 → 人话"""
    if r.status_code in (401, 403):
        return AUTH_EXPIRED_MSG
    if r.status_code == 429:
        return "被限流了（429），等几秒再试"
    try:
        err = r.json().get("error") or {}
    except Exception:
        err = {}
    if isinstance(err, dict):
        ins = err.get("inputs") or err.get("request") or {}
        if ins:
            return f"接口拒绝了参数：{str(ins)[:110]}"
    return f"HTTP {r.status_code}：{(r.text or '')[:100]}"


def _throttle():
    """官方限制 3 请求/秒（加锁：批量查价多线程时也串行排队，不会瞬间超限）"""
    with _LOCK:
        now = time.time()
        dt = now - _last[0]
        if dt < 0.34:
            time.sleep(0.34 - dt)
        _last[0] = time.time()


def slugify(name):
    return re.sub(r'[^a-z0-9]+', '_', name.strip().lower()).strip('_')


# 物品子类型（遗物品质 / Mod 版本 / 裂罅状态 / 鱼类尺寸 …）官方中文
SUBTYPE_ZH = {
    "intact": "完好", "exceptional": "强化", "flawless": "无瑕", "radiant": "光辉",
    "regular": "普通", "atragraph": "Atragraph",
    "unrevealed": "未揭示", "revealed": "已揭示",
    "blueprint": "蓝图", "crafted": "成品",
    "basic": "普通", "adorned": "装饰", "magnificent": "华丽",
    "small": "小", "medium": "中", "large": "大",
}


def subtype_zh(s):
    return SUBTYPE_ZH.get(str(s or "").lower(), str(s or ""))


_RULES = None
_RULES_TS = [0.0]


def _fetch_rules():
    """拉一次 /v2/items 生成规则表并写缓存；失败返回 {}"""
    fetched = {}
    cache = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "item_rules.json")
    try:
        r = _get(f"{API}/items",
                 headers={"User-Agent": auth.APP_UA, "Accept": "application/json"},
                 timeout=60)
        for it in (r.json().get("data") or []):
            st = it.get("subtypes") or []
            bulk = bool(it.get("bulkTradable"))
            if not st and not bulk:
                continue
            rule = {"subtypes": st, "bulkTradable": bulk}
            if it.get("slug"):
                fetched[it.get("slug")] = rule
            if it.get("id"):
                fetched[it.get("id")] = rule
        if fetched:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(fetched, f, ensure_ascii=False)
    except Exception:
        fetched = {}
    return fetched


def item_rules(key):
    """物品规则：{"subtypes": [...], "bulkTradable": bool}（slug 或 itemId；/v2/items 结果本地缓存）

    bulkTradable=True 的物品（遗物、赋能等）下单必须带 perTrade；其它物品不能带 perTrade
    """
    global _RULES
    if _RULES is None:
        cache = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "item_rules.json")
        try:
            if os.path.exists(cache):
                with open(cache, encoding="utf-8") as f:
                    _RULES = json.load(f) or {}
        except Exception:
            _RULES = None
        if _RULES is None:
            fetched = _fetch_rules()
            if fetched:
                _RULES = fetched
            else:
                # 网络失败：兼容旧版 item_subtypes.json（只有 subtypes，bulk 未知）
                _RULES = {}
                try:
                    old = os.path.join(os.path.dirname(cache), "item_subtypes.json")
                    if os.path.exists(old):
                        with open(old, encoding="utf-8") as f:
                            for k, v in (json.load(f) or {}).items():
                                _RULES[k] = {"subtypes": v, "bulkTradable": False}
                except Exception:
                    pass
        _RULES_TS[0] = time.time()
    # 缓存里没有这个物品（可能是新遗物/新物品）→ 最多 10 分钟刷新一次
    if key not in _RULES and _RULES and time.time() - _RULES_TS[0] > 600:
        _RULES_TS[0] = time.time()
        fetched = _fetch_rules()
        if fetched:
            _RULES = fetched
    return dict(_RULES.get(key) or {})


def item_subtypes(key):
    """物品 subtypes 列表（slug 或 itemId）"""
    return list(item_rules(key).get("subtypes") or [])


def item_bulk(key):
    """是否可批量交易（遗物/赋能等 → 下单必须带 perTrade）"""
    return bool(item_rules(key).get("bulkTradable"))


def query_price(name_or_slug, rank=None, subtype=None):
    """查价，返回 dict：
    slug / min_sell / max_sell / avg_sell / n_sell / min_buy / basis
    ranks / by_rank（等级统计）；subtypes / subtype / by_subtype（品质/类型统计）
    rank 参数：只看该等级订单（mod 0-10、赋能 0-5）；None=全部
    subtype 参数：只看该品质/类型订单（遗物 完好/强化/无瑕/光辉、Mod 普通…）；None=默认第一个
    支持中文名、英文名、slug 三种输入。
    价格来源：优先「游戏中」卖家，其次「在线」，最后「全部」。"""
    _throttle()
    name = name_or_slug.strip()
    slug = None
    # 1) 看起来就是 slug（全小写字母数字下划线）→ 直接用
    if re.fullmatch(r'[a-z0-9_]+', name) and "_" in name:
        slug = name
    # 2) 否则用物品表匹配（支持中英文名/昵称/拼写小错/短码 k14）
    if not slug:
        try:
            import match as matcher
            m = matcher.resolve_item(name)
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
            if "信条" in name or "终幕" in name or re.search(r'\b(tenet|coda)\b', name, re.I):
                raise ValueError("「信条·/终幕·」武器不在普通物品市场：去「玄骸搜索」页看玩家拍卖（姐妹/信条）和本周商店轮换（信条/终幕 元素%）")
            raise ValueError("没找到这个物品，试试下面的候选，或换个写法")
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    d = _get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    if not data:
        raise ValueError("未找到该物品，请换个写法（中英文名都行，如 Nova Prime 一套 / nova_prime_set）")
    sells_all = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    buys_all = [o for o in data if o.get("type") == "buy" and o.get("visible")]

    def st(o):
        return (o.get("user") or {}).get("status", "")

    def _rank(o):
        r = o.get("rank")
        return 0 if r is None else int(r)

    def _sub(o):
        return str(o.get("subtype") or "")

    # 品质/类型（遗物：完好/强化/无瑕/光辉；Mod：普通…；裂罅：未揭示/已揭示 …）
    subtypes = item_subtypes(slug) or item_subtypes((data[0].get("itemId") or ""))
    if not subtypes:
        subtypes = sorted({_sub(o) for o in sells_all if _sub(o)})
    eff_sub = subtype
    if eff_sub is None and subtypes:
        eff_sub = subtypes[0]
    sells_sub = sells_all if not eff_sub else [o for o in sells_all if _sub(o) == eff_sub]
    buys_sub = buys_all if not eff_sub else [o for o in buys_all if _sub(o) == eff_sub]
    if eff_sub is not None and not sells_sub and subtype is None:
        # 默认品质没人挂单 → 回退看全部
        eff_sub = None
        sells_sub = sells_all
        buys_sub = buys_all

    # 各等级统计（当前品质下）
    ranks = sorted({_rank(o) for o in sells_sub})
    by_rank = {}
    for rr in ranks:
        sub = [o for o in sells_sub if _rank(o) == rr]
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

    # 各品质统计（基于全部卖单）
    by_subtype = {}
    all_subs = list(subtypes)
    for o in sells_all:
        s2 = _sub(o)
        if s2 and s2 not in all_subs:
            all_subs.append(s2)
    for ss in all_subs:
        sub = [o for o in sells_all if _sub(o) == ss]
        if not sub:
            by_subtype[ss] = {"min": None, "n": 0}
            continue
        ing = [o["platinum"] for o in sub if st(o) == "ingame"]
        onl = [o["platinum"] for o in sub if st(o) == "online"]
        allp = [o["platinum"] for o in sub]
        lst = ing or onl or allp
        by_subtype[ss] = {"min": min(lst) if lst else None,
                          "max": max(lst) if lst else None,
                          "avg": round(sum(lst) / len(lst), 1) if lst else None,
                          "n": len(sub),
                          "basis": "游戏中" if ing else ("在线" if onl else "全部")}

    sells = sells_sub if rank is None else [o for o in sells_sub if _rank(o) == rank]
    buys = buys_sub if rank is None else [o for o in buys_sub if _rank(o) == rank]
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
    try:                       # 记一笔查价历史（近 7 天最低/均价用）
        import history as _hist
        _hist.record(slug, rank, eff_sub, mn, avg)
    except Exception:
        pass
    return {
        "slug": slug,
        "min_sell": mn, "max_sell": mx, "avg_sell": avg,
        "n_sell": len(sells), "n_basis": len(lst),
        "min_buy": min((o["platinum"] for o in buys), default=None),
        "basis": basis,
        "ranks": ranks,
        "by_rank": by_rank,
        "rank": rank,
        "subtypes": subtypes,
        "subtype": eff_sub,
        "by_subtype": by_subtype,
    }


def create_order(item_id, price, quantity=1, rank=None, subtype=None, per_trade=None,
                 order_type="sell"):
    """挂单（出售 / 求购）。返回 (成功?, 订单id 或错误信息)

    · order_type："sell" 出售（默认）/ "buy" 求购
    · rank：mod/赋能必须指定（0~满级）
    · subtype：带 subtypes 的物品必须指定（遗物：intact/exceptional/flawless/radiant；
      Mod：regular/atragraph；裂罅：unrevealed/revealed …）；不传自动用默认第一个
    · perTrade：只有可批量交易物品（bulkTradable：遗物/赋能等）才需要且必须传；
      其它物品传了会被 API 拒绝（app.field.notAllowed）→ 自动不加
      （perTrade 必须整除 quantity；不传默认 1）
    """
    if not auth.has_token():
        return False, AUTH_EXPIRED_MSG
    _throttle()
    qty = max(1, int(quantity))
    otype = "buy" if str(order_type).lower() == "buy" else "sell"
    body = {"itemId": item_id, "type": otype, "platinum": int(price),
            "quantity": qty, "visible": True}
    if rank is not None:
        body["rank"] = int(rank)
    if subtype is None:
        sts = item_subtypes(item_id)
        if sts:
            subtype = sts[0]
    if subtype:
        body["subtype"] = str(subtype)
    try:
        bulk = item_bulk(item_id)
    except Exception:
        bulk = False
    if bulk:
        pt = int(per_trade or 1)
        if pt < 1:
            pt = 1
        if pt > qty:
            pt = qty
        while pt > 1 and qty % pt != 0:      # perTrade 必须整除数量
            pt -= 1
        body["perTrade"] = pt
    try:
        r = _send("POST", f"{API}/order", body)
        if r.status_code in (200, 201):
            oid = ((r.json().get("data") or {}).get("id")) or ""
            return True, oid
        return False, _friendly_err(r)
    except Exception as e:
        return False, f"网络错误：{str(e)[:80]}"


def update_order(order_id, platinum):
    if not auth.has_token():
        return False, AUTH_EXPIRED_MSG
    _throttle()
    try:
        r = _send("PATCH", f"{API}/order/{order_id}", {"platinum": int(platinum)})
        if r.status_code in (200, 201):
            return True, str(r.status_code)
        return False, _friendly_err(r)
    except Exception as e:
        return False, f"网络错误：{str(e)[:60]}"


def delete_order(order_id):
    if not auth.has_token():
        return False, AUTH_EXPIRED_MSG
    _throttle()
    try:
        r = _send("DELETE", f"{API}/order/{order_id}")
        if r.status_code in (200, 201, 204):
            return True, str(r.status_code)
        return False, _friendly_err(r)
    except Exception as e:
        return False, f"网络错误：{str(e)[:60]}"


def close_order(order_id, quantity=None):
    """标记订单已售/已买到（关闭订单 / 部分关闭）。

    quantity=None → 直接关闭整单（旧行为）；
    quantity=N    → 只关闭 N 个（官方 close(quantity)：挂单数量自动减去 N，减到 0 订单自动移除）
    """
    if not auth.has_token():
        return False, AUTH_EXPIRED_MSG
    _throttle()
    try:
        body = {}
        if quantity is not None:
            try:
                q = int(quantity)
            except Exception:
                q = 0
            if q < 1:
                return False, "关闭数量必须 ≥1"
            body = {"quantity": q}
        r = _send("POST", f"{API}/order/{order_id}/close", body)
        if r.status_code in (200, 201):
            return True, str(r.status_code)
        return False, _friendly_err(r)
    except Exception as e:
        return False, f"网络错误：{str(e)[:60]}"


def set_order_quantity(order_id, quantity):
    """只改挂单数量（「已售 → 自动补货」用）：PATCH /v2/order/{id} {"quantity": n}"""
    if not auth.has_token():
        return False, AUTH_EXPIRED_MSG
    _throttle()
    try:
        q = int(quantity)
        if q < 1:
            return False, "数量必须 ≥1"
        r = _send("PATCH", f"{API}/order/{order_id}", {"quantity": q})
        if r.status_code in (200, 201):
            return True, str(r.status_code)
        return False, _friendly_err(r)
    except Exception as e:
        return False, f"网络错误：{str(e)[:60]}"


def order_book(slug, limit=20, rank=None, subtype=None):
    """卖单列表（游戏中优先，按价格升序）；rank/subtype 指定时只保留该等级/品质订单"""
    _throttle()
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    try:
        d = _get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    except Exception:
        return []
    data = d.get("data") or []
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    if rank is not None:
        def _rk(o):
            r = o.get("rank")
            return 0 if r is None else int(r)
        sells = [o for o in sells if _rk(o) == rank]
    if subtype:
        sells = [o for o in sells if str(o.get("subtype") or "") == str(subtype)]

    def st(o):
        return (o.get("user") or {}).get("status", "")
    order_rank = {"ingame": 0, "online": 1}
    sells.sort(key=lambda o: (order_rank.get(st(o), 2), o.get("platinum", 99999)))
    return sells[:limit]


# 遗物品质等子类型 → 官网密语里的英文前缀（如 "Intact Axi K14 Relic"）
SUBTYPE_EN = {
    "intact": "Intact", "exceptional": "Exceptional", "flawless": "Flawless", "radiant": "Radiant",
    "unrevealed": "Unrevealed", "revealed": "Revealed",
    "atragraph": "Atragraph", "blueprint": "Blueprint", "crafted": "Crafted",
    "basic": "Basic", "adorned": "Adorned", "magnificent": "Magnificent",
    "small": "Small", "medium": "Medium", "large": "Large",
}


def _order_item_label(item_en_name, rank=None, subtype=None):
    """按官网复制密语的写法拼物品名：
    普通：Axi K14 Relic ／ 遗物：Intact Axi K14 Relic ／ Mod：Primed Continuity (rank 0)"""
    name = (item_en_name or "").strip()
    sub = SUBTYPE_EN.get(str(subtype or "").lower(), "")
    if rank is not None:
        label = f"{name} (rank {int(rank)})"
        return f"{sub} {label}".strip() if sub else label
    return f"{sub} {name}".strip() if sub else name


def buy_message(item_en_name, seller, price, rank=None, item_zh_name=None,
                subtype=None, quantity=1):
    """生成联系卖家的私聊：**官网标准复制密语格式 + 应用名**

    官方服务条款 §5：复制/粘贴信息必须按网站原样使用；§11：应用必须以网站相同格式提供并包含应用名。
    官网实际格式（2026-12 抓取）：
      /w 玩家名 Hi! I want to buy: "Intact Axi K14 Relic" for 10 platinum. (warframe.market)
      批量：/w 玩家名 Hi! I want to buy: x6 "Intact Axi K14 Relic " for 60 platinum. (warframe.market)
      Mod：/w 玩家名 Hi! I want to buy: "Primed Continuity (rank 0)" for 20 platinum. (warframe.market)
    """
    label = _order_item_label(item_en_name, rank=rank, subtype=subtype)
    try:
        qty = max(1, int(quantity or 1))
        p = int(price)
    except Exception:
        qty, p = 1, price
    if qty > 1:
        msg = f'Hi! I want to buy: x{qty} "{label} " for {p * qty} platinum. (warframe.market) {APP_TAG}'
    else:
        msg = f'Hi! I want to buy: "{label}" for {p} platinum. (warframe.market) {APP_TAG}'
    return f"/w {seller} {msg}"


def my_orders():
    """我的进行中订单；登录过期抛 AuthError、其它失败抛 RuntimeError（不再静默返回 []）"""
    if not auth.has_token():
        raise AuthError(AUTH_EXPIRED_MSG)
    _throttle()
    try:
        r = _get(f"{API}/orders/my", headers=auth.headers(), timeout=20)
    except Exception as e:
        raise RuntimeError(f"网络错误：{str(e)[:60]}")
    if r.status_code in (401, 403):
        raise AuthError(AUTH_EXPIRED_MSG)
    if r.status_code != 200:
        raise RuntimeError(f"获取我的订单失败（HTTP {r.status_code}）")
    return r.json().get("data") or []


def unread_notifications():
    """WM 未读通知数（/v2/me 的 unreadNotifications）；登录过期抛 AuthError，其它失败返回 None"""
    if not auth.has_token():
        raise AuthError(AUTH_EXPIRED_MSG)
    _throttle()
    try:
        r = _get(f"{API}/me", headers=auth.headers(), timeout=20)
    except Exception:
        return None
    if r.status_code in (401, 403):
        raise AuthError(AUTH_EXPIRED_MSG)
    if r.status_code != 200:
        return None
    try:
        return int((r.json().get("data") or {}).get("unreadNotifications") or 0)
    except Exception:
        return None


def price_by_status(slug, rank=None, subtype=None, side="sell"):
    """按卖家状态分组统计：{ingame/online/offline: {min, max, avg, n}}（支持等级/品质）

    side="sell" 看卖单（上架参考价）；side="buy" 看求购单（求购参考价）
    """
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    _throttle()
    d = _get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    if side == "buy":
        orders = [o for o in data if o.get("type") == "buy" and o.get("visible")]
    else:
        orders = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    if rank is not None:
        orders = [o for o in orders
                  if (0 if o.get("rank") is None else int(o.get("rank"))) == int(rank)]
    if subtype:
        orders = [o for o in orders if str(o.get("subtype") or "") == str(subtype)]
    out = {}
    for key in ("ingame", "online", "offline"):
        sub = []
        for o in orders:
            st2 = (o.get("user") or {}).get("status") or ""
            if st2 == key:
                sub.append(o["platinum"])
        if sub:
            out[key] = {"min": min(sub), "max": max(sub),
                        "avg": round(sum(sub) / len(sub), 1), "n": len(sub)}
        else:
            out[key] = {"min": None, "max": None, "avg": None, "n": 0}
    return out


_MY_ID = {"id": None, "ts": 0}


def my_user_id():
    """当前登录用户 id（缓存 10 分钟）"""
    now = time.time()
    if _MY_ID["id"] and now - _MY_ID["ts"] < 600:
        return _MY_ID["id"]
    try:
        h = {"User-Agent": auth.APP_UA, "Accept": "application/json"}
        h.update(auth.headers())
        r = _get(f"{API}/me", headers=h, timeout=15)
        uid = (r.json().get("data") or {}).get("id")
        if uid:
            _MY_ID.update(id=uid, ts=now)
        return uid
    except Exception:
        return _MY_ID["id"]


def sell_price_list(slug, rank=None, exclude_me=True, subtype=None):
    """返回卖单价格列表（游戏中优先，其次在线，最后全部）；默认排除自己的订单"""
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    _throttle()
    d = _get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    sells = [o for o in data if o.get("type") == "sell" and o.get("visible")]
    if rank is not None:
        sells = [o for o in sells
                 if (0 if o.get("rank") is None else int(o.get("rank"))) == int(rank)]
    if subtype:
        sells = [o for o in sells if str(o.get("subtype") or "") == str(subtype)]
    if exclude_me:
        myid = my_user_id()
        if myid:
            sells = [o for o in sells if (o.get("user") or {}).get("id") != myid]
    def st(o):
        return (o.get("user") or {}).get("status", "")
    ing = [o["platinum"] for o in sells if st(o) == "ingame"]
    onl = [o["platinum"] for o in sells if st(o) == "online"]
    return ing or onl or [o["platinum"] for o in sells]


def buy_price_list(slug, rank=None, exclude_me=True, subtype=None):
    """返回求购单价格列表（游戏中优先，其次在线，最后全部）；默认排除自己的订单"""
    h = {"User-Agent": auth.APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    _throttle()
    d = _get(f"{API}/orders/item/{slug}", headers=h, timeout=30).json()
    data = d.get("data") or []
    buys = [o for o in data if o.get("type") == "buy" and o.get("visible")]
    if rank is not None:
        buys = [o for o in buys
                if (0 if o.get("rank") is None else int(o.get("rank"))) == int(rank)]
    if subtype:
        buys = [o for o in buys if str(o.get("subtype") or "") == str(subtype)]
    if exclude_me:
        myid = my_user_id()
        if myid:
            buys = [o for o in buys if (o.get("user") or {}).get("id") != myid]

    def st(o):
        return (o.get("user") or {}).get("status", "")
    ing = [o["platinum"] for o in buys if st(o) == "ingame"]
    onl = [o["platinum"] for o in buys if st(o) == "online"]
    return ing or onl or [o["platinum"] for o in buys]


def reprice_all(buy_follow=False):
    """把所有「出售」订单改成「游戏中最低价-1」；buy_follow=True 时求购单跟到「最高收价+1」。
    返回 (改动数, 明细)

    登录过期抛 AuthError；拿不到自己账号 ID / 网络异常抛 RuntimeError
    （宁可不跟这一轮，也不能把自己算进最低价 → 自己越改越低）
    """
    if not auth.has_token():
        raise AuthError(AUTH_EXPIRED_MSG)
    myid = my_user_id()
    if not myid:
        raise RuntimeError("拿不到自己账号 ID（/me 失败），本轮跳过，避免把自己算进最低价")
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
        if not o.get("visible"):
            continue
        is_buy = o.get("type") == "buy"
        if o.get("type") != "sell" and not (is_buy and buy_follow):
            continue
        slug = id2slug.get(o.get("itemId"))
        if not slug:
            continue
        try:
            if is_buy:
                prices = buy_price_list(slug, o.get("rank"), subtype=o.get("subtype"))
            else:
                prices = sell_price_list(slug, o.get("rank"), subtype=o.get("subtype"))
        except Exception:
            continue
        if not prices:
            continue
        sp = sorted(prices)
        median = sp[len(sp) // 2]
        if is_buy:
            # 求购跟价：出到「最高收价 +1」；防离谱：不超过中位价 3 倍（避免被异常高价求购带着走）
            target = max(sp) + 1
            if target > max(10, int(median * 3)):
                continue
        else:
            # 防「1p 害人」：只有中位价 >= 15p、最低价 <= 3p 且不到中位价 20% 时，
            # 才把极低价当捣乱单过滤；其它情况直接按最低价 -1 跟
            minp = sp[0]
            if median >= 15 and minp <= 3 and minp < median * 0.2:
                floor_price = max(5, int(median * 0.4))
                valid = [p for p in prices if p >= floor_price] or [p for p in prices if p > 3] or prices
            else:
                valid = prices
            target = max(1, min(valid) - 1)
        if o["platinum"] == target:
            continue
        ok, st = update_order(o["id"], target)
        if ok:
            changed += 1
            details.append(f"{slug}: {o['platinum']} -> {target}" + ("（求购）" if is_buy else ""))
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
    """紫卡拍卖查询：拍卖接口限 10 次/分钟（_auction_throttle）+ 结果缓存 45 秒"""
    _throttle()
    url = (f"{V1_API}/auctions/search?type=riven&weapon_url_name={weapon_slug}"
           f"&sort_by={sort_by}")
    if positive_stats:
        url += "&positive_stats=" + ",".join(positive_stats)
    if negative_stats:
        url += "&negative_stats=" + ",".join(negative_stats)
    now = time.time()
    hit = _AUCTION_CACHE.get(url)
    if hit and now - hit[0] < 45:
        return hit[1]
    try:
        _auction_throttle()
        r = _get(url, headers=auth.headers(), timeout=20)
        d = r.json()
        aucs = d.get("payload", {}).get("auctions", []) or []
        _AUCTION_CACHE[url] = (now, aucs)
        if len(_AUCTION_CACHE) > 80:
            for k in list(_AUCTION_CACHE)[:20]:
                _AUCTION_CACHE.pop(k, None)
        return aucs
    except RateLimitError:
        raise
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
    """生成拍卖联系卖家的私聊：沿用官网标准句式 + 提及 warframe.market + 应用名

    （TOS §5：自定义信息需价格/物品正确并提及本网站；§11：含应用名）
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
        label = f"{name} ({en_name})" if name else en_name
        return (f'/w {seller} Hi! I want to buy: "{label}" for {price} platinum. '
                f'(warframe.market) {APP_TAG}')
    dmg = it.get("damage", "?")
    el_en = str(it.get("element", "")).capitalize()
    detail = f"{en_name} ({dmg}% {el_en})"
    return (f'/w {seller} Hi! I want to buy: "{detail}" for {price} platinum. '
            f'(warframe.market) {APP_TAG}')


def _cached(key, url):
    if key not in _CACHE:
        _throttle()
        d = _get(url, headers=auth.headers(), timeout=30).json()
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
    now = time.time()
    hit = _AUCTION_CACHE.get(url)
    if hit and now - hit[0] < 45:
        return hit[1]
    try:
        _auction_throttle()
        r = _get(url, headers=auth.headers(), timeout=20)
        d = r.json()
        aucs = d.get("payload", {}).get("auctions", []) or []
        _AUCTION_CACHE[url] = (now, aucs)
        if len(_AUCTION_CACHE) > 80:
            for k in list(_AUCTION_CACHE)[:20]:
                _AUCTION_CACHE.pop(k, None)
        return aucs
    except RateLimitError:
        raise
    except Exception:
        return []
