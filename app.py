# -*- coding: utf-8 -*-
"""Warframe 交易助手 - 图形界面版
功能：查价 / 手动上架 / 自动跟价 / 截图上架
"""
import json, threading, re, time, os, ctypes
import requests
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import ImageTk
import api
import auth
import datasync
import batch
import bounty
import config
import databuild
import relics
import match as matcher
import wiki as wikilib

API = "https://api.warframe.market/v2"
HEADERS = {
    "User-Agent": auth.APP_UA,
    "Accept": "application/json",
    "Platform": "pc",
    "Language": "zh-hans",
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)

# ---- 物品缓存 ----
_ITEMS = {}   # slug -> 显示名
_ITEMS_LOADED = False

def slugify(name):
    return re.sub(r'[^a-z0-9]+', '_', name.strip().lower()).strip('_')

def load_items(force=False):
    global _ITEMS, _ITEMS_LOADED
    if _ITEMS_LOADED and not force:
        return _ITEMS
    try:
        d = SESSION.get(f"{API}/items", timeout=30).json()
        for it in d.get("data", []):
            slug = it.get("slug", "")
            name = it.get("name") or slug.replace("_", " ").title()
            _ITEMS[slug] = name
        _ITEMS_LOADED = True
    except Exception as e:
        print("加载物品列表失败:", e)
    return _ITEMS

def query_price(name_or_slug):
    """查价（委托给 api 模块）"""
    return api.query_price(name_or_slug)

def select_region(img):
    """全屏显示截图，拖拽框选区域，返回原图坐标 (l,t,r,b) 或 None"""
    win = tk.Toplevel()
    win.overrideredirect(True)
    win.attributes('-topmost', True)
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    win.geometry(f"{sw}x{sh}+0+0")
    canvas = tk.Canvas(win, cursor='cross', highlightthickness=0, bg='black')
    canvas.pack(fill='both', expand=True)
    scale = min(sw / img.width, sh / img.height)
    disp_w, disp_h = int(img.width * scale), int(img.height * scale)
    disp = img.resize((disp_w, disp_h))
    photo = ImageTk.PhotoImage(disp)
    ox, oy = (sw - disp_w) // 2, (sh - disp_h) // 2
    canvas.create_image(ox, oy, anchor='nw', image=photo)
    canvas.photo = photo
    # 顶部操作横幅（避免用户以为界面卡住/直接跳过框选）
    canvas.create_rectangle(0, 0, sw, 52, fill="#111827", outline="")
    canvas.create_text(sw // 2, 26,
                       text="按住鼠标左键拖动，框选要识别的物品区域    ·    ESC 取消    ·    双击=全屏识别",
                       fill="#ffffff", font=("Microsoft YaHei UI", 12, "bold"))
    hint = canvas.create_text(sw // 2, sh - 30, text="",
                              fill="#fca5a5", font=("Microsoft YaHei UI", 11, "bold"))
    state = {'x1': None, 'y1': None, 'rect': None, 'result': None}

    def press(e):
        state['x1'], state['y1'] = e.x, e.y

    def drag(e):
        if state['x1'] is None:
            return
        if state['rect']:
            canvas.delete(state['rect'])
        state['rect'] = canvas.create_rectangle(state['x1'], state['y1'], e.x, e.y,
                                                outline='#ff3333', width=3)

    def release(e):
        if state['x1'] is None:
            return
        x1, y1 = state['x1'], state['y1']
        l = int((min(x1, e.x) - ox) / scale)
        t = int((min(y1, e.y) - oy) / scale)
        r = int((max(x1, e.x) - ox) / scale)
        b = int((max(y1, e.y) - oy) / scale)
        if (r - l) < 30 or (b - t) < 20:
            canvas.itemconfigure(hint, text="框选区域太小了，请按住左键拖动（不是单击）")
            state['x1'] = None
            return
        state['result'] = (max(0, l), max(0, t), min(img.width, r), min(img.height, b))
        win.destroy()

    def dbl(e):
        state['result'] = (0, 0, img.width, img.height)
        win.destroy()
    canvas.bind('<ButtonPress-1>', press)
    canvas.bind('<B1-Motion>', drag)
    canvas.bind('<ButtonRelease-1>', release)
    canvas.bind('<Double-Button-1>', dbl)
    win.bind('<Escape>', lambda e: win.destroy())
    win.focus_force()
    win.wait_window()
    return state['result']

