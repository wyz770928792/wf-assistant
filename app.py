# -*- coding: utf-8 -*-
"""Warframe 交易助手 - 图形界面版
功能：查价 / 手动上架 / 自动跟价 / 截图上架
"""
import json, threading, re, time, os, ctypes, sys
import requests
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import ImageTk
import api
import auth
import batch
import bounty
import config
import databuild
import relics
import match as matcher
import wiki as wikilib
import ws as wsmod
import rotation
import tray as traymod
import watch as watchmod
import history
import themes
import market

# ---- 当前主题（app.py 里所有颜色都走这里；切换主题：设置 → 主题配色，重启生效）----
TH = themes.palette(themes.current_key())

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
    global _ITEMS_LOADED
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
    canvas.create_rectangle(0, 0, sw, 52, fill=TH["bg"], outline="")
    canvas.create_text(sw // 2, 26,
                       text="按住鼠标左键拖动，框选要识别的物品区域    ·    ESC 取消    ·    双击=全屏识别",
                       fill=TH["fg"], font=("Microsoft YaHei UI", 12, "bold"))
    hint = canvas.create_text(sw // 2, sh - 30, text="",
                              fill=TH["danger3"], font=("Microsoft YaHei UI", 11, "bold"))
    state = {'x1': None, 'y1': None, 'rect': None, 'result': None}

    def press(e):
        state['x1'], state['y1'] = e.x, e.y

    def drag(e):
        if state['x1'] is None:
            return
        if state['rect']:
            canvas.delete(state['rect'])
        state['rect'] = canvas.create_rectangle(state['x1'], state['y1'], e.x, e.y,
                                                outline=TH["danger4"], width=3)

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


_SOURCES = None


def load_sources():
    """物品出处表（任务掉落 + 赏金）：优先 %LOCALAPPDATA%，其次程序目录"""
    global _SOURCES
    if _SOURCES is not None:
        return _SOURCES
    cands = []
    try:
        cands.append(os.path.join(databuild.out_dir(), "data_sources.json"))
    except Exception:
        pass
    try:
        cands.append(resource_path("data_sources.json"))
    except Exception:
        pass
    for pth in cands:
        try:
            if os.path.exists(pth):
                with open(pth, encoding="utf-8") as f:
                    _SOURCES = (json.load(f) or {}).get("by_item") or {}
                return _SOURCES
        except Exception:
            continue
    _SOURCES = {}
    return _SOURCES


def _source_items_for(en_name):
    """按英文名匹配出处条目：本体 / 蓝图 / 部件蓝图（如 X Chassis Blueprint）"""
    src = load_sources()
    nm = (en_name or "").strip().lower()
    if not src or not nm:
        return []
    hits = []
    has_prime = "prime" in nm
    for k, v in src.items():
        kl = k.lower()
        if kl == nm or kl == nm + " blueprint" or kl.startswith(nm + " "):
            if ("prime" in kl) != has_prime:
                continue
            hits.append((k, v))
    return hits


_PART_ZH = {"Chassis": "机体", "Neuroptics": "头部神经光元", "Systems": "系统",
            "Blueprint": "蓝图", "Barrel": "枪管", "Receiver": "枪机", "Stock": "枪托",
            "Handle": "握把", "Blade": "刀刃", "Hilt": "剑柄", "Ornament": "饰件",
            "Grip": "握把", "Link": "连接器", "Disc": "圆盘", "Guard": "护手",
            "Pouch": "囊袋", "Carapace": "甲壳", "Cerebrum": "大脑", "String": "弓弦",
            "Lower": "下", "Upper": "上", "Limb": "弓臂", "Grip": "握把"}


def _where_txt(w, dot=False):
    """掉落地点格式化：{星球} {节点}（{任务}）{A轮}，缺项省略"""
    planet = w.get("planet") or ""
    node = w.get("node") or ""
    mode = w.get("mode") or ""
    rot = w.get("rotation")
    if dot:
        txt = f"{planet}·{node}" + (f"（{mode}）" if mode else "")
    else:
        txt = " ".join(x for x in (planet, node, mode) if x)
    if rot:
        txt += f" {rot}轮"
    return txt.strip()


def _relic_parts_for(en_name):
    """Prime 战甲/武器：按部件聚合遗物来源 [(部件英文名, [{relic, rarity, chance}])]"""
    try:
        data = relics.load() or {}
    except Exception:
        return []
    by_item = data.get("by_item") or {}
    nm = (en_name or "").strip().lower()
    if not nm:
        return []
    has_prime = "prime" in nm
    out = []
    for k, v in by_item.items():
        kl = k.lower()
        if kl == nm or kl.startswith(nm + " "):
            if ("prime" in kl) != has_prime:
                continue
            out.append((k, v))
    return out


def _en_part_zh(en_item, base):
    """Excalibur Chassis Blueprint → 机体 蓝图；Braton Blueprint → 蓝图"""
    rest = en_item
    if base and en_item.lower().startswith(base.lower()):
        rest = en_item[len(base):].strip()
    if not rest:
        return "本体"
    out = []
    for w in rest.split():
        out.append(_PART_ZH.get(w, w))
    return " ".join(out)


class App:
    def __init__(self, root):
        self.root = root
        self._install_error_hooks()
        root.title(f"WF-Assistant v{config.VERSION} · Warframe 市场交易助手")
        self.settings = config.load_settings()
        # ---- 分辨率/DPI 适配 + 用户界面缩放 ----
        # 用户缩放 ui_scale（默认 1.0；设置里或 Ctrl + = / - / 0 调整）：字体（tk scaling）与窗口/头图同比例放大缩小
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        try:
            _tk_sc = float(root.tk.call("tk", "scaling"))
        except Exception:
            _tk_sc = 1.3339
        try:
            _zoom = float(self.settings.get("ui_scale", 1.0) or 1.0)
        except Exception:
            _zoom = 1.0
        _zoom = max(0.75, min(1.6, _zoom))
        self._zoom = _zoom
        if abs(_zoom - 1.0) > 0.001:
            try:
                root.tk.call("tk", "scaling", max(0.8, _tk_sc * _zoom))
            except Exception:
                pass
        scale = max(1.0, dpi / 96.0, _tk_sc / 1.3339) * _zoom
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        self._ui_scale = scale
        self._screen_w, self._screen_h = sw, sh
        # 小屏（<900 高，如 1366x768 / 1280x720）：默认最大化 + 紧凑头图，腾出内容空间
        self._compact_ui = (sh < 900) or (sw < 1280)
        base_w, base_h = 960, 840
        win_w = min(int(base_w * scale), int(sw * 0.96))
        win_h = min(int(base_h * scale), int(sh * 0.92))
        min_w = min(int(820 * scale), sw)
        min_h = min(int(560 * scale), sh)
        _geom = str(self.settings.get("geometry") or "").strip()
        _restored = False
        try:
            _gm_zoom = float(self.settings.get("geometry_zoom", 1.0) or 1.0)
        except Exception:
            _gm_zoom = 1.0
        try:
            _m = re.match(r"^(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)?$", _geom)
            if _m and abs(_gm_zoom - _zoom) < 0.01:
                _w, _h = int(_m.group(1)), int(_m.group(2))
                # 只有「在当前屏幕内、且不会窄到显示不全」的保存尺寸才恢复（缩放变了就不套用旧尺寸）
                if min_w <= _w <= sw and min_h <= _h <= int(sh * 0.96):
                    root.geometry(_geom)
                    _restored = True
        except Exception:
            _restored = False
        if not _restored:
            root.geometry(f"{win_w}x{win_h}")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.minsize(min_w, min_h)
        root.resizable(True, True)
        # 全局鼠标滚轮：指针在任何滚动区上都能滚（修「只能拉滚动条、滚轮无效」）
        try:
            root.bind_all("<MouseWheel>", self._on_mousewheel)
        except Exception:
            pass
        # 界面缩放快捷键：Ctrl + = 放大 / Ctrl + - 缩小 / Ctrl + 0 恢复 100%（保存后自动重启生效）
        try:
            root.bind_all("<Control-equal>", lambda e: (self._zoom_step(1), "break")[1])
            root.bind_all("<Control-plus>", lambda e: (self._zoom_step(1), "break")[1])
            root.bind_all("<Control-minus>", lambda e: (self._zoom_step(-1), "break")[1])
            root.bind_all("<Control-Key-0>", lambda e: (self._zoom_step(0), "break")[1])
        except Exception:
            pass
        root.configure(bg=TH["bg"])
        api.set_lang(self.settings.get("language", "zh"))
        config.log.info("应用启动")
        self._sync_changelog()

        # 窗口图标
        try:
            root.iconbitmap(resource_path("app_icon.ico"))
        except Exception:
            pass

        self._setup_style()

        # 顶部：平色（不要头图/花纹，素）
        HEADER_BG = TH["bg"]
        _compact = bool(getattr(self, "_compact_ui", False))
        _sc = float(getattr(self, "_ui_scale", 1.0) or 1.0)
        _hdr_h = int((86 if _compact else 102) * _sc)
        header = tk.Frame(root, bg=HEADER_BG, height=_hdr_h)
        header.pack(fill="x")
        header.pack_propagate(False)
        _logo_sz = int((40 if _compact else 48) * _sc)
        try:
            from PIL import Image as _Img2
            ico = _Img2.open(resource_path("logo.png")).resize((_logo_sz, _logo_sz), _Img2.LANCZOS)
            self._header_icon = ImageTk.PhotoImage(ico)
            tk.Label(header, image=self._header_icon, bg=HEADER_BG, bd=0).pack(
                side="left", padx=(int(16 * _sc), int(10 * _sc)), pady=(5 if _compact else 9))
        except Exception:
            pass
        # 登录区（右侧）：两行状态 + 一行控件（语言/状态/帮助/登录）——先 pack，保证窗口窄时不被挤掉
        login_box = tk.Frame(header, bg=HEADER_BG)
        login_box.pack(side="right", padx=(6, 8 if _compact else 16), pady=(5 if _compact else 8, 3))
        tbox = tk.Frame(header, bg=HEADER_BG)
        tbox.pack(side="left", pady=(5 if _compact else 9))
        tk.Label(tbox, text="WF-ASSISTANT", bg=HEADER_BG, fg=TH["brand"],
                 font=("Microsoft YaHei UI", 15 if _compact else 18, "bold")).pack(anchor="w")
        tk.Label(tbox, text="WARFRAME 市场交易助手  ·  非官方", bg=HEADER_BG, fg=TH["faint3"],
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(1, 0))
        link_row = tk.Frame(tbox, bg=HEADER_BG)
        link_row.pack(anchor="w")
        _chip = HEADER_BG
        _lrow = tk.Frame(login_box, bg=HEADER_BG)
        _lrow.pack(anchor="e", pady=(0, 4))
        self.login_state = tk.StringVar()
        tk.Label(_lrow, textvariable=self.login_state, bg=_chip, fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9), padx=0, pady=2).pack(side="right")
        self.wm_state = tk.StringVar(value="在线状态：未连接")
        tk.Label(_lrow, textvariable=self.wm_state, bg=_chip, fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8), padx=0, pady=2).pack(side="right", padx=(0, 12))
        # 语言 + 状态 + 帮助 + 登录（同一行）
        lang_row = tk.Frame(login_box, bg=HEADER_BG)
        lang_row.pack(anchor="e", pady=(2, 0))
        tk.Label(lang_row, text="语言", bg=HEADER_BG, fg=TH["faint3"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        self.lang_var = tk.StringVar(
            value="English" if str(self.settings.get("language", "zh")).startswith("en") else "中文")
        lang_cb = ttk.Combobox(lang_row, textvariable=self.lang_var, state="readonly",
                               width=6, values=["中文", "English"], takefocus=0)
        lang_cb.pack(side="left")
        lang_cb.bind("<<ComboboxSelected>>", lambda e: (self._on_lang_change(), self._combo_done(e)))
        tk.Label(lang_row, text=" 状态", bg=HEADER_BG, fg=TH["faint3"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 4))
        _st_saved = str(self.settings.get("wm_status", "游戏中"))
        if _st_saved not in ("游戏中", "在线", "不可见"):
            _st_saved = "游戏中"
        self.status_var = tk.StringVar(value=_st_saved)
        status_cb = ttk.Combobox(lang_row, textvariable=self.status_var, state="readonly",
                                 width=6, values=["游戏中", "在线", "不可见"], takefocus=0)
        status_cb.pack(side="left")
        status_cb.bind("<<ComboboxSelected>>", lambda e: (self._set_wm_status(), self._combo_done(e)))
        tk.Button(lang_row, text="⚙", command=self.show_settings, width=2,
                  bg=HEADER_BG, fg=TH["fg3"], bd=0, padx=6, pady=1,
                  font=("Microsoft YaHei UI", 9), cursor="hand2",
                  activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                  relief="flat", highlightthickness=0).pack(side="left", padx=(8, 2))
        tk.Button(lang_row, text="?", command=self.show_help, width=2,
                  bg=HEADER_BG, fg=TH["fg3"], bd=0, padx=6, pady=1,
                  font=("Microsoft YaHei UI", 9), cursor="hand2",
                  activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                  relief="flat", highlightthickness=0).pack(side="left", padx=(2, 4))
        tk.Button(lang_row, text="💬 话术", command=self.show_quick_replies, bd=0,
                  bg=HEADER_BG, fg=TH["fg3"], padx=6, pady=1,
                  font=("Microsoft YaHei UI", 9), cursor="hand2",
                  activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                  relief="flat", highlightthickness=0).pack(side="left", padx=(2, 4))
        ttk.Button(lang_row, text="登录 / 刷新令牌", command=self.open_login_dialog,
                   style="Accent.TButton", width=15).pack(side="left")
        # 赞助 / 分享（左侧标题下方）
        tk.Button(link_row, text="♥ 赞助", bd=0, bg=HEADER_BG, fg=TH["brand2"],
                  font=("Microsoft YaHei UI", 8), activebackground=HEADER_BG,
                  cursor="hand2", command=self.show_sponsor).pack(side="left", padx=(0, 12))
        tk.Button(link_row, text="↗ 分享", bd=0, bg=HEADER_BG, fg=TH["muted"],
                  font=("Microsoft YaHei UI", 8), activebackground=HEADER_BG,
                  cursor="hand2", command=self.show_share).pack(side="left")
        self._refresh_login_state()

        # 底部状态栏（平色）
        status_bar = tk.Frame(root, bg=TH["bg"])
        status_bar.pack(fill="x", side="bottom")
        self.status = tk.StringVar(value="就绪")
        tk.Label(status_bar, textvariable=self.status, anchor="w", bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=14, pady=5)
        tk.Label(status_bar, text=f"v{config.VERSION} · 非官方工具", bg=TH["bg"], fg=TH["faint"],
                 font=("Microsoft YaHei UI", 9)).pack(side="right", padx=14, pady=5)
        tk.Frame(root, bg=TH["subtle"], height=1).pack(side="bottom", fill="x")

        # 导航栏：平色单行（无底色块 / 无下划线；选中 = 金棕字加粗）
        NAV_BG = TH["bg"]
        self.nav_bar = tk.Frame(root, bg=NAV_BG)
        self.nav_bar.pack(fill="x")
        self.content = tk.Frame(root, bg=TH["bg"])
        # 页面标题（大标题 + 小字说明，无竖条）
        self.page_head = tk.Frame(root, bg=TH["bg"])
        self.page_head.pack(fill="x", padx=16, pady=(10, 0))
        self.page_title = tk.StringVar(value="")
        tk.Label(self.page_head, textvariable=self.page_title, bg=TH["bg"], fg=TH["title"],
                 font=("Microsoft YaHei UI", 15, "bold")).pack(side="left")
        self.page_sub = tk.StringVar(value="")
        tk.Label(self.page_head, textvariable=self.page_sub, bg=TH["bg"], fg=TH["faint2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0), pady=(6, 0))
        self._page_meta = {
            "百科": ("📖 百科", "查价 · 获取方式 · 遗物查询 · 对照表"),
            "行情": ("📊 行情 · 排行", "一周销量榜 · 价格总榜 · 分类价格榜（Mod / 赋能 / 战甲 / 武器 / 遗物 / 其他，有等级的分等级展示）"),
            "上架": ("🏷️ 上架", "手动上架 / 截图批量上架（出售 · 求购）"),
            "自动跟价·监控": ("📈 自动跟价 · 监控", "自动跟价 · 目标价提醒 · 成交 / 下架记录"),
            "我的订单": ("🧾 我的订单", "查看 / 改价 / 已售（自动减数量·自动补货）/ 批量操作 / 导出 CSV"),
            "紫卡": ("🔮 紫卡", "搜索 + 分析 · 词条评分 · 参考价 · 裸卡查价"),
            "玄骸搜索": ("💀 玄骸搜索", "玄骸（赤毒）/ 姐妹（信条）玩家拍卖"),
            "世界状态": ("🪐 世界状态", "循环 · 入侵 · 裂隙 · 虚空商人 …"),
            "赏金": ("🎯 赏金", "任务类型 · 当前轮次奖励 · 全部轮次奖励"),
            "商人": ("🏪 商人", "信条 / 终幕轮换 · Baro · Darvo · 瓦奇娅 · 泰辛 · 言录使"),
        }
        self.content.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.nav_buttons, self.tab_frames, self.nav_wraps, self.nav_inds = [], [], [], []
        tabs = [
            ("百科", self.build_price_tab, 1),
            ("行情", self.build_market_tab, 1),
            ("上架", self.build_list_shot_tab, 1),
            ("自动跟价·监控", self.build_auto_watch_tab, 1),
            ("我的订单", self.build_orders_tab, 1),
            ("紫卡", self.build_riven_tab, 1),
            ("玄骸搜索", self.build_lich_tab, 1),
            ("世界状态", self.build_world_tab, 1),
            ("赏金", self.build_bounty_tab, 1),
            ("商人", self.build_vendor_tab, 1),
        ]
        for i, (name, builder, row) in enumerate(tabs):
            frame = builder(self.content)
            self.tab_frames.append(frame)
            wrap = tk.Frame(self.nav_bar, bg=NAV_BG)
            wrap.pack(side="left", fill="x", expand=True)
            ind = tk.Frame(wrap, bg=NAV_BG, height=0)
            ind.pack(side="bottom", fill="x")
            btn = tk.Button(wrap, text=name, bd=0, bg=NAV_BG, fg=TH["muted"],
                            font=("Microsoft YaHei UI", 9 if _compact else 10),
                            padx=4, pady=8 if _compact else 10,
                            activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                            cursor="hand2", relief="flat", highlightthickness=0)
            btn.pack(side="top", fill="x", expand=True)
            btn.bind("<Button-1>", lambda e, idx=i: self.switch_tab(idx))
            self.nav_buttons.append(btn)
            self.nav_wraps.append(wrap)
            self.nav_inds.append(ind)
        _last = self.settings.get("last_tab", 0)
        try:
            _last = int(_last)
        except Exception:
            _last = 0
        # v1.4.0：v1.3.8 的 10 页（查价·百科/上架/对照表/…）→ v1.4.0（百科/行情/上架/…）：只动前 3 个下标
        if not self.settings.get("tabmap_v140"):
            if _last == 1:
                _last = 2
            elif _last == 2:
                _last = 0
            self.settings["tabmap_v140"] = True
            try:
                config.save_settings(self.settings)
            except Exception:
                pass
        if not (0 <= _last < len(self.tab_frames)):
            _last = 0
        self.switch_tab(_last)
        self.root.bind("<Control-f>", self._focus_search)
        self.root.bind("<F5>", self._refresh_current)

        self._update_info = None
        self._pending_update = None
        self._manual_update_check = False
        # 后台任务
        threading.Thread(target=self._cleanup_residue, daemon=True).start()
        threading.Thread(target=load_items, daemon=True).start()
        threading.Thread(target=self._check_update, daemon=True).start()
        self.root.after(3000, lambda: threading.Thread(target=self._auto_update_check,
                                                       daemon=True).start())
        # 在线状态常驻连接（网页上「游戏中」靠这个保持）
        self.ws_keeper = wsmod.StatusKeeper(on_change=self._on_wm_state_change)
        self.root.after(1200, self._start_ws_keeper)
        # 保存过账号密码且当前没令牌 → 自动用账号密码登录（官方接口）
        self.root.after(2200, lambda: threading.Thread(target=self._auto_account_login, daemon=True).start())
        # 自动跟价：上次开着就自动恢复
        self.root.after(3500, self._auto_resume)
        # 托盘常驻（关窗口最小化到托盘，保持在线 + 跟价）
        self.tray = None
        self._tray_hint_shown = False
        self._tray_alert = False
        self._started_minimized = False
        self.root.after(500, self._init_tray)
        # 订单成交 / 未读通知 / 目标价监控（每 2 分钟）
        self.watcher = None
        self.root.after(900, self._init_watch)
        # 7 天官网登录保护提醒（WM 规则：7 天不登录网站订单会被隐藏）
        self.root.after(6500, self._check_site_login_reminder)
        # 游戏进程联动在线状态（游戏运行=游戏中；退出=在线）
        self._game_prev = None
        self.root.after(4500, self._game_tick)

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
        tk.Label(frame, text="最近：", bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        for term in lst[:6]:
            b = tk.Button(frame, text=term, bd=0, bg=TH["subtle"], fg=TH["fg2"],
                          font=("Microsoft YaHei UI", 8), padx=6, pady=1,
                          cursor="hand2", activebackground=TH["border"],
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
        elif name == "自动跟价·监控":
            self._refresh_watch_tab()
        elif name == "百科":
            if self.price_entry.get().strip():
                self.do_price()
        elif name == "行情":
            self.do_market_refresh()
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
        if name == "百科":
            if getattr(self, "_ba_mode", "price") == "check":
                self.check_list.focus_set()
            else:
                self.price_entry.focus_set()
        elif name == "上架":
            self.list_item.focus_set()
        elif name == "紫卡":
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
        _nf = 9 if getattr(self, "_compact_ui", False) else 10
        for i, btn in enumerate(self.nav_buttons):
            if i == idx:
                btn.config(bg=TH["bg"], fg=TH["accent_mid"],
                           font=("Microsoft YaHei UI", _nf, "bold"),
                           activeforeground=TH["accent_mid"], activebackground=TH["bg"])
            else:
                btn.config(bg=TH["bg"], fg=TH["muted"],
                           font=("Microsoft YaHei UI", _nf),
                           activeforeground=TH["accent_hi"], activebackground=TH["hover"])
        for i, ind in enumerate(getattr(self, "nav_inds", [])):
            try:
                ind.config(bg=TH["bg"])
            except Exception:
                pass
        try:
            _nm = self.nav_buttons[idx].cget("text")
            _t, _s = (getattr(self, "_page_meta", {}) or {}).get(_nm, (_nm, ""))
            self.page_title.set(_t)
            self.page_sub.set(_s)
        except Exception:
            pass
        # 切到「我的订单」自动刷新（有登录态时）
        try:
            if (self.nav_buttons[idx].cget("text") == "我的订单"
                    and hasattr(self, "orders_state") and auth.has_token()):
                self.do_refresh_orders()
        except Exception:
            pass
        # 切到「自动跟价·监控」刷新监控列表
        try:
            if self.nav_buttons[idx].cget("text") == "自动跟价·监控" and hasattr(self, "watch_inner"):
                self._refresh_watch_tab()
        except Exception:
            pass

    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        BG = TH["bg"]; CARD = TH["card"]; FG = TH["fg"]
        SEL = TH["sel"]; SEL_FG = TH["sel_fg"]
        MUTED = TH["muted"]; LINE = TH["border"]; ACC = TH["accent"]
        # tk 经典控件默认色：没显式指定颜色的 Text/Listbox/Entry/Checkbutton 等也统一成当前主题
        for pat, val in [
            ("*Text.background", CARD), ("*Text.foreground", FG), ("*Text.insertBackground", FG),
            ("*Text.selectBackground", SEL), ("*Text.selectForeground", SEL_FG),
            ("*Listbox.background", CARD), ("*Listbox.foreground", FG),
            ("*Listbox.selectBackground", SEL), ("*Listbox.selectForeground", SEL_FG),
            ("*Entry.background", CARD), ("*Entry.foreground", FG), ("*Entry.insertBackground", FG),
            ("*Entry.selectBackground", SEL), ("*Entry.selectForeground", SEL_FG),
            ("*Checkbutton.background", BG), ("*Checkbutton.foreground", FG),
            ("*Checkbutton.activebackground", BG), ("*Checkbutton.activeforeground", TH["accent_hi"]),
            ("*Checkbutton.selectcolor", CARD),
            ("*Radiobutton.background", BG), ("*Radiobutton.foreground", FG),
            ("*Radiobutton.activebackground", BG), ("*Radiobutton.activeforeground", TH["accent_hi"]),
            ("*Radiobutton.selectcolor", CARD),
            ("*Label.background", BG), ("*Label.foreground", FG),
            ("*Frame.background", BG), ("*Toplevel.background", BG),
            ("*Button.background", BG), ("*Button.foreground", FG),
            ("*Button.activebackground", TH["hover"]), ("*Button.activeforeground", TH["accent_hi"]),
            ("*Canvas.background", BG),
            ("*Menu.background", CARD), ("*Menu.foreground", FG),
            ("*Menu.activeBackground", SEL), ("*Menu.activeForeground", SEL_FG),
            ("*TCombobox*Listbox.background", CARD), ("*TCombobox*Listbox.foreground", FG),
            ("*TCombobox*Listbox.selectBackground", SEL), ("*TCombobox*Listbox.selectForeground", SEL_FG),
            ("*TCombobox*Listbox.font", "Microsoft YaHei UI 9"),
        ]:
            try:
                self.root.option_add(pat, val)
            except Exception:
                pass
        style.configure(".", font=("Microsoft YaHei UI", 9), background=BG, foreground=FG)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Opt.TCheckbutton", background=BG, foreground=FG,
                        indicatorbackground=CARD, indicatorforeground=TH["accent2"],
                        font=("Microsoft YaHei UI", 9))
        style.map("Opt.TCheckbutton", background=[("active", BG)],
                  foreground=[("active", TH["accent_hi"])],
                  indicatorbackground=[("selected", TH["subtle"]), ("active", TH["card"])])
        style.configure("TCheckbutton", background=BG, foreground=TH["fg2"],
                        indicatorbackground=CARD, indicatorforeground=TH["accent2"])
        style.map("TCheckbutton", background=[("active", BG)], foreground=[("active", TH["accent_hi"])],
                  indicatorbackground=[("selected", TH["subtle"]), ("active", TH["card"])])
        style.configure("TRadiobutton", background=BG, foreground=TH["fg2"],
                        font=("Microsoft YaHei UI", 9),
                        indicatorbackground=CARD, indicatorforeground=TH["accent2"])
        style.map("TRadiobutton", background=[("active", BG)], foreground=[("active", TH["accent_hi"])],
                  indicatorbackground=[("selected", TH["subtle"]), ("active", TH["card"])])
        # 常规按钮：无填充（同底色）+ 细描边，主字色
        style.configure("TButton", padding=(14, 6), font=("Microsoft YaHei UI", 9),
                        background=BG, foreground=TH["fg2"],
                        bordercolor=TH["btn_border"], lightcolor=TH["btn_border"], darkcolor=TH["btn_border"],
                        relief="solid", borderwidth=1)
        style.map("TButton",
                  background=[("disabled", BG), ("pressed", TH["card"]), ("active", TH["hover"])],
                  foreground=[("disabled", TH["faint"]), ("active", TH["fg"])],
                  bordercolor=[("disabled", TH["subtle"]), ("active", TH["border_hover"])],
                  lightcolor=[("active", TH["border_hover"])], darkcolor=[("active", TH["border_hover"])])
        # 主按钮：无填充 —— 强调色字加粗 + 强调色细描边
        style.configure("Accent.TButton", background=BG, foreground=ACC,
                        borderwidth=1, bordercolor=TH["accent_border"],
                        lightcolor=TH["accent_border"], darkcolor=TH["accent_border"],
                        relief="solid", padding=(14, 6), font=("Microsoft YaHei UI", 9, "bold"))
        style.map("Accent.TButton",
                  background=[("disabled", BG), ("pressed", TH["card"]), ("active", TH["hover"])],
                  foreground=[("disabled", TH["faint"]), ("active", TH["accent_hi"])],
                  bordercolor=[("disabled", TH["subtle"]), ("active", TH["accent_border_hi"])],
                  lightcolor=[("active", TH["accent_border_hi"])], darkcolor=[("active", TH["accent_border_hi"])])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 8), font=("Microsoft YaHei UI", 9),
                        background=BG, foreground=MUTED)
        style.map("TNotebook.Tab",
                  background=[("selected", BG)],
                  foreground=[("selected", TH["accent_mid"])],
                  expand=[("selected", (0, 0, 0, 0))])
        style.configure("TEntry", padding=5, fieldbackground=CARD, foreground=FG,
                        bordercolor=LINE, lightcolor=BG, darkcolor=CARD,
                        insertcolor=FG)
        style.map("TEntry",
                  fieldbackground=[("disabled", TH["field_disabled"])],
                  foreground=[("disabled", TH["faint"])],
                  bordercolor=[("focus", TH["accent_border"])])
        style.configure("TCombobox", padding=5, fieldbackground=CARD, foreground=FG,
                        background=CARD, arrowcolor=TH["muted2"],
                        bordercolor=LINE, lightcolor=BG, darkcolor=CARD,
                        selectbackground=SEL, selectforeground=SEL_FG, insertcolor=FG)
        style.map("TCombobox",
                  fieldbackground=[("readonly", CARD), ("disabled", TH["field_disabled"])],
                  foreground=[("readonly", FG), ("disabled", TH["faint"])],
                  background=[("active", TH["subtle"]), ("readonly", CARD), ("pressed", TH["subtle"])],
                  arrowcolor=[("active", TH["accent_hi"]), ("pressed", TH["accent_hi"])],
                  selectbackground=[("readonly", SEL)],
                  selectforeground=[("readonly", SEL_FG)],
                  bordercolor=[("focus", TH["accent_border"])])
        style.configure("TSeparator", background=TH["subtle"])
        # 滚动条
        for sname in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            try:
                style.configure(sname, background=TH["line"], troughcolor=BG,
                                bordercolor=BG, arrowcolor=TH["muted"],
                                lightcolor=TH["border"], darkcolor=TH["line"])
                style.map(sname, background=[("active", TH["border"]), ("pressed", TH["border3"])],
                          arrowcolor=[("active", TH["accent_hi"])])
            except Exception:
                pass

    def _on_mousewheel(self, event):
        """全局鼠标滚轮：指针在哪个滚动区（Canvas）上就滚哪个；Text/Listbox/下拉框保持原生行为"""
        try:
            w = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:
            return
        if w is None:
            return
        try:
            cls = w.winfo_class()
        except Exception:
            return
        if cls in ("Text", "Listbox", "Treeview", "TCombobox", "TSpinbox", "TEntry", "Entry"):
            return
        cur = w
        for _ in range(18):
            if cur is None:
                break
            try:
                if cur.winfo_class() == "Canvas":
                    try:
                        has_sb = bool(cur.cget("yscrollcommand"))
                    except Exception:
                        has_sb = False
                    if has_sb:
                        d = int(-event.delta / 120)
                        if d == 0:
                            d = -1 if event.delta > 0 else 1
                        try:
                            cur.yview_scroll(d, "units")
                        except Exception:
                            pass
                        return "break"
                cur = cur.master
            except Exception:
                break
        return None

    # ---------- 检查更新 / 自动更新 ----------
    def _open_release_page(self):
        try:
            import webbrowser
            webbrowser.open("https://github.com/wyz770928792/wf-assistant/releases/latest")
        except Exception:
            pass

    def _check_update(self):
        """启动时检查更新（后台线程）→ 有新版按设置提示"""
        try:
            import update
            info = update.fetch_update_info()
            if not info:
                return
            v = info["version"]
            try:
                info["_changelog"] = update.fetch_changelog(info, timeout=8)
            except Exception:
                info["_changelog"] = ""
            self._update_info = info
            config.log.info(f"发现新版本 {v}（当前 {config.VERSION}）")
            self.root.after(0, lambda: self._on_update_found(info))
        except Exception:
            pass

    def _on_update_found(self, info):
        """发现新版本：开着自动更新就提示；最小化在托盘时先记着，打开窗口再提示"""
        v = info.get("version")
        if not v:
            return
        if not self.settings.get("auto_update", True):
            try:
                self.status.set(f"发现新版本 v{v}（设置里可检查更新）")
            except Exception:
                pass
            return
        if (not getattr(self, "_manual_update_check", False)
                and self.settings.get("skip_update_version") == v):
            try:
                self.status.set(f"发现新版本 v{v}（已跳过；设置 → 检查更新 可手动更新）")
            except Exception:
                pass
            return
        try:
            shown = bool(self.root.winfo_viewable())
        except Exception:
            shown = True
        if not shown:
            self._pending_update = info
            try:
                self._notify(f"发现新版本 v{v}", "点托盘「显示主界面」即可一键更新（数据/登录保留）", sound=False)
            except Exception:
                pass
            return
        self._prompt_update(info)

    def _prompt_update(self, info):
        v = info.get("version")
        cur = config.VERSION
        self._pending_update = None
        # 本次更新内容（release 的 更新日志.txt 资产，失败用 release 说明）→ 弹窗里展示摘要
        _chg_block = ""
        try:
            chg = (info.get("_changelog") or "").strip()
            if chg:
                clean = []
                for ln in chg.splitlines():
                    s2 = re.sub(r"^[#>\-\*\s•·]+", "", ln).strip().replace("**", "").replace("`", "")
                    if s2:
                        clean.append(s2)
                    if sum(len(x) + 1 for x in clean) > 560:
                        break
                if clean:
                    _chg_block = "\n\n—— 本次更新内容 ——\n" + "\n".join(clean)[:640]
        except Exception:
            _chg_block = ""
        if not getattr(sys, "frozen", False):
            # 源码运行模式：不能自己替换源码，改为打开下载页
            try:
                ok = messagebox.askyesno(
                    "发现新版本",
                    f"新版本 v{v} 已发布（当前 v{cur}）。\n\n当前是源码运行模式，无法自动替换；是否打开 GitHub 下载页？" + _chg_block,
                    parent=self.root)
            except Exception:
                ok = False
            if ok:
                self._open_release_page()
            return
        try:
            r = messagebox.askyesnocancel(
                "发现新版本",
                f"新版本 v{v} 已发布（当前 v{cur}）\n\n是否现在自动更新？\n\n"
                f"· 「是」：后台下载并自动重启（自动选源：GitHub / 本机代理 / 国内镜像；设置/登录/订单都不受影响）\n"
                f"· 「否」：跳过这个版本（以后可在 设置 → 检查更新 手动更新）\n"
                f"· 「取消」：下次启动再提醒" + _chg_block,
                parent=self.root)
        except Exception:
            r = None
        if r is True:
            self._do_auto_update(info)
        elif r is False:
            try:
                self.settings["skip_update_version"] = v
                config.save_settings(self.settings)
                self.status.set(f"已跳过 v{v}（设置 → 检查更新 可手动更新）")
            except Exception:
                pass

    def _do_auto_update(self, info=None):
        """自动更新：下载新版 exe → 校验 SHA256 → 退出并替换 → 自动重启（数据/登录保留）"""
        info = info or getattr(self, "_update_info", None)
        if not info:
            return
        v = info.get("version")
        if not getattr(sys, "frozen", False):
            self._open_release_page()
            return
        target = sys.executable
        assets = info.get("assets") or {}
        url = assets.get("WF-Assistant.exe")
        if not url:
            messagebox.showwarning("自动更新", "新版本没有找到可下载的程序文件，请到 GitHub Releases 手动下载。",
                                   parent=self.root)
            self._open_release_page()
            return
        if getattr(self, "_updating", False):
            return                      # 已经在更新中（防重复点）
        self._updating = True
        upd_dir = os.path.join(config.CONFIG_DIR, "update")
        try:
            os.makedirs(upd_dir, exist_ok=True)
        except Exception:
            pass
        tmp_path = os.path.join(upd_dir, "WF-Assistant.exe.new")
        prog = {"got": 0, "total": 0}   # 失败时告诉用户「已经下了多少 MB」
        self.status.set(f"正在下载新版本 v{v} …")
        config.log.info(f"自动更新：开始下载 v{v}")

        def work():
            ok, err = False, ""
            try:
                import hashlib
                import update as upd
                # ① 拿官方 SHA256 来校验大文件（镜像改不了包）：
                #    优先用 GitHub API 返回的 asset digest（官方值，快）；没有再取 SHA256SUMS.txt（GitHub→镜像）
                want = (info.get("digests") or {}).get("WF-Assistant.exe")
                want = want.upper() if want else None
                if not want:
                    sha_url = assets.get("SHA256SUMS.txt")
                    if sha_url:
                        sha_txt = upd.fetch_text(sha_url, timeout=20)
                        if sha_txt:
                            for line in sha_txt.splitlines():
                                parts = line.strip().split()
                                if len(parts) >= 2 and parts[-1] == "WF-Assistant.exe":
                                    want = parts[0].upper()
                                    break
                # ② 依次尝试：系统网络(GitHub) → 本机代理端口 → 国内镜像；太慢/失败 → 自动换下一个
                plan = upd.download_plan(url)
                errors = []
                got_ok = False
                for ci, item in enumerate(plan):
                    cand = item.get("url")
                    src = item.get("label") or ("源%d" % (ci + 1))
                    cpx = item.get("proxies")
                    try:
                        self.root.after(0, lambda s=src: self.status.set(f"正在下载新版本 v{v} …（来源：{s}）"))
                        r = requests.get(cand, timeout=20, stream=True, proxies=cpx,
                                         headers={"User-Agent": "WF-Assistant/" + config.VERSION})
                        r.raise_for_status()
                        total = int(r.headers.get("content-length") or 0)
                        got = 0
                        last = 0.0
                        t_start = time.time()
                        with open(tmp_path, "wb") as f:
                            for chunk in r.iter_content(1024 * 256):
                                if not chunk:
                                    continue
                                f.write(chunk)
                                got += len(chunk)
                                prog["got"] = got
                                prog["total"] = total
                                now = time.time()
                                if now - last > 0.5:
                                    last = now
                                    pct = int(got * 100 / total) if total else 0
                                    self.root.after(0, lambda p=pct, s=src: self.status.set(
                                        f"正在下载新版本 v{v} … {p}%（来源：{s}）"))
                                if got < 1024 * 1024 and now - t_start > 15:
                                    raise RuntimeError("这个源太慢（15 秒不到 1MB），换下一个")
                                if now - t_start > 600:
                                    raise RuntimeError("下载超时（10 分钟）")
                        if total and got != total:
                            raise RuntimeError(f"下载不完整（{got}/{total}）")
                        got_ok = True
                        break
                    except Exception as e:
                        errors.append(f"{src}: {str(e)[:44]}")
                        try:
                            if os.path.exists(tmp_path):
                                os.remove(tmp_path)
                        except Exception:
                            pass
                        continue
                if not got_ok:
                    _er = "；".join(errors[:5]) + ((" …等 %d 个源" % len(errors)) if len(errors) > 5 else "")
                    raise RuntimeError("所有下载源都失败/太慢（试了 %d 个源：%s）" % (len(errors), _er))
                # ③ 校验 SHA256（官方哈希；拿不到哈希就不冒风险）
                if not want:
                    raise RuntimeError("拿不到官方 SHA256 校验值（GitHub/镜像都不通），已取消以保证安全")
                h = hashlib.sha256()
                with open(tmp_path, "rb") as f:
                    for b in iter(lambda: f.read(1024 * 512), b""):
                        h.update(b)
                if h.hexdigest().upper() != want:
                    raise RuntimeError("新版本文件校验失败（SHA256 不匹配），已取消更新")
                # 目标目录可写？（老版本装到 Program Files 时不可写）
                try:
                    probe = os.path.join(os.path.dirname(target), ".wf_write_test")
                    with open(probe, "w") as f:
                        f.write("ok")
                    os.remove(probe)
                except Exception:
                    raise RuntimeError("当前安装目录不可写（旧版可能装到了 Program Files）：请到 GitHub Releases 下载新版安装包手动安装")
                # 写替换脚本：等旧进程退出 → 覆盖 exe → 启动新版 → 清理
                bat = os.path.join(upd_dir, "apply_update.bat")
                lines = [
                    "@echo off",
                    "cd /d \"%~dp0\"",
                    "set \"NEW=%~dp0WF-Assistant.exe.new\"",
                    "set \"TARGET=%~1\"",
                    "for /L %%i in (1,1,90) do (",
                    "  copy /Y \"%NEW%\" \"%TARGET%\" >nul 2>&1",
                    "  if not errorlevel 1 goto :ok",
                    "  ping -n 2 127.0.0.1 >nul",
                    ")",
                    "exit /b 1",
                    ":ok",
                    "rem 清掉旧进程（PyInstaller onefile）的环境变量：否则新 exe 会沿用旧解包目录（已删）→ 报 Failed to load Python DLL",
                    "set \"_PYI_APPLICATION_HOME_DIR=\"",
                    "set \"_PYI_ARCHIVE_FILE=\"",
                    "set \"_PYI_PARENT_PROCESS_LEVEL=\"",
                    "set \"_MEIPASS2=\"",
                    "start \"\" \"%TARGET%\"",
                    "del \"%NEW%\" >nul 2>&1",
                    "del \"%~f0\" >nul 2>&1",
                ]
                with open(bat, "w", encoding="gbk", errors="ignore") as f:
                    f.write("\r\n".join(lines) + "\r\n")
                import subprocess
                flags = 0
                for nm in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
                    flags |= getattr(subprocess, nm, 0)
                # 给替换脚本 / 新 exe 一个干净的环境（去掉 PyInstaller 解包相关的变量，避免新 exe 复用旧 _MEI 目录）
                env2 = dict(os.environ)
                for _k in ("_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE",
                           "_PYI_PARENT_PROCESS_LEVEL", "_MEIPASS2"):
                    env2.pop(_k, None)
                subprocess.Popen(["cmd", "/c", bat, target], creationflags=flags,
                                 close_fds=True, cwd=upd_dir, env=env2)
                ok = True
            except Exception as e:
                err = str(e)[:560]

            def done():
                self._updating = False
                if ok:
                    config.log.info(f"自动更新：v{v} 下载完成，退出并替换重启 …")
                    self.status.set("下载完成，正在重启到新版本…")
                    self.root.after(400, self._quit_app)
                else:
                    config.log.error(f"自动更新失败：{err}")
                    try:
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                    except Exception:
                        pass
                    self.status.set("自动更新失败")
                    try:
                        self._show_update_fail(err, prog.get("got", 0), v, info)
                    except Exception:
                        pass
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _show_update_fail(self, err, got, v, info):
        """自动更新失败弹窗：显示已下载多少 MB + 三个选项：
        「是」= 浏览器打开安装包镜像直链（下好双击安装）
        「否」= 立即重试（重新按全部源依次试）
        「取消」= 关闭（设置→检查更新 可再试 / 手动下载）"""
        try:
            import update as upd
            mirrors = list(getattr(upd, "MIRRORS", []) or [])
            repo = getattr(config, "REPO", "")
            tag = "v" + str(v or "")
            gh_page = f"https://github.com/{repo}/releases/tag/{tag}"
            gh_dl = (f"https://github.com/{repo}/releases/download/{tag}/WF-Assistant-Setup-{v}.exe")
            links = [m.rstrip("/") + "/" + gh_dl for m in mirrors[:3]]
        except Exception:
            gh_page, links = "https://github.com/wyz770928792/wf-assistant/releases", []
        try:
            got_mb = max(0.0, float(got or 0) / 1048576.0)
        except Exception:
            got_mb = 0.0
        msg = (
            f"{err}\n\n"
            f"已下载 {got_mb:.1f} MB（没下完，不完整文件已删除；旧版未被改动，设置/登录/订单都在）\n\n"
            f"· 「是」：用浏览器打开安装包下载（镜像直链；下好后双击安装即可）\n"
            f"· 「否」：立即再试一次（重新按 {1 + len(mirrors)} 个源依次试）\n"
            f"· 「取消」：关闭（稍后：⚙ 设置 → 检查更新；或手动下载）\n\n"
            f"备用下载链接（复制到浏览器）：\n" + "\n".join(links)
            + f"\nGitHub 发布页：{gh_page}"
        )
        r = messagebox.askyesnocancel("自动更新失败", msg, parent=self.root)
        if r is True:
            try:
                import webbrowser
                webbrowser.open(links[0] if links else gh_page)
            except Exception:
                pass
            self.status.set("已用浏览器打开安装包下载（镜像直链）—— 下好后双击安装即可")
        elif r is False:
            self.status.set("正在重试自动更新…")
            try:
                self.root.after(500, lambda: self._do_auto_update(info))
            except Exception:
                pass

    def _manual_check_update(self):
        """设置里的「检查更新」：有新版 → 走自动更新 / 打开下载页"""
        def work():
            info = None
            try:
                import update
                info = update.fetch_update_info()
                if info:
                    try:
                        info["_changelog"] = update.fetch_changelog(info, timeout=8)
                    except Exception:
                        info["_changelog"] = ""
            except Exception:
                info = None

            def done():
                if info:
                    self._update_info = info
                    self._manual_update_check = True
                    try:
                        self._prompt_update(info)
                    finally:
                        self._manual_update_check = False
                else:
                    messagebox.showinfo("检查更新",
                                        f"当前已是最新版本 v{config.VERSION}（或网络不通，稍后再试）。",
                                        parent=self.root)
            self.root.after(0, done)
        self.status.set("正在检查更新…")
        threading.Thread(target=work, daemon=True).start()

    def _open_path(self, path):
        try:
            os.startfile(path)
        except Exception as e:
            messagebox.showwarning("打开失败", f"{path}\n{str(e)[:80]}", parent=self.root)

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
        win.configure(bg=TH["bg"])
        win.attributes("-topmost", True)
        tk.Label(win, text="♥ 赞助 WF-Assistant", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 15, "bold")).pack(pady=(14, 2))
        tk.Label(win, text="完全免费开源 · 赞助纯属自愿，不影响任何功能",
                 bg=TH["bg"], fg=TH["muted2"], font=("Microsoft YaHei UI", 9)).pack()
        # 徽章
        row = tk.Frame(win, bg=TH["bg"])
        row.pack(pady=8)
        self._sponsor_imgs = []
        for name, label in [("bronze", "铜牌"), ("silver", "银徽章"),
                            ("gold", "金徽章"), ("diamond", "钻石徽章")]:
            try:
                im = _I.open(resource_path("docs/badge_%s.png" % name)).resize((64, 64), _I.LANCZOS)
                ph = ImageTk.PhotoImage(im)
                self._sponsor_imgs.append(ph)
                col = tk.Frame(row, bg=TH["bg"])
                col.pack(side="left", padx=7)
                tk.Label(col, image=ph, bg=TH["bg"]).pack()
                tk.Label(col, text=label, bg=TH["bg"], fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 9)).pack()
            except Exception:
                pass
        # 收款码
        qr_row = tk.Frame(win, bg=TH["bg"])
        qr_row.pack(pady=6)
        self._qr_imgs = []
        for path, label, color in [("docs/qr_wechat.png", "微信支付", TH["ok"]),
                                   ("docs/qr_alipay.png", "支付宝", TH["accent_soft"])]:
            try:
                im = _I.open(resource_path(path)).resize((210, 210), _I.LANCZOS)
                ph = ImageTk.PhotoImage(im)
                self._qr_imgs.append(ph)
                col = tk.Frame(qr_row, bg=TH["bg"])
                col.pack(side="left", padx=10)
                tk.Label(col, image=ph, bg=TH["card"], bd=1, relief="solid").pack()
                tk.Label(col, text=label, bg=TH["bg"], fg=color,
                         font=("Microsoft YaHei UI", 10, "bold")).pack(pady=(3, 0))
            except Exception:
                pass
        # 赞助榜（滚动播放）
        board = tk.Frame(win, bg=TH["card"], highlightthickness=1, highlightbackground=TH["border2"])
        board.pack(fill="x", padx=46, pady=(10, 0))
        tk.Label(board, text="🏆  赞助榜", bg=TH["card"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        TIER_LABEL = {"bronze": "铜牌", "silver": "银徽章", "gold": "金徽章", "diamond": "钻石徽章"}
        sponsors = self._load_sponsors()
        self.board_text = tk.Text(board, height=4, bd=0, highlightthickness=0,
                                  bg=TH["card"], fg=TH["fg2"], wrap="none",
                                  font=("Microsoft YaHei UI", 9), cursor="arrow")
        self.board_text.pack(fill="x", padx=14, pady=(0, 8))
        self.board_text.tag_configure("name", foreground=TH["fg"])
        self.board_text.tag_configure("tier", foreground=TH["warn"],
                                      font=("Microsoft YaHei UI", 8, "bold"))
        self.board_text.tag_configure("date", foreground=TH["fg3"],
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
        btns = tk.Frame(win, bg=TH["bg"])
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
        win.configure(bg=TH["bg"])
        win.attributes("-topmost", True)
        tk.Label(win, text="分享给朋友 / 加入交流群", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 14, "bold")).pack(pady=(16, 4))
        tk.Label(win, text="工具完全免费，欢迎推荐给一起玩 Warframe 的朋友",
                 bg=TH["bg"], fg=TH["muted2"], font=("Microsoft YaHei UI", 9)).pack()
        try:
            from PIL import Image as _I
            im = _I.open(resource_path("docs/qr_qq.png")).resize((230, 230), _I.LANCZOS)
            ph = ImageTk.PhotoImage(im)
            self._share_img = ph
            tk.Label(win, image=ph, bg=TH["card"], bd=1, relief="solid").pack(pady=12)
        except Exception:
            pass
        tk.Label(win, text="Warframe地球总部 · 群号 787161011", bg=TH["bg"],
                 fg=TH["fg"], font=("Microsoft YaHei UI", 11, "bold")).pack()
        tk.Label(win, text="扫码加群，新版发布 / 问题反馈 / 组队交易",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(pady=(3, 4))
        tk.Label(win, text="官方唯一发布渠道：GitHub Releases", bg=TH["bg"],
                 fg=TH["danger"], font=("Microsoft YaHei UI", 8)).pack(pady=(0, 2))
        tk.Label(win, text=f"© 2026 {getattr(config, 'AUTHOR', '')} · github.com/{getattr(config, 'REPO', '')}",
                 bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8)).pack(pady=(0, 8))
        tk.Button(win, text="复制群号", bd=0, bg=TH["bg"], fg=TH["accent"],
                  activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                  font=("Microsoft YaHei UI", 10), padx=18, pady=6, cursor="hand2",
                  highlightthickness=0, command=lambda: self._copy("787161011")).pack()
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

    @staticmethod
    def _status_key(text):
        m = {"游戏中": "ingame", "在线": "online", "不可见": "invisible"}
        return m.get(text, "ingame")

    def _start_ws_keeper(self):
        try:
            if not auth.has_token():
                self.wm_state.set("在线状态：未登录")
                return
            self.ws_keeper.start(self._status_key(self.status_var.get()))
        except Exception as e:
            self.wm_state.set(f"在线状态：启动失败 {str(e)[:20]}")

    def _on_wm_state_change(self, st):
        def upd():
            try:
                if st.get("connected"):
                    s = st.get("status") or self._status_key(self.status_var.get())
                    zh = wsmod.status_zh(s)
                    self.wm_state.set(f"● {zh}（已同步到网页）")
                    # 若网页端改了状态，也同步回下拉框
                    if zh in ("游戏中", "在线", "不可见") and self.status_var.get() != zh:
                        self.status_var.set(zh)
                        self.settings["wm_status"] = zh
                        config.save_settings(self.settings)
                        self._update_tray_title()
                else:
                    err = st.get("error") or ""
                    self.wm_state.set("○ 未连接" + (f"（{err[:18]}）" if err else ""))
            except Exception:
                pass
        try:
            self.root.after(0, upd)
        except Exception:
            pass

    def _set_wm_status(self):
        s = self._status_key(self.status_var.get())
        try:
            self.settings["wm_status"] = self.status_var.get()
            config.save_settings(self.settings)
        except Exception:
            pass
        self.wm_state.set(f"在线状态：{self.status_var.get()}（同步中…）")
        self.status.set(f"正在设置状态：{self.status_var.get()} ...")
        try:
            self.ws_keeper.set_status(s)
        except Exception as e:
            self.status.set(f"设置状态失败：{str(e)[:60]}")
            return
        config.log.info(f"设置状态 {s}")
        self._update_tray_title()
        self.root.after(1500, lambda: self.status.set(
            f"状态已设为「{self.status_var.get()}」（保持软件运行即在线）"))

    def _refresh_login_state(self, expired=False):
        try:
            if expired:
                acc = auth.load_account() or {}
                if acc.get("account") and acc.get("password"):
                    self.login_state.set("登录已过期 —— 正在用保存的账号自动重登…")
                    try:
                        threading.Thread(target=self._auto_account_login,
                                         kwargs={"force": True, "quiet": True}, daemon=True).start()
                    except Exception:
                        pass
                else:
                    self.login_state.set("登录已过期 —— 请点「登录 / 刷新令牌」")
            elif auth.has_token():
                acc = (auth.load_account() or {}).get("account") or ""
                if acc:
                    self.login_state.set(f"已登录：{acc}（令牌剩余 {auth.remaining_days():.0f} 天）")
                else:
                    self.login_state.set(f"已登录（令牌剩余 {auth.remaining_days():.0f} 天）")
            else:
                self.login_state.set("未登录 —— 点右上角「登录 / 刷新令牌」")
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
        win.geometry("560x700")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        lines = [
            ("快捷键", ""),
            ("Ctrl+F", "聚焦当前页面的搜索框"),
            ("F5", "刷新当前页面（赏金/世界状态/商人/订单/百科/自动跟价·监控）"),
            ("Ctrl + = / - / 0", "界面放大 / 缩小 / 恢复 100%（80%~150%；保存后自动重启生效，也可在 ⚙ 设置里选）"),
            ("Enter", "确认搜索 / 选中联想候选"),
            ("↑ ↓", "在联想候选中上下选择"),
            ("Esc", "关闭联想 / 清空搜索框"),
            ("", ""),
            ("使用提示", ""),
            ("百科", "顶部两个子页：🔍 查价·百科（输入物品名 → 回车：能交易的显示价格+获取方式；不能交易的只显示获取方式）｜ 📋 对照表（粘贴物品清单 → 截图 → 自动标出已入库/未入库）——原来单独一页的「对照表」并进来了，少一个页面"),
            ("等级", "查价结果里点「0/1/…/满级/全部」切换该等级价格（默认 0 级）"),
            ("上架", "手动上架 / 截图批量上架 两个子页在顶部切换；手动上架右上角可切换「出售 / 求购」"),
            ("求购", "交易选「求购」→ 填想收的价格和数量 → 发布求购；参考区显示当前最高收价并建议 +1"),
            ("截图识别", "识别到的文字全部列出；没对上物品的也会显示原文和「可能是」，不会悄悄丢"),
            ("赏金", "点顶部世界按钮切换。每张卡片统一结构：**任务类型 + 当前轮次奖励 + 「📋 查看所有轮次奖励」按钮**（点一下只展开这一条赏金的所有轮次：A 轮 / B 轮 / C 轮分区显示，当前轮次标「← 当前轮次」；再点收起；固定奖励池的赏金按钮为「查看所有奖励」）。**每个赏金卡片开头都注明任务类型**：扎里曼（歼灭/移动防御/虚空覆涌/虚空洪流/虚空决战）、解剖圣所（歼灭/元素转换/刺杀/镜像防御/中断/生存）、霍瓦尼亚（歼灭/地狱净化/传承种收割/舞台防御/刺杀）；希图斯/福尔图娜/魔胎之境是开放地形赏金 → 标该赏金自己的类型：地球（刺杀/破坏补给/救援/回收/寻找储藏舱/解放营地）、金星（挖掘/防御/刺杀/回收神器/资源保护/歼灭）、火卫二（钥匙部件/区域防御/无尽净化/生存/挖掘/隔离库赏金）；熔城按枢纽列任务类型。每张卡片还有等级/轮次/段位要求/无尽/经验；奖励按阶段分组，颜色=稀有度，% = 该阶段内掉率（每阶段合计 100%），期望次数 ≈ 100 ÷ 概率；轮换倒计时实时"),
            ("商人", "两列排版：第一行 = 信条武器轮换（Ergo Glast，中继站）/ 终幕武器轮换（埃莉诺，霍瓦尼亚）——武器 + 元素 + 加成% + 兑换货币，可「↻ 刷新轮换」；其后是 泰辛 / 言录使 / 瓦奇娅 / Darvo / 虚空商人；点「更新数据」同步最新官方中文名（需能访问 GitHub）"),
            ("最近", "搜索框下会显示最近查过的词，点一下直接再查"),
            ("遗物查询", "在百科页（查价子页）：输入部件名查遗物，输入遗物名查掉落地点和兑换途径"),
            ("玄骸搜索", "玄骸（赤毒）/ 姐妹（信条）玩家拍卖：按价格或元素%排序、元素筛选、只看幻纹；信条/终幕武器的轮换兑换已移到「商人」页最上面两张卡片（每 4 天 0 点 UTC 换）"),
            ("俗称", "支持玩家外号：刀哥/诺娃/咖喱/摸尸/蛆甲…"),
            ("登录（账号密码）", "点右上角「登录 / 刷新令牌」→ 弹窗里直接输入 warframe.market 账号（邮箱或用户名）+ 密码 → 点「登录」即可（走官方接口 api.warframe.market/v1/auth/signin，不用开浏览器）；勾「记住账号密码」→ 密码用 Windows 本机加密（DPAPI）保存，下次启动 / 令牌过期自动登录；也可以点「用浏览器登录（备用）」走老办法（浏览器登录后关闭浏览器窗口自动读令牌）；「退出登录」清除本机令牌和账号密码"),
            ("🎨 主题配色", "⚙ 设置 → 主题配色：4 套暗色主题 —— 暖棕·琥珀（默认）/ 深空·钴蓝 / 赤毒·绯红 / 翡翠·青绿；选好点「保存」→ 会问你是否自动重启 → 重启后生效（选择会记住）"),
            ("📊 行情 · 排行", "🏆 一周销量榜：近 7 天成交量 Top 20（双列）→ 查看详细 Top 100；💰 价格榜：类型可切（总榜 / Mod / 赋能 / 战甲 / 武器 / 遗物 / 其他），只按价格排序（默认高→低，可切低→高）→ 查看详细 Top 100；有等级的（Mod / 赋能…）按等级分开显示（「物品名（X级）」，销量 / 均价 / 走势都是该等级的）；🧾 我的销售排行（本地成交记录）；点物品名看 90 天走势；数据缓存 20 分钟，可点「刷新行情」"),
            ("💬 交易话术", "顶栏「💬 话术」：填对方游戏名 → 一键复制官方格式 /w 玩家名 …（带 warframe.market 标识）的常用回复：还在吗 / 能便宜点吗 / 现在交易 / 稍等 / 不在游戏 / 已卖掉 / 交易完成（英文给国外买家）"),
            ("🔐 官网登录保护", "WM 规则：连续 7 天未登录 warframe.market 网站，订单会被隐藏（软件是 API 令牌，不算网站登录）。⚙ 设置 → 官网登录保护 → 每周点一次「打开官网登录（重置计时）」；距上次超过 5.5 天会托盘提醒"),
            ("在线状态", "保持软件开着就会一直保持「游戏中」；关掉软件网页变离线"),
            ("托盘", "点 × 默认最小化到托盘（后台保持在线 + 自动跟价）；右键托盘图标：显示/在线状态/自动跟价/退出"),
            ("提醒", "订单被买走、WM 有未读私聊/通知 → 托盘气泡 + 提示音（设置里可关）"),
            ("设置", "右上角 ⚙：托盘常驻 / 开机自启 / 提醒开关 / 提示音"),
            ("查价历史", "同一物品查过 2 次以上 → 底部显示「近 7 天最低/均价」，判断是不是好价"),
            ("跟价·监控（合并页）", "「自动跟价」和「监控」合为一页（现在 9 个页面）：上面是自动跟价（改价间隔 / 求购也跟 / 开启·停止 / 状态）；下面是目标价提醒（在「百科」点「☆ 加监控」，达标 → 托盘气泡+提示音）和自动记录的成交/下架（可导出 CSV）；F5 刷新监控；托盘菜单「跟价·监控页」直达"),
            ("套装比价", "查 Prime/武器整套 → 点「拆卖比价」看各部件最低价合计 vs 整套；查部件 → 点「看所属套装比价」"),
            ("批量操作", "我的订单：行首勾选 → 全选 / 删除所选 / 标记所选已完成（批量删单有确认）；可导出 CSV 记账"),
            ("🧾 已售 / 自动补货", "我的订单里出售单点「已售」→ 填卖出几个（1~挂单数量，可点「1 个 / 全部」）→ 确认：官方 close(quantity) 自动把挂单数量减掉 N 个；勾「售出后自动补货」= 卖完（或部分卖出）自动把数量补回原数量，卖光了会自动重新挂一张相同的新单；同时记进今日成交 / 我的销售排行 / 成交记录（不会和监控重复记）。不勾 = 只减数量，卖完订单下架。求购单仍点「已买到」"),
            ("求购跟价", "「自动跟价·监控」页可勾选「求购单也自动跟价」（跟到最高收价 +1）；跟价间隔最小 2 分钟 + 随机抖动"),
            ("托盘红点", "有成交/未读/目标价提醒时托盘图标右上角亮红点；打开窗口或点托盘「跟价·监控页」清除"),
            ("自动更新", "启动时自动检查新版：发现 → 弹窗 →「是」自动下载+校验+重启（10 个国内镜像轮流试，没挂 VPN 时镜像优先、GitHub 直连兜底；检查更新 API 直连不通会自动走镜像 API）；下载失败弹窗：「是」=浏览器打开安装包镜像直链、「否」=立即重试、「取消」=关闭，并显示已下载多少 MB；自动选源：系统网络(GitHub) → 探测到本机代理端口(v2rayN/Clash 等)会自动走 → 国内镜像（gh-proxy.com 等）；SHA256 按 GitHub 官方值校验；设置里可关"),
            ("滚轮", "所有列表/详情区都支持鼠标滚轮（指针放在内容上直接滚）；也可以拖右侧滚动条"),
            ("小屏适配", "小屏/高分屏自动放大或紧凑窗口；顶栏右侧按钮始终优先显示，窗口太窄时不会再被挤掉"),
            ("界面缩放", "Ctrl + = 放大 / Ctrl + - 缩小 / Ctrl + 0 恢复 100%，或 ⚙ 设置里选 80%/90%/100%/110%/125%/150%；重启生效；窗口也可自由拖大 / 最大化，内容自动换行滚动"),
            ("更新日志", "每次更新后，软件会把旧更新日志替换成当前版本的（%LOCALAPPDATA%\\WF助手\\更新日志.txt）；⚙ 设置 →「更新日志」一键打开；发现新版本时弹窗会显示本次更新内容；旧版按版本命名的日志自动清掉，只留这一份"),
            ("清理空间", "启动时自动清理不需要的文件（只清本程序自己的）：%TEMP%\\_MEI* 残留、旧更新文件、登录用 Chrome 配置里的缓存（Cache / Code Cache / Service Worker / 优化模型等，Chrome 没运行时才清；登录态保留）、旧更新日志；日志超过 1MB 自动轮转（最多 4 份）。⚙ 设置 →「清理空间」可手动立即清理并提示释放多少 MB"),
            ("彻底退出", "点 × 只是最小化到托盘（图标在右下角 ^ 里，可拖到任务栏固定）；彻底退出：右键托盘图标→退出，或 ⚙ 设置→退出软件。任务管理器里 2 个 WF-Assistant 进程是单文件打包的正常结构（父+子），退出后一起消失；异常强杀留下的 _MEI 临时目录会在下次启动自动清理"),
            ("紫卡（搜索+分析）", "输入武器名 + 选词条（或点「⭐ 推荐词条」）→ 点「🔍 查价 / 分析」：一个滚动区里，上方是词条评分 / 市场评级 / 参考价（同武器在售行情），下方是拍卖列表（一口价 / 卖家 / 词条 / 联系卖家）；截屏/剪贴板/选图片识别词条后也会自动查价+分析"),
            ("紫卡·删词条", "每行词条下拉第一项「（不选）」= 不启用该行；想减词条：改回「（不选）」或点该行「清空」；顶部「清空词条」一次清 4 行；选「-」= 负面词条（会同时用于筛选/分析）"),
            ("紫卡·推荐词条", "不知道买什么词条：填武器名 → 点「⭐ 推荐词条」，按武器类型自动填好 3 个热门正面词条（步枪/霰弹/手枪/空战：暴击率+暴击伤害+多重射击；近战：暴击率+暴击伤害+伤害；负面不限）→ 自动查价+分析；没有完全匹配会自动退而求其次：少一个词条 → 再少 → 任意词条（该武器最低价），并写明放宽了什么；**词条可直接手动输入**（中文名 / 简称 暴伤·多重·攻速·触发 / 英文 slug，支持模糊），不用在 50 个下拉里翻；认不出的会提示「词条没认出来」"),
            ("紫卡·裸卡查价", "只想买一张随便词条的卡（自己洗）：填武器名、**不选任何词条** → 点「🔍 查价 / 分析」→ 裸卡查价：该武器全部紫卡在售，按一口价从低到高（第 1 条就是最低价），列出在售数 / 最低一口价 / 在线最低 / 中位价；选词条后没有完全匹配也会自动放宽：去负面 → 少最后一个正词条 → … → 任意词条"),
            ("紫卡·求购话术", "「📢 求购话术」一键复制「【收】XX 紫卡 1 张，词条不限（我自己洗），出的带价私聊」→ 发游戏交易频道/群；warframe.market 紫卡只有卖家挂单（合约），官方没有紫卡求购单，所以求购只能在游戏内喊（汇总区会给 8 折参考价）"),
            ("联系卖家", "复制的是官网标准密语格式（/w 玩家名 Hi! I want to buy: …）+ 应用名，直接粘到游戏聊天；符合官方条款"),
            ("状态联动", "游戏运行 → 自动「游戏中」；游戏退出 → 自动「在线」（设置里可关；手动选「不可见」不会被改）"),
            ("合规", "API ≤3 次/秒、拍卖 ≤10 次/分钟、429 自动退避、UA 标识；不读写游戏内存、不模拟键鼠（只截图识别）"),
            ("日志", "出问题看日志：%LOCALAPPDATA%\\WF助手\\app.log（地址栏粘贴可打开）"),
        ]
        tk.Label(win, text="使用提示与快捷键", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 12, "bold")).pack(pady=(10, 6))
        body = tk.Frame(win, bg=TH["bg"])
        body.pack(fill="both", expand=True, padx=16)
        for k, v in lines:
            if not k and not v:
                tk.Frame(body, height=6, bg=TH["bg"]).pack()
                continue
            row = tk.Frame(body, bg=TH["bg"])
            row.pack(fill="x", pady=1)
            if v:
                tk.Label(row, text=k, bg=TH["bg"], fg=TH["accent_soft"], width=8, anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
                tk.Label(row, text=v, bg=TH["bg"], fg=TH["fg2"], anchor="w",
                         justify="left", wraplength=370,
                         font=("Microsoft YaHei UI", 9)).pack(side="left")
            else:
                tk.Label(row, text=k, bg=TH["bg"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
        ttk.Button(win, text="知道了", command=win.destroy).pack(pady=10)

    def _install_error_hooks(self):
        """未捕获异常写日志 + 弹窗（pythonw 没有控制台，不然只会「点了没反应」）"""
        import traceback

        def _tk_exc(exc, val, tb):
            try:
                config.log.error("界面异常：%s: %s\n%s" % (
                    exc.__name__, val, "".join(traceback.format_exception(exc, val, tb))[-1600:]))
            except Exception:
                pass
            try:
                messagebox.showerror("出错了", f"操作失败：{val}\n\n详情已写入日志：\n{config.LOG_FILE}")
            except Exception:
                pass

        self.root.report_callback_exception = _tk_exc

        def _hook(et, ev, tb):
            try:
                config.log.error("未捕获异常：%s: %s\n%s" % (
                    et.__name__, ev, "".join(traceback.format_exception(et, ev, tb))[-1600:]))
            except Exception:
                pass

        sys.excepthook = _hook

        def _thr_hook(args):
            try:
                config.log.error("线程异常：%s: %s\n%s" % (
                    getattr(args.exc_type, "__name__", "?"), args.exc_value,
                    "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                                       args.exc_traceback))[-1600:]))
            except Exception:
                pass

        try:
            import threading as _th
            _th.excepthook = _thr_hook
        except Exception:
            pass

    def _on_close(self):
        """点 ×：默认最小化到托盘（保持在线状态 + 自动跟价）；没托盘/关掉选项才真正退出"""
        try:
            if (getattr(self, "tray", None) is not None and self.tray.ready
                    and self.settings.get("minimize_to_tray", True)):
                self.root.withdraw()
                if not getattr(self, "_tray_hint_shown", False):
                    self._tray_hint_shown = True
                    self._notify("已最小化到托盘（没有退出）",
                                 "后台继续保持「%s」状态和自动跟价。要彻底退出：右键右下角 ^ 里的托盘图标 → 退出，或 ⚙ 设置 → 退出软件。" % self.status_var.get())
                return
        except Exception:
            pass
        self._quit_app()

    def _quit_app(self):
        """真正退出：停在线状态 → 收托盘 → 存设置 → 关窗口；main() 里还有 os._exit(0) 兜底"""
        try:
            self._quitting = True
        except Exception:
            pass
        try:
            config.log.info("退出：停止在线状态 / 托盘…")
        except Exception:
            pass
        try:
            self.ws_keeper.stop()
        except Exception:
            pass
        try:
            if getattr(self, "tray", None) is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.settings["geometry"] = self.root.geometry()
            try:
                self.settings["window_zoomed"] = (str(self.root.state()) == "zoomed")
            except Exception:
                pass
            try:
                self.settings["geometry_zoom"] = float(getattr(self, "_zoom", 1.0) or 1.0)
            except Exception:
                pass
            config.save_settings(self.settings)
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _confirm_quit(self):
        """设置里的「退出软件」：确认后彻底退出（不等同于点 × 最小化到托盘）"""
        try:
            ok = messagebox.askyesno(
                "退出软件",
                "确定彻底退出 WF-Assistant 吗？\n\n"
                "· 托盘图标会消失、网页状态变离线、自动跟价停止\n"
                "· 下次双击桌面图标可重新打开（设置/登录/订单都在）",
                parent=self.root)
        except Exception:
            ok = False
        if ok:
            self._quit_app()

    # ---------------- 更新日志 / 清理空间 ----------------
    def _changelog_path(self):
        return os.path.join(config.CONFIG_DIR, "更新日志.txt")

    def _sync_changelog(self):
        """启动 / 更新后：把当前版本自带的更新日志写到数据目录（替换旧版更新日志）；
        旧式「更新日志-版本号.txt」等一并清掉，只保留这一份。"""
        try:
            src = resource_path("更新日志.txt")
            if not os.path.exists(src):
                src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "更新日志.txt")
            txt = ""
            try:
                with open(src, encoding="utf-8") as f:
                    txt = f.read()
            except Exception:
                txt = ""
            dst = self._changelog_path()
            old = ""
            try:
                with open(dst, encoding="utf-8") as f:
                    old = f.read()
            except Exception:
                old = ""
            if txt and txt.strip() != old.strip():
                with open(dst, "w", encoding="utf-8") as f:
                    f.write(txt)
                config.log.info(f"更新日志已替换为 v{config.VERSION}（{len(txt)} 字）→ {dst}")
            try:
                for fn in os.listdir(config.CONFIG_DIR):
                    if fn == "更新日志.txt":
                        continue
                    if re.match(r"^更新日志[-_ ].*\.txt$", fn) or re.match(r"^changelog[-_ ].*\.txt$", fn, re.I):
                        try:
                            os.remove(os.path.join(config.CONFIG_DIR, fn))
                            config.log.info(f"清理旧更新日志：{fn}")
                        except Exception:
                            pass
            except Exception:
                pass
        except Exception:
            pass

    def _open_changelog(self):
        """打开当前版本的更新日志（%LOCALAPPDATA%\\WF助手\\更新日志.txt）"""
        try:
            p = self._changelog_path()
            if not os.path.exists(p):
                self._sync_changelog()
            if os.path.exists(p):
                self._open_path(p)
            else:
                messagebox.showinfo("更新日志", "没有找到更新日志文件（可在 GitHub Releases 查看）。", parent=self.root)
        except Exception as e:
            messagebox.showwarning("更新日志", f"打开失败：{str(e)[:60]}", parent=self.root)

    def _cleanup_now(self):
        """设置里「清理空间」：立即清理一次（只清本程序自己的无用文件）并提示释放了多少 MB"""
        self.status.set("正在清理无用文件…")

        def work():
            try:
                self._cleanup_residue(manual=True)
            except Exception as ex:
                _msg = str(ex)[:60]
                self.root.after(0, lambda m=_msg: messagebox.showwarning(
                    "清理空间", f"清理失败：{m}", parent=self.root))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _dir_size(pth):
        try:
            if os.path.isfile(pth):
                return os.path.getsize(pth)
            total = 0
            for dp, dn, fn in os.walk(pth):
                for f in fn:
                    try:
                        total += os.path.getsize(os.path.join(dp, f))
                    except Exception:
                        pass
            return total
        except Exception:
            return 0

    @staticmethod
    def _chrome_running():
        """本机是否有 Chrome 在跑（有就不清浏览器缓存，避免影响正在使用的浏览器）"""
        try:
            import subprocess
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/NH"],
                                 capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return "chrome.exe" in (out.stdout or "").lower()
        except Exception:
            return True

    def _cleanup_residue(self, manual=False):
        """清理不需要的文件，避免软件越用越大（只清本程序自己的，绝不误删别的程序）→ 返回释放字节数:
        1) %TEMP%\\_MEI*：旧解包目录（带本程序标记 / 空目录；改名探测是否被占用）
        2) %LOCALAPPDATA%\\WF助手\\update\\ 旧 .new / .bat；%TEMP%\\wf_relaunch.bat 旧文件
        3) 登录用 Chrome 配置的缓存（Cache / Code Cache / Service Worker / 优化模型…）—— Chrome 未运行时才清；登录态保留
        4) 旧式「更新日志-版本.txt」
        """
        freed = 0
        try:
            import shutil
            own = ""
            try:
                own = os.path.normcase(os.path.abspath(getattr(sys, "_MEIPASS", "") or ""))
            except Exception:
                own = ""
            tmp = os.environ.get("TEMP") or os.environ.get("TMP") or ""
            if tmp and os.path.isdir(tmp):
                now = time.time()
                for name in os.listdir(tmp):
                    low = name.upper()
                    if not low.startswith("_MEI"):
                        continue
                    pth = os.path.join(tmp, name)
                    try:
                        if not os.path.isdir(pth):
                            continue
                        if name.lower().endswith(".wfdel"):          # 上次清理到一半的
                            shutil.rmtree(pth, ignore_errors=True)
                            continue
                        if own and os.path.normcase(os.path.abspath(pth)) == own:
                            continue
                        try:
                            if now - os.stat(pth).st_mtime < 90:      # 刚创建的，可能正在启动，跳过
                                continue
                        except Exception:
                            continue
                        files, empty, ours = 0, True, False
                        for dp, dn, fn in os.walk(pth):
                            if fn:
                                empty = False
                                files += len(fn)
                                if "_wf_mei_owner.txt" in fn or "data_rotation.json" in fn:
                                    ours = True
                            if not ours and "rapidocr_onnxruntime" in dn:
                                ours = True
                            if files > 800:
                                break
                        if not empty and not ours:
                            continue                                    # 别的程序（非本软件）的 _MEI，不动
                        gone = pth + ".wfdel"
                        try:
                            os.rename(pth, gone)
                        except Exception:
                            continue
                        sz = self._dir_size(gone)
                        shutil.rmtree(gone, ignore_errors=True)
                        freed += sz
                        config.log.info(f"清理残留临时目录：{name}（{sz / 1048576:.0f} MB）")
                    except Exception:
                        continue
            upd = os.path.join(config.CONFIG_DIR, "update")
            if os.path.isdir(upd):
                now = time.time()
                for fn in os.listdir(upd):
                    pth = os.path.join(upd, fn)
                    try:
                        if os.path.isfile(pth) and now - os.path.getmtime(pth) > 600:
                            sz = os.path.getsize(pth)
                            os.remove(pth)
                            freed += sz
                            config.log.info(f"清理残留更新文件：{fn}")
                    except Exception:
                        continue
            try:
                rb = os.path.join(tmp, "wf_relaunch.bat")
                if os.path.isfile(rb) and time.time() - os.path.getmtime(rb) > 600:
                    freed += os.path.getsize(rb)
                    os.remove(rb)
            except Exception:
                pass
            # ---- 登录用 Chrome 配置的缓存（Chrome 未运行时才清；Cookie/登录态不动）----
            bp = os.path.join(config.CONFIG_DIR, "browser-profile")
            if os.path.isdir(bp) and not self._chrome_running():
                freed_before = freed
                root_cache = ["optimization_guide_model_store", "Safe Browsing", "BrowserMetrics",
                              "GPUPersistentCache", "component_crx_cache", "extensions_crx_cache",
                              "ActorSafetyLists", "OptimizationHints", "ShaderCache", "GrShaderCache",
                              "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", "Subresource Filter",
                              "segmentation_platform", "OptimizationGuideModelsManifest",
                              "OnDeviceHeadSuggestModel", "OptGuidePredictionModels", "SafetyTips",
                              "TrustTokenKeyCommitments", "CertificateRevocation", "Crowd Deny",
                              "FileTypePolicies", "PKIMetadata", "PlatformRuntime", "RecoveryImproved",
                              "hyphen-data", "MEIPreload", "WasmTtsEngine", "WidevineCdm", "ZxcvbnData",
                              "AmountExtractionHeuristicRegexes", "CaptchaProviders",
                              "FirstPartySetsPreloaded", "ProbabilisticRevealTokenRegistry"]
                def_cache = ["Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache",
                             "DawnCache", "Service Worker"]
                specs2 = [(os.path.join(bp, d), d) for d in root_cache] + \
                         [(os.path.join(bp, "Default", d), "Default\\" + d) for d in def_cache] + \
                         [(os.path.join(bp, "BrowserMetrics-spare.pma"), "BrowserMetrics-spare.pma"),
                          (os.path.join(bp, "CrashpadMetrics-active.pma"), "CrashpadMetrics-active.pma")]
                for pth, label in specs2:
                    try:
                        if not os.path.exists(pth):
                            continue
                        if os.path.isdir(pth):
                            gone = pth + ".wfdel"
                            if os.path.exists(gone):
                                shutil.rmtree(gone, ignore_errors=True)
                            os.rename(pth, gone)          # 正被占用会失败 → 跳过
                            sz = self._dir_size(gone)
                            shutil.rmtree(gone, ignore_errors=True)
                        else:
                            sz = os.path.getsize(pth)
                            os.remove(pth)
                        freed += sz
                    except Exception:
                        continue
                if freed - freed_before > 0:
                    config.log.info(f"清理浏览器缓存：释放 {(freed - freed_before) / 1048576:.1f} MB（登录态保留）")
            # ---- 旧式版本化更新日志 ----
            try:
                for fn in os.listdir(config.CONFIG_DIR):
                    if fn == "更新日志.txt":
                        continue
                    if re.match(r"^更新日志[-_ ].*\.txt$", fn) or re.match(r"^changelog[-_ ].*\.txt$", fn, re.I):
                        try:
                            sz = os.path.getsize(os.path.join(config.CONFIG_DIR, fn))
                            os.remove(os.path.join(config.CONFIG_DIR, fn))
                            freed += sz
                            config.log.info(f"清理旧更新日志：{fn}")
                        except Exception:
                            pass
            except Exception:
                pass
        except Exception:
            pass
        mb = freed / 1048576.0
        self._last_cleanup_mb = mb
        if freed > 0:
            config.log.info(f"清理完成：本次释放 {mb:.1f} MB")
        if manual:
            msg = (f"已清理 {mb:.0f} MB 不需要的文件（只清本程序自己的，登录 / 订单 / 设置都不受影响）"
                   if freed > 0 else "没有找到需要清理的文件（已经很干净了）")
            try:
                self.status.set(msg)
            except Exception:
                pass
            try:
                self.root.after(0, lambda: messagebox.showinfo("清理空间", msg + "\n\n以后启动时也会自动清理。", parent=self.root))
            except Exception:
                pass
        return freed

    def _init_tray(self):
        try:
            self.tray = traymod.Tray(self)
            ok = self.tray.start()
        except Exception as e:
            ok = False
            try:
                config.log.error(f"托盘初始化失败：{e}")
            except Exception:
                pass
        if not ok:
            self.tray = None
            if getattr(self, "_started_minimized", False):
                try:
                    self.root.deiconify()
                except Exception:
                    pass
            return
        self._update_tray_title()
        try:
            self.root.bind("<FocusIn>", self._on_focus_clear_alert, add="+")
        except Exception:
            pass
        if getattr(self, "_started_minimized", False):
            try:
                self.root.withdraw()
                self._notify("WF-Assistant 已在托盘运行",
                             "右键托盘图标可显示主界面 / 切换状态 / 退出；软件开着就会保持在线状态和自动跟价。")
            except Exception:
                pass

    def _update_tray_title(self):
        try:
            if getattr(self, "tray", None) is not None and self.tray.ready:
                self.tray.set_title(
                    f"WF-Assistant · {self.status_var.get()} · 跟价{'开' if getattr(self, 'auto_on', False) else '关'}"
                    + (" · 有提醒" if getattr(self, "_tray_alert", False) else ""))
        except Exception:
            pass

    def _tray_show(self):
        try:
            self._set_tray_alert(False)
        except Exception:
            pass
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass
        try:
            if getattr(self, "_pending_update", None):
                info = self._pending_update
                self.root.after(800, lambda: self._prompt_update(info))
        except Exception:
            pass

    def _tray_show_watch(self):
        """托盘菜单 → 打开监控页（目标价 / 成交记录）"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            try:
                tabs = [b.cget("text") for b in self.nav_buttons]
                if "自动跟价·监控" in tabs:
                    self.switch_tab(tabs.index("自动跟价·监控"))
            except Exception:
                pass
            self._set_tray_alert(False)
        except Exception:
            pass

    def _set_tray_alert(self, on):
        """托盘图标红点（有未读/成交/目标价提醒时亮；用户打开窗口后清掉）"""
        try:
            self._tray_alert = bool(on)
        except Exception:
            pass
        try:
            if getattr(self, "tray", None) is not None and self.tray.ready:
                self.tray.set_alert(bool(on))
        except Exception:
            pass
        try:
            self._update_tray_title()
        except Exception:
            pass

    def _on_focus_clear_alert(self, e=None):
        try:
            if getattr(self, "_tray_alert", False):
                self._set_tray_alert(False)
        except Exception:
            pass

    def _tray_set_status(self, label):
        try:
            self.status_var.set(label)
            self._set_wm_status()
            self._update_tray_title()
        except Exception:
            pass

    def _tray_toggle_auto(self):
        try:
            self.toggle_auto()
            self._update_tray_title()
        except Exception:
            pass

    def _tray_quit(self):
        self._quit_app()

    # ---------- 通知 + 订单/未读监控 ----------
    def _notify(self, title, msg, sound=None):
        """托盘气泡 + 提示音 + 状态栏（拿不到托盘就只写状态栏）"""
        try:
            config.log.info(f"通知：{title} - {msg}")
        except Exception:
            pass
        try:
            if getattr(self, "tray", None) is not None and self.tray.ready:
                self.tray.notify(title, msg)
        except Exception:
            pass
        try:
            if self.settings.get("notify_sound", True) if sound is None else sound:
                import winsound
                winsound.PlaySound("SystemNotification",
                                   winsound.SND_ALIAS | winsound.SND_ASYNC)
        except Exception:
            pass
        try:
            self.status.set(f"{title} · {msg}"[:130])
        except Exception:
            pass

    # ---------- 游戏进程联动在线状态（符合 TOS §4：不在游戏里就别挂「游戏中」） ----------
    def _detect_game(self):
        """Warframe 进程是否在运行（None=检测失败）"""
        try:
            import subprocess
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Warframe.x64.exe", "/NH"],
                                 capture_output=True, text=True, timeout=8,
                                 creationflags=0x08000000)
            return "warframe" in (out.stdout or "").lower()
        except Exception:
            return None

    def _game_tick(self):
        try:
            if not self.settings.get("auto_status_game", True):
                self._game_prev = None
                self.root.after(20000, self._game_tick)
                return
            running = self._detect_game()
            if running is None:
                self.root.after(20000, self._game_tick)
                return
            prev = self._game_prev
            self._game_prev = running
            cur = self.status_var.get()
            if prev is None:
                # 首次检测：按当前游戏状态对齐（手动选的「不可见」不动）
                if cur != "不可见":
                    if running and cur != "游戏中":
                        self.status_var.set("游戏中")
                        self._set_wm_status()
                        config.log.info("在线状态联动：检测到游戏运行 → 游戏中")
                    elif (not running) and cur == "游戏中":
                        self.status_var.set("在线")
                        self._set_wm_status()
                        config.log.info("在线状态联动：游戏未运行 → 在线")
            else:
                if running and not prev and cur in ("在线", "游戏中"):
                    if cur != "游戏中":
                        self.status_var.set("游戏中")
                        self._set_wm_status()
                        config.log.info("在线状态联动：游戏启动 → 游戏中")
                elif (not running) and prev and cur == "游戏中":
                    self.status_var.set("在线")
                    self._set_wm_status()
                    config.log.info("在线状态联动：游戏退出 → 在线")
        except Exception:
            pass
        try:
            self.root.after(20000, self._game_tick)
        except Exception:
            pass

    # ---------- 目标价提醒 / 成交记录 ----------
    def _refresh_watch_tab_if_visible(self):
        try:
            idx = getattr(self, "current_tab", -1)
            if 0 <= idx < len(self.nav_buttons) and self.nav_buttons[idx].cget("text") == "自动跟价·监控":
                self._refresh_watch_tab()
        except Exception:
            pass

    def _refresh_watch_tab(self):
        try:
            inner = self.watch_inner
        except Exception:
            return
        try:
            for w in inner.winfo_children():
                w.destroy()
            wl = self.settings.get("watchlist") or []
            tk.Label(inner, text="🎯 目标价提醒", bg=TH["bg"], fg=TH["fg"],
                     font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(2, 2))
            if not wl:
                tk.Label(inner, text="还没有监控。去「百科」搜一个物品 → 点「☆ 加监控」",
                         bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 6))
            else:
                for idx, e in enumerate(wl):
                    row = ttk.Frame(inner); row.pack(fill="x", pady=1)
                    row.columnconfigure(0, weight=1)
                    sub = api.subtype_zh(e.get("subtype")) if e.get("subtype") else ""
                    rr = e.get("rank")
                    extra = f"（{sub}）" if sub else (f"（{int(rr)} 级）" if rr is not None else "")
                    tk.Label(row, text=f"{e.get('name') or e.get('slug')}{extra}", bg=TH["bg"], fg=TH["fg"],
                             anchor="w", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                    is_buy = e.get("mode") == "buy"
                    tk.Label(row, text=("想买 ≤" if is_buy else "想卖 ≥"), bg=TH["bg"], fg=TH["fg2"],
                             font=("Microsoft YaHei UI", 9), width=6, anchor="w").grid(row=0, column=1, sticky="w")
                    tk.Label(row, text=f"{e.get('target')}p", bg=TH["bg"], fg=TH["fg"],
                             font=("Microsoft YaHei UI", 9, "bold"), width=6, anchor="w").grid(row=0, column=2, sticky="w")
                    cur = e.get("last")
                    hit = False
                    try:
                        hit = (cur is not None and ((is_buy and int(cur) <= int(e.get("target") or 0))
                                                    or ((not is_buy) and int(cur) >= int(e.get("target") or 0))))
                    except Exception:
                        hit = False
                    tk.Label(row, text=(f"当前 {cur}p" if cur is not None else "当前 —"), bg=TH["bg"],
                             fg=TH["ok"] if hit else TH["fg"], width=11, anchor="w",
                             font=("Microsoft YaHei UI", 9)).grid(row=0, column=3, sticky="w")
                    tk.Label(row, text=("✅ 已达标" if hit else ("等待中" if cur is not None else "未查")),
                             bg=TH["bg"], fg=TH["ok"] if hit else TH["muted"], width=8, anchor="w",
                             font=("Microsoft YaHei UI", 9)).grid(row=0, column=4, sticky="w")
                    ttk.Button(row, text="删除", width=5, command=lambda i=idx: self._watch_del(i)).grid(
                        row=0, column=5, padx=4)
            # 成交记录
            tk.Label(inner, text="🧾 最近成交 / 下架记录（订单从「我的订单」消失时自动记录）", bg=TH["bg"],
                     fg=TH["fg"], font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(12, 2))
            try:
                st = history.today_stats()
                tk.Label(inner, text=f"今日：{st['n']} 单 ｜ 出售 {st['sell_n']} 单（{st['sell_total']}p）｜ 合计 {st['total']}p",
                         bg=TH["bg"], fg=TH["fg2"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            except Exception:
                pass
            trades = history.list_trades(40)
            if not trades:
                tk.Label(inner, text="暂无记录（订单被买走 / 在网页下架后会自动出现在这里）", bg=TH["bg"],
                         fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(2, 4))
            else:
                for tr in trades:
                    row = ttk.Frame(inner); row.pack(fill="x", pady=0)
                    ts = time.strftime("%m-%d %H:%M", time.localtime(int(tr.get("ts") or 0)))
                    kind = "出售" if tr.get("type") == "sell" else "求购"
                    sub = api.subtype_zh(tr.get("sub")) if tr.get("sub") else ""
                    rr = tr.get("rank")
                    extra = f"（{sub}）" if sub else (f"（{int(rr)} 级）" if rr is not None else "")
                    qty = int(tr.get("qty") or 1)
                    amt = int(tr.get("price") or 0) * qty
                    tk.Label(row, text=ts, bg=TH["bg"], fg=TH["muted2"],
                             font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 8))
                    tk.Label(row, text=kind, bg=TH["bg"], fg=TH["fg2"],
                             font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 6))
                    tk.Label(row, text=f"{tr.get('name')}{extra}", bg=TH["bg"], fg=TH["fg"],
                             font=("Microsoft YaHei UI", 9)).pack(side="left")
                    tk.Label(row, text=f"  {tr.get('price')}p ×{qty} = {amt}p", bg=TH["bg"], fg=TH["ok"],
                             font=("Microsoft YaHei UI", 9)).pack(side="left")
                ttk.Button(inner, text="清空成交记录", command=self._clear_trades).pack(anchor="w", pady=(6, 4))
            try:
                self.watch_state.set(f"目标价监控 {len(wl)} 个 ｜ 成交记录 {len(trades)} 条")
            except Exception:
                pass
        except Exception as e:
            try:
                config.log.error(f"监控页刷新失败：{e}")
            except Exception:
                pass

    def _watch_del(self, idx):
        try:
            wl = self.settings.get("watchlist") or []
            if 0 <= idx < len(wl):
                e = wl.pop(idx)
                self.settings["watchlist"] = wl
                config.save_settings(self.settings)
                self.status.set(f"已删除监控：{e.get('name') or e.get('slug')}")
            self._refresh_watch_tab()
        except Exception:
            pass

    def _clear_trades(self):
        if not messagebox.askyesno("确认", "清空所有成交/下架记录？（只删本地记录，不影响订单）", parent=self.root):
            return
        try:
            history.clear_trades()
            self._refresh_watch_tab()
            self.status.set("已清空成交记录")
        except Exception:
            pass

    def _poll_watchlist(self, notify=True):
        """检查目标价监控 → [("watch", entry, 当前最低价)]；每项 1 次查价（受 3 次/秒限流）"""
        wl = self.settings.get("watchlist") or []
        if not wl:
            return []
        out, changed = [], False
        now = time.time()
        for e in wl:
            try:
                info = api.query_price(e.get("slug"), e.get("rank"), e.get("subtype"))
            except api.RateLimitError:
                break
            except Exception:
                continue
            mn = info.get("min_sell")
            if mn is None:
                continue
            try:
                e["last"] = int(mn)
            except Exception:
                e["last"] = mn
            e["last_check"] = int(now)
            changed = True
            try:
                target = int(e.get("target") or 0)
                is_buy = e.get("mode") == "buy"
                hit = (int(mn) <= target) if is_buy else (int(mn) >= target)
            except Exception:
                hit = False
            if hit:
                last_n = int(e.get("last_notified") or 0)
                if notify and (not last_n or now - last_n > 1800):
                    e["last_notified"] = int(now)
                    out.append(("watch", dict(e), int(mn)))
            else:
                if e.get("last_notified"):
                    e["last_notified"] = 0
                    changed = True
        if changed:
            try:
                config.save_settings(self.settings)
            except Exception:
                pass
        return out

    def _watch_add_current(self):
        info = getattr(self, "_last_price_info", None)
        if not info or not info.get("slug"):
            messagebox.showinfo("加监控", "先在「百科」查一个能交易的物品（有卖单/求购单的），再点「☆ 加监控」。",
                                parent=self.root)
            return
        disp = info.get("disp") or info.get("slug")
        rtxt = info.get("rtxt") or ""
        mn = info.get("min")
        mb = info.get("buy")
        win = tk.Toplevel(self.root)
        win.title("加监控 · 目标价提醒")
        win.geometry("450x300")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        tk.Label(win, text=f"{disp}{rtxt}", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 11, "bold")).pack(pady=(12, 4))
        tk.Label(win, text=f"当前最低卖价：{mn if mn is not None else '—'}p ｜ 当前最高收价：{mb if mb is not None else '—'}p",
                 bg=TH["bg"], fg=TH["muted2"], font=("Microsoft YaHei UI", 9)).pack()
        mode = tk.StringVar(value="buy")
        body = tk.Frame(win, bg=TH["bg"])
        body.pack(pady=10)
        ttk.Radiobutton(body, text="想买：最低卖价 ≤ 目标价时提醒", variable=mode, value="buy").pack(anchor="w")
        ttk.Radiobutton(body, text="想卖：最低卖价 ≥ 目标价时提醒", variable=mode, value="sell").pack(anchor="w")
        trow = tk.Frame(win, bg=TH["bg"])
        trow.pack(pady=6)
        tk.Label(trow, text="目标价（p）：", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        default_t = max(1, int(mn) - 1) if mn else 1
        tv = tk.StringVar(value=str(default_t))
        ent = ttk.Entry(trow, textvariable=tv, width=10)
        ent.pack(side="left")

        def _mode_switch(*a):
            try:
                if mode.get() == "sell" and mn:
                    tv.set(str(int(mn) + max(1, int(mn) // 10)))
                elif mode.get() == "buy" and mn:
                    tv.set(str(max(1, int(mn) - 1)))
            except Exception:
                pass
        mode.trace_add("write", _mode_switch)

        def save():
            try:
                target = int(tv.get())
                if target < 1:
                    raise ValueError
            except Exception:
                messagebox.showwarning("提示", "目标价要填正整数", parent=win)
                return
            e = {"slug": info.get("slug"), "name": disp, "rank": info.get("rank"),
                 "subtype": info.get("subtype"), "mode": mode.get(), "target": target,
                 "last": mn, "last_check": int(time.time()), "last_notified": 0}
            wl = [x for x in (self.settings.get("watchlist") or [])
                  if not (x.get("slug") == e["slug"] and x.get("rank") == e["rank"]
                          and x.get("subtype") == e["subtype"] and x.get("mode") == e["mode"])]
            wl.append(e)
            self.settings["watchlist"] = wl[-30:]
            config.save_settings(self.settings)
            self.status.set(f"已加监控：{disp} {'想买 ≤' if mode.get() == 'buy' else '想卖 ≥'} {target}p（每 2 分钟检查）")
            config.log.info(f"加监控 {e['slug']} {e['mode']} {target}p")
            win.destroy()
            self._refresh_watch_tab_if_visible()
        btns = tk.Frame(win, bg=TH["bg"])
        btns.pack(pady=10)
        ttk.Button(btns, text="确定", command=save, style="Accent.TButton").pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left", padx=6)

    def _copy_quote(self):
        """复制一段报价文字（发群/发好友用）"""
        info = getattr(self, "_last_price_info", None)
        if not info or not info.get("slug"):
            messagebox.showinfo("复制报价", "先查一个能交易的物品", parent=self.root)
            return
        disp = (info.get("disp") or info.get("slug")) + (info.get("rtxt") or "")
        parts = [f"【{disp}】"]
        if info.get("min") is not None:
            parts.append(f"最低 {info['min']}p · 均价 {info.get('avg')}p · 最高 {info.get('max')}p")
            parts.append(f"（{info.get('basis', '')} {info.get('n', 0)} 个卖单）")
        if info.get("buy") is not None:
            parts.append(f"最高收价 {info['buy']}p")
        try:
            st = history.stats(info.get("slug"), info.get("rank"), info.get("subtype"))
            if st:
                parts.append(f"近7天最低 {st['min']}p / 均价 {st['avg']}p")
        except Exception:
            pass
        parts.append("warframe.market")
        self._copy(" ｜ ".join(parts))

    # ---------- 套装拆卖比价 ----------
    def _set_compare(self):
        info = getattr(self, "_last_price_info", None)
        mode = getattr(self, "_set_mode", None)
        if not info or not info.get("slug") or not mode:
            return
        slug = info["slug"]
        self.status.set("正在查套装 / 各部件价格…")

        def work():
            try:
                set_slug = matcher.set_of_part(slug) if mode == "part" else slug
                if not set_slug:
                    self.root.after(0, lambda: self.status.set("没找到所属套装"))
                    return
                parts = matcher.set_parts(set_slug)
                if not parts:
                    self.root.after(0, lambda: self.status.set("这套没有可拆的部件数据"))
                    return
                ms = matcher.item_meta(set_slug)
                set_disp = (ms[0] if ms else set_slug)
                try:
                    set_info = api.query_price(set_slug)
                except api.RateLimitError:
                    raise
                except Exception:
                    set_info = {}
                rows = []
                for pp in parts:
                    try:
                        pi = api.query_price(pp)
                    except api.RateLimitError:
                        raise
                    except Exception:
                        pi = {}
                    pm = matcher.item_meta(pp)
                    rows.append({"slug": pp, "name": (pm[0] if pm else pp),
                                 "min": pi.get("min_sell"), "avg": pi.get("avg_sell"),
                                 "n": pi.get("n_sell", 0)})
                self.root.after(0, lambda: self._show_set_compare(set_disp, set_slug, set_info, rows))
                self.root.after(0, lambda: self.status.set("比价完成"))
            except api.RateLimitError as e:
                self.root.after(0, lambda mm=str(e): self.status.set(mm))
            except Exception as e:
                self.root.after(0, lambda mm=f"比价失败：{str(e)[:60]}": self.status.set(mm))
        threading.Thread(target=work, daemon=True).start()

    def _show_set_compare(self, set_disp, set_slug, set_info, rows):
        win = tk.Toplevel(self.root)
        win.title(f"拆卖比价 · {set_disp}")
        win.geometry("580x440")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        tk.Label(win, text=f"{set_disp}（整套 vs 拆部件）", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 12, "bold")).pack(pady=(12, 2))
        smin, savg, sn = set_info.get("min_sell"), set_info.get("avg_sell"), set_info.get("n_sell", 0)
        tk.Label(win, text=f"整套：最低 {smin if smin is not None else '—'}p ｜ 均价 {savg if savg is not None else '—'}p ｜ 在售 {sn}",
                 bg=TH["bg"], fg=TH["fg2"], font=("Microsoft YaHei UI", 9)).pack()
        body = tk.Frame(win, bg=TH["bg"])
        body.pack(fill="both", expand=True, padx=16, pady=8)
        hdr = tk.Frame(body, bg=TH["bg"])
        hdr.pack(fill="x")
        for tt, wd in (("部件", 26), ("最低", 9), ("均价", 9), ("在售", 6)):
            tk.Label(hdr, text=tt, bg=TH["bg"], fg=TH["muted2"], width=wd, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
        total = 0
        missing = 0
        for r in rows:
            row = tk.Frame(body, bg=TH["bg"])
            row.pack(fill="x", pady=1)
            nm = r.get("name") or r.get("slug") or "?"
            if len(nm) > 15:
                nm = nm[:14] + "…"
            tk.Label(row, text=nm, bg=TH["bg"], fg=TH["fg"], width=26, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            mn = r.get("min")
            tk.Label(row, text=(f"{mn}p" if mn is not None else "无卖单"), bg=TH["bg"],
                     fg=TH["fg"] if mn is not None else TH["muted"], width=9, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=(f"{r.get('avg')}p" if r.get("avg") is not None else "—"), bg=TH["bg"],
                     fg=TH["fg2"], width=9, anchor="w", font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=str(r.get("n", 0)), bg=TH["bg"], fg=TH["fg2"], width=6, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            if mn is not None:
                total += int(mn)
            else:
                missing += 1
        try:
            lines = []
            if missing:
                lines.append(f"拆卖合计：{total}p（{len(rows) - missing}/{len(rows)} 个部件有卖单，缺 {missing} 个）")
            else:
                lines.append(f"拆卖合计（各部件最低价相加）：{total}p")
            if smin is not None:
                diff = total - int(smin)
                if diff > 0:
                    lines.append(f"整套最低 {smin}p → 拆卖比整套多 {diff}p（但要多交易 {len(rows)} 次、部件不一定好卖）")
                elif diff < 0:
                    lines.append(f"整套最低 {smin}p → 买整套更便宜 {abs(diff)}p（拆卖反而亏）")
                else:
                    lines.append(f"整套最低 {smin}p → 拆卖和整套一样")
            if len(rows) > 1:
                lines.append(f"整套 = {len(rows)} 个部件蓝图；拆卖要交易 {len(rows)} 次，整套 1 次")
            for i, ln in enumerate(lines):
                tk.Label(win, text=ln, bg=TH["bg"], fg=TH["fg"] if i == 0 else TH["fg2"],
                         font=("Microsoft YaHei UI", 9, "bold") if i == 0 else ("Microsoft YaHei UI", 9),
                         wraplength=520, justify="left").pack(anchor="w", padx=16, pady=(2, 0))
        except Exception:
            pass
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=10)

    def _init_watch(self):
        try:
            self.watcher = watchmod.OrderWatcher(
                api.my_orders, api.unread_notifications,
                interval=int(self.settings.get("watch_interval", 120) or 120))
        except Exception:
            self.watcher = None
            return
        self.root.after(15000, self._watch_tick)

    def _watch_tick(self):
        try:
            interval = int(self.settings.get("watch_interval", 120) or 120)
            interval = max(30, min(600, interval))
        except Exception:
            interval = 120
        if getattr(self, "watcher", None) is None or not self.settings.get("watch_notify", True):
            self.root.after(interval * 1000, self._watch_tick)
            return
        if not auth.has_token():
            self.root.after(interval * 1000, self._watch_tick)
            return

        def work():
            notify_on = bool(self.settings.get("watch_notify", True))
            evs, err = [], ""
            if notify_on:
                try:
                    evs = self.watcher.poll()
                except api.AuthError:
                    err = "auth"
                except Exception as e:
                    err = str(e)[:60]
            try:
                evs = evs + self._poll_watchlist(notify=notify_on)
            except api.AuthError:
                err = err or "auth"
            except Exception as e:
                try:
                    config.log.warning(f"目标价监控：{e}")
                except Exception:
                    pass
            if (notify_on and (evs or err)):
                self.root.after(0, lambda: self._on_watch_events(evs, err))
            else:
                self.root.after(0, self._refresh_watch_tab_if_visible)
        threading.Thread(target=work, daemon=True).start()
        self.root.after(interval * 1000, self._watch_tick)

    def _on_watch_events(self, evs, err):
        if err:
            if err == "auth":
                self._refresh_login_state(expired=True)
            try:
                config.log.info(f"监控：{err}")
            except Exception:
                pass
            return
        try:
            names = self._id2name()
        except Exception:
            names = {}
        for ev in (evs or []):
            try:
                kind = ev[0] if len(ev) > 0 else ""
                val = ev[1] if len(ev) > 1 else None
                extra2 = ev[2] if len(ev) > 2 else None
                if kind == "sold":
                    o = val or {}
                    nm = names.get(o.get("itemId"), o.get("itemId", "?"))
                    sub = o.get("subtype")
                    rr = o.get("rank")
                    extra = ""
                    if sub:
                        extra = f"（{api.subtype_zh(sub)}）"
                    elif rr is not None:
                        extra = f"（{int(rr)} 级）"
                    verb = "求购已完成/已取消" if o.get("type") == "buy" else "已卖出/已下架"
                    self._notify(f"订单{verb}：{nm}{extra}",
                                 f"{o.get('platinum')}p × {o.get('quantity')}（{time.strftime('%H:%M')}）")
                    try:
                        history.record_trade(o, nm)
                    except Exception:
                        pass
                elif kind == "unread":
                    self._notify(f"WM 有 {val} 条未读通知",
                                 "可能是私聊 / 买家消息 / 订单提醒，点托盘图标打开 warframe.market 查看")
                elif kind == "watch":
                    e = val or {}
                    try:
                        mn_price = int(extra2) if extra2 is not None else e.get("last")
                    except Exception:
                        mn_price = e.get("last")
                    nm = e.get("name") or e.get("slug") or "?"
                    sub = api.subtype_zh(e.get("subtype")) if e.get("subtype") else ""
                    rr = e.get("rank")
                    extra = f"（{sub}）" if sub else (f"（{int(rr)} 级）" if rr is not None else "")
                    is_buy = e.get("mode") == "buy"
                    if is_buy:
                        self._notify(f"🎯 目标价到了：{nm}{extra}",
                                     f"最低 {mn_price}p ≤ 目标 {e.get('target')}p —— 可以买了（warframe.market）")
                    else:
                        self._notify(f"🎯 目标价到了：{nm}{extra}",
                                     f"最低 {mn_price}p ≥ 目标 {e.get('target')}p —— 可以卖了（warframe.market）")
            except Exception as e:
                try:
                    config.log.warning(f"通知处理失败：{e}")
                except Exception:
                    pass
        if evs:
            try:
                self._set_tray_alert(True)
            except Exception:
                pass
        self.root.after(0, self._refresh_watch_tab_if_visible)

    # ---------- 设置 / 开机自启 ----------
    ZOOM_STEPS = [0.8, 0.9, 1.0, 1.1, 1.25, 1.5]

    def _zoom_step(self, direction):
        """Ctrl + = / Ctrl + - / Ctrl + 0：界面放大 / 缩小 / 恢复 100%"""
        try:
            cur = float(self.settings.get("ui_scale", 1.0) or 1.0)
        except Exception:
            cur = 1.0
        if direction == 0:
            nxt = 1.0
        elif direction > 0:
            nxt = next((z for z in self.ZOOM_STEPS if z > cur + 0.001), self.ZOOM_STEPS[-1])
        else:
            nxt = next((z for z in reversed(self.ZOOM_STEPS) if z < cur - 0.001), self.ZOOM_STEPS[0])
        if abs(nxt - cur) < 0.001:
            self.status.set(f"界面缩放已是 {int(round(cur * 100))}%（Ctrl+= 放大 / Ctrl+- 缩小 / Ctrl+0 恢复 100%）")
            return "break"
        self._set_ui_scale(nxt)
        return "break"

    def _set_ui_scale(self, us):
        """设置界面缩放：写入 config → 询问是否自动重启生效"""
        try:
            us = round(max(0.75, min(1.6, float(us))), 2)
        except Exception:
            us = 1.0
        pct = int(round(us * 100))
        self.settings["ui_scale"] = us
        try:
            config.save_settings(self.settings)
        except Exception:
            pass
        self.status.set(f"界面缩放已设为 {pct}%（重启后生效）")
        ok = messagebox.askyesno(
            "界面缩放",
            f"界面缩放已设为 {pct}%（之后可随时 Ctrl + = 放大 / Ctrl + - 缩小 / Ctrl + 0 恢复 100%）。\n"
            "需要重启软件才生效 —— 现在自动重启吗？\n（选「否」则下次手动打开时生效）",
            parent=self.root)
        if ok:
            self._relaunch_app()

    def _relaunch_app(self):
        """保存设置后自动重启（等旧进程退出再启动，避免单实例互斥拦截）"""
        try:
            if not getattr(sys, "frozen", False):
                messagebox.showinfo("界面设置", "已保存。当前是源码模式，请手动关闭后重新打开才会生效。",
                                    parent=self.root)
                return
            exe = sys.executable
            bat = os.path.join(os.environ.get("TEMP", "."), "wf_relaunch.bat")
            lines = [
                "@echo off",
                "ping -n 3 127.0.0.1 >nul",
                "rem 清掉旧进程（PyInstaller onefile）的环境变量：否则新 exe 会沿用旧解包目录（已删）→ 报 Failed to load Python DLL",
                'set "_PYI_APPLICATION_HOME_DIR="',
                'set "_PYI_ARCHIVE_FILE="',
                'set "_PYI_PARENT_PROCESS_LEVEL="',
                'set "_PYI_SPLASH_IPC="',
                'set "_MEIPASS2="',
                f'start "" "{exe}"',
                'del "%~f0" >nul 2>&1',
            ]
            with open(bat, "w", encoding="gbk", errors="ignore") as f:
                f.write("\r\n".join(lines) + "\r\n")
            import subprocess
            flags = 0
            for nm in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
                flags |= getattr(subprocess, nm, 0)
            # 给重启脚本 / 新 exe 一个干净的环境（去掉 PyInstaller 解包相关变量，避免新 exe 复用旧 _MEI 目录）
            env2 = dict(os.environ)
            for _k in ("_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE",
                       "_PYI_PARENT_PROCESS_LEVEL", "_PYI_SPLASH_IPC", "_MEIPASS2"):
                env2.pop(_k, None)
            subprocess.Popen(["cmd", "/c", bat], creationflags=flags, close_fds=True,
                             cwd=os.environ.get("TEMP", "."), env=env2)
            self.status.set("正在按新界面设置重新打开…")
            self.root.after(300, self._quit_app)
        except Exception as e:
            messagebox.showwarning("界面设置", f"自动重启失败（{str(e)[:50]}），请手动关闭后重新打开。",
                                   parent=self.root)

    def show_quick_replies(self):
        """交易话术 · 快捷回复：填对方游戏名 → 一键复制官方格式 /w 密语（英文，适合 WM 买家）"""
        win = tk.Toplevel(self.root)
        win.title("交易话术 · 快捷回复")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text="💬 交易话术", bg=TH["bg"], fg=TH["title"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=22, pady=(14, 1))
        tk.Label(win, text="填对方游戏名 → 点「复制」自动生成 /w 玩家名 …（带 warframe.market 标识，符合官方交易密语）；不填就复制纯回复。",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=520,
                 justify="left").pack(anchor="w", padx=22)
        nrow = tk.Frame(win, bg=TH["bg"])
        nrow.pack(fill="x", padx=22, pady=(10, 4))
        tk.Label(nrow, text="对方游戏名：", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        name_var = tk.StringVar(value="")
        ttk.Entry(nrow, textvariable=name_var, width=24).pack(side="left", padx=(4, 0))
        tk.Label(nrow, text="（可不填）", bg=TH["bg"], fg=TH["faint"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(6, 0))
        tk.Frame(win, bg=TH["subtle"], height=1).pack(fill="x", padx=22, pady=(6, 2))
        phrases = [
            ("买家问：还在吗？", "Yes, it's still available. Ready to trade whenever you are — what's your IGN?"),
            ("买家问：能便宜点吗？", "Sorry, the price is already as low as I can go. Thanks for understanding!"),
            ("买家说：现在交易 / 来交易", "Sure! I'm online now. Please send me an invite (or tell me your IGN) — my IGN is King_WYZ."),
            ("让买家稍等 / 你在忙", "Give me a minute please, I'll be right there."),
            ("你不在游戏里", "I'm not in game right now — I'll message you as soon as I'm back online. Thanks for waiting!"),
            ("已经卖掉了", "Sorry, that one is already sold. Thanks for your interest!"),
            ("交易完成", "Thanks for the trade — enjoy! :)"),
        ]
        for scene, reply in phrases:
            row = tk.Frame(win, bg=TH["bg"])
            row.pack(fill="x", padx=22, pady=(4, 0))
            left = tk.Frame(row, bg=TH["bg"])
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=scene, bg=TH["bg"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8), anchor="w").pack(anchor="w")
            tk.Label(left, text=reply, bg=TH["bg"], fg=TH["fg"], font=("Microsoft YaHei UI", 9),
                     anchor="w", wraplength=400, justify="left").pack(anchor="w")

            def _cp(r=reply):
                nm = name_var.get().strip()
                txt = (f"/w {nm} {r} (warframe.market) [WF-Assistant]" if nm else r)
                try:
                    self._copy(txt)
                except Exception:
                    pass
                self.status.set("已复制话术：" + (txt[:60] + ("…" if len(txt) > 60 else "")))
            ttk.Button(row, text="复制", command=_cp).pack(side="right", padx=(8, 0), anchor="n")
        foot = tk.Frame(win, bg=TH["bg"])
        foot.pack(fill="x", padx=22, pady=(10, 14))
        tk.Label(foot, text="英文话术给国外买家最稳（WM 买家多为国外）；中文可自行改写。", bg=TH["bg"],
                 fg=TH["faint"], font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Button(foot, text="关闭", command=win.destroy).pack(side="right")
        try:
            win.update_idletasks()
            win.geometry(f"600x{max(win.winfo_reqheight(), 300)}")
        except Exception:
            pass

    def _check_site_login_reminder(self):
        """7 天未登录官网保护：记录上次去官网登录的时间；≥5.5 天托盘提醒"""
        try:
            ts = float(self.settings.get("site_login_ts") or 0)
            if ts <= 0:
                self.settings["site_login_ts"] = time.time()
                try:
                    config.save_settings(self.settings)
                except Exception:
                    pass
                return
            days = (time.time() - ts) / 86400.0
            if days >= 5.5:
                self._notify("WM 订单保护",
                             f"距上次去官网登录已 {int(days)} 天：7 天不登录网站订单会被隐藏 —— 去 warframe.market 登录一次（⚙ 设置 → 官网登录保护）")
                try:
                    config.log.info(f"官网登录提醒：已 {days:.1f} 天未记录官网登录")
                except Exception:
                    pass
        except Exception:
            pass

    def show_settings(self):
        BG = TH["bg"]
        win = tk.Toplevel(self.root)
        win.title("设置")
        win.configure(bg=BG)
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        # 标题 + 副标题
        tk.Label(win, text="设置", bg=BG, fg=TH["fg"],
                 font=("Microsoft YaHei UI", 14, "bold")).pack(pady=(10, 1))
        tk.Label(win, text="改完点「保存」生效 · 设置会记住", bg=BG, fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8)).pack(pady=(0, 4))
        body = tk.Frame(win, bg=BG)
        body.pack(fill="both", expand=True, padx=30)

        def section(title):
            fr = tk.Frame(body, bg=BG)
            fr.pack(fill="x", pady=(6, 0))
            tk.Label(fr, text=title, bg=BG, fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(side="left")

        v_tray = tk.BooleanVar(value=bool(self.settings.get("minimize_to_tray", True)))
        v_auto = tk.BooleanVar(value=bool(self.settings.get("autostart", False)))
        v_watch = tk.BooleanVar(value=bool(self.settings.get("watch_notify", True)))
        v_sound = tk.BooleanVar(value=bool(self.settings.get("notify_sound", True)))

        def cb(var, text, hint):
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x", pady=(3, 0))
            ttk.Checkbutton(row, text=text, variable=var,
                            style="Opt.TCheckbutton").pack(anchor="w")
            if hint:
                tk.Label(row, text=hint, bg=BG, fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8), wraplength=500,
                         justify="left").pack(anchor="w", padx=(17, 0), pady=(1, 0))

        section("🧰 托盘与启动")
        cb(v_tray, "关闭窗口时最小化到托盘",
           "保持「在线状态」和「自动跟价」；右键托盘图标可显示/退出。不勾 = 点 × 直接退出（网页会变离线）。")
        cb(v_auto, "开机自动启动（最小化到托盘）",
           "开机后自动在托盘运行：保持在线、自动跟价、成交提醒（写当前用户注册表 Run，可随时取消）。")

        section("🔔 提醒")
        cb(v_watch, "订单成交 / 未读通知提醒",
           "每 2 分钟检查：订单被买走（从我的订单消失）、WM 未读私聊/通知增加 → 托盘气泡 + 提示音。")
        cb(v_sound, "提醒时响一声", "")

        section("🔄 更新与联动")
        v_upd = tk.BooleanVar(value=bool(self.settings.get("auto_update", True)))
        cb(v_upd, "自动检查更新（发现新版弹窗提示 · 一键自动更新）",
           "启动时检查 GitHub 最新版；选「是」会自动下载、校验、重启，设置/登录/订单都保留。"
           "选「否」可跳过该版本，之后点下面「检查更新」手动更新。")
        v_game = tk.BooleanVar(value=bool(self.settings.get("auto_status_game", True)))
        cb(v_game, "游戏进程联动在线状态",
           "检测到 Warframe 运行 → 自动切「游戏中」；游戏退出 → 自动切「在线」（手动选的「不可见」不动）。"
           "官方条款：不在游戏里却挂「游戏中」可能被举报，建议开着。")

        section("🔐 官网登录保护")
        _sl_ts = float(self.settings.get("site_login_ts") or 0)
        _sl_days = int((time.time() - _sl_ts) // 86400) if _sl_ts else -1
        _sl_lbl = tk.StringVar(value=("上次官网登录：%d 天前" % _sl_days) if _sl_days >= 0 else "上次官网登录：没记录")
        _slrow = tk.Frame(body, bg=BG)
        _slrow.pack(fill="x", pady=(3, 0), padx=(17, 0))
        tk.Label(_slrow, textvariable=_sl_lbl, bg=BG, fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left")

        def _open_site_login():
            try:
                import webbrowser
                webbrowser.open("https://warframe.market/")
            except Exception:
                pass
            self.settings["site_login_ts"] = time.time()
            try:
                config.save_settings(self.settings)
            except Exception:
                pass
            _sl_lbl.set("上次官网登录：刚刚（已重置计时）")
            self.status.set("已打开 warframe.market —— 登录完成后回来即可（计时已重置）")
            try:
                config.log.info("官网登录保护：已打开官网并重置计时")
            except Exception:
                pass

        ttk.Button(_slrow, text="打开官网登录（重置计时）", command=_open_site_login).pack(side="left", padx=(12, 0))
        tk.Label(body, text="WM 规则：连续 7 天未登录网站订单会被隐藏（API 令牌不算网站登录）→ 每周点一次上面按钮；超 5.5 天会托盘提醒。",
                 bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=500,
                 justify="left").pack(anchor="w", padx=(17, 0), pady=(2, 0))

        section("🎨 主题配色")
        _theme_keys = list(themes.THEME_ORDER)
        _cur_theme = self.settings.get("ui_theme") or themes.current_key()
        if _cur_theme not in themes.THEMES:
            _cur_theme = themes.DEFAULT_THEME
        theme_var = tk.StringVar(value=_cur_theme)
        tgrid = tk.Frame(body, bg=BG)
        tgrid.pack(fill="x", pady=(2, 0), padx=(17, 0))
        for _i, _k in enumerate(_theme_keys):
            _t = themes.THEMES[_k]
            _c = _t["colors"]
            _cell = tk.Frame(tgrid, bg=BG)
            _cell.grid(row=_i // 2, column=_i % 2, sticky="w", padx=(0, 18), pady=3)
            _sw = tk.Frame(_cell, bg=_c["accent"], width=16, height=16,
                           highlightthickness=1, highlightbackground=_c["border"])
            _sw.pack(side="left", padx=(0, 8))
            _sw.pack_propagate(False)
            tk.Radiobutton(_cell, text=f"{_t['emoji']} {_t['label']}", variable=theme_var, value=_k,
                           bg=BG, fg=TH["fg2"], activebackground=BG, activeforeground=TH["accent_hi"],
                           selectcolor=TH["card"], highlightthickness=0,
                           font=("Microsoft YaHei UI", 9), cursor="hand2").pack(side="left")
        tk.Label(body, text="4 套暗色主题任选；点「保存」→ 问你是否自动重启 → 重启后生效（会记住选择）。",
                 bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=500,
                 justify="left").pack(anchor="w", padx=(17, 0), pady=(3, 0))

        section("🖥 界面")
        zrow = tk.Frame(body, bg=BG)
        zrow.pack(fill="x", pady=(3, 0), padx=(17, 0))
        tk.Label(zrow, text="界面缩放：", bg=BG, fg=TH["fg"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        _cur_z = int(round(float(self.settings.get("ui_scale", 1.0) or 1.0) * 100))
        zvar = tk.StringVar(value=f"{_cur_z}%")
        ttk.Combobox(zrow, textvariable=zvar, state="readonly", width=6,
                     values=["80%", "90%", "100%", "110%", "125%", "150%"],
                     takefocus=0).pack(side="left", padx=(6, 10))
        tk.Label(zrow, text="重启生效", bg=BG, fg=TH["muted2"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        tk.Label(body, text="也可 Ctrl + = 放大 / Ctrl + - 缩小 / Ctrl + 0 恢复 100%；窗口可自由拖动放大 / 最大化，位置和大小会自动记住。",
                 bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=500,
                 justify="left").pack(anchor="w", padx=(17, 0), pady=(3, 0))
        tk.Frame(body, bg=TH["subtle"], height=1).pack(fill="x", pady=(8, 0))

        def save():
            try:
                new_z = int(zvar.get().replace("%", "")) / 100.0
            except Exception:
                new_z = float(self.settings.get("ui_scale", 1.0) or 1.0)
            old_z = float(self.settings.get("ui_scale", 1.0) or 1.0)
            self.settings["ui_scale"] = new_z
            self.settings["minimize_to_tray"] = bool(v_tray.get())
            self.settings["autostart"] = bool(v_auto.get())
            self.settings["watch_notify"] = bool(v_watch.get())
            self.settings["notify_sound"] = bool(v_sound.get())
            self.settings["auto_status_game"] = bool(v_game.get())
            self.settings["auto_update"] = bool(v_upd.get())
            _old_theme = self.settings.get("ui_theme") or themes.DEFAULT_THEME
            _new_theme = theme_var.get()
            if _new_theme not in themes.THEMES:
                _new_theme = _old_theme
            self.settings["ui_theme"] = _new_theme
            config.save_settings(self.settings)
            self._game_prev = None
            msg = "设置已保存"
            try:
                ok_a, msg_a = self._apply_autostart(bool(v_auto.get()))
                msg += f"；{msg_a}"
            except Exception as e:
                msg += f"；开机自启设置失败：{str(e)[:40]}"
            self.status.set(msg)
            win.destroy()
            if _new_theme != _old_theme:
                _ti = themes.THEMES.get(_new_theme, {})
                if messagebox.askyesno(
                        "界面主题",
                        f"主题已切换为「{_ti.get('label', _new_theme)}」——\n需要重启软件才生效，现在自动重启吗？\n（选「否」则下次手动打开时生效）",
                        parent=self.root):
                    self._relaunch_app()
                else:
                    self.status.set(f"主题已保存为「{_ti.get('label', _new_theme)}」，下次打开生效")
                return
            if abs(new_z - old_z) > 0.001:
                self.root.after(150, lambda z=new_z: self._set_ui_scale(z))

        ttk.Button(win, text="保存", command=save, style="Accent.TButton",
                   width=18).pack(pady=(9, 6))
        # 功能按钮：3 列 × 2 行等宽网格
        grid = tk.Frame(win, bg=BG)
        grid.pack(fill="x", padx=28, pady=(0, 10))
        for c in range(3):
            grid.grid_columnconfigure(c, weight=1, uniform="setbtn")
        items = [
            ("检查更新", self._manual_check_update),
            ("更新日志", self._open_changelog),
            ("清理空间", self._cleanup_now),
            ("打开数据文件夹", lambda: self._open_path(config.CONFIG_DIR)),
            ("打开日志", lambda: self._open_path(os.path.join(config.CONFIG_DIR, "app.log"))),
            ("退出软件", self._confirm_quit),
        ]
        for k, (txt, cmd) in enumerate(items):
            ttk.Button(grid, text=txt, command=cmd).grid(
                row=k // 3, column=k % 3, sticky="ew", padx=4, pady=2)
        # 自适应高度（内容多高就多高，不留空也不算）
        win.update_idletasks()
        try:
            h = max(int(win.winfo_reqheight()), 300)
            win.geometry(f"600x{h}")
        except Exception:
            win.geometry("600x740")

    def _apply_autostart(self, enable):
        r"""开机自启：写/删 HKCU\Software\Microsoft\Windows\CurrentVersion\Run 的 WFAssistant 项"""
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        name = "WFAssistant"
        if enable:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --minimized'
            else:
                exe = sys.executable
                if exe.lower().endswith("python.exe"):
                    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
                    if os.path.exists(pw):
                        exe = pw
                cmd = f'"{exe}" "{os.path.abspath(__file__)}" --minimized'
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, cmd)
            config.log.info(f"已设置开机自启：{cmd}")
            return True, "已设为开机自启"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass
        config.log.info("已取消开机自启")
        return True, "已取消开机自启"

    def open_login_dialog(self):
        """登录窗口：输入 warframe.market 账号（邮箱/用户名）+ 密码 → 官方登录接口；浏览器登录保留为备用"""
        logged = auth.has_token()
        saved = auth.load_account() or {}
        win = tk.Toplevel(self.root)
        win.title("登录 warframe.market")
        win.geometry("520x430")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text="账号登录", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=22, pady=(16, 2))
        tk.Label(win, text="输入你的 warframe.market 账号密码，软件直接向官方登录接口认证并自动拿令牌（不用开浏览器）。",
                 bg=TH["bg"], fg=TH["muted2"], font=("Microsoft YaHei UI", 9), wraplength=470, justify="left").pack(anchor="w", padx=22)
        if logged:
            acc_now = saved.get("account") or ""
            tk.Label(win, text=f"当前：已登录{('（' + acc_now + '）') if acc_now else ''} ｜ 令牌剩余 {auth.remaining_days():.0f} 天 —— 重新输入密码可刷新登录",
                     bg=TH["bg"], fg=TH["ok"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=22, pady=(6, 0))
        form = tk.Frame(win, bg=TH["bg"]); form.pack(fill="x", padx=22, pady=(12, 0))
        tk.Label(form, text="账号（邮箱或用户名）：", bg=TH["bg"], fg=TH["fg2"], width=19, anchor="w",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w", pady=4)
        acc_var = tk.StringVar(value=saved.get("account") or "")
        acc_entry = ttk.Entry(form, textvariable=acc_var, width=32)
        acc_entry.grid(row=0, column=1, sticky="w", pady=4)
        tk.Label(form, text="密码：", bg=TH["bg"], fg=TH["fg2"], width=19, anchor="w",
                 font=("Microsoft YaHei UI", 9)).grid(row=1, column=0, sticky="w", pady=4)
        pw_var = tk.StringVar(value=saved.get("password") or "")
        pw_entry = ttk.Entry(form, textvariable=pw_var, width=32, show="\u25cf")
        pw_entry.grid(row=1, column=1, sticky="w", pady=4)
        show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="显示密码", variable=show_var, style="Opt.TCheckbutton",
                        command=lambda: pw_entry.config(show="" if show_var.get() else "\u25cf")).grid(
            row=2, column=1, sticky="w", pady=(2, 2))
        rem_var = tk.BooleanVar(value=(bool(saved.get("remember")) if saved.get("account") else True))
        ttk.Checkbutton(win, text="记住账号密码（本机加密保存 → 下次启动 / 令牌过期自动登录）",
                        variable=rem_var, style="Opt.TCheckbutton").pack(anchor="w", padx=22, pady=(8, 0))
        tk.Label(win, text="账号密码只提交给官方登录接口 api.warframe.market（不经过第三方）；密码用 Windows 本机加密（DPAPI）保存在本机，只有当前用户能解密。",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=470, justify="left").pack(anchor="w", padx=22, pady=(4, 0))
        st = tk.StringVar(value="")
        tk.Label(win, textvariable=st, bg=TH["bg"], fg=TH["danger"],
                 font=("Microsoft YaHei UI", 9), wraplength=470, justify="left").pack(anchor="w", padx=22, pady=(6, 0))
        btns = tk.Frame(win, bg=TH["bg"]); btns.pack(fill="x", padx=22, pady=(10, 12))

        def close():
            try:
                win.destroy()
            except Exception:
                pass

        def do_submit(e=None):
            acc = acc_var.get().strip()
            pw = pw_var.get()
            if not acc:
                st.set("请输入账号（邮箱或用户名）"); acc_entry.focus_set(); return "break"
            if not pw:
                st.set("请输入密码"); pw_entry.focus_set(); return "break"
            st.set("正在登录…（连官方登录接口）")
            btn_login.config(state="disabled")
            try:
                win.update_idletasks()
            except Exception:
                pass

            def work():
                try:
                    tok, msg = auth.signin_account(acc, pw, remember=bool(rem_var.get()))
                except Exception as ex:
                    tok, msg = None, f"登录出错：{str(ex)[:60]}"

                def done():
                    if tok:
                        config.log.info(f"账号登录成功（{acc}）")
                        self.status.set(f"登录成功（{acc}）")
                        close()
                        self._after_account_login()
                    else:
                        config.log.warning(f"账号登录失败：{msg}")
                        btn_login.config(state="normal")
                        st.set(f"登录失败：{msg}")
                self.root.after(0, done)
            threading.Thread(target=work, daemon=True).start()
            return "break"

        btn_login = ttk.Button(btns, text="登录", command=do_submit, style="Accent.TButton", width=10)
        btn_login.pack(side="left")
        ttk.Button(btns, text="用浏览器登录（备用）",
                   command=lambda: (close(), self.do_login_browser())).pack(side="left", padx=(6, 0))
        if logged:
            def logout():
                try:
                    auth.clear_jwt()
                except Exception:
                    pass
                try:
                    auth.clear_account()
                except Exception:
                    pass
                try:
                    self.ws_keeper.stop()
                except Exception:
                    pass
                self.login_state.set("未登录")
                self.wm_state.set("在线状态：未登录")
                self.status.set("已退出登录（已清除本机令牌和保存的账号密码）")
                config.log.info("已退出登录")
                close()
            ttk.Button(btns, text="退出登录", command=logout).pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="取消", command=close).pack(side="left", padx=(6, 0))
        acc_entry.bind("<Return>", lambda e: pw_entry.focus_set())
        pw_entry.bind("<Return>", do_submit)
        win.bind("<Escape>", lambda e: close())
        try:
            (pw_entry if (saved.get("account") or "") else acc_entry).focus_set()
        except Exception:
            pass
        try:
            win.update_idletasks()
            win.geometry(f"520x{win.winfo_reqheight() + 2}")
        except Exception:
            pass
        return win

    def _after_account_login(self):
        """账号登录成功后的收尾：刷新显示 + 重启在线状态连接 + 重置 watcher"""
        self._refresh_login_state()
        try:
            self.ws_keeper.stop()
        except Exception:
            pass
        self.root.after(600, self._start_ws_keeper)
        try:
            if getattr(self, "watcher", None):
                self.watcher.reset()
        except Exception:
            pass

    def _auto_account_login(self, force=False, quiet=False):
        """启动 / 令牌过期时：用本机保存的账号密码自动登录（官方接口）"""
        if getattr(self, "_auto_login_busy", False):
            return
        self._auto_login_busy = True
        try:
            acc = auth.load_account() or {}
            if not (acc.get("account") and acc.get("password")):
                return
            if not force and auth.has_token():
                return
            if not quiet:
                try:
                    self.root.after(0, lambda: self.login_state.set("正在用已保存的账号自动登录…"))
                except Exception:
                    pass
            tok, msg = auth.auto_signin()
            if tok:
                config.log.info(f"账号自动登录成功（{acc.get('account')}）")
                self.root.after(0, self._after_account_login)
                self.root.after(0, lambda: self.status.set(f"已自动登录（{acc.get('account')}）"))
            else:
                config.log.warning(f"账号自动登录失败：{msg}")
                self.root.after(0, lambda: self.login_state.set(
                    f"自动登录失败：{str(msg)[:26]} —— 点「登录 / 刷新令牌」重试"))
        except Exception:
            pass
        finally:
            self._auto_login_busy = False

    def do_login_browser(self):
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
            def _after_login():
                self._refresh_login_state()
                self.status.set(msg)
                try:
                    self.ws_keeper.stop()
                except Exception:
                    pass
                self.root.after(600, self._start_ws_keeper)
                try:
                    if getattr(self, "watcher", None):
                        self.watcher.reset()
                except Exception:
                    pass
            self.root.after(0, _after_login)
        threading.Thread(target=work, daemon=True).start()

    # ==================== 行情 · 排行（v1.4.0） ====================
    def build_market_tab(self, parent):
        """行情 · 排行：热销（48h 成交量）/ 24h 涨跌 / 新挂单榜 / 我的销售排行；点物品看 90 天走势"""
        f = ttk.Frame(parent)
        bar = ttk.Frame(f)
        bar.pack(fill="x", padx=10, pady=(8, 2))
        self.market_refresh_btn = ttk.Button(bar, text="刷新行情", command=self.do_market_refresh,
                                             style="Accent.TButton")
        self.market_refresh_btn.pack(side="left")
        self.market_state = tk.StringVar(value="点「刷新行情」加载")
        tk.Label(bar, textvariable=self.market_state, bg=TH["bg"], fg=TH["muted2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        tk.Label(f, text="数据来自 warframe.market 官方接口：近 4 小时全站新挂单 + 候选物品 48 小时 / 90 天成交统计（缓存 20 分钟）。一周销量 = 近 7 天成交量；价格榜按 7 天成交均价排序。有等级的（Mod / 赋能…）按等级分开显示，物品名后注明「（X级）」，销量 / 均价都是该等级的。点物品名看 90 天走势。",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8), wraplength=930,
                 justify="left").pack(anchor="w", padx=10, pady=(0, 4))
        wrap = ttk.Frame(f)
        wrap.pack(fill="both", expand=True)
        self.market_canvas = tk.Canvas(wrap, highlightthickness=0, bg=TH["bg"])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.market_canvas.yview)
        self.market_inner = ttk.Frame(self.market_canvas)
        self.market_inner.bind("<Configure>",
                               lambda e: self.market_canvas.configure(scrollregion=self.market_canvas.bbox("all")))
        _mw = self.market_canvas.create_window((0, 0), window=self.market_inner, anchor="nw")
        self.market_canvas.bind("<Configure>", lambda e, w=_mw: self.market_canvas.itemconfigure(w, width=e.width))
        self.market_canvas.configure(yscrollcommand=sb.set)
        self.market_canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._market_data = None
        self._market_busy = False
        self._market_cat = "all"          # 价格榜当前类型（总榜）
        self._market_sort_desc = True     # 价格排序：默认从高到低
        self.root.after(1500, lambda: self._market_load(False))
        return f

    def _market_load(self, force=False, full=False, cb=None):
        if getattr(self, "_market_busy", False):
            if cb is not None:
                self._market_pending_cb = cb
            if full:
                self._market_pending_full = True
            return
        self._market_busy = True
        try:
            self.market_refresh_btn.config(state="disabled")
        except Exception:
            pass
        self.market_state.set("正在加载行情…")

        def prog(msg, i, n):
            try:
                self.root.after(0, lambda m=msg: self.market_state.set(m))
            except Exception:
                pass

        def work():
            data, err = None, ""
            try:
                data = market.build_rank(progress=prog, force=force,
                                         limit=(market.FULL_CANDIDATES if full else market.INITIAL_CANDIDATES))
            except Exception as e:
                err = str(e)[:70]
                try:
                    config.log.warning(f"行情加载失败：{err}")
                except Exception:
                    pass

            def done():
                self._market_busy = False
                try:
                    self.market_refresh_btn.config(state="normal")
                except Exception:
                    pass
                if data is not None:
                    self._market_data = data
                    self._render_market()
                    _cb = cb or getattr(self, "_market_pending_cb", None)
                    self._market_pending_cb = None
                    if _cb:
                        try:
                            _cb(data)
                        except Exception:
                            pass
                    elif getattr(self, "_market_pending_full", False):
                        self._market_pending_full = False
                        try:
                            self._market_detail(getattr(self, "_market_pending_kind", "hot") or "hot")
                        except Exception:
                            pass
                    elif not full:
                        # 首屏 24 个统计到位后，后台悄悄把 Top 100 补齐 → 「查看详细」秒开
                        try:
                            self.root.after(1500, self._market_prefetch_full)
                        except Exception:
                            pass
                else:
                    self.market_state.set(f"行情加载失败：{err} —— 点「刷新行情」重试")
            try:
                self.root.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def do_market_refresh(self):
        # 手动刷新：先快速重拉 24 个候选（约 10 秒出结果）；完成后会自动在后台把 Top 100 补齐
        self._market_load(force=True, full=False)

    def _market_detail(self, kind):
        """查看详细（Top 100）：kind = 'week'（一周销量榜）/ 'price'（价格榜，按当前类型+排序）"""
        data = getattr(self, "_market_data", None) or {}
        if int(data.get("limit") or 0) >= market.FULL_CANDIDATES and len(data.get("cands") or []) >= market.FULL_CANDIDATES:
            self._show_market_detail(kind, data)
            return
        self._market_pending_kind = kind
        if getattr(self, "_market_full_busy", False) or getattr(self, "_market_busy", False):
            self._market_pending_full = True
            self.market_state.set("正在拉取 Top 100 成交统计…（后台预取中，马上就好）")
            return

        def after(d):
            if d is not None and int(d.get("limit") or 0) >= market.FULL_CANDIDATES:
                self._show_market_detail(kind, d)
            else:
                self._market_detail(kind)
        self.market_state.set("正在拉取 Top 100 成交统计（约 30~50 秒，进度见状态栏）…")
        self._market_load(force=False, full=True, cb=after)

    def _market_prefetch_full(self):
        """后台把 Top 100 候选的成交统计补齐（首屏 24 个之后）→ 榜单更全 / 「查看详细」秒开"""
        try:
            if getattr(self, "_market_full_busy", False) or getattr(self, "_market_busy", False):
                return
            d = getattr(self, "_market_data", None) or {}
            if int(d.get("limit") or 0) >= market.FULL_CANDIDATES:
                return
            self._market_full_busy = True

            def work():
                d2 = None
                try:
                    d2 = market.build_rank(progress=None, force=False, limit=market.FULL_CANDIDATES)
                except Exception:
                    d2 = None

                def done():
                    self._market_full_busy = False
                    if d2 is None:
                        return
                    cur = getattr(self, "_market_data", None) or {}
                    if int(d2.get("limit") or 0) >= market.FULL_CANDIDATES and int(cur.get("limit") or 0) < market.FULL_CANDIDATES:
                        self._market_data = d2
                        try:
                            self._render_market()    # 用 100 个候选重算榜单（一周销量榜更准）
                        except Exception:
                            pass
                    if getattr(self, "_market_pending_full", False) and not getattr(self, "_market_busy", False):
                        self._market_pending_full = False
                        k = getattr(self, "_market_pending_kind", "week") or "week"
                        try:
                            self._market_detail(k)
                        except Exception:
                            pass
                try:
                    self.root.after(0, done)
                except Exception:
                    self._market_full_busy = False
            threading.Thread(target=work, daemon=True).start()
        except Exception:
            pass

    def _market_set_cat(self, cat):
        self._market_cat = cat
        self._render_market()

    def _market_set_sort(self, desc):
        self._market_sort_desc = bool(desc)
        self._render_market()

    def _show_market_detail(self, kind, data):
        data = data or {}
        BG = TH["bg"]
        cat = getattr(self, "_market_cat", "all")
        desc = bool(getattr(self, "_market_sort_desc", True))
        cat_label = dict(market.CATEGORY_ORDER).get(cat, "总榜")
        if kind == "price":
            wtitle = f"行情详细 · 价格榜 · {cat_label}"
            headtxt = f"💰 价格榜 · {cat_label} · {'价格从高到低' if desc else '价格从低到高'} · Top 100"
            subtxt = "按「7 天成交均价」排序（没有 7 天成交则用 48h 均价 / 最新成交价）；有等级的分等级各一条；共 {n} 条 · 点物品名看 90 天走势"
            rows = market.price_rank(data, cat, desc, 100)
            cols = [("#", 30), ("物品", 340), ("类型", 70), ("价格（7天均价）", 120)]
        else:
            wtitle = "行情详细 · 一周销量榜"
            headtxt = "🏆 一周销量榜 · Top 100"
            subtxt = "近 7 天成交量（官方成交统计；有等级的分等级统计）；共 {n} 条 · 点物品名看 90 天走势"
            rows = market.week_rank(data, 100)
            cols = [("#", 30), ("物品", 290), ("7天销量", 78), ("7天均价", 78), ("24h 涨跌", 84),
                    ("48h销量", 74), ("90天销量", 80)]
        win = tk.Toplevel(self.root)
        win.title(wtitle)
        win.configure(bg=BG)
        win.transient(self.root)
        win.attributes("-topmost", True)
        tk.Label(win, text=headtxt, bg=BG, fg=TH["title"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=20, pady=(14, 1))
        tk.Label(win, text=subtxt.format(n=len(rows)), bg=BG, fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=20, pady=(0, 6))
        wrap = tk.Frame(win, bg=BG)
        wrap.pack(fill="both", expand=True, padx=20, pady=(0, 6))
        cv = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=BG)
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        _cw = cv.create_window((0, 0), window=inner, anchor="nw")
        cv.bind("<Configure>", lambda e, w=_cw: cv.itemconfigure(w, width=e.width))
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        g = tk.Frame(inner, bg=BG)
        g.pack(fill="x")
        for ci, (cn, cw) in enumerate(cols):
            tk.Label(g, text=cn, bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8),
                     anchor="w").grid(row=0, column=ci, sticky="w", pady=(0, 3))
            g.grid_columnconfigure(ci, minsize=cw)

        def _link(r, c, it):
            lb = tk.Label(g, text=market.disp_name(it), bg=BG, fg=TH["accent"],
                          font=("Microsoft YaHei UI", 9), cursor="hand2")
            lb.grid(row=r, column=c, sticky="w", pady=1)
            lb.bind("<Button-1>", lambda e, s=it.get("slug"), z=it.get("zh"), rk=it.get("rank"): self._market_show_trend(s, z, rk))

        def _chg(ch):
            if ch is None:
                return "—", TH["faint"]
            if ch > 0:
                return f"▲ {ch:+.1f}%", TH["ok"]
            if ch < 0:
                return f"▼ {ch:+.1f}%", TH["danger2"]
            return "0.0%", TH["muted2"]

        cat_names = dict(market.CATEGORY_ORDER)
        for ri, it in enumerate(rows, 1):
            tk.Label(g, text=str(ri), bg=BG, fg=TH["muted2"],
                     font=("Microsoft YaHei UI", 9)).grid(row=ri, column=0, sticky="w", pady=1)
            _link(ri, 1, it)
            if kind == "price":
                pv = market.price_of(it)
                cells = [(cat_names.get(it.get("cat"), "其他"), TH["muted2"]),
                         (f"{pv:g}p" if pv is not None else "—", TH["accent"])]
                for k, (v, col) in enumerate(cells):
                    tk.Label(g, text=v, bg=BG, fg=col,
                             font=("Microsoft YaHei UI", 9, "bold") if k == 1 else ("Microsoft YaHei UI", 9)).grid(
                        row=ri, column=2 + k, sticky="w", pady=1)
            else:
                ct, cc = _chg(it.get("chg24"))
                cells = [(str(it.get("vol7") or 0), TH["fg"]),
                         (f"{it['avg7']:g}p" if it.get("avg7") is not None else "—", TH["fg2"]),
                         (ct, cc),
                         (str(it.get("vol48") or "—"), TH["muted2"]),
                         (str(it.get("vol90") or "—"), TH["muted2"])]
                for k, (v, col) in enumerate(cells):
                    tk.Label(g, text=v, bg=BG, fg=col,
                             font=("Microsoft YaHei UI", 9, "bold") if k == 0 else ("Microsoft YaHei UI", 9)).grid(
                        row=ri, column=2 + k, sticky="w", pady=1)
        if not rows:
            tk.Label(inner, text="暂无数据", bg=BG, fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10, pady=10)
        tk.Frame(inner, bg=BG, height=6).pack()
        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=20, pady=(4, 12))
        tk.Label(foot, text="数据：warframe.market 官方接口（缓存 20 分钟）", bg=BG, fg=TH["faint"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Button(foot, text="关闭", command=win.destroy).pack(side="right")
        try:
            win.geometry("900x660+380+100")
            win.minsize(760, 420)
        except Exception:
            pass

    def _render_market(self):
        data = self._market_data or {}
        inner = self.market_inner
        for w in inner.winfo_children():
            w.destroy()
        ts = float(data.get("ts") or 0)
        full_ready = int(data.get("limit") or 0) >= market.FULL_CANDIDATES
        self.market_state.set(
            f"更新于 {time.strftime('%H:%M', time.localtime(ts))} · 近 4 小时新挂单 {data.get('orders_total', 0)} 条 · 候选 {data.get('top_n', 0)} 个" + ("（Top 100 已就绪）" if full_ready else "（后台补齐 Top 100…）"))
        BG = TH["bg"]
        cat = getattr(self, "_market_cat", "all")
        desc = bool(getattr(self, "_market_sort_desc", True))

        def head(text, sub="", action=None):
            fr = tk.Frame(inner, bg=BG)
            fr.pack(fill="x", padx=10, pady=(12, 2))
            if action:
                atxt, acmd = action
                tk.Button(fr, text=atxt, command=acmd, bd=0, bg=BG, fg=TH["accent"],
                          activebackground=BG, activeforeground=TH["accent_hi"],
                          font=("Microsoft YaHei UI", 9), cursor="hand2", relief="flat",
                          highlightthickness=0).pack(side="right", padx=(6, 4))
            tk.Label(fr, text=text, bg=BG, fg=TH["title"],
                     font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
            if sub:
                tk.Label(fr, text=sub, bg=BG, fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(8, 0), pady=(3, 0))

        def link_in(parent, r, c, it, width=None):
            lb = tk.Label(parent, text=market.disp_name(it), bg=BG, fg=TH["accent"],
                          font=("Microsoft YaHei UI", 9), cursor="hand2")
            lb.grid(row=r, column=c, sticky="w", padx=(0, 8), pady=1)
            lb.bind("<Button-1>", lambda e, s=it.get("slug"), z=it.get("zh"), rk=it.get("rank"): self._market_show_trend(s, z, rk))

        def two_col(rows, cols, rowfn, per=10):
            """分列展示：左右两列，每列 per 条（默认 20 条）"""
            wrap = tk.Frame(inner, bg=BG)
            wrap.pack(fill="x", padx=14)
            for ci in range(2):
                sub = rows[ci * per:(ci + 1) * per]
                g = tk.Frame(wrap, bg=BG)
                g.pack(side="left", fill="x", expand=True, padx=(0, 20) if ci == 0 else (0, 0))
                for k, (cn, cw) in enumerate(cols):
                    tk.Label(g, text=cn, bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8),
                             anchor="w").grid(row=0, column=k, sticky="w", padx=(0, 8), pady=(0, 2))
                    g.grid_columnconfigure(k, minsize=cw)
                for ri, it in enumerate(sub, 1):
                    rowfn(g, ri, it, ci * per + ri)

        def _chg(ch):
            if ch is None:
                return "—", TH["faint"]
            if ch > 0:
                return f"▲ {ch:+.1f}%", TH["ok"]
            if ch < 0:
                return f"▼ {ch:+.1f}%", TH["danger2"]
            return "0.0%", TH["muted2"]

        # ---- 一周销量榜（分列 20 条）----
        wk = market.week_rank(data, 20)
        head("🏆 一周销量榜", "近 7 天成交量 · 有等级的分等级展示 · 显示 20 条（分两列）",
             action=("查看详细（Top 100）›", lambda: self._market_detail("week")))
        if not wk:
            tk.Label(inner, text="暂无足够成交数据（或还没加载完）", bg=BG, fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=14)
        else:
            def week_row(g, ri, it, rank):
                tk.Label(g, text=str(rank), bg=BG, fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=0, sticky="w", pady=1)
                link_in(g, ri, 1, it)
                tk.Label(g, text=str(it.get("vol7") or 0), bg=BG, fg=TH["fg"],
                         font=("Microsoft YaHei UI", 9, "bold")).grid(row=ri, column=2, sticky="w", pady=1)
                a7 = it.get("avg7")
                tk.Label(g, text=(f"{a7:g}p" if a7 is not None else "—"), bg=BG, fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=3, sticky="w", pady=1)
                ctxt, ccol = _chg(it.get("chg24"))
                tk.Label(g, text=ctxt, bg=BG, fg=ccol,
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=4, sticky="w", pady=1)

            two_col(wk, [("#", 20), ("物品", 152), ("7天销量", 60), ("均价", 46), ("24h涨跌", 66)], week_row)

        # ---- 价格榜（总榜 / 分类榜；只按价格排序）----
        pr = market.price_rank(data, cat, desc, 20)
        ncat = len([e for e in market.rank_entries(data) if (cat == "all" or e.get("cat") == cat)])
        head("💰 价格榜", "按类型看 · 只按价格排序（高→低 / 低→高）· 有等级的分等级展示",
             action=("查看详细（Top 100）›", lambda: self._market_detail("price")))
        catbar = tk.Frame(inner, bg=BG)
        catbar.pack(fill="x", padx=14, pady=(2, 0))
        tk.Label(catbar, text="类型：", bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(0, 2))
        for _k, _label in market.CATEGORY_ORDER:
            _act = (_k == cat)
            tk.Button(catbar, text=_label, command=lambda kk=_k: self._market_set_cat(kk), bd=0, bg=BG,
                      fg=(TH["accent_mid"] if _act else TH["muted"]),
                      activebackground=BG, activeforeground=TH["accent_hi"],
                      font=("Microsoft YaHei UI", 9, "bold") if _act else ("Microsoft YaHei UI", 9),
                      cursor="hand2", relief="flat", highlightthickness=0, padx=7, pady=2).pack(side="left", padx=(0, 2))
        tk.Label(catbar, text="排序：", bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="right", padx=(0, 2))
        for _d, _t in ((False, "价格 ↑ 低→高"), (True, "价格 ↓ 高→低")):
            _act = (desc == _d)
            tk.Button(catbar, text=_t, command=lambda dd=_d: self._market_set_sort(dd), bd=0, bg=BG,
                      fg=(TH["accent_mid"] if _act else TH["muted"]),
                      activebackground=BG, activeforeground=TH["accent_hi"],
                      font=("Microsoft YaHei UI", 9, "bold") if _act else ("Microsoft YaHei UI", 9),
                      cursor="hand2", relief="flat", highlightthickness=0, padx=7, pady=2).pack(side="right", padx=(0, 2))
        tk.Label(inner, text=f"按「7 天成交均价」排序（没有 7 天成交则用 48h 均价 / 最新成交价）· 该类型共 {ncat} 条（有等级的分等级各算一条）· 显示 20 条",
                 bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=14, pady=(2, 2))
        if not pr:
            tk.Label(inner, text="这个类型暂时没有带价格的候选物品（候选 = 近 4 小时新挂单最多的 100 个物品）",
                     bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=14)
        else:
            _catname = dict(market.CATEGORY_ORDER)

            def price_row(g, ri, it, rank):
                tk.Label(g, text=str(rank), bg=BG, fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=0, sticky="w", pady=1)
                link_in(g, ri, 1, it)
                if cat == "all":
                    tk.Label(g, text=_catname.get(it.get("cat"), "其他"), bg=BG, fg=TH["muted2"],
                             font=("Microsoft YaHei UI", 8)).grid(row=ri, column=2, sticky="w", pady=1)
                    pcol = 3
                else:
                    pcol = 2
                pv = market.price_of(it)
                tk.Label(g, text=(f"{pv:g}p" if pv is not None else "—"), bg=BG, fg=TH["accent"],
                         font=("Microsoft YaHei UI", 9, "bold")).grid(row=ri, column=pcol, sticky="w", pady=1)

            if cat == "all":
                two_col(pr, [("#", 20), ("物品", 150), ("类型", 44), ("价格", 60)], price_row)
            else:
                two_col(pr, [("#", 20), ("物品", 190), ("价格", 70)], price_row)

        # ---- 我的销售排行 ----
        try:
            _ms = market.my_sales(8)
            mine, n_trades = _ms[0], _ms[2]
        except Exception:
            mine, n_trades = [], 0
        head("🧾 我的销售排行", f"基于本机成交/下架记录（订单从「我的订单」消失时自动记）· 共 {n_trades} 条")
        if not mine:
            tk.Label(inner, text="还没有成交/下架记录 —— 订单从「我的订单」消失时会自动记一笔（在「自动跟价·监控」页也能看）。",
                     bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=14)
        else:
            g3 = tk.Frame(inner, bg=BG)
            g3.pack(fill="x", padx=14)
            cols3 = [("#", 26), ("物品", 280), ("单数", 60), ("数量", 60), ("收入（白金）", 90), ("最近一笔", 100)]
            for ci, (cn, cw) in enumerate(cols3):
                tk.Label(g3, text=cn, bg=BG, fg=TH["muted"], font=("Microsoft YaHei UI", 8),
                         anchor="w").grid(row=0, column=ci, sticky="w", pady=(0, 2))
                g3.grid_columnconfigure(ci, minsize=cw)
            for ri, it in enumerate(mine, 1):
                tk.Label(g3, text=str(ri), bg=BG, fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=0, sticky="w", pady=1)
                tk.Label(g3, text=it.get("name") or "?", bg=BG, fg=TH["fg"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=1, sticky="w", pady=1)
                tk.Label(g3, text=str(it.get("n") or 0), bg=BG, fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=2, sticky="w", pady=1)
                tk.Label(g3, text=str(it.get("qty") or 0), bg=BG, fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 9)).grid(row=ri, column=3, sticky="w", pady=1)
                tk.Label(g3, text=f"{it.get('total') or 0}p", bg=BG, fg=TH["accent"],
                         font=("Microsoft YaHei UI", 9, "bold")).grid(row=ri, column=4, sticky="w", pady=1)
                lts = it.get("last") or 0
                tk.Label(g3, text=(time.strftime("%m-%d %H:%M", time.localtime(lts)) if lts else "—"), bg=BG,
                         fg=TH["muted2"], font=("Microsoft YaHei UI", 8)).grid(row=ri, column=5, sticky="w", pady=1)
        tk.Frame(inner, bg=BG, height=12).pack()

    def _market_show_trend(self, slug, zh, rank=None):
        if not slug:
            return
        disp = (zh or slug) + (f"（{rank}级）" if rank is not None else "")
        self.status.set(f"正在拉取「{disp}」行情走势…")

        def work():
            payload, err = None, ""
            try:
                payload = market.fetch_stats(slug)
            except Exception as e:
                err = str(e)[:60]
            s = market.summarize_stats(payload, rank=rank) if payload else {}
            pts = market.trend_series(payload, rank=rank) if payload else []

            def done():
                if not payload:
                    self.status.set(f"走势加载失败：{err or '无数据'}")
                    return
                self._show_trend_dialog(slug, disp, s or {}, pts)
            try:
                self.root.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _price_show_trend(self):
        info = getattr(self, "_last_price_info", None) or {}
        slug = info.get("slug")
        if not slug:
            messagebox.showinfo("行情走势", "先在「百科」查一个物品，再点「走势」。", parent=self.root)
            return
        self._market_show_trend(slug, info.get("disp") or slug)

    def _show_trend_dialog(self, slug, zh, s, pts):
        win = tk.Toplevel(self.root)
        win.title(f"行情走势 · {zh}")
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text=f"📈 {zh}", bg=TH["bg"], fg=TH["title"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=20, pady=(14, 2))
        parts = []
        if s.get("last") is not None:
            parts.append(f"最新成交约 {s['last']:g}p")
        if s.get("chg24") is not None:
            parts.append(f"24h 涨跌 {s['chg24']:+.1f}%")
        if s.get("vol48") is not None:
            parts.append(f"48h 成交 {s['vol48']} 单")
        if s.get("vol90") is not None:
            parts.append(f"90 天成交 {s['vol90']} 单")
        if s.get("avg90") is not None:
            parts.append(f"90 天均价 {s['avg90']:g}p")
        if s.get("hi90") is not None:
            parts.append(f"90 天高/低 {s['hi90']:g}/{s['lo90']:g}p")
        tk.Label(win, text=" ｜ ".join(parts) or "暂无成交统计", bg=TH["bg"], fg=TH["muted2"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=20)
        W, H = 640, 280
        cv = tk.Canvas(win, width=W, height=H, bg=TH["bg"], highlightthickness=1,
                       highlightbackground=TH["border"])
        cv.pack(padx=20, pady=(10, 4))
        if not pts:
            cv.create_text(W // 2, H // 2, text="暂无成交数据（这件物品最近 90 天没有成交记录）",
                           fill=TH["muted"], font=("Microsoft YaHei UI", 10))
        else:
            l, r, t0, b0 = 52, 16, 16, H - 34
            vol_h = 42
            line_bottom = b0 - vol_h - 8
            vals = [p["avg"] for p in pts]
            vmin, vmax = min(vals), max(vals)
            if vmax == vmin:
                vmax += 1
                vmin = max(0, vmin - 1)
            pad = (vmax - vmin) * 0.08
            vmin, vmax = max(0, vmin - pad), vmax + pad
            tt0, tt1 = pts[0]["t"], pts[-1]["t"]
            span = max(1.0, tt1 - tt0)

            def X(t):
                return l + (t - tt0) / span * (W - l - r)

            def Y(v):
                return line_bottom - (v - vmin) / (vmax - vmin) * (line_bottom - t0)

            for k in range(4):
                yv = vmin + (vmax - vmin) * k / 3
                yy = Y(yv)
                cv.create_line(l, yy, W - r, yy, fill=TH["line"])
                cv.create_text(l - 6, yy, text=(f"{yv:.0f}"), anchor="e", fill=TH["muted"],
                               font=("Microsoft YaHei UI", 8))
            maxvol = max(p["vol"] for p in pts) or 1
            bw = max(2.0, min(8.0, (W - l - r) / max(1, len(pts)) * 0.6))
            for p in pts:
                xx = X(p["t"])
                hh = (p["vol"] / maxvol) * vol_h
                cv.create_rectangle(xx - bw / 2, b0 - hh, xx + bw / 2, b0, fill=TH["border"], outline="")
            co = []
            for p in pts:
                co.append(X(p["t"]))
                co.append(Y(p["avg"]))
            if len(co) >= 4:
                cv.create_line(*co, fill=TH["accent"], width=2)
            for p in pts:
                xx, yy = X(p["t"]), Y(p["avg"])
                cv.create_oval(xx - 2, yy - 2, xx + 2, yy + 2, fill=TH["accent"], outline="")
            cv.create_text(l, b0 + 12, text=pts[0]["date"], anchor="w", fill=TH["muted"],
                           font=("Microsoft YaHei UI", 8))
            cv.create_text(W - r, b0 + 12, text=pts[-1]["date"], anchor="e", fill=TH["muted"],
                           font=("Microsoft YaHei UI", 8))
            mid = pts[len(pts) // 2]
            cv.create_text(X(mid["t"]), b0 + 12, text=mid["date"], anchor="center", fill=TH["muted"],
                           font=("Microsoft YaHei UI", 8))
            cv.create_text(l, t0 - 6, text="成交均价", anchor="w", fill=TH["muted"],
                           font=("Microsoft YaHei UI", 8))
            cv.create_text(W - r, b0 - 4, text="成交量", anchor="e", fill=TH["faint"],
                           font=("Microsoft YaHei UI", 8))
        tk.Label(win, text="90 天日线：每日成交均价（只画有成交的日子）· 柱 = 当日成交量", bg=TH["bg"],
                 fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=20)
        brow = tk.Frame(win, bg=TH["bg"])
        brow.pack(fill="x", padx=20, pady=(10, 14))

        def goto_price():
            try:
                win.destroy()
                self.switch_tab(0)
                self.price_entry.delete(0, "end")
                self.price_entry.insert(0, zh)
                self.do_price()
            except Exception:
                pass
        ttk.Button(brow, text="去百科查价", command=goto_price).pack(side="left")
        ttk.Button(brow, text="关闭", command=win.destroy).pack(side="right")
        try:
            win.update_idletasks()
            win.geometry(f"680x{win.winfo_reqheight()}")
        except Exception:
            pass

    def build_price_tab(self, parent):
        """百科：查价 / 获取方式 / 遗物查询 + 对照表（顶部子页切换）"""
        outer = ttk.Frame(parent)
        seg = ttk.Frame(outer)
        seg.pack(fill="x", padx=10, pady=(6, 2))
        self._ba_mode = "price"
        self.ba_price_btn = tk.Button(seg, text="查价 · 百科", bd=0, bg=TH["bg"], fg=TH["accent_mid"],
                                      relief="flat", cursor="hand2", highlightthickness=0,
                                      font=("Microsoft YaHei UI", 10, "bold"), padx=14, pady=5,
                                      command=lambda: self._ba_switch("price"))
        self.ba_price_btn.pack(side="left")
        self.ba_check_btn = tk.Button(seg, text="对照表", bd=0, bg=TH["bg"], fg=TH["muted"],
                                      relief="flat", cursor="hand2", highlightthickness=0,
                                      font=("Microsoft YaHei UI", 10), padx=14, pady=5,
                                      command=lambda: self._ba_switch("check"))
        self.ba_check_btn.pack(side="left", padx=(4, 0))
        self._ba_hint = tk.Label(seg, text="", bg=TH["bg"], fg=TH["muted"],
                                 font=("Microsoft YaHei UI", 8))
        self._ba_hint.pack(side="left", padx=10)
        self.ba_price_frame = ttk.Frame(outer)
        self.ba_check_frame = ttk.Frame(outer)
        self._build_check_into(self.ba_check_frame)
        self.ba_price_frame.pack(fill="both", expand=True)
        self._ba_style()
        f = self.ba_price_frame
        # 物品搜索
        top = ttk.Frame(f)
        top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="搜物品：").pack(side="left", padx=(0, 6))
        self.price_entry = ttk.Entry(top, width=40)
        self.price_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.price_entry.bind("<Return>", lambda e: self._price_enter())
        self.price_entry.bind("<KeyRelease>", self._on_price_typing)
        self.price_entry.bind("<Down>", lambda e: self._focus_suggest())
        self.price_btn = ttk.Button(top, text="查询", command=self.do_price,
                                    style="Accent.TButton", width=10)
        self.price_btn.pack(side="left")
        self.price_recent_frame = ttk.Frame(f)
        self.price_recent_frame.pack(fill="x", padx=10)
        self._recent_show(self.price_recent_frame, "recent_price", self._price_from_recent)
        self.price_entry.bind("<Escape>", lambda e: (self.price_entry.delete(0, "end"),
                                                     self._focus_search()))
        # 实时候选列表（默认隐藏）
        self.suggest_frame = ttk.Frame(f)
        self.suggest_list = tk.Listbox(self.suggest_frame, height=6, font=("Microsoft YaHei UI", 9),
                                       activestyle="none", exportselection=False,
                                       selectbackground=TH["accent_deep"], selectforeground=TH["sel_fg"])
        self.suggest_list.pack(fill="x", padx=10)
        self.suggest_list.bind("<ButtonRelease-1>", self._on_suggest_pick)
        self.suggest_list.bind("<Return>", self._on_suggest_pick)
        self.suggest_list.bind("<Escape>", lambda e: (self.suggest_frame.pack_forget(),
                                                      self.price_entry.focus_set()))
        self._cands = []
        # 遗物查询入口（原百科页）
        rrow = ttk.Frame(f)
        rrow.pack(fill="x", padx=10, pady=(2, 0))
        ttk.Label(rrow, text="遗物查询：").pack(side="left")
        self.relic_entry = ttk.Entry(rrow, width=30)
        self.relic_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.relic_entry.bind("<Return>", lambda e: self._relic_enter())
        self.relic_entry.bind("<KeyRelease>", self._on_relic_typing)
        self.relic_entry.bind("<Down>", lambda e: self._focus_relic_suggest())
        ttk.Button(rrow, text="查遗物 / 查部件", command=self.do_relic_query,
                   width=16).pack(side="left")
        # 遗物查询联想（默认隐藏）
        self.relic_suggest_frame = ttk.Frame(f)
        self.relic_suggest_list = tk.Listbox(self.relic_suggest_frame, height=6,
                                             font=("Microsoft YaHei UI", 9),
                                             activestyle="none", exportselection=False,
                                             selectbackground=TH["accent_deep"], selectforeground=TH["sel_fg"])
        self.relic_suggest_list.pack(fill="x", padx=10)
        self.relic_suggest_list.bind("<ButtonRelease-1>", self._on_relic_suggest_pick)
        self.relic_suggest_list.bind("<Return>", self._on_relic_suggest_pick)
        self.relic_suggest_list.bind("<Escape>", lambda e: (self.relic_suggest_frame.pack_forget(),
                                                            self.relic_entry.focus_set()))
        self._relic_suggest_cands = []
        self._relic_suggest_after = None
        # 详情滚动区（价格 + 卖单 + 百科）
        frame = ttk.Frame(f)
        frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        self._wiki_detail_frame = frame
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.price_inner = ttk.Frame(canvas)
        self.price_inner.bind("<Configure>",
                              lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_w = canvas.create_window((0, 0), window=self.price_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_w: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._price_canvas = canvas
        # 滚轮：统一由 _on_mousewheel 处理（全局绑定）
        # 价格区
        self.price_result_label = tk.Label(self.price_inner, text="查询结果",
                                           bg=TH["bg"], fg=TH["fg2"],
                                           font=("Microsoft YaHei UI", 9, "bold"))
        self.price_result_label.pack(anchor="w", pady=(2, 0))
        rf = tk.Frame(self.price_inner, bg=TH["bg"])
        rf.pack(fill="x", pady=(1, 2))
        for c in (1, 3, 5):
            rf.columnconfigure(c, weight=1)
        self._price_cells = {}
        layout = [
            ("name", 0, 0, "物品："), ("src", 0, 2, "来源："), ("cnt", 0, 4, "卖单："),
            ("min", 1, 0, "最低："), ("avg", 1, 2, "平均："), ("max", 1, 4, "最高："),
            ("sug", 2, 0, "建议上架："), ("buy", 2, 2, "最高买价："), ("tip", 2, 4, ""),
        ]
        for key, row, col, title in layout:
            tk.Label(rf, text=title, bg=TH["bg"], fg=TH["muted2"],
                     font=("Microsoft YaHei UI", 9)).grid(row=row, column=col, sticky="w")
            lbl = tk.Label(rf, text="—", bg=TH["bg"], fg=TH["fg"], anchor="w",
                           font=("Microsoft YaHei UI", 9, "bold"))
            lbl.grid(row=row, column=col + 1, sticky="w", padx=(0, 14))
            self._price_cells[key] = lbl
        self._price_cells["tip"].config(font=("Microsoft YaHei UI", 8), fg=TH["muted"])
        # 等级切换（mod/赋能才显示）
        self.rank_frame = ttk.Frame(self.price_inner)
        self.rank_frame.pack(fill="x", pady=(2, 0))
        # 操作按钮：加监控 / 复制报价
        act = ttk.Frame(self.price_inner)
        act.pack(fill="x", pady=(2, 0))
        ttk.Button(act, text="☆ 加监控（目标价提醒）", command=self._watch_add_current).pack(side="left")
        ttk.Button(act, text="复制报价", command=self._copy_quote).pack(side="left", padx=6)
        self.set_btn = ttk.Button(act, text="拆卖比价", command=self._set_compare, state="disabled")
        self.set_btn.pack(side="left", padx=6)
        ttk.Button(act, text="📈 走势", command=self._price_show_trend).pack(side="left", padx=(0, 6))
        tk.Label(act, text="监控每 2 分钟自动查；达标 → 托盘气泡 + 提示音",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left", padx=6)
        # 卖单
        tk.Label(self.price_inner, text="卖单列表（游戏中优先）· 点「联系卖家」复制官方格式私聊（/w 玩家名 …，含应用名）",
                 bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(4, 0))
        self.price_orders_inner = ttk.Frame(self.price_inner)
        self.price_orders_inner.pack(fill="x", pady=(1, 4))
        # 百科 / 获取方式
        ttk.Separator(self.price_inner, orient="horizontal").pack(fill="x", pady=(6, 4))
        self.wiki_inner = ttk.Frame(self.price_inner)
        self.wiki_inner.pack(fill="x")
        tk.Label(self.wiki_inner, text="输入物品名开始查询：价格 + 获取方式（百科）",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        return outer

    def _ba_style(self):
        """百科子页（查价 / 对照表）：素色文字切换（无底色块；选中 = 金棕字加粗）"""
        try:
            on = {"bg": TH["bg"], "fg": TH["accent_mid"], "activebackground": TH["hover"],
                  "activeforeground": TH["accent_hi"], "font": ("Microsoft YaHei UI", 10, "bold")}
            off = {"bg": TH["bg"], "fg": TH["muted"], "activebackground": TH["hover"],
                   "activeforeground": TH["accent_hi"], "font": ("Microsoft YaHei UI", 10)}
            if self._ba_mode == "price":
                self.ba_price_btn.config(**on)
                self.ba_check_btn.config(**off)
                self._ba_hint.config(text="查价 + 获取方式 + 遗物查询（↑↓ 选候选，回车确认）")
            else:
                self.ba_price_btn.config(**off)
                self.ba_check_btn.config(**on)
                self._ba_hint.config(text="维护对照清单 → 截图 / 选图 → 自动标出已入库 / 未入库")
        except Exception:
            pass

    def _ba_switch(self, mode):
        """百科页内切换：price（查价·百科）/ check（对照表）"""
        self._ba_mode = mode
        try:
            if mode == "check":
                self.ba_price_frame.pack_forget()
                self.ba_check_frame.pack(fill="both", expand=True)
            else:
                self.ba_check_frame.pack_forget()
                self.ba_price_frame.pack(fill="both", expand=True)
            self._ba_style()
        except Exception:
            pass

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
                self.suggest_frame.pack(fill="x", before=self._wiki_detail_frame)
            except Exception:
                self.suggest_frame.pack(fill="x")
        else:
            self.suggest_frame.pack_forget()

    def _price_from_recent(self, term):
        self.price_entry.delete(0, "end")
        self.price_entry.insert(0, term)
        self.do_price()

    def _price_enter(self):
        """查价回车：联想可见时选当前高亮项（默认第一项）并查询，否则直接查"""
        if self._cands and self.suggest_frame.winfo_ismapped():
            sel = self.suggest_list.curselection()
            idx = sel[0] if sel else 0
            self.suggest_list.selection_clear(0, "end")
            self.suggest_list.selection_set(idx)
            self._on_suggest_pick()
            return "break"
        self.do_price()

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

    @staticmethod
    def _rank_label(rank, maxr):
        """等级显示名：0 / 1.. / 满级 / 全部等级"""
        if rank is None:
            return "全部等级"
        return "满级" if rank == maxr else f"等级 {rank}"

    def _en_name_for(self, slug):
        try:
            meta = matcher.item_meta(slug)
            if meta and meta[1]:
                return meta[1]
        except Exception:
            pass
        return slug.replace("_", " ").title()

    def _render_rank_buttons(self, info, selected=None, sel_sub=None):
        """等级按钮（mod/赋能）+ 品质/类型按钮（遗物 完好/强化/无瑕/光辉、裂罅 未揭示…）"""
        for w in self.rank_frame.winfo_children():
            w.destroy()
        ranks = info.get("ranks") or []
        by = info.get("by_rank") or {}
        subtypes = info.get("subtypes") or []
        by_sub = info.get("by_subtype") or {}
        if len(ranks) < 2 and len(subtypes) < 2:
            return
        row_i = 0
        if len(ranks) > 1:
            maxr = max(ranks)
            ttk.Label(self.rank_frame, text="等级：").grid(row=row_i, column=0, sticky="w")
            per_row = 5
            btns = []
            for i, rr in enumerate(ranks):
                d = by.get(rr) or {}
                label = "满级" if rr == maxr else str(rr)
                txt = f"{label}: {d.get('min')}p" if d.get("min") is not None else label
                b = ttk.Button(self.rank_frame, text=txt, width=9,
                               command=lambda r=rr: self._requery_rank(info["slug"], r, sel_sub))
                b.grid(row=row_i + i // per_row, column=1 + i % per_row, padx=2, pady=1, sticky="w")
                btns.append((rr, b))
            idx_all = len(ranks)
            b_all = ttk.Button(self.rank_frame, text="全部", width=6,
                               command=lambda: self._requery_rank(info["slug"], None, sel_sub))
            b_all.grid(row=row_i + idx_all // per_row, column=1 + idx_all % per_row,
                       padx=2, pady=1, sticky="w")
            for rr, b in btns:
                if rr == selected:
                    b.configure(style="Accent.TButton")
            if selected is None:
                b_all.configure(style="Accent.TButton")
            ttk.Label(self.rank_frame, text="默认 0 级；点数字只看该等级（满级=10/5）",
                      foreground=TH["muted"],
                      font=("Microsoft YaHei UI", 8)).grid(row=row_i, column=1 + per_row + 1,
                                                           sticky="w", padx=6)
            row_i += (idx_all + 1 + per_row - 1) // per_row
        if len(subtypes) > 1:
            is_quality = any(x in ("intact", "exceptional", "flawless", "radiant") for x in subtypes)
            ttk.Label(self.rank_frame, text="品质：" if is_quality else "类型：").grid(
                row=row_i, column=0, sticky="w")
            sbtns = []
            for i, ss in enumerate(subtypes):
                d = by_sub.get(ss) or {}
                label = api.subtype_zh(ss)
                txt = f"{label}: {d.get('min')}p" if d.get("min") is not None else label
                b = ttk.Button(self.rank_frame, text=txt, width=10,
                               command=lambda x=ss: self._requery_rank(info["slug"], selected, x))
                b.grid(row=row_i, column=1 + i, padx=2, pady=1, sticky="w")
                sbtns.append((ss, b))
            for ss, b in sbtns:
                if ss == sel_sub:
                    b.configure(style="Accent.TButton")
            ttk.Label(self.rank_frame, text="默认第一个（遗物=完好）", foreground=TH["muted"],
                      font=("Microsoft YaHei UI", 8)).grid(row=row_i, column=1 + len(subtypes),
                                                           sticky="w", padx=6)

    def _requery_rank(self, slug, rank, subtype=None):
        self._price_rank = rank
        self._price_subtype = subtype
        self.status.set("按等级/品质重新查询...")
        en = self._en_name_for(slug)

        def work():
            try:
                info = api.query_price(slug, rank, subtype)
                disp = slug.replace("_", " ").title()
                try:
                    meta = matcher.item_meta(slug)
                    if meta:
                        disp = meta[0] or meta[1] or disp
                except Exception:
                    pass
                maxr = max(info.get("ranks") or [0])
                parts = []
                if len(info.get("ranks") or []) > 1:
                    parts.append(self._rank_label(rank, maxr))
                subs = info.get("subtypes") or []
                s_sub = info.get("subtype") if len(subs) > 1 else None
                self._price_subtype = s_sub
                if s_sub:
                    parts.append(api.subtype_zh(s_sub))
                rtxt = ("（" + " · ".join(parts) + "）") if parts else ""
                self.root.after(0, lambda: self._render_price_info(disp, info, rtxt))
                self.root.after(0, lambda ii=info, sel=rank, ss=s_sub:
                                self._render_rank_buttons(ii, sel, ss))
                self.root.after(0, lambda s=slug, e=en, r=rank, ss=s_sub:
                                self._show_price_orders(s, e, r, ss))
                self.status.set("完成")
            except Exception as e:
                _msg = str(e)[:120]
                self.root.after(0, lambda: self.status.set(f"失败：{_msg}"))
        threading.Thread(target=work, daemon=True).start()

    def _render_price_info(self, disp, info, rtxt=""):
        c = self._price_cells

        def v(x):
            return f"{x}p" if x is not None else "无"
        c["name"].config(text=disp + rtxt, fg=TH["fg"])
        c["src"].config(text=f"{info.get('basis', '')}（{info.get('n_basis', 0)} 个）")
        c["cnt"].config(text=str(info.get("n_sell", 0)))
        c["min"].config(text=v(info.get("min_sell")), fg=TH["ok"])
        c["avg"].config(text=v(info.get("avg_sell")))
        c["max"].config(text=v(info.get("max_sell")))
        mn = info.get("min_sell")
        c["sug"].config(text=f"{max(1, mn - 1)}p" if mn else "—", fg=TH["ok"])
        c["buy"].config(text=v(info.get("min_buy")))
        _tip = "建议上架 = 最低价 - 1"
        try:
            _st = history.stats(info.get("slug"), info.get("rank"), info.get("subtype"))
            if _st and _st.get("n", 0) >= 1:
                _tip += f" ｜ 近{_st['days']}天：最低 {_st['min']}p · 均价 {_st['avg']}p（记录 {_st['n']} 次）"
        except Exception:
            pass
        c["tip"].config(text=_tip)
        try:
            _slug = info.get("slug") or ""
            _mode = None
            if _slug.endswith("_set") and matcher.set_parts(_slug):
                _mode = "set"
            elif matcher.set_of_part(_slug):
                _mode = "part"
            self._set_mode = _mode
            if _mode == "set":
                self.set_btn.config(text="拆卖比价（整套 vs 部件）", state="normal")
            elif _mode == "part":
                self.set_btn.config(text="看所属套装比价", state="normal")
            else:
                self.set_btn.config(text="拆卖比价", state="disabled")
        except Exception:
            self._set_mode = None
        try:
            self._last_price_info = {
                "disp": disp, "rtxt": rtxt, "slug": info.get("slug"),
                "rank": info.get("rank"), "subtype": info.get("subtype"),
                "min": info.get("min_sell"), "avg": info.get("avg_sell"),
                "max": info.get("max_sell"), "buy": info.get("min_buy"),
                "basis": info.get("basis"), "n": info.get("n_basis"),
                "n_sell": info.get("n_sell"),
            }
        except Exception:
            pass

    def _price_error(self, msg, sug=None):
        self._last_price_info = None
        try:
            self._set_mode = None
            self.set_btn.config(text="拆卖比价", state="disabled")
        except Exception:
            pass
        c = self._price_cells
        c["name"].config(text=msg, fg=TH["danger"])
        for k in ("src", "cnt", "min", "avg", "max", "sug", "buy"):
            c[k].config(text="—", fg=TH["fg"])
        if sug:
            c["tip"].config(text="试试：" + "、".join(x[1] for x in sug[:4]))
        else:
            c["tip"].config(text="")

    def _show_price_orders(self, slug, en_name, rank=None, subtype=None):
        zh_name = None
        try:
            meta = matcher.item_meta(slug)
            if meta:
                zh_name = meta[0]
        except Exception:
            pass
        subs = []
        try:
            subs = api.item_subtypes(slug)
        except Exception:
            subs = []
        # 私聊里的中文名带上品质（遗物：后纪 K14 遗物（完好））
        if subtype and len(subs) > 1:
            self._order_zh_name = (zh_name or "") + f"（{api.subtype_zh(subtype)}）"
        else:
            self._order_zh_name = zh_name
        self._order_rank = rank
        for w in self.price_orders_inner.winfo_children():
            w.destroy()
        try:
            orders = api.order_book(slug, 20, rank, subtype)
        except Exception:
            orders = []
        if not orders:
            ttk.Label(self.price_orders_inner, text="暂无卖单").pack(anchor="w")
            return
        try:
            _meta = matcher.item_meta(slug)
            _maxr = int(_meta[3] or 0) if _meta else 0
        except Exception:
            _maxr = 0
        for o in orders:
            user = o.get("user") or {}
            row = ttk.Frame(self.price_orders_inner)
            row.pack(fill="x", pady=0)
            row.columnconfigure(1, weight=1)
            ttk.Label(row, text=f"{o.get('platinum')}p", width=7,
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
            seller = user.get("ingameName") or user.get("ingame_name") or "?"
            orank = o.get("rank")
            orank = 0 if orank is None else int(orank)
            rtxt = ""
            if _maxr > 0:
                if orank > 0:
                    rtxt = " 满级" if orank >= _maxr else f" {orank} 级"
                elif rank is not None:
                    rtxt = " 0 级"
            ttk.Label(row, text=f"{seller}（{self._st_zh(user.get('status'))}）{rtxt}", anchor="w",
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=f"x{o.get('quantity')}", width=4,
                      font=("Microsoft YaHei UI", 9)).grid(row=0, column=2, sticky="w")
            ttk.Button(row, text="联系卖家", width=9,
                       command=lambda s=seller, p=o.get("platinum"),
                       r=(orank if _maxr > 0 else None),
                       st_=o.get("subtype"), q_=o.get("quantity"):
                       self._copy(api.buy_message(en_name, s, p, r, None,
                                                  subtype=st_, quantity=q_))).grid(
                row=0, column=3, sticky="e")

    def build_list_shot_tab(self, parent):
        """上架（合并）：手动上架 / 截图批量上架 两个子页"""
        outer = ttk.Frame(parent)
        bar = ttk.Frame(outer)
        bar.pack(fill="x", padx=10, pady=(8, 0))
        self.list_sub_btns = []
        self.list_sub_frames = []
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True)
        for name, builder in (("手动上架", self.build_list_tab),
                              ("截图批量上架", self.build_shot_tab)):
            fr = builder(body)
            idx = len(self.list_sub_frames)
            self.list_sub_frames.append(fr)
            b = ttk.Button(bar, text=name, command=lambda i=idx: self._switch_list_sub(i))
            b.pack(side="left", padx=(0, 6))
            self.list_sub_btns.append(b)
        self._switch_list_sub(0)
        return outer

    def _switch_list_sub(self, idx):
        for i, fr in enumerate(self.list_sub_frames):
            if i == idx:
                fr.pack(fill="both", expand=True)
            else:
                fr.pack_forget()
        for i, b in enumerate(self.list_sub_btns):
            try:
                b.configure(style="Accent.TButton" if i == idx else "TButton")
            except Exception:
                pass

    def build_list_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f)
        top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="物品名：").pack(side="left")
        self.list_item = ttk.Entry(top, width=32)
        self.list_item.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Label(top, text="交易：").pack(side="left")
        self.list_side = tk.StringVar(value="出售")
        self.list_side_cb = ttk.Combobox(top, textvariable=self.list_side, state="readonly",
                                         width=6, values=["出售", "求购"], takefocus=0)
        self.list_side_cb.pack(side="left")
        self.list_side_cb.bind("<<ComboboxSelected>>", lambda e: self._on_list_side_change())
        self.list_item.bind("<KeyRelease>", self._on_list_typing)
        self.list_item.bind("<Down>", lambda e: self._focus_list_suggest())
        self.list_item.bind("<Return>", lambda e: self._list_enter())
        # 联想候选（默认隐藏）
        self.list_suggest_frame = ttk.Frame(f)
        self.list_suggest_list = tk.Listbox(self.list_suggest_frame, height=6,
                                            selectbackground=TH["accent_deep"], selectforeground=TH["sel_fg"],
                                            font=("Microsoft YaHei UI", 9),
                                            activestyle="none", exportselection=False)
        self.list_suggest_list.pack(fill="x", padx=10)
        self.list_suggest_list.bind("<ButtonRelease-1>", self._on_list_suggest_pick)
        self.list_suggest_list.bind("<Return>", self._on_list_suggest_pick)
        self.list_suggest_list.bind("<Escape>", lambda e: (self.list_suggest_frame.pack_forget(),
                                                           self.list_item.focus_set()))
        self._list_cands = []
        self._list_suggest_val = None
        # 价格参考
        self.list_ref_label = tk.Label(f, text="价格参考（游戏中 / 在线 / 离线）", bg=TH["bg"],
                                       fg=TH["fg2"], font=("Microsoft YaHei UI", 9, "bold"))
        self.list_ref_label.pack(anchor="w", padx=10, pady=(6, 0))
        self.list_ref = tk.Text(f, height=6, font=("Microsoft YaHei UI", 9), state="disabled",
                                bg=TH["card"], bd=1, relief="solid")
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
        ttk.Label(rrow, text="  类型：").pack(side="left")
        self.list_subtype = tk.StringVar(value="")
        self.list_subtype_cb = ttk.Combobox(rrow, textvariable=self.list_subtype, width=10,
                                            state="disabled", values=[])
        self.list_subtype_cb.pack(side="left")
        self.list_subtype_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_list_ref())
        ttk.Label(rrow, text="（mod/赋能选等级；遗物/裂罅等选类型；普通物品不用管）",
                  foreground=TH["muted"],
                  font=("Microsoft YaHei UI", 8)).pack(side="left", padx=8)
        self.list_submit_btn = ttk.Button(f, text="上架", command=self.do_list,
                                          style="Accent.TButton")
        self.list_submit_btn.pack(anchor="w", padx=10, pady=10)
        ttk.Label(f, text="说明：上架 / 求购都走 API 自动完成（需已登录令牌，点右上角「登录 / 刷新令牌」直接输账号密码登录）；"
                          "求购 = 挂你想收的价格和数量，等别人卖给你。",
                  foreground=TH["muted"]).pack(anchor="w", padx=10)
        return f

    def _on_list_side_change(self):
        """出售 / 求购 切换 → 改参考标题、按钮文字，并按新方向重查参考价"""
        try:
            is_buy = self.list_side.get() == "求购"
            self.list_ref_label.config(
                text=("求购参考（收价：游戏中优先 / 在线 / 离线）" if is_buy
                      else "价格参考（游戏中 / 在线 / 离线）"))
            self.list_submit_btn.config(text=("发布求购" if is_buy else "上架"))
            self._list_last_slug = None
            if self.list_item.get().strip():
                self._refresh_list_ref()
        except Exception:
            pass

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

    def _list_enter(self):
        """手动上架回车：联想可见时选择高亮项，否则刷新参考"""
        if self._list_cands and self.list_suggest_frame.winfo_ismapped():
            sel = self.list_suggest_list.curselection()
            idx = sel[0] if sel else 0
            self.list_suggest_list.selection_clear(0, "end")
            self.list_suggest_list.selection_set(idx)
            self._on_list_suggest_pick()
            return "break"
        self._refresh_list_ref()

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
                m = matcher.resolve_item(name)
                if not m:
                    cands = matcher.resolve_candidates(name, 6)
                    if cands:
                        txt = "没找到唯一物品，试试：\n" + "\n".join("· " + c[0] for c in cands[:5])
                    else:
                        txt = "没找到这个物品，换个写法试试"
                    self.root.after(0, lambda: self._set_list_ref(txt))
                    return
                slug = m[1]
                maxr = matcher.max_rank(slug)
                rk = None
                if maxr > 0:
                    if getattr(self, "_list_last_slug", None) != slug:
                        rk = 0
                        self.root.after(0, lambda: self.list_rank.set("0"))
                    else:
                        try:
                            rk = int(self.list_rank.get() or 0)
                        except Exception:
                            rk = 0
                        rk = min(rk, maxr)
                # 品质/类型（遗物/裂罅/鱼类等有 subtypes 的物品）
                try:
                    sts = api.item_subtypes(slug)
                except Exception:
                    sts = []
                sub_val = None
                if sts:
                    labels = [api.subtype_zh(s) for s in sts]
                    changed = getattr(self, "_list_last_slug", None) != slug
                    cur = self.list_subtype.get().strip()
                    if changed or cur not in labels:
                        cur = labels[0]
                        self.root.after(0, lambda v=cur, lbs=labels: (
                            self.list_subtype_cb.configure(values=lbs, state="readonly"),
                            self.list_subtype.set(v)))
                    else:
                        self.root.after(0, lambda lbs=labels: self.list_subtype_cb.configure(
                            values=lbs, state="readonly"))
                    sub_val = sts[labels.index(cur)]
                else:
                    self.root.after(0, lambda: (
                        self.list_subtype_cb.configure(values=[], state="disabled"),
                        self.list_subtype.set("")))
                self._list_last_slug = slug
                is_buy = self.list_side.get() == "求购"
                side = "buy" if is_buy else "sell"
                ref = api.price_by_status(slug, rk, sub_val, side)
                disp = m[3] or m[4] or slug
                _parts = []
                if rk is not None:
                    _parts.append(f"等级 {rk}")
                if sub_val:
                    _parts.append(api.subtype_zh(sub_val))
                rtxt = ("（" + " · ".join(_parts) + "）") if _parts else ""
                lines = [f"{'求购' if is_buy else '物品'}：{disp}{rtxt}"]
                suggestion = None

                def _pick(dd):
                    if is_buy:
                        v = dd.get("max") if dd.get("max") is not None else dd.get("min")
                        return (v + 1) if v else None
                    v = dd.get("min")
                    return max(1, v - 1) if v else None

                for key, label in (("ingame", "游戏中"), ("online", "在线"), ("offline", "离线")):
                    dd = ref.get(key) or {}
                    if dd.get("n"):
                        if is_buy:
                            lines.append(f"{label}：最高收价 {dd.get('max')}p · 均价 {dd['avg']}p（{dd['n']} 个）")
                        else:
                            lines.append(f"{label}：最低 {dd['min']}p · 均价 {dd['avg']}p（{dd['n']} 个）")
                        if key == "ingame" and suggestion is None:
                            suggestion = _pick(dd)
                    else:
                        lines.append(f"{label}：暂无")
                if suggestion is None:
                    for key in ("online", "offline"):
                        dd = ref.get(key) or {}
                        if dd.get("n"):
                            suggestion = _pick(dd)
                            break
                if suggestion:
                    if is_buy:
                        lines.append(f"建议求购：{suggestion}p（参考最高收价 +1）")
                    else:
                        lines.append(f"建议上架：{suggestion}p（参考最低价 -1）")
                self._list_suggest_val = suggestion
                try:
                    _grp = (ref.get("ingame") if (ref.get("ingame") or {}).get("n") else
                            (ref.get("online") if (ref.get("online") or {}).get("n") else (ref.get("offline") or {})))
                    self._list_ref_meta = {"slug": slug, "side": side,
                                           "min": (_grp or {}).get("min"), "max": (_grp or {}).get("max")}
                except Exception:
                    self._list_ref_meta = None
                txt = "\n".join(lines)
                self.root.after(0, lambda: self._set_list_ref(txt))

            except Exception as e:
                _msg = str(e)[:80]
                self.root.after(0, lambda: self._set_list_ref(f"价格参考获取失败：{_msg}"))

        threading.Thread(target=work, daemon=True).start()

    def _fill_suggest_price(self):
        v = getattr(self, "_list_suggest_val", None)
        if not v:
            self.status.set("先输入物品名，等价格参考出来再点")
            return
        self.list_price.delete(0, "end")
        self.list_price.insert(0, str(v))
        self.status.set(f"已填入建议价 {v}p")

    def build_auto_watch_tab(self, parent):
        """「自动跟价·监控」合并页：上面自动跟价（间隔 / 求购也跟 / 开关 / 状态），下面目标价提醒 + 成交/下架记录"""
        f = ttk.Frame(parent)
        # ===== ① 自动跟价 =====
        tk.Label(f, text="⚙ 自动跟价：把所有「出售」订单，按「游戏中最低价 −1」自动改价（保持最好卖）；求购单默认不动（可勾选一起跟）。",
                 bg=TH["bg"], fg=TH["fg"], font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        row = ttk.Frame(f); row.pack(anchor="w", padx=10, pady=2)
        ttk.Label(row, text="改价间隔：").pack(side="left")
        _iv = int(self.settings.get("interval_minutes", 5) or 5)
        if _iv < 2:
            _iv = 2
        self.interval_var = tk.StringVar(value=f"{_iv} 分钟")
        ttk.Combobox(row, textvariable=self.interval_var, state="readonly", width=10,
                     values=["2 分钟", "5 分钟", "10 分钟", "15 分钟", "30 分钟", "60 分钟"]).pack(side="left")
        self.auto_buy_var = tk.BooleanVar(value=bool(self.settings.get("auto_follow_buy", False)))
        ttk.Checkbutton(row, text="求购单也自动跟价（跟到「最高收价 +1」）", variable=self.auto_buy_var,
                        command=self._save_auto_buy).pack(side="left", padx=(16, 0))
        row_b = ttk.Frame(f); row_b.pack(anchor="w", padx=10, pady=(4, 0))
        self.auto_on = False
        self.auto_btn = ttk.Button(row_b, text="开启自动跟价", command=self.toggle_auto, style="Accent.TButton")
        self.auto_btn.pack(side="left")
        self.auto_state = tk.StringVar(value="未开启")
        ttk.Label(row_b, textvariable=self.auto_state, foreground=TH["muted2"]).pack(side="left", padx=10)
        tk.Label(f, text="合规提示：官方 API ≤3 次/秒、拍卖 ≤10 次/分钟；跟价间隔最小 2 分钟并带随机抖动，别设太频繁（频繁改价也有被举报风险）。",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=10, pady=(4, 0))
        self.interval_var.trace_add("write", lambda *a: self._save_interval())
        # ===== ② 目标价提醒 + 成交 / 下架记录（同一滚动区）=====
        ttk.Separator(f, orient="horizontal").pack(fill="x", padx=10, pady=(6, 4))
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(0, 2))
        ttk.Button(bar, text="刷新监控", command=self._refresh_watch_tab).pack(side="left")
        self.watch_state = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.watch_state, foreground=TH["muted2"]).pack(side="left", padx=8)
        ttk.Button(bar, text="导出成交 CSV", command=self._export_trades_csv).pack(side="right", padx=2)
        tk.Label(f, text="② 目标价提醒：在「百科」查到物品后点「☆ 加监控」；每 2 分钟自动查价，达标 → 托盘气泡 + 提示音；下面还有自动记录的成交 / 下架",
                 bg=TH["bg"], fg=TH["fg2"], font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.watch_inner = ttk.Frame(canvas)
        self.watch_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=self.watch_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.watch_canvas = canvas
        self.root.after(300, self._refresh_watch_tab)
        return f

    def _save_interval(self):
        try:
            mins = max(2, int(self.interval_var.get().replace(" 分钟", "")))
            self.settings["interval_minutes"] = mins
            config.save_settings(self.settings)
        except Exception:
            pass

    def _save_auto_buy(self):
        try:
            self.settings["auto_follow_buy"] = bool(self.auto_buy_var.get())
            config.save_settings(self.settings)
            self.status.set("求购单自动跟价：" + ("已开启" if self.auto_buy_var.get() else "已关闭"))
            config.log.info("求购单自动跟价：" + ("开" if self.auto_buy_var.get() else "关"))
        except Exception:
            pass

    def build_orders_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=6)
        ttk.Button(bar, text="刷新我的订单", command=self.do_refresh_orders, style="Accent.TButton").pack(side="left")
        self.orders_state = tk.StringVar(value="点「刷新我的订单」查看")
        ttk.Label(bar, textvariable=self.orders_state, foreground=TH["muted2"]).pack(side="left", padx=8)
        ttk.Button(bar, text="全选", width=5, command=lambda: self._orders_select(True)).pack(side="left", padx=(4, 2))
        ttk.Button(bar, text="全不选", width=6, command=lambda: self._orders_select(False)).pack(side="left", padx=2)
        ttk.Button(bar, text="删除所选", width=8, command=self._orders_batch_delete).pack(side="left", padx=(8, 2))
        ttk.Button(bar, text="标记所选已完成", width=13, command=self._orders_batch_close).pack(side="left", padx=2)
        ttk.Button(bar, text="导出 CSV", width=8, command=self._export_orders_csv).pack(side="right", padx=2)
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

    # ---------- 紫卡（搜索 + 分析 合并） ----------
    def build_riven_tab(self, parent):
        """紫卡：输入武器 + 选词条（或点⭐推荐词条）→ 一次查询同时出「评分/参考价」和「拍卖列表」"""
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="武器：").pack(side="left")
        self.riven_entry = ttk.Entry(top, width=24)
        self.riven_entry.pack(side="left")
        self.riven_entry.bind("<Return>", lambda e: self._weapon_enter(self.riven_entry, self.do_riven_query))
        ttk.Button(top, text="🔍 查价 / 分析", command=self.do_riven_query,
                   style="Accent.TButton").pack(side="left", padx=6)
        ttk.Button(top, text="⭐ 推荐词条", command=self.do_riven_recommend).pack(side="left", padx=(0, 2))
        ttk.Button(top, text="清空词条", command=self._clear_ra_rows).pack(side="left", padx=2)
        ttk.Button(top, text="📢 求购话术", command=self._copy_riven_wtb).pack(side="left", padx=2)
        shot_row = ttk.Frame(f); shot_row.pack(fill="x", padx=10, pady=(2, 0))
        self._add_weapon_suggest(f, self.riven_entry, api.riven_weapons, before=shot_row)
        ttk.Button(shot_row, text="📷 截图识别", command=self.do_riven_shot).pack(side="left")
        ttk.Button(shot_row, text="📋 从剪贴板", command=self.do_riven_clip).pack(side="left", padx=6)
        ttk.Button(shot_row, text="📁 选图片", command=self.do_riven_file).pack(side="left")
        tk.Label(shot_row, text="（截图 → 自动填词条 → 自动查价 + 分析）", bg=TH["bg"],
                 fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left", padx=8)
        self.riven_state = tk.StringVar(
            value="输入武器名 → 点「🔍 查价 / 分析」：不选词条 = 看该武器全部紫卡在售（最低价优先）；选了词条 = 评分/参考价 + 拍卖；点「⭐ 推荐词条」自动填热门词条")
        self.ra_state = self.riven_state          # 分析逻辑沿用 ra_state，指向同一个状态栏
        self.riven_state_lbl = tk.Label(f, textvariable=self.riven_state, bg=TH["bg"], fg=TH["muted"],
                                        font=("Microsoft YaHei UI", 9), anchor="w", justify="left")
        self.riven_state_lbl.pack(anchor="w", padx=10)
        try:
            f.bind("<Configure>", lambda e: self.riven_state_lbl.configure(wraplength=max(240, e.width - 24)), add="+")
        except Exception:
            pass
        # 词条（同一套：既当拍卖筛选，也当分析输入；第 4 行可放负面）
        box = ttk.Frame(f); box.pack(fill="x", padx=10, pady=(4, 2))
        names = []
        self.ra_zh_by_slug = {}
        self.riven_attr_map = {}
        try:
            for a in api.riven_attributes():
                zh_a = api.weapon_name(a)
                names.append((zh_a, a.get("slug")))
                if zh_a:
                    self.ra_zh_by_slug[a.get("slug")] = zh_a
                    self.riven_attr_map[zh_a] = a.get("slug")
        except Exception:
            pass
        self.ra_rows = []
        for i in range(4):
            row = ttk.Frame(box); row.pack(fill="x", pady=1)
            ttk.Label(row, text=f"词条{i+1}：", width=7, anchor="w").pack(side="left")
            # 第 0 项「（不选）」= 不启用这一行
            # 可编辑：直接打字（中文名 / 常见简称 / 英文 slug）也行，不必在 50 个下拉里翻；也照旧可下拉选
            cb = ttk.Combobox(row, state="normal", width=24,
                              values=["（不选）"] + [n for n, s in names], takefocus=1)
            cb.current(0)
            cb.pack(side="left")
            pos = tk.StringVar(value="+")
            ttk.Combobox(row, textvariable=pos, state="readonly", width=3,
                         values=["+", "-"], takefocus=0).pack(side="left", padx=4)
            ttk.Label(row, text="数值：").pack(side="left")
            val = ttk.Entry(row, width=8)
            val.pack(side="left")
            rinfo = {"cb": cb, "pos": pos, "val": val, "names": names}
            cb.bind("<<ComboboxSelected>>", lambda e, rr=rinfo: self._ra_row_changed(rr))
            ttk.Button(row, text="清空", width=4,
                       command=lambda rr=rinfo: self._ra_row_clear(rr)).pack(side="left", padx=(6, 0))
            self.ra_rows.append(rinfo)
        nrow = ttk.Frame(box); nrow.pack(fill="x", pady=(1, 0))
        ttk.Label(nrow, text="", width=7).pack(side="left")
        self.riven_no_neg = tk.BooleanVar(value=False)
        ttk.Checkbutton(nrow, text="只看无负面", variable=self.riven_no_neg).pack(side="left")
        tk.Label(nrow, text="（词条可直接打字：中文名 / 简称 暴伤·多重·攻速·触发·变焦… / 英文；「-」= 负面；数值只用于分析、可留空）",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left", padx=8)
        # 结果区：一个滚动区 —— 上=评分/参考价分析，下=拍卖列表
        outer = tk.Frame(f, bg=TH["card"], bd=1, relief="solid")
        outer.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        rv_canvas = tk.Canvas(outer, highlightthickness=0, bg=TH["card"])
        rv_sb = ttk.Scrollbar(outer, orient="vertical", command=rv_canvas.yview)
        self.riven_result_frame = tk.Frame(rv_canvas, bg=TH["card"])
        self.riven_result_frame.bind(
            "<Configure>",
            lambda e: rv_canvas.configure(scrollregion=rv_canvas.bbox("all")))
        rv_win = rv_canvas.create_window((0, 0), window=self.riven_result_frame, anchor="nw")
        rv_canvas.bind("<Configure>", lambda e, w=rv_win: rv_canvas.itemconfigure(w, width=e.width))
        rv_canvas.configure(yscrollcommand=rv_sb.set)
        rv_canvas.pack(side="left", fill="both", expand=True)
        rv_sb.pack(side="right", fill="y")
        self._riven_canvas = rv_canvas
        # 分析区（顶部）
        self.ra_result_frame = tk.Frame(self.riven_result_frame, bg=TH["card"])
        self.ra_result_frame.pack(fill="x")
        self._ra_hint_lbl = tk.Label(
            self.ra_result_frame,
            text="🔍 输入武器名 → 点「🔍 查价 / 分析」\n"
                 "· 不选词条 = 裸卡查价：该武器全部紫卡在售，按一口价从低到高（随便买一张自己洗 → 选这个）\n"
                 "· 选了词条（或点「⭐ 推荐词条」）= 评分 / 参考价 + 拍卖；没完全匹配会自动放宽（去负面 → 少词条 → 任意词条）并说明\n"
                 "· 「📢 求购话术」：复制收任意词条紫卡的话术，发游戏交易频道 / 群",
            bg=TH["card"], fg=TH["muted"], justify="left",
            font=("Microsoft YaHei UI", 9))
        self._ra_hint_lbl.grid(row=0, column=0, columnspan=3, sticky="w", padx=10, pady=10)

        def _hint_wrap(e):
            try:
                if getattr(self, "_ra_hint_lbl", None) is not None:
                    self._ra_hint_lbl.configure(wraplength=max(240, e.width - 24))
            except Exception:
                pass
        try:
            self.ra_result_frame.bind("<Configure>", _hint_wrap, add="+")
        except Exception:
            pass
        self.ra_cols = []
        for i in range(3):
            col = tk.Frame(self.ra_result_frame, bg=TH["card"])
            col.grid(row=1, column=i, sticky="nsew", padx=10, pady=6)
            self.ra_result_frame.columnconfigure(i, weight=1)
            self.ra_cols.append(col)
        # 拍卖列表区（下面；有结果时才显示）
        self.riven_list_area = tk.Frame(self.riven_result_frame, bg=TH["card"])
        self.riven_list_title = tk.Label(self.riven_list_area,
                                         text="🔨 拍卖列表（按价格从低到高，前 50 条，游戏中优先）",
                                         bg=TH["card"], fg=TH["fg"],
                                         font=("Microsoft YaHei UI", 10, "bold"))
        self.riven_list_title.pack(anchor="w", padx=10, pady=(8, 2))
        head = ttk.Frame(self.riven_list_area)
        head.pack(fill="x", padx=10, pady=(2, 2))
        self._riven_cols(head, ["价格", "卖家", "紫卡名", "词条", ""], bold=True)
        self.riven_inner = ttk.Frame(self.riven_list_area)
        self.riven_inner.pack(fill="x", padx=10, pady=(0, 8))
        return f

    def _riven_fill_rows(self, pos_slugs, neg_slug=None):
        """把 4 行词条填成指定 slug（正面在前，负面放最后；其余（不选））"""
        try:
            for r in self.ra_rows:
                self._ra_row_clear(r)

            def put(i, target, sign):
                if i >= len(self.ra_rows):
                    return
                r = self.ra_rows[i]
                names = r.get("names") or []
                for j, (z, sl) in enumerate(names):
                    if sl == target:
                        r["cb"].current(j + 1)
                        r["pos"].set(sign)
                        return

            i = 0
            for sl in (pos_slugs or [])[:3]:
                put(i, sl, "+")
                i += 1
            if neg_slug and i < 4:
                put(i, neg_slug, "-")
        except Exception:
            pass

    def _ra_resolve_attr(self, txt):
        """紫卡词条手动输入 → slug：支持中文名 / 英文 slug / 常见简称 / 模糊匹配；认不出返回 None（不乱猜）"""
        try:
            s = re.split(r"[（(]", str(txt or "").strip())[0].strip()
            if not s or s in ("（不选）", "(不选)", "不选", "无", "-", "—", "/"):
                return None
            rows = getattr(self, "ra_rows", None) or []
            names = (rows[0].get("names") or []) if rows else []
            if not names:
                return None

            def norm(x):
                return re.sub(r"[\s\-_/·，,。.]+", "", str(x or "")).lower()

            key = norm(s)
            # 1) 精确：中文名 / slug
            for z, sl in names:
                if s == z or s.lower() == str(sl or "").lower() or key == norm(z) or key == norm(sl):
                    return sl
            # 2) 常见简称 / 英文缩写
            alias = {
                "暴击伤害": "critical_damage", "暴伤": "critical_damage", "爆伤": "critical_damage",
                "暴击率": "critical_chance", "暴率": "critical_chance", "爆率": "critical_chance",
                "暴击": "critical_chance", "多重": "multishot", "多重射击": "multishot",
                "基伤": "base_damage_/_melee_damage", "基础伤害": "base_damage_/_melee_damage",
                "伤害": "base_damage_/_melee_damage", "攻速": "fire_rate_/_attack_speed",
                "射速": "fire_rate_/_attack_speed", "攻击速度": "fire_rate_/_attack_speed",
                "触发": "status_chance", "触发几率": "status_chance",
                "触发时间": "status_duration", "变焦": "zoom", "后坐力": "recoil", "武器后坐力": "recoil",
                "弹药": "ammo_maximum", "弹药最大值": "ammo_maximum",
                "换弹": "reload_speed", "换弹速度": "reload_speed", "装填": "reload_speed", "装填速度": "reload_speed",
                "弹匣": "magazine_capacity", "弹匣容量": "magazine_capacity",
                "穿透": "punch_through", "范围": "range", "攻击范围": "range",
                "切割": "slash_damage", "冲击": "impact_damage", "穿刺": "puncture_damage",
                "毒素": "toxin_damage", "毒": "toxin_damage", "火": "heat_damage", "火焰": "heat_damage",
                "冰": "cold_damage", "冰冻": "cold_damage", "电": "electric_damage", "电击": "electric_damage",
                "腐蚀": "corrosive", "病毒": "viral", "磁力": "magnetic", "辐射": "radiation",
                "爆炸": "blast", "毒气": "gas", "连击时间": "combo_duration", "连击持续时间": "combo_duration",
                "连击持续": "combo_duration", "处决": "finisher_damage", "弱点": "weak_point_damage",
                "投射物": "projectile_speed", "滑行暴击": "critical_chance_on_slide_attack",
                "cc": "critical_chance", "cd": "critical_damage", "ms": "multishot",
                "sc": "status_chance", "fr": "fire_rate_/_attack_speed", "pt": "punch_through",
            }
            sl = None
            for k, v in alias.items():
                if norm(k) == key:
                    sl = v
                    break
            if sl and any(x[1] == sl for x in names):
                return sl
            # 3) 模糊：包含匹配（取名字最短的那个，如「暴击」→ 暴击率）
            cands = []
            for idx, (z, sl2) in enumerate(names):
                zn = norm(z)
                sn = norm(sl2)
                if key and (key in zn or (len(zn) >= 2 and zn in key) or (len(key) >= 3 and key in sn)):
                    cands.append((len(zn), idx, sl2))
            if cands:
                cands.sort()
                return cands[0][2]
            return None
        except Exception:
            return None

    def _riven_rows_stats(self):
        """从 4 行词条收集：[(slug, positive, value)]。
        词条可手动输入（中文名 / 简称 / 英文 slug / 模糊）；认不出的行抛 ValueError 提示，不瞎猜"""
        stats, bad = [], []
        for i, r in enumerate(self.ra_rows):
            txt = str(r["cb"].get() or "").strip()
            if not txt or txt in ("（不选）", "(不选)", "不选", "无", "-", "—"):
                continue
            slug = None
            names = r.get("names") or []
            for z, sl in names:
                if txt == z:
                    slug = sl
                    break
            if not slug:
                slug = self._ra_resolve_attr(txt)
            if not slug:
                bad.append((i + 1, txt))
                continue
            positive = r["pos"].get() == "+"
            try:
                value = float(r["val"].get() or 0)
            except Exception:
                value = 0
            stats.append((slug, positive, value))
        if bad:
            raise ValueError("词条没认出来：" + "；".join(f"第 {i} 行「{t}」" for i, t in bad)
                             + "。请换个叫法（如 暴击率 / 暴伤 / 多重 / 攻速 / 触发 / 变焦），或从下拉里选。")
        return stats

    @staticmethod
    def _riven_relax_plan(pos, neg):
        """紫卡查价放宽顺序：完全匹配 → 去掉负面 → 依次少最后一个正词条 → 任意词条（最低价）。
        尽量保留用户 / 推荐选的前面词条（词条按重要度从前往后）。返回 [(pos, neg, 说明)]"""
        pos = list(pos or [])
        neg = list(neg) if neg else None
        seen, out = set(), []

        def add(p, n, desc):
            key = (tuple(p), tuple(n) if n else None)
            if key in seen:
                return
            seen.add(key)
            out.append((list(p), n, desc))

        if not pos and not neg:
            return [([], None, "任意词条（最低价）")]
        if neg:
            add(pos, neg, "完全匹配")
            add(pos, None, "去掉负面筛选")
        else:
            add(pos, None, "完全匹配")
        for k in range(len(pos) - 1, 0, -1):
            add(pos[:k], None, "去掉 " + "、".join(pos[k:]))
        add([], None, "任意词条（最低价）")
        return out

    def _riven_search_relaxed(self, slug, pos, neg):
        """按放宽顺序搜紫卡拍卖：返回 (used_pos, used_neg, aucs, note, relaxed)"""
        plans = self._riven_relax_plan(pos, neg)
        for i, (p, n, desc) in enumerate(plans):
            aucs = api.search_auctions("riven", slug, "price_asc",
                                       positive_stats=p or None, negative_stats=n)
            if aucs:
                note = "" if i == 0 else ("没有完全匹配 → 已放宽：" + desc)
                return p, (n[0] if n else None), aucs, note, (i > 0)
        return [], None, [], "", False

    def _show_riven_naked_summary(self, slug, zh_name, rtype, aucs):
        """裸卡查价（不筛词条）：在分析区显示该武器紫卡整体行情 + 购买 / 求购建议"""
        try:
            if getattr(self, "_ra_hint_lbl", None) is not None:
                self._ra_hint_lbl.destroy()
                self._ra_hint_lbl = None
        except Exception:
            pass
        for col in self.ra_cols:
            for w in col.winfo_children():
                w.destroy()

        def put(col, text, color=TH["fg"], bold=False, size=9, wrap=205):
            tk.Label(col, text=text, bg=TH["card"], fg=color, anchor="w",
                     justify="left", wraplength=wrap,
                     font=("Microsoft YaHei UI", size, "bold" if bold else "normal")).pack(anchor="w", pady=0)

        TYPE_ZH = {"rifle": "步枪", "shotgun": "霰弹枪", "pistol": "手枪", "melee": "近战", "archgun": "空战"}
        direct = [a for a in aucs if a.get("is_direct_sell") and a.get("buyout_price")]
        prices = sorted(float(a["buyout_price"]) for a in direct)
        online = [a for a in direct if self._status_rank(a) <= 1]
        online_prices = sorted(float(a["buyout_price"]) for a in online)
        c0, c1, c2 = self.ra_cols
        put(c0, "基本信息", TH["muted2"], True)
        put(c0, f"武器：{zh_name}", bold=True, size=10)
        put(c0, f"类型：{TYPE_ZH.get(rtype, rtype)}")
        put(c0, "模式：裸卡查价（不筛词条）", TH["accent_soft"], True)
        put(c0, "不选任何词条直接查价 → 看该武器全部紫卡在售，按价格从低到高；词条不满意可以买回来自己洗",
            TH["muted2"], size=8)
        capped = len(aucs) >= 100
        put(c1, "在售行情（不筛词条）", TH["muted2"], True)
        put(c1, f"在售 {'100+' if capped else len(aucs)} 条（一口价 {len(direct)} 条{'，仅前100条' if capped else ''}）", bold=True, size=10)
        low_price = None
        if prices:
            low_price = prices[0]
            put(c1, f"最低一口价：{prices[0]:g}p", TH["ok"], True, 13)
            put(c1, f"在线/游戏中最低：{online_prices[0]:g}p" if online_prices
                else "在线/游戏中最低：暂无（都是离线卖家）", TH["fg2"])
            put(c1, f"{'前100条中位价' if capped else '中位价'}：{prices[len(prices) // 2]:g}p · 最高：{prices[-1]:g}p", TH["fg2"], size=8)
            low = [a for a in direct if float(a.get("buyout_price") or 0) == prices[0]]
            if low:
                a0 = low[0]
                ow = a0.get("owner") or {}
                it0 = a0.get("item") or {}
                put(c1, f"最低价卖家：{ow.get('ingame_name', '?')}（{self._st_zh(ow.get('status'))}）· {it0.get('name', '?')} 洗{it0.get('re_rolls', '?')}",
                    TH["muted2"], size=8)
        else:
            put(c1, "暂无一口价在售", TH["muted"])
        put(c2, "怎么最便宜拿到一张", TH["muted2"], True)
        put(c2, "① 直接买最低价：下面列表第 1 条就是最低一口价（列表按价格从低到高，卖家后面带状态）→ 点「联系卖家」复制密语",
            size=9)
        put(c2, "② 想再压价 / 没合适的：点上方「📢 求购话术」→ 发游戏交易频道或群里收「任意词条、自己洗」", size=9)
        if low_price:
            put(c2, f"求购参考价：≈ {max(1, int(low_price * 0.8))}p（最低一口价 {low_price:g}p 的 8 折，急收可加价）",
                TH["fg2"], size=8)
        put(c2, "⚠ warframe.market 紫卡只有卖家挂单（合约），官方没有紫卡求购单 → 求购只能游戏内频道 / 群里喊",
            TH["muted"], size=8)
        self._ra_last_state = "裸卡查价（不筛词条）"

    def _copy_riven_wtb(self):
        """复制紫卡求购话术（WM 紫卡只有卖家挂单，没有求购单；求购发游戏交易频道 / 群）"""
        name = self.riven_entry.get().strip()
        if not name:
            messagebox.showinfo("求购话术", "先在「武器名」里填想收的紫卡武器（如 沙皇 / 布拉玛），再点「📢 求购话术」。",
                                parent=self.root)
            return
        zh = name
        try:
            weapons = api.riven_weapons()
            slug = self._resolve_weapon_slug(name, weapons)
            for w in weapons:
                if w.get("slug") == slug:
                    zh = api.weapon_name(w, "zh-hans") or api.weapon_name(w) or name
                    break
        except Exception:
            pass
        msg = f"【收】{zh} 紫卡 1 张，词条不限（我自己洗），出的带价私聊，谢谢！"
        try:
            self._copy(msg)
            self.status.set("已复制求购话术：" + msg)
        except Exception:
            pass

    def do_riven_query(self):
        """🔍 查价 / 分析：
        · 不选词条（只填武器）→ 裸卡查价：该武器全部紫卡在售，按一口价从低到高（买张随便词条的最低价）
        · 选了词条 → 评分/参考价 + 拍卖；没有完全匹配就退而求其次（去负面 → 少一个词条 → … → 任意词条）"""
        name = self.riven_entry.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入武器名"); return
        try:
            stats = self._riven_rows_stats()
        except ValueError as e:
            self.riven_state.set(str(e))
            messagebox.showwarning("词条没认出来", str(e), parent=self.root)
            return
        naked = not stats
        pos, negs = [], []
        for slug, positive, _v in stats:
            if positive:
                if slug not in pos:
                    pos.append(slug)
            else:
                if slug not in negs:
                    negs.append(slug)
        neg = negs[:1] if negs else (["none"] if getattr(self, "riven_no_neg", None) is not None
                                    and self.riven_no_neg.get() else None)
        self._riven_rec_note = ""
        self._ra_last_state = ""
        self.riven_state.set("正在查该武器紫卡最低价（不筛词条）…" if naked
                             else "查询中...（没有完全匹配会自动退而求其次）")

        def work():
            weapons = api.riven_weapons()
            slug = self._resolve_weapon_slug(name, weapons)
            if not slug:
                self.root.after(0, lambda: self.riven_state.set("没找到这个紫卡武器，换个写法试试"))
                return
            rtype = "rifle"
            zh_name = name
            for w in weapons:
                if w.get("slug") == slug:
                    rtype = w.get("rivenType") or "rifle"
                    zh_name = api.weapon_name(w, "zh-hans") or api.weapon_name(w) or name
                    break
            import riven_analysis
            if naked:
                try:
                    aucs = api.search_auctions("riven", slug, "price_asc")
                except api.RateLimitError as e:
                    self.root.after(0, lambda m=str(e): self.riven_state.set(m)); return
                except Exception as e:
                    self.root.after(0, lambda m=f"搜索失败：{str(e)[:50]}": self.riven_state.set(m)); return

                def show_naked():
                    self._riven_rec_note = ""
                    self._show_riven_naked_summary(slug, zh_name, rtype, aucs)
                    self._show_riven(aucs, slug, price_order=True)
                    if aucs:
                        direct = [a for a in aucs if a.get("is_direct_sell") and a.get("buyout_price")]
                        if direct:
                            best = min(direct, key=lambda a: (float(a.get("buyout_price") or 0), self._status_rank(a)))
                            seller = (best.get("owner") or {}).get("ingame_name", "?")
                            stt = (best.get("owner") or {}).get("status") or "offline"
                            self.riven_state.set(
                                f"{zh_name} · 裸卡查价（不筛词条）｜ 在售 {len(aucs)}{'+' if len(aucs) >= 100 else ''} 条 · 最低一口价 {best.get('buyout_price')}p"
                                f"（{seller}·{self._st_zh(stt)}）｜ 前 50 条按价格从低到高")
                        else:
                            self.riven_state.set(f"{zh_name} · 裸卡查价（不筛词条）｜ 在售 {len(aucs)} 条（暂无一口价，见下方竞价）")
                    else:
                        self.riven_state.set(f"{zh_name}：没有在售紫卡 —— 点「📢 求购话术」复制去交易频道/群里收")
                    try:
                        self._riven_canvas.yview_moveto(0)
                    except Exception:
                        pass
                self.root.after(0, show_naked)
                return
            # ---- 选了词条：按放宽顺序找在售 ----
            try:
                used_pos, used_neg, aucs, note, relaxed = self._riven_search_relaxed(slug, pos, neg)
            except api.RateLimitError as e:
                self.root.after(0, lambda m=str(e): self.riven_state.set(m)); return
            except Exception as e:
                self.root.after(0, lambda m=f"搜索失败：{str(e)[:50]}": self.riven_state.set(m)); return
            used_stats = [(s, True, 0.0) for s in (used_pos or [])]
            if used_neg and used_neg != "none" and used_neg not in [x[0] for x in used_stats]:
                used_stats.append((used_neg, False, 0.0))
            res = riven_analysis.analyze(rtype, used_stats) if used_stats else None
            pref = None
            if res is not None:
                try:
                    pref = api.riven_price_ref(
                        slug, used_pos or None,
                        [used_neg] if used_neg and used_neg != "none" else None)
                    if pref:
                        base = pref.get("buyout_med") or pref.get("buyout_min")
                        if base:
                            factor = 1.0 if pref.get("basis") == "exact" else 0.85
                            if used_neg and used_neg != "none":
                                bad = [n for n in [used_neg] if n not in riven_analysis.DUMP]
                                if bad:
                                    factor *= 0.7
                            pref["recommend"] = max(1, int(round(base * factor)))
                except api.RateLimitError:
                    pref = None
                except Exception:
                    pref = None
            self._riven_rec_note = note

            def show():
                try:
                    if res is not None:
                        self._show_riven_analysis(slug, rtype, res, pref)
                    else:
                        self._show_riven_naked_summary(slug, zh_name, rtype, aucs)
                except Exception:
                    pass
                try:
                    self._show_riven(aucs, slug, price_order=(res is None))
                except Exception:
                    pass
                if not aucs:
                    self.riven_state.set((note + " ｜ " if note else "") + "没有搜到拍卖（该武器暂无在售紫卡）")
                try:
                    self._combine_riven_state()
                    self._riven_canvas.yview_moveto(0)
                except Exception:
                    pass
            self.root.after(0, show)
        threading.Thread(target=work, daemon=True).start()

    def _combine_riven_state(self):
        """状态栏合并：分析结论（市场评级…）｜ 拍卖列表/推荐说明"""
        try:
            st = self.riven_state.get()
            ana = getattr(self, "_ra_last_state", "")
            if ana and st and not st.startswith(ana):
                self.riven_state.set(ana + " ｜ " + st)
        except Exception:
            pass

    def do_riven_recommend(self):
        """⭐ 推荐词条：按武器类型自动填 3 个热门正面词条（负面不限）→ 直接查价 + 分析。
        没有完全匹配就退而求其次：少一个词条 → … → 任意词条（该武器最低价），并说明放宽了什么。"""
        name = self.riven_entry.get().strip()
        if not name:
            messagebox.showinfo("推荐词条",
                                "先在「武器」里填想买的紫卡武器（如 Rubico / 布拉玛 / 托里德），再点「⭐ 推荐词条」。",
                                parent=self.root)
            try:
                self.riven_entry.focus_set()
            except Exception:
                pass
            return
        self.riven_state.set("正在按推荐词条查询…")
        self._riven_rec_note = ""
        self._ra_last_state = ""

        def work():
            weapons = api.riven_weapons()
            slug = self._resolve_weapon_slug(name, weapons)
            if not slug:
                self.root.after(0, lambda: self.riven_state.set("没找到这个紫卡武器，换个写法试试"))
                return
            rtype = "rifle"
            zh_name = name
            for w in weapons:
                if w.get("slug") == slug:
                    rtype = w.get("rivenType") or "rifle"
                    zh_name = api.weapon_name(w, "zh-hans") or api.weapon_name(w) or name
                    break
            import riven_analysis
            rec = riven_analysis.recommend(rtype)
            zh_by = getattr(self, "ra_zh_by_slug", {})
            full_pos = rec["pos"][:3]
            try:
                used_pos, used_neg, aucs, note, relaxed = self._riven_search_relaxed(slug, full_pos, None)
            except api.RateLimitError as e:
                self.root.after(0, lambda m=str(e): self.riven_state.set(m)); return
            except Exception as e:
                self.root.after(0, lambda m=f"搜索失败：{str(e)[:50]}": self.riven_state.set(m)); return
            show_pos = used_pos or []
            labels = [zh_by.get(s, s) for s in show_pos]
            full_labels = [zh_by.get(s, s) for s in full_pos]
            if not aucs:
                note_txt = "⭐ 推荐词条：该武器暂无在售紫卡（可点「📢 求购话术」去收）"
            elif not relaxed:
                note_txt = "⭐ 推荐词条：" + " + ".join(labels) + "（负面不限）"
            else:
                note_txt = ("⭐ 推荐词条没有完全匹配（" + " + ".join(full_labels) + "）→ 已放宽到："
                            + (" + ".join(labels) if labels else "任意词条（最低价）") + "（负面不限）")
            self._riven_rec_note = note_txt
            res, pref = None, None
            if show_pos:
                res = riven_analysis.analyze(rtype, [(s, True, 0.0) for s in show_pos])
                try:
                    pref = api.riven_price_ref(slug, show_pos, None)
                    if pref:
                        base = pref.get("buyout_med") or pref.get("buyout_min")
                        if base:
                            pref["recommend"] = max(1, int(round(base * (1.0 if pref.get("basis") == "exact" else 0.85))))
                except api.RateLimitError:
                    pref = None
                except Exception:
                    pref = None
            price_order = not show_pos

            def done():
                self._riven_fill_rows(show_pos)
                try:
                    if res is not None:
                        self._show_riven_analysis(slug, rtype, res, pref)
                    else:
                        self._show_riven_naked_summary(slug, zh_name, rtype, aucs)
                except Exception:
                    pass
                try:
                    self._show_riven(aucs, slug, price_order=price_order)
                except Exception:
                    pass
                if not aucs:
                    self.riven_state.set(note_txt)
                try:
                    self._combine_riven_state()
                    self._riven_canvas.yview_moveto(0)
                except Exception:
                    pass
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _riven_cols(self, row, texts, bold=False, wrap_last=False):
        font = ("Microsoft YaHei UI", 9, "bold") if bold else ("Microsoft YaHei UI", 9)
        mins = [92, 150, 130, 0, 84]
        weights = [0, 0, 0, 1, 0]
        for i, t in enumerate(texts):
            wrap_this = bool(wrap_last and (not bold) and i == 3)
            kw = {"wraplength": 280, "justify": "left"} if wrap_this else {}
            lbl = tk.Label(row, text=t, bg=TH["bg"],
                           fg=TH["muted2"] if bold else TH["fg"], font=font, anchor="w", **kw)
            lbl.grid(row=0, column=i, sticky=("nw" if wrap_this else "w"), padx=(0, 6))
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

    @staticmethod
    def _st_zh(st):
        """订单/拍卖状态 → 中文"""
        return {"ingame": "游戏中", "online": "在线", "offline": "离线",
                "invisible": "不可见"}.get(str(st or "").lower(), str(st or "离线"))

    def _show_riven(self, aucs, slug, price_order=False):
        for w in self.riven_inner.winfo_children():
            w.destroy()
        note = getattr(self, "_riven_rec_note", "")
        self._riven_rec_note = ""
        try:
            self.riven_list_area.pack_forget()
        except Exception:
            pass
        try:
            self.riven_list_title.config(
                text=("🔨 拍卖列表（按一口价从低到高，前 50 条）" if price_order
                      else "🔨 拍卖列表（按价格从低到高，前 50 条，游戏中优先）"))
        except Exception:
            pass
        if not aucs:
            self.riven_state.set((note + " ｜ " if note else "") + "没有搜到拍卖")
            return
        if not price_order:
            # 先游戏中、再在线、最后离线（同状态内保持价格顺序）
            aucs = sorted(aucs, key=self._status_rank)
        ingame = sum(1 for a in aucs if self._status_rank(a) == 0)
        online = sum(1 for a in aucs if self._status_rank(a) == 1)
        offline = len(aucs) - ingame - online
        self.riven_state.set(
            (note + " ｜ " if note else "")
            + f"{slug}：共 {len(aucs)} 条（🎮{ingame} 🟢{online} ⚫{offline}），展示前 50 条")
        try:
            self.riven_list_area.pack(fill="x")
        except Exception:
            pass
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
            if (not price_order) and rank != last_rank:
                last_rank = rank
                st = (owner.get("status") or "offline").lower()
                tk.Label(self.riven_inner, text=self._status_label(st), bg=TH["bg"],
                         fg={"ingame": TH["ok"], "online": TH["accent_soft"]}.get(st, TH["muted"]),
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(5, 1))
            if a.get("is_direct_sell") and a.get("buyout_price"):
                price = f"{a['buyout_price']}p 一口价"
            else:
                price = f"{a.get('top_bid') or a.get('starting_price') or '-'}p 竞价"
            attrs = "，".join(
                f"{amap.get(x.get('url_name'), x.get('url_name'))}{'+' if x.get('positive') else '-'}{x.get('value')}"
                for x in (it.get("attributes") or []))
            row = ttk.Frame(self.riven_inner)
            row.pack(fill="x", pady=1)
            self._riven_cols(row, [
                price,
                f"{owner.get('ingame_name','?')}（{self._st_zh(owner.get('status'))}）",
                f"{it.get('name','?')} 洗{it.get('re_rolls','?')}",
                attrs,
            ], wrap_last=True)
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
                        activestyle="none", exportselection=False,
                        selectbackground=TH["accent_deep"], selectforeground=TH["sel_fg"])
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
        lb.bind("<ButtonRelease-1>", pick)
        lb.bind("<Return>", pick)
        lb.bind("<Escape>", lambda e: (frame.pack_forget(), entry.focus_set()))
        # 注册，供回车处理使用
        reg = getattr(self, "_weapon_suggest_reg", None)
        if reg is None:
            reg = {}
            self._weapon_suggest_reg = reg
        reg[str(entry)] = {"lb": lb, "frame": frame, "st": st, "pick": pick}
        return st

    def _weapon_enter(self, entry, fallback):
        """武器输入框回车：联想可见时选高亮项并执行 fallback，否则直接 fallback"""
        reg = getattr(self, "_weapon_suggest_reg", {}) or {}
        info = reg.get(str(entry))
        if info and info["st"]["cands"] and info["frame"].winfo_ismapped():
            lb, pick = info["lb"], info["pick"]
            sel = lb.curselection()
            idx = sel[0] if sel else 0
            lb.selection_clear(0, "end")
            lb.selection_set(idx)
            pick()
            fallback()
            return "break"
        fallback()

    # ---------- 玄骸搜索 ----------
    def build_lich_tab(self, parent):
        f = ttk.Frame(parent)
        top = ttk.Frame(f); top.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Label(top, text="类型：").pack(side="left")
        self.lich_kind = tk.StringVar(value="玄骸（赤毒）")
        self.lich_kind_cb = ttk.Combobox(top, textvariable=self.lich_kind, state="readonly", width=14,
                                         values=["玄骸（赤毒）", "姐妹（信条）"],
                                         takefocus=0)
        self.lich_kind_cb.pack(side="left")
        self.lich_kind_cb.bind("<<ComboboxSelected>>", lambda e: self._on_lich_kind_change())
        ttk.Label(top, text="  武器名：").pack(side="left")
        self.lich_entry = ttk.Entry(top, width=16)
        self.lich_entry.pack(side="left")
        self.lich_entry.bind("<Return>", lambda e: self._weapon_enter(self.lich_entry, self.do_lich_search))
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
        self.ephem_btn = tk.Button(bar, text="☐ 只看有幻纹", bd=0, bg=TH["bg"], fg=TH["fg2"],
                                   font=("Microsoft YaHei UI", 9), activebackground=TH["border2"],
                                   cursor="hand2", command=self._toggle_ephem)
        self.ephem_btn.pack(side="left", padx=10)
        self.lich_state = tk.StringVar(value="输入武器名后搜索（打一半也行，如 布拉玛 / bramma）；"
                                            "信条/终幕武器的轮换兑换 → 已移到「商人」页（最上面两张卡）")
        self.lich_state_lbl = tk.Label(f, textvariable=self.lich_state, bg=TH["bg"], fg=TH["muted"],
                                       font=("Microsoft YaHei UI", 9), anchor="w", justify="left")
        self.lich_state_lbl.pack(anchor="w", padx=10)
        try:
            f.bind("<Configure>", lambda e: self.lich_state_lbl.configure(wraplength=max(240, e.width - 24)), add="+")
        except Exception:
            pass
        # 表头（拍卖 / 轮换 两种模式切换）
        self.lich_head_frame = ttk.Frame(f)
        self.lich_head_frame.pack(fill="x", padx=10, pady=(4, 0))
        self._lich_head("auction")
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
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
            fg=TH["accent_soft"] if v else TH["fg2"])

    def _lich_cols(self, row, texts, bold=False, mins=None, weights=None):
        font = ("Microsoft YaHei UI", 9, "bold") if bold else ("Microsoft YaHei UI", 9)
        mins = mins or [95, 170, 100, 70, 84]
        weights = weights or [0, 1, 1, 0, 0]
        for i, t in enumerate(texts):
            lbl = tk.Label(row, text=t, bg=TH["bg"],
                           fg=TH["muted2"] if bold else TH["fg"], font=font, anchor="w")
            lbl.grid(row=0, column=i, sticky="w")
            row.columnconfigure(i, minsize=mins[i], weight=weights[i])
        return row

    def _lich_head(self, mode="auction"):
        """表头：auction=拍卖（价格/卖家/元素/幻纹），rotation=轮换（武器/元素/加成/备注）"""
        for w in self.lich_head_frame.winfo_children():
            w.destroy()
        if mode == "rotation":
            self._lich_cols(self.lich_head_frame, ["武器", "元素", "加成", "备注"], bold=True,
                            mins=[230, 80, 80, 180], weights=[1, 0, 0, 0])
        else:
            self._lich_cols(self.lich_head_frame, ["价格", "卖家", "元素/伤害", "幻纹", ""], bold=True)

    def _on_lich_kind_change(self):
        self._lich_head("auction")
        for w in self.lich_inner.winfo_children():
            w.destroy()
        self.lich_state.set("输入武器名后搜索（打一半也行，如 布拉玛 / bramma）；"
                            "信条/终幕武器的轮换兑换 → 已移到「商人」页（最上面两张卡）")

    def do_lich_search(self):
        name = self.lich_entry.get().strip()
        kt = self.lich_kind.get()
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
                # 可能是信条（Ergo Glast）/ 终幕（埃莉诺）轮换武器 → 自动切到轮换视图
                rw = None
                try:
                    import rotation
                    data = rotation.peek()
                    if data:
                        qn = re.sub(r"[\s·\-_]", "", name).lower()
                        for which in ("tenet", "coda"):
                            for w in rotation.weapons_sorted(which, data):
                                z = re.sub(r"[\s·\-_]", "", w.get("zh") or "").lower()
                                en = re.sub(r"[\s·\-_]", "", w.get("en") or "").lower()
                                if qn and (qn in z or z in qn or qn in en or en in qn):
                                    rw = which
                                    break
                            if rw:
                                break
                except Exception:
                    rw = None
                if rw:
                    who = "信条·Ergo Glast" if rw == "tenet" else "终幕·埃莉诺"
                    _msg = (f"「{name}」是{who} 轮换武器 → 已移到「商人」页：看当前武器 / 元素 / 加成 / 兑换；"
                            "这里只查玄骸 / 姐妹的玩家拍卖")
                    self.root.after(0, lambda m=_msg: self.lich_state.set(m))
                    return
                self.root.after(0, lambda: self.lich_state.set("没找到这个武器，换个写法试试"))
                return
            smap = {"价格低→高": "price_asc", "价格高→低": "price_desc",
                    "元素%高→低": "damage_desc", "元素%低→高": "damage_asc"}
            sb = smap.get(self.lich_sort.get(), "price_asc")
            emap = {"火焰": "heat", "毒素": "toxin", "冰冻": "cold", "电击": "electricity",
                    "辐射": "radiation", "冲击": "impact", "磁力": "magnetic",
                    "爆炸": "blast", "腐蚀": "corrosive", "病毒": "viral", "毒气": "gas"}
            elem = emap.get(self.lich_elem.get())
            try:
                aucs = api.search_auctions(use_kind, slug, sb, self.lich_ephem.get(), elem)
            except api.RateLimitError as e:
                self.root.after(0, lambda m=str(e): self.lich_state.set(m))
                return
            except Exception as e:
                self.root.after(0, lambda m=f"搜索失败：{str(e)[:50]}": self.lich_state.set(m))
                return
            self.root.after(0, lambda: self._show_lich(aucs, slug))
        threading.Thread(target=work, daemon=True).start()

    def _show_lich(self, aucs, slug):
        for w in self.lich_inner.winfo_children():
            w.destroy()
        self._lich_head("auction")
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
                tk.Label(self.lich_inner, text=self._status_label(st), bg=TH["bg"],
                         fg={"ingame": TH["ok"], "online": TH["accent_soft"]}.get(st, TH["muted"]),
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(5, 1))
            if a.get("is_direct_sell") and a.get("buyout_price"):
                price = f"{a['buyout_price']}p 一口价"
            else:
                price = f"{a.get('top_bid') or a.get('starting_price') or '-'}p 竞价"
            row = ttk.Frame(self.lich_inner)
            row.pack(fill="x", pady=1)
            self._lich_cols(row, [
                price,
                f"{owner.get('ingame_name','?')}（{self._st_zh(owner.get('status'))}）",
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
        tk.Label(bar, textvariable=self.world_state, bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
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
        ("entrati_lab", "解剖圣所"),
        ("hex", "霍瓦尼亚"),
        ("zariman", "扎里曼"),
        ("tau", "熔城"),
    ]

    # 赏金奖励稀有度颜色（普通 / 非普通 / 稀有 / 传说）
    BOUNTY_RAR_COLOR = {"Common": TH["muted2"], "Uncommon": TH["accent_soft"],
                        "Rare": TH["accent_dim"], "Legendary": TH["danger"]}

    def build_bounty_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f)
        bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新赏金", command=self.do_bounty_refresh,
                   style="Accent.TButton").pack(side="left")
        self.bounty_state = tk.StringVar(value="各世界赏金 · 任务类型 + 分阶段奖励（官方数据）")
        tk.Label(bar, textvariable=self.bounty_state, bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        # 世界切换按钮
        wbar = ttk.Frame(f)
        wbar.pack(fill="x", padx=10, pady=(4, 4))
        self.bounty_world_btns = {}
        self.bounty_cur = tk.StringVar(value="cetus")
        for key, label in self.BOUNTY_WORLDS:
            b = tk.Button(wbar, text=label, bd=0, padx=12, pady=5,
                          bg=TH["bg"], fg=TH["muted"], cursor="hand2",
                          font=("Microsoft YaHei UI", 10),
                          activebackground=TH["hover"], activeforeground=TH["accent_hi"],
                          highlightthickness=0, relief="flat",
                          command=lambda k=key: self._select_bounty_world(k))
            b.pack(side="left", padx=(0, 4))
            self.bounty_world_btns[key] = b
        # 内容区
        frame = ttk.Frame(f)
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
        sb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.bounty_inner = ttk.Frame(canvas)
        self.bounty_inner.bind("<Configure>",
                               lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_b = canvas.create_window((0, 0), window=self.bounty_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e, w=win_b: canvas.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.bounty_canvas = canvas
        self._bounty_all_open = set()        # 已展开「所有轮次奖励」的赏金卡片 (world_key, job_index)
        self._bounty_data = None
        self._select_bounty_world("cetus")
        self.root.after(700, self.do_bounty_refresh)
        return f

    def _select_bounty_world(self, key):
        self._bounty_all_open = set()
        self.bounty_cur.set(key)
        for k, b in self.bounty_world_btns.items():
            if k == key:
                b.configure(bg=TH["bg"], fg=TH["accent_mid"], activebackground=TH["hover"],
                            activeforeground=TH["accent_hi"], font=("Microsoft YaHei UI", 10, "bold"))
            else:
                b.configure(bg=TH["bg"], fg=TH["muted"], activebackground=TH["hover"],
                            activeforeground=TH["accent_hi"], font=("Microsoft YaHei UI", 10))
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
        self._bounty_all_open = set()
        self._bounty_data = d
        if d.get("error"):
            self.bounty_state.set("加载失败")
            for w in self.bounty_inner.winfo_children():
                w.destroy()
            tk.Label(self.bounty_inner, text="加载失败：" + d["error"], bg=TH["bg"],
                     fg=TH["danger"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        import time as _t
        self.bounty_state.set("已更新 " + _t.strftime("%H:%M:%S") + "（点上面按钮切换世界 · 轮换倒计时实时）")
        self._render_bounty_world()

    def _toggle_bounty_all(self, ji):
        """切换某一赏金卡片：只看当前轮次奖励 ↔ 查看该赏金所有轮次奖励（按 A/B/C 分区）"""
        key = (self.bounty_cur.get(), ji)
        s = getattr(self, "_bounty_all_open", None)
        if s is None:
            s = set()
            self._bounty_all_open = s
        if key in s:
            s.discard(key)
        else:
            s.add(key)
        frac = 0.0
        try:
            frac = float(self.bounty_canvas.yview()[0])
        except Exception:
            pass
        self._render_bounty_world()
        try:
            self.root.after(80, lambda: self.bounty_canvas.yview_moveto(frac))
        except Exception:
            pass

    def _render_bounty_world(self):
        for w in self.bounty_inner.winfo_children():
            w.destroy()
        d = self._bounty_data or {}
        worlds = d.get("worlds") or []
        key = self.bounty_cur.get()
        world = next((w for w in worlds if w.get("key") == key), None)
        if not world:
            tk.Label(self.bounty_inner, text="暂无数据", bg=TH["bg"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        # 标题行
        head = tk.Frame(self.bounty_inner, bg=TH["bg"])
        head.pack(fill="x", padx=2, pady=(2, 6))
        tk.Label(head, text=world.get("name") or key, bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        tk.Label(head, text=f"  轮换剩余 {world.get('left', '-')}", bg=TH["bg"],
                 fg=TH["danger"], font=("Microsoft YaHei UI", 9)).pack(side="left")
        if not world.get("has_data"):
            tk.Label(self.bounty_inner,
                     text="该世界赏金数据暂未收录（等官方掉落表更新后自动显示）",
                     bg=TH["bg"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=4, pady=8)
            return
        tts_w = world.get("task_types") or []
        # 熔城：三区赏金板（官方 API 无任务轮换，展示固定信息）
        hubs = world.get("hubs") or []
        if hubs:
            ti = world.get("tier_info") or {}
            # 档位表卡片
            tiercard = tk.Frame(self.bounty_inner, bg=TH["card"], highlightthickness=1,
                                highlightbackground=TH["border2"])
            tiercard.pack(fill="x", pady=4, padx=2)
            tk.Label(tiercard, text="赏金档位（普通 / 钢铁之路）", bg=TH["card"],
                     fg=TH["fg"], font=("Microsoft YaHei UI", 10, "bold")).pack(
                anchor="w", padx=10, pady=(7, 4))
            tgrid = tk.Frame(tiercard, bg=TH["card"])
            tgrid.pack(fill="x", padx=10, pady=(0, 8))
            for c in range(4):
                tgrid.columnconfigure(c, weight=1)
            for c, h in enumerate(["档位", "普通等级", "普通声望", "钢铁等级", "钢铁声望"]):
                tk.Label(tgrid, text=h, bg=TH["subtle"], fg=TH["muted2"],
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
                    tk.Label(tgrid, text=v, bg=TH["card"], fg=TH["fg2"],
                             font=("Microsoft YaHei UI", 8)).grid(
                        row=i + 1, column=c, sticky="nsew", padx=1, pady=1)
            # 三个区域卡片
            for hub in hubs:
                card = tk.Frame(self.bounty_inner, bg=TH["card"], highlightthickness=1,
                                highlightbackground=TH["border2"])
                card.pack(fill="x", pady=4, padx=2)
                hd = tk.Frame(card, bg=TH["card"])
                hd.pack(fill="x", padx=10, pady=(7, 3))
                tk.Label(hd, text=hub.get("name") or "?", bg=TH["card"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
                tk.Label(hd, text=f"  赏金发布：{hub.get('giver') or '?'}", bg=TH["card"],
                         fg=TH["muted2"], font=("Microsoft YaHei UI", 8)).pack(side="left")
                tk.Label(hd, text=f"奖励：{hub.get('reward') or '?'}  ", bg=TH["card"],
                         fg=TH["danger"], font=("Microsoft YaHei UI", 9, "bold")).pack(side="right")
                mrow = tk.Frame(card, bg=TH["card"])
                mrow.pack(fill="x", padx=10, pady=(0, 8))
                tk.Label(mrow, text="任务类型：", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
                ms = hub.get("missions") or []
                for i, m in enumerate(ms):
                    tk.Label(mrow, text=f" {m} ", bg=TH["elev"], fg=TH["accent_soft"],
                             font=("Microsoft YaHei UI", 9, "bold"), padx=3, pady=2).pack(side="left", padx=(0, 4))
            note = world.get("note") or ""
            if note:
                tk.Label(self.bounty_inner, text="※ " + note, bg=TH["bg"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8), wraplength=700,
                         justify="left").pack(anchor="w", padx=6, pady=(2, 0))
            return
        jobs = world.get("jobs") or []
        if not jobs:
            tk.Label(self.bounty_inner, text="当前没有赏金任务", bg=TH["bg"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        # 图例：稀有度颜色 + 掉率/期望说明
        legend = tk.Frame(self.bounty_inner, bg=TH["bg"])
        legend.pack(fill="x", padx=4, pady=(0, 3))
        tk.Label(legend, text="奖励颜色 = 稀有度：", bg=TH["bg"], fg=TH["muted2"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        for rk in ("Common", "Uncommon", "Rare", "Legendary"):
            tk.Label(legend, text="● " + bounty.RARITY_ZH.get(rk, rk), bg=TH["bg"],
                     fg=self.BOUNTY_RAR_COLOR.get(rk, TH["muted2"]),
                     font=("Microsoft YaHei UI", 8, "bold")).pack(side="left", padx=(0, 6))
        tk.Label(legend, text="  ｜ % = 该阶段内掉率（每阶段合计 100%）· 期望次数 ≈ 100 ÷ 概率（如 7.52% ≈ 13.3 次出一件）",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left")
        ROT_COLOR = {"A": TH["danger"], "B": TH["accent_soft"], "C": TH["ok"]}
        open_set = getattr(self, "_bounty_all_open", set())

        def _render_rewards(parent, rewards):
            """把一组奖励按阶段分组画出来（阶段条 + 3 列网格）"""
            groups = {}
            for it in rewards:
                groups.setdefault(it.get("s") or "", []).append(it)
            order = sorted(groups.keys(), key=lambda s: (bounty.stage_rank(s), s))
            for st in order:
                arr = groups[st]
                try:
                    total = sum(float(x.get("p") or 0) for x in arr)
                except Exception:
                    total = 0
                sbar = tk.Frame(parent, bg=TH["subtle"])
                sbar.pack(fill="x", padx=10, pady=(4, 0))
                tk.Label(sbar, text=f" {bounty.stage_zh(st)} ", bg=TH["subtle"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 9, "bold")).pack(side="left", pady=2)
                tk.Label(sbar, text=f"{len(arr)} 项 · 掉率合计 {total:.0f}% · 单项期望 ≈ 100 ÷ 概率 次",
                         bg=TH["subtle"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(8, 0))
                grid = tk.Frame(parent, bg=TH["card"])
                grid.pack(fill="x", padx=8, pady=(2, 4))
                for c in range(3):
                    grid.columnconfigure(c, weight=1, uniform="bounty")
                for k2, it in enumerate(arr):
                    nm = it.get("n") or "?"
                    p2 = it.get("p")
                    rcol = self.BOUNTY_RAR_COLOR.get(it.get("r") or "", TH["muted2"])
                    cell = tk.Frame(grid, bg=TH["card2"])
                    cell.grid(row=k2 // 3, column=k2 % 3, sticky="ew", padx=2, pady=2)
                    tk.Label(cell, text="●", bg=TH["card2"], fg=rcol,
                             font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(6, 2), pady=3)
                    tk.Label(cell, text=nm, bg=TH["card2"], fg=TH["fg"], anchor="w",
                             font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(0, 2), pady=3)
                    if p2 is not None:
                        try:
                            ptxt = f"{float(p2):g}%"
                        except Exception:
                            ptxt = f"{p2}%"
                        tk.Label(cell, text=ptxt, bg=TH["card2"], fg=rcol,
                                 font=("Microsoft YaHei UI", 8, "bold")).pack(side="right", padx=(2, 6))

        for ji, job in enumerate(jobs):
            # 每个赏金（任务）一个卡片：任务类型 + 当前轮次奖励 + [查看所有轮次奖励]
            card = tk.Frame(self.bounty_inner, bg=TH["card"], highlightthickness=1,
                            highlightbackground=TH["border2"])
            card.pack(fill="x", pady=4, padx=2)
            hdr = tk.Frame(card, bg=TH["card"])
            hdr.pack(fill="x", padx=10, pady=(8, 2))
            lv = job.get("levels") or "?"
            if key in ("zariman", "entrati_lab", "hex") and tts_w:
                tk.Label(hdr, text="任务类型：", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left")
                for tt in tts_w:
                    tk.Label(hdr, text=f" {tt} ", bg=TH["card"], fg=TH["accent"],
                             font=("Microsoft YaHei UI", 9, "bold"), padx=2, pady=1).pack(side="left", padx=(0, 3))
                tk.Label(hdr, text=f" {lv} 级", bg=TH["card"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 11, "bold")).pack(side="left", padx=(4, 0))
            else:
                jt_zh = job.get("job_type_zh") or "赏金"
                tk.Label(hdr, text="任务类型：", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left")
                tk.Label(hdr, text=f" {jt_zh} ", bg=TH["card"], fg=TH["accent"],
                         font=("Microsoft YaHei UI", 10, "bold"), padx=2, pady=1).pack(side="left", padx=(2, 0))
                tk.Label(hdr, text=f" {lv} 级", bg=TH["card"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 11, "bold")).pack(side="left", padx=(4, 0))
            rot = job.get("rotation")
            if rot:
                tk.Label(hdr, text=f" {rot} 轮 ", bg=TH["card"],
                         fg=ROT_COLOR.get(rot, TH["muted2"]),
                         font=("Microsoft YaHei UI", 8, "bold"),
                         padx=2, pady=1).pack(side="left", padx=(8, 0))
            else:
                tk.Label(hdr, text=" 固定奖励 ", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8, "bold"),
                         padx=2, pady=1).pack(side="left", padx=(8, 0))
            if job.get("endless"):
                tk.Label(hdr, text=" 无尽 ", bg=TH["card"], fg=TH["accent"],
                         font=("Microsoft YaHei UI", 8, "bold"),
                         padx=2, pady=1).pack(side="left", padx=(6, 0))
            mst = job.get("mastery")
            if mst:
                tk.Label(hdr, text=f"段位要求 {mst}", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(8, 0))
            xp = job.get("xp") or []
            if xp:
                tk.Label(hdr, text="经验 +" + "/".join(str(x) for x in xp), bg=TH["card"],
                         fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(8, 0))
            rewards = job.get("rewards") or []
            all_rot = job.get("all") or {}
            rot_keys = [rk for rk in ("A", "B", "C", "固定") if all_rot.get(rk)]
            groups0 = {}
            for it2 in rewards:
                groups0.setdefault(it2.get("s") or "", []).append(it2)
            tk.Label(hdr, text=f"共 {len(rewards)} 项奖励 · {len(groups0)} 个阶段", bg=TH["card"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(side="right")
            if not rewards and not rot_keys:
                tk.Label(card, text="奖励表未缓存", bg=TH["card"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=12, pady=(0, 6))
                continue
            expanded = ((key, ji) in open_set)
            # ---- 副标题：当前轮次奖励 + 「查看所有轮次奖励」按钮（每个赏金独立展开，按 A/B/C 分轮次）----
            sub = tk.Frame(card, bg=TH["card"])
            sub.pack(fill="x", padx=10, pady=(0, 2))
            if rot:
                tk.Label(sub, text=f"当前轮次奖励：{rot} 轮", bg=TH["card"], fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
            else:
                tk.Label(sub, text="当前奖励：固定奖励池（该赏金无轮次）", bg=TH["card"], fg=TH["fg2"],
                         font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
            if rot_keys:
                if rot_keys == ["固定"]:
                    btxt = ("▲ 收起（只看固定奖励）" if expanded else "📋 查看所有奖励（固定奖励池）")
                else:
                    btxt = ("▲ 收起（只看当前轮次）" if expanded
                            else f"📋 查看所有轮次奖励（{' / '.join(rot_keys)}）")
                ttk.Button(sub, text=btxt, width=30,
                           command=lambda idx=ji: self._toggle_bounty_all(idx)).pack(side="right")
            if job.get("rotation_fallback"):
                tk.Label(card,
                         text=f"⚠ 官方暂无 {rot or '该'} 轮掉落表：当前轮次显示的是该档位合并后的参考奖励（可能包含其他轮次，以游戏内为准）",
                         bg=TH["card"], fg=TH["accent_dim"], font=("Microsoft YaHei UI", 8),
                         anchor="w").pack(fill="x", padx=12, pady=(0, 2))
            if expanded and rot_keys:
                # 所有轮次：按 A → B → C → 固定 分区；每个轮次内再按阶段分组
                for rk in rot_keys:
                    arr = all_rot.get(rk) or []
                    if not arr:
                        continue
                    rbar = tk.Frame(card, bg=TH["subtle"])
                    rbar.pack(fill="x", padx=8, pady=(5, 0))
                    if rk == "固定":
                        rlbl, rc = "固定奖励（该赏金无轮次）", TH["muted2"]
                    else:
                        rlbl, rc = f"{rk} 轮奖励", ROT_COLOR.get(rk, TH["muted2"])
                    tk.Label(rbar, text=f" {rlbl} ", bg=TH["subtle"], fg=rc,
                             font=("Microsoft YaHei UI", 9, "bold"), padx=2, pady=1).pack(
                        side="left", padx=(2, 6), pady=3)
                    if rk == rot:
                        tk.Label(rbar, text="← 当前轮次", bg=TH["subtle"], fg=TH["danger"],
                                 font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
                    gs = {}
                    for it3 in arr:
                        gs.setdefault(it3.get("s") or "", []).append(it3)
                    tk.Label(rbar, text=f"共 {len(arr)} 项 · {len(gs)} 个阶段", bg=TH["subtle"], fg=TH["muted2"],
                             font=("Microsoft YaHei UI", 8)).pack(side="right", padx=(0, 4))
                    _render_rewards(card, arr)
            else:
                if rewards:
                    _render_rewards(card, rewards)
                else:
                    tk.Label(card, text="该轮次奖励表未缓存", bg=TH["card"], fg=TH["muted"],
                             font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=12, pady=(0, 6))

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
            tk.Label(self.world_inner, text="加载失败：" + d["error"], bg=TH["bg"],
                     fg=TH["danger"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        import time as _t
        self.world_state.set("更新于 " + _t.strftime("%H:%M:%S"))

        grid = tk.Frame(self.world_inner, bg=TH["bg"])
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=3)
        grid.columnconfigure(1, weight=2)

        def card(title, accent=TH["accent_soft"], row=0, col=0, span=1):
            outer = tk.Frame(grid, bg=TH["card"], highlightthickness=1,
                             highlightbackground=TH["border2"])
            outer.grid(row=row, column=col, columnspan=span, sticky="nsew",
                       pady=4, padx=3)
            head = tk.Frame(outer, bg=TH["card"])
            head.pack(fill="x", padx=12, pady=(6, 2))
            tk.Label(head, text=title, bg=TH["card"], fg=accent,
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
            body = tk.Frame(outer, bg=TH["card"])
            body.pack(fill="both", expand=True, padx=12, pady=(0, 8))
            return body

        def kv(body, k, v, vcolor=TH["fg"]):
            row = tk.Frame(body, bg=TH["card"])
            row.pack(fill="x", pady=1)
            tk.Label(row, text=k, bg=TH["card"], fg=TH["muted2"], width=7, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=v, bg=TH["card"], fg=vcolor, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")

        # 突击（左，宽）
        s = d.get("sortie")
        b = card("⚔  突击" + (f"　剩余 {s['left']}" if s else ""), TH["danger"], 0, 0)
        if s:
            kv(b, "BOSS", s["boss"])
            for i, m in enumerate(s["missions"], 1):
                kv(b, f"任务{i}", m)
        else:
            kv(b, "", "暂无突击", TH["muted"])

        # 仲裁（右，窄）
        a = d.get("arbitration")
        b = card("⚡  仲裁", TH["warn"], 0, 1)
        if a:
            kv(b, "任务", a["mission"])
            kv(b, "剩余", a["left"], TH["danger"])
        else:
            kv(b, "", "官方数据未提供", TH["muted"])
            tk.Label(b, text="官方 worldState 已移除仲裁字段，\n请在游戏内「世界状态」窗口查看",
                     bg=TH["card"], fg=TH["muted"], anchor="w", justify="left",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 0))

        # 虚空裂隙（全宽，两列排）
        fiss = d.get("fissures") or []
        b = card(f"🌀  虚空裂隙（{len(fiss)} 个）", TH["uni1"], 1, 0, span=2)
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
                cell = tk.Frame(b, bg=TH["card"])
                cell.grid(row=r, column=c, sticky="nw", padx=(0, 16), pady=(0, 4))
                tk.Label(cell, text=f"{tier}（{len(groups[tier])}）", bg=TH["card"],
                         fg=TH["uni1"], anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
                for fi in sorted(groups[tier], key=lambda x: not x.get("hard")):
                    place = fi.get("place") or "未知地点"
                    if fi.get("hard"):
                        line = f"【钢铁】{place}  {fi['mission']} · {fi['left']}"
                        color = TH["accent_dim"]
                    else:
                        line = f"{place}  {fi['mission']} · {fi['left']}"
                        color = TH["fg2"]
                    tk.Label(cell, text=line, bg=TH["card"], fg=color, anchor="w",
                             font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        else:
            kv(b, "", "暂无裂隙", TH["muted"])

        # 开放世界周期（左）
        b = card("🌍  开放世界周期", TH["uni2"], 2, 0)
        cyc = d.get("cycles") or {}
        rows = [("cetus", "地球·夜灵平野"), ("vallis", "金星·奥布山谷"),
                ("cambion", "火卫二·魔胎之境")]
        any_row = False
        for key, label in rows:
            v = cyc.get(key) or {}
            if not v:
                continue
            any_row = True
            row = tk.Frame(b, bg=TH["card"])
            row.pack(fill="x", pady=1)
            tk.Label(row, text=label, bg=TH["card"], fg=TH["muted2"], width=16, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=v["state"], bg=TH["card"], fg=TH["uni2"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
            tk.Label(row, text=f" · 剩余 {v['left']}", bg=TH["card"], fg=TH["fg2"],
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
        if not any_row:
            kv(b, "", "暂无周期数据", TH["muted"])

        # 虚空商人 / 入侵（右）
        b = card("🛒  虚空商人 / 入侵", TH["ok2"], 2, 1)
        vt = d.get("void_trader")
        if vt:
            kv(b, "虚空商人", f"{vt['status']}（剩余 {vt['left']}）")
        else:
            kv(b, "虚空商人", "未出现", TH["muted"])
        kv(b, "入侵", f"当前 {d.get('invasion', 0)} 个")

    def _ra_row_clear(self, r):
        """清空某一行词条（回到「（不选）」）"""
        try:
            r["cb"].current(0)
            r["pos"].set("+")
            r["val"].delete(0, "end")
        except Exception:
            pass

    def _ra_row_changed(self, r):
        """把某行改回「（不选）」/清空时，顺手清掉数值/正负，避免残留（手动输入的词条不清）"""
        try:
            txt = str(r["cb"].get() or "").strip()
            if txt in ("", "（不选）", "(不选)", "不选"):
                r["pos"].set("+")
                r["val"].delete(0, "end")
        except Exception:
            pass

    def _clear_ra_rows(self):
        """清空全部 4 行词条"""
        for r in getattr(self, "ra_rows", []):
            self._ra_row_clear(r)
        try:
            self.ra_state.set("已清空词条，重新输入 / 选择后点「🔍 查价 / 分析」（或点「⭐ 推荐词条」）")
        except Exception:
            pass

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
            try:
                r["cb"].current(0)
            except Exception:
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
            r["cb"].current(idx + 1)
            r["pos"].set("+" if s["positive"] else "-")
            r["val"].insert(0, ("%g" % s["value"]))
        if wp:
            self.riven_entry.delete(0, "end")
            self.riven_entry.insert(0, wp["zh"])
        mr = res.get("mr")
        self._last_riven_name = res.get("riven_name")
        self.ra_state.set(
            f"已识别：{wp['zh'] if wp else '?'}"
            + (f" · 段位{mr}" if mr else "")
            + f" · {len(stats)} 个词条")
        if wp and stats:
            self.do_riven_query()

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
            rating, rcolor, rtip, pct, rbase = ("未知", TH["muted2"], "没有行情数据", None, None)
        state = f"{zh_name} · 市场评级 {rating}"
        if pct is not None:
            state += f"（超过 {pct:.0f}% 在售）"
        self.ra_state.set(state)
        try:
            self._ra_last_state = state
        except Exception:
            pass
        try:
            if getattr(self, "_ra_hint_lbl", None) is not None:
                self._ra_hint_lbl.destroy()
                self._ra_hint_lbl = None
        except Exception:
            pass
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

        def put(col, text, color=TH["fg"], bold=False, size=9, wrap=205):
            tk.Label(col, text=text, bg=TH["card"], fg=color, anchor="w",
                     justify="left", wraplength=wrap,
                     font=("Microsoft YaHei UI", size, "bold" if bold else "normal")
                     ).pack(anchor="w", pady=0)

        def head(col, text):
            tk.Label(col, text=text, bg=TH["card"], fg=TH["accent_soft"], anchor="w",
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
            put(c0, rtip, TH["fg2"], size=8)
            put(c0, f"参考价 {rbase}p", TH["fg2"], size=8)
        else:
            put(c0, rtip, TH["muted"], size=8)

        # ===== 第二列：词条参考（辅助） =====
        c1 = self.ra_cols[1]
        head(c1, "词条参考（辅助，不决定评级）")
        for s2, txt, sc in res["detail"]:
            color = TH["ok"] if sc > 0 else (TH["danger"] if sc < 0 else TH["muted2"])
            put(c1, f"{amap.get(s2, s2)}：{txt}（{sc:+.1f}）", color)
        put(c1, f"词条总分 {res['score']} · {res['rating']}", TH["muted"], size=8)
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
                put(c2, f"同武器+同词条+同负面（{pref['n']} 条）", TH["muted2"], size=8)
            elif basis == "pos_only":
                put(c2, f"同武器+同词条，负面不同（{pref['n']} 条）", TH["muted2"], size=8)
            else:
                put(c2, f"无同词条，同武器相似紫卡（{pref['n']} 条）", TH["muted2"], size=8)
            if pref.get("recommend"):
                put(c2, f"推荐售价：{pref['recommend']}p", TH["ok"], True, 13)
            if pref.get("n_direct"):
                put(c2, f"在售区间：{pref['buyout_min']}p ~ {pref['buyout_max']}p", TH["fg2"], size=8)
                put(c2, f"中位价：{pref['buyout_med']}p", TH["fg2"], size=8)
            if pref.get("weapon_med"):
                put(c2, f"该武器紫卡中位价：{pref['weapon_med']}p（{pref.get('weapon_n', 0)} 条样本）",
                    TH["fg2"], size=8)
            if basis != "exact":
                put(c2, "⚠ 无完全同词条，按相似行情估算", TH["danger"], size=8)
        else:
            put(c2, "暂无该武器紫卡在售数据", TH["muted"], size=8)
        head(c2, "分析逻辑")
        put(c2, "① 搜同武器紫卡在售行情（warframe.market 拍卖）", TH["muted2"], size=8)
        put(c2, "② 优先同正面+同负面词条，不够再放宽到同正面/同武器", TH["muted2"], size=8)
        put(c2, "③ 取一口价中位数作为这张卡的参考价", TH["muted2"], size=8)
        put(c2, "④ 看参考价超过该武器多少比例的在售紫卡 → 评级", TH["muted2"], size=8)
        put(c2, "⑤ ≥97% 顶级 / ≥85% 高端 / ≥60% 中上 / ≥30% 普通 / 其余冷门", TH["muted2"], size=8)

    # ---------- 商人 ----------
    # ---------- 百科 ----------
    def _render_wiki(self, it):
        """渲染百科 + 获取方式（出处）到 wiki_inner"""
        for w in self.wiki_inner.winfo_children():
            w.destroy()
        if not it:
            tk.Label(self.wiki_inner, text="没找到这个物品的百科资料", bg=TH["bg"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        if it.get("is_relic"):
            self._render_relic(it.get("base"))
            return
        if it.get("c") == "Relics":
            nm = it.get("n") or ""
            base = nm
            for q in ("Intact", "Exceptional", "Flawless", "Radiant"):
                if nm.endswith(" " + q):
                    base = nm[: -len(q) - 1]
                    break
            self._render_relic(base)
            return
        # 标题
        head = tk.Frame(self.wiki_inner, bg=TH["bg"])
        head.pack(fill="x", pady=(0, 4))
        tk.Label(head, text=it.get("z") or it.get("n") or "?", bg=TH["bg"],
                 fg=TH["fg"], font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        cat = wikilib.cat_zh(it.get("c"))
        typ = it.get("t") or ""
        info = " · ".join(x for x in [cat, typ] if x)
        tk.Label(head, text=info, bg=TH["bg"], fg=TH["muted2"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        def section(title):
            b = tk.Frame(self.wiki_inner, bg=TH["card"], highlightthickness=1,
                         highlightbackground=TH["border2"])
            b.pack(fill="x", pady=3, padx=1)
            tk.Label(b, text=title, bg=TH["card"], fg=TH["accent_soft"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(5, 2))
            body = tk.Frame(b, bg=TH["card"])
            body.pack(fill="x", padx=10, pady=(0, 7))
            return body

        def kv(body, k, v):
            row = tk.Frame(body, bg=TH["card"])
            row.pack(fill="x")
            row.columnconfigure(1, weight=1)
            tk.Label(row, text=k, bg=TH["card"], fg=TH["muted2"], width=8, anchor="w",
                     font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
            tk.Label(row, text=str(v), bg=TH["card"], fg=TH["fg"], anchor="w", justify="left",
                     wraplength=620, font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w")

        # 基本信息
        b = section("基本信息")
        if it.get("m") is not None:
            kv(b, "段位要求", it.get("m"))
        kv(b, "可交易", "是" if it.get("tr") else "否")
        if it.get("dc"):
            kv(b, "杜卡德", it["dc"])
        if it.get("mk"):
            kv(b, "商城价格", f"{it['mk']} 白金（可在游戏内商城直接购买）")
        if it.get("bp"):
            kv(b, "制作费用", f"{it['bp']:,} 现金")
        # 属性
        st = it.get("s") or {}
        if st:
            b2 = section("属性 / 效果")
            for k, v in st.items():
                kv(b2, k, v)
        # 说明
        if it.get("d"):
            b3 = section("说明")
            tk.Label(b3, text=it["d"], bg=TH["card"], fg=TH["fg2"], anchor="w",
                     justify="left", wraplength=680,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # ---- 获取途径（出处）----
        en_name = it.get("n") or ""
        src_hits = _source_items_for(en_name)
        dr = it.get("dr") or []
        try:
            _rel = relics.for_item(en_name)
        except Exception:
            _rel = []
        b_out = section("获取途径（出处）")
        has_out = False
        if src_hits:
            has_out = True
            for en_item, lst in src_hits[:8]:
                part = _en_part_zh(en_item, en_name)
                tk.Label(b_out, text=f"【{part}】", bg=TH["card"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(2, 0))
                for x in lst[:5]:
                    ch = x.get("chance")
                    line = f"  {x.get('src')}：{x.get('where')}" + (f"  {ch}%" if ch is not None else "")
                    tk.Label(b_out, text=line, bg=TH["card"], fg=TH["fg2"], anchor="w",
                             justify="left", wraplength=640,
                             font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
                if len(lst) > 5:
                    tk.Label(b_out, text=f"  …共 {len(lst)} 处", bg=TH["card"], fg=TH["muted"],
                             font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
        if _rel:
            has_out = True
            tk.Label(b_out, text="【遗物来源】", bg=TH["card"], fg=TH["fg"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 0))
            for rl in _rel[:8]:
                row = tk.Frame(b_out, bg=TH["card"])
                row.pack(fill="x", pady=1)
                row.columnconfigure(1, weight=1)
                rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(rl.get("rarity"), rl.get("rarity") or "")
                tk.Label(row, text=rl["zh"], bg=TH["card"], fg=TH["fg"], anchor="w",
                         width=14, font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
                info = f"{rar} {rl.get('chance')}%"
                if rl.get("vaulted"):
                    info += " · 已绝版"
                tk.Label(row, text=info, bg=TH["card"],
                         fg=TH["danger"] if rl.get("vaulted") else TH["ok"], anchor="w",
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")
                if rl.get("where"):
                    w = rl["where"][0]
                    loc = _where_txt(w)
                    tk.Label(row, text=loc, bg=TH["card"], fg=TH["muted2"], anchor="w",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
            if len(_rel) > 8:
                tk.Label(b_out, text=f"  …共 {len(_rel)} 个遗物", bg=TH["card"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
        if not _rel:
            _rparts = _relic_parts_for(en_name)
            if _rparts:
                has_out = True
                tk.Label(b_out, text="【遗物来源】", bg=TH["card"], fg=TH["fg"],
                         font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 0))
                for en_item, lst in _rparts[:8]:
                    part = _en_part_zh(en_item, en_name)
                    tk.Label(b_out, text=f"  {part}", bg=TH["card"], fg=TH["fg"],
                             font=("Microsoft YaHei UI", 8, "bold")).pack(anchor="w", pady=(2, 0))
                    for rl in lst[:4]:
                        base = rl.get("relic")
                        try:
                            rec = relics.get(base) or {}
                        except Exception:
                            rec = {}
                        rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(
                            rl.get("rarity"), rl.get("rarity") or "")
                        tag = f"{rec.get('zh') or base}  {rar} {rl.get('chance')}%"
                        if rec.get("vaulted"):
                            tag += " · 已绝版"
                        where = ""
                        if rec.get("where"):
                            w = rec["where"][0]
                            where = f"  · 如 {_where_txt(w)}"
                        tk.Label(b_out, text=f"    {tag}{where}", bg=TH["card"], fg=TH["fg2"],
                                 anchor="w", justify="left", wraplength=640,
                                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
                    if len(lst) > 4:
                        tk.Label(b_out, text=f"    …共 {len(lst)} 个遗物", bg=TH["card"],
                                 fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
        if dr:
            has_out = True
            tk.Label(b_out, text="【其他掉落】", bg=TH["card"], fg=TH["fg"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 0))
            for loc, ch in dr[:10]:
                line = f"  {loc}" + (f"  {ch}%" if ch is not None else "")
                row = tk.Frame(b_out, bg=TH["card"])
                row.pack(fill="x")
                row.columnconfigure(0, weight=1)
                tk.Label(row, text=line, bg=TH["card"], fg=TH["fg2"], anchor="w",
                         justify="left", wraplength=620,
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=0, sticky="w")
        if it.get("mk"):
            has_out = True
            tk.Label(b_out, text=f"【商城】游戏内商城可直接购买：{it['mk']} 白金", bg=TH["card"],
                     fg=TH["fg2"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(3, 0))
        cp = it.get("cp") or []
        if cp:
            has_out = True
            tk.Label(b_out, text="【制作材料】", bg=TH["card"], fg=TH["fg"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(3, 0))
            parts = [f"{name} ×{cnt}" if cnt else name for name, cnt in cp]
            tk.Label(b_out, text="  " + "、".join(parts), bg=TH["card"], fg=TH["fg2"],
                     anchor="w", justify="left", wraplength=640,
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=(4, 0))
        if not has_out:
            if it.get("tr"):
                msg = "暂无固定掉落：可向玩家购买（上方卖单即市场价）"
            else:
                msg = "暂无公开掉落数据（可能来自活动/任务/商城）"
            tk.Label(b_out, text=msg, bg=TH["card"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        # Prime 战甲/武器本体不可交易，但部件/一套可交易
        if (not it.get("tr")) and ("prime" in en_name.lower()) and \
                it.get("c") in ("Warframes", "Primary", "Secondary", "Melee", "Arch-Gun",
                                "Arch-Melee", "Archwing", "Sentinels", "Pets"):
            tk.Label(b_out, text=f"交易提示：{en_name} 本体不可交易；部件/一套可交易 → 搜「{en_name} 一套」或具体部件名查价",
                     bg=TH["card"], fg=TH["accent_soft"], anchor="w", justify="left", wraplength=640,
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(4, 0))

        # 操作按钮
        btns = tk.Frame(self.wiki_inner, bg=TH["bg"])
        btns.pack(fill="x", pady=(5, 2))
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
                    cands.append((f"{zh}  （部件）", zh))
            except Exception:
                pass
            try:
                for base, rec in relics.search(q, 5):
                    zh = rec.get("zh") or base
                    if zh != base:
                        cands.append((f"{zh}  （遗物）", zh))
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
                self.relic_suggest_frame.pack(fill="x", before=self._wiki_detail_frame)
            except Exception:
                try:
                    self.relic_suggest_frame.pack(fill="x")
                except Exception:
                    pass
        else:
            self.relic_suggest_frame.pack_forget()

    def _relic_enter(self):
        """遗物查询回车：联想可见时选高亮项，否则直接查询"""
        if self._relic_suggest_cands and self.relic_suggest_frame.winfo_ismapped():
            sel = self.relic_suggest_list.curselection()
            idx = sel[0] if sel else 0
            self.relic_suggest_list.selection_clear(0, "end")
            self.relic_suggest_list.selection_set(idx)
            self._on_relic_suggest_pick()
            return "break"
        self.do_relic_query()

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
            self.root.after(0, lambda: self._price_blank("遗物查询结果见下方"))
            self.root.after(0, lambda: self._render_relic_query(q, hits, rels))
        threading.Thread(target=work, daemon=True).start()

    def _render_relic_query(self, q, item_hits, relic_hits):
        for w in self.wiki_inner.winfo_children():
            w.destroy()
        tk.Label(self.wiki_inner, text=f"遗物查询：{q}", bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(2, 6))
        if not item_hits and not relic_hits:
            tk.Label(self.wiki_inner, text="没找到相关部件或遗物", bg=TH["bg"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        # 部件 → 遗物
        for en, zh, rels in item_hits:
            box = tk.Frame(self.wiki_inner, bg=TH["card"], highlightthickness=1,
                           highlightbackground=TH["border2"])
            box.pack(fill="x", pady=4, padx=2)
            tk.Label(box, text=f"{zh}", bg=TH["card"], fg=TH["fg"],
                     font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=10, pady=(6, 2))
            body = tk.Frame(box, bg=TH["card"])
            body.pack(fill="x", padx=10, pady=(2, 8))
            if not rels:
                tk.Label(body, text="没有遗物记录", bg=TH["card"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w")
                continue
            for rl in rels:
                row = tk.Frame(body, bg=TH["card"])
                row.pack(fill="x", pady=1)
                row.columnconfigure(1, weight=1)
                rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(rl.get("rarity"), rl.get("rarity") or "")
                tk.Label(row, text=rl["zh"], bg=TH["card"], fg=TH["fg"], width=14, anchor="w",
                         font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
                tag = f"{rar} {rl.get('chance')}%"
                if rl.get("vaulted"):
                    tag += " · 已绝版"
                tk.Label(row, text=tag, bg=TH["card"],
                         fg=TH["danger"] if rl.get("vaulted") else TH["ok"], anchor="w",
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")
                if rl.get("where"):
                    w = rl["where"][0]
                    loc = _where_txt(w)
                    tk.Label(row, text=loc, bg=TH["card"], fg=TH["muted2"], anchor="w",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
        # 遗物名 → 直接显示遗物详情
        for base, rec in relic_hits:
            self._render_relic(base)
            break

    def _render_relic(self, base):
        """渲染遗物详情：掉落内容 + 获取地点"""
        rv = relics.relic_view(base)
        if not rv:
            tk.Label(self.wiki_inner, text="没找到这个遗物", bg=TH["bg"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        head = tk.Frame(self.wiki_inner, bg=TH["bg"])
        head.pack(fill="x", pady=(2, 6))
        tk.Label(head, text=rv["zh"], bg=TH["bg"], fg=TH["fg"],
                 font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        tk.Label(head, text=("已绝版（无法从任务掉落）" if rv["vaulted"] else "可获取（任务/赏金掉落）"),
                 bg=TH["bg"], fg=TH["danger"] if rv["vaulted"] else TH["ok"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        def section(title):
            b = tk.Frame(self.wiki_inner, bg=TH["card"], highlightthickness=1,
                         highlightbackground=TH["border2"])
            b.pack(fill="x", pady=4, padx=2)
            tk.Label(b, text=title, bg=TH["card"], fg=TH["accent_soft"],
                     font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(6, 2))
            body = tk.Frame(b, bg=TH["card"])
            body.pack(fill="x", padx=10, pady=(0, 8))
            return body

        # 获取地点
        b = section(f"获取地点（{len(rv['where'])} 处）")
        if rv["where"]:
            for w in rv["where"][:15]:
                row = tk.Frame(b, bg=TH["card"])
                row.pack(fill="x")
                loc = _where_txt(w, dot=True)
                tk.Label(row, text=loc, bg=TH["card"], fg=TH["fg2"], anchor="w",
                         font=("Microsoft YaHei UI", 9)).pack(side="left")
                if w.get("chance") is not None:
                    tk.Label(row, text=f"  {w['chance']}%", bg=TH["card"], fg=TH["muted"],
                             font=("Microsoft YaHei UI", 8)).pack(side="left")
        else:
            tk.Label(b, text="官方掉落表未收录该遗物的任务掉落（已绝版）。具体兑换路径见下方「兑换途径」。",
                     bg=TH["card"], fg=TH["muted"], wraplength=680, justify="left",
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # 兑换途径
        bx = section("兑换途径")
        varzia_row = tk.Frame(bx, bg=TH["card"])
        varzia_row.pack(fill="x", pady=1)
        varzia_row.columnconfigure(1, weight=1)
        tk.Label(varzia_row, text="瓦奇娅（Prime 重生）", bg=TH["card"], fg=TH["fg"],
                 anchor="w", width=20,
                 font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
        varzia_lbl = tk.Label(varzia_row, text="查询中…", bg=TH["card"], fg=TH["muted"],
                              anchor="w", font=("Microsoft YaHei UI", 8))
        varzia_lbl.grid(row=0, column=1, sticky="w")

        def set_varzia(text, color):
            try:
                varzia_lbl.config(text=text, fg=color)
            except Exception:
                pass

        note_lbl = tk.Label(bx, text="", bg=TH["card"], fg=TH["muted2"], wraplength=680,
                            justify="left", font=("Microsoft YaHei UI", 8))
        note_lbl.pack(anchor="w", pady=(4, 0))
        for name, how in [
            ("集团遗物包", "随机遗物（声望购买，不能指定）"),
            ("游戏内商城", "随机遗物（白金购买，不能指定）"),
            ("卡图拉斯特（佩里塔）", "用裂刃部落声望购买遗物（不能指定）"),
            ("玩家交易", "遗物可与其他玩家交易"),
        ]:
            r0 = tk.Frame(bx, bg=TH["card"])
            r0.pack(fill="x", pady=1)
            r0.columnconfigure(1, weight=1)
            tk.Label(r0, text=name, bg=TH["card"], fg=TH["fg"], anchor="w", width=20,
                     font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
            tk.Label(r0, text=how, bg=TH["card"], fg=TH["muted2"], anchor="w",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="w")

        def varzia_work():
            try:
                import relic_exchange
                info = relic_exchange.exchange_info(base, rv.get("vaulted", True))
            except Exception:
                info = {"varzia": False}
            if info.get("varzia"):
                self.root.after(0, lambda: set_varzia(
                    "✓ 当前轮换中 → 可用精华兑换该遗物", TH["ok"]))
            else:
                self.root.after(0, lambda: set_varzia(
                    "无（不在本次轮换；只有对应 Prime 进入轮换时才能兑换）", TH["danger2"]))
            _note = info.get("note") or ""
            if _note:
                self.root.after(0, lambda: note_lbl.config(text=_note))
        threading.Thread(target=varzia_work, daemon=True).start()

        # 掉落内容
        rw = rv["rewards"] or []
        b2 = section(f"掉落内容（{len(rw)} 件）")
        if not rw:
            tk.Label(b2, text="该遗物掉落数据暂缺（新遗物）", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        for x in rw:
            row = tk.Frame(b2, bg=TH["card"])
            row.pack(fill="x", pady=1)
            rar = {"Rare": "稀有", "Uncommon": "罕见", "Common": "常见"}.get(x.get("rarity"), x.get("rarity") or "")
            color = TH["danger"] if x.get("rarity") == "Rare" else (TH["uni3"] if x.get("rarity") == "Uncommon" else TH["muted2"])
            tk.Label(row, text=f"{rar} {x.get('chance')}%", bg=TH["card"], fg=color, width=10, anchor="w",
                     font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
            tk.Label(row, text=x.get("item") or "", bg=TH["card"], fg=TH["fg"], anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")

    def build_vendor_tab(self, parent):
        f = ttk.Frame(parent)
        bar = ttk.Frame(f); bar.pack(fill="x", padx=10, pady=(10, 2))
        ttk.Button(bar, text="刷新商人", command=self.do_vendor_refresh,
                   style="Accent.TButton").pack(side="left")
        ttk.Button(bar, text="更新全部数据", command=self.do_update_data).pack(side="left", padx=6)
        self.auto_update_var = tk.BooleanVar(
            value=bool(int(self.settings.get("auto_update_days", 7) or 0)))
        tk.Checkbutton(bar, text="自动更新（每 7 天）", variable=self.auto_update_var,
                       command=self._save_auto_update, bg=TH["bg"], fg=TH["fg2"],
                       activebackground=TH["bg"],
                       font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(2, 6))
        self.vendor_state = tk.StringVar(value="自动加载中…（查市场价约需 10 秒）")
        self.root.after(1200, self.do_vendor_refresh)
        tk.Label(bar, textvariable=self.vendor_state, bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=10)
        frame = ttk.Frame(f); frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        canvas = tk.Canvas(frame, highlightthickness=0, bg=TH["bg"])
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
        try:
            global _SOURCES
            _SOURCES = None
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
                _msg = str(e)[:60]
                self.root.after(0, lambda: self.status.set(
                    f"文库自动更新失败（可手动更新）：{_msg}"))
        threading.Thread(target=work, daemon=True).start()

    def do_vendor_refresh(self, force_rot=False):
        """刷新商人：虚空商人/瓦奇娅/泰辛/言录使/Darvo + 信条/终幕武器轮换"""
        self.vendor_state.set("加载中…（查市场价约 10 秒；轮换首次抓取可能约 20 秒）")

        def work():
            try:
                import vendors
                data = vendors.fetch(with_price=True)
            except Exception as e:
                data = {"error": str(e)[:120]}
            rot = None
            try:
                import rotation as _rot
                rot = _rot.get(force=bool(force_rot))
            except Exception:
                try:
                    rot = rotation.peek()
                except Exception:
                    rot = None
            self.root.after(0, lambda: self._show_vendors(data, rot))
        threading.Thread(target=work, daemon=True).start()

    def _vendor_row(self, parent, name, cost, market, judge, color):
        row = tk.Frame(parent, bg=TH["card"])
        row.pack(fill="x", pady=1)
        row.columnconfigure(0, weight=1)
        tk.Label(row, text=name, bg=TH["card"], fg=TH["fg"], anchor="w",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
        tk.Label(row, text=cost, bg=TH["card"], fg=TH["muted2"], width=15, anchor="e",
                 font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e")
        tk.Label(row, text=market, bg=TH["card"], fg=TH["muted2"], width=9, anchor="e",
                 font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
        tk.Label(row, text=judge, bg=TH["card"], fg=color, width=6, anchor="e",
                 font=("Microsoft YaHei UI", 8, "bold")).grid(row=0, column=3, sticky="e")

    def _show_vendors(self, d, rot=None):
        for w in self.vendor_inner.winfo_children():
            w.destroy()
        if d.get("error"):
            self.vendor_state.set("加载失败")
            tk.Label(self.vendor_inner, text="加载失败：" + d["error"], bg=TH["bg"],
                     fg=TH["danger"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            return
        self.vendor_state.set("已更新 " + time.strftime("%H:%M:%S") + "（含信条 / 终幕轮换）")

        # 两列网格：整体高度减半，一屏尽量放下全部商人内容；窗口窄/放大时滚动查看
        grid = tk.Frame(self.vendor_inner, bg=TH["bg"])
        grid.pack(fill="x", anchor="n")
        for c in (0, 1):
            grid.columnconfigure(c, weight=1, uniform="vendor")

        def card(title, color=TH["fg"], row=0, col=0, span=1, right=""):
            outer = tk.Frame(grid, bg=TH["card"], highlightthickness=1,
                             highlightbackground=TH["border2"])
            outer.grid(row=row, column=col, columnspan=span, sticky="nsew", padx=3, pady=3)
            head = tk.Frame(outer, bg=TH["card"])
            head.pack(fill="x", padx=9, pady=(5, 2))
            tk.Label(head, text=title, bg=TH["card"], fg=color,
                     font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
            if right:
                tk.Label(head, text=right, bg=TH["card"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(side="right")
            body = tk.Frame(outer, bg=TH["card"])
            body.pack(fill="x", padx=9, pady=(0, 6))
            return body

        def col_head(body, a="物品", b="商店价", c="市场价", d="建议"):
            row = tk.Frame(body, bg=TH["card"])
            row.pack(fill="x", pady=(0, 1))
            row.columnconfigure(0, weight=1)
            tk.Label(row, text=a, bg=TH["card"], fg=TH["muted"], anchor="w",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=0, sticky="w")
            tk.Label(row, text=b, bg=TH["card"], fg=TH["muted"], width=15, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e")
            tk.Label(row, text=c, bg=TH["card"], fg=TH["muted"], width=9, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e")
            tk.Label(row, text=d, bg=TH["card"], fg=TH["muted"], width=6, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=3, sticky="e")

        def two_col_list(body, items, cost_unit="", wrap=190):
            """卡内两列小清单（把长列表高度减半，一屏尽量放下）"""
            gr = tk.Frame(body, bg=TH["card"])
            gr.pack(fill="x")
            gr.columnconfigure(0, weight=1, uniform="vl")
            gr.columnconfigure(1, weight=1, uniform="vl")
            for i, it in enumerate(items):
                cell = tk.Frame(gr, bg=TH["card"])
                cell.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 6))
                cell.columnconfigure(0, weight=1)
                tk.Label(cell, text=it.get("name") or "?", bg=TH["card"], fg=TH["fg2"], anchor="w",
                         font=("Microsoft YaHei UI", 8), wraplength=wrap, justify="left").grid(
                    row=0, column=0, sticky="w")
                tk.Label(cell, text=f"{it.get('cost')} {cost_unit}".strip(), bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e", padx=(4, 0))
            return gr

        # ===== 第一行：信条 / 终幕 武器轮换兑换（从玄骸搜索移到商人页）=====
        def rot_card(which, row, col):
            if which == "tenet":
                title = "⚔  信条武器轮换 · Ergo Glast（中继站）"
                color = TH["accent_dim"]
                cost_txt = "40 堕落全息密钥/把"
            else:
                title = "⚔  终幕武器轮换 · 埃莉诺（霍瓦尼亚）"
                color = TH["uni1"]
                cost_txt = "活体心肌细胞 ×10/把"
            b = card(title, color, row=row, col=col, right=cost_txt)
            if not rot:
                tk.Label(b, text="没拿到轮换数据（wiki 抓取失败 / 网络不通）→ 点上方「刷新商人」或「↻ 刷新轮换」重试",
                         bg=TH["card"], fg=TH["muted"], font=("Microsoft YaHei UI", 8),
                         wraplength=400, justify="left").pack(anchor="w")
                return
            dd = rot.get(which) or {}
            ws = rotation.weapons_sorted(which, rot)
            if not ws:
                tk.Label(b, text="暂无该商店数据，点「↻ 刷新轮换」重试", bg=TH["card"], fg=TH["muted"],
                         font=("Microsoft YaHei UI", 8)).pack(anchor="w")
                return
            left = rotation.remaining_text(dd.get("next") or 0).replace(" ", "")
            updated = time.strftime("%m-%d %H:%M", time.localtime(rot.get("updated") or 0))
            info = tk.Frame(b, bg=TH["card"]); info.pack(fill="x", pady=(0, 1))
            tk.Label(info, text=f"剩 {left}（每 4 天 0:00 UTC 换）", bg=TH["card"], fg=TH["danger"],
                     font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
            if dd.get("batch"):
                tk.Label(info, text=f"｜ 第 {dd['batch']} 批", bg=TH["card"], fg=TH["muted2"],
                         font=("Microsoft YaHei UI", 8)).pack(side="left")
            src = (f"wiki 玩家上报 · 更新 {updated}" if rot.get("live")
                   else f"⚠ 离线快照（{updated}）· 点「↻ 刷新轮换」重试")
            tk.Label(b, text=src, bg=TH["card"],
                     fg=(TH["muted"] if rot.get("live") else TH["accent_dim"]),
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 1))
            hdr = tk.Frame(b, bg=TH["card2"]); hdr.pack(fill="x", pady=(2, 0))
            hdr.columnconfigure(0, weight=1)
            tk.Label(hdr, text="武器", bg=TH["card2"], fg=TH["muted"], anchor="w",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=0, sticky="w", padx=(4, 0))
            tk.Label(hdr, text="元素", bg=TH["card2"], fg=TH["muted"], width=6, anchor="center",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e")
            tk.Label(hdr, text="加成", bg=TH["card2"], fg=TH["muted"], width=7, anchor="e",
                     font=("Microsoft YaHei UI", 8)).grid(row=0, column=2, sticky="e", padx=(0, 4))
            for w in ws:
                pct = float(w.get("pct") or 0)
                rw = tk.Frame(b, bg=TH["card"]); rw.pack(fill="x", pady=1)
                rw.columnconfigure(0, weight=1)
                tk.Label(rw, text=w.get("zh") or w.get("en") or "?", bg=TH["card"], fg=TH["fg"],
                         anchor="w", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
                tk.Label(rw, text=w.get("element_zh") or "?", bg=TH["card"], fg=TH["fg2"],
                         width=6, anchor="center", font=("Microsoft YaHei UI", 9)).grid(
                    row=0, column=1, sticky="e")
                pc = TH["muted"]
                if pct >= 40:
                    pc = TH["danger"]
                elif pct >= 30:
                    pc = TH["accent_soft"]
                tk.Label(rw, text=f"{pct:g}%", bg=TH["card"], fg=pc, width=7, anchor="e",
                         font=("Microsoft YaHei UI", 9, "bold" if pct >= 30 else "normal")).grid(
                    row=0, column=2, sticky="e", padx=(0, 4))
            note = tk.Frame(b, bg=TH["card"]); note.pack(fill="x", pady=(3, 0))
            tk.Label(note, text=("兑换：" + rotation.shop_text(which, rot)), bg=TH["card"], fg=TH["muted2"],
                     font=("Microsoft YaHei UI", 8)).pack(side="left")
            ttk.Button(note, text="↻ 刷新轮换", width=10,
                       command=lambda: self.do_vendor_refresh(force_rot=True)).pack(side="right")

        rot_card("tenet", 0, 0)
        rot_card("coda", 0, 1)

        # ===== 第二行：泰辛（左） / 言录使（右）=====
        tz = d.get("teshin")
        if tz:
            b = card("🗡  泰辛（Teshin）· 钢铁之路 · 钢铁精华", TH["danger"], row=1, col=0,
                     right=f"剩余 {tz.get('left', '-')}")
            cur = tz.get("current") or {}
            crow = tk.Frame(b, bg=TH["card"]); crow.pack(fill="x", pady=(0, 2))
            crow.columnconfigure(0, weight=1)
            tk.Label(crow, text="本周轮换：" + (cur.get("name") or "?"), bg=TH["card"],
                     fg=TH["danger"], font=("Microsoft YaHei UI", 9, "bold")).grid(row=0, column=0, sticky="w")
            tk.Label(crow, text=f"{cur.get('cost')} 钢铁精华", bg=TH["card"], fg=TH["muted2"],
                     font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="e")
            tk.Label(b, text="常驻商品：", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(3, 1))
            two_col_list(b, tz.get("evergreen") or [], cost_unit="精华")
        else:
            b = card("🗡  泰辛（Teshin）· 钢铁之路", TH["danger"], row=1, col=0)
            tk.Label(b, text="暂无数据（点「刷新商人」重试）", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        ac = d.get("acrithis")
        if ac:
            b = card("📖  言录使（Acrithis）· 苦栓商店", TH["uni2"], row=1, col=1)
            tk.Label(b, text=f"本周轮换（记录于 {ac['observed']}，每周一 0:00 UTC 刷新）", bg=TH["card"],
                     fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 1))
            two_col_list(b, ac.get("current") or [], cost_unit="苦栓")
            tk.Label(b, text="商品池（每周随机 5 件）", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(4, 1))
            two_col_list(b, ac.get("pool") or [], cost_unit="苦栓")
        else:
            b = card("📖  言录使（Acrithis）· 苦栓商店", TH["uni2"], row=1, col=1)
            tk.Label(b, text="暂无数据（点「刷新商人」重试）", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        # ===== 第三行：瓦奇娅（左） / Darvo（右）=====
        vz = d.get("varzia")
        b = card("🏛  瓦奇娅（Prime Vault）", TH["warn"], row=2, col=0,
                 right=(f"剩余 {vz['left']}" if vz else ""))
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
                tk.Label(b, text=f"── {titles[g]} ──", bg=TH["card"], fg=TH["warn"],
                         font=("Microsoft YaHei UI", 8, "bold")).pack(anchor="w", pady=(3, 0))
                gr = tk.Frame(b, bg=TH["card"]); gr.pack(fill="x")
                gr.columnconfigure(0, weight=1, uniform="vz")
                gr.columnconfigure(1, weight=1, uniform="vz")
                for i, it in enumerate(groups[g]):
                    cell = tk.Frame(gr, bg=TH["card"])
                    cell.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 6))
                    cell.columnconfigure(0, weight=1)
                    tk.Label(cell, text=it.get("name") or "?", bg=TH["card"], fg=TH["fg"], anchor="w",
                             font=("Microsoft YaHei UI", 8), wraplength=128, justify="left").grid(
                        row=0, column=0, sticky="w", padx=(0, 2))
                    _cur = it.get("currency") or "白金"
                    _pr = it.get("price")
                    _price_txt = f"{_pr} {_cur}" if _pr is not None else "-"
                    tk.Label(cell, text=_price_txt, bg=TH["card"], fg=TH["muted2"], anchor="e",
                             font=("Microsoft YaHei UI", 8)).grid(row=0, column=1, sticky="e", padx=(4, 0))
        else:
            tk.Label(b, text="暂无商品", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        dv = d.get("darvo")
        b = card("🛒  Darvo 每日特惠", TH["uni2"], row=2, col=1)
        if dv:
            col_head(b, c="市场价")
            cost = f"{dv.get('original')}→{dv.get('sale')}p (-{dv.get('discount')}%)"
            mp = dv.get("market")
            self._vendor_row(b, dv.get("name") or "?", cost,
                             f"{mp}p" if mp else "—",
                             dv.get("judge") or "", dv.get("color") or TH["muted2"])
            tk.Label(b, text=f"剩余 {dv.get('left')}", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 0))
        else:
            tk.Label(b, text="暂无每日特惠", bg=TH["card"], fg=TH["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        # ===== 第四行：虚空商人（Baro）；到货时通栏展示商品表 =====
        baro = d.get("baro")
        if baro:
            if baro["status"] == "已到达":
                b = card(f"🌌  虚空商人（Baro）· 剩余 {baro['left']}", TH["uni1"], row=3, col=0, span=2)
                col_head(b)
                items = list(baro.get("items") or [])

                def _ratio(it):
                    mp = it.get("market")
                    dc = it.get("ducats") or 1
                    return (mp or 0) / max(1, dc)

                items.sort(key=lambda x: -_ratio(x))
                tk.Label(b, text="按「1 杜卡德换多少白金」从高到低排（越靠前越值得买）",
                         bg=TH["card"], fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 1))
                for it in items:
                    cost = f"{it.get('ducats')}杜卡德 + {it.get('credits')}信用"
                    mp = it.get("market")
                    ratio = f"{_ratio(it):.2f}p/杜卡德" if mp else ""
                    self._vendor_row(b, it.get("name") or "?",
                                     cost + (f"（{ratio}）" if ratio else ""),
                                     f"{mp}p" if mp else "—",
                                     it.get("judge") or "", it.get("color") or TH["muted2"])
                if not baro.get("items"):
                    tk.Label(b, text="商品数据暂未刷新（等他到货后再刷）", bg=TH["card"],
                             fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            else:
                b = card(f"🌌  虚空商人（Baro）· {baro['status']}（{baro['left']}后）", TH["uni1"],
                         row=3, col=0, span=2)
                tk.Label(b, text="他还没到，到货后点「刷新商人」看本次商品和值得买的",
                         bg=TH["card"], fg=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        else:
            b = card("🌌  虚空商人（Baro）", TH["uni1"], row=3, col=0, span=2)
            tk.Label(b, text="暂无数据", bg=TH["card"], fg=TH["muted"],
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
            try:
                orders = api.my_orders()
                names = self._id2name()
            except api.AuthError:
                def _exp():
                    self.orders_state.set("登录已过期，请点右上角「登录 / 刷新令牌」")
                    self._refresh_login_state(expired=True)
                self.root.after(0, _exp)
                return
            except Exception as e:
                _msg = str(e)[:80]
                self.root.after(0, lambda: self.orders_state.set(f"获取失败：{_msg}"))
                return
            self.root.after(0, lambda: self._show_orders(orders, names))
        threading.Thread(target=work, daemon=True).start()

    def _show_orders(self, orders, names):
        for w in self.orders_inner.winfo_children():
            w.destroy()
        self._order_rows = []
        self._order_names = names or {}
        if not orders:
            self.orders_state.set("暂无订单")
            try:
                if getattr(self, "watcher", None):
                    self.watcher.update_known([])
            except Exception:
                pass
            return
        self.orders_state.set(f"共 {len(orders)} 个订单")
        try:
            if getattr(self, "watcher", None):
                self.watcher.update_known(orders)
        except Exception:
            pass
        for o in orders:
            row = ttk.Frame(self.orders_inner)
            row.pack(fill="x", pady=1)
            row.columnconfigure(2, weight=1)
            var = tk.BooleanVar(value=False)
            self._order_rows.append((o, var))
            name = names.get(o.get("itemId"), o.get("itemId", "")[:10])
            is_buy_o = o.get("type") == "buy"
            kind = "求购" if is_buy_o else "出售"
            _sub = o.get("subtype")
            _rr = o.get("rank")
            if _sub:
                name = f"{name}（{api.subtype_zh(_sub)}）"
            elif _rr is not None:
                name = f"{name}（{int(_rr)} 级）"
            ttk.Checkbutton(row, variable=var).grid(row=0, column=0, sticky="w", padx=(0, 4))
            ttk.Label(row, text=kind, width=4).grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=name, anchor="w").grid(row=0, column=2, sticky="w")
            ttk.Label(row, text=f"{o.get('platinum')} 白金 × {o.get('quantity')}",
                      width=16, anchor="w").grid(row=0, column=3, sticky="w")
            ttk.Button(row, text="改价", width=5,
                       command=lambda o=o: self._edit_price(o)).grid(row=0, column=4, padx=2)
            if is_buy_o:
                ttk.Button(row, text="已买到", width=6,
                           command=lambda oid=o.get("id"): self._close_order(oid)).grid(row=0, column=5, padx=2)
            else:
                ttk.Button(row, text="已售", width=6,
                           command=lambda o=o: self._sold_dialog(o)).grid(row=0, column=5, padx=2)
            ttk.Button(row, text="删除", width=5,
                       command=lambda oid=o.get("id"): self._del_order(oid)).grid(row=0, column=6, padx=2)

    def _slug_for_item(self, item_id):
        try:
            for v in matcher.load_items().values():
                if v[1] == item_id:
                    return v[0]
        except Exception:
            pass
        return None

    def _price_warn(self, order_type, new, rmin, rmax):
        """价格是否明显偏离市场 → 返回提醒文字 或 None"""
        try:
            if order_type == "sell":
                if rmin and new < max(1, rmin * 0.5):
                    return f"市场最低 {rmin}p，你填的是 {new}p（不到最低价一半）"
                if rmax and new > rmax * 3:
                    return f"市场最高 {rmax}p，你填的是 {new}p（超过最高价 3 倍）"
            else:
                if rmax and new > max(2, rmax * 2):
                    return f"当前最高收价 {rmax}p，你填的是 {new}p（超过 2 倍，会多花白金）"
                if rmin and new < max(1, rmin * 0.3):
                    return f"当前求购最低 {rmin}p，你填的是 {new}p（远低于市场，可能没人卖）"
        except Exception:
            return None
        return None

    def _offer_update_existing(self, old, new_price, verb="上架"):
        """已有一张同物品单 → 问要不要直接改成新价（而不是重复挂一张）"""
        try:
            cur_p = int(old.get("platinum") or 0)
            if cur_p == int(new_price):
                messagebox.showinfo(verb, f"你已有一张 {new_price}p 的同物品{verb}单，无需重复挂。", parent=self.root)
                return
            if not messagebox.askyesno(
                    "已有订单",
                    f"你已有一张{verb}单（{cur_p}p ×{old.get('quantity')}）。\n改成 {new_price}p 吗？",
                    parent=self.root):
                return
        except Exception:
            return

        def work():
            ok, st = api.update_order(old.get("id"), int(new_price))
            def done():
                if not ok and "登录" in str(st):
                    self._refresh_login_state(expired=True)
                config.log.info(f"已有单改价 {old.get('id')}: {cur_p} -> {new_price}: {ok} {str(st)[:40]}")
                self.do_refresh_orders()
                self.status.set(f"已改价：{cur_p} → {new_price}p" if ok else f"改价失败：{st}")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _edit_price(self, o):
        from tkinter import simpledialog
        cur = o.get("platinum")
        new = simpledialog.askinteger("改价", f"当前 {cur} 白金，输入新价格：",
                                      initialvalue=cur, minvalue=1, parent=self.root)
        if not new or new == cur:
            return
        order_type = "buy" if o.get("type") == "buy" else "sell"

        def work():
            ref = None
            try:
                slug = self._slug_for_item(o.get("itemId"))
                if slug:
                    ref = api.price_by_status(slug, o.get("rank"), o.get("subtype"), order_type)
            except Exception:
                ref = None
            self.root.after(0, lambda: self._confirm_edit_price(o, new, ref, order_type))
        threading.Thread(target=work, daemon=True).start()

    def _confirm_edit_price(self, o, new, ref, order_type):
        cur = o.get("platinum")
        try:
            if ref:
                grp = ref.get("ingame") if (ref.get("ingame") or {}).get("n") else (
                    ref.get("online") if (ref.get("online") or {}).get("n") else (ref.get("offline") or {}))
                warn = self._price_warn(order_type, new, (grp or {}).get("min"), (grp or {}).get("max"))
                if warn and not messagebox.askyesno(
                        "价格提醒", f"{warn}。\n确定把 {cur}p 改成 {new}p 吗？", parent=self.root):
                    return
        except Exception:
            pass

        def work():
            ok, st = api.update_order(o.get("id"), new)
            def done():
                if not ok and "登录" in str(st):
                    self._refresh_login_state(expired=True)
                config.log.info(f"改价 {o.get('id')}: {cur} -> {new}: {ok}")
                self.do_refresh_orders()
                if ok:
                    self.status.set(f"改价成功：{cur} → {new} 白金")
                else:
                    self.status.set(f"改价失败：{st}")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _order_brief_name(self, o):
        """订单显示名（物品名 + 等级/品质）"""
        nm = ""
        try:
            nm = (getattr(self, "_order_names", None) or {}).get(o.get("itemId"), "") or o.get("itemId", "")[:10]
            sub = o.get("subtype")
            rr = o.get("rank")
            if sub:
                nm = f"{nm}（{api.subtype_zh(sub)}）"
            elif rr is not None:
                nm = f"{nm}（{int(rr)} 级）"
        except Exception:
            nm = o.get("itemId", "")
        return nm

    def _sold_dialog(self, o):
        """「已售」弹窗：填卖出几个 → 官方 close(quantity) 自动减数量 → 可选自动补货（补回原数量 / 卖完重挂）"""
        try:
            qty = int(o.get("quantity") or 1)
            price = int(o.get("platinum") or 0)
        except Exception:
            qty, price = 1, 0
        if qty < 1:
            return
        name = self._order_brief_name(o)
        win = tk.Toplevel(self.root)
        win.title("已售 · " + name)
        win.configure(bg=TH["bg"])
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text="🧾 已售", bg=TH["bg"], fg=TH["title"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=24, pady=(14, 2))
        tk.Label(win, text=f"{name}\n当前挂单：{price} 白金 × {qty} 个（出售）", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9), justify="left").pack(anchor="w", padx=24)
        row = tk.Frame(win, bg=TH["bg"])
        row.pack(fill="x", padx=24, pady=(12, 2))
        tk.Label(row, text="卖出数量：", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        nvar = tk.StringVar(value="1")
        nent = ttk.Entry(row, textvariable=nvar, width=6)
        nent.pack(side="left", padx=(4, 6))
        tk.Label(row, text=f"（1~{qty} 个）", bg=TH["bg"], fg=TH["faint"],
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Button(row, text="1 个", width=5, command=lambda: nvar.set("1")).pack(side="left", padx=(10, 0))
        ttk.Button(row, text=f"全部 {qty} 个", width=9,
                   command=lambda: nvar.set(str(qty))).pack(side="left", padx=(4, 0))
        rest_var = tk.BooleanVar(value=bool(self.settings.get("sold_auto_restock", True)))
        ttk.Checkbutton(win, text=f"售出后自动补货（挂单数量保持 {qty} 个）", variable=rest_var,
                        style="Opt.TCheckbutton").pack(anchor="w", padx=24, pady=(10, 0))
        tk.Label(win, text="勾选：卖出后自动把挂单数量补回原数量；卖完则自动重新挂一张同价同数量的新单。\n"
                           "不勾：挂单数量自动减少（卖完订单下架）。",
                 bg=TH["bg"], fg=TH["muted"], font=("Microsoft YaHei UI", 8),
                 justify="left", wraplength=472).pack(anchor="w", padx=24, pady=(2, 0))
        stv = tk.StringVar(value="")
        tk.Label(win, textvariable=stv, bg=TH["bg"], fg=TH["danger"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=24, pady=(4, 0))
        brow = tk.Frame(win, bg=TH["bg"])
        brow.pack(fill="x", padx=24, pady=(10, 14))

        def submit(e=None):
            try:
                n = int(str(nvar.get()).strip())
            except Exception:
                stv.set("请输入数字（卖出几个）")
                return "break"
            if n < 1 or n > qty:
                stv.set(f"卖出数量要在 1 ~ {qty} 之间")
                return "break"
            try:
                self.settings["sold_auto_restock"] = bool(rest_var.get())
                config.save_settings(self.settings)
            except Exception:
                pass
            win.destroy()
            self._do_sold(o, n, bool(rest_var.get()))
            return "break"

        ttk.Button(brow, text="确认已售", command=submit, style="Accent.TButton").pack(side="left")
        ttk.Button(brow, text="取消", command=win.destroy).pack(side="left", padx=(8, 0))
        nent.bind("<Return>", submit)
        win.bind("<Escape>", lambda e: win.destroy())
        try:
            nent.focus_set()
            nent.select_range(0, "end")
            win.update_idletasks()
            win.geometry(f"520x{win.winfo_reqheight()}")
        except Exception:
            pass

    def _do_sold(self, o, n, restock):
        """执行已售：close(quantity=n) 自动减数量 → 自动补货（补回数量 / 卖完重挂）→ 记本地成交"""
        oid = o.get("id")
        try:
            qty = int(o.get("quantity") or 1)
            price = int(o.get("platinum") or 0)
        except Exception:
            qty, price = 1, 0
        name = self._order_brief_name(o)
        base_nm = ""
        try:
            base_nm = (getattr(self, "_order_names", None) or {}).get(o.get("itemId"), "") or ""
        except Exception:
            pass
        base_nm = base_nm or name
        left = qty - n
        self.status.set(f"正在记录已售：{name} ×{n} …")
        try:
            config.log.info(f"已售：{name} ×{n}（{price}p/个）｜原挂单 {qty} 个｜自动补货={restock}")
        except Exception:
            pass

        def work():
            # 1) 官方 close(quantity=n)：从挂单里减去 n 个（减到 0 自动移除订单）
            try:
                ok, st = api.close_order(oid, quantity=n)
            except Exception as ex:
                ok, st = False, str(ex)[:60]
            if not ok:
                def fail():
                    self.status.set(f"已售失败：{st}")
                    messagebox.showwarning("已售", f"记录已售失败：{st}", parent=self.root)
                self.root.after(0, fail)
                return
            res = ""
            if restock:
                if left >= 1:
                    ok2, st2 = api.set_order_quantity(oid, qty)       # 数量补回原数量
                    if ok2:
                        res = f"已售 {n} 个（{price}p × {n} = {price * n}p）；挂单数量已自动补回 {qty} 个"
                    else:
                        res = f"已售 {n} 个已记录；自动补货失败（{st2}）—— 挂单现在剩 {left} 个"
                        try:
                            config.log.warning(f"已售自动补货（改数量）失败 {oid}: {st2}")
                        except Exception:
                            pass
                else:
                    # 卖光了 → 自动重新挂一张相同的单（同价、同数量、同等级/品质）
                    try:
                        ok2, r2 = api.create_order(
                            o.get("itemId"), price, qty,
                            rank=o.get("rank"), subtype=o.get("subtype"),
                            per_trade=o.get("perTrade"), order_type=o.get("type") or "sell")
                    except Exception as ex:
                        ok2, r2 = False, str(ex)[:60]
                    if ok2:
                        res = f"已售 {n} 个（{price}p × {n} = {price * n}p）；卖完已自动重新挂单 {qty} 个（新订单 {str(r2)[:8]}）"
                    else:
                        res = f"已售 {n} 个已记录；订单卖完已下架；自动重新挂单失败（{r2}）—— 请到「上架」页手动重挂"
                        try:
                            config.log.warning(f"已售自动重挂失败: {r2}")
                        except Exception:
                            pass
            else:
                if left >= 1:
                    res = f"已售 {n} 个（{price}p × {n} = {price * n}p）；挂单数量 {qty} → {left}"
                else:
                    res = f"已售 {n} 个（{price}p × {n} = {price * n}p）；订单卖完已下架"

            # 2) 记到本地成交记录（今日成交 / 我的销售排行 / 成交记录）
            try:
                rec = dict(o)
                rec["quantity"] = n
                rec["platinum"] = price
                history.record_trade(rec, base_nm)
            except Exception:
                pass
            # 3) 订单消失（卖完）→ 先从 watcher 基线里移除，避免稍后又被当成「订单消失」重复记一笔
            if left < 1:
                try:
                    if getattr(self, "watcher", None):
                        self.watcher.forget(oid)
                except Exception:
                    pass

            def done():
                try:
                    config.log.info(f"已售完成：{res}")
                except Exception:
                    pass
                self.status.set(res)
                self.do_refresh_orders()
                try:
                    self._refresh_watch_tab_if_visible()
                except Exception:
                    pass
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _close_order(self, oid):
        if not messagebox.askyesno("确认", "标记为已完成（已售 / 已买到）？\n订单会下架，无法恢复。",
                                   parent=self.root):
            return
        def work():
            ok, st = api.close_order(oid)
            def done():
                if not ok and "登录" in str(st):
                    self._refresh_login_state(expired=True)
                if ok:
                    try:
                        if getattr(self, "watcher", None):
                            self.watcher.forget(oid)
                    except Exception:
                        pass
                self.do_refresh_orders()
                self.status.set("已标记完成" if ok else f"失败：{st}")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _del_order(self, oid):
        if not messagebox.askyesno("确认删除", "确定删除这个订单吗？\n删除后无法恢复（只能重新挂单）。",
                                   parent=self.root):
            return
        def work():
            ok, st = api.delete_order(oid)
            def done():
                config.log.info(f"删单 {oid}: {ok}")
                if not ok and "登录" in str(st):
                    self._refresh_login_state(expired=True)
                if ok:
                    try:
                        if getattr(self, "watcher", None):
                            self.watcher.forget(oid)
                    except Exception:
                        pass
                self.do_refresh_orders()
                self.status.set("已删除" if ok else f"删除失败：{st}")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    # ---------- 我的订单：批量操作 ----------
    def _orders_selected(self):
        return [o for o, var in getattr(self, "_order_rows", []) if var.get()]

    def _orders_select(self, val):
        for _, var in getattr(self, "_order_rows", []):
            try:
                var.set(bool(val))
            except Exception:
                pass

    def _orders_batch_delete(self):
        sel = self._orders_selected()
        if not sel:
            messagebox.showinfo("批量删除", "先勾选要删除的订单（行首方框）", parent=self.root)
            return
        if not messagebox.askyesno("确认批量删除",
                                   f"确定删除选中的 {len(sel)} 个订单吗？\n删除后无法恢复（只能重新挂单）。",
                                   parent=self.root):
            return
        ids = [o.get("id") for o in sel if o.get("id")]
        self.status.set(f"正在删除 {len(ids)} 个订单…")

        def work():
            ok_n = 0
            for oid in ids:
                try:
                    ok, st = api.delete_order(oid)
                except Exception:
                    ok = False
                if ok:
                    ok_n += 1
                    try:
                        if getattr(self, "watcher", None):
                            self.watcher.forget(oid)
                    except Exception:
                        pass
                time.sleep(0.35)

            def done():
                config.log.info(f"批量删单 {ok_n}/{len(ids)}")
                self.do_refresh_orders()
                self.status.set(f"批量删除完成：成功 {ok_n}/{len(ids)} 个")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _orders_batch_close(self):
        sel = self._orders_selected()
        if not sel:
            messagebox.showinfo("批量完成", "先勾选要标记的订单（行首方框）", parent=self.root)
            return
        if not messagebox.askyesno("确认批量完成",
                                   f"把选中的 {len(sel)} 个订单标记为已完成（已售/已买到）？\n订单会下架，无法恢复。",
                                   parent=self.root):
            return
        ids = [o.get("id") for o in sel if o.get("id")]
        self.status.set(f"正在标记 {len(ids)} 个订单…")

        def work():
            ok_n = 0
            for oid in ids:
                try:
                    ok, st = api.close_order(oid)
                except Exception:
                    ok = False
                if ok:
                    ok_n += 1
                    try:
                        if getattr(self, "watcher", None):
                            self.watcher.forget(oid)
                    except Exception:
                        pass
                time.sleep(0.35)

            def done():
                config.log.info(f"批量完成 {ok_n}/{len(ids)}")
                self.do_refresh_orders()
                self.status.set(f"批量标记完成：成功 {ok_n}/{len(ids)} 个")
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    # ---------- 导出 CSV ----------
    def _export_orders_csv(self):
        rows = getattr(self, "_order_rows", [])
        if not rows:
            messagebox.showinfo("导出", "先刷新「我的订单」再导出", parent=self.root)
            return
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(parent=self.root, title="导出我的订单", defaultextension=".csv",
                                         initialfile=f"我的订单_{time.strftime('%Y%m%d_%H%M')}.csv",
                                         filetypes=[("CSV 文件", "*.csv")])
        if not p:
            return
        try:
            import csv
            names = getattr(self, "_order_names", {}) or {}
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["类型", "物品", "品质/等级", "单价(p)", "数量", "总价(p)", "订单ID"])
                for o, _ in rows:
                    sub = o.get("subtype")
                    rr = o.get("rank")
                    extra = api.subtype_zh(sub) if sub else (f"{int(rr)} 级" if rr is not None else "")
                    w.writerow([("求购" if o.get("type") == "buy" else "出售"),
                                names.get(o.get("itemId"), o.get("itemId", "")),
                                extra, o.get("platinum"), o.get("quantity"),
                                int(o.get("platinum") or 0) * int(o.get("quantity") or 1),
                                o.get("id")])
            self.status.set(f"已导出订单 → {os.path.basename(p)}")
            config.log.info("导出订单 CSV: " + os.path.basename(p))
        except Exception as e:
            messagebox.showerror("导出失败", str(e)[:100], parent=self.root)

    def _export_trades_csv(self):
        trades = history.list_trades(300)
        if not trades:
            messagebox.showinfo("导出", "还没有成交/下架记录", parent=self.root)
            return
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(parent=self.root, title="导出成交记录", defaultextension=".csv",
                                         initialfile=f"成交记录_{time.strftime('%Y%m%d_%H%M')}.csv",
                                         filetypes=[("CSV 文件", "*.csv")])
        if not p:
            return
        try:
            import csv
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["时间", "类型", "物品", "单价(p)", "数量", "合计(p)"])
                for tr in trades:
                    w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(tr.get("ts") or 0))),
                                ("求购" if tr.get("type") == "buy" else "出售"),
                                tr.get("name"), tr.get("price"), tr.get("qty"),
                                int(tr.get("price") or 0) * int(tr.get("qty") or 1)])
            self.status.set(f"已导出成交记录 → {os.path.basename(p)}")
            config.log.info("导出成交 CSV: " + os.path.basename(p))
        except Exception as e:
            messagebox.showerror("导出失败", str(e)[:100], parent=self.root)

    def toggle_auto(self):
        self._auto_seq = getattr(self, "_auto_seq", 0) + 1   # 作废旧定时链，防止重复循环
        self.auto_on = not self.auto_on
        self.auto_btn.config(text="关闭自动跟价" if self.auto_on else "开启自动跟价")
        try:
            self.settings["auto_follow"] = bool(self.auto_on)
            config.save_settings(self.settings)
        except Exception:
            pass
        if self.auto_on:
            self.auto_state.set(f"已开启，每 {self.interval_var.get()}改一次价")
            self.run_auto(self._auto_seq)
        else:
            self.auto_state.set("未开启")
        self._update_tray_title()

    def _auto_resume(self):
        """重启软件后：上次开着自动跟价 → 自动恢复"""
        try:
            if self.settings.get("auto_follow") and not self.auto_on and auth.has_token():
                self._auto_seq = getattr(self, "_auto_seq", 0) + 1
                self.auto_on = True
                self.auto_btn.config(text="关闭自动跟价")
                self.auto_state.set(f"已开启（自动恢复），每 {self.interval_var.get()}改一次价")
                self.run_auto(self._auto_seq)
                config.log.info("自动跟价：已自动恢复")
        except Exception:
            pass

    def run_auto(self, seq=None):
        if seq is None:
            seq = getattr(self, "_auto_seq", 0)
        if not self.auto_on or seq != getattr(self, "_auto_seq", 0):
            return
        def work():
            changed, details, err = 0, [], ""
            try:
                changed, details = api.reprice_all(
                    buy_follow=bool(self.settings.get("auto_follow_buy", False)))
                config.log.info(f"自动跟价：改价 {changed} 个 {details}")
            except api.AuthError:
                err = "登录已过期，先点右上角「登录 / 刷新令牌」"
                config.log.warning("自动跟价跳过：" + err)
            except Exception as e:
                err = str(e)[:70]
                config.log.error(f"自动跟价失败：{e}")

            def show():
                if err:
                    self.auto_state.set(f"{time.strftime('%H:%M:%S')} 跟价失败：{err}")
                    if "登录" in err:
                        self._refresh_login_state(expired=True)
                else:
                    self.auto_state.set(f"{time.strftime('%H:%M:%S')} 改价 {changed} 个")
            self.root.after(0, show)
        threading.Thread(target=work, daemon=True).start()
        try:
            mins = max(2, int(self.interval_var.get().replace(" 分钟", "")))
        except Exception:
            mins = 5
        import random
        delay = mins * 60 * 1000 + random.randint(0, 25000)      # 加 0~25 秒随机抖动
        self.root.after(delay, lambda: self.run_auto(seq))

    def _price_blank(self, tip=""):
        """清空价格/卖单区（遗物查询等只显示百科结果时用）"""
        c = self._price_cells
        c["name"].config(text="—", fg=TH["fg"])
        for k in ("src", "cnt", "min", "avg", "max", "sug", "buy"):
            c[k].config(text="—", fg=TH["fg"])
        c["tip"].config(text=tip)
        for w in self.rank_frame.winfo_children():
            w.destroy()
        for w in self.price_orders_inner.winfo_children():
            w.destroy()

    def _adversary_info(self, name):
        """信条/终幕 武器 → 本周轮换 / 姐妹拍卖 / 不在轮换；不是这类返回 None"""
        try:
            import rotation
        except Exception:
            return None
        t = name or ""
        low = t.lower()
        q = re.sub(r"[\s·\-_]", "", t).lower()
        data = rotation.peek()
        if data:
            for which in ("tenet", "coda"):
                for w in rotation.weapons_sorted(which, data):
                    names = [w.get("zh") or "", w.get("en") or ""]
                    if any(n and (n in t or re.sub(r"[\s·\-_]", "", n).lower() in q) for n in names):
                        return {"kind": "rotation", "which": which, "w": w, "data": data,
                                "zh": w.get("zh"), "en": w.get("en")}
        # 姐妹（信条）武器 → 看 WM 拍卖
        try:
            sw = api.sister_weapons()
            for w in sw:
                zh = api.weapon_name(w, "zh-hans")
                en = api.weapon_name(w, "en")
                if ((zh and (zh in t or zh.replace("·", "") in t.replace("·", "")))
                        or (en and en.lower() in low)):
                    slug = w.get("slug")
                    aucs = api.search_auctions("sister", slug, "price_asc")
                    vis = [a for a in aucs if a.get("visible")]
                    directs = [a for a in vis if a.get("is_direct_sell") and a.get("buyout_price")]
                    ing = [a for a in directs
                           if ((a.get("owner") or {}).get("status") or "").lower() == "ingame"]
                    return {"kind": "sister", "zh": zh, "en": en, "slug": slug, "total": len(vis),
                            "ing_min": min((a["buyout_price"] for a in ing), default=None),
                            "all_min": min((a["buyout_price"] for a in directs), default=None)}
        except Exception:
            pass
        # 是信条/终幕 但本周不在轮换里
        if data and ("终幕" in t or "coda" in low):
            return {"kind": "other", "which": "coda", "data": data, "zh": None}
        if data and ("信条" in t or "tenet" in low):
            return {"kind": "other", "which": "tenet", "data": data, "zh": None}
        return None

    def _render_adversary(self, disp, adv, wit):
        """信条/终幕 武器面板：本周轮换 / 姐妹拍卖 / 不在轮换 + 百科"""
        c = self._price_cells
        c["name"].config(text=f"{disp}（信条/终幕武器）", fg=TH["fg"])
        for k in ("src", "cnt", "min", "avg", "max", "sug", "buy"):
            c[k].config(text="—", fg=TH["fg"])
        c["tip"].config(text="WM 无普通挂单 → 看本周轮换 / 姐妹拍卖 / 获取方式")
        for w in self.rank_frame.winfo_children():
            w.destroy()
        for w in self.price_orders_inner.winfo_children():
            w.destroy()
        try:
            import rotation
        except Exception:
            rotation = None
        kind = adv.get("kind")
        lines = []
        try:
            if kind == "rotation":
                which = adv["which"]
                w = adv["w"]
                data = adv["data"]
                dd = data.get(which) or {}
                left = rotation.remaining_text(dd.get("next") or 0)
                lines = [
                    f"🔫 本周在轮换：{w['element_zh']} {float(w['pct']):g}%",
                    f"商店：{rotation.shop_text(which, data)}",
                    f"剩余：{left}（每 4 天 00:00 UTC 换）",
                ]
                if not data.get("live"):
                    lines.append("⚠ 离线快照，可能已过期；去「玄骸搜索」页点「↻ 刷新轮换」可更新")
            elif kind == "sister":
                lines = ["🔪 姐妹（信条）武器 · WM 拍卖（不是普通挂单）"]
                if adv.get("ing_min") is not None:
                    lines.append(f"游戏中一口价最低：{adv['ing_min']}p")
                if adv.get("all_min") is not None:
                    lines.append(f"全部一口价最低：{adv['all_min']}p")
                lines.append(f"在拍 {adv.get('total', 0)} 条（去「玄骸搜索」页可按元素%/幻纹筛选、联系卖家）")
            elif kind == "other" and rotation is not None:
                which = adv["which"]
                data = adv["data"]
                dd = data.get(which) or {}
                label = rotation.which_label(which)
                left = rotation.remaining_text(dd.get("next") or 0)
                batch = f"第 {dd['batch']} 批" if dd.get("batch") else "当前"
                cur = "、".join(x.get("zh") or x.get("en") or "?" for x in rotation.weapons_sorted(which, data))
                lines = [
                    f"本周不在{label}轮换里（{batch}，剩 {left}）",
                    f"{batch}在卖：{cur}",
                    f"商店：{rotation.shop_text(which, data)}",
                    "去「商人」页看信条/终幕武器轮换（武器 / 元素 / 加成 / 兑换价）",
                ]
        except Exception as e:
            lines = [f"（轮换信息生成失败：{str(e)[:60]}）"]
        for ln in lines:
            ttk.Label(self.price_orders_inner, text=ln, anchor="w",
                      font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=0)
        self._render_wiki(wit)

    def _render_not_tradable(self, disp, it):
        """市场无售单（不可交易）→ 价格区标不可交易，下方显示获取方式"""
        self._last_price_info = None
        try:
            self._set_mode = None
            self.set_btn.config(text="拆卖比价", state="disabled")
        except Exception:
            pass
        c = self._price_cells
        c["name"].config(text=f"{disp}（不可交易）", fg=TH["fg"])
        for k in ("src", "cnt", "min", "avg", "max", "sug", "buy"):
            c[k].config(text="—", fg=TH["fg"])
        c["tip"].config(text="市场无售单 → 下面显示获取方式")
        for w in self.rank_frame.winfo_children():
            w.destroy()
        for w in self.price_orders_inner.winfo_children():
            w.destroy()
        ttk.Label(self.price_orders_inner, text="该物品不能交易 / 市场无售单",
                  foreground=TH["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self._render_wiki(it)

    def do_price(self):
        """统一查询：价格（可交易）+ 百科获取方式；不可交易则只显示获取方式"""
        self._price_rank = None
        name = self.price_entry.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入物品名"); return
        self.status.set("查询中...")

        def work():
            info = None
            err = None
            # 信条·/终幕· 武器：WM 没有普通挂单 → 本周轮换 / 姐妹拍卖 / 百科 专用面板
            if "信条" in name or "终幕" in name or re.search(r'\b(tenet|coda)\b', name, re.I):
                try:
                    adv = self._adversary_info(name)
                except Exception:
                    adv = None
                if adv:
                    wit = None
                    try:
                        _wc = wikilib.search(adv.get("zh") or name, 1)
                        wit = _wc[0] if _wc else None
                    except Exception:
                        wit = None
                    if not adv.get("zh") and wit is not None:
                        adv["zh"] = wikilib.display_name(wit)
                    disp = adv.get("zh") or name
                    self.root.after(0, lambda d=disp, a=adv, x=wit: self._render_adversary(d, a, x))
                    self.root.after(0, lambda n=name: (self._recent_add("recent_price", n),
                                                       self._recent_show(self.price_recent_frame,
                                                                         "recent_price",
                                                                         self._price_from_recent)))
                    self.status.set("完成（信条/终幕武器）")
                    return
            # 百科精确命中且不可交易（如 Excalibur / Gara / Nova Prime 战甲本体）→ 直接展示获取方式
            exact_wiki = None
            try:
                _q = name.strip().lower()
                for _it in wikilib.search(name, 8):
                    if _it.get("is_relic") or _it.get("c") == "Relics":
                        continue
                    if ((_it.get("z") or "").strip().lower() == _q
                            or (_it.get("n") or "").strip().lower() == _q):
                        exact_wiki = _it
                        break
            except Exception:
                exact_wiki = None
            if exact_wiki is not None and not exact_wiki.get("tr"):
                disp = wikilib.display_name(exact_wiki)
                self.root.after(0, lambda d=disp, x=exact_wiki: self._render_not_tradable(d, x))
                self.root.after(0, lambda n=name: (self._recent_add("recent_price", n),
                                                   self._recent_show(self.price_recent_frame,
                                                                     "recent_price",
                                                                     self._price_from_recent)))
                self.status.set("完成（不可交易，显示获取方式）")
                return
            try:
                info = query_price(name)
            except Exception as e:
                err = e
            if info is None:
                # 市场没有 → 查百科（不可交易物品）
                wit = None
                try:
                    _wc = wikilib.search(name, 1)
                    wit = _wc[0] if _wc else None
                except Exception:
                    wit = None
                if wit is not None:
                    disp = wikilib.display_name(wit)
                    self.root.after(0, lambda d=disp, x=wit: self._render_not_tradable(d, x))
                    self.root.after(0, lambda n=name: (self._recent_add("recent_price", n),
                                                       self._recent_show(self.price_recent_frame,
                                                                         "recent_price",
                                                                         self._price_from_recent)))
                    self.status.set("完成（不可交易，显示获取方式）")
                    return
                _msg = str(err)[:120] if err else "没找到这个物品"
                sug = None
                try:
                    sug = matcher.suggest(name, 5)
                except Exception:
                    pass
                self.root.after(0, lambda: self._price_error(f"查询失败：{_msg}", sug))
                self.root.after(0, lambda: self._render_wiki(None))
                self.status.set("失败")
                return
            # ---- 市场有数据 ----
            disp = info["slug"].replace("_", " ").title()
            try:
                m = matcher.resolve_item(name)
                if m:
                    disp = ((m[4] if api.LANG == "en" else m[3]) or m[3] or m[4])
            except Exception:
                pass
            # 多等级物品（mod/赋能）默认只看 0 级；满级或其他等级由用户点选
            ranks = info.get("ranks") or []
            sel_rank = None
            if len(ranks) > 1:
                sel_rank = 0 if 0 in ranks else min(ranks)
                try:
                    info = api.query_price(info["slug"], sel_rank)
                except Exception:
                    pass
                self._price_rank = sel_rank
            else:
                self._price_rank = None
            # 品质/类型（遗物：默认完好；裂罅：未揭示…）
            subs = info.get("subtypes") or []
            sel_sub = info.get("subtype") if len(subs) > 1 else None
            self._price_subtype = sel_sub
            _parts = []
            if sel_rank is not None:
                _parts.append(self._rank_label(sel_rank, max(info.get("ranks") or [0])))
            if sel_sub:
                _parts.append(api.subtype_zh(sel_sub))
            rtxt = ("（" + " · ".join(_parts) + "）") if _parts else ""
            self.root.after(0, lambda ii=info, rr=rtxt: self._render_price_info(disp, ii, rr))
            config.log.info("查价 %s: 低%s" % (info["slug"], info["min_sell"]))
            en = info["slug"].replace("_", " ").title()
            try:
                mm = matcher.resolve_item(name) or matcher._best_for(name)
                if mm:
                    en = mm[4] or en
            except Exception:
                pass
            self.root.after(0, lambda s=info["slug"], e=en, r=sel_rank, ss=sel_sub:
                            self._show_price_orders(s, e, r, ss))
            self.root.after(0, lambda n=name: (self._recent_add("recent_price", n),
                                               self._recent_show(self.price_recent_frame,
                                                                 "recent_price",
                                                                 self._price_from_recent)))
            try:
                if len(ranks) > 1 or len(subs) > 1:
                    self.root.after(0, lambda ii=info, sel=sel_rank, ss=sel_sub:
                                    self._render_rank_buttons(ii, sel, ss))
                else:
                    self.root.after(0, lambda: [w.destroy() for w in self.rank_frame.winfo_children()])
            except Exception:
                pass
            # 百科 + 获取方式
            wit = None
            try:
                _wc = wikilib.search(disp or name, 1)
                if not _wc:
                    _wc = wikilib.search(en, 1)
                wit = _wc[0] if _wc else None
            except Exception:
                wit = None
            self.root.after(0, lambda x=wit: self._render_wiki(x))
            self.status.set("完成")

        threading.Thread(target=work, daemon=True).start()

    def do_list(self):
        name = self.list_item.get().strip()
        price = self.list_price.get().strip()
        qty = self.list_qty.get().strip() or "1"
        is_buy = self.list_side.get() == "求购"
        order_type = "buy" if is_buy else "sell"
        _verb = "求购" if is_buy else "上架"
        if not name or not price:
            messagebox.showwarning("提示", "请填写物品名和价格"); return
        try:
            price_i = int(price)
            qty_i = max(1, int(qty or 1))
        except Exception:
            messagebox.showwarning("提示", "价格/数量要填数字"); return
        # 价格防手滑：和参考区（同一物品/同方向）比，偏差过大先确认
        try:
            _meta = getattr(self, "_list_ref_meta", None)
            _m0 = matcher.resolve_item(name)
            if _m0 and _meta and _meta.get("slug") == _m0[1] and _meta.get("side") == order_type:
                _warn = self._price_warn(order_type, price_i, _meta.get("min"), _meta.get("max"))
                if _warn and not messagebox.askyesno(
                        "价格提醒", f"{_warn}。\n确定按 {price_i}p 发布吗？", parent=self.root):
                    self.status.set("已取消发布（价格没确认）")
                    return
        except Exception:
            pass
        self.status.set(f"正在{_verb}：{name} ...")

        def work():
            m = None
            try:
                m = matcher.resolve_item(name)
            except Exception:
                m = None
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
            # 品质/类型（遗物=完好/强化/无瑕/光辉；裂罅=未揭示/已揭示…）
            subtype = None
            try:
                if m:
                    sts = api.item_subtypes(m[1])
                    if sts:
                        vals = [api.subtype_zh(s) for s in sts]
                        cur = self.list_subtype.get().strip()
                        subtype = sts[vals.index(cur)] if cur in vals else sts[0]
            except Exception:
                subtype = None
            dup = None
            if m and m[2]:
                # 防重复挂单：已有同物品/同类型/同等级/同品质的订单 → 不再重复创建
                existing = None
                try:
                    if auth.has_token():
                        for o in api.my_orders():
                            if (o.get("itemId") == m[2] and o.get("type") == order_type
                                    and o.get("rank") == rk
                                    and (o.get("subtype") or None) == (subtype or None)):
                                existing = o
                                break
                except Exception:
                    existing = None
                if existing is not None:
                    ok = False
                    msg = ""
                    dup = existing
                else:
                    ok, oid = api.create_order(m[2], price_i, qty_i, rk, subtype=subtype,
                                               order_type=order_type)
                    msg = oid
            else:
                ok = False
                try:
                    cands = matcher.resolve_candidates(name, 6)
                except Exception:
                    cands = []
                if cands:
                    msg = "没找到唯一物品，请从联想里选一个完整名字：\n" + "、".join(c[0] for c in cands[:5])
                else:
                    msg = "没找到这个物品，换个写法或从联想候选里选"
            config.log.info(f"手动{_verb} {name} → {(m[1] if m else '?')} type={order_type} subtype={subtype} rank={rk}: ok={ok} msg={str(msg)[:100]}")

            def done():
                try:
                    self.list_submit_btn.config(state="normal")
                except Exception:
                    pass
                if dup is not None:
                    self.status.set(f"你已有一张{_verb}单（{dup.get('platinum')}p ×{dup.get('quantity')}），未重复创建")
                    self._offer_update_existing(dup, price_i, _verb)
                    return
                if not ok and "登录" in str(msg):
                    self._refresh_login_state(expired=True)
                self.status.set(f"{_verb}完成" if ok else f"失败：{msg}")
                messagebox.showinfo(_verb, (f"✅ 已提交{_verb}" if ok else f"❌ {msg}"))
            self.root.after(0, done)
        try:
            self.list_submit_btn.config(state="disabled")
        except Exception:
            pass
        threading.Thread(target=work, daemon=True).start()

    # ---------- 对照表 ----------
    def _build_check_into(self, f):
        tk.Label(f, text="维护一份物品清单（一行一个，可粘贴），然后截图游戏界面 → 自动对照出哪些已入库、哪些未入库",
                 bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10, pady=(8, 2))
        bar = ttk.Frame(f)
        bar.pack(fill="x", padx=10, pady=(2, 4))
        ttk.Button(bar, text="📷 截图识别对照", command=self.do_check_scan,
                   style="Accent.TButton").pack(side="left")
        ttk.Button(bar, text="📁 选图片", command=self.do_check_file).pack(side="left", padx=6)
        ttk.Button(bar, text="📋 从剪贴板", command=self.do_check_clip).pack(side="left")
        ttk.Button(bar, text="清空清单", command=self._check_clear).pack(side="right")
        self.check_state = tk.StringVar(value="")
        tk.Label(bar, textvariable=self.check_state, bg=TH["bg"], fg=TH["muted"],
                 font=("Microsoft YaHei UI", 8)).pack(side="right", padx=10)
        # 清单编辑区
        tk.Label(f, text="对照清单（一行一个物品）", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.check_list = tk.Text(f, height=6, font=("Microsoft YaHei UI", 9),
                                  bg=TH["card"], bd=1, relief="solid", undo=True)
        self.check_list.pack(fill="x", padx=10, pady=(0, 6))
        saved = self.settings.get("checklist") or ""
        if saved:
            self.check_list.insert("1.0", saved)
        self.check_list.bind("<KeyRelease>", lambda e: self._check_save())
        # 结果区
        tk.Label(f, text="对照结果", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.check_result = tk.Text(f, font=("Microsoft YaHei UI", 9),
                                    bg=TH["card"], bd=1, relief="solid", state="disabled")
        self.check_result.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.check_result.tag_config("ok", foreground=TH["ok"])
        self.check_result.tag_config("miss", foreground=TH["danger2"])
        self.check_result.tag_config("head", foreground=TH["fg"],
                                     font=("Microsoft YaHei UI", 10, "bold"))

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
        matched = [it for it in items if not it.get("unmatched")]
        unmatched = [it for it in items if it.get("unmatched")]
        if unmatched:
            msg = (msg or "") + f"；另有 {len(unmatched)} 行没对上物品"
        names = []
        for it in matched:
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
                mark = "?" if it.get("unmatched") else "✓"
                self.check_result.insert("end", f"  {mark} {it.get('name')}  "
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
        ttk.Label(f, text="① 打开游戏并停留在仓库/背包界面\n② 点下面的按钮，自动截图识别物品、查价、批量上架\n③ 框选时把整个物品区域都框进去；识别到的文字全部会列出来，没对上的也会显示原文").pack(anchor="w", padx=10, pady=8)
        self.shot_btn = ttk.Button(f, text="截图识别 + 批量上架", command=self.do_shot, style="Accent.TButton")
        self.shot_btn.pack(pady=(8, 2))
        row = ttk.Frame(f)
        row.pack(pady=(0, 6))
        ttk.Button(row, text="📁 选图片识别", command=self.do_shot_file).pack(side="left", padx=4)
        ttk.Button(row, text="📋 从剪贴板识别", command=self.do_shot_clip).pack(side="left", padx=4)
        tk.Label(f, text="也可以直接选本地截图 / 剪贴板图片（先在游戏里截图）", bg=TH["bg"],
                 fg=TH["muted"], font=("Microsoft YaHei UI", 8)).pack()
        tk.Label(f, text="识别结果", bg=TH["bg"], fg=TH["fg2"],
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10)
        self.shot_result = tk.Text(f, height=13, font=("Microsoft YaHei UI", 10), state="disabled",
                                   bg=TH["card"], bd=1, relief="solid")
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
        matched = [it for it in items if not it.get("unmatched")]
        unmatched = [it for it in items if it.get("unmatched")]
        if not matched and not unmatched:
            self._set_shot("没识别到文字。请确认：① 框选区域包含物品名 ② 截图清晰 ③ 点「重新框选」再试一次")
            self.status.set("没识别到文字")
            return
        # 主窗口结果区：把识别到的文字全列出来（含没对上的原文）
        buf = [msg]
        if matched:
            buf.append("")
            buf.append("识别到的物品：")
            for it in matched:
                p = f"  最低 {it.get('min_sell')}p" if it.get("min_sell") is not None else ""
                buf.append(f"  ✓ {it['name']}（{int((it.get('conf') or 0) * 100)}%）{p}")
        if unmatched:
            buf.append("")
            buf.append("没对上物品的行（OCR 原文；核对后可手动上架，或换更清晰截图重试）：")
            for it in unmatched:
                sug = "、".join(it.get("suggest") or [])
                buf.append(f"  ? {it['line']}" + (f"   →   可能是：{sug}" if sug else ""))
        self._set_shot("\n".join(buf))
        self.status.set(msg)
        win = tk.Toplevel(self.root)
        win.title("核对价格并上架")
        win.geometry("820x600")
        win.attributes('-topmost', True)
        ttk.Label(win, text="勾选要上架的物品；上架价默认 = 市场最低价，可直接改，也可用下方按钮批量调价"
                            "（没对上物品的行不会上架，原文在列表下方）").pack(anchor="w", padx=10, pady=6)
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
        def _disp(it):
            subs = it.get("subtypes") or []
            if it.get("subtype") and len(subs) > 1:
                return f"{it['name']}（{api.subtype_zh(it['subtype'])}）"
            if it.get("rank") is not None:
                return f"{it['name']}（{int(it['rank'])} 级）"
            return it["name"]
        for i, it in enumerate(matched, 1):
            var = tk.BooleanVar(value=True)
            price_var = tk.StringVar(value=str(it.get("suggest") or ""))
            ttk.Checkbutton(inner, variable=var).grid(row=i, column=0, sticky="w")
            ttk.Label(inner, text=_disp(it), width=26).grid(row=i, column=1, sticky="w")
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
                      foreground=TH["muted"]).grid(row=i, column=9, sticky="w")
            rows.append((it, var, price_var))

        # 未匹配的行（识别到了文字但没对上物品）：列出来供核对，不会自动上架
        if unmatched:
            r0 = len(matched) + 2
            tk.Label(inner,
                     text=f"以下 {len(unmatched)} 行识别到了文字，但没对上物品（不会上架；可复制原文手动处理，或换更清晰截图/重新框选重试）",
                     fg=TH["accent_dim"], font=("Microsoft YaHei UI", 9, "bold")).grid(
                row=r0, column=0, columnspan=10, sticky="w", pady=(10, 2))
            for k, u in enumerate(unmatched, 1):
                rr = r0 + k
                ttk.Label(inner, text="—", width=3).grid(row=rr, column=0, sticky="w")
                ttk.Label(inner, text=u["line"][:44], width=44, foreground=TH["muted2"]).grid(
                    row=rr, column=1, columnspan=4, sticky="w")
                sug = "、".join(u.get("suggest") or [])
                ttk.Label(inner, text=("可能是：" + sug) if sug else "可手动处理",
                          foreground=TH["muted"]).grid(row=rr, column=5, columnspan=5, sticky="w")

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
                        f"正在上架 {i}/{len(chosen)}：{_disp(it)} @ {price} 白金"))
                    rk = it.get("rank")
                    ok, _ = api.create_order(it["item_id"], price, 1, rk,
                                             subtype=it.get("subtype"))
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
    # 单实例：已经有一个在跑就不再开第二个（否则自动跟价 / 在线状态守护会双开打架）
    _mutex = None
    try:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _mutex = _k32.CreateMutexW(None, False, "Local\\WFAssistant_SingleInstance_v1")
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            try:
                ctypes.windll.user32.MessageBoxTimeoutW(
                    None,
                    "WF-Assistant 已经在运行了。\n请看一下任务栏里已有的窗口，不要重复打开（双开会导致自动跟价重复改价）。",
                    "WF-Assistant", 0x40, 0, 8000)
            except Exception:
                pass
            sys.exit(0)
    except SystemExit:
        raise
    except Exception:
        _mutex = None
    # 给本次解包目录写「归属标记」：以后异常退出留下的 _MEI 目录，下次启动能认出并自动清掉
    try:
        if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
            with open(os.path.join(sys._MEIPASS, "_wf_mei_owner.txt"), "w", encoding="utf-8") as _mf:
                _mf.write(f"WF-Assistant {config.VERSION} pid={os.getpid()}")
    except Exception:
        pass
    root = tk.Tk()
    app = App(root)
    if "--minimized" in sys.argv:          # 开机自启：直接进托盘，不弹窗口
        app._started_minimized = True
        try:
            root.withdraw()
        except Exception:
            pass
    root.mainloop()
    # 兜底：即使还有非守护线程/托盘线程没收干净，也确保进程立刻退出（不留残留进程）
    try:
        config.log.info("应用已退出")
    except Exception:
        pass
    try:
        os._exit(0)
    except Exception:
        pass
