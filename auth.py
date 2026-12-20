# -*- coding: utf-8 -*-
"""认证：JWT 令牌管理 + 标准请求头（遵循 warframe.market 官方规则）"""
import os, json, time, base64, ctypes
import cdp
import config

CONFIG_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
TOKEN_FILE = os.path.join(CONFIG_DIR, "token.json")

# 官方要求：User-Agent 要能识别项目（写清楚名字+仓库）
APP_UA = f"WF-Assistant/{getattr(config, 'VERSION', '1.3')} (+https://github.com/wyz770928792/wf-assistant)"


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


# ==================== 默认浏览器登录 ====================
import shutil
import sqlite3
import tempfile


def _dpapi_decrypt(data):
    """用 Windows DPAPI 解密（当前用户）"""
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                               ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI 解密失败")
    out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return out


def _cookie_decrypt(enc, master_key):
    """Chromium cookie：v10 = 'v10' + 12字节nonce + 密文+tag。
    新版 Chrome 明文前面有 32 字节域名哈希，需要剥掉。"""
    if not enc:
        return ""
    if enc[:3] != b"v10":
        return ""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce, ct = enc[3:15], enc[15:]
    raw = AESGCM(master_key).decrypt(nonce, ct, None).decode("utf-8", "ignore")
    # 剥掉域名哈希：JWT 以 eyJ 开头
    idx = raw.find("eyJ")
    if idx >= 0:
        raw = raw[idx:]
    return raw


def _user_data_dirs():
    """返回 [(名称, User Data 目录)]"""
    base = os.environ.get("LOCALAPPDATA", "")
    out = []
    for name, parts in [("Chrome", ("Google", "Chrome", "User Data")),
                        ("Edge", ("Microsoft", "Edge", "User Data")),
                        ("工具浏览器", ("WFMarketTool", "browser-profile"))]:
        d = os.path.join(base, *parts)
        if os.path.isdir(d):
            out.append((name, d))
    return out


def _chromium_jwt(user_data_dir):
    """从一个 Chromium 系浏览器读 warframe.market 的 JWT"""
    ls = os.path.join(user_data_dir, "Local State")
    if not os.path.exists(ls):
        return None
    try:
        with open(ls, encoding="utf-8") as f:
            state = json.load(f)
        key_b64 = (state.get("os_crypt") or {}).get("encrypted_key") or ""
        if not key_b64:
            return None
        master = _dpapi_decrypt(base64.b64decode(key_b64)[5:])
    except Exception:
        return None
    for prof in os.listdir(user_data_dir):
        if prof != "Default" and not prof.startswith("Profile "):
            continue
        db = os.path.join(user_data_dir, prof, "Network", "Cookies")
        if not os.path.exists(db):
            continue
        tmp = os.path.join(tempfile.gettempdir(), "wfa_ck.db")
        try:
            shutil.copy2(db, tmp)          # 浏览器没关会抛 WinError 32
            con = sqlite3.connect(tmp)
            row = con.execute(
                "select encrypted_value from cookies where host_key like '%warframe.market%' "
                "and name='JWT' limit 1").fetchone()
            con.close()
            if not row:
                continue
            val = _cookie_decrypt(row[0], master).strip()
            if val.startswith("eyJ") and val.count(".") >= 2:
                return val
        except Exception:
            continue
    return None


def _firefox_jwt():
    """Firefox 的 cookie 是明文"""
    base = os.path.join(os.environ.get("APPDATA", ""), "Mozilla", "Firefox", "Profiles")
    if not os.path.isdir(base):
        return None
    for prof in os.listdir(base):
        db = os.path.join(base, prof, "cookies.sqlite")
        if not os.path.exists(db):
            continue
        tmp = os.path.join(tempfile.gettempdir(), "wfa_ff.db")
        try:
            shutil.copy2(db, tmp)
            con = sqlite3.connect(tmp)
            row = con.execute(
                "select value from moz_cookies where host like '%warframe.market%' "
                "and name='JWT' limit 1").fetchone()
            con.close()
            if row and row[0] and row[0].startswith("eyJ"):
                return row[0]
        except Exception:
            continue
    return None


def read_browser_jwt():
    """从浏览器 cookie 里读 JWT；读不到返回 None"""
    for _name, d in _user_data_dirs():
        tok = _chromium_jwt(d)
        if tok:
            return tok
    return _firefox_jwt()


def open_default_browser(url="https://warframe.market/zh-hans/"):
    """用系统默认浏览器打开（不是工具专用浏览器）"""
    try:
        os.startfile(url)
        return True
    except Exception:
        return False


def login_from_default_browser(on_status=None, timeout=150):
    """打开默认浏览器 → 用户登录 → 读 cookie 拿 JWT。
    浏览器运行时会锁 cookie 文件 → 需要登录后关闭浏览器窗口。
    返回 (jwt or None, 消息)"""
    def say(msg):
        if on_status:
            try:
                on_status(msg)
            except Exception:
                pass

    # 先试一次：浏览器里本来就登录着的情况
    tok = read_browser_jwt()
    if tok:
        save_jwt(tok)
        return tok, "已从浏览器读取到登录令牌"

    if not open_default_browser():
        return None, "打不开默认浏览器"
    say("请在弹出的浏览器里登录 warframe.market，登录后关闭浏览器窗口，会自动读取令牌…")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1.5)
        tok = read_browser_jwt()
        if tok:
            save_jwt(tok)
            return tok, "登录成功（已自动读取令牌）"
    return None, "超时没读到令牌：请确认已登录，并关闭浏览器窗口后重试"


def login_from_browser():
    """从浏览器抽 JWT 并保存。返回 (jwt or None, 消息)"""
    tok = cdp.extract_jwt()
    if not tok:
        return None, "没找到登录令牌：请先在弹出的浏览器里登录 warframe.market"
    save_jwt(tok)
    return tok, "登录成功"


