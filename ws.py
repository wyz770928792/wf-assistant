# -*- coding: utf-8 -*-
"""warframe.market WebSocket：设置在线状态（在线/游戏中/不可见）"""
import json
import time
import websocket
import auth

WS_URL = "wss://ws.warframe.market/socket"
HEADERS = {
    "Origin": "https://warframe.market",
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"),
}


def set_status(status, duration=None):
    """status: online / ingame / invisible。返回 (成功?, 实际状态或错误)"""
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
    """读取当前状态（HTTP）"""
    import requests
    try:
        r = requests.get("https://api.warframe.market/v2/me",
                         headers=auth.headers(), timeout=15)
        return (r.json().get("data") or {}).get("status")
    except Exception:
        return None
