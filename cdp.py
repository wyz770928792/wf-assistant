# -*- coding: utf-8 -*-
"""浏览器 CDP 工具：只在需要登录/抽令牌时用一次"""
import subprocess, os, time, json, urllib.request, websocket

def _find_browser():
    """找 Chrome / Edge（Chrome 不一定装在默认路径；没有就试 Edge）"""
    env = os.environ
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(env.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
        os.path.join(env.get("PROGRAMFILES", r"C:\Program Files"), r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(env.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), r"Microsoft\Edge\Application\msedge.exe"),
    ]
    for x in cands:
        if x and os.path.exists(x):
            return x
    return cands[0]


CHROME = _find_browser()
# 工具自己的浏览器配置（首次登录用）；兼容旧工具的配置目录
PROFILE_NEW = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手", "browser-profile")
PROFILE_LEGACY = os.path.expandvars(r"%LOCALAPPDATA%\WFMarketTool\browser-profile")
PORT = 9222


def _profile():
    if os.path.exists(PROFILE_NEW):
        return PROFILE_NEW
    if os.path.exists(PROFILE_LEGACY):
        return PROFILE_LEGACY
    return PROFILE_NEW          # 不存在则新建


def ensure_browser():
    """确保调试浏览器在运行（用已登录的 profile）"""
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2)
        return True
    except Exception:
        pass
    profile = _profile()
    try:
        os.makedirs(os.path.dirname(profile), exist_ok=True)
    except Exception:
        pass
    subprocess.Popen([CHROME, f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
                      "--no-first-run", "--no-default-browser-check", "--window-size=1100,800",
                      "https://warframe.market/"],
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def _target():
    try:
        lst = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=3).read())
    except Exception:
        return None
    for t in lst:
        if t.get("type") == "page" and not t.get("url", "").startswith("chrome://"):
            return t
    return None


class CDP:
    def __init__(self, ws):
        self.ws = websocket.create_connection(ws, timeout=30)
        self.id = 0

    def cmd(self, m, p=None):
        self.id += 1
        self.ws.send(json.dumps({"id": self.id, "method": m, "params": p or {}}))
        while True:
            x = json.loads(self.ws.recv())
            if x.get("id") == self.id:
                return x.get("result", {})

    def ev(self, e, await_p=True):
        return self.cmd("Runtime.evaluate", {"expression": e, "returnByValue": True,
                                             "awaitPromise": await_p}).get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def open_market():
    """打开浏览器并确保页面在 warframe.market，返回 CDP 连接"""
    if not ensure_browser():
        return None
    t = _target()
    if not t:
        return None
    c = CDP(t["webSocketDebuggerUrl"])
    try:
        url = c.ev("location.href") or ""
    except Exception:
        url = ""
    if "warframe.market" not in url:
        c.cmd("Page.enable")
        c.cmd("Page.navigate", {"url": "https://warframe.market/"})
        time.sleep(3)
    return c


def extract_jwt():
    """从已登录的浏览器里抽取 JWT（HttpOnly cookie）"""
    c = open_market()
    if c is None:
        return None
    try:
        cookies = c.cmd("Network.getAllCookies").get("cookies", [])
        tok = next((k["value"] for k in cookies
                    if k.get("name") == "JWT" and "warframe" in k.get("domain", "")), None)
        return tok
    finally:
        c.close()
