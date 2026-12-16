# -*- coding: utf-8 -*-
"""物品名匹配（中文优先）：OCR 文字 → warframe.market slug / itemId
依赖 /v2/items 返回的 i18n 中英文名。
性能：物品表只加载一次（内存缓存），缓存文件存 %LOCALAPPDATA%。"""
import os, re, json, difflib, time
import requests
import auth

API = "https://api.warframe.market/v2"
HEADERS = {"User-Agent": auth.APP_UA, "Accept": "application/json",
           "Platform": "pc", "Language": "zh-hans"}

_APP_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
CACHE = os.path.join(_APP_DIR, "items_cache.json")
_ITEMS = None   # 内存缓存（关键：只加载一次）

def _norm(s):
    """规范化：去空格/标点，保留中文+字母数字，转小写"""
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]', '', (s or '').lower())


# 中文玩家常用昵称（只收公认度高、使用广泛的；可自行扩充）
ALIASES = {
    # —— 战甲 ——
    "咖喱": "excalibur",                  # Excalibur（虽不可交易，但公认度高）
    "诺娃": "nova", "诺瓦": "nova",
    "哪吒": "nezha",
    "悟空": "wukong", "猴子": "wukong",
    "高斯": "gauss",
    "摸尸": "nekros", "摸鱼": "nekros", "死灵": "nekros",
    "冰男": "frost", "冰": "frost",
    "火男": "ember", "火": "ember",
    "电男": "volt", "电": "volt",
    "磁妹": "mag", "磁力": "mag", "磁": "mag",
    "女枪": "mesa",
    "沙王": "inaros", "沙男": "inaros", "沙": "inaros",
    "猫甲": "khora", "猫女": "khora", "猫": "khora",
    "双子": "equinox",
    "瓦尔基里": "valkyr", "女武神": "valkyr",
    "老头": "vauban",
    "幽灵": "revenant", "夜灵": "revenant",
    "玻璃": "gara",
    "奶妈": "trinity", "奶": "trinity",
    "音妈": "banshee",
    "洛基": "loki",
    "幻影": "mirage",
    "灰烬": "ash",
    "犀牛": "rhino", "牛": "rhino",
    "龙王": "chroma", "龙": "chroma",
    "树精": "oberon",
    "鱼人": "hydroid",
    "鸟人": "zephyr", "风女": "zephyr",
    "女皇": "hildryn",
    "血妈": "garuda",
    "毒妈": "saryn", "毒": "saryn",
    "铁拳": "atlas",
    "猎手": "ivara",
    "蝶妹": "titania",
    "林波": "limbo",
    # —— 新战甲/更多俗称 ——
    "刀哥": "kullervo", "库勒沃": "kullervo",
    "陀螺": "gyre", "旋风": "gyre",
    "狼妹": "voruna", "沃鲁娜": "voruna",
    "但丁": "dante",
    "武僧": "baruuk", "和尚": "baruuk",
    "蛆甲": "nidus", "蛆": "nidus",
    "音女": "octavia", "音甲": "octavia",
    "滑板妹": "yareli", "雅雷利": "yareli",
    "船长": "sevagoth", "塞瓦格斯": "sevagoth",
    "胖子": "grendel", "格雷德尔": "grendel",
    "海德林": "hildryn",
    "水晶": "citrine", "晶石": "citrine",
    "石头人": "qorvex",
    "卡利班": "caliban",
    "翡翠": "jade", "杰德": "jade",
    "达加斯": "dagath",
    "扎库": "xaku", "虚空甲": "xaku",
    "斯巴达": "styanax",
    "拉沃斯": "lavos",
    "女妖": "banshee",
    "蜘蛛": "khora",
    "鲨鱼": "hydroid",
    "大锤": "rhino",
    "飞刀": "ash",
    "铁皮": "valkyr",
    "地狱火": "ember",
    "霓虹": "gauss",
    "剑圣": "kullervo",
    "小丑": "mirage",
    "女坦": "hildryn",
    "男爵": "chroma",
    "大树": "oberon", "德鲁伊": "oberon",
    "泥人": "atlas",
    "蛇女": "ivara",
    "夜神": "wisp", "幽灵女": "wisp",
    "战神": "garuda",
    "恶魔": "revenant", "吸血鬼": "revenant",
    "天使": "trinity", "奶爸": "trinity",
    "雷神": "volt",
    "冰霜": "frost",
    "火焰": "ember",
    "磁力女": "mag",
    "幻影女": "mirage",
    "毒蛇": "saryn",
    "白骨": "nekros",
}


