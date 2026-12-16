# -*- coding: utf-8 -*-
"""信条武器（Ergo Glast）/ 终幕武器（埃莉诺）轮换信息：武器 + 元素 + 加成%

数据来源：wiki.warframe.com 的 "Current Valence Bonuses" 表（玩家上报）
获取方式：优先直接 HTTP；被 Cloudflare 拦截时用工具自带浏览器（CDP）抓取 raw 文本；
         都失败时回退到内置快照 data_rotation.json（离线也能看，但可能过期）
缓存：%LOCALAPPDATA%\\WF助手\\rotation.json（到下次轮换时间自动失效）
轮换周期：都是每 4 天 00:00 UTC 换一次
  · 信条武器（Ergo Glast，中继站，40 堕落全息密钥/把）：5 把固定，元素与加成重roll
  · 终幕武器（埃莉诺，霍瓦尼亚，活体心肌细胞×10/把）：14 把分 A/B 两批（各 7 把）轮换
"""
import datetime
import json
import os
import re
import sys
import time

import requests

import auth

APP_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
CACHE = os.path.join(APP_DIR, "rotation.json")
WIKI = "https://wiki.warframe.com/w/"
PAGES = {"tenet": "Tenet_Weapons", "coda": "Coda_Weapons"}

# 轮换基准时间（取自 wiki 的 {{Countdown}} 模板）
TENET_EPOCH = datetime.datetime(2015, 12, 3, tzinfo=datetime.timezone.utc)
CODA_EPOCH = datetime.datetime(2025, 3, 18, tzinfo=datetime.timezone.utc)
CYCLE_DAYS = 4

ELEM_ZH = {
    "impact": "冲击", "puncture": "穿刺", "slash": "切割",
    "heat": "火焰", "cold": "冰冻", "electricity": "电击", "toxin": "毒素",
    "blast": "爆炸", "corrosive": "腐蚀", "gas": "毒气", "magnetic": "磁力",
    "radiation": "辐射", "viral": "病毒",
}

# 英文名（wiki）→ 官方国际服简体中文（data_zh 核对过）
WEAPON_ZH = {
    # 信条（Ergo Glast）
    "Tenet Agendus": "信条·集议", "Tenet Exec": "信条·枢密", "Tenet Ferrox": "信条·铁晶磁轨炮",
    "Tenet Grigori": "信条·格里高利", "Tenet Livia": "信条·莉薇娅",
    # 终幕（埃莉诺）
    "Coda Bassocyst": "终幕·低音爆囊", "Coda Bubonico": "终幕·横痃重炮",
    "Coda Catabolyst": "终幕·异化者", "Coda Caustacyst": "终幕·灼蚀变体镰",
    "Coda Hema": "终幕·血肢", "Coda Hirudo": "终幕·蚂蟥", "Coda Mire": "终幕·米尔",
    "Coda Motovore": "终幕·噬轮", "Coda Pathocyst": "终幕·病囊飞刃",
    "Coda Pox": "终幕·脓痘", "Coda Sporothrix": "终幕·孢丝感染枪",
    "Coda Synapse": "终幕·突触生化枪", "Coda Tysis": "终幕·啐沫者",
    "Dual Coda Torxica": "终幕·孢蚀双枪",
}
CODA_BATCHES = {
    "A": ["Coda Catabolyst", "Coda Hema", "Coda Mire", "Coda Motovore",
          "Coda Pox", "Coda Sporothrix", "Dual Coda Torxica"],
    "B": ["Coda Bassocyst", "Coda Bubonico", "Coda Caustacyst", "Coda Hirudo",
          "Coda Pathocyst", "Coda Synapse", "Coda Tysis"],
}

_ROW_RE = re.compile(
    r"<tr>\s*<td>\s*(?:\{\{Weapon\|)?([^}<]+?)(?:\}\})?\s*</td>\s*"
    r"<td>\s*\{\{D\|([^}]+)\}\}\s*</td>\s*"
    r"<td>\s*\{\{[^|}]*\|([\d.]+)\}\}\s*</td>\s*</tr>",
    re.S | re.I,
)


