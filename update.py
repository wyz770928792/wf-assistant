# -*- coding: utf-8 -*-
"""检查 / 自动更新（GitHub Releases）"""
import re
import time

import requests
import config

API_RELEASE = "https://api.github.com/repos/{repo}/releases/latest"
PAGE_LATEST = "https://github.com/{repo}/releases/latest"
DL_URL = "https://github.com/{repo}/releases/download/{tag}/{name}"


def _ver_tuple(s):
    """'1.2.3' -> (1, 2, 3)，容错处理"""
    out = []
    for part in str(s or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:4])


def _ua():
    return "WF-Assistant/" + str(getattr(config, "VERSION", "1.3"))


# 国内直连 GitHub 慢/不稳时的下载加速镜像（「镜像前缀 + 原 GitHub 地址」形式）。
# 镜像只负责加速下载；文件仍用 GitHub 上的 SHA256 校验，镜像无法篡改。
# 2026-12-20 不挂 VPN 直连实测（前 2MB 速度）：edgeone/hk.gh-proxy.org 最快（1.3~1.8MB/s），
# gh-proxy.org 0.4MB/s，gh-proxy.com / monlor / cdn / ddayh / imciel 勉强可用，ghproxy.net / ddlc 常挂 → 放最后兜底。
MIRRORS = [
    "https://edgeone.gh-proxy.org/",
    "https://hk.gh-proxy.org/",
    "https://gh-proxy.org/",
    "https://gh-proxy.com/",
    "https://gh.monlor.com/",
    "https://cdn.gh-proxy.org/",
    "https://hub.ddayh.com/",
    "https://ghproxy.imciel.com/",
    "https://ghproxy.net/",
    "https://gh.ddlc.top/",
]


def mirror_host(m):
    """镜像显示名：https://xxx/ → xxx（失败提示里标明是哪个镜像）"""
    try:
        return str(m).split("//", 1)[-1].strip("/")
    except Exception:
        return str(m)


def mirrors_for(url):
    """给一个 GitHub 下载地址，返回尝试顺序：[原地址, 镜像1, 镜像2, ...]（去重）"""
    out = [url]
    u = url or ""
    if "github.com/" in u or "githubusercontent.com/" in u:
        for m in MIRRORS:
            c = m.rstrip("/") + "/" + u
            if c not in out:
                out.append(c)
    return out


# 本机常见代理端口（v2rayN 10808/10809、Clash 7890/7897、Watt Toolkit 等）
# 加速器/代理只要开了本地端口，即使没开「系统代理」，更新也能自动走它
LOCAL_PROXY_PORTS = [10808, 10809, 7890, 7897, 4780, 1080, 8889, 2080, 33210]


def local_proxies():
    """探测本机正在监听的常见代理端口；返回 ['http://127.0.0.1:10808', ...]"""
    out = []
    try:
        import socket
        for p in LOCAL_PROXY_PORTS:
            s = socket.socket()
            s.settimeout(0.25)
            try:
                if s.connect_ex(("127.0.0.1", p)) == 0:
                    out.append("http://127.0.0.1:%d" % p)
            except Exception:
                pass
            finally:
                try:
                    s.close()
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _sys_proxy_on():
    try:
        import urllib.request
        g = urllib.request.getproxies() or {}
        return bool(g.get("http") or g.get("https"))
    except Exception:
        return False


def _px(px):
    return {"http": px, "https": px} if px else None


def _get(url, timeout=8, headers=None, tries=2):
    """GET 小请求：先按系统网络（系统代理/直连），失败再逐个试本机代理端口；
    没挂 VPN 时直连 GitHub 偶尔很慢 → 自动重试（tries 次），避免「检查更新」因一次超时被当成没新版"""
    h = {"User-Agent": _ua()}
    if headers:
        h.update(headers)
    for attempt in range(max(1, int(tries or 1))):
        for px in [None] + [_px(p) for p in local_proxies()]:
            try:
                r = requests.get(url, timeout=timeout, headers=h, proxies=px)
                if r is not None:
                    return r
            except Exception:
                continue
        if attempt + 1 < max(1, int(tries or 1)):
            time.sleep(1.0)
    return None


def fetch_text(url, timeout=20):
    """取小文本（如 SHA256SUMS.txt）：原地址/镜像/本机代理 依次试；都失败返回 None"""
    plan = []
    pxs = local_proxies()
    for u in mirrors_for(url)[:5]:        # 原地址 + 前 4 个镜像（小文件不用把 10 个全试一遍）
        plan.append((u, None))
        for px in pxs:
            plan.append((u, _px(px)))
    for u, px in plan:
        try:
            r = requests.get(u, timeout=timeout, headers={"User-Agent": _ua()}, proxies=px)
            if r.status_code == 200 and (r.text or "").strip():
                return r.text
        except Exception:
            continue
    return None