def login_from_browser_wait(timeout=150, on_status=None):
    """打开工具专用浏览器，等用户登录后自动抽令牌"""
    if not cdp.ensure_browser():
        return None, "浏览器启动失败"
    if on_status:
        try:
            on_status("已打开工具专用浏览器，请在里面登录 warframe.market（登录后自动完成）…")
        except Exception:
            pass
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            tok = cdp.extract_jwt()
        except Exception:
            tok = None
        if tok:
            save_jwt(tok)
            return tok, "登录成功（已自动读取令牌）"
        time.sleep(2)
    return None, "超时：没检测到登录"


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


# ==================== 账号密码登录（官方 v1 auth/signin） ====================
import uuid as _uuid
ACCOUNT_FILE = os.path.join(CONFIG_DIR, "account.json")
API_HOST = "https://api.warframe.market"


def _dpapi_encrypt(data):
    """Windows DPAPI 加密（只有当前 Windows 用户能解密）"""
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data)
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI 加密失败")
    out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return out


def _read_account_file():
    try:
        with open(ACCOUNT_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write_account_file(d):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(ACCOUNT_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_device_id():
    """设备 ID：持久化并复用（官方建议 device_id 唯一且跨会话复用）"""
    d = _read_account_file()
    dev = str(d.get("device_id") or "").strip()
    if not dev:
        dev = str(_uuid.uuid4())
        d["device_id"] = dev
        _write_account_file(d)
    return dev


def save_account(account, password, remember=True):
    """保存账号；remember=True 时用 DPAPI 加密保存密码（仅当前用户可解）"""
    d = _read_account_file()
    d["account"] = (account or "").strip()
    d["remember"] = bool(remember)
    d["device_id"] = d.get("device_id") or str(_uuid.uuid4())
    if remember and password:
        try:
            d["pw"] = base64.b64encode(_dpapi_encrypt(str(password).encode("utf-8"))).decode("ascii")
        except Exception:
            d.pop("pw", None)
    else:
        d.pop("pw", None)
    _write_account_file(d)


def load_account():
    """返回 {'account', 'password', 'remember', 'device_id'}；没保存过返回空字段"""
    d = _read_account_file()
    out = {"account": (d.get("account") or "").strip(), "password": "",
           "remember": bool(d.get("remember")), "device_id": d.get("device_id") or ""}
    if d.get("remember") and d.get("pw"):
        try:
            out["password"] = _dpapi_decrypt(base64.b64decode(d["pw"])).decode("utf-8", "ignore")
        except Exception:
            out["password"] = ""
    return out


def clear_account(keep_name=False):
    """退出登录：清掉保存的密码（keep_name=True 时保留账号名）"""
    d = _read_account_file()
    d.pop("pw", None)
    d["remember"] = False
    if not keep_name:
        d.pop("account", None)
    _write_account_file(d)


def clear_jwt():
    try:
        if os.path.exists(TOKEN_FILE):
            os.remove(TOKEN_FILE)
    except Exception:
        pass


def signin_account(account, password, remember=True, timeout=25):
    """账号密码登录（官方 v1 auth/signin）→ 保存 JWT。返回 (jwt or None, 消息)"""
    import requests
    account = (account or "").strip()
    if not account or not password:
        return None, "请输入账号（邮箱或用户名）和密码"
    dev = get_device_id()
    headers = {"User-Agent": APP_UA, "Accept": "application/json",
               "Platform": "pc", "Language": "zh-hans",
               "Authorization": "JWT", "Content-Type": "application/json"}
    body = {"auth_type": "header", "email": account, "password": password, "device_id": dev}
    try:
        r = requests.post(API_HOST + "/v1/auth/signin", headers=headers, json=body, timeout=timeout)
    except Exception as e:
        return None, f"网络错误（连不上 warframe.market）：{str(e)[:70]}"
    tok = ""
    if r.status_code == 200:
        hv = r.headers.get("Authorization") or r.headers.get("authorization") or ""
        if hv.lower().startswith("jwt "):
            hv = hv[4:]
        tok = hv.strip()
        if not (tok.startswith("eyJ") and tok.count(".") >= 2):
            tok = ""
    if tok:
        try:
            save_jwt(tok)
        except Exception:
            pass
        try:
            save_account(account, password, remember)
        except Exception:
            pass
        return tok, "登录成功"
    # ---- 错误信息 ----
    msg = ""
    try:
        ej = r.json() or {}
        err = ej.get("error")
        text = json.dumps(err, ensure_ascii=False) if err else ""
    except Exception:
        text = ""
    low = text.lower()
    if "email_not_exist" in low:
        msg = "账号不存在：请检查邮箱 / 用户名"
    elif "password" in low or "invalid" in low or "credential" in low:
        msg = "账号或密码不对"
    elif r.status_code == 401:
        msg = "账号或密码不对（或账号被限制登录）"
    elif r.status_code == 429:
        msg = "试太多次被限制了，等几分钟再试"
    if not msg:
        msg = f"登录失败（HTTP {r.status_code}）{('：' + text[:60]) if text else ''}"
    return None, msg


def auto_signin():
    """用本机记住的账号密码自动登录（令牌缺失 / 过期时）"""
    acc = load_account()
    if not acc.get("account") or not acc.get("password"):
        return None, "没有保存的账号密码"
    return signin_account(acc["account"], acc["password"], remember=True)


if __name__ == "__main__":
    print("有令牌:", has_token(), "| 剩余天数:", round(remaining_days(), 1))
    ok, msg = login_from_browser()
    print(msg, "| 剩余天数:", round(remaining_days(), 1))