def _rows(raw):
    """解析 raw 里的加成表行 → [{en, zh, element, element_zh, pct}]"""
    out, seen = [], set()
    for m in _ROW_RE.finditer(raw or ""):
        en = re.sub(r"\s+", " ", m.group(1)).strip()
        el = m.group(2).strip().lower()
        try:
            pct = float(m.group(3))
        except Exception:
            continue
        if not en or en in seen:
            continue
        seen.add(en)
        out.append({"en": en, "zh": WEAPON_ZH.get(en, en), "element": el,
                    "element_zh": ELEM_ZH.get(el, el.capitalize()), "pct": pct})
    return out


def _to_dt(ts):
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)


def _next_ts(epoch, now_ts):
    """下一次轮换时间（epoch 起每 4 天 00:00 UTC）"""
    secs = now_ts - epoch.timestamp()
    period = CYCLE_DAYS * 86400
    return epoch.timestamp() + (int(secs // period) + 1) * period


def _coda_batch(now_ts):
    """按周期推算当前批次（A: 0-3 天，B: 4-7 天）"""
    days = int((now_ts - CODA_EPOCH.timestamp()) // 86400)
    return "A" if days % (CYCLE_DAYS * 2) < CYCLE_DAYS else "B"


def _parse_coda(raw, now_ts):
    pred = _coda_batch(now_ts)
    sections = {}
    for b in ("A", "B"):
        m = re.search(r"Weapon \(Batch %s\)" % b, raw or "")
        if m:
            start = m.end()
            n = re.search(r"Weapon \(Batch [AB]\)", raw[start:])
            sections[b] = raw[start:start + n.start()] if n else raw[start:]
    cand = []
    for b in ("A", "B"):
        rws = _rows(sections.get(b, ""))
        if rws and {r["en"] for r in rws} <= set(CODA_BATCHES[b]):
            cand.append((b, rws))
    for b, rws in cand:
        if b == pred:
            return rws, b
    if cand:
        return cand[0][1], cand[0][0]
    rws = _rows(raw)
    names = {r["en"] for r in rws}
    if names and names <= set(CODA_BATCHES["A"]):
        return rws, "A"
    if names and names <= set(CODA_BATCHES["B"]):
        return rws, "B"
    return rws, pred


def _build(raws, now_ts=None):
    now_ts = now_ts or time.time()
    t_rows = _rows(raws.get("Tenet_Weapons", ""))
    c_rows, batch = _parse_coda(raws.get("Coda_Weapons", ""), now_ts)
    if not t_rows or not c_rows:
        return None
    src = "wiki.warframe.com"
    return {
        "updated": now_ts,
        "source": src,
        "tenet": {"weapons": t_rows, "batch": None, "next": _next_ts(TENET_EPOCH, now_ts)},
        "coda": {"weapons": c_rows, "batch": batch, "next": _next_ts(CODA_EPOCH, now_ts)},
    }


# ---------- 抓取 ----------

def _fetch_http():
    """直接 HTTP 抓 raw（有些网络能过 Cloudflare；被拦时返回 {}）"""
    out = {}
    h = {"User-Agent": auth.APP_UA, "Accept": "text/plain"}
    for k, page in PAGES.items():
        try:
            r = requests.get(f"{WIKI}{page}?action=raw", headers=h, timeout=12)
            if r.status_code == 200 and "Valence" in r.text:
                out[page] = r.text
        except Exception:
            pass
    return out


def _fetch_cdp():
    """用工具自带浏览器抓 raw（真实浏览器能过 Cloudflare）"""
    try:
        import cdp
    except Exception:
        return {}
    try:
        if not cdp.ensure_browser():
            return {}
        t = cdp._target()
        if not t:
            return {}
        c = cdp.CDP(t["webSocketDebuggerUrl"])
        out = {}
        try:
            c.cmd("Page.enable")
            c.cmd("Page.navigate", {"url": f"{WIKI}Tenet_Weapons"})
            time.sleep(7)
            for k, page in PAGES.items():
                raw = c.ev(f"fetch('/w/{page}?action=raw').then(r => r.text())")
                if raw and "Valence" in str(raw):
                    out[page] = str(raw)
        finally:
            c.close()
        return out
    except Exception:
        return {}


def fetch_live():
    """抓一次实时数据；成功返回 dict，失败返回 None"""
    raws = _fetch_http()
    if len(raws) < len(PAGES):
        try:
            raws2 = _fetch_cdp()
        except Exception:
            raws2 = {}
        for k, v in (raws2 or {}).items():
            raws.setdefault(k, v)
    if len(raws) < len(PAGES):
        return None
    return _build(raws)


# ---------- 缓存 / 快照 ----------

def _snap_path():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "data_rotation.json")


def load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_cache(d):
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def load_snapshot():
    try:
        with open(_snap_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _fresh(d):
    """缓存是否还有效：没到下次轮换时间，且不超过 6 小时"""
    if not d:
        return False
    now = time.time()
    for k in ("tenet", "coda"):
        nxt = (d.get(k) or {}).get("next") or 0
        if now >= nxt:
            return False
    return (now - (d.get("updated") or 0)) < 6 * 3600


def peek():
    """只用缓存/内置快照，不联网（查价页用，避免等 20 秒）"""
    cache = load_cache()
    if cache and _fresh(cache):
        return dict(cache, live=True, stale=False, error="")
    snap = cache or load_snapshot()
    if snap:
        return dict(snap, live=False, stale=True, error="")
    return None


def get(force=False):
    """返回 {"tenet": {...}, "coda": {...}, "updated": ts, "live": bool, "stale": bool, "error": str}

    优先缓存；过期/强制 → 实时抓取；抓取失败 → 旧缓存 → 内置快照
    """
    cache = load_cache()
    if cache and not force and _fresh(cache):
        return dict(cache, live=True, stale=False, error="")
    live, err = None, ""
    try:
        live = fetch_live()
    except Exception as e:
        err = str(e)[:80]
    if live:
        save_cache(live)
        return dict(live, live=True, stale=False, error="")
    fallback = cache or load_snapshot()
    if fallback:
        return dict(fallback, live=False, stale=True, error=err or "抓取失败（wiki 被 Cloudflare 拦截或网络不通）")
    return None


# ---------- 展示辅助 ----------

def remaining_text(next_ts, now_ts=None):
    """距下次轮换还剩多久：'2 天 13 小时'"""
    now_ts = now_ts or time.time()
    left = max(0, int(next_ts - now_ts))
    d, rem = divmod(left, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d} 天 {h} 小时"
    if h:
        return f"{h} 小时 {m} 分"
    return f"{m} 分"


def which_label(which):
    return "信条武器" if which == "tenet" else "终幕武器"


def shop_text(which, data):
    """该商店的说明（在哪儿买 / 用什么货币）"""
    if which == "tenet":
        return "Ergo Glast（中继站·佩兰数列）· 40 堕落全息密钥/把"
    batch = (data.get("coda") or {}).get("batch") or ""
    if batch:
        return f"埃莉诺（霍瓦尼亚）· 第 {batch} 批 · 活体心肌细胞 ×10/把"
    return "埃莉诺（霍瓦尼亚）· 活体心肌细胞 ×10/把"


def weapons_sorted(which, data):
    ws = list((data.get(which) or {}).get("weapons") or [])
    ws.sort(key=lambda w: -float(w.get("pct") or 0))
    return ws


def summary_text(which, data, now_ts=None):
    """给机器人/命令行用的一段文字"""
    now_ts = now_ts or time.time()
    d = data.get(which) or {}
    ws = weapons_sorted(which, data)
    if not ws:
        return f"没有拿到{which_label(which)}的轮换数据"
    lines = [f"🔫 {which_label(which)}轮换（{('第 ' + d['batch'] + ' 批 · ') if d.get('batch') else ''}"
             f"剩 {remaining_text(d.get('next') or now_ts, now_ts)}）"]
    for w in ws:
        lines.append(f"  {w['zh']}　{w['element_zh']} {w['pct']:g}%")
    lines.append(f"  {shop_text(which, data)}")
    if data.get("stale"):
        lines.append(f"  ⚠ 离线快照（更新于 {time.strftime('%m-%d %H:%M', time.localtime(data.get('updated') or 0))}），点刷新可重试")
    return "\n".join(lines)