def resource_path(name):
    """兼容源码运行与 PyInstaller 打包后的资源路径"""
    import sys
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class App:
    def __init__(self, root):
        self.root = root
        root.title(f"WF-Assistant v{config.VERSION} · Warframe 市场交易助手")
        self.settings = config.load_settings()
        # ---- 分辨率/DPI 适配：窗口按系统缩放比放大，适配 1080p / 2K / 4K ----
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        scale = max(1.0, dpi / 96.0)
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        base_w, base_h = 740, 760
        win_w = min(int(base_w * scale), int(sw * 0.95))
        win_h = min(int(base_h * scale), int(sh * 0.90))
        _geom = str(self.settings.get("geometry") or "").strip()
        if _geom and len(_geom) > 5 and _geom[0].isdigit() and "x" in _geom:
            try:
                _w = int(_geom.split("x")[0])
                if _w <= sw:            # 保存的尺寸不合理就忽略
                    root.geometry(_geom)
                else:
                    root.geometry(f"{win_w}x{win_h}")
            except Exception:
                root.geometry(f"{win_w}x{win_h}")
        else:
            root.geometry(f"{win_w}x{win_h}")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.minsize(700, 560)
        root.resizable(True, True)
        root.configure(bg="#f5f6f8")
        api.set_lang(self.settings.get("language", "zh"))
        config.log.info("应用启动")

        # 窗口图标
        try:
            root.iconbitmap(resource_path("app_icon.ico"))
        except Exception:
            pass

        self._setup_style()

        # 顶部头图（Warframe 风格深色渐变 + 菱形纹样 + 金色底线）
        HEADER_BG = "#111d30"
        header = tk.Frame(root, bg=HEADER_BG, height=126)
        header.pack(fill="x")
        header.pack_propagate(False)
        try:
            from PIL import Image as _Img
            _bg = _Img.open(resource_path("header_bg.png"))
            self._header_bg = ImageTk.PhotoImage(_bg)
            _bglbl = tk.Label(header, image=self._header_bg, bd=0, bg=HEADER_BG)
            _bglbl.place(x=0, y=0)
        except Exception:
            pass
        try:
            from PIL import Image as _Img2
            ico = _Img2.open(resource_path("logo.png")).resize((72, 72), _Img2.LANCZOS)
            self._header_icon = ImageTk.PhotoImage(ico)
            tk.Label(header, image=self._header_icon, bg=HEADER_BG, bd=0).pack(
                side="left", padx=(18, 12), pady=14)
        except Exception:
            pass
        tbox = tk.Frame(header, bg=HEADER_BG)
        tbox.pack(side="left", pady=16)
        tk.Label(tbox, text="WF-ASSISTANT", bg=HEADER_BG, fg="#f0c96b",
                 font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        tk.Label(tbox, text="WARFRAME 市场交易助手  ·  非官方", bg=HEADER_BG, fg="#8fa3bd",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(1, 0))
        tk.Frame(tbox, bg="#2a6b8a", height=2, width=210).pack(anchor="w", pady=(5, 4))
        link_row = tk.Frame(tbox, bg=HEADER_BG)
        link_row.pack(anchor="w")
        # 登录区（右侧）
        login_box = tk.Frame(header, bg=HEADER_BG)
        login_box.pack(side="right", padx=16, pady=12)
        self.login_state = tk.StringVar()
        tk.Label(login_box, textvariable=self.login_state, bg=HEADER_BG, fg="#c9d6e6",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="e")
        # 语言选择 + 状态
        lang_row = tk.Frame(login_box, bg=HEADER_BG)
        lang_row.pack(anchor="e", pady=(4, 2))
        tk.Label(lang_row, text="语言", bg=HEADER_BG, fg="#8fa3bd",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        self.lang_var = tk.StringVar(
            value="English" if str(self.settings.get("language", "zh")).startswith("en") else "中文")
        lang_cb = ttk.Combobox(lang_row, textvariable=self.lang_var, state="readonly",
                               width=7, values=["中文", "English"], takefocus=0)
        lang_cb.pack(side="left")
        lang_cb.bind("<<ComboboxSelected>>", lambda e: (self._on_lang_change(), self._combo_done(e)))
        tk.Label(lang_row, text=" 状态", bg=HEADER_BG, fg="#8fa3bd",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        self.status_var = tk.StringVar(value="游戏中")
        status_cb = ttk.Combobox(lang_row, textvariable=self.status_var, state="readonly",
                                 width=7, values=["游戏中", "在线", "不可见"], takefocus=0)
        status_cb.pack(side="left")
        status_cb.bind("<<ComboboxSelected>>", lambda e: (self._set_wm_status(), self._combo_done(e)))
        btn_row = tk.Frame(login_box, bg=HEADER_BG)
        btn_row.pack(anchor="e", pady=(2, 0))
        tk.Button(btn_row, text="?", command=self.show_help, width=3,
                  bg="#374151", fg="#e5e7eb", bd=0, padx=6, pady=2,
                  font=("Microsoft YaHei UI", 10), cursor="hand2",
                  activebackground="#4b5563").pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="登录 / 刷新令牌", command=self.do_login,
                   style="Accent.TButton", width=18).pack(side="left")
        # 赞助 / 分享（左侧标题下方）
        tk.Button(link_row, text="♥ 赞助", bd=0, bg=HEADER_BG, fg="#f0c96b",
                  font=("Microsoft YaHei UI", 8), activebackground=HEADER_BG,
                  cursor="hand2", command=self.show_sponsor).pack(side="left", padx=(0, 12))
        tk.Button(link_row, text="↗ 分享", bd=0, bg=HEADER_BG, fg="#6fc7e6",
                  font=("Microsoft YaHei UI", 8), activebackground=HEADER_BG,
                  cursor="hand2", command=self.show_share).pack(side="left")
        self._refresh_login_state()

        # 底部状态栏（先占底，避免被内容挤掉）
        status_bar = tk.Frame(root, bg="#0e1828")
        status_bar.pack(fill="x", side="bottom")
        self.status = tk.StringVar(value="就绪")
        tk.Label(status_bar, textvariable=self.status, anchor="w", bg="#0e1828", fg="#9fb4cc",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=12, pady=5)
        tk.Label(status_bar, text=f"v{config.VERSION} · 非官方工具", bg="#0e1828", fg="#5f7590",
                 font=("Microsoft YaHei UI", 9)).pack(side="right", padx=12, pady=5)

        # 导航栏（两排，深色游戏风）
        self.nav_bar = tk.Frame(root, bg="#152238", highlightbackground="#243654",
                                highlightthickness=1)
        self.nav_bar.pack(fill="x", padx=14, pady=(10, 0))
        self.nav_row1 = tk.Frame(self.nav_bar, bg="#152238")
        self.nav_row1.pack(fill="x")
        self.nav_row2 = tk.Frame(self.nav_bar, bg="#152238")
        self.nav_row2.pack(fill="x")
        self.content = tk.Frame(root, bg="#f5f6f8")
        self.content.pack(fill="both", expand=True, padx=14, pady=(8, 8))
        self.nav_buttons, self.tab_frames = [], []
        tabs = [
            ("查价", self.build_price_tab, 1),
            ("手动上架", self.build_list_tab, 1),
            ("截图批量上架", self.build_shot_tab, 1),
            ("对照表", self.build_check_tab, 1),
            ("自动跟价", self.build_auto_tab, 1),
            ("我的订单", self.build_orders_tab, 1),
            ("紫卡搜索", self.build_riven_tab, 2),
            ("玄骸搜索", self.build_lich_tab, 2),
            ("紫卡分析", self.build_riven_analysis_tab, 2),
            ("世界状态", self.build_world_tab, 2),
            ("赏金", self.build_bounty_tab, 2),
            ("商人", self.build_vendor_tab, 2),
            ("百科", self.build_wiki_tab, 2),
        ]
        for i, (name, builder, row) in enumerate(tabs):
            frame = builder(self.content)
            self.tab_frames.append(frame)
            parent = self.nav_row1 if row == 1 else self.nav_row2
            btn = tk.Button(parent, text=name, bd=0, bg="#152238", fg="#b9c8dc",
                            font=("Microsoft YaHei UI", 10), padx=14, pady=7,
                            activebackground="#1e304f", activeforeground="#f0c96b",
                            cursor="hand2", relief="flat")
            btn.pack(side="left", fill="x", expand=True)
            btn.bind("<Button-1>", lambda e, idx=i: self.switch_tab(idx))
            self.nav_buttons.append(btn)
        _last = self.settings.get("last_tab", 0)
        try:
            _last = int(_last)
        except Exception:
            _last = 0
        if not (0 <= _last < len(self.tab_frames)):
            _last = 0
        self.switch_tab(_last)
        self.root.bind("<Control-f>", self._focus_search)
        self.root.bind("<F5>", self._refresh_current)

        # 后台任务
        threading.Thread(target=load_items, daemon=True).start()
        threading.Thread(target=self._check_update, daemon=True).start()
        self.root.after(3000, lambda: threading.Thread(target=self._auto_update_check,
                                                       daemon=True).start())

    def _recent_add(self, key, term):
        term = (term or "").strip()
        if not term:
            return
        lst = [x for x in (self.settings.get(key) or []) if x != term]
        lst.insert(0, term)
        self.settings[key] = lst[:8]
        config.save_settings(self.settings)

    def _recent_show(self, frame, key, on_click):
        for w in frame.winfo_children():
            w.destroy()
        lst = self.settings.get(key) or []
        if not lst:
            return
        tk.Label(frame, text="最近：", bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        for term in lst[:6]:
            b = tk.Button(frame, text=term, bd=0, bg="#eef2f7", fg="#374151",
                          font=("Microsoft YaHei UI", 8), padx=6, pady=1,
                          cursor="hand2", activebackground="#cfe2ee",
                          command=lambda x=term: on_click(x))
            b.pack(side="left", padx=2)

    def _refresh_current(self, e=None):
        """F5：刷新当前页面数据"""
        idx = getattr(self, "current_tab", 0)
        try:
            name = self.nav_buttons[idx].cget("text")
        except Exception:
            name = ""
        if name == "赏金":
            self.do_bounty_refresh()
        elif name == "世界状态":
            self.do_world_refresh()
        elif name == "商人":
            self.do_vendor_refresh()
        elif name == "我的订单":
            self.do_refresh_orders()
        elif name == "查价":
            if self.price_entry.get().strip():
                self.do_price()
        elif name == "百科":
            if self.wiki_entry.get().strip():
                self.do_wiki_search()
        else:
            self.status.set(f"{name} 无需刷新（数据实时查询）")
        return "break"

    def _focus_search(self, e=None):
        """Ctrl+F：聚焦当前页搜索框"""
        idx = getattr(self, "current_tab", 0)
        try:
            name = self.nav_buttons[idx].cget("text")
        except Exception:
            name = ""
        if name == "查价":
            self.price_entry.focus_set()
        elif name == "百科":
            self.wiki_entry.focus_set()
        elif name == "手动上架":
            self.list_item.focus_set()
        elif name == "紫卡搜索":
            self.riven_entry.focus_set()
        elif name == "玄骸搜索":
            self.lich_entry.focus_set()
        return "break"

    def switch_tab(self, idx):
        self.current_tab = idx
        try:
            self.settings["last_tab"] = idx
            config.save_settings(self.settings)
        except Exception:
            pass
        for i, fr in enumerate(self.tab_frames):
            if i == idx:
                fr.pack(fill="both", expand=True)
            else:
                fr.pack_forget()
        for i, btn in enumerate(self.nav_buttons):
            if i == idx:
                btn.config(bg="#22405f", fg="#f0c96b",
                           font=("Microsoft YaHei UI", 10, "bold"))
            else:
                btn.config(bg="#152238", fg="#b9c8dc",
                           font=("Microsoft YaHei UI", 10))

    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", font=("Microsoft YaHei UI", 9))
        style.configure("TFrame", background="#f5f6f8")
        style.configure("TLabel", background="#f5f6f8", foreground="#1f2937")
        style.configure("TCheckbutton", background="#f5f6f8")
        style.configure("TButton", padding=(10, 5))
        style.configure("Accent.TButton", background="#1d6fa5", foreground="#ffffff",
                        borderwidth=0, padding=(12, 6))
        style.map("Accent.TButton", background=[("active", "#2585c4")],
                  foreground=[("active", "#ffffff")])
        style.configure("TNotebook", background="#f5f6f8", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 8), font=("Microsoft YaHei UI", 9))
        style.map("TNotebook.Tab",
                  background=[("selected", "#ffffff")],
                  foreground=[("selected", "#1d6fa5")],
                  expand=[("selected", (0, 0, 0, 0))])
        style.configure("TEntry", padding=4)
        style.configure("TCombobox", padding=4)

    def _check_update(self):
        try:
            import update
            v = update.check_latest()
            if v:
                self.root.after(0, lambda: self.status.set(
                    f"发现新版本 v{v}，请到 GitHub Releases 下载更新"))
                config.log.info(f"发现新版本 {v}")
        except Exception:
            pass

    def _load_sponsors(self):
        """读取赞助榜（docs/sponsors.json）"""
        import json as _j
        try:
            with open(resource_path("docs/sponsors.json"), "r", encoding="utf-8-sig") as fp:
                d = _j.load(fp)
            return d.get("sponsors") or []
        except Exception:
            return []

    def show_sponsor(self):
        import webbrowser
        from PIL import Image as _I
        win = tk.Toplevel(self.root)
        win.title("赞助 WF-Assistant")
        win.geometry("640x610")
        win.configure(bg="#f5f6f8")
        win.attributes("-topmost", True)
        tk.Label(win, text="♥ 赞助 WF-Assistant", bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 15, "bold")).pack(pady=(14, 2))
        tk.Label(win, text="完全免费开源 · 赞助纯属自愿，不影响任何功能",
                 bg="#f5f6f8", fg="#6b7280", font=("Microsoft YaHei UI", 9)).pack()
        # 徽章
        row = tk.Frame(win, bg="#f5f6f8")
        row.pack(pady=8)
        self._sponsor_imgs = []
        for name, label in [("bronze", "铜牌"), ("silver", "银徽章"),
                            ("gold", "金徽章"), ("diamond", "钻石徽章")]:
            try:
                im = _I.open(resource_path("docs/badge_%s.png" % name)).resize((64, 64), _I.LANCZOS)
                ph = ImageTk.PhotoImage(im)
                self._sponsor_imgs.append(ph)
                col = tk.Frame(row, bg="#f5f6f8")
                col.pack(side="left", padx=7)
                tk.Label(col, image=ph, bg="#f5f6f8").pack()
                tk.Label(col, text=label, bg="#f5f6f8", fg="#374151",
                         font=("Microsoft YaHei UI", 9)).pack()
            except Exception:
                pass
        # 收款码
        qr_row = tk.Frame(win, bg="#f5f6f8")
        qr_row.pack(pady=6)
        self._qr_imgs = []
        for path, label, color in [("docs/qr_wechat.png", "微信支付", "#16a34a"),
                                   ("docs/qr_alipay.png", "支付宝", "#1d6fa5")]:
            try:
                im = _I.open(resource_path(path)).resize((210, 210), _I.LANCZOS)
                ph = ImageTk.PhotoImage(im)
                self._qr_imgs.append(ph)
                col = tk.Frame(qr_row, bg="#f5f6f8")
                col.pack(side="left", padx=10)
                tk.Label(col, image=ph, bg="#ffffff", bd=1, relief="solid").pack()
                tk.Label(col, text=label, bg="#f5f6f8", fg=color,
                         font=("Microsoft YaHei UI", 10, "bold")).pack(pady=(3, 0))
            except Exception:
                pass
        # 赞助榜（滚动播放）
        board = tk.Frame(win, bg="#ffffff", highlightthickness=1, highlightbackground="#e5e7eb")
        board.pack(fill="x", padx=46, pady=(10, 0))
        tk.Label(board, text="🏆  赞助榜", bg="#ffffff", fg="#1f2937",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        TIER_LABEL = {"bronze": "铜牌", "silver": "银徽章", "gold": "金徽章", "diamond": "钻石徽章"}
        sponsors = self._load_sponsors()
        self.board_text = tk.Text(board, height=4, bd=0, highlightthickness=0,
                                  bg="#ffffff", fg="#374151", wrap="none",
                                  font=("Microsoft YaHei UI", 9), cursor="arrow")
        self.board_text.pack(fill="x", padx=14, pady=(0, 8))
        self.board_text.tag_configure("name", foreground="#1f2937")
        self.board_text.tag_configure("tier", foreground="#f59e0b",
                                      font=("Microsoft YaHei UI", 8, "bold"))
        self.board_text.tag_configure("date", foreground="#d1d5db",
                                      font=("Microsoft YaHei UI", 8))
        if sponsors:
            for s in sponsors:
                self.board_text.insert("end", s.get("name", "匿名"), "name")
                tl = TIER_LABEL.get(s.get("tier"), "")
                if tl:
                    self.board_text.insert("end", "   " + tl, "tier")
                if s.get("date"):
                    self.board_text.insert("end", "    " + s["date"], "date")
                self.board_text.insert("end", "\n")
        else:
            self.board_text.insert("end", "暂无人赞助 —— 你会是第一个吗？")
        self.board_text.config(state="disabled")
        # 名单多于可视行数时自动滚动
        lines = len(sponsors) if sponsors else 1
        if lines > 4:
            self._board_scroll_on = True
            self._board_scroll()
        # 按钮
        btns = tk.Frame(win, bg="#f5f6f8")
        btns.pack(pady=10)
        ttk.Button(btns, text="打开赞助页面", style="Accent.TButton",
                   command=lambda: webbrowser.open(
                       "file:///" + resource_path("docs/sponsor.html").replace("\\", "/"))
                   ).pack(side="left", padx=6)
        ttk.Button(btns, text="关闭", command=lambda: (setattr(self, "_board_scroll_on", False),
                                                       win.destroy())).pack(side="left", padx=6)

    def _board_scroll(self):
        """赞助榜自动滚动（循环）"""
        try:
            if not getattr(self, "_board_scroll_on", False):
                return
            if not self.board_text.winfo_exists():
                return
            first, last = self.board_text.yview()
            if first >= 0.999 or last >= 0.999:
                self.board_text.yview_moveto(0)
            else:
                self.board_text.yview_scroll(1, "units")
            self.root.after(1800, self._board_scroll)
        except Exception:
            pass

    def show_share(self):
        """分享 / 加群"""
        win = tk.Toplevel(self.root)
        win.title("分享 WF-Assistant")
        win.geometry("430x520")
        win.configure(bg="#f5f6f8")
        win.attributes("-topmost", True)
        tk.Label(win, text="分享给朋友 / 加入交流群", bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(pady=(16, 4))
        tk.Label(win, text="工具完全免费，欢迎推荐给一起玩 Warframe 的朋友",
                 bg="#f5f6f8", fg="#6b7280", font=("Microsoft YaHei UI", 9)).pack()
        try:
            from PIL import Image as _I
            im = _I.open(resource_path("docs/qr_qq.png")).resize((230, 230), _I.LANCZOS)
            ph = ImageTk.PhotoImage(im)
            self._share_img = ph
            tk.Label(win, image=ph, bg="#ffffff", bd=1, relief="solid").pack(pady=12)
        except Exception:
            pass
        tk.Label(win, text="Warframe地球总部 · 群号 787161011", bg="#f5f6f8",
                 fg="#1f2937", font=("Microsoft YaHei UI", 11, "bold")).pack()
        tk.Label(win, text="扫码加群，新版发布 / 问题反馈 / 组队交易",
                 bg="#f5f6f8", fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(pady=(3, 4))
        tk.Label(win, text="官方唯一发布渠道：GitHub Releases", bg="#f5f6f8",
                 fg="#dc2626", font=("Microsoft YaHei UI", 8)).pack(pady=(0, 2))
        tk.Label(win, text=f"© 2026 {getattr(config, 'AUTHOR', '')} · github.com/{getattr(config, 'REPO', '')}",
                 bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(pady=(0, 8))
        tk.Button(win, text="复制群号", bd=0, bg="#1d6fa5", fg="#ffffff",
                  font=("Microsoft YaHei UI", 10), padx=18, pady=6, cursor="hand2",
                  command=lambda: self._copy("787161011")).pack()
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=10)

    def _combo_done(self, e):
        """下拉选完后清掉选中高亮、移开焦点，避免文字看起来被遮住"""
        try:
            e.widget.selection_clear()
        except Exception:
            pass
        try:
            self.root.focus_set()
        except Exception:
            pass

    def _set_wm_status(self):
        m = {"游戏中": "ingame", "在线": "online", "不可见": "invisible"}
        s = m.get(self.status_var.get(), "ingame")
        self.status.set(f"正在设置状态：{self.status_var.get()} ...")
        def work():
            import ws
            ok, msg = ws.set_status(s)
            self.status.set(f"状态已设为「{self.status_var.get()}」" if ok else f"设置状态失败：{msg}")
            config.log.info(f"设置状态 {s}: {ok} {msg}")
        threading.Thread(target=work, daemon=True).start()

    def _refresh_login_state(self):
        try:
            if auth.has_token():
                self.login_state.set(f"已登录（令牌剩余 {auth.remaining_days():.0f} 天）")
            else:
                self.login_state.set("未登录 —— 请点左侧按钮登录")
        except Exception:
            self.login_state.set("未登录")

    def _on_lang_change(self):
        lang = "en" if self.lang_var.get() == "English" else "zh"
        self.settings["language"] = lang
        config.save_settings(self.settings)
        api.set_lang(lang)
        self.status.set(f"语言已切换为 {self.lang_var.get()}（重新搜索后生效）")

    def show_help(self):
        """快捷键与使用提示"""
        win = tk.Toplevel(self.root)
        win.title("使用提示")
        win.geometry("500x440")
        win.configure(bg="#f5f6f8")
        win.transient(self.root)
        win.attributes("-topmost", True)
        lines = [
            ("快捷键", ""),
            ("Ctrl+F", "聚焦当前页面的搜索框"),
            ("F5", "刷新当前页面（赏金/世界状态/商人/订单/查价/百科）"),
            ("Enter", "确认搜索 / 选中联想候选"),
            ("↑ ↓", "在联想候选中上下选择"),
            ("Esc", "关闭联想 / 清空搜索框"),
            ("", ""),
            ("使用提示", ""),
            ("查价", "输入物品名 → 回车；结果栏点「等级」按钮看各等级价格"),
            ("📖", "查价页搜索框右边的小按钮：直接查该物品的百科"),
            ("百科", "查属性/掉落/制作材料，底部可一键跳查价或打开 Wiki"),
            ("赏金", "点顶部世界按钮切换；轮换时间实时更新"),
            ("商人", "点「更新数据」同步最新官方中文名（需能访问 GitHub）"),
            ("最近", "搜索框下会显示最近查过的词，点一下直接再查"),
            ("对照表", "粘贴物品清单 → 截图 → 自动标出已入库/未入库"),
            ("遗物查询", "在百科页：输入部件名查遗物，输入遗物名查掉落地点和兑换途径"),
            ("俗称", "支持玩家外号：刀哥/诺娃/咖喱/摸尸/蛆甲…"),
        ]
        tk.Label(win, text="使用提示与快捷键", bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 12, "bold")).pack(pady=(10, 6))
        body = tk.Frame(win, bg="#f5f6f8")
        body.pack(fill="both", expand=True, padx=16)
        for k, v in lines:
            if not k and not v:
                tk.Frame(body, height=6, bg="#f5f6f8").pack()
                continue
            row = tk.Frame(body, bg="#f5f6f8")
            row.pack(fill="x", pady=1)
            if v:
                tk.Label(row, text=k, bg="#f5f6f8", fg="#1d6fa5", width=8, anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
                tk.Label(row, text=v, bg="#f5f6f8", fg="#374151", anchor="w",
                         justify="left", wraplength=370,
                         font=("Microsoft YaHei UI", 9)).pack(side="left")
            else:
                tk.Label(row, text=k, bg="#f5f6f8", fg="#6b7280",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
        ttk.Button(win, text="知道了", command=win.destroy).pack(pady=10)

    def _on_close(self):
        try:
            self.settings["geometry"] = self.root.geometry()
            config.save_settings(self.settings)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def do_login(self):
        self.login_state.set("正在用默认浏览器登录...")
        config.log.info("开始登录流程（默认浏览器）")

        def status(msg):
            self.root.after(0, lambda: (self.login_state.set(msg), self.status.set(msg)))

        def work():
            tok, msg = None, ""
            try:
                tok, msg = auth.login_from_default_browser(on_status=status)
            except Exception as e:
                msg = f"默认浏览器登录失败：{e}"
            if not tok:
                status("没读到令牌，改用工具专用浏览器登录…")
                try:
                    tok, msg = auth.login_from_browser_wait(on_status=status)
                except Exception as e:
                    tok, msg = None, f"登录失败：{e}"
            if tok:
                config.log.info("登录成功")
            else:
                config.log.warning(f"登录失败：{msg}")
            self.root.after(0, lambda: (self._refresh_login_state(),
                                        self.status.set(msg)))
        threading.Thread(target=work, daemon=True).start()

    def build_price_tab(self, parent):
        f = ttk.Frame(parent)
        # 一行：物品名 + 输入框（占满）+ 查价按钮
        top = ttk.Frame(f)
        top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="物品名：").pack(side="left", padx=(0, 6))
        self.price_entry = ttk.Entry(top, width=40)
        self.price_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.price_entry.bind("<Return>", lambda e: self.do_price())
        self.price_entry.bind("<KeyRelease>", self._on_price_typing)
        self.price_entry.bind("<Down>", lambda e: self._focus_suggest())
        self.price_btn = ttk.Button(top, text="查价", command=self.do_price,
                                    style="Accent.TButton", width=10)
        self.price_btn.pack(side="left")
        ttk.Button(top, text="📖", width=3, command=self._price_to_wiki).pack(side="left", padx=(4, 0))
        tk.Label(f, text="中英文 / 昵称 / 简写都行，边打边出候选（↑↓ 选择，回车确认）",
                 bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10)
        self.price_recent_frame = ttk.Frame(f)
        self.price_recent_frame.pack(fill="x", padx=10)
        self._recent_show(self.price_recent_frame, "recent_price", self._price_from_recent)
        self.price_entry.bind("<Escape>", lambda e: (self.price_entry.delete(0, "end"),
                                                     self._focus_search()))
        # 实时候选列表（默认隐藏）
        self.suggest_frame = ttk.Frame(f)
        self.suggest_list = tk.Listbox(self.suggest_frame, height=6, font=("Microsoft YaHei UI", 9),
                                       activestyle="none", exportselection=False)
        self.suggest_list.pack(fill="x", padx=10)
        self.suggest_list.bind("<<ListboxSelect>>", self._on_suggest_pick)
        self.suggest_list.bind("<Return>", self._on_suggest_pick)
        self.suggest_list.bind("<Escape>", lambda e: self.suggest_frame.pack_forget())
        self._cands = []
        self.price_result_label = tk.Label(f, text="查询结果", bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9, "bold"))
        self.price_result_label.pack(anchor="w", padx=10, pady=(3, 0))
        # 三列紧凑布局（比竖排文本省一大截高度，卖家列表能多显示）
        rf = tk.Frame(f, bg="#f5f6f8")
        rf.pack(fill="x", padx=10, pady=(1, 2))
        self.price_result_frame = rf
        for c in (1, 3, 5):
            rf.columnconfigure(c, weight=1)
        self._price_cells = {}
        layout = [
            ("name", 0, 0, "物品："), ("src", 0, 2, "来源："), ("cnt", 0, 4, "卖单："),
            ("min", 1, 0, "最低："), ("avg", 1, 2, "平均："), ("max", 1, 4, "最高："),
            ("sug", 2, 0, "建议上架："), ("buy", 2, 2, "最高买价："), ("tip", 2, 4, ""),
        ]
        for key, row, col, title in layout:
            tk.Label(rf, text=title, bg="#f5f6f8", fg="#6b7280",
                     font=("Microsoft YaHei UI", 9)).grid(row=row, column=col, sticky="w")
            lbl = tk.Label(rf, text="—", bg="#f5f6f8", fg="#1f2937", anchor="w",
                           font=("Microsoft YaHei UI", 9, "bold"))
            lbl.grid(row=row, column=col + 1, sticky="w", padx=(0, 14))
            self._price_cells[key] = lbl
        self._price_cells["tip"].config(font=("Microsoft YaHei UI", 8), fg="#9ca3af")
        # 等级切换（mod/赋能才显示）
        self.rank_frame = ttk.Frame(f)
        self.rank_frame.pack(fill="x", padx=10, pady=(3, 0))
        tk.Label(f, text="卖单列表（游戏中优先）· 点「联系卖家」复制私聊", bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(6, 0))
        oframe = ttk.Frame(f); oframe.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        ocanvas = tk.Canvas(oframe, highlightthickness=0, bg="#f5f6f8")
        osb = ttk.Scrollbar(oframe, orient="vertical", command=ocanvas.yview)
        self.price_orders_inner = ttk.Frame(ocanvas)
        self.price_orders_inner.bind("<Configure>", lambda e: ocanvas.configure(scrollregion=ocanvas.bbox("all")))
        win_po = ocanvas.create_window((0, 0), window=self.price_orders_inner, anchor="nw")
        ocanvas.bind("<Configure>", lambda e, w=win_po: ocanvas.itemconfigure(w, width=e.width))
        ocanvas.configure(yscrollcommand=osb.set)
        ocanvas.pack(side="left", fill="both", expand=True)
        osb.pack(side="right", fill="y")
        return f

    def _on_price_typing(self, e):
        if e.keysym in ("Return", "Up", "Down", "Escape", "Tab"):
            return
        q = self.price_entry.get().strip()
        if not q:
            self.suggest_frame.pack_forget()
            return
        try:
            cands = matcher.search_items(q, 8)
        except Exception:
            cands = []
        self._cands = cands
        self.suggest_list.delete(0, "end")
        for zh, en, slug in cands:
            self.suggest_list.insert("end", zh if zh == en else f"{zh}  ｜  {en}")
        if cands:
            try:
                self.suggest_frame.pack(fill="x", before=self.price_result_label)
            except Exception:
                self.suggest_frame.pack(fill="x")
        else:
            self.suggest_frame.pack_forget()

    def _price_from_recent(self, term):
        self.price_entry.delete(0, "end")
        self.price_entry.insert(0, term)
        self.do_price()

    def _price_to_wiki(self):
        name = self.price_entry.get().strip()
        for i, b in enumerate(self.nav_buttons):
            if b.cget("text") == "百科":
                self.switch_tab(i)
                break
        if name:
            self.wiki_entry.delete(0, "end")
            self.wiki_entry.insert(0, name)
            self.do_wiki_search()

    def _focus_suggest(self):
        if self._cands:
            self.suggest_list.focus_set()
            self.suggest_list.selection_clear(0, "end")
            self.suggest_list.selection_set(0)
            self.suggest_list.activate(0)
        return "break"

    def _on_suggest_pick(self, e=None):
        sel = self.suggest_list.curselection()
        if not sel or not self._cands:
            return
        zh, en, slug = self._cands[sel[0]]
        self.price_entry.delete(0, "end")
        self.price_entry.insert(0, zh)
        self.suggest_frame.pack_forget()
        self.do_price()

    def _render_rank_buttons(self, info):
        for w in self.rank_frame.winfo_children():
            w.destroy()
        ranks = info.get("ranks") or []
        by = info.get("by_rank") or {}
        if len(ranks) < 2:
            return
        ttk.Label(self.rank_frame, text="等级：").grid(row=0, column=0, sticky="w")
        maxr = max(ranks)
        per_row = 5
        for i, rr in enumerate(ranks):
            d = by.get(rr) or {}
            label = "满级" if rr == maxr else str(rr)
            txt = f"{label}: {d.get('min')}p" if d.get("min") is not None else label
            b = ttk.Button(self.rank_frame, text=txt, width=9,
                           command=lambda r=rr: self._requery_rank(info["slug"], r))
            if rr == maxr:
                b.configure(style="Accent.TButton")
            b.grid(row=i // per_row, column=1 + i % per_row, padx=2, pady=1, sticky="w")
        ttk.Label(self.rank_frame, text="点数字只看该等级（满级=10/5）",
                  foreground="#9ca3af",
                  font=("Microsoft YaHei UI", 8)).grid(row=0, column=1 + per_row,
                                                       sticky="w", padx=6)

    def _requery_rank(self, slug, rank):
        self.status.set("按等级重新查询...")

        def work():
            try:
                info = api.query_price(slug, rank)
                disp = slug.replace("_", " ").title()
                try:
                    meta = matcher.item_meta(slug)
                    if meta:
                        disp = meta[0] or meta[1] or disp
                except Exception:
                    pass

                rtxt = f"（等级 {rank}）" if rank is not None else "（全部等级）"
                self.root.after(0, lambda: self._render_price_info(disp, info, rtxt))
                self.root.after(0, lambda: self._render_rank_buttons(info))
                self.status.set("完成")
            except Exception as e:
                _msg = str(e)[:120]
                self.root.after(0, lambda: self.status.set(f"失败：{_msg}"))
        threading.Thread(target=work, daemon=True).start()

    def _render_price_info(self, disp, info, rtxt=""):
        c = self._price_cells

        def v(x):
            return f"{x}p" if x is not None else "无"
        c["name"].config(text=disp + rtxt, fg="#1f2937")
        c["src"].config(text=f"{info.get('basis', '')}（{info.get('n_basis', 0)} 个）")
        c["cnt"].config(text=str(info.get("n_sell", 0)))
        c["min"].config(text=v(info.get("min_sell")), fg="#16a34a")
        c["avg"].config(text=v(info.get("avg_sell")))
        c["max"].config(text=v(info.get("max_sell")))
        mn = info.get("min_sell")
        c["sug"].config(text=f"{max(1, mn - 1)}p" if mn else "—", fg="#16a34a")
        c["buy"].config(text=v(info.get("min_buy")))
        c["tip"].config(text="建议上架 = 最低价 - 1")

    def _price_error(self, msg, sug=None):
        c = self._price_cells
        c["name"].config(text=msg, fg="#dc2626")
        for k in ("src", "cnt", "min", "avg", "max", "sug", "buy"):
            c[k].config(text="—", fg="#1f2937")
        if sug:
            c["tip"].config(text="试试：" + "、".join(x[1] for x in sug[:4]))
        else:
            c["tip"].config(text="")

    def _show_price_orders(self, slug, en_name):
        zh_name = None
        try:
            meta = matcher.item_meta(slug)
            if meta:
                zh_name = meta[0]
        except Exception:
            pass
        self._order_zh_name = zh_name
        for w in self.price_orders_inner.winfo_children():
            w.destroy()
        try:
            orders = api.order_book(slug, 20)
        except Exception:
            orders = []
        if not orders:
            ttk.Label(self.price_orders_inner, text="暂无卖单").pack(anchor="w")
            return
        for o in orders:
            user = o.get("user") or {}
            row = ttk.Frame(self.price_orders_inner)
            row.pack(fill="x", pady=0)
            row.columnconfigure(1, weight=1)
            ttk.Label(row, text=f"{o.get('platinum')}p", width=7,
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
            seller = user.get("ingameName") or user.get("ingame_name") or "?"
            ttk.Label(row, text=f"{seller}({user.get('status','')})", anchor="w",
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=f"x{o.get('quantity')}", width=4,
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=2, sticky="w")
            ttk.Button(row, text="联系卖家", width=9,
                       command=lambda s=seller, p=o.get("platinum"):
                       self._copy(api.buy_message(en_name, s, p, None,
                                                  getattr(self, "_order_zh_name", None)))).grid(
                row=0, column=3, sticky="e")

    def build_list_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f)
        top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="物品名：").pack(side="left")
        self.list_item = ttk.Entry(top, width=32)
        self.list_item.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.list_item.bind("<KeyRelease>", self._on_list_typing)
        self.list_item.bind("<Down>", lambda e: self._focus_list_suggest())
        self.list_item.bind("<Return>", lambda e: self._refresh_list_ref())
        # 联想候选（默认隐藏）
        self.list_suggest_frame = ttk.Frame(f)
        self.list_suggest_list = tk.Listbox(self.list_suggest_frame, height=6,
                                            font=("Microsoft YaHei UI", 9),
                                            activestyle="none", exportselection=False)
        self.list_suggest_list.pack(fill="x", padx=10)
        self.list_suggest_list.bind("<<ListboxSelect>>", self._on_list_suggest_pick)
        self.list_suggest_list.bind("<Return>", self._on_list_suggest_pick)
        self.list_suggest_list.bind("<Escape>", lambda e: self.list_suggest_frame.pack_forget())
        self._list_cands = []
        self._list_suggest_val = None
        # 价格参考
        self.list_ref_label = tk.Label(f, text="价格参考（游戏中 / 在线 / 离线）", bg="#f5f6f8",
                                       fg="#374151", font=("Microsoft YaHei UI", 9, "bold"))
        self.list_ref_label.pack(anchor="w", padx=10, pady=(6, 0))
        self.list_ref = tk.Text(f, height=6, font=("Microsoft YaHei UI", 9), state="disabled",
                                bg="#ffffff", bd=1, relief="solid")
        self.list_ref.pack(fill="x", padx=10)

        def hint(s):
            self.list_ref.config(state="normal")
            self.list_ref.delete("1.0", "end")
            self.list_ref.insert("1.0", s)
            self.list_ref.config(state="disabled")
        self._set_list_ref = hint
        hint("输入物品名后自动查询价格（游戏中最准，其次在线/离线）")

        # 价格 / 数量
        prow = ttk.Frame(f)
        prow.pack(fill="x", padx=10, pady=(8, 2))
        ttk.Label(prow, text="价格(白金)：").pack(side="left")
        self.list_price = ttk.Entry(prow, width=10)
        self.list_price.pack(side="left")
        ttk.Button(prow, text="填入建议价", command=self._fill_suggest_price).pack(side="left", padx=8)
        ttk.Label(prow, text="数量：").pack(side="left", padx=(16, 0))
        self.list_qty = ttk.Entry(prow, width=8)
        self.list_qty.insert(0, "1")
        self.list_qty.pack(side="left")
        # 等级
        rrow = ttk.Frame(f)
        rrow.pack(fill="x", padx=10, pady=(2, 2))
        ttk.Label(rrow, text="等级：").pack(side="left")
        self.list_rank = tk.StringVar(value="0")
        self.list_rank_cb = ttk.Combobox(rrow, textvariable=self.list_rank, width=8,
                                         state="readonly",
                                         values=[str(i) for i in range(0, 17)])
        self.list_rank_cb.pack(side="left")
        self.list_rank_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_list_ref())
        ttk.Label(rrow, text="（mod/赋能必需：mod 满级=10、赋能满级=5；普通物品填 0）",
                  foreground="#9ca3af",
                  font=("Microsoft YaHei UI", 8)).pack(side="left", padx=8)
        ttk.Button(f, text="上架", command=self.do_list,
                   style="Accent.TButton").pack(anchor="w", padx=10, pady=10)
        ttk.Label(f, text="说明：上架走 API 自动完成（需已登录令牌，首次用默认浏览器登录）。",
                  foreground="#888").pack(anchor="w", padx=10)
        return f

    # ---- 手动上架：联想 + 价格参考 ----
    def _on_list_typing(self, e):
        if e.keysym in ("Return", "Up", "Down", "Escape", "Tab"):
            return
        q = self.list_item.get().strip()
        if not q:
            self.list_suggest_frame.pack_forget()
            return
        try:
            cands = matcher.search_items(q, 8)
        except Exception:
            cands = []
        self._list_cands = cands
        self.list_suggest_list.delete(0, "end")
        for zh, en, slug in cands:
            self.list_suggest_list.insert("end", zh if zh == en else f"{zh}  ｜  {en}")
        if cands:
            try:
                self.list_suggest_frame.pack(fill="x", before=self.list_ref_label)
            except Exception:
                self.list_suggest_frame.pack(fill="x")
        else:
            self.list_suggest_frame.pack_forget()

    def _focus_list_suggest(self):
        if self._list_cands:
            self.list_suggest_list.focus_set()
            self.list_suggest_list.selection_clear(0, "end")
            self.list_suggest_list.selection_set(0)
            self.list_suggest_list.activate(0)
        return "break"

    def _on_list_suggest_pick(self, e=None):
        sel = self.list_suggest_list.curselection()
        if not sel or not self._list_cands:
            return
        zh, en, slug = self._list_cands[sel[0]]
        self.list_item.delete(0, "end")
        self.list_item.insert(0, zh)
        self.list_suggest_frame.pack_forget()
        self._refresh_list_ref()

    def _refresh_list_ref(self):
        name = self.list_item.get().strip()
        if not name:
            return

        def work():
            try:
                m = matcher._best_for(name)
                if not m:
                    self.root.after(0, lambda: self._set_list_ref("没找到这个物品，换个写法试试"))
                    return
                slug = m[1]
                maxr = matcher.max_rank(slug)
                rk = None
                if maxr > 0:
                    # 换了物品 → 默认满级；同物品改等级 → 用用户选的
                    if getattr(self, "_list_last_slug", None) != slug:
                        rk = maxr
                        self.root.after(0, lambda v=maxr: self.list_rank.set(str(v)))
                    else:
                        try:
                            rk = int(self.list_rank.get() or 0)
                        except Exception:
                            rk = 0
                        rk = min(rk, maxr)
                self._list_last_slug = slug
                ref = api.price_by_status(slug, rk)
                disp = m[3] or m[4] or slug
                rtxt = f"（等级 {rk}）" if rk is not None else ""
                lines = [f"物品：{disp}{rtxt}"]
                suggestion = None
                for key, label in (("ingame", "游戏中"), ("online", "在线"), ("offline", "离线")):
                    dd = ref.get(key) or {}
                    if dd.get("n"):
                        lines.append(f"{label}：最低 {dd['min']}p · 均价 {dd['avg']}p（{dd['n']} 个）")
                        if key == "ingame" and suggestion is None:
                            suggestion = max(1, dd["min"] - 1)
                    else:
                        lines.append(f"{label}：暂无")
                if suggestion is None:
                    for key in ("online", "offline"):
                        dd = ref.get(key) or {}
                        if dd.get("n"):
                            suggestion = max(1, dd["min"] - 1)
                            break
                if suggestion:
                    lines.append(f"建议上架：{suggestion}p（参考最低价 -1）")
                self._list_suggest_val = suggestion
                txt = "\n".join(lines)
                self.root.after(0, lambda: self._set_list_ref(txt))

            except Exception as e:
                msg = f"价格参考获取失败：{e}"
                self.root.after(0, lambda: self._set_list_ref(msg))

        threading.Thread(target=work, daemon=True).start()

    def _fill_suggest_price(self):
        v = getattr(self, "_list_suggest_val", None)
        if not v:
            self.status.set("先输入物品名，等价格参考出来再点")
            return
        self.list_price.delete(0, "end")
        self.list_price.insert(0, str(v))
        self.status.set(f"已填入建议价 {v}p")

    def build_auto_tab(self, parent):
        f = ttk.Frame(parent)
        ttk.Label(f, text="把所有已上架物品，按「游戏中最低价 -1」自动改价（保持最好卖）。").pack(anchor="w", padx=10, pady=(10, 4))
        row = ttk.Frame(f); row.pack(anchor="w", padx=10, pady=4)
        ttk.Label(row, text="改价间隔：").pack(side="left")
        self.interval_var = tk.StringVar(value=f"{self.settings.get('interval_minutes', 5)} 分钟")
        ttk.Combobox(row, textvariable=self.interval_var, state="readonly", width=10,
                     values=["1 分钟", "2 分钟", "5 分钟", "10 分钟", "15 分钟", "30 分钟", "60 分钟"]).pack(side="left")
        self.interval_var.trace_add("write", lambda *a: self._save_interval())
        self.auto_on = False
        self.auto_btn = ttk.Button(f, text="开启自动跟价", command=self.toggle_auto, style="Accent.TButton")
        self.auto_btn.pack(pady=8)
        self.auto_state = tk.StringVar(value="未开启")
        ttk.Label(f, textvariable=self.auto_state, foreground="#666").pack()
        return f

    def _save_interval(self):
        try:
            mins = int(self.interval_var.get().replace(" 分钟", ""))
            self.settings["interval_minutes"] = mins
            config.save_settings(self.settings)
        except Exception:
            pass

    def build_orders_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=6)
        ttk.Button(bar, text="刷新我的订单", command=self.do_refresh_orders, style="Accent.TButton").pack(side="left")
        self.orders_state = tk.StringVar(value="点「刷新我的订单」查看")
        ttk.Label(bar, textvariable=self.orders_state, foreground="#666").pack(side="left", padx=8)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0)
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.orders_inner = ttk.Frame(canvas)
        self.orders_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_orders_inner = canvas.create_window((0, 0), window=self.orders_inner, anchor="nw")
        canvas.bind('<Configure>', lambda e, w=win_orders_inner: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    # ---------- 紫卡搜索 ----------
    def build_riven_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="武器名（如 Rubico / rubico / 枢机）：").pack(side="left")
        self.riven_entry = ttk.Entry(top, width=24)
        self.riven_entry.pack(side="left", fill="x", expand=True)
        self.riven_entry.bind("<Return>", lambda e: self.do_riven_search())
        ttk.Button(top, text="搜索紫卡", command=self.do_riven_search,
                   style="Accent.TButton").pack(side="left", padx=6)
        # 词条筛选：3 正 1 负
        names = ["不限"]
        self.riven_attr_map = {}
        try:
            for a in api.riven_attributes():
                zh = api.weapon_name(a)
                if zh:
                    names.append(zh)
                    self.riven_attr_map[zh] = a.get("slug")
        except Exception:
            pass
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(2, 0))
        self._add_weapon_suggest(f, self.riven_entry, api.riven_weapons, before=bar)
        ttk.Label(bar, text="正面：").pack(side="left")
        self.riven_pos = []
        for i in range(3):
            cb = ttk.Combobox(bar, state="readonly", width=11, values=names, takefocus=0)
            cb.pack(side="left", padx=(0, 4))
            cb.bind("<<ComboboxSelected>>", self._combo_done)
            cb.current(0)
            self.riven_pos.append(cb)
        ttk.Label(bar, text="  负面：").pack(side="left")
        self.riven_neg = ttk.Combobox(bar, state="readonly", width=11,
                                      values=["不限", "无负面"] + names[1:], takefocus=0)
        self.riven_neg.pack(side="left")
        self.riven_neg.current(0)
        self.riven_neg.bind("<<ComboboxSelected>>", self._combo_done)
        self.riven_state = tk.StringVar(value="按价格从低到高，展示前 50 条")
        tk.Label(f, textvariable=self.riven_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10)
        head = ttk.Frame(f); head.pack(fill="x", padx=10, pady=(4, 0))
        self._riven_cols(head, ["价格", "卖家", "紫卡名", "词条", ""], bold=True)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.riven_inner = ttk.Frame(canvas)
        self.riven_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_riven_inner = canvas.create_window((0, 0), window=self.riven_inner, anchor="nw")
        canvas.bind('<Configure>', lambda e, w=win_riven_inner: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    def do_riven_search(self):
        name = self.riven_entry.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入武器名"); return
        # 收集词条筛选
        pos = []
        for cb in self.riven_pos:
            v = cb.get()
            if v and v != "不限":
                s = self.riven_attr_map.get(v)
                if s and s not in pos:
                    pos.append(s)
        neg_sel = self.riven_neg.get()
        neg = None
        if neg_sel == "无负面":
            neg = ["none"]
        elif neg_sel and neg_sel != "不限":
            s = self.riven_attr_map.get(neg_sel)
            if s:
                neg = [s]
        self.riven_state.set("搜索中...")
        def work():
            slug = self._resolve_weapon_slug(name, api.riven_weapons())
            if not slug:
                self.root.after(0, lambda: self.riven_state.set("没找到这个紫卡武器，换个写法试试"))
                return
            aucs = api.search_auctions("riven", slug, "price_asc",
                                       positive_stats=pos or None, negative_stats=neg)
            self.root.after(0, lambda: self._show_riven(aucs, slug))
        threading.Thread(target=work, daemon=True).start()

    def _riven_cols(self, row, texts, bold=False):
        font = ("Microsoft YaHei UI", 9, "bold") if bold else ("Microsoft YaHei UI", 9)
        mins = [92, 150, 130, 0, 84]
        weights = [0, 0, 0, 1, 0]
        for i, t in enumerate(texts):
            lbl = tk.Label(row, text=t, bg="#f5f6f8",
                           fg="#6b7280" if bold else "#1f2937", font=font, anchor="w")
            lbl.grid(row=0, column=i, sticky="w", padx=(0, 6))
            row.columnconfigure(i, minsize=mins[i], weight=weights[i])
        return row

    @staticmethod
    def _status_rank(auction):
        """卖家中：游戏中(0) → 在线(1) → 离线(2)"""
        st = ((auction.get("owner") or {}).get("status") or "").lower()
        return {"ingame": 0, "online": 1}.get(st, 2)

    @staticmethod
    def _status_label(st):
        return {"ingame": "🎮 游戏中", "online": "🟢 在线"}.get(st.lower(), "⚫ 离线")

    def _show_riven(self, aucs, slug):
        for w in self.riven_inner.winfo_children():
            w.destroy()
        if not aucs:
            self.riven_state.set("没有搜到拍卖")
            return
        # 先游戏中、再在线、最后离线（同状态内保持价格顺序）
        aucs = sorted(aucs, key=self._status_rank)
        ingame = sum(1 for a in aucs if self._status_rank(a) == 0)
        online = sum(1 for a in aucs if self._status_rank(a) == 1)
        offline = len(aucs) - ingame - online
        self.riven_state.set(
            f"{slug}：共 {len(aucs)} 条（🎮{ingame} 🟢{online} ⚫{offline}），展示前 50 条")
        amap = {}
        try:
            for a in api.riven_attributes():
                amap[a.get("slug")] = api.weapon_name(a)
        except Exception:
            pass
        last_rank = None
        for a in aucs[:50]:
            it = a.get("item") or {}
            owner = a.get("owner") or {}
            rank = self._status_rank(a)
            if rank != last_rank:
                last_rank = rank
                st = (owner.get("status") or "offline").lower()
                tk.Label(self.riven_inner, text=self._status_label(st), bg="#f5f6f8",
                         fg={"ingame": "#16a34a", "online": "#1d6fa5"}.get(st, "#9ca3af"),
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(5, 1))
            if a.get("is_direct_sell") and a.get("buyout_price"):
                price = f"{a['buyout_price']}p 一口"
            else:
                price = f"{a.get('top_bid') or a.get('starting_price') or '-'}p 竞价"
            attrs = "，".join(
                f"{amap.get(x.get('url_name'), x.get('url_name'))}{'+' if x.get('positive') else '-'}{x.get('value')}"
                for x in (it.get("attributes") or []))
            row = ttk.Frame(self.riven_inner)
            row.pack(fill="x", pady=1)
            self._riven_cols(row, [
                price,
                f"{owner.get('ingame_name','?')}({owner.get('status','')})",
                f"{it.get('name','?')} 洗{it.get('re_rolls','?')}",
                attrs,
            ])
            ttk.Button(row, text="联系卖家", width=9,
                       command=lambda a=a: self._copy(api.contact_message(a, "riven"))).grid(
                row=0, column=4, sticky="e", padx=(8, 0))

    @staticmethod
    def _w_names(w):
        i18n = w.get("i18n") or {}
        zh = ((i18n.get("zh-hans") or {}).get("name") or "").lower()
        en = ((i18n.get("en") or {}).get("name") or "").lower()
        return zh, en, (w.get("slug") or "")

    def _resolve_weapon_slug(self, name, weapons):
        """武器名 → slug：精确 → 名称精确 → 包含 → 模糊（错别字/简写）"""
        import difflib
        n = (name or "").strip().lower()
        if not n:
            return None
        n2 = re.sub(r"[\s\-_·.()（）]", "", n)
        for w in weapons:
            if (w.get("slug") or "") == n:
                return w.get("slug")
        for w in weapons:
            zh, en, slug = self._w_names(w)
            if n in (zh, en) or (n2 and n2 in (zh.replace("·", ""), en)):
                return slug
        best, best_len = None, 0
        for w in weapons:
            zh, en, slug = self._w_names(w)
            hay = zh + " " + en + " " + slug
            if n in hay or (n2 and n2 in hay.replace("·", "")):
                ln = len(hay)
                if best is None or ln < best_len:
                    best, best_len = slug, ln
        if best:
            return best
        best, best_score = None, 0.0
        q = n2 or n
        for w in weapons:
            zh, en, slug = self._w_names(w)
            for cand in (zh, en, slug.replace("_", " ")):
                if not cand:
                    continue
                c = cand.replace("·", "")
                r = difflib.SequenceMatcher(None, q, c).ratio()
                # 子串最佳匹配（"典客" vs "信条典客"）
                if len(q) >= 2 and len(c) >= len(q):
                    for i in range(len(c) - len(q) + 1):
                        r = max(r, difflib.SequenceMatcher(None, q, c[i:i + len(q)]).ratio())
                if q in c:
                    r = max(r, 0.9)
                if r > best_score:
                    best_score, best = r, slug
        return best if best_score >= 0.75 else None

    def _weapon_suggestions(self, q, weapons, limit=8):
        """输入 → 武器候选 [(中文名, 英文名, slug)]；含俗称别名 + 模糊兜底"""
        try:
            q = matcher.apply_aliases(q or "")
        except Exception:
            q = q or ""
        q = q.strip().lower()
        if not q:
            return []
        q2 = re.sub(r"[\s\-_·.()（）]", "", q)
        out, seen = [], set()
        fuzzy = []
        for w in weapons:
            zh, en, slug = self._w_names(w)
            hay = (zh + " " + en + " " + slug).replace("·", "")
            i18n = w.get("i18n") or {}
            zh_name = ((i18n.get("zh-hans") or {}).get("name") or slug)
            en_name = ((i18n.get("en") or {}).get("name") or slug)
            if q in (zh, en) or (q2 and q2 in hay):
                if slug in seen:
                    continue
                seen.add(slug)
                out.append((zh_name, en_name, slug))
                if len(out) >= limit:
                    return out
                continue
            # 模糊候选（先收集，不足时补）
            import difflib
            nz = re.sub(r"[\s\-_·.()（）]", "", (zh_name or "").lower())
            ne = re.sub(r"[\s\-_·.()（）]", "", (en_name or "").lower())
            r = max(difflib.SequenceMatcher(None, q2 or q, nz).ratio(),
                    difflib.SequenceMatcher(None, q2 or q, ne).ratio())
            if r >= 0.5:
                fuzzy.append((r, zh_name, en_name, slug))
        fuzzy.sort(key=lambda x: -x[0])
        for _r, zh, en, slug in fuzzy:
            if slug in seen:
                continue
            seen.add(slug)
            out.append((zh, en, slug))
            if len(out) >= limit:
                break
        return out

    def _add_weapon_suggest(self, parent, entry, weapons_fn, before=None):
        """输入框下方加联想下拉（默认隐藏）"""
        frame = ttk.Frame(parent)
        lb = tk.Listbox(frame, height=6, font=("Microsoft YaHei UI", 9),
                        activestyle="none", exportselection=False)
        lb.pack(fill="x", padx=10)
        st = {"cands": []}

        def refresh(e=None):
            ks = getattr(e, "keysym", "") if e is not None else ""
            if ks == "Down":
                if st["cands"]:
                    lb.focus_set()
                    lb.selection_clear(0, "end")
                    lb.selection_set(0)
                    lb.activate(0)
                return
            if ks in ("Return", "Up", "Escape", "Tab"):
                return
            q = entry.get().strip()
            if not q:
                frame.pack_forget()
                return
            try:
                ws = weapons_fn()
            except Exception:
                ws = []
            cands = self._weapon_suggestions(q, ws)
            st["cands"] = cands
            lb.delete(0, "end")
            for zh, en, slug in cands:
                lb.insert("end", zh if zh == en else f"{zh}  ｜  {en}")
            if cands:
                try:
                    frame.pack(fill="x", padx=10, before=before)
                except Exception:
                    frame.pack(fill="x", padx=10)
            else:
                frame.pack_forget()

        def pick(e=None):
            sel = lb.curselection()
            if not sel or not st["cands"]:
                return
            zh, en, slug = st["cands"][sel[0]]
            entry.delete(0, "end")
            entry.insert(0, zh)
            frame.pack_forget()
            entry.focus_set()

        entry.bind("<KeyRelease>", refresh, add="+")
        lb.bind("<<ListboxSelect>>", pick)
        lb.bind("<Return>", pick)
        lb.bind("<Escape>", lambda e: frame.pack_forget())
        return st

    # ---------- 玄骸搜索 ----------
    def build_lich_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="类型：").pack(side="left")
        self.lich_kind = tk.StringVar(value="玄骸（赤毒）")
        ttk.Combobox(top, textvariable=self.lich_kind, state="readonly", width=15,
                     values=["玄骸（赤毒）", "姐妹（信条）", "i佬（科技细胞）"]).pack(side="left")
        ttk.Label(top, text="  武器名：").pack(side="left")
        self.lich_entry = ttk.Entry(top, width=16)
        self.lich_entry.pack(side="left")
        self.lich_entry.bind("<Return>", lambda e: self.do_lich_search())
        ttk.Button(top, text="搜索", command=self.do_lich_search, style="Accent.TButton").pack(side="left", padx=6)
        # 排序 + 元素 + 幻纹筛选
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(2, 0))
        self._add_weapon_suggest(f, self.lich_entry,
                                 lambda: api.lich_weapons() + api.sister_weapons(),
                                 before=bar)
        ttk.Label(bar, text="排序：").pack(side="left")
        self.lich_sort = tk.StringVar(value="价格低→高")
        cb1 = ttk.Combobox(bar, textvariable=self.lich_sort, state="readonly", width=12,
                           values=["价格低→高", "价格高→低", "元素%高→低", "元素%低→高"],
                           takefocus=0)
        cb1.pack(side="left")
        cb1.bind("<<ComboboxSelected>>", self._combo_done)
        ttk.Label(bar, text="  元素：").pack(side="left")
        self.lich_elem = tk.StringVar(value="不限")
        cb2 = ttk.Combobox(bar, textvariable=self.lich_elem, state="readonly", width=7,
                           values=["不限", "火焰", "毒素", "冰冻", "电击", "辐射",
                                   "冲击", "磁力", "爆炸", "腐蚀", "病毒", "毒气"],
                           takefocus=0)
        cb2.pack(side="left")
        cb2.bind("<<ComboboxSelected>>", self._combo_done)
        self.lich_ephem = tk.BooleanVar(value=False)
        self.ephem_btn = tk.Button(bar, text="☐ 只看有幻纹", bd=0, bg="#f5f6f8", fg="#374151",
                                   font=("Microsoft YaHei UI", 9), activebackground="#e5e7eb",
                                   cursor="hand2", command=self._toggle_ephem)
        self.ephem_btn.pack(side="left", padx=10)
        self.lich_state = tk.StringVar(value="输入武器名后搜索（打一半也行，如 布拉玛 / bramma）；i佬（科技细胞）WM 无行情，只能游戏内交易")
        tk.Label(f, textvariable=self.lich_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10)
        # 表头
        head = ttk.Frame(f); head.pack(fill="x", padx=10, pady=(4, 0))
        self._lich_cols(head, ["价格", "卖家", "元素/伤害", "幻纹", ""], bold=True)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.lich_inner = ttk.Frame(canvas)
        self.lich_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_lich_inner = canvas.create_window((0, 0), window=self.lich_inner, anchor="nw")
        canvas.bind('<Configure>', lambda e, w=win_lich_inner: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    def _toggle_ephem(self):
        v = not self.lich_ephem.get()
        self.lich_ephem.set(v)
        self.ephem_btn.config(
            text="☑ 只看有幻纹" if v else "☐ 只看有幻纹",
            fg="#1d6fa5" if v else "#374151")

    def _lich_cols(self, row, texts, bold=False):
        font = ("Microsoft YaHei UI", 9, "bold") if bold else ("Microsoft YaHei UI", 9)
        mins = [95, 170, 100, 70, 84]
        weights = [0, 1, 1, 0, 0]
        for i, t in enumerate(texts):
            lbl = tk.Label(row, text=t, bg="#f5f6f8",
                           fg="#6b7280" if bold else "#1f2937", font=font, anchor="w")
            lbl.grid(row=0, column=i, sticky="w")
            row.columnconfigure(i, minsize=mins[i], weight=weights[i])
        return row

    def do_lich_search(self):
        name = self.lich_entry.get().strip()
        kt = self.lich_kind.get()
        if "i佬" in kt or "科技" in kt:
            self.lich_state.set("warframe.market 不支持 i佬（科技细胞终幕者）拍卖，"
                                "只能游戏内交易频道买卖。幻纹/情绪动作/玩偶是主要卖点。")
            return
        if not name:
            messagebox.showwarning("提示", "请输入武器名"); return
        kind = "lich" if "玄骸" in kt else "sister"
        weapons = api.lich_weapons() if kind == "lich" else api.sister_weapons()
        other_weapons = api.sister_weapons() if kind == "lich" else api.lich_weapons()
        self.lich_state.set("搜索中...")

        def work():
            use_kind = kind
            slug = self._resolve_weapon_slug(name, weapons)
            if not slug:
                # 自动换类型：玄骸页搜「典客」其实是姐妹武器
                slug = self._resolve_weapon_slug(name, other_weapons)
                if slug:
                    use_kind = "sister" if kind == "lich" else "lich"
                    label = "姐妹（信条）" if use_kind == "sister" else "玄骸（赤毒）"
                    self.root.after(0, lambda lb=label: self.lich_kind.set(lb))
            if not slug:
                self.root.after(0, lambda: self.lich_state.set("没找到这个武器，换个写法试试"))
                return
            smap = {"价格低→高": "price_asc", "价格高→低": "price_desc",
                    "元素%高→低": "damage_desc", "元素%低→高": "damage_asc"}
            sb = smap.get(self.lich_sort.get(), "price_asc")
            emap = {"火焰": "heat", "毒素": "toxin", "冰冻": "cold", "电击": "electricity",
                    "辐射": "radiation", "冲击": "impact", "磁力": "magnetic",
                    "爆炸": "blast", "腐蚀": "corrosive", "病毒": "viral", "毒气": "gas"}
            elem = emap.get(self.lich_elem.get())
            aucs = api.search_auctions(use_kind, slug, sb, self.lich_ephem.get(), elem)
            self.root.after(0, lambda: self._show_lich(aucs, slug))
        threading.Thread(target=work, daemon=True).start()

    def _show_lich(self, aucs, slug):
        for w in self.lich_inner.winfo_children():
            w.destroy()
        if not aucs:
            self.lich_state.set("没有搜到拍卖")
            return
        aucs = sorted(aucs, key=self._status_rank)
        ingame = sum(1 for a in aucs if self._status_rank(a) == 0)
        online = sum(1 for a in aucs if self._status_rank(a) == 1)
        offline = len(aucs) - ingame - online
        self.lich_state.set(
            f"{slug}：共 {len(aucs)} 条（🎮{ingame} 🟢{online} ⚫{offline}），展示前 50 条")
        last_rank = None
        for a in aucs[:50]:
            it = a.get("item") or {}
            owner = a.get("owner") or {}
            rank = self._status_rank(a)
            if rank != last_rank:
                last_rank = rank
                st = (owner.get("status") or "offline").lower()
                tk.Label(self.lich_inner, text=self._status_label(st), bg="#f5f6f8",
                         fg={"ingame": "#16a34a", "online": "#1d6fa5"}.get(st, "#9ca3af"),
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(5, 1))
            if a.get("is_direct_sell") and a.get("buyout_price"):
                price = f"{a['buyout_price']}p 一口"
            else:
                price = f"{a.get('top_bid') or a.get('starting_price') or '-'}p 竞价"
            row = ttk.Frame(self.lich_inner)
            row.pack(fill="x", pady=1)
            self._lich_cols(row, [
                price,
                f"{owner.get('ingame_name','?')}({owner.get('status','')})",
                f"{api.element_name(it.get('element'))} {it.get('damage','?')}%",
                "有" if it.get("having_ephemera") else "无",
            ])
            ttk.Button(row, text="联系卖家", width=9,
                       command=lambda a=a: self._copy(api.contact_message(a, a.get("item", {}).get("type") or "lich"))).grid(
                row=0, column=4, sticky="e")

    def _copy(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status.set(f"已复制：{text}")
        except Exception:
            pass

    # ---------- 世界状态 ----------
    def build_world_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新", command=self.do_world_refresh,
                   style="Accent.TButton").pack(side="left")
        self.world_state = tk.StringVar(value="点「刷新」加载（来源：官方 worldState）")
        tk.Label(bar, textvariable=self.world_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.world_inner = ttk.Frame(canvas)
        self.world_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_world = canvas.create_window((0, 0), window=self.world_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_world: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.root.after(600, self.do_world_refresh)
        return f

    # ---------- 赏金 ----------
    BOUNTY_WORLDS = [
        ("cetus", "地球"),
        ("solaris", "金星"),
        ("deimos", "火卫二"),
        ("entrati_lab", "实验室"),
        ("hex", "霍勒维亚"),
        ("zariman", "扎里曼"),
        ("tau", "熔城"),
    ]

    def build_bounty_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f)
        bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新赏金", command=self.do_bounty_refresh,
                   style="Accent.TButton").pack(side="left")
        self.bounty_state = tk.StringVar(value="各世界赏金 · 轮次奖励（官方数据）")
        tk.Label(bar, textvariable=self.bounty_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        # 世界切换按钮
        wbar = ttk.Frame(f)
        wbar.pack(fill="x", padx=10, pady=(4, 4))
        self.bounty_world_btns = {}
        self.bounty_cur = tk.StringVar(value="cetus")
        for key, label in self.BOUNTY_WORLDS:
            b = tk.Button(wbar, text=label, bd=0, padx=12, pady=5,
                          bg="#ffffff", fg="#374151", cursor="hand2",
                          font=("Microsoft YaHei UI", 10),
                          activebackground="#e8f0f6",
                          command=lambda k=key: self._select_bounty_world(k))
            b.pack(side="left", padx=(0, 4))
            self.bounty_world_btns[key] = b
        # 内容区
        frame = ttk.Frame(f)
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.bounty_inner = ttk.Frame(canvas)
        self.bounty_inner.bind("<Configure>",
                               lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_b = canvas.create_window((0, 0), window=self.bounty_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_b: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._bounty_data = None
        self._select_bounty_world("cetus")
        self.root.after(700, self.do_bounty_refresh)
        return f

    def _select_bounty_world(self, key):
        self.bounty_cur.set(key)
        for k, b in self.bounty_world_btns.items():
            if k == key:
                b.configure(bg="#1d6fa5", fg="#ffffff", activebackground="#155e86")
            else:
                b.configure(bg="#ffffff", fg="#374151", activebackground="#e8f0f6")
        if self._bounty_data:
            self._render_bounty_world()

    def do_bounty_refresh(self):
        self.bounty_state.set("加载中...")

        def work():
            try:
                d = bounty.fetch()
            except Exception as e:
                d = {"worlds": [], "error": str(e)}
            self.root.after(0, lambda: self._show_bounty(d))
        threading.Thread(target=work, daemon=True).start()

    def _show_bounty(self, d):
        self._bounty_data = d
        if d.get("error"):
            self.bounty_state.set("加载失败")
            for w in self.bounty_inner.winfo_children():
                w.destroy()
            tk.Label(self.bounty_inner, text="加载失败：" + d["error"], bg="#f5f6f8",
                     fg="#dc2626", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        self.bounty_state.set("已更新（点上面按钮切换世界）")
        self._render_bounty_world()

    def _render_bounty_world(self):
        for w in self.bounty_inner.winfo_children():
            w.destroy()
        d = self._bounty_data or {}
        worlds = d.get("worlds") or []
        key = self.bounty_cur.get()
        world = next((w for w in worlds if w.get("key") == key), None)
        if not world:
            tk.Label(self.bounty_inner, text="暂无数据", bg="#f5f6f8", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        # 标题行
        head = tk.Frame(self.bounty_inner, bg="#f5f6f8")
        head.pack(fill="x", padx=2, pady=(2, 6))
        tk.Label(head, text=world.get("name") or key, bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        tk.Label(head, text=f"  轮换剩余 {world.get('left', '-')}", bg="#f5f6f8",
                 fg="#dc2626", font=("Microsoft YaHei UI", 9)).pack(side="left")
        if not world.get("has_data"):
            tk.Label(self.bounty_inner,
                     text="该世界赏金数据暂未收录（等官方掉落表更新后自动显示）",
                     bg="#f5f6f8", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=4, pady=8)
            return
        # 熔城：三区赏金板（官方 API 无任务轮换，展示固定信息）
        hubs = world.get("hubs") or []
        if hubs:
            ti = world.get("tier_info") or {}
            # 档位表卡片
            tiercard = tk.Frame(self.bounty_inner, bg="#ffffff", highlightthickness=1,
                                highlightbackground="#e5e7eb")
            tiercard.pack(fill="x", pady=4, padx=2)
            tk.Label(tiercard, text="赏金档位（普通 / 钢铁之路）", bg="#ffffff",
                     fg="#1f2937", font=("Microsoft YaHei UI", 10, "bold")).pack(
                anchor="w", padx=10, pady=(7, 4))
            tgrid = tk.Frame(tiercard, bg="#ffffff")
            tgrid.pack(fill="x", padx=10, pady=(0, 8))
            for c in range(4):
                tgrid.columnconfigure(c, weight=1)
            for c, h in enumerate(["档位", "普通等级", "普通声望", "钢铁等级", "钢铁声望"]):
                tk.Label(tgrid, text=h, bg="#f3f4f6", fg="#6b7280",
                         font=("Microsoft YaHei UI", 8, "bold")).grid(
                    row=0, column=c, sticky="nsew", padx=1, pady=1)
            lv = ti.get("levels") or []
            st = ti.get("standing") or []
            slv = ti.get("steel_levels") or []
            sst = ti.get("steel_standing") or []
            for i in range(4):
                vals = [f"{i+1} 档",
                        lv[i] if i < len(lv) else "-",
                        st[i] if i < len(st) else "-",
                        slv[i] if i < len(slv) else "-",
                        sst[i] if i < len(sst) else "-"]
                for c, v in enumerate(vals):
                    tk.Label(tgrid, text=v, bg="#ffffff", fg="#374151",
                             font=("Microsoft YaHei UI", 8)).grid(
                        row=i + 1, column=c, sticky="nsew", padx=1, pady=1)
            # 三个区域卡片
            for hub in hubs:
                card = tk.Frame(self.bounty_inner, bg="#ffffff", highlightthickness=1,
                                highlightbackground="#e5e7eb")
                card.pack(fill="x", pady=4, padx=2)
                hd = tk.Frame(card, bg="#ffffff")
                hd.pack(fill="x", padx=10, pady=(7, 3))
                tk.Label(hd, text=hub.get("name") or "?", bg="#ffffff", fg="#1f2937",
                         font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
                tk.Label(hd, text=f"  赏金发布：{hub.get('giver') or '?'}", bg="#ffffff",
                         fg="#6b7280", font=("Microsoft YaHei UI", 8)).pack(side="left")
                tk.Label(hd, text=f"奖励：{hub.get('reward') or '?'}  ", bg="#ffffff",
                         fg="#dc2626", font=("Microsoft YaHei UI", 9, "bold")).pack(side="right")
                mgrid = tk.Frame(card, bg="#ffffff")
                mgrid.pack(fill="x", padx=10, pady=(0, 8))
                ms = hub.get("missions") or []
                for i, m in enumerate(ms):
                    cell = tk.Frame(mgrid, bg="#f3f4f6")
                    cell.grid(row=0, column=i, sticky="ew", padx=2)
                    mgrid.columnconfigure(i, weight=1)
                    tk.Label(cell, text=f"{i+1}. {m}", bg="#f3f4f6", fg="#1f2937",
                             font=("Microsoft YaHei UI", 8)).pack(padx=6, pady=4)
            note = world.get("note") or ""
            if note:
                tk.Label(self.bounty_inner, text="※ " + note, bg="#f5f6f8", fg="#9ca3af",
                         font=("Microsoft YaHei UI", 8), wraplength=700,
                         justify="left").pack(anchor="w", padx=6, pady=(2, 0))
            return
        jobs = world.get("jobs") or []
        if not jobs:
            tk.Label(self.bounty_inner, text="当前没有赏金任务", bg="#f5f6f8",
                     fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        ROT_COLOR = {"A": "#dc2626", "B": "#1d6fa5", "C": "#16a34a"}
        for job in jobs:
            # 每个档位一个卡片
            card = tk.Frame(self.bounty_inner, bg="#ffffff", highlightthickness=1,
                            highlightbackground="#e5e7eb")
            card.pack(fill="x", pady=4, padx=2)
            hdr = tk.Frame(card, bg="#ffffff")
            hdr.pack(fill="x", padx=10, pady=(7, 4))
            lv = job.get("levels") or "?"
            tk.Label(hdr, text=f"{lv} 级", bg="#ffffff", fg="#1f2937",
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
            rot = job.get("rotation")
            if rot:
                tk.Label(hdr, text=f" {rot} 轮 ", bg=ROT_COLOR.get(rot, "#6b7280"),
                         fg="#ffffff", font=("Microsoft YaHei UI", 8, "bold"),
                         padx=4, pady=1).pack(side="left", padx=(6, 0))
            else:
                tk.Label(hdr, text=" 固定奖励 ", bg="#6b7280", fg="#ffffff",
                         font=("Microsoft YaHei UI", 8, "bold"),
                         padx=4, pady=1).pack(side="left", padx=(6, 0))
            rewards = job.get("rewards") or []
            tk.Label(hdr, text=f"共 {len(rewards)} 项", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(side="right")
            if not rewards:
                tk.Label(card, text="奖励表未缓存", bg="#ffffff", fg="#9ca3af",
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=12, pady=(0, 6))
                continue
            # 奖励卡片网格（3 列）
            grid = tk.Frame(card, bg="#ffffff")
            grid.pack(fill="x", padx=8, pady=(0, 8))
            for c in range(3):
                grid.columnconfigure(c, weight=1, uniform="bounty")
            for i, it in enumerate(rewards):
                nm = it.get("n") or "?"
                p2 = it.get("p")
                cell = tk.Frame(grid, bg="#f3f4f6")
                cell.grid(row=i // 3, column=i % 3, sticky="ew", padx=2, pady=2)
                tk.Label(cell, text=nm, bg="#f3f4f6", fg="#1f2937", anchor="w",
                         font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(6, 2), pady=3)
                if p2 is not None:
                    tk.Label(cell, text=f"{p2}%", bg="#f3f4f6", fg="#9ca3af",
                             font=("Microsoft YaHei UI", 8)).pack(side="right", padx=(2, 6))

    def do_world_refresh(self):
        self.world_state.set("加载中...")
        def work():
            try:
                import world
                data = world.fetch()
            except Exception as e:
                data = {"error": str(e)[:100]}
            self.root.after(0, lambda: self._show_world(data))
        threading.Thread(target=work, daemon=True).start()

    def _show_world(self, d):
        for w in self.world_inner.winfo_children():
            w.destroy()
        if "error" in d:
            self.world_state.set("加载失败")
            tk.Label(self.world_inner, text="加载失败：" + d["error"], bg="#f5f6f8",
                     fg="#dc2626", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        import time as _t
        self.world_state.set("更新于 " + _t.strftime("%H:%M:%S"))

        grid = tk.Frame(self.world_inner, bg="#f5f6f8")
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=3)
        grid.columnconfigure(1, weight=2)

        def card(title, accent="#1d6fa5", row=0, col=0, span=1):
            outer = tk.Frame(grid, bg="#ffffff", highlightthickness=1,
                             highlightbackground="#e5e7eb")
            outer.grid(row=row, column=col, columnspan=span, sticky="nsew",
                       pady=4, padx=3)
            head = tk.Frame(outer, bg="#ffffff")
            head.pack(fill="x", padx=12, pady=(6, 2))
            tk.Label(head, text=title, bg="#ffffff", fg=accent,
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
            body = tk.Frame(outer, bg="#ffffff")
            body.pack(fill="both", expand=True, padx=12, pady=(0, 8))
            return body

        def kv(body, k, v, vcolor="#1f2937"):
            row = tk.Frame(body, bg="#ffffff")
            row.pack(fill="x", pady=1)
            tk.Label(row, text=k, bg="#ffffff", fg="#6b7280", width=7, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=v, bg="#ffffff", fg=vcolor, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")

        # 突击（左，宽）
        s = d.get("sortie")
        b = card("⚔  突击" + (f"　剩余 {s['left']}" if s else ""), "#dc2626", 0, 0)
        if s:
            kv(b, "BOSS", s["boss"])
            for i, m in enumerate(s["missions"], 1):
                kv(b, f"任务{i}", m)
        else:
            kv(b, "", "暂无突击", "#9ca3af")

        # 仲裁（右，窄）
        a = d.get("arbitration")
        b = card("⚡  仲裁", "#f59e0b", 0, 1)
        if a:
            kv(b, "任务", a["mission"])
            kv(b, "剩余", a["left"], "#dc2626")
        else:
            kv(b, "", "官方数据未提供", "#9ca3af")
            tk.Label(b, text="官方 worldState 已移除仲裁字段，\n请在游戏内「世界状态」窗口查看",
                     bg="#ffffff", fg="#9ca3af", anchor="w", justify="left",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 0))

        # 虚空裂隙（全宽，两列排）
        fiss = d.get("fissures") or []
        b = card(f"🌀  虚空裂隙（{len(fiss)} 个）", "#7c3aed", 1, 0, span=2)
        groups = {}
        for fi in fiss:
            groups.setdefault(fi["tier"], []).append(fi)
        order = ["古纪", "前纪", "中纪", "后纪", "安魂", "全能"]
        tiers = [t for t in order + [k for k in groups if k not in order] if t in groups]
        if tiers:
            b.columnconfigure(0, weight=1)
            b.columnconfigure(1, weight=1)
            for i, tier in enumerate(tiers):
                r, c = i // 2, i % 2
                cell = tk.Frame(b, bg="#ffffff")
                cell.grid(row=r, column=c, sticky="nw", padx=(0, 16), pady=(0, 4))
                tk.Label(cell, text=f"{tier}（{len(groups[tier])}）", bg="#ffffff",
                         fg="#7c3aed", anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
                for fi in sorted(groups[tier], key=lambda x: not x.get("hard")):
                    place = fi.get("place") or "未知地点"
                    if fi.get("hard"):
                        line = f"【钢铁】{place}  {fi['mission']} · {fi['left']}"
                        color = "#b45309"
                    else:
                        line = f"{place}  {fi['mission']} · {fi['left']}"
                        color = "#374151"
                    tk.Label(cell, text=line, bg="#ffffff", fg=color, anchor="w",
                             font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        else:
            kv(b, "", "暂无裂隙", "#9ca3af")

        # 开放世界周期（左）
        b = card("🌍  开放世界周期", "#0891b2", 2, 0)
        cyc = d.get("cycles") or {}
        rows = [("cetus", "地球·夜灵平原"), ("vallis", "金星·奥布山谷"),
                ("cambion", "火卫二·魔胎之境")]
        any_row = False
        for key, label in rows:
            v = cyc.get(key) or {}
            if not v:
                continue
            any_row = True
            row = tk.Frame(b, bg="#ffffff")
            row.pack(fill="x", pady=1)
            tk.Label(row, text=label, bg="#ffffff", fg="#6b7280", width=16, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=v["state"], bg="#ffffff", fg="#0891b2",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
            tk.Label(row, text=f" · 剩余 {v['left']}", bg="#ffffff", fg="#374151",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
        if not any_row:
            kv(b, "", "暂无周期数据", "#9ca3af")

        # 虚空商人 / 入侵（右）
        b = card("🛒  虚空商人 / 入侵", "#059669", 2, 1)
        vt = d.get("void_trader")
        if vt:
            kv(b, "虚空商人", f"{vt['status']}（剩余 {vt['left']}）")
        else:
            kv(b, "虚空商人", "未出现", "#9ca3af")
        kv(b, "入侵", f"当前 {d.get('invasion', 0)} 个")

    # ---------- 紫卡分析 ----------
    def build_riven_analysis_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="武器：").pack(side="left")
        self.ra_entry = ttk.Entry(top, width=22)
        self.ra_entry.pack(side="left")
        ttk.Button(top, text="分析", command=self.do_riven_analyze,
                   style="Accent.TButton").pack(side="left", padx=6)
        shot_row = ttk.Frame(f); shot_row.pack(fill="x", padx=10, pady=(2, 0))
        self._add_weapon_suggest(f, self.ra_entry, api.riven_weapons, before=shot_row)
        ttk.Button(shot_row, text="📷 截图分析", command=self.do_riven_shot).pack(side="left")
        ttk.Button(shot_row, text="📋 从剪贴板", command=self.do_riven_clip).pack(side="left", padx=6)
        ttk.Button(shot_row, text="📁 选图片", command=self.do_riven_file).pack(side="left")
        tk.Label(shot_row, text="（截图 → 自动识别词条 → 自动分析）", bg="#f5f6f8",
                 fg="#9ca3af", font=("Microsoft YaHei UI", 8)).pack(side="left", padx=8)
        self.ra_state = tk.StringVar(value="输入武器名 + 下面选词条 → 点分析")
        tk.Label(f, textvariable=self.ra_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10)
        box = ttk.Frame(f); box.pack(fill="x", padx=10, pady=(4, 2))
        names = []
        try:
            for a in api.riven_attributes():
                names.append((api.weapon_name(a), a.get("slug")))
        except Exception:
            pass
        self.ra_rows = []
        for i in range(4):
            row = ttk.Frame(box); row.pack(fill="x", pady=1)
            ttk.Label(row, text=f"词条{i+1}：", width=7, anchor="w").pack(side="left")
            cb = ttk.Combobox(row, state="readonly", width=20,
                              values=[n for n, s in names], takefocus=0)
            cb.pack(side="left")
            pos = tk.StringVar(value="+")
            ttk.Combobox(row, textvariable=pos, state="readonly", width=3,
                         values=["+", "-"], takefocus=0).pack(side="left", padx=4)
            ttk.Label(row, text="数值：").pack(side="left")
            val = ttk.Entry(row, width=8)
            val.pack(side="left")
            self.ra_rows.append({"cb": cb, "pos": pos, "val": val, "names": names})
        # 结果区：三列显示（内容多时可滚动）
        outer = tk.Frame(f, bg="#ffffff", bd=1, relief="solid")
        outer.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        ra_canvas = tk.Canvas(outer, highlightthickness=0, bg="#ffffff")
        ra_sb = ttk.Scrollbar(outer, orient="vertical", command=ra_canvas.yview)
        self.ra_result_frame = tk.Frame(ra_canvas, bg="#ffffff")
        self.ra_result_frame.bind(
            "<Configure>",
            lambda e: ra_canvas.configure(scrollregion=ra_canvas.bbox("all")))
        ra_win = ra_canvas.create_window((0, 0), window=self.ra_result_frame, anchor="nw")
        ra_canvas.bind("<Configure>",
                       lambda e, w=ra_win: ra_canvas.itemconfigure(w, width=e.width))
        ra_canvas.configure(yscrollcommand=ra_sb.set)
        ra_canvas.pack(side="left", fill="both", expand=True)
        ra_sb.pack(side="right", fill="y")
        self._ra_canvas = ra_canvas
        self.ra_cols = []
        for i in range(3):
            col = tk.Frame(self.ra_result_frame, bg="#ffffff")
            col.grid(row=0, column=i, sticky="nsew", padx=10, pady=6)
            self.ra_result_frame.columnconfigure(i, weight=1)
            self.ra_cols.append(col)
        return f

    def do_riven_analyze(self):
        wname = self.ra_entry.get().strip()
        if not wname:
            messagebox.showwarning("提示", "请输入武器名"); return
        stats = []
        for r in self.ra_rows:
            idx = r["cb"].current()
            if idx < 0:
                continue
            zh, slug = r["names"][idx]
            positive = r["pos"].get() == "+"
            try:
                value = float(r["val"].get() or 0)
            except Exception:
                value = 0
            stats.append((slug, positive, value))
        if not stats:
            messagebox.showwarning("提示", "至少选一个词条"); return
        self.ra_state.set("分析中...")
        def work():
            slug = self._resolve_weapon_slug(wname, api.riven_weapons())
            if not slug:
                self.root.after(0, lambda: self.ra_state.set("没找到这个武器，换个写法试试"))
                return
            rtype = "rifle"
            for w in api.riven_weapons():
                if w.get("slug") == slug:
                    rtype = w.get("rivenType") or "rifle"
                    break
            import riven_analysis
            res = riven_analysis.analyze(rtype, stats)
            pref = None
            try:
                pos = [s[0] for s in stats if s[1]]
                negs = [s[0] for s in stats if not s[1]]
                pref = api.riven_price_ref(slug, pos, negs or None)
                if pref:
                    base = pref.get("buyout_med") or pref.get("buyout_min")
                    if base:
                        factor = 1.0 if pref.get("basis") == "exact" else 0.85
                        if negs:
                            import riven_analysis as _ra
                            bad = [n for n in negs if n not in _ra.DUMP]
                            if bad:
                                factor *= 0.7
                        pref["recommend"] = max(1, int(round(base * factor)))
            except Exception:
                pass
            self.root.after(0, lambda: self._show_riven_analysis(slug, rtype, res, pref))
        threading.Thread(target=work, daemon=True).start()

    # ---------- 紫卡截图识别 ----------
    def do_riven_shot(self):
        self.root.iconify()
        self.status.set("1 秒后自动截图，请把紫卡详情保持显示在屏幕上")
        self.root.after(900, self._riven_capture)

    def _riven_capture(self):
        self.status.set("正在截图...")
        def work():
            img = batch.capture_game()
            self.root.after(0, lambda: self._riven_select(img))
        threading.Thread(target=work, daemon=True).start()

    def _riven_select(self, img):
        self.root.deiconify()
        self.root.lift()
        if img is None:
            self.status.set("没找到 Warframe 窗口（请先开游戏）"); return
        region = select_region(img)
        if region is None:
            self.status.set("已取消框选"); return
        x1, y1, x2, y2 = region
        self._riven_ocr(img.crop((x1, y1, x2, y2)))

    def do_riven_clip(self):
        try:
            from PIL import ImageGrab
            img = ImageGrab.grabclipboard()
        except Exception:
            img = None
        if img is None or not hasattr(img, "crop"):
            messagebox.showinfo("提示", "剪贴板里没有图片\n先用 Win+Shift+S 截图，再点这里")
            return
        self._riven_ocr(img.convert("RGB"))

    def do_riven_file(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(title="选择紫卡截图",
                                       filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp")])
        if not p:
            return
        try:
            from PIL import Image
            img = Image.open(p).convert("RGB")
        except Exception as e:
            messagebox.showerror("错误", f"打不开图片：{e}"); return
        self._riven_ocr(img)

    def _riven_ocr(self, img):
        self.ra_state.set("识别中...（首次加载 OCR 约几秒）")
        def work():
            try:
                import riven_ocr
                res = riven_ocr.parse(img)
            except Exception as e:
                res = {"error": str(e)[:100]}
            self.root.after(0, lambda: self._apply_riven_ocr(res))
        threading.Thread(target=work, daemon=True).start()

    def _apply_riven_ocr(self, res):
        if res.get("error"):
            self.ra_state.set("识别失败：" + res["error"])
            return
        wp = res.get("weapon")
        stats = res.get("stats") or []
        if not stats:
            self.ra_state.set("没识别到词条（截图太糊/框选不对？）")
            return
        for r in self.ra_rows:
            r["cb"].set("")
            r["pos"].set("+")
            r["val"].delete(0, "end")
        for i, s in enumerate(stats[:4]):
            r = self.ra_rows[i]
            idx = None
            for j, (zh, slug) in enumerate(r["names"]):
                if slug == s["slug"]:
                    idx = j; break
            if idx is None:
                for j, (zh, slug) in enumerate(r["names"]):
                    if zh == s["zh"]:
                        idx = j; break
            if idx is None:
                continue
            r["cb"].current(idx)
            r["pos"].set("+" if s["positive"] else "-")
            r["val"].insert(0, ("%g" % s["value"]))
        if wp:
            self.ra_entry.delete(0, "end")
            self.ra_entry.insert(0, wp["zh"])
        mr = res.get("mr")
        self._last_riven_name = res.get("riven_name")
        self.ra_state.set(
            f"已识别：{wp['zh'] if wp else '?'}"
            + (f" · 段位{mr}" if mr else "")
            + f" · {len(stats)} 个词条")
        if wp and stats:
            self.do_riven_analyze()

    def _show_riven_analysis(self, slug, rtype, res, pref=None):
        # 武器中英文名
        zh_name = en_name = slug
        try:
            for w in api.riven_weapons():
                if w.get("slug") == slug:
                    zh_name = api.weapon_name(w, "zh-hans") or slug
                    en_name = api.weapon_name(w, "en") or slug
                    break
        except Exception:
            pass
        TYPE_ZH = {"rifle": "步枪", "shotgun": "霰弹枪", "pistol": "手枪",
                   "melee": "近战", "archgun": "档案枪"}
        type_zh = TYPE_ZH.get(rtype, rtype)
        # 市场评级（玩家买不买账，看这个）
        try:
            rating, rcolor, rtip, pct, rbase = api.riven_market_rating(pref or {})
        except Exception:
            rating, rcolor, rtip, pct, rbase = ("未知", "#6b7280", "没有行情数据", None, None)
        state = f"{zh_name} · 市场评级 {rating}"
        if pct is not None:
            state += f"（超过 {pct:.0f}% 在售）"
        self.ra_state.set(state)
        amap = {}
        try:
            for a in api.riven_attributes():
                amap[a.get("slug")] = api.weapon_name(a)
        except Exception:
            pass
        if not hasattr(self, "ra_cols"):
            return
        for col in self.ra_cols:
            for w in col.winfo_children():
                w.destroy()

        def put(col, text, color="#1f2937", bold=False, size=9, wrap=205):
            tk.Label(col, text=text, bg="#ffffff", fg=color, anchor="w",
                     justify="left", wraplength=wrap,
                     font=("Microsoft YaHei UI", size, "bold" if bold else "normal")
                     ).pack(anchor="w", pady=0)

        def head(col, text):
            tk.Label(col, text=text, bg="#ffffff", fg="#1d6fa5", anchor="w",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 1))

        # ===== 第一列：基本信息 + 市场评级 =====
        c0 = self.ra_cols[0]
        head(c0, "基本信息")
        if getattr(self, "_last_riven_name", None):
            put(c0, f"紫卡名：{self._last_riven_name}")
        put(c0, f"武器：{zh_name}（{en_name}）")
        put(c0, f"类型：{type_zh}")
        head(c0, "市场评级（玩家买账程度）")
        put(c0, rating, rcolor, True, 16)
        if pct is not None:
            put(c0, rtip, "#374151", size=8)
            put(c0, f"参考价 {rbase}p", "#374151", size=8)
        else:
            put(c0, rtip, "#9ca3af", size=8)

        # ===== 第二列：词条参考（辅助） =====
        c1 = self.ra_cols[1]
        head(c1, "词条参考（辅助，不决定评级）")
        for s2, txt, sc in res["detail"]:
            color = "#16a34a" if sc > 0 else ("#dc2626" if sc < 0 else "#6b7280")
            put(c1, f"{amap.get(s2, s2)}：{txt}（{sc:+.1f}）", color)
        put(c1, f"词条总分 {res['score']} · {res['rating']}", "#9ca3af", size=8)
        head(c1, "热门正面词条")
        put(c1, "、".join(amap.get(p, p) for p in res["popular"]) or "—", size=8)

        # ===== 第三列：理想负面 + 白金参考 + 分析逻辑 =====
        c2 = self.ra_cols[2]
        head(c2, "理想负面词条")
        if res.get("popular_negative"):
            put(c2, "、".join(amap.get(p, p) for p in res["popular_negative"]), wrap=205, size=8)
        else:
            put(c2, "—", size=8)
        head(c2, "白金参考")
        if pref:
            basis = pref.get("basis")
            if basis == "exact":
                put(c2, f"同武器+同词条+同负面（{pref['n']} 条）", "#6b7280", size=8)
            elif basis == "pos_only":
                put(c2, f"同武器+同词条，负面不同（{pref['n']} 条）", "#6b7280", size=8)
            else:
                put(c2, f"无同词条，同武器相似紫卡（{pref['n']} 条）", "#6b7280", size=8)
            if pref.get("recommend"):
                put(c2, f"推荐售价：{pref['recommend']}p", "#16a34a", True, 13)
            if pref.get("n_direct"):
                put(c2, f"在售区间：{pref['buyout_min']}p ~ {pref['buyout_max']}p", "#374151", size=8)
                put(c2, f"中位价：{pref['buyout_med']}p", "#374151", size=8)
            if pref.get("weapon_med"):
                put(c2, f"该武器紫卡中位价：{pref['weapon_med']}p（{pref.get('weapon_n', 0)} 条样本）",
                    "#374151", size=8)
            if basis != "exact":
                put(c2, "⚠ 无完全同词条，按相似行情估算", "#dc2626", size=8)
        else:
            put(c2, "暂无该武器紫卡在售数据", "#9ca3af", size=8)
        head(c2, "分析逻辑")
        put(c2, "① 搜同武器紫卡在售行情（warframe.market 拍卖）", "#6b7280", size=8)
        put(c2, "② 优先同正面+同负面词条，不够再放宽到同正面/同武器", "#6b7280", size=8)
        put(c2, "③ 取一口价中位数作为这张卡的参考价", "#6b7280", size=8)
        put(c2, "④ 看参考价超过该武器多少比例的在售紫卡 → 评级", "#6b7280", size=8)
        put(c2, "⑤ ≥97% 顶级 / ≥85% 高端 / ≥60% 中上 / ≥30% 普通 / 其余冷门", "#6b7280", size=8)

    # ---------- 商人 ----------
    # ---------- 百科 ----------
    def build_wiki_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f)
        top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="搜物品：").pack(side="left")
        self.wiki_entry = ttk.Entry(top, width=34)
        self.wiki_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.wiki_entry.bind("<Return>", lambda e: self.do_wiki_search())
        self.wiki_entry.bind("<KeyRelease>", self._on_wiki_typing)
        self.wiki_entry.bind("<Down>", lambda e: self._focus_wiki_suggest())
        ttk.Button(top, text="搜索", command=self.do_wiki_search,
                   style="Accent.TButton", width=8).pack(side="left")
        tk.Label(f, text="中英文 / 部分名字都行（战甲、武器、Mod、赋能、资源、遗物…）",
                 bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10)
        # 遗物查询独立入口
        rrow = ttk.Frame(f)
        rrow.pack(fill="x", padx=10, pady=(4, 0))
        ttk.Label(rrow, text="遗物查询：").pack(side="left")
        self.relic_entry = ttk.Entry(rrow, width=30)
        self.relic_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.relic_entry.bind("<Return>", lambda e: self.do_relic_query())
        self.relic_entry.bind("<KeyRelease>", self._on_relic_typing)
        self.relic_entry.bind("<Down>", lambda e: self._focus_relic_suggest())
        ttk.Button(rrow, text="查遗物 / 查部件", command=self.do_relic_query,
                   width=16).pack(side="left")
        tk.Label(f, text="输入部件名（如 迅发电浆炮 Prime 枪管）→ 查它在哪个遗物；输入遗物名（如 后纪 B1）→ 查掉落内容和获取地点",
                 bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10)
        # 遗物查询联想（默认隐藏）
        self.relic_suggest_frame = ttk.Frame(f)
        self.relic_suggest_list = tk.Listbox(self.relic_suggest_frame, height=6,
                                             font=("Microsoft YaHei UI", 9),
                                             activestyle="none", exportselection=False)
        self.relic_suggest_list.pack(fill="x", padx=10)
        self.relic_suggest_list.bind("<<ListboxSelect>>", self._on_relic_suggest_pick)
        self.relic_suggest_list.bind("<Return>", self._on_relic_suggest_pick)
        self.relic_suggest_list.bind("<Escape>", lambda e: self.relic_suggest_frame.pack_forget())
        self._relic_suggest_cands = []
        self._relic_suggest_after = None
        # 联想法
        self.wiki_suggest_frame = ttk.Frame(f)
        self.wiki_suggest_list = tk.Listbox(self.wiki_suggest_frame, height=6,
                                            font=("Microsoft YaHei UI", 9),
                                            activestyle="none", exportselection=False)
        self.wiki_suggest_list.pack(fill="x", padx=10)
        self.wiki_suggest_list.bind("<<ListboxSelect>>", self._on_wiki_suggest_pick)
        self.wiki_suggest_list.bind("<Return>", self._on_wiki_suggest_pick)
        self.wiki_suggest_list.bind("<Escape>", lambda e: self.wiki_suggest_frame.pack_forget())
        self._wiki_cands = []
        self._wiki_suggest_val = None
        # 详情区
        self.wiki_recent_frame = ttk.Frame(f)
        self.wiki_recent_frame.pack(fill="x", padx=10)
        self._recent_show(self.wiki_recent_frame, "recent_wiki", self._wiki_from_recent)
        self.wiki_entry.bind("<Escape>", lambda e: (self.wiki_entry.delete(0, "end"),
                                                    self.wiki_suggest_frame.pack_forget()))
        frame = ttk.Frame(f)
        frame.pack(fill="both", expand=True, padx=10, pady=(6, 8))
        self._wiki_detail_frame = frame
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.wiki_inner = ttk.Frame(canvas)
        self.wiki_inner.bind("<Configure>",
                             lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_w = canvas.create_window((0, 0), window=self.wiki_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_w: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._wiki_canvas = canvas
        self.root.after(600, lambda: self._wiki_hint())
        return f

    def _wiki_hint(self):
        tk.Label(self.wiki_inner, text="输入物品名开始查询百科", bg="#f5f6f8",
                 fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")

    def _on_wiki_typing(self, e):
        if e.keysym in ("Return", "Up", "Down", "Escape", "Tab"):
            return
        q = self.wiki_entry.get().strip()
        if not q:
            self.wiki_suggest_frame.pack_forget()
            return

        def work():
            try:
                cands = wikilib.search(q, 8)
            except Exception:
                cands = []
            self.root.after(0, lambda: self._show_wiki_suggest(cands))
        threading.Thread(target=work, daemon=True).start()

    def _show_wiki_suggest(self, cands):
        self._wiki_cands = cands
        self.wiki_suggest_list.delete(0, "end")
        for it in cands:
            self.wiki_suggest_list.insert("end", wikilib.display_name(it))
        if cands:
            try:
                self.wiki_suggest_frame.pack(fill="x", before=self._wiki_detail_frame)
            except Exception:
                self.wiki_suggest_frame.pack(fill="x")
        else:
            self.wiki_suggest_frame.pack_forget()

    def _focus_wiki_suggest(self):
        if self._wiki_cands:
            self.wiki_suggest_list.focus_set()
            self.wiki_suggest_list.selection_clear(0, "end")
            self.wiki_suggest_list.selection_set(0)
            self.wiki_suggest_list.activate(0)
        return "break"

    def _on_wiki_suggest_pick(self, e=None):
        sel = self.wiki_suggest_list.curselection()
        if not sel or not self._wiki_cands:
            return
        it = self._wiki_cands[sel[0]]
        self.wiki_entry.delete(0, "end")
        self.wiki_entry.insert(0, wikilib.display_name(it))
        self.wiki_suggest_frame.pack_forget()
        self._render_wiki(it)

    def do_wiki_search(self):
        q = self.wiki_entry.get().strip()
        if not q:
            return
        self.wiki_suggest_frame.pack_forget()
        self._recent_add("recent_wiki", q)
        try:
            self._recent_show(self.wiki_recent_frame, "recent_wiki", self._wiki_from_recent)
        except Exception:
            pass

        def work():
            try:
                cands = wikilib.search(q, 1)
            except Exception:
                cands = []
            self.root.after(0, lambda: self._render_wiki(cands[0] if cands else None))
        threading.Thread(target=work, daemon=True).start()

    def _wiki_from_recent(self, term):
        self.wiki_entry.delete(0, "end")
        self.wiki_entry.insert(0, term)
        self.do_wiki_search()

    def _render_wiki(self, it):
        for w in self.wiki_inner.winfo_children():
            w.destroy()
        if not it:
            tk.Label(self.wiki_inner, text="没找到这个物品", bg="#f5f6f8",
                     fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        if it.get("is_relic"):
            self._render_relic(it.get("base"))
            return
        if it.get("c") == "Relics":
            # 数据里的遗物条目（如 Axi B1 Exceptional）→ 基础名
            nm = it.get("n") or ""
            base = nm
            for q in ("Intact", "Exceptional", "Flawless", "Radiant"):
                if nm.endswith(" " + q):
                    base = nm[: -len(q) - 1]
                    break
            self._render_relic(base)
            return
        # 标题
        head = tk.Frame(self.wiki_inner, bg="#f5f6f8")
        head.pack(fill="x", pady=(2, 6))
        tk.Label(head, text=it.get("z") or it.get("n") or "?", bg="#f5f6f8",
                 fg="#1f2937", font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        sub = it.get("n") or ""
        cat = wikilib.cat_zh(it.get("c"))
        typ = it.get("t") or ""
        info = " · ".join(x for x in [cat, typ, sub] if x)
        tk.Label(head, text=info, bg="#f5f6f8", fg="#6b7280",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        # 基本信息
        def section(title):
            b = tk.Frame(self.wiki_inner, bg="#ffffff", highlightthickness=1,
                         highlightbackground="#e5e7eb")
            b.pack(fill="x", pady=4, padx=2)
            tk.Label(b, text=title, bg="#ffffff", fg="#1d6fa5",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(6, 2))
            body = tk.Frame(b, bg="#ffffff")
            body.pack(fill="x", padx=10, pady=(0, 8))
            return body

        def kv(body, k, v):
            row = tk.Frame(body, bg="#ffffff")
            row.pack(fill="x")
            row.columnconfigure(1, weight=1)
            tk.Label(row, text=k, bg="#ffffff", fg="#6b7280", width=8, anchor="w",
                     font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
            tk.Label(row, text=str(v), bg="#ffffff", fg="#1f2937", anchor="w", justify="left",
                     wraplength=560, font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w")

        b = section("基本信息")
        mreq = it.get("m")
        if mreq is not None:
            kv(b, "段位要求", mreq)
        kv(b, "可交易", "是" if it.get("tr") else "否")
        if it.get("dc"):
            kv(b, "杜卡德价值", it["dc"])
        # 属性
        st = it.get("s") or {}
        if st:
            b2 = section("属性 / 效果")
            for k, v in st.items():
                kv(b2, k, v)
        # 描述
        if it.get("d"):
            b3 = section("说明")
            tk.Label(b3, text=it["d"], bg="#ffffff", fg="#374151", anchor="w",
                     justify="left", wraplength=680,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        # 掉落
        dr = it.get("dr") or []
        if dr:
            b4 = section(f"获取途径（{len(dr)} 条）")
            for loc, ch in dr[:10]:
                row = tk.Frame(b4, bg="#ffffff")
                row.pack(fill="x")
                row.columnconfigure(0, weight=1)
                tk.Label(row, text=str(loc), bg="#ffffff", fg="#374151", anchor="w",
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=0, sticky="w")
                if ch is not None:
                    tk.Label(row, text=f"{ch}%", bg="#ffffff", fg="#9ca3af",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e")
        # 遗物来源
        try:
            _rel = relics.for_item(it.get("n") or "")
        except Exception:
            _rel = []
        if _rel:
            b6 = section(f"遗物来源（{len(_rel)} 个遗物）")
            for rl in _rel:
                row = tk.Frame(b6, bg="#ffffff")
                row.pack(fill="x", pady=1)
                row.columnconfigure(1, weight=1)
                rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(rl.get("rarity"), rl.get("rarity") or "")
                tk.Label(row, text=rl["zh"], bg="#ffffff", fg="#1f2937", anchor="w",
                         width=14, font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
                info = f"{rar} {rl.get('chance')}%"
                if rl.get("vaulted"):
                    info += " · 已绝版"
                tk.Label(row, text=info, bg="#ffffff",
                         fg="#dc2626" if rl.get("vaulted") else "#15803d", anchor="w",
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")
                if rl.get("where"):
                    w = rl["where"][0]
                    loc = f"{w.get('planet','')} {w.get('node','')} {w.get('mode','')} {w.get('rotation','')}轮".strip()
                    tk.Label(row, text=loc, bg="#ffffff", fg="#6b7280", anchor="w",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
            tk.Label(b6, text="点「遗物」名字可看该遗物的完整掉落和获取地点（在搜索框直接搜遗物名也可以）",
                     bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 7)).pack(anchor="w", pady=(3, 0))

        # 制作材料
        cp = it.get("cp") or []
        if cp:
            b5 = section("制作材料")
            for name, cnt in cp:
                kv(b5, "", f"{name}  ×{cnt}" if cnt else name)
        # 操作按钮
        btns = tk.Frame(self.wiki_inner, bg="#f5f6f8")
        btns.pack(fill="x", pady=(6, 2))
        nm_for_price = it.get("z") or it.get("n")
        ttk.Button(btns, text="查价", command=lambda: self._wiki_to_price(nm_for_price)).pack(
            side="left", padx=(0, 6))
        if it.get("w"):
            def open_wiki(url=it["w"]):
                import webbrowser
                webbrowser.open(url)
            ttk.Button(btns, text="打开英文 Wiki", command=open_wiki).pack(side="left")
        _huiji = wikilib.huiji_url(it)
        if _huiji:
            def open_huiji(url=_huiji):
                import webbrowser
                webbrowser.open(url)
            ttk.Button(btns, text="打开中文 Wiki", command=open_huiji).pack(side="left", padx=(6, 0))

    def _on_relic_typing(self, e):
        if getattr(e, "keysym", "") in ("Return", "Up", "Down", "Escape", "Tab"):
            return
        q = self.relic_entry.get().strip()
        if not q:
            self.relic_suggest_frame.pack_forget()
            return
        # 防抖：200ms 后再查询，避免打字卡顿
        if self._relic_suggest_after:
            try:
                self.root.after_cancel(self._relic_suggest_after)
            except Exception:
                pass

        def work():
            cands = []
            try:
                for en, zh, _ in relics.search_item(q, 5):
                    cands.append((f"{zh}  ｜  {en}  （部件）", zh))
            except Exception:
                pass
            try:
                for base, rec in relics.search(q, 5):
                    zh = rec.get("zh") or base
                    if zh != base:
                        cands.append((f"{zh}  ｜  {base}  （遗物）", zh))
                    else:
                        cands.append((f"{base}  （遗物）", base))
            except Exception:
                pass
            self.root.after(0, lambda: self._show_relic_suggest(cands))

        self._relic_suggest_after = self.root.after(200, lambda: threading.Thread(
            target=work, daemon=True).start())

    def _show_relic_suggest(self, cands):
        self._relic_suggest_cands = cands
        self.relic_suggest_list.delete(0, "end")
        for label, _ in cands:
            self.relic_suggest_list.insert("end", label)
        if cands:
            try:
                self.relic_suggest_frame.pack(fill="x", before=self.wiki_suggest_frame.master)
            except Exception:
                try:
                    self.relic_suggest_frame.pack(fill="x")
                except Exception:
                    pass
        else:
            self.relic_suggest_frame.pack_forget()

    def _focus_relic_suggest(self):
        if self._relic_suggest_cands:
            self.relic_suggest_list.focus_set()
            self.relic_suggest_list.selection_clear(0, "end")
            self.relic_suggest_list.selection_set(0)
            self.relic_suggest_list.activate(0)
        return "break"

    def _on_relic_suggest_pick(self, e=None):
        sel = self.relic_suggest_list.curselection()
        if not sel or not self._relic_suggest_cands:
            return
        _, query = self._relic_suggest_cands[sel[0]]
        self.relic_entry.delete(0, "end")
        self.relic_entry.insert(0, query)
        self.relic_suggest_frame.pack_forget()
        self.do_relic_query()

    def do_relic_query(self):
        q = self.relic_entry.get().strip()
        if not q:
            return

        def work():
            hits = []
            try:
                hits = relics.search_item(q, 6)
            except Exception:
                pass
            rels = []
            try:
                rels = relics.search(q, 6)
            except Exception:
                pass
            self.root.after(0, lambda: self._render_relic_query(q, hits, rels))
        threading.Thread(target=work, daemon=True).start()

    def _render_relic_query(self, q, item_hits, relic_hits):
        for w in self.wiki_inner.winfo_children():
            w.destroy()
        tk.Label(self.wiki_inner, text=f"遗物查询：{q}", bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(2, 6))
        if not item_hits and not relic_hits:
            tk.Label(self.wiki_inner, text="没找到相关部件或遗物", bg="#f5f6f8",
                     fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        # 部件 → 遗物
        for en, zh, rels in item_hits:
            box = tk.Frame(self.wiki_inner, bg="#ffffff", highlightthickness=1,
                           highlightbackground="#e5e7eb")
            box.pack(fill="x", pady=4, padx=2)
            tk.Label(box, text=f"{zh}", bg="#ffffff", fg="#1f2937",
                     font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=10, pady=(6, 0))
            tk.Label(box, text=en, bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10)
            body = tk.Frame(box, bg="#ffffff")
            body.pack(fill="x", padx=10, pady=(4, 8))
            if not rels:
                tk.Label(body, text="没有遗物记录", bg="#ffffff", fg="#9ca3af",
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w")
                continue
            for rl in rels:
                row = tk.Frame(body, bg="#ffffff")
                row.pack(fill="x", pady=1)
                row.columnconfigure(1, weight=1)
                rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(rl.get("rarity"), rl.get("rarity") or "")
                tk.Label(row, text=rl["zh"], bg="#ffffff", fg="#1f2937", width=14, anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
                tag = f"{rar} {rl.get('chance')}%"
                if rl.get("vaulted"):
                    tag += " · 已绝版"
                tk.Label(row, text=tag, bg="#ffffff",
                         fg="#dc2626" if rl.get("vaulted") else "#15803d", anchor="w",
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")
                if rl.get("where"):
                    w = rl["where"][0]
                    loc = f"{w.get('planet','')} {w.get('node','')} {w.get('mode','')} {w.get('rotation','')}轮"
                    tk.Label(row, text=loc, bg="#ffffff", fg="#6b7280", anchor="w",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
        # 遗物名 → 直接显示遗物详情
        for base, rec in relic_hits:
            self._render_relic(base)
            break

    def _render_relic(self, base):
        """渲染遗物详情：掉落内容 + 获取地点"""
        rv = relics.relic_view(base)
        if not rv:
            tk.Label(self.wiki_inner, text="没找到这个遗物", bg="#f5f6f8",
                     fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        head = tk.Frame(self.wiki_inner, bg="#f5f6f8")
        head.pack(fill="x", pady=(2, 6))
        tk.Label(head, text=rv["zh"], bg="#f5f6f8", fg="#1f2937",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        tk.Label(head, text=f"{base} · {'已绝版' if rv['vaulted'] else '可获取'}",
                 bg="#f5f6f8", fg="#dc2626" if rv["vaulted"] else "#15803d",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        def section(title):
            b = tk.Frame(self.wiki_inner, bg="#ffffff", highlightthickness=1,
                         highlightbackground="#e5e7eb")
            b.pack(fill="x", pady=4, padx=2)
            tk.Label(b, text=title, bg="#ffffff", fg="#1d6fa5",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(6, 2))
            body = tk.Frame(b, bg="#ffffff")
            body.pack(fill="x", padx=10, pady=(0, 8))
            return body

        # 获取地点
        b = section(f"获取地点（{len(rv['where'])} 处）")
        if rv["where"]:
            for w in rv["where"][:15]:
                row = tk.Frame(b, bg="#ffffff")
                row.pack(fill="x")
                loc = f"{w.get('planet','')} · {w.get('node','')}（{w.get('mode','')}）{w.get('rotation','')}轮"
                tk.Label(row, text=loc, bg="#ffffff", fg="#374151", anchor="w",
                         font=("Microsoft YaHei UI", 9)).pack(side="left")
                if w.get("chance") is not None:
                    tk.Label(row, text=f"  {w['chance']}%", bg="#ffffff", fg="#9ca3af",
                             font=("Microsoft YaHei UI", 8)).pack(side="left")
        else:
            tk.Label(b, text="官方掉落表未收录该遗物的任务掉落（已绝版）。具体兑换路径见下方「兑换途径」。",
                     bg="#ffffff", fg="#9ca3af", wraplength=680, justify="left",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # 兑换途径
        bx = section("兑换途径")
        rows = []
        varzia_row = tk.Frame(bx, bg="#ffffff")
        varzia_row.pack(fill="x", pady=1)
        varzia_row.columnconfigure(1, weight=1)
        tk.Label(varzia_row, text="瓦齐娅（Prime 重生）", bg="#ffffff", fg="#1f2937",
                 anchor="w", width=20,
                 font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
        varzia_lbl = tk.Label(varzia_row, text="查询中…", bg="#ffffff", fg="#9ca3af",
                              anchor="w", font=("Microsoft YaHei UI", 8))
        varzia_lbl.grid(row=0, column=1, sticky="w")

        def set_varzia(text, color):
            try:
                varzia_lbl.config(text=text, fg=color)
            except Exception:
                pass

        note_lbl = tk.Label(bx, text="", bg="#ffffff", fg="#6b7280", wraplength=680,
                            justify="left", font=("Microsoft YaHei UI", 8))
        note_lbl.pack(anchor="w", pady=(4, 0))
        for name, how in [
            ("集团遗物包", "随机遗物（声望购买，不能指定）"),
            ("游戏内商城", "随机遗物（白金购买，不能指定）"),
            ("卡图拉斯特（佩里塔）", "用切割之刃声望购买遗物（不能指定）"),
            ("玩家交易", "遗物可与其他玩家交易"),
        ]:
            r0 = tk.Frame(bx, bg="#ffffff")
            r0.pack(fill="x", pady=1)
            r0.columnconfigure(1, weight=1)
            tk.Label(r0, text=name, bg="#ffffff", fg="#1f2937", anchor="w", width=20,
                     font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
            tk.Label(r0, text=how, bg="#ffffff", fg="#6b7280", anchor="w",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")

        def varzia_work():
            try:
                import relic_exchange
                info = relic_exchange.exchange_info(base, rv.get("vaulted", True))
            except Exception:
                info = {"varzia": False}
            if info.get("varzia"):
                self.root.after(0, lambda: set_varzia(
                    "✓ 当前轮换中 → 可用精华兑换该遗物", "#15803d"))
            else:
                self.root.after(0, lambda: set_varzia(
                    "无（不在本次轮换；只有对应 Prime 进入轮换时才能兑换）", "#b91c1c"))
            _note = info.get("note") or ""
            if _note:
                self.root.after(0, lambda: note_lbl.config(text=_note))
        threading.Thread(target=varzia_work, daemon=True).start()

        # 掉落内容
        rw = rv["rewards"] or []
        b2 = section(f"掉落内容（{len(rw)} 件）")
        if not rw:
            tk.Label(b2, text="该遗物掉落数据暂缺（新遗物）", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        for x in rw:
            row = tk.Frame(b2, bg="#ffffff")
            row.pack(fill="x", pady=1)
            rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(x.get("rarity"), x.get("rarity") or "")
            color = "#dc2626" if x.get("rarity") == "Rare" else ("#a16207" if x.get("rarity") == "Uncommon" else "#6b7280")
            tk.Label(row, text=f"{rar} {x.get('chance')}%", bg="#ffffff", fg=color, width=10, anchor="w",
                     font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
            tk.Label(row, text=x.get("item") or "", bg="#ffffff", fg="#1f2937", anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")

    def _wiki_to_price(self, name):
        for i, b in enumerate(self.nav_buttons):
            if b.cget("text") == "查价":
                self.switch_tab(i)
                break
        self.price_entry.delete(0, "end")
        self.price_entry.insert(0, name or "")
        self.do_price()

    def build_vendor_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新商人", command=self.do_vendor_refresh,
                   style="Accent.TButton").pack(side="left")
        ttk.Button(bar, text="更新全部数据", command=self.do_update_data).pack(side="left", padx=6)
        self.auto_update_var = tk.BooleanVar(
            value=bool(int(self.settings.get("auto_update_days", 7) or 0)))
        tk.Checkbutton(bar, text="自动更新（每 7 天）", variable=self.auto_update_var,
                       command=self._save_auto_update, bg="#f5f6f8", fg="#374151",
                       activebackground="#f5f6f8",
                       font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(2, 6))
        self.vendor_state = tk.StringVar(value="自动加载中…（查市场价约需 10 秒）")
        self.root.after(1200, self.do_vendor_refresh)
        tk.Label(bar, textvariable=self.vendor_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.vendor_inner = ttk.Frame(canvas)
        self.vendor_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_v = canvas.create_window((0, 0), window=self.vendor_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_v: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    def _save_auto_update(self):
        try:
            self.settings["auto_update_days"] = 7 if self.auto_update_var.get() else 0
            config.save_settings(self.settings)
        except Exception:
            pass

    def reset_data_caches(self):
        """数据更新后清空各模块内存缓存，让新数据生效"""
        try:
            import wiki as _w
            _w._DATA = None
            _w._INDEX = None
        except Exception:
            pass
        try:
            import relics as _rl
            _rl._DATA = None
            _rl._ZH = None
        except Exception:
            pass
        try:
            import bounty as _b
            _b._BOUNTY = None
        except Exception:
            pass
        try:
            import world as _wd
            _wd.reset_cache()
        except Exception:
            pass
        try:
            import relic_exchange as _re
            _re._VARZIA = {"ts": 0, "relics": set()}
        except Exception:
            pass

    def do_update_data(self):
        self.vendor_state.set("正在更新文库数据（中文名/百科/遗物/赏金/节点）…")

        def prog(msg):
            self.root.after(0, lambda m=msg: self.vendor_state.set(m))

        def work():
            try:
                res = databuild.update_all_data(progress=prog)
                self.reset_data_caches()
                ok = sum(1 for v in res.values() if v)
                msg = f"文库更新完成：{ok}/{len(res)} 项成功"
                self.root.after(0, lambda: self.vendor_state.set(msg))
                config.log.info(msg + " " + str(res))
            except Exception as e:
                _msg = str(e)[:120]
                self.root.after(0, lambda: self.vendor_state.set(f"更新失败：{_msg}"))
        threading.Thread(target=work, daemon=True).start()

    def _auto_update_check(self):
        """启动时检查文库数据新鲜度，过期自动更新"""
        try:
            days = int(self.settings.get("auto_update_days", 7) or 0)
        except Exception:
            days = 7
        if days <= 0:
            return
        try:
            age = databuild.data_age_days()
        except Exception:
            return
        if age <= days:
            return
        self.root.after(0, lambda: self.status.set("文库数据较旧，正在后台自动更新…"))

        def work():
            try:
                res = databuild.update_all_data(progress=lambda m: None)
                self.reset_data_caches()
                ok = sum(1 for v in res.values() if v)
                self.root.after(0, lambda: self.status.set(f"文库已自动更新（{ok}/{len(res)} 项）"))
                config.log.info(f"自动更新文库: {res}")
            except Exception as e:
                self.root.after(0, lambda: self.status.set(
                    f"文库自动更新失败（可手动更新）：{str(e)[:40]}"))
        threading.Thread(target=work, daemon=True).start()

    def do_vendor_refresh(self):
        self.vendor_state.set("加载中…（查市场价约 10 秒）")
        def work():
            try:
                import vendors
                data = vendors.fetch(with_price=True)
            except Exception as e:
                data = {"error": str(e)[:120]}
            self.root.after(0, lambda: self._show_vendors(data))
        threading.Thread(target=work, daemon=True).start()

    def _vendor_row(self, parent, name, cost, market, judge, color):
        row = tk.Frame(parent, bg="#ffffff")
        row.pack(fill="x", pady=1)
        row.columnconfigure(0, weight=1)
        tk.Label(row, text=name, bg="#ffffff", fg="#1f2937", anchor="w",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
        tk.Label(row, text=cost, bg="#ffffff", fg="#6b7280", width=16, anchor="e",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")
        tk.Label(row, text=market, bg="#ffffff", fg="#6b7280", width=12, anchor="e",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=2, sticky="e")
        tk.Label(row, text=judge, bg="#ffffff", fg=color, width=7, anchor="e",
                 font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=3, sticky="e")

    def _show_vendors(self, d):
        for w in self.vendor_inner.winfo_children():
            w.destroy()
        if d.get("error"):
            self.vendor_state.set("加载失败")
            tk.Label(self.vendor_inner, text="加载失败：" + d["error"], bg="#f5f6f8",
                     fg="#dc2626", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        self.vendor_state.set("已更新")

        def card(title, color="#1f2937"):
            outer = tk.Frame(self.vendor_inner, bg="#ffffff", highlightthickness=1,
                             highlightbackground="#e5e7eb")
            outer.pack(fill="x", pady=5, padx=2)
            head = tk.Frame(outer, bg="#ffffff")
            head.pack(fill="x", padx=12, pady=(7, 3))
            tk.Label(head, text=title, bg="#ffffff", fg=color,
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
            body = tk.Frame(outer, bg="#ffffff")
            body.pack(fill="x", padx=12, pady=(0, 8))
            return body

        def col_head(body, a="物品", b="商店价", c="市场价", d="建议"):
            row = tk.Frame(body, bg="#ffffff")
            row.pack(fill="x", pady=(0, 2))
            row.columnconfigure(0, weight=1)
            tk.Label(row, text=a, bg="#ffffff", fg="#9ca3af", anchor="w",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=0, sticky="w")
            tk.Label(row, text=b, bg="#ffffff", fg="#9ca3af", width=14, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e")
            tk.Label(row, text=c, bg="#ffffff", fg="#9ca3af", width=12, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
            tk.Label(row, text=d, bg="#ffffff", fg="#9ca3af", width=7, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=3, sticky="e")

        # 虚空商人
        baro = d.get("baro")
        if baro:
            if baro["status"] == "已到达":
                b = card(f"🌌  虚空商人（Baro）· 剩余 {baro['left']}", "#7c3aed")
                col_head(b)
                items = list(baro.get("items") or [])

                def _ratio(it):
                    mp = it.get("market")
                    dc = it.get("ducats") or 1
                    return (mp or 0) / max(1, dc)

                items.sort(key=lambda x: -_ratio(x))
                tk.Label(b, text="按「1 杜卡德换多少白金」从高到低排（越靠前越值得买）",
                         bg="#ffffff", fg="#9ca3af",
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 2))
                for it in items:
                    cost = f"{it.get('ducats')}杜卡德 + {it.get('credits')}信用"
                    mp = it.get("market")
                    ratio = f"{_ratio(it):.2f}p/杜卡德" if mp else ""
                    self._vendor_row(b, it.get("name") or "?",
                                     cost + (f"（{ratio}）" if ratio else ""),
                                     f"{mp}p" if mp else "—",
                                     it.get("judge") or "", it.get("color") or "#6b7280")
                if not baro.get("items"):
                    tk.Label(b, text="商品数据暂未刷新（等他到货后再刷）", bg="#ffffff",
                             fg="#9ca3af", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            else:
                b = card(f"🌌  虚空商人（Baro）· {baro['status']}（{baro['left']}后）", "#7c3aed")
                tk.Label(b, text="他还没到，到货后点「刷新商人」看本次商品和值得买的",
                         bg="#ffffff", fg="#9ca3af",
                         font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        else:
            b = card("🌌  虚空商人（Baro）", "#7c3aed")
            tk.Label(b, text="暂无数据", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # Darvo
        dv = d.get("darvo")
        b = card("🛒  Darvo 每日特惠", "#0891b2")
        if dv:
            col_head(b, c="市场价")
            cost = f"{dv.get('original')}→{dv.get('sale')}p (-{dv.get('discount')}%)"
            mp = dv.get("market")
            self._vendor_row(b, dv.get("name") or "?", cost,
                             f"{mp}p" if mp else "—",
                             dv.get("judge") or "", dv.get("color") or "#6b7280")
            tk.Label(b, text=f"剩余 {dv.get('left')}", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 0))
        else:
            tk.Label(b, text="暂无每日特惠", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # 言录使（Teshin）钢铁之路
        tz = d.get("teshin")
        if tz:
            b = card(f"🗡  泰辛（Teshin）· 钢铁之路 · 钢铁精华 · 剩余 {tz['left']}", "#dc2626")
            cur = tz.get("current") or {}
            crow = tk.Frame(b, bg="#ffffff")
            crow.pack(fill="x", pady=2)
            crow.columnconfigure(0, weight=1)
            tk.Label(crow, text="本周轮换：" + (cur.get("name") or "?"), bg="#ffffff",
                     fg="#dc2626", font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
            tk.Label(crow, text=f"{cur.get('cost')} 钢铁精华", bg="#ffffff", fg="#6b7280",
                     font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")
            tk.Label(b, text="常驻商品：", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(6, 2))
            for it in tz.get("evergreen") or []:
                r2 = tk.Frame(b, bg="#ffffff")
                r2.pack(fill="x")
                r2.columnconfigure(0, weight=1)
                tk.Label(r2, text=it.get("name") or "?", bg="#ffffff", fg="#374151",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                tk.Label(r2, text=f"{it.get('cost')} 精华", bg="#ffffff", fg="#6b7280",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")

        # 言录使（Acrithis，苦栓商店）
        ac = d.get("acrithis")
        if ac:
            b = card("📖  言录使（Acrithis）· 苦栓商店", "#0891b2")
            tk.Label(b, text=f"本周轮换（记录于 {ac['observed']}，每周一 0:00 UTC 刷新）",
                     bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 2))
            for it in ac.get("current") or []:
                r = tk.Frame(b, bg="#ffffff")
                r.pack(fill="x")
                r.columnconfigure(0, weight=1)
                tk.Label(r, text=it["name"], bg="#ffffff", fg="#1f2937",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                tk.Label(r, text=f"{it['cost']} 苦栓", bg="#ffffff", fg="#6b7280",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")
            tk.Label(b, text="商品池（每周随机 5 件，货币：苦栓）", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(6, 2))
            for it in ac.get("pool") or []:
                r = tk.Frame(b, bg="#ffffff")
                r.pack(fill="x")
                r.columnconfigure(0, weight=1)
                tk.Label(r, text=it["name"], bg="#ffffff", fg="#374151",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                tk.Label(r, text=f"{it['cost']} 苦栓", bg="#ffffff", fg="#6b7280",
                         font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")

        # 瓦兹娅
        vz = d.get("varzia")
        b = card(f"🏛  瓦兹娅（Prime Vault）· 剩余 {vz['left']}" if vz else "🏛  瓦兹娅（Prime Vault）", "#f59e0b")
        if vz and vz.get("items"):
            def _vz_group(it):
                nm = it.get("name") or ""
                if "遗物" in nm:
                    return 0
                if "一套" in nm or "Prime" in nm and ("蓝图" in nm or "部件" in nm):
                    return 1
                if "包" in nm:
                    return 3
                return 2

            groups = {0: [], 1: [], 2: [], 3: []}
            for it in vz["items"]:
                groups[_vz_group(it)].append(it)
            titles = {0: "虚空遗物（精华）", 1: "Prime 战甲/武器", 2: "其他", 3: "礼包"}
            for g in (0, 1, 2, 3):
                if not groups[g]:
                    continue
                tk.Label(b, text=f"── {titles[g]} ──", bg="#ffffff", fg="#f59e0b",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(6, 2))
                for it in groups[g]:
                    row = tk.Frame(b, bg="#ffffff")
                    row.pack(fill="x", pady=1)
                    row.columnconfigure(0, weight=1)
                    tk.Label(row, text=it.get("name") or "?", bg="#ffffff", fg="#1f2937",
                             anchor="w", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                    _cur = it.get("currency") or "白金"
                    _pr = it.get("price")
                    _price_txt = f"{_pr} {_cur}" if _pr is not None else "-"
                    tk.Label(row, text=_price_txt, bg="#ffffff", fg="#6b7280",
                             anchor="e", font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")
        else:
            tk.Label(b, text="暂无商品", bg="#ffffff", fg="#9ca3af",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

    def _id2name(self):
        try:
            m = {}
            for v in matcher.load_items().values():
                if v[1]:
                    m[v[1]] = (v[3] if api.LANG == "en" else v[2]) or v[2] or v[3] or v[0]
            return m
        except Exception:
            return {}

    def do_refresh_orders(self):
        self.orders_state.set("加载中...")
        def work():
            orders = api.my_orders()
            names = self._id2name()
            self.root.after(0, lambda: self._show_orders(orders, names))
        threading.Thread(target=work, daemon=True).start()

    def _show_orders(self, orders, names):
        for w in self.orders_inner.winfo_children():
            w.destroy()
        if not orders:
            self.orders_state.set("暂无订单")
            return
        self.orders_state.set(f"共 {len(orders)} 个订单")
        for o in orders:
            row = ttk.Frame(self.orders_inner)
            row.pack(fill="x", pady=1)
            row.columnconfigure(1, weight=1)
            name = names.get(o.get("itemId"), o.get("itemId", "")[:10])
            kind = "出售" if o.get("type") == "sell" else "收购"
            ttk.Label(row, text=kind, width=4).grid(row=0, column=0, sticky="w")
            ttk.Label(row, text=name, anchor="w").grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=f"{o.get('platinum')} 白金 × {o.get('quantity')}",
                      width=16, anchor="w").grid(row=0, column=2, sticky="w")
            ttk.Button(row, text="改价", width=5,
                       command=lambda o=o: self._edit_price(o)).grid(row=0, column=3, padx=2)
            ttk.Button(row, text="已售", width=5,
                       command=lambda oid=o.get("id"): self._close_order(oid)).grid(row=0, column=4, padx=2)
            ttk.Button(row, text="删除", width=5,
                       command=lambda oid=o.get("id"): self._del_order(oid)).grid(row=0, column=5, padx=2)

    def _edit_price(self, o):
        from tkinter import simpledialog
        cur = o.get("platinum")
        new = simpledialog.askinteger("改价", f"当前 {cur} 白金，输入新价格：",
                                      initialvalue=cur, minvalue=1, parent=self.root)
        if not new or new == cur:
            return
        def work():
            ok, st = api.update_order(o.get("id"), new)
            self.root.after(0, lambda: (self.do_refresh_orders(),
                                        self.status.set(f"改价{'成功' if ok else '失败'}：{cur} → {new} 白金")))
        threading.Thread(target=work, daemon=True).start()

    def _close_order(self, oid):
        def work():
            ok, st = api.close_order(oid)
            self.root.after(0, lambda: (self.do_refresh_orders(),
                                        self.status.set("已标记为已售" if ok else f"失败：{st}")))
        threading.Thread(target=work, daemon=True).start()

    def _del_order(self, oid):
        def work():
            ok, st = api.delete_order(oid)
            def done():
                config.log.info(f"删单 {oid}: {ok}")
                self.do_refresh_orders()
                self.status.set("已删除" if ok else f"删除失败：{st}")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def toggle_auto(self):
        self._auto_seq = getattr(self, "_auto_seq", 0) + 1   # 作废旧定时链，防止重复循环
        self.auto_on = not self.auto_on
        self.auto_btn.config(text="关闭自动跟价" if self.auto_on else "开启自动跟价")
        if self.auto_on:
            self.auto_state.set(f"已开启，每 {self.interval_var.get()}改一次价")
            self.run_auto(self._auto_seq)
        else:
            self.auto_state.set("未开启")

    def run_auto(self, seq=None):
        if seq is None:
            seq = getattr(self, "_auto_seq", 0)
        if not self.auto_on or seq != getattr(self, "_auto_seq", 0):
            return
        def work():
            try:
                changed, details = api.reprice_all()
                config.log.info(f"自动跟价：改价 {changed} 个 {details}")
            except Exception as e:
                changed = 0
                config.log.error(f"自动跟价失败：{e}")
            self.root.after(0, lambda: self.auto_state.set(
                f"{time.strftime('%H:%M:%S')} 改价 {changed} 个"))
        threading.Thread(target=work, daemon=True).start()
        try:
            mins = int(self.interval_var.get().replace(" 分钟", ""))
        except Exception:
            mins = 5
        self.root.after(mins * 60 * 1000, lambda: self.run_auto(seq))

    def do_price(self):
        self._price_rank = None
        name = self.price_entry.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入物品名"); return
        self.status.set("查询中...")
        def work():
            try:
                info = query_price(name)
                # 显示中文名（没有则英文名，再没有用 slug）
                disp = info["slug"].replace("_", " ").title()
                try:
                    m = matcher._best_for(name)
                    if m:
                        disp = ((m[4] if api.LANG == "en" else m[3]) or m[3] or m[4])
                except Exception:
                    pass
                self.root.after(0, lambda: self._render_price_info(disp, info))
                config.log.info("查价 %s: 低%s" % (info["slug"], info["min_sell"]))
                en = info["slug"].replace("_", " ").title()
                try:
                    mm = matcher._best_for(name)
                    if mm:
                        en = mm[4] or en
                except Exception:
                    pass
                self.root.after(0, lambda s=info["slug"], e=en: self._show_price_orders(s, e))
                self.root.after(0, lambda n=name: (self._recent_add("recent_price", n),
                                                   self._recent_show(self.price_recent_frame,
                                                                     "recent_price",
                                                                     self._price_from_recent)))
                try:
                    rk = info.get("ranks") or []
                    if len(rk) > 1 and info.get("rank") is None:
                        self.root.after(0, lambda ii=info: self._render_rank_buttons(ii))
                    else:
                        self.root.after(0, lambda: [w.destroy() for w in self.rank_frame.winfo_children()])
                except Exception:
                    pass
                self.status.set("完成")
            except Exception as e:
                _msg = str(e)[:120]
                sug = None
                try:
                    sug = matcher.suggest(name, 5)
                except Exception:
                    pass
                self.root.after(0, lambda: self._price_error(f"查询失败：{_msg}", sug))
                self.status.set("失败")
        threading.Thread(target=work, daemon=True).start()

    def do_list(self):
        name = self.list_item.get().strip()
        price = self.list_price.get().strip()
        qty = self.list_qty.get().strip() or "1"
        if not name or not price:
            messagebox.showwarning("提示", "请填写物品名和价格"); return
        slug = re.sub(r'[^a-z0-9]+', '_', name.strip().lower()).strip('_')
        self.status.set(f"正在上架 {slug} ...")
        def work():
            m = None
            try:
                m = matcher._best_for(name)
            except Exception:
                pass
            maxr = 0
            try:
                if m:
                    maxr = matcher.max_rank(m[1])
            except Exception:
                maxr = 0
            rk = None
            try:
                if maxr > 0:
                    rk = min(int(self.list_rank.get() or 0), maxr)
            except Exception:
                rk = 0 if maxr > 0 else None
            if m and m[2]:
                ok, oid = api.create_order(m[2], int(price), int(qty), rk)
                msg = oid
            else:
                ok, msg = False, '未找到该物品ID，无法快速上架'
            config.log.info(f"手动上架 {slug}: ok={ok}")
            self.status.set("上架完成" if ok else f"失败：{msg}")
            messagebox.showinfo("上架", ("✅ 已提交上架" if ok else f"❌ {msg}"))
        threading.Thread(target=work, daemon=True).start()

    # ---------- 对照表 ----------
    def build_check_tab(self, parent):
        f = ttk.Frame(parent)
        tk.Label(f, text="维护一份物品清单（一行一个，可粘贴），然后截图游戏界面 → 自动对照出哪些已入库、哪些未入库",
                 bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10, pady=(8, 2))
        bar = ttk.Frame(f)
        bar.pack(fill="x", padx=10, pady=(2, 4))
        ttk.Button(bar, text="📷 截图识别对照", command=self.do_check_scan,
                   style="Accent.TButton").pack(side="left")
        ttk.Button(bar, text="📁 选图片", command=self.do_check_file).pack(side="left", padx=6)
        ttk.Button(bar, text="📋 从剪贴板", command=self.do_check_clip).pack(side="left")
        ttk.Button(bar, text="清空清单", command=self._check_clear).pack(side="right")
        self.check_state = tk.StringVar(value="")
        tk.Label(bar, textvariable=self.check_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(side="right", padx=10)
        # 清单编辑区
        tk.Label(f, text="对照清单（一行一个物品）", bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.check_list = tk.Text(f, height=6, font=("Microsoft YaHei UI", 9),
                                  bg="#ffffff", bd=1, relief="solid", undo=True)
        self.check_list.pack(fill="x", padx=10, pady=(0, 6))
        saved = self.settings.get("checklist") or ""
        if saved:
            self.check_list.insert("1.0", saved)
        self.check_list.bind("<KeyRelease>", lambda e: self._check_save())
        # 结果区
        tk.Label(f, text="对照结果", bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.check_result = tk.Text(f, font=("Microsoft YaHei UI", 9),
                                    bg="#ffffff", bd=1, relief="solid", state="disabled")
        self.check_result.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.check_result.tag_config("ok", foreground="#15803d")
        self.check_result.tag_config("miss", foreground="#b91c1c")
        self.check_result.tag_config("head", foreground="#1f2937",
                                     font=("Microsoft YaHei UI", 10, "bold"))
        return f

    def _check_save(self):
        try:
            txt = self.check_list.get("1.0", "end-1c")
            self.settings["checklist"] = txt
            config.save_settings(self.settings)
        except Exception:
            pass

    def _check_clear(self):
        self.check_list.delete("1.0", "end")
        self._check_save()

    def do_check_scan(self):
        self._check_save()
        self._scan_target = "check"
        self.root.iconify()
        self.status.set("1 秒后自动截图，请保持在仓库/物品界面")
        self.root.after(900, self._capture_for_select)

    def do_check_file(self):
        from tkinter import filedialog
        from PIL import Image
        self._check_save()
        fp = filedialog.askopenfilename(
            title="选择游戏截图",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp"), ("所有文件", "*.*")])
        if not fp:
            return
        try:
            img = Image.open(fp).convert("RGB")
        except Exception as e:
            messagebox.showwarning("提示", f"打不开这张图片：{e}")
            return
        self._scan_target = "check"
        self.root.deiconify()
        region = select_region(img)
        if region is None:
            self.check_state.set("已取消")
            return
        self._scan_and_route(img, region)

    def do_check_clip(self):
        from PIL import ImageGrab
        self._check_save()
        try:
            img = ImageGrab.grabclipboard()
        except Exception:
            img = None
        if img is None or not hasattr(img, "width"):
            messagebox.showinfo("提示", "剪贴板里没有图片\n先在游戏里用 Win+Shift+S 截图，再点这里")
            return
        self._scan_target = "check"
        self.root.deiconify()
        region = select_region(img)
        if region is None:
            self.check_state.set("已取消")
            return
        self._scan_and_route(img, region)

    def _scan_and_route(self, img, region):
        self.check_state.set("识别中…")

        def work():
            items, msg = batch.scan_region(img, region)
            self.root.after(0, lambda: self._show_check_result(items, msg))
        threading.Thread(target=work, daemon=True).start()

    def _show_check_result(self, items, msg):
        self.root.deiconify()
        if items is None:
            self._set_check_result([], msg or "识别失败")
            return
        raw_list = self.check_list.get("1.0", "end-1c").splitlines()
        checklist = [ln.strip() for ln in raw_list if ln.strip()]
        if not checklist:
            self._set_check_result(items, "清单是空的：先在上面的框里写物品（一行一个）")
            return
        names = []
        for it in items:
            n = (it.get("name") or "").strip()
            if n:
                names.append(n)
        # 归一化匹配（保留完整名称，避免"蓝图"配到"枪管"）
        def norm(s):
            s = (s or "").lower()
            return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", s)

        import difflib
        norm_names = [(norm(n), n) for n in names]
        rows = []
        for line in checklist:
            q = norm(line)
            if not q:
                continue
            best = None
            for nn, orig in norm_names:
                if not nn:
                    continue
                if q == nn:
                    best = (1.0, orig)
                    break
                # 包含关系：要求长度接近（避免"迅发电浆炮"配到"迅发电浆炮枪管"）
                if q in nn or nn in q:
                    r = min(len(q), len(nn)) / max(len(q), len(nn))
                    if r >= 0.82 and (best is None or r > best[0]):
                        best = (r, orig)
                    continue
                # 模糊匹配：阈值较高
                ratio = difflib.SequenceMatcher(None, q, nn).ratio()
                if ratio >= 0.88 and (best is None or ratio > best[0]):
                    best = (ratio, orig)
            rows.append((line, best[1] if best else None, best[0] if best else 0.0))
        self._set_check_result(rows, msg)

    def _set_check_result(self, rows, msg):
        self.check_result.configure(state="normal")
        self.check_result.delete("1.0", "end")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            # 传入的是识别结果 dict 列表（清单为空的情况）
            self.check_result.insert("end", msg + "\n", "head")
            self.check_result.insert("end", "识别到的物品：\n")
            for it in rows:
                self.check_result.insert("end", f"  {it.get('name')}  "
                                                f"（识别置信 {int((it.get('conf') or 0)*100)}%）\n")
        elif isinstance(rows, list):
            ok = sum(1 for r in rows if r[1])
            self.check_result.insert("end", f"对照结果：{ok}/{len(rows)} 已入库\n", "head")
            if msg:
                self.check_result.insert("end", msg + "\n")
            self.check_result.insert("end", "\n")
            for line, match, ratio in rows:
                if match:
                    self.check_result.insert("end", "✅ 已入库  ", "ok")
                    self.check_result.insert("end", f"{line}（识别到：{match}）\n")
                else:
                    self.check_result.insert("end", "❌ 未入库  ", "miss")
                    self.check_result.insert("end", f"{line}\n")
        else:
            self.check_result.insert("end", msg or "")
        self.check_result.configure(state="disabled")

    def build_shot_tab(self, parent):
        f = ttk.Frame(parent)
        ttk.Label(f, text="① 打开游戏并停留在仓库/背包界面\n② 点下面的按钮，自动截图识别物品、查价、批量上架").pack(anchor="w", padx=10, pady=8)
        self.shot_btn = ttk.Button(f, text="截图识别 + 批量上架", command=self.do_shot, style="Accent.TButton")
        self.shot_btn.pack(pady=(8, 2))
        row = ttk.Frame(f)
        row.pack(pady=(0, 6))
        ttk.Button(row, text="📁 选图片识别", command=self.do_shot_file).pack(side="left", padx=4)
        ttk.Button(row, text="📋 从剪贴板识别", command=self.do_shot_clip).pack(side="left", padx=4)
        tk.Label(f, text="也可以直接选本地截图 / 剪贴板图片（先在游戏里截图）", bg="#f5f6f8",
                 fg="#9ca3af", font=("Microsoft YaHei UI", 8)).pack()
        tk.Label(f, text="识别结果", bg="#f5f6f8", fg="#374151",
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.shot_result = tk.Text(f, height=13, font=("Microsoft YaHei UI", 10), state="disabled",
                                   bg="#ffffff", bd=1, relief="solid")
        self.shot_result.pack(fill="both", expand=True, padx=10, pady=(0,10))
        return f

    def do_shot(self):
        # 先最小化工具窗口，避免挡住游戏；0.9 秒后截图
        self.root.iconify()
        self.status.set("1 秒后自动截图，请保持游戏在仓库界面")
        self.root.after(900, self._capture_for_select)

    def do_shot_file(self):
        """用户自选本地截图 → 框选识别"""
        from tkinter import filedialog
        from PIL import Image
        fp = filedialog.askopenfilename(
            title="选择游戏截图",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp"), ("所有文件", "*.*")])
        if not fp:
            return
        try:
            img = Image.open(fp).convert("RGB")
        except Exception as e:
            messagebox.showwarning("提示", f"打不开这张图片：{e}")
            return
        self.root.deiconify()
        self._region_select(img)

    def do_shot_clip(self):
        """从剪贴板取图 → 框选识别"""
        from PIL import ImageGrab
        try:
            img = ImageGrab.grabclipboard()
        except Exception:
            img = None
        if img is None or not hasattr(img, "width"):
            messagebox.showinfo("提示", "剪贴板里没有图片\n先在游戏里用 Win+Shift+S 截图，再点这里")
            return
        self.root.deiconify()
        self._region_select(img)

    def _capture_for_select(self):
        self.status.set("正在截图...")
        def work():
            img = batch.capture_game()
            self.root.after(0, lambda: self._region_select(img))
        threading.Thread(target=work, daemon=True).start()

    def _region_select(self, img):
        self.root.deiconify()
        self.root.lift()
        if img is None:
            self._set_shot("没找到 Warframe 窗口（请先开游戏）")
            self.status.set("失败"); return
        region = select_region(img)
        if region is None:
            self.status.set("已取消框选"); return
        self.status.set("识别区域中...")
        target = getattr(self, "_scan_target", "shot")
        self._scan_target = "shot"

        def work():
            items, msg = batch.scan_region(img, region)
            if target == "check":
                self.root.after(0, lambda: self._show_check_result(items, msg))
            else:
                self.root.after(0, lambda: self._show_checklist(items, msg))
        threading.Thread(target=work, daemon=True).start()

    def _show_checklist(self, items, msg):
        if items is None:
            self._set_shot(msg); self.status.set("失败"); return
        self._set_shot(msg + "\n\n请在弹出窗口里核对价格（可直接改），再上架")
        self.status.set(f"识别到 {len(items)} 个物品，请核对价格")
        win = tk.Toplevel(self.root)
        win.title("核对价格并上架")
        win.geometry("780x560")
        win.attributes('-topmost', True)
        ttk.Label(win, text="勾选要上架的物品；上架价默认 = 市场最低价，可直接改，也可用下方按钮批量调价").pack(anchor="w", padx=10, pady=6)
        frame = ttk.Frame(win); frame.pack(fill="both", expand=True, padx=10)
        canvas = tk.Canvas(frame, highlightthickness=0)
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # 表头
        ttk.Label(inner, text="", width=3).grid(row=0, column=0)
        ttk.Label(inner, text="物品名", width=26).grid(row=0, column=1, sticky="w")
        ttk.Label(inner, text="最低", width=7).grid(row=0, column=2)
        ttk.Label(inner, text="平均", width=7).grid(row=0, column=3)
        ttk.Label(inner, text="最高", width=7).grid(row=0, column=4)
        ttk.Label(inner, text="上架价", width=8).grid(row=0, column=5)
        ttk.Label(inner, text="来源", width=6).grid(row=0, column=6)
        ttk.Label(inner, text="杜卡德", width=7).grid(row=0, column=7)
        ttk.Label(inner, text="性价比", width=8).grid(row=0, column=8)
        ttk.Label(inner, text="识别原文", width=24).grid(row=0, column=9, sticky="w")
        rows = []
        def show(v):
            return str(v) if v is not None else "-"
        for i, it in enumerate(items, 1):
            var = tk.BooleanVar(value=True)
            price_var = tk.StringVar(value=str(it.get("suggest") or ""))
            ttk.Checkbutton(inner, variable=var).grid(row=i, column=0, sticky="w")
            ttk.Label(inner, text=it["name"], width=26).grid(row=i, column=1, sticky="w")
            ttk.Label(inner, text=show(it.get("min_sell")), width=7).grid(row=i, column=2)
            ttk.Label(inner, text=show(it.get("avg_sell")), width=7).grid(row=i, column=3)
            ttk.Label(inner, text=show(it.get("max_sell")), width=7).grid(row=i, column=4)
            ttk.Entry(inner, textvariable=price_var, width=8).grid(row=i, column=5)
            ttk.Label(inner, text=it.get("basis", ""), width=6).grid(row=i, column=6)
            duc = it.get("ducats")
            dname = f"{duc}" if duc else "-"
            ratio_txt = "-"
            if duc and it.get("suggest"):
                try:
                    ratio_txt = f"1:{int(duc) / max(1, int(it['suggest'])):.0f}"
                except Exception:
                    ratio_txt = "-"
            ttk.Label(inner, text=dname, width=7).grid(row=i, column=7)
            ttk.Label(inner, text=ratio_txt, width=8).grid(row=i, column=8)
            ttk.Label(inner, text=(it.get("line") or "")[:28], width=24, anchor="w",
                      foreground="#9ca3af").grid(row=i, column=9, sticky="w")
            rows.append((it, var, price_var))

        def do_list(only_checked):
            chosen = []
            for it, var, pv in rows:
                if only_checked and not var.get():
                    continue
                try:
                    price = int(pv.get())
                except Exception:
                    continue
                if not it.get("item_id") or price < 1:
                    continue
                chosen.append((it, price))
            win.destroy()
            if not chosen:
                self.status.set("没有可上架的物品"); return
            self.status.set(f"开始上架 0/{len(chosen)} ...")
            def run():
                ok_n = 0
                for i, (it, price) in enumerate(chosen, 1):
                    self.root.after(0, lambda i=i, it=it, price=price: self.status.set(
                        f"正在上架 {i}/{len(chosen)}：{it['name']} @ {price} 白金"))
                    mr = int(it.get("max_rank") or 0)
                    ok, _ = api.create_order(it["item_id"], price, 1, mr if mr > 0 else None)
                    if ok:
                        ok_n += 1
                    time.sleep(0.2)
                self.root.after(0, lambda: self.status.set(
                    f"上架完成：成功 {ok_n}/{len(chosen)} 个（价格已按你填的）"))
            threading.Thread(target=run, daemon=True).start()

        def set_prices(subset, fn):
            for it, var, pv in subset:
                try:
                    cur = int(pv.get() or 0)
                except Exception:
                    cur = 0
                new = fn(it, cur)
                if new:
                    pv.set(str(max(1, int(new))))

        def checked_rows():
            return [r for r in rows if r[1].get()]

        pbar = ttk.Frame(win); pbar.pack(pady=(8, 2))
        ttk.Label(pbar, text="调价：").pack(side="left", padx=(0, 4))
        ttk.Button(pbar, text="全部=最低价",
                   command=lambda: set_prices(rows, lambda it, c: it.get("min_sell"))).pack(side="left", padx=3)
        ttk.Button(pbar, text="选中=最低价",
                   command=lambda: set_prices(checked_rows(), lambda it, c: it.get("min_sell"))).pack(side="left", padx=3)
        ttk.Button(pbar, text="选中 -1",
                   command=lambda: set_prices(checked_rows(), lambda it, c: c - 1)).pack(side="left", padx=3)
        ttk.Button(pbar, text="全部 -1",
                   command=lambda: set_prices(rows, lambda it, c: c - 1)).pack(side="left", padx=3)
        ttk.Button(pbar, text="选中 +1",
                   command=lambda: set_prices(checked_rows(), lambda it, c: c + 1)).pack(side="left", padx=3)

        btns = ttk.Frame(win); btns.pack(pady=(2, 8))
        ttk.Button(btns, text="全选", command=lambda: [v.set(True) for _, v, _ in rows]).pack(side="left", padx=4)
        ttk.Button(btns, text="全不选", command=lambda: [v.set(False) for _, v, _ in rows]).pack(side="left", padx=4)
        ttk.Button(btns, text="一键上架全部", command=lambda: do_list(False)).pack(side="left", padx=4)
        ttk.Button(btns, text="上架所选", command=lambda: do_list(True)).pack(side="left", padx=4)
        ttk.Button(btns, text="重新框选", command=lambda: (win.destroy(), self.do_shot())).pack(side="left", padx=4)
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left", padx=4)

    def _set_shot(self, s):
        self.shot_result.config(state="normal")
        self.shot_result.delete("1.0", "end")
        self.shot_result.insert("1.0", s)
        self.shot_result.config(state="disabled")


if __name__ == "__main__":
    # 4K / 高 DPI 适配：按物理像素工作，否则截图和框选会错位、截不全
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()
