# -*- coding: utf-8 -*-
"""Warframe 交易助手 - 图形界面版
功能：查价 / 手动上架 / 自动跟价 / 截图上架
"""
import json, threading, re, time, os
import requests
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import ImageTk
import api
import auth
import batch
import config
import match as matcher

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
    state = {'x1': None, 'y1': None, 'rect': None, 'result': None}
    def press(e):
        state['x1'], state['y1'] = e.x, e.y
    def drag(e):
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
        state['result'] = (max(0, l), max(0, t), min(img.width, r), min(img.height, b))
        win.destroy()
    canvas.bind('<ButtonPress-1>', press)
    canvas.bind('<B1-Motion>', drag)
    canvas.bind('<ButtonRelease-1>', release)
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
        root.geometry("740x720")
        root.resizable(False, False)
        root.configure(bg="#f5f6f8")
        self.settings = config.load_settings()
        api.set_lang(self.settings.get("language", "zh"))
        config.log.info("应用启动")

        # 窗口图标
        try:
            root.iconbitmap(resource_path("app_icon.ico"))
        except Exception:
            pass

        self._setup_style()

        # 顶部深色栏
        header = tk.Frame(root, bg="#1f2937")
        header.pack(fill="x")
        try:
            from PIL import Image as _Img
            ico = _Img.open(resource_path("app_icon.png")).resize((44, 44), _Img.LANCZOS)
            self._header_icon = ImageTk.PhotoImage(ico)
            tk.Label(header, image=self._header_icon, bg="#1f2937").pack(side="left", padx=(16, 10), pady=12)
        except Exception:
            pass
        tbox = tk.Frame(header, bg="#1f2937")
        tbox.pack(side="left", pady=12)
        tk.Label(tbox, text="WF-Assistant", bg="#1f2937", fg="#ffffff",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        tk.Label(tbox, text="Warframe 市场交易助手 · 非官方", bg="#1f2937", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        # 登录区（右侧）
        login_box = tk.Frame(header, bg="#1f2937")
        login_box.pack(side="right", padx=16, pady=10)
        self.login_state = tk.StringVar()
        tk.Label(login_box, textvariable=self.login_state, bg="#1f2937", fg="#d1d5db",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="e")
        # 语言选择 + 状态
        lang_row = tk.Frame(login_box, bg="#1f2937")
        lang_row.pack(anchor="e", pady=(4, 2))
        tk.Label(lang_row, text="语言", bg="#1f2937", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        self.lang_var = tk.StringVar(
            value="English" if str(self.settings.get("language", "zh")).startswith("en") else "中文")
        lang_cb = ttk.Combobox(lang_row, textvariable=self.lang_var, state="readonly",
                               width=7, values=["中文", "English"], takefocus=0)
        lang_cb.pack(side="left")
        lang_cb.bind("<<ComboboxSelected>>", lambda e: (self._on_lang_change(), self._combo_done(e)))
        tk.Label(lang_row, text=" 状态", bg="#1f2937", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        self.status_var = tk.StringVar(value="游戏中")
        status_cb = ttk.Combobox(lang_row, textvariable=self.status_var, state="readonly",
                                 width=7, values=["游戏中", "在线", "不可见"], takefocus=0)
        status_cb.pack(side="left")
        status_cb.bind("<<ComboboxSelected>>", lambda e: (self._set_wm_status(), self._combo_done(e)))
        ttk.Button(login_box, text="登录 / 刷新令牌", command=self.do_login,
                   style="Accent.TButton", width=18).pack(anchor="e", pady=(2, 0))
        # 赞助 / 分享入口
        link_row = tk.Frame(login_box, bg="#1f2937")
        link_row.pack(anchor="e", pady=(2, 0))
        tk.Button(link_row, text="♥ 赞助", bd=0, bg="#1f2937", fg="#f59e0b",
                  font=("Microsoft YaHei UI", 9), activebackground="#1f2937",
                  cursor="hand2", command=self.show_sponsor).pack(side="left", padx=(0, 12))
        tk.Button(link_row, text="↗ 分享", bd=0, bg="#1f2937", fg="#60a5fa",
                  font=("Microsoft YaHei UI", 9), activebackground="#1f2937",
                  cursor="hand2", command=self.show_share).pack(side="left")
        self._refresh_login_state()

        # 底部状态栏（先占底，避免被内容挤掉）
        status_bar = tk.Frame(root, bg="#ffffff", highlightbackground="#e5e7eb", highlightthickness=1)
        status_bar.pack(fill="x", side="bottom")
        self.status = tk.StringVar(value="就绪")
        tk.Label(status_bar, textvariable=self.status, anchor="w", bg="#ffffff", fg="#6b7280",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=12, pady=5)
        tk.Label(status_bar, text=f"v{config.VERSION} · 非官方工具", bg="#ffffff", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(side="right", padx=12, pady=5)

        # 导航栏（两排，方便扩展）
        self.nav_bar = tk.Frame(root, bg="#ffffff")
        self.nav_bar.pack(fill="x", padx=14, pady=(10, 0))
        self.nav_row1 = tk.Frame(self.nav_bar, bg="#ffffff")
        self.nav_row1.pack(fill="x")
        self.nav_row2 = tk.Frame(self.nav_bar, bg="#ffffff")
        self.nav_row2.pack(fill="x")
        self.content = tk.Frame(root, bg="#f5f6f8")
        self.content.pack(fill="both", expand=True, padx=14, pady=(8, 8))
        self.nav_buttons, self.tab_frames = [], []
        tabs = [
            ("查价", self.build_price_tab, 1),
            ("手动上架", self.build_list_tab, 1),
            ("截图批量上架", self.build_shot_tab, 1),
            ("自动跟价", self.build_auto_tab, 1),
            ("我的订单", self.build_orders_tab, 1),
            ("紫卡搜索", self.build_riven_tab, 2),
            ("玄骸搜索", self.build_lich_tab, 2),
            ("紫卡分析", self.build_riven_analysis_tab, 2),
            ("世界状态", self.build_world_tab, 2),
            ("资料库", self.build_library_tab, 2),
            ("商人", self.build_vendor_tab, 2),
        ]
        for i, (name, builder, row) in enumerate(tabs):
            frame = builder(self.content)
            self.tab_frames.append(frame)
            parent = self.nav_row1 if row == 1 else self.nav_row2
            btn = tk.Button(parent, text=name, bd=0, bg="#ffffff", fg="#6b7280",
                            font=("Microsoft YaHei UI", 10), padx=14, pady=7,
                            activebackground="#f3f4f6", activeforeground="#2563eb",
                            cursor="hand2", relief="flat")
            btn.pack(side="left", fill="x", expand=True)
            btn.bind("<Button-1>", lambda e, idx=i: self.switch_tab(idx))
            self.nav_buttons.append(btn)
        self.switch_tab(0)

        # 后台任务
        threading.Thread(target=load_items, daemon=True).start()
        threading.Thread(target=self._check_update, daemon=True).start()

    def switch_tab(self, idx):
        for i, fr in enumerate(self.tab_frames):
            if i == idx:
                fr.pack(fill="both", expand=True)
            else:
                fr.pack_forget()
        for i, btn in enumerate(self.nav_buttons):
            if i == idx:
                btn.config(bg="#eef2ff", fg="#2563eb",
                           font=("Microsoft YaHei UI", 10, "bold"))
            else:
                btn.config(bg="#ffffff", fg="#6b7280",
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
        style.configure("Accent.TButton", background="#2563eb", foreground="#ffffff",
                        borderwidth=0, padding=(12, 6))
        style.map("Accent.TButton", background=[("active", "#1d4ed8")])
        style.configure("TNotebook", background="#f5f6f8", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 8), font=("Microsoft YaHei UI", 9))
        style.map("TNotebook.Tab",
                  background=[("selected", "#ffffff")],
                  foreground=[("selected", "#2563eb")],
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
                                   ("docs/qr_alipay.png", "支付宝", "#2563eb")]:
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
        tk.Button(win, text="复制群号", bd=0, bg="#2563eb", fg="#ffffff",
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

    def do_login(self):
        self.login_state.set("正在打开浏览器，请在其中登录 warframe.market ...")
        config.log.info("开始登录流程")
        def work():
            try:
                tok, msg = auth.login_from_browser()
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
        tk.Label(f, text="中英文 / 昵称 / 简写都行，边打边出候选（↑↓ 选择，回车确认）",
                 bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10)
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
        self.price_result_label.pack(anchor="w", padx=10, pady=(4, 0))
        self.price_result = tk.Text(f, height=2, font=("Microsoft YaHei UI", 9), state="disabled",
                                    bg="#ffffff", bd=1, relief="solid")
        self.price_result.pack(fill="x", padx=10)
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

    def _show_price_orders(self, slug, en_name):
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
            row.pack(fill="x", pady=1)
            row.columnconfigure(1, weight=1)
            ttk.Label(row, text=f"{o.get('platinum')}p", width=8).grid(row=0, column=0, sticky="w")
            seller = user.get("ingameName") or user.get("ingame_name") or "?"
            ttk.Label(row, text=f"{seller}({user.get('status','')})",
                      anchor="w").grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=f"x{o.get('quantity')}", width=5).grid(row=0, column=2, sticky="w")
            ttk.Button(row, text="联系卖家", width=9,
                       command=lambda s=seller, p=o.get("platinum"):
                       self._copy(api.buy_message(en_name, s, p))).grid(row=0, column=3, sticky="e")

    def build_list_tab(self, parent):
        f = ttk.Frame(parent)
        ttk.Label(f, text="物品名：").grid(row=0, column=0, sticky="e", padx=8, pady=6)
        self.list_item = ttk.Entry(f, width=30); self.list_item.grid(row=0, column=1, pady=6)
        ttk.Label(f, text="价格(白金)：").grid(row=1, column=0, sticky="e", padx=8, pady=6)
        self.list_price = ttk.Entry(f, width=10); self.list_price.grid(row=1, column=1, sticky="w", pady=6)
        ttk.Label(f, text="数量：").grid(row=2, column=0, sticky="e", padx=8, pady=6)
        self.list_qty = ttk.Entry(f, width=10); self.list_qty.insert(0, "1"); self.list_qty.grid(row=2, column=1, sticky="w", pady=6)
        ttk.Button(f, text="上架", command=self.do_list, style="Accent.TButton").grid(row=3, column=1, sticky="w", pady=10)
        ttk.Label(f, text="说明：上架走 API 自动完成（需已登录令牌，首次会自动从浏览器提取）。", foreground="#888").grid(row=4, column=0, columnspan=2, padx=8)
        return f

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
                         fg={"ingame": "#16a34a", "online": "#2563eb"}.get(st, "#9ca3af"),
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

    def _resolve_weapon_slug(self, name, weapons):
        n = (name or "").strip().lower()
        if not n:
            return None
        for w in weapons:
            if w.get("slug") == n:
                return n
        for w in weapons:
            zh = api.weapon_name(w).lower()
            en = (((w.get("i18n") or {}).get("en") or {}).get("name") or "").lower()
            if n in zh or n in en or n in (w.get("slug") or ""):
                return w.get("slug")
        return None

    # ---------- 玄骸搜索 ----------
    def build_lich_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="类型：").pack(side="left")
        self.lich_kind = tk.StringVar(value="玄骸（赤毒）")
        ttk.Combobox(top, textvariable=self.lich_kind, state="readonly", width=12,
                     values=["玄骸（赤毒）", "姐妹（信条）"]).pack(side="left")
        ttk.Label(top, text="  武器名：").pack(side="left")
        self.lich_entry = ttk.Entry(top, width=16)
        self.lich_entry.pack(side="left")
        self.lich_entry.bind("<Return>", lambda e: self.do_lich_search())
        ttk.Button(top, text="搜索", command=self.do_lich_search, style="Accent.TButton").pack(side="left", padx=6)
        # 排序 + 元素 + 幻纹筛选
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(2, 0))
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
        self.lich_state = tk.StringVar(value="输入武器名后搜索（如 赤沙皇 / kuva_zarr）")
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
            fg="#2563eb" if v else "#374151")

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
        if not name:
            messagebox.showwarning("提示", "请输入武器名"); return
        kind = "lich" if "玄骸" in self.lich_kind.get() else "sister"
        weapons = api.lich_weapons() if kind == "lich" else api.sister_weapons()
        self.lich_state.set("搜索中...")
        def work():
            slug = self._resolve_weapon_slug(name, weapons)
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
            aucs = api.search_auctions(kind, slug, sb, self.lich_ephem.get(), elem)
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
                         fg={"ingame": "#16a34a", "online": "#2563eb"}.get(st, "#9ca3af"),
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

        def card(title, accent="#2563eb", row=0, col=0, span=1):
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
            kv(b, "", "暂无仲裁", "#9ca3af")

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
                for fi in groups[tier]:
                    place = fi.get("place") or "未知地点"
                    line = f"{place}  {fi['mission']} · {fi['left']}"
                    tk.Label(cell, text=line, bg="#ffffff", fg="#374151", anchor="w",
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

    # ---------- 资料库 ----------
    def build_library_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="搜物品：").pack(side="left")
        self.lib_entry = ttk.Entry(top, width=30)
        self.lib_entry.pack(side="left")
        self.lib_entry.bind("<KeyRelease>", self._on_lib_typing)
        self.lib_entry.bind("<Return>", self._on_lib_typing)
        self.lib_state = tk.StringVar(value="边打边搜（中文/英文名）· 点一行直接查价")
        tk.Label(f, textvariable=self.lib_state, bg="#f5f6f8", fg="#9ca3af",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg="#f5f6f8")
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.lib_inner = ttk.Frame(canvas)
        self.lib_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_lib = canvas.create_window((0, 0), window=self.lib_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_lib: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    def _on_lib_typing(self, e=None):
        q = self.lib_entry.get().strip()
        for w in self.lib_inner.winfo_children():
            w.destroy()
        if not q:
            self.lib_state.set("边打边搜（中文/英文名）· 点一行直接查价")
            return
        try:
            cands = matcher.search_items(q, 60)
        except Exception:
            cands = []
        self.lib_state.set(f"找到 {len(cands)} 个 · 点一行直接查价")
        for n in cands:
            zh, en = n[0], n[1]
            btn = tk.Button(self.lib_inner, text=f"{zh}    {en}", bd=0, bg="#f5f6f8",
                            fg="#1f2937", font=("Microsoft YaHei UI", 9), anchor="w",
                            activebackground="#eef2ff", cursor="hand2",
                            command=lambda x=zh: self._lib_to_price(x))
            btn.pack(fill="x", padx=2)

    def _lib_to_price(self, name):
        self.switch_tab(0)
        self.price_entry.delete(0, "end")
        self.price_entry.insert(0, name)
        self.do_price()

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
        self.ra_state.set(f"{zh_name} 评分 {res['score']} · {res['rating']}")
        amap = {}
        try:
            for a in api.riven_attributes():
                amap[a.get("slug")] = api.weapon_name(a)
        except Exception:
            pass
        # 清空三列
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
            tk.Label(col, text=text, bg="#ffffff", fg="#2563eb", anchor="w",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 1))

        # 第一列：基本信息
        c0 = self.ra_cols[0]
        head(c0, "基本信息")
        if getattr(self, "_last_riven_name", None):
            put(c0, f"紫卡名：{self._last_riven_name}")
        put(c0, f"武器：{zh_name}（{en_name}）")
        put(c0, f"类型：{type_zh}（{rtype}）")
        put(c0, f"评分：{res['score']}   评级：{res['rating']}", "#f59e0b", True, 10)
        put(c0, f"建议：{res['advice']}", "#4b5563")
        head(c0, "热门正面词条")
        put(c0, "、".join(amap.get(p, p) for p in res["popular"]) or "—")

        # 第二列：词条评价
        c1 = self.ra_cols[1]
        head(c1, "词条评价")
        for s2, txt, sc in res["detail"]:
            color = "#16a34a" if sc > 0 else ("#dc2626" if sc < 0 else "#6b7280")
            put(c1, f"{amap.get(s2, s2)}：{txt}（{sc:+.1f}）", color)

        # 第三列：理想负面 + 白金参考
        c2 = self.ra_cols[2]
        head(c2, "理想负面词条")
        if res.get("popular_negative"):
            put(c2, "、".join(amap.get(p, p) for p in res["popular_negative"]), wrap=205)
        else:
            put(c2, "—")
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
                put(c2, f"在售区间：{pref['buyout_min']}p ~ {pref['buyout_max']}p",
                    "#374151", size=9)
                put(c2, f"中位价：{pref['buyout_med']}p", "#374151", size=9)
            if pref.get("n_bid"):
                put(c2, f"竞拍最高出价：{pref['bid_max']}p", "#2563eb")
            if not pref.get("n_direct") and not pref.get("n_bid"):
                put(c2, "暂无有效报价", "#9ca3af")
            if basis != "exact":
                put(c2, "⚠ 无完全同词条，已按相似行情估算", "#dc2626", size=8)
        else:
            put(c2, "暂无该武器紫卡在售数据", "#9ca3af")

    # ---------- 商人 ----------
    def build_vendor_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新商人", command=self.do_vendor_refresh,
                   style="Accent.TButton").pack(side="left")
        self.vendor_state = tk.StringVar(value="点「刷新商人」加载（查市场价约需 10 秒）")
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
                for it in baro.get("items") or []:
                    cost = f"{it.get('ducats')}杜卡德 + {it.get('credits')}信用"
                    mp = it.get("market")
                    self._vendor_row(b, it.get("name") or "?", cost,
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
            for it in vz["items"]:
                row = tk.Frame(b, bg="#ffffff")
                row.pack(fill="x", pady=1)
                row.columnconfigure(0, weight=1)
                tk.Label(row, text=it.get("name") or "?", bg="#ffffff", fg="#1f2937",
                         anchor="w", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                tk.Label(row, text=f"{it.get('price')} 白金", bg="#ffffff", fg="#6b7280",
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
        self.auto_on = not self.auto_on
        self.auto_btn.config(text="关闭自动跟价" if self.auto_on else "开启自动跟价")
        if self.auto_on:
            self.auto_state.set(f"已开启，每 {self.interval_var.get()}改一次价")
            self.run_auto()
        else:
            self.auto_state.set("未开启")

    def run_auto(self):
        if not self.auto_on:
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
        self.root.after(mins * 60 * 1000, self.run_auto)

    def do_price(self):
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
                def v(x):
                    return x if x is not None else "无"
                lines = [f"物品：{disp}", f"链接：{info['slug']}", "",
                         f"价格来源：{info['basis']}卖家（{info['n_basis']} 个）",
                         f"最低卖价：{v(info['min_sell'])} 白金",
                         f"平均卖价：{v(info['avg_sell'])} 白金",
                         f"最高卖价：{v(info['max_sell'])} 白金",
                         f"卖单总数：{info['n_sell']} 个",
                         f"最高买价：{v(info['min_buy'])} 白金",
                         "", "提示：上架价建议 = 最低卖价 - 1（更好卖）",
                         "※ 价格优先按「游戏中」卖家，没有才降级到在线/全部"]
                self._set_text("\n".join(lines))
                config.log.info("查价 %s: 低%s" % (info["slug"], info["min_sell"]))
                en = info["slug"].replace("_", " ").title()
                try:
                    mm = matcher._best_for(name)
                    if mm:
                        en = mm[4] or en
                except Exception:
                    pass
                self.root.after(0, lambda s=info["slug"], e=en: self._show_price_orders(s, e))
                self.status.set("完成")
            except Exception as e:
                lines = [f"查询失败：{e}", ""]
                try:
                    sug = matcher.suggest(name, 5)
                    if sug:
                        lines.append("你是不是想找（把名字填进输入框再查一次）：")
                        for r, zh, en in sug:
                            lines.append(f"  · {zh}    （{en}）")
                except Exception:
                    pass
                self._set_text("\n".join(lines))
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
            if m and m[2]:
                ok, oid = api.create_order(m[2], int(price), int(qty))
                msg = oid
            else:
                ok, msg = False, '未找到该物品ID，无法快速上架'
            config.log.info(f"手动上架 {slug}: ok={ok}")
            self.status.set("上架完成" if ok else f"失败：{msg}")
            messagebox.showinfo("上架", ("✅ 已提交上架" if ok else f"❌ {msg}"))
        threading.Thread(target=work, daemon=True).start()

    def build_shot_tab(self, parent):
        f = ttk.Frame(parent)
        ttk.Label(f, text="① 打开游戏并停留在仓库/背包界面\n② 点下面的按钮，自动截图识别物品、查价、批量上架").pack(anchor="w", padx=10, pady=8)
        self.shot_btn = ttk.Button(f, text="截图识别 + 批量上架", command=self.do_shot, style="Accent.TButton")
        self.shot_btn.pack(pady=8)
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
        def work():
            items, msg = batch.scan_region(img, region)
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
        ttk.Label(win, text="勾选要上架的物品；上架价可直接改（默认 = 市场最低价 - 1）").pack(anchor="w", padx=10, pady=6)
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
                    ok, _ = api.create_order(it["item_id"], price, 1)
                    if ok:
                        ok_n += 1
                    time.sleep(0.2)
                self.root.after(0, lambda: self.status.set(
                    f"上架完成：成功 {ok_n}/{len(chosen)} 个（价格已按你填的）"))
            threading.Thread(target=run, daemon=True).start()

        btns = ttk.Frame(win); btns.pack(pady=8)
        ttk.Button(btns, text="全选", command=lambda: [v.set(True) for _, v, _ in rows]).pack(side="left", padx=4)
        ttk.Button(btns, text="全不选", command=lambda: [v.set(False) for _, v, _ in rows]).pack(side="left", padx=4)
        ttk.Button(btns, text="一键上架全部", command=lambda: do_list(False)).pack(side="left", padx=4)
        ttk.Button(btns, text="上架所选", command=lambda: do_list(True)).pack(side="left", padx=4)
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left", padx=4)

    def _set_shot(self, s):
        self.shot_result.config(state="normal")
        self.shot_result.delete("1.0", "end")
        self.shot_result.insert("1.0", s)
        self.shot_result.config(state="disabled")

    def _set_text(self, s):
        self.price_result.config(state="normal")
        self.price_result.delete("1.0", "end")
        self.price_result.insert("1.0", s)
        n = max(3, min(16, len(s.splitlines())))
        self.price_result.config(state="disabled", height=n)

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