def apply_aliases(text):
    """把中文昵称替换成英文名，便于匹配。

    规则（避免破坏完整物品名）：
    - 只对短查询（≤4 个字）做别名替换；完整物品名（如"冰霜夜灵之触"）原样返回
    - 先整句匹配别名（长别名优先），其次允许"别名+后缀"（如"诺娃p"）
    """
    t = (text or "").strip()
    if not t:
        return t
    tn = _norm(t)
    if len(tn) > 4:
        return t
    aliases = sorted(ALIASES.items(), key=lambda kv: -len(_norm(kv[0])))
    for cn, en in aliases:
        if tn == _norm(cn):
            return en
    for cn, en in aliases:
        if len(_norm(cn)) >= 2 and tn.startswith(_norm(cn)):
            # 只有后缀是少量英文字母/数字时才替换（如 "诺娃p"），
            # 避免把"冰霜短枪"这类官方名改坏
            tail = t[len(cn):].strip()
            if tail and len(tail) <= 3 and all(c.isascii() and (c.isalnum() or c in " ") for c in tail):
                return en + tail
    return t


def search_items(text, limit=8):
    """边输边搜：按 前缀 → 包含 的顺序返回候选 [(中文名, 英文名, slug)]"""
    t = _norm(apply_aliases(text))
    if not t:
        return []
    items = load_items()
    prefix, contain = [], []
    for k, (slug, iid, zh, en, _mr, _ref) in items.items():
        name_zh = zh or en or slug
        name_en = en or zh or slug
        if k.startswith(t):
            prefix.append((name_zh, name_en, slug))
        elif t in k:
            contain.append((name_zh, name_en, slug))
    out, seen = [], set()
    for zh, en, slug in prefix + contain:
        if slug in seen:
            continue
        seen.add(slug)
        out.append((zh, en, slug))
        if len(out) >= limit:
            break
    # 模糊兜底（前缀/包含没搜到时，按相似度补足）
    # 但如果输入是俗称别名（如"咖喱"=Excalibur 不可交易），没有匹配就别硬凑噪声
    _alias_used = apply_aliases(text) != text
    if _alias_used and not out:
        return []
    if len(out) < limit and not _alias_used:
        scored = []
        for k, (slug, iid, zh, en, _mr, _ref) in items.items():
            if slug in seen:
                continue
            name_zh = zh or en or slug
            name_en = en or zh or slug
            r = max(difflib.SequenceMatcher(None, t, _norm(name_zh)).ratio(),
                    difflib.SequenceMatcher(None, t, _norm(name_en)).ratio())
            if r >= 0.5:
                scored.append((r, name_zh, name_en, slug))
        scored.sort(key=lambda x: -x[0])
        for _r, zh, en, slug in scored:
            if slug in seen:
                continue
            seen.add(slug)
            out.append((zh, en, slug))
            if len(out) >= limit:
                break
    return out


def suggest(text, n=5):
    """给出最接近的候选物品，返回 [(score, 中文名, 英文名)]"""
    t = _norm(apply_aliases(text))
    if not t:
        return []
    items = load_items()
    scored = []
    for k, (slug, iid, zh, en, _mr, _ref) in items.items():
        r = difflib.SequenceMatcher(None, t, k).ratio()
        if t in k or k in t:            # 包含关系加分
            r = max(r, 0.8)
        if r >= 0.35:
            scored.append((r, zh or en or slug, en or zh or slug))
    scored.sort(key=lambda x: -x[0])
    # 去重（中文名重复的只留一个）
    out, seen = [], set()
    for r, zh, en in scored:
        key = (zh, en)
        if key in seen:
            continue
        seen.add(key)
        out.append((r, zh, en))
        if len(out) >= n:
            break
    return out