def download_plan(url):
    """更新下载尝试顺序（返回 [{url, label, proxies}]）：
    · 有系统代理（挂了 VPN）：GitHub 直连 → 本机代理 → 国内镜像 → 镜像+代理
    · 没系统代理但探到本机代理端口：本机代理 → GitHub 直连 → 镜像 → 镜像+代理
    · 啥都没有（没挂 VPN / 没代理）：**国内镜像优先**（实测直连 GitHub 常被断/很慢）→ GitHub 直连兜底 → 镜像+代理
    镜像 label 带域名（如「镜像 edgeone.gh-proxy.org」），失败时能看清是哪个源。"""
    pxs = local_proxies()
    has_sys = _sys_proxy_on()
    plan = []

    def add(u, label, px=None):
        plan.append({"url": u, "label": label, "proxies": _px(px) if px else None})

    if has_sys:
        add(url, "GitHub")
    for px in pxs:
        add(url, "本机代理", px)
    if (not has_sys) and pxs:
        add(url, "GitHub")
    for m in MIRRORS:
        add(m.rstrip("/") + "/" + url, "镜像 " + mirror_host(m))
    if (not has_sys) and (not pxs):
        add(url, "GitHub 直连")
    for m in MIRRORS:
        c = m.rstrip("/") + "/" + url
        for px in pxs:
            add(c, "镜像 " + mirror_host(m) + " + 代理", px)
    # 去重（同 url + 同代理 只留第一个）
    seen, out = set(), []
    for it in plan:
        k = (it["url"], str(it.get("proxies")))
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


def fetch_update_info():
    """返回比本地更新的版本信息 {'version', 'assets': {文件名: 下载地址}, 'body'}；
    已是最新 / 网络不通 → None。先走 GitHub API，失败时用 releases/latest 跳转兜底（避开匿名限流）。"""
    repo = getattr(config, "REPO", None)
    if not repo:
        return None
    tag, assets, body, digests = None, {}, "", {}
    try:
        api_url = API_RELEASE.format(repo=repo)
        r = _get(api_url, timeout=12, tries=2,
                 headers={"Accept": "application/vnd.github+json"})
        if not (r is not None and r.status_code == 200):
            # 直连 GitHub API 被断 / 超时 → 用国内镜像代理 API（实测 gh-proxy.org 系镜像可代 api.github.com）
            for _m in MIRRORS:
                try:
                    rr = _get(_m.rstrip("/") + "/" + api_url, timeout=10, tries=1,
                              headers={"Accept": "application/vnd.github+json"})
                except Exception:
                    rr = None
                if rr is not None and rr.status_code == 200:
                    r = rr
                    break
        if r is not None and r.status_code == 200:
            j = r.json()
            tag = (j.get("tag_name") or "").lstrip("v").strip()
            body = j.get("body") or ""
            for a in j.get("assets") or []:
                name = a.get("name")
                url = a.get("browser_download_url")
                if name and url:
                    assets[name] = url
                    dg = str(a.get("digest") or "").lower()
                    if dg.startswith("sha256:"):
                        digests[name] = dg.split(":", 1)[1].upper()
    except Exception:
        pass
    if not tag:
        try:
            r = _get(PAGE_LATEST.format(repo=repo), timeout=12, tries=2)
            if r is not None:
                m = re.search(r"/releases/tag/([^/?#]+)", r.url or "")
                if m:
                    tag = m.group(1).lstrip("v").strip()
        except Exception:
            pass
    if not tag or _ver_tuple(tag) <= _ver_tuple(config.VERSION):
        return None
    # 兜底地址（GitHub 固定规则：releases/download/<tag>/<文件名>）
    assets.setdefault("WF-Assistant.exe", DL_URL.format(repo=repo, tag="v" + tag, name="WF-Assistant.exe"))
    assets.setdefault("WF-Assistant-Setup-%s.exe" % tag,
                      DL_URL.format(repo=repo, tag="v" + tag, name="WF-Assistant-Setup-%s.exe" % tag))
    assets.setdefault("SHA256SUMS.txt", DL_URL.format(repo=repo, tag="v" + tag, name="SHA256SUMS.txt"))
    return {"version": tag, "assets": assets, "body": body, "digests": digests}


def check_latest():
    """返回比本地更新的版本号字符串，或 None（兼容旧调用）"""
    try:
        info = fetch_update_info()
        return info["version"] if info else None
    except Exception:
        return None


def fetch_changelog(info, timeout=8):
    """取「本次更新内容」：优先 release 里的 更新日志.txt 资产（小文件，走 GitHub/镜像），
    失败则用 release 说明 body。都拿不到返回空串。"""
    info = info or {}
    try:
        a = info.get("assets") or {}
        url = a.get("更新日志.txt") or a.get("CHANGELOG.txt")
        if url:
            txt = fetch_text(url, timeout=timeout)
            if txt and txt.strip():
                return txt.strip()
    except Exception:
        pass
    try:
        return (info.get("body") or "").strip()
    except Exception:
        return ""
