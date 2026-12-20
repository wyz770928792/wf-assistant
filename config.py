# -*- coding: utf-8 -*-
"""配置与日志：设置持久化 + 错误日志"""
import os, json, logging
import logging.handlers

CONFIG_DIR = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
LOG_FILE = os.path.join(CONFIG_DIR, "app.log")

VERSION = "1.3.6"
AUTHOR = "wyz770928792"
# 发布到 GitHub 后填仓库名，例如 "yourname/wf-assistant"；留空则不检查更新
REPO = "wyz770928792/wf-assistant"

DEFAULT_SETTINGS = {
    "interval_minutes": 5,   # 自动跟价间隔（分钟）
    "price_offset": 1,       # 建议价 = 最低价 - offset
    "language": "zh",        # 显示语言：zh / en
    "minimize_to_tray": True,   # 关窗口时最小化到托盘（保持在线 + 跟价）
    "autostart": False,         # 开机自启（托盘）
    "watch_notify": True,       # 订单成交 / 未读通知提醒
    "notify_sound": True,       # 提醒音
    "watch_interval": 120,      # 提醒轮询间隔（秒）
    "auto_follow_buy": False,   # 求购单也自动跟价（最高收价 +1）
    "auto_status_game": True,   # 游戏进程联动在线状态
    "auto_update": True,        # 自动检查更新（有新版弹窗可一键自动更新）
    "skip_update_version": "",  # 用户选了「跳过这个版本」
}


def ensure_dir():
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
    except Exception:
        pass


def load_settings():
    ensure_dir()
    s = dict(DEFAULT_SETTINGS)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                s.update(json.load(f))
        except Exception:
            pass
    return s


def save_settings(s):
    ensure_dir()
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def setup_logging():
    ensure_dir()
    logger = logging.getLogger("wfassistant")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    try:
        h = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(h)
    except Exception:
        pass
    return logger


log = setup_logging()