def load_items(force=False):
    """返回 {规范化名: (slug, itemId, 中文名, 英文名)}；内存缓存，只加载一次"""
    global _ITEMS
    if _ITEMS is not None and not force:
        return _ITEMS
    if os.path.exists(CACHE) and not force:
        try:
            if time.time() - os.path.getmtime(CACHE) > 7 * 86400:
                raise RuntimeError("items cache too old")     # 超过 7 天重新拉（新物品才会出现）
            with open(CACHE, encoding="utf-8") as f:
                data = json.load(f)
            d = {k: tuple(v) for k, v in data.items()}
            if d and len(next(iter(d.values()))) == 6:   # 6 元组才是新版（含 maxRank + gameRef）
                _ITEMS = d
                return _ITEMS
        except Exception:
            pass
    d = requests.get(f"{API}/items", headers=HEADERS, timeout=60).json()
    m = {}
    for it in d.get("data", []):
        slug = it.get("slug", "")
        iid = it.get("id", "")
        i18n = it.get("i18n") or {}
        zh = (i18n.get("zh-hans") or {}).get("name", "")
        en = (i18n.get("en") or {}).get("name", "")
        mr = it.get("maxRank")
        mr = int(mr) if mr is not None else 0
        ref = it.get("gameRef") or ""
        if zh:
            m[_norm(zh)] = (slug, iid, zh, en, mr, ref)
        if en:
            m[_norm(en)] = (slug, iid, zh, en, mr, ref)
    try:
        os.makedirs(_APP_DIR, exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump({k: list(v) for k, v in m.items()}, f, ensure_ascii=False)
    except Exception:
        pass
    _ITEMS = m
    return m

def _similar(a, b):
    """两个物品名的相似度（规范化后）"""
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()

def _is_subsequence(a, b):
    """a 的字符是否按顺序出现在 b 里（如 mag一套 ⊂ magprime一套）"""
    it = iter(b)
    return all(c in it for c in a)


def _best_for(txt):
    """单段文字 → 最佳物品匹配 (score, slug, itemId, zh, en)"""
    t = _norm(apply_aliases(txt))
    if len(t) < 4:
        return None
    items = load_items()
    if t in items:
        slug, iid, zh, en, _mr, _ref = items[t]
        return (1.0, slug, iid, zh, en)
    best = None
    for k, (slug, iid, zh, en, _mr, _ref) in items.items():
        if t in k:
            sc = 0.7 + min(len(t), len(k)) / max(len(t), len(k)) * 0.3
            if best is None or sc > best[0]:
                best = (sc, slug, iid, zh, en)
    if best:
        return best
    close = difflib.get_close_matches(t, list(items.keys()), n=1, cutoff=0.65)
    if close:
        slug, iid, zh, en, _mr, _ref = items[close[0]]
        r = difflib.SequenceMatcher(None, t, close[0]).ratio()
        # 子序列命中（如 mag一套 ⊂ magprime一套）加分
        if _is_subsequence(t, close[0]):
            r = max(r, 0.82)
        return (r, slug, iid, zh, en)
    return None

def resolve_item(text):
    """任意输入 → 唯一物品 (score, slug, itemId, zh, en)
    先 _best_for；不行再走联想候选（短码 k14 / 核桃 k14 / A14 等），唯一命中才采用"""
    m = _best_for(text)
    if not m:
        # 缓存超过 1 天且没匹配到 → 刷新一次物品表（可能出了新物品）
        try:
            if time.time() - os.path.getmtime(CACHE) > 86400:
                load_items(force=True)
                m = _best_for(text)
        except Exception:
            m = None
    if m:
        return m
    try:
        cands = search_items(text, 8)
    except Exception:
        cands = []
    if len(cands) == 1:
        zh, en, slug = cands[0]
        q = _norm(text)
        hay = _norm(zh) + " " + _norm(en) + " " + slug
        # 去掉"核桃/遗物/一套/部件"等泛词后，核心词要出现在候选名里
        q_core = re.sub(r"(核桃|遗物|一套|部件|蓝图|战甲|武器|紫卡|mod)", "", q)
        # 必须「整串输入（或去掉泛词后的核心词）真的出现在候选名里」才采用
        # （防止 信条·特拉 → 棱晶·特拉 这种只沾了两个字就被误配）
        if q and len(q) >= 2 and (q in hay or (len(q_core) >= 3 and q_core in hay)):
            meta = item_meta(slug)
            if meta:
                return (0.9, slug, meta[2], meta[0], meta[1])
    return None


def resolve_candidates(text, limit=8):
    """解析失败时的候选列表 [(zh, en, slug)]"""
    try:
        return search_items(text, limit)
    except Exception:
        return []


_SET_INDEX = None


def _set_index():
    """套装 → 部件 索引（懒加载）：(按前缀长度降序的套装 slug 列表, {套装: [部件...]})"""
    global _SET_INDEX
    if _SET_INDEX is None:
        items = load_items()
        slugs = set()
        for k, v in items.items():
            if v[0]:
                slugs.add(v[0])
        sets = sorted([s for s in slugs if s.endswith("_set")], key=len, reverse=True)
        parts = {}
        for s in sets:
            pre = s[:-4]
            pl = sorted(x for x in slugs
                        if x.startswith(pre) and x != s and not x.endswith("_set"))
            if pl:
                parts[s] = pl
        _SET_INDEX = (sets, parts)
    return _SET_INDEX


def set_parts(set_slug):
    """套装 slug → 部件 slug 列表（没有部件数据返回 []）"""
    if not set_slug or not set_slug.endswith("_set"):
        return []
    _, parts = _set_index()
    return list(parts.get(set_slug) or [])


def set_of_part(part_slug):
    """部件 slug → 所属套装 slug（找不到返回 None；最长前缀优先）"""
    if not part_slug or part_slug.endswith("_set"):
        return None
    sets, _ = _set_index()
    for s in sets:
        if part_slug.startswith(s[:-4]) and part_slug != s:
            return s
    return None


def item_meta(slug):
    """按 slug 返回 (中文名, 英文名, itemId, maxRank)；找不到返回 None"""
    items = load_items()
    for k, (s, iid, zh, en, mr, _ref) in items.items():
        if s == slug:
            return (zh, en, iid, mr)
    return None


_DUCATS = None


def _load_ducats():
    """加载杜卡德数据（uniqueName → 杜卡德）"""
    global _DUCATS
    if _DUCATS is not None:
        return _DUCATS
    _DUCATS = {}
    try:
        import sys
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        cands = [
            os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "data_ducats.json"),
            os.path.join(base, "data_ducats.json"),
        ]
        for fp in cands:
            try:
                with open(fp, encoding="utf-8") as f:
                    d = json.load(f)
                if d:
                    _DUCATS = d
                    break
            except Exception:
                continue
    except Exception:
        pass
    return _DUCATS


