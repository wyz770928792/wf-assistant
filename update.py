# -*- coding: utf-8 -*-
"""检查 GitHub 新版本（需在 config.REPO 填仓库名）"""
import requests
import config


def check_latest():
    """返回新版本号字符串，或 None"""
    repo = getattr(config, "REPO", None)
    if not repo:
        return None
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=8)
        if r.status_code == 200:
            tag = (r.json().get("tag_name") or "").lstrip("v")
            if tag and tag != config.VERSION:
                return tag
    except Exception:
        pass
    return None
