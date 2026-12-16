# -*- coding: utf-8 -*-
"""warframe.market WebSocket：在线状态（游戏中/在线/不可见）

重要：warframe.market 的在线状态是「连接在线」的——
只有当 WebSocket 连接保持期间，网页上才显示 游戏中/在线；一旦断开，网页立刻变回离线。
所以这里提供 StatusKeeper：常驻连接 + 自动重连，软件开着就一直保持状态。
"""
import json
import threading
import time

import websocket

import auth

WS_URL = "wss://ws.warframe.market/socket"
HEADERS = {
    "Origin": "https://warframe.market",
    # 官方规则：应用要带可识别的 User-Agent（见 docs.warframe.market/docs/rules）
    "User-Agent": auth.APP_UA,
}

STATUS_ZH = {"ingame": "游戏中", "online": "在线", "invisible": "不可见"}


def status_zh(s):
    return STATUS_ZH.get(str(s or "").lower(), str(s or "?"))


def set_status(status, duration=None):
    """一次性设置状态（兼容旧接口；断开后网页会变回离线，正常请用 StatusKeeper）"""
    tok = auth.ensure_jwt()
    try:
        ws = websocket.create_connection(WS_URL, subprotocols=["wfm"], timeout=15,
                                         header=HEADERS)
    except Exception as e:
        return False, f"连接失败：{str(e)[:80]}"
    try:
        ws.send(json.dumps({"route": "@wfm|cmd/auth/signIn", "id": "1",
                            "payload": {"token": tok or ""}}))
        signed = False
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                m = json.loads(ws.recv())
            except Exception:
                continue
            if m.get("route") == "@wfm|cmd/auth/signIn:ok":
                signed = True
                break
        if not signed:
            return False, "认证失败（令牌可能过期，请重新登录）"
        payload = {"status": status}
        if duration:
            payload["duration"] = duration
        ws.send(json.dumps({"route": "@wfm|cmd/status/set", "id": "2", "payload": payload}))
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                m = json.loads(ws.recv())
            except Exception:
                continue
            r = m.get("route", "")
            if r == "@wfm|cmd/status/set:ok":
                got = (m.get("payload") or {}).get("status")
                return got == status, got
            if ":error" in r:
                return False, json.dumps(m.get("payload"), ensure_ascii=False)[:120]
    except Exception as e:
        return False, str(e)[:100]
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return False, "无响应"


def get_status():
    """读取当前状态（旧接口，/v2/me 已无 status 字段，保留兼容）"""
    import requests
    try:
        r = requests.get("https://api.warframe.market/v2/me",
                         headers=auth.headers(), timeout=15)
        return (r.json().get("data") or {}).get("status")
    except Exception:
        return None


class StatusKeeper:
    """常驻 WebSocket 连接：保持在线状态（游戏中/在线/不可见），断线自动重连。

    on_change(state: dict) 回调：
      {"connected": bool, "status": "ingame"/"online"/..., "error": str}
    """

    def __init__(self, on_change=None):
        self.on_change = on_change
        self._want = "ingame"
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread = None
        self._ws = None
        self._connected = False
        self.state = {"connected": False, "status": None, "error": ""}

    # ---- 对外接口 ----
    def start(self, status=None):
        """启动常驻连接（已启动则只切换状态）"""
        if status:
            self._want = status
        if self._thread and self._thread.is_alive():
            self.set_status(self._want)
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_status(self, status):
        """切换在线状态（会立刻同步到服务器）"""
        if not status:
            return
        self._want = status
        self._send({"route": "@wfm|cmd/status/set", "id": str(int(time.time() * 1000)),
                    "payload": {"status": status}})

    def stop(self):
        """停止（断开后网页会变离线）"""
        self._stop_ev.set()
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass
        self._connected = False
        self._emit(connected=False, status=None, error="已停止")

    def is_connected(self):
        return self._connected

    # ---- 内部 ----
    def _emit(self, **kw):
        st = dict(self.state)
        st.update(kw)
        if st.get("connected"):
            st["error"] = ""
        self.state = st
        if self.on_change:
            try:
                self.on_change(dict(st))
            except Exception:
                pass

    def _send(self, obj):
        with self._lock:
            ws = self._ws
            if not ws or not self._connected:
                return False
            try:
                ws.send(json.dumps(obj, ensure_ascii=False))
                return True
            except Exception:
                return False

    def _sign_in(self, ws, tok):
        ws.send(json.dumps({"route": "@wfm|cmd/auth/signIn", "id": "signin",
                            "payload": {"token": tok or ""}}))
        deadline = time.time() + 10
        while time.time() < deadline and not self._stop_ev.is_set():
            try:
                m = json.loads(ws.recv())
            except Exception:
                continue
            r = m.get("route", "")
            if r == "@wfm|cmd/auth/signIn:ok":
                return True
            if ":error" in r:
                return False
        return False

    def _run(self):
        backoff = 3
        auth_fails = 0
        while not self._stop_ev.is_set():
            ws = None
            try:
                self._emit(connected=False, status=None, error="连接中…")
                tok = auth.ensure_jwt()
                if not tok:
                    auth_fails += 1
                    self._emit(connected=False, status=None, error="未登录")
                    time.sleep(min(60, 8 * auth_fails))
                    continue
                ws = websocket.create_connection(WS_URL, subprotocols=["wfm"], timeout=15,
                                                 header=HEADERS)
                self._ws = ws
                if not self._sign_in(ws, tok):
                    auth_fails += 1
                    err = ("认证失败（令牌可能过期）" if auth_fails < 3
                           else "认证失败（令牌可能过期，请点登录 / 刷新令牌）")
                    self._emit(connected=False, status=None, error=err)
                    try:
                        ws.close()
                    except Exception:
                        pass
                    self._ws = None
                    time.sleep(min(60, 8 * auth_fails))      # 连续失败逐步拉长间隔，避免反复撞认证
                    continue
                auth_fails = 0
                # 发送当前想要的状态
                with self._lock:
                    ws.send(json.dumps({
                        "route": "@wfm|cmd/status/set", "id": str(int(time.time() * 1000)),
                        "payload": {"status": self._want}}, ensure_ascii=False))
                self._connected = True
                self._emit(connected=True, status=self._want, error="")
                backoff = 3
                ws.settimeout(2)
                while not self._stop_ev.is_set():
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    except Exception:
                        break
                    if not raw:
                        continue
                    try:
                        m = json.loads(raw)
                    except Exception:
                        continue
                    r = m.get("route", "")
                    if r in ("@wfm|cmd/status/set:ok", "@wfm|event/status/set"):
                        st = (m.get("payload") or {}).get("status")
                        if st:
                            self._want = st if st != "offline" else self._want
                            self._emit(connected=True, status=st, error="")
            except Exception as e:
                self._emit(connected=False, status=None, error=str(e)[:60])
            finally:
                self._connected = False
                self._ws = None
                try:
                    if ws:
                        ws.close()
                except Exception:
                    pass
            if self._stop_ev.is_set():
                break
            # 断开：网页立刻变离线，尽快重连
            self._emit(connected=False, status=None, error="连接断开，重连中…")
            for _ in range(backoff):
                if self._stop_ev.is_set():
                    break
                time.sleep(1)
            backoff = min(backoff * 2, 15)