def ducats_for_slug(slug):
    """物品 slug → 杜卡德价值（没有则 None）"""
    try:
        items = load_items()
        ref = None
        for k, (s, iid, zh, en, mr, r) in items.items():
            if s == slug:
                ref = r
                break
        if not ref:
            return None
        duc = _load_ducats()
        if ref in duc:
            return duc[ref]
        # 路径归一化再试
        for seg in ("/Types/Game/StoreItems/", "/StoreItems/", "/Types/Game/"):
            alt = ref.replace(seg, "/")
            if alt in duc:
                return duc[alt]
        # 后缀互换：WM 用 Blueprint，官方数据用 Component（同一部件）
        head = ref.rsplit("/", 1)[0]
        tail = ref.rsplit("/", 1)[-1]
        for a, b in (("Blueprint", "Component"), ("Component", "Blueprint"),
                     ("Helmet", "Neuroptics"), ("Neuroptics", "Helmet")):
            if a in tail:
                alt = head + "/" + tail.replace(a, b, 1)
                if alt in duc:
                    return duc[alt]
    except Exception:
        pass
    return None


def game_ref_map():
    """返回 {游戏内路径: 中文名}（用 WM 物品的 gameRef 建表）"""
    items = load_items()
    m = {}
    for k, (s, iid, zh, en, mr, ref) in items.items():
        if ref and zh:
            m.setdefault(ref, zh)
    return m


def max_rank(slug):
    """物品最高等级（mod 10、赋能 5，其它 0）"""
    m = item_meta(slug)
    return m[3] if m else 0


def match(text):
    """OCR 一行 → (slug, itemId, 中文名, 英文名, 置信度) 或 None"""
    m = _best_for(text)
    if not m:
        return None
    return m[1], m[2], m[3], m[4], m[0]

if __name__ == "__main__":
    import time
    t0 = time.time()
    load_items()
    print(f"加载: {time.time()-t0:.2f}s")
    for n in ["Caliban Prime 机体 蓝图", "大久和弓 Prime 上弓臂", "丧钟 Prime 枪机"]:
        print(n, "->", _best_for(n))
