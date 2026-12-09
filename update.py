# -*- coding: utf-8 -*-
"""检查 GitHub 新版本（需在 config.REPO 填仓库名）"""
import requests
import config


def _ver_tuple(s):
    """'1.2.3' -> (1, 2, 3)，容错处理"""
    out = []
    for part in str(s or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:4])


def check_latest():
    """返回比本地更新的版本号字符串，或 None"""
    repo = getattr(config, "REPO", None)
    if not repo:
        return None
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=8)
        if r.status_code == 200:
            tag = (r.json().get("tag_name") or "").lstrip("v").strip()
            if tag and _ver_tuple(tag) > _ver_tuple(config.VERSION):
                return tag
    except Exception:
        pass
    return None
