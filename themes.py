# -*- coding: utf-8 -*-
"""界面主题：4 套暗色 · 素色配色（设置 → 主题配色 里切换，重启生效）

每套主题是一组「角色 → 颜色」；app.py 里所有颜色都走 theme token。
新增主题：在 THEMES 里加一项（必须包含下面的全部 token），并把 key 加进 THEME_ORDER。
"""
import os
import json

THEME_ORDER = ["amber", "cobalt", "kuva", "verdant"]
DEFAULT_THEME = "amber"

THEMES = {
    "amber": {
        "label": "暖棕 · 琥珀", "emoji": "🟠", "desc": "默认 · 暖金",
        "colors": {
            "bg": "#1c1814", "card": "#262019", "card2": "#221d18", "hover": "#221c16",
            "subtle": "#2a231c", "line": "#2f2820", "elev": "#302820",
            "border": "#3a3027", "border2": "#3d342a", "btn_border": "#443a2e",
            "border3": "#4a3f33", "sel": "#4a3a28", "border_hover": "#5a4a38",
            "accent_border": "#7a5c36", "accent_border_hi": "#8a6a42",
            "accent_deep": "#7a5226", "field_disabled": "#1f1a15",
            "fg": "#eadfce", "fg2": "#d6c9b6", "fg3": "#c8b9a4",
            "muted": "#9c8d7a", "muted2": "#b3a592", "faint": "#7a6e5e",
            "faint2": "#a3937f", "faint3": "#b8a78f",
            "title": "#f2e7d6", "brand": "#eec379", "brand2": "#c9a56a",
            "accent": "#e3a85c", "accent_hi": "#f2c47c", "accent_mid": "#e9b66b",
            "accent_soft": "#dba566", "accent_dim": "#e0a35c", "accent2": "#d9a55c",
            "sel_fg": "#f8f0e4",
            "danger": "#ef9f8e", "danger2": "#e58e7e", "danger3": "#f0b3a6", "danger4": "#ff7a6a",
            "ok": "#8fbf7f", "ok2": "#8fc98a", "warn": "#eab55f",
            "uni1": "#c7a0e8", "uni2": "#7cb8bd", "uni3": "#d8ae68",
        },
    },
    "cobalt": {
        "label": "深空 · 钴蓝", "emoji": "🌌", "desc": "冷蓝 · 星海",
        "colors": {
            "bg": "#10151c", "card": "#18202a", "card2": "#151b24", "hover": "#1a222e",
            "subtle": "#1e2835", "line": "#222e3c", "elev": "#26333f",
            "border": "#2b394b", "border2": "#2e3d50", "btn_border": "#35475c",
            "border3": "#3c5068", "sel": "#273c54", "border_hover": "#46607f",
            "accent_border": "#3f6f9c", "accent_border_hi": "#4e84b5",
            "accent_deep": "#2b4c70", "field_disabled": "#0e1218",
            "fg": "#dde7f3", "fg2": "#c5d4e4", "fg3": "#b5c5d7",
            "muted": "#8798ad", "muted2": "#a2b3c7", "faint": "#66798f",
            "faint2": "#8d9fb5", "faint3": "#95a8bd",
            "title": "#e9f2fc", "brand": "#9fc8ee", "brand2": "#8bb0d0",
            "accent": "#7fb6e8", "accent_hi": "#a9d2f5", "accent_mid": "#93c4ee",
            "accent_soft": "#7fb0dc", "accent_dim": "#86b8e2", "accent2": "#8abfe8",
            "sel_fg": "#eaf3fb",
            "danger": "#ef9f9e", "danger2": "#e58e8e", "danger3": "#f0b3b3", "danger4": "#ff7a7a",
            "ok": "#8cc79a", "ok2": "#8fd0a0", "warn": "#e8c47f",
            "uni1": "#c0a8e8", "uni2": "#7cc3cf", "uni3": "#e0c37f",
        },
    },
    "kuva": {
        "label": "赤毒 · 绯红", "emoji": "🩸", "desc": "炽红 · 余烬",
        "colors": {
            "bg": "#1a1214", "card": "#251a1c", "card2": "#211618", "hover": "#281b1e",
            "subtle": "#301f22", "line": "#342327", "elev": "#3b272b",
            "border": "#432a2e", "border2": "#482d32", "btn_border": "#54353a",
            "border3": "#5c3b40", "sel": "#58313b", "border_hover": "#714348",
            "accent_border": "#8a4b40", "accent_border_hi": "#a35848",
            "accent_deep": "#6e2f2c", "field_disabled": "#171012",
            "fg": "#f2e2da", "fg2": "#e2cdc3", "fg3": "#d6c1b7",
            "muted": "#a88e85", "muted2": "#c1a99e", "faint": "#836d65",
            "faint2": "#a38d83", "faint3": "#b69e94",
            "title": "#f8eae2", "brand": "#f2b38a", "brand2": "#d19d7e",
            "accent": "#ea9a6c", "accent_hi": "#f6b98a", "accent_mid": "#f0a97e",
            "accent_soft": "#e29672", "accent_dim": "#e79870", "accent2": "#e69e78",
            "sel_fg": "#fbefe9",
            "danger": "#ff9a85", "danger2": "#f58a76", "danger3": "#f7b0a0", "danger4": "#ff6a5a",
            "ok": "#9cc78f", "ok2": "#98d09a", "warn": "#f0c070",
            "uni1": "#d0a3e0", "uni2": "#82c2c4", "uni3": "#e0b978",
        },
    },
    "verdant": {
        "label": "翡翠 · 青绿", "emoji": "🌿", "desc": "青绿 · 奥罗金",
        "colors": {
            "bg": "#0f1714", "card": "#16221c", "card2": "#131c18", "hover": "#18261f",
            "subtle": "#1d2c25", "line": "#20312a", "elev": "#253a31",
            "border": "#2b4138", "border2": "#2e473d", "btn_border": "#37564a",
            "border3": "#3e6052", "sel": "#26483b", "border_hover": "#47705f",
            "accent_border": "#4f8a6e", "accent_border_hi": "#5fa282",
            "accent_deep": "#2e5a45", "field_disabled": "#0c1310",
            "fg": "#e0efe5", "fg2": "#cbe1d2", "fg3": "#b9d1c1",
            "muted": "#8ba998", "muted2": "#a7c1b1", "faint": "#6d8779",
            "faint2": "#8ca797", "faint3": "#9db9a8",
            "title": "#e9f7ed", "brand": "#a8e0b8", "brand2": "#8fc7a2",
            "accent": "#90d0a9", "accent_hi": "#b9eac9", "accent_mid": "#a6dfbb",
            "accent_soft": "#8ec9a2", "accent_dim": "#93d2a9", "accent2": "#97d5ae",
            "sel_fg": "#eefaf1",
            "danger": "#ef9f8e", "danger2": "#e58e7e", "danger3": "#f0b3a6", "danger4": "#ff7a6a",
            "ok": "#8fd09a", "ok2": "#98dca6", "warn": "#ecd07e",
            "uni1": "#c7b3e8", "uni2": "#7fc9c0", "uni3": "#e2c985",
        },
    },
}


def _config_dir():
    return os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")


def current_key():
    """读取当前主题 key（config.json 的 ui_theme；没有/无效 → 默认暖棕）"""
    try:
        with open(os.path.join(_config_dir(), "config.json"), encoding="utf-8") as f:
            d = json.load(f)
        k = (d or {}).get("ui_theme") or DEFAULT_THEME
        if k in THEMES:
            return k
    except Exception:
        pass
    return DEFAULT_THEME


def palette(key=None):
    """返回主题颜色字典（拷贝）"""
    k = key or current_key()
    return dict(THEMES.get(k, THEMES[DEFAULT_THEME])["colors"])


def theme_info(key=None):
    k = key or current_key()
    return THEMES.get(k, THEMES[DEFAULT_THEME])
