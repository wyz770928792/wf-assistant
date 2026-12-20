# -*- coding: utf-8 -*-
"""系统托盘：最小化到托盘 + 气泡通知 + 右键菜单（显示 / 在线状态 / 自动跟价 / 退出）

pystray 在 Windows 上用 ctypes 实现，不需要 pywin32；菜单回调统一丢回 Tk 主线程执行
"""
import os
import sys

import config

try:
    import pystray
    from PIL import Image, ImageDraw
    _HAS = True
except Exception:                                  # pragma: no cover
    _HAS = False
    pystray = None
    Image = None


class Tray:
    def __init__(self, app):
        self.app = app
        self.icon = None
        self.ready = False
        self._alert = False
        self._base_img = None
        self._alert_img = None

    # ---- 图标 ----
    def _load_image(self):
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
        for name in ("app_icon.png", "logo.png", "app_icon.ico"):
            p = os.path.join(base, name)
            if not os.path.exists(p):
                continue
            try:
                im = Image.open(p).convert("RGBA")
                im.thumbnail((64, 64))
                canvas = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
                canvas.paste(im, ((64 - im.width) // 2, (64 - im.height) // 2), im)
                self._base_img = canvas
                self._alert_img = self._make_alert(canvas)
                return canvas
            except Exception:
                continue
        im = Image.new("RGBA", (64, 64), (29, 111, 165, 255))
        try:
            ImageDraw.Draw(im).text((18, 24), "WF", fill=(255, 255, 255, 255))
        except Exception:
            pass
        return im

    @staticmethod
    def _make_alert(base):
        """在图标右上角画红点（有未读/成交/目标价提醒时）"""
        try:
            im = base.copy()
            d = ImageDraw.Draw(im)
            d.ellipse((44, 2, 62, 20), fill=(239, 68, 68, 255), outline=(255, 255, 255, 255))
            return im
        except Exception:
            return base

    # ---- 启动 / 停止 ----
    def start(self):
        if not _HAS:
            config.log.warning("pystray 不可用，托盘功能关闭")
            return False
        try:
            app = self.app
            menu = pystray.Menu(
                pystray.MenuItem("显示主界面", lambda icon, item: app.root.after(0, app._tray_show),
                                 default=True),
                pystray.MenuItem("跟价·监控页（目标价 / 成交）",
                                 lambda icon, item: app.root.after(0, app._tray_show_watch)),
                pystray.MenuItem("在线状态", pystray.Menu(
                    pystray.MenuItem("游戏中", lambda icon, item: app.root.after(0, lambda: app._tray_set_status("游戏中")),
                                     checked=lambda item: app.status_var.get() == "游戏中"),
                    pystray.MenuItem("在线", lambda icon, item: app.root.after(0, lambda: app._tray_set_status("在线")),
                                     checked=lambda item: app.status_var.get() == "在线"),
                    pystray.MenuItem("不可见", lambda icon, item: app.root.after(0, lambda: app._tray_set_status("不可见")),
                                     checked=lambda item: app.status_var.get() == "不可见"),
                )),
                pystray.MenuItem("自动跟价", lambda icon, item: app.root.after(0, app._tray_toggle_auto),
                                 checked=lambda item: bool(getattr(app, "auto_on", False))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda icon, item: app.root.after(0, app._tray_quit)),
            )
            img = self._load_image()
            self.icon = pystray.Icon("WFAssistant", img, "WF-Assistant", menu)
            try:
                self.icon.run_detached()
            except Exception:
                import threading
                threading.Thread(target=self.icon.run, daemon=True).start()
            self.ready = True
            config.log.info("托盘已启动")
            return True
        except Exception as e:
            config.log.error(f"托盘启动失败：{e}")
            self.ready = False
            self.icon = None
            return False

    def stop(self):
        try:
            if self.icon is not None:
                self.icon.stop()
        except Exception:
            pass
        self.ready = False
        self.icon = None

    # ---- 供 app 调用 ----
    def set_title(self, text):
        try:
            if self.icon is not None:
                self.icon.title = (text or "WF-Assistant")[:127]
                self.icon.update_menu()
        except Exception:
            pass

    def set_alert(self, on):
        """切换「有提醒」红点图标"""
        try:
            self._alert = bool(on)
            if self.icon is not None and self.ready:
                img = self._alert_img if (on and self._alert_img is not None) else self._base_img
                if img is not None:
                    self.icon.icon = img
        except Exception:
            pass

    def notify(self, title, msg):
        try:
            if not self.ready or self.icon is None:
                return False
            self.icon.notify(str(msg)[:250], str(title)[:64])
            return True
        except Exception:
            return False
