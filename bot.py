# -*- coding: utf-8 -*-
"""WF-Assistant QQ 群机器人（OneBot 11 协议，适配 NapCat / LLOneBot 等）

用法：
  1) 安装 NapCat（或其他支持 OneBot 11 的 QQ 机器人框架），用 QQ 小号登录
  2) 在 NapCat 里开启「WebSocket 服务器」（默认 ws://127.0.0.1:3001，可设 token）
  3) 配置：首次运行会在 %LOCALAPPDATA%\\WF助手\\bot_config.json 生成模板：
     {
       "ws_url": "ws://127.0.0.1:3001",
       "token": "",
       "allowed_groups": [],
       "allowed_users": []
     }
     allowed_groups / allowed_users 留空 = 不限制；填了则只响应这些群/人
  4) 运行：python bot.py
  自测：python bot.py --test "持久力 Prime 多少钱"

群里用法：@机器人 + 说人话，例如
  @机器人 持久力 Prime 多少钱
  @机器人 刀哥 什么价
  @机器人 地球赏金
  @机器人 Kullervo 遗物
  @机器人 后纪 K14 在哪
  @机器人 世界状态
  @机器人 Baro 卖什么
  @机器人 帮助

⚠️ 第三方 QQ 协议存在风控风险，请务必使用小号，不要刷屏/频繁操作。
"""
import argparse
import json
import os
import re
import sys
import threading
import time

import websocket

import bot_core

TEXT = "text"


def app_dir():
    d = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


LOG_PATH = os.path.join(app_dir(), "bot.log")


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


DEFAULT_CFG = {
    "ws_url": "ws://127.0.0.1:3001",
    "token": "",
    "allowed_groups": [],
    "allowed_users": [],
    "reply_prefix": "",
}


def config_paths():
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(here, "bot_config.json"),
            os.path.join(app_dir(), "bot_config.json")]


def ensure_config():
    for p in config_paths():
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                cfg = dict(DEFAULT_CFG)
                cfg.update(d or {})
                return cfg, p
            except Exception as e:
                log(f"配置读取失败 {p}: {e}")
    p = config_paths()[-1]
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CFG, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return dict(DEFAULT_CFG), p


def extract_text(message):
    if isinstance(message, str):
        return message
    if isinstance(message, list):
        out = []
        for seg in message:
            if isinstance(seg, dict) and seg.get("type") == TEXT:
                out.append(str((seg.get("data") or {}).get("text") or ""))
        return "".join(out)
    return ""


def is_mentioned(message, self_id):
    if isinstance(message, str):
        return f"[CQ:at,qq={self_id}]" in message
    if isinstance(message, list):
        for seg in message:
            if (isinstance(seg, dict) and seg.get("type") == "at"
                    and str((seg.get("data") or {}).get("qq")) == str(self_id)):
                return True
    return False


def _allowed(ids, target):
    if not ids:
        return True
    try:
        return str(target) in [str(x) for x in ids]
    except Exception:
        return False


def build_reply(ev, cfg):
    """OneBot 事件 → (kind, target_id, reply_text) 或 None"""
    if ev.get("post_type") != "message":
        return None
    mtype = ev.get("message_type")
    if mtype not in ("group", "private"):
        return None
    self_id = ev.get("self_id")
    user_id = ev.get("user_id")
    if str(user_id) == str(self_id):
        return None
    msg = ev.get("message")
    raw = ev.get("raw_message") or ""
    text = extract_text(msg)
    if not text and isinstance(msg, str):
        text = msg
    mentioned = is_mentioned(msg, self_id) or f"[CQ:at,qq={self_id}]" in raw
    if mtype == "private":
        mentioned = True          # 私聊不用 @，直接说话即可
    t = (text or "").strip()
    if not mentioned:
        # 也支持「机器人 xxx」或「/xxx」触发
        m = re.match(r"^(机器人|/)\s*(.*)$", t, re.S)
        if m:
            t = m.group(2).strip()
            mentioned = True
    if not mentioned:
        return None
    if mtype == "group":
        gid = ev.get("group_id")
        if not _allowed(cfg.get("allowed_groups"), gid):
            return None
        if not _allowed(cfg.get("allowed_users"), user_id):
            return None
    else:
        if not _allowed(cfg.get("allowed_users"), user_id):
            return None
    if not t:
        return None
    try:
        reply = bot_core.handle(t)
    except Exception as e:
        reply = f"出错了：{str(e)[:80]}"
    prefix = cfg.get("reply_prefix") or ""
    if prefix and reply:
        reply = prefix + reply
    if mtype == "group":
        return ("group", ev.get("group_id"), reply)
    return ("private", user_id, reply)


class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ws = None
        self.send_lock = threading.Lock()
        self.last_reply = {}
        self.running = True

    def send(self, action, params):
        if not self.ws:
            return False
        with self.send_lock:
            try:
                self.ws.send(json.dumps({"action": action, "params": params}, ensure_ascii=False))
                return True
            except Exception as e:
                log(f"发送失败: {e}")
                return False

    def reply(self, kind, target, text):
        # 简单限速：同一目标 2 秒内不重复回
        now = time.time()
        key = f"{kind}:{target}"
        if now - self.last_reply.get(key, 0) < 2.0:
            return
        self.last_reply[key] = now
        if kind == "group":
            self.send("send_group_msg", {"group_id": target, "message": text})
        else:
            self.send("send_private_msg", {"user_id": target, "message": text})

    def handle_event(self, ev):
        try:
            res = build_reply(ev, self.cfg)
        except Exception as e:
            log(f"处理事件异常: {e}")
            return
        if not res:
            return
        kind, target, reply = res
        log(f"回复 {kind}:{target} ← {reply[:40]!r}")
        # 查询可能耗时（查价/赏金/世界状态），放到线程里，不阻塞收消息
        threading.Thread(target=self.reply, args=(kind, target, reply), daemon=True).start()

    def run(self):
        url = self.cfg.get("ws_url") or DEFAULT_CFG["ws_url"]
        token = self.cfg.get("token") or ""
        header = [f"Authorization: Bearer {token}"] if token else None
        while self.running:
            try:
                log(f"连接 {url} …")
                self.ws = websocket.create_connection(url, header=header, timeout=30)
                self.ws.settimeout(30)
                log("已连接，等待消息（群里 @机器人 试试）")
                while self.running:
                    try:
                        raw = self.ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    except Exception as e:
                        log(f"连接中断: {e}")
                        break
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except Exception:
                        continue
                    self.handle_event(ev)
            except KeyboardInterrupt:
                break
            except Exception as e:
                log(f"连接失败: {str(e)[:120]}（5 秒后重试）")
                try:
                    if self.ws:
                        self.ws.close()
                except Exception:
                    pass
                self.ws = None
                time.sleep(5)
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(description="WF-Assistant QQ 群机器人")
    ap.add_argument("--test", help="本地测试一条消息，不连接 QQ")
    args = ap.parse_args()
    if args.test:
        print(bot_core.handle(args.test))
        return
    cfg, path = ensure_config()
    log(f"配置文件: {path}")
    log(f"OneBot WS: {cfg.get('ws_url')} | allowed_groups={cfg.get('allowed_groups')} "
        f"| allowed_users={cfg.get('allowed_users')}")
    Bot(cfg).run()


if __name__ == "__main__":
    main()
