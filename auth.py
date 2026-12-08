# -*- coding: utf-8 -*-
"""认证：JWT 令牌管理 + 标准请求头（遵循 warframe.market 官方规则）"""
import os, json, time, base64
import cdp

CONFIG_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
TOKEN_FILE = os.path.join(CONFIG_DIR, "token.json")

# 官方要求：User-Agent 要能识别项目（写清楚名字+仓库）
APP_UA = "WF-Assistant/1.0 (+https://github.com/your-repo)"


def decode_payload(tok):
    p = tok.split(".")[1]
    p += "=" * (-len(p) % 4)
    return json.loads(base64.urlsafe_b64decode(p))


def save_jwt(tok):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    pl = decode_payload(tok)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"jwt": tok, "exp": pl.get("exp"), "sid": pl.get("sid")}, f)


def load_jwt():
    if not os.path.exists(TOKEN_FILE):
        return None
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("jwt") and (not d.get("exp") or d["exp"] > time.time() + 300):
            return d["jwt"]
    except Exception:
        pass
    return None


def login_from_browser():
    """从浏览器抽 JWT 并保存。返回 (jwt or None, 消息)"""
    tok = cdp.extract_jwt()
    if not tok:
        return None, "没找到登录令牌：请先在浏览器登录 warframe.market（King_WYZ）"
    save_jwt(tok)
    return tok, "登录成功"


def ensure_jwt(auto_extract=False):
    tok = load_jwt()
    if tok:
        return tok
    if auto_extract:
        tok, _ = login_from_browser()
        return tok
    return None


def headers():
    h = {"User-Agent": APP_UA, "Accept": "application/json",
         "Platform": "pc", "Language": "zh-hans"}
    tok = ensure_jwt()
    if tok:
        h["Authorization"] = "Bearer " + tok
    return h


def has_token():
    return load_jwt() is not None


def remaining_days():
    if not os.path.exists(TOKEN_FILE):
        return 0
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return max(0.0, (d.get("exp", 0) - time.time()) / 86400)
    except Exception:
        return 0


if __name__ == "__main__":
    print("有令牌:", has_token(), "| 剩余天数:", round(remaining_days(), 1))
    ok, msg = login_from_browser()
    print(msg, "| 剩余天数:", round(remaining_days(), 1))
