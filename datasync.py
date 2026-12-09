# -*- coding: utf-8 -*-
"""数据更新：从官方公开导出同步中文名（多源：GitHub raw / jsDelivr 镜像）"""
import json
import os
import sys
import time

import requests

FILES = [
    "ExportCustoms_zh.json", "ExportDrones_zh.json", "ExportFlavour_zh.json",
    "ExportFusionBundles_zh.json", "ExportGear_zh.json", "ExportKeys_zh.json",
    "ExportRegions_zh.json", "ExportRelicArcane_zh.json", "ExportResources_zh.json",
    "ExportSentinels_zh.json", "ExportSortieRewards_zh.json", "ExportUpgrades_zh.json",
    "ExportWarframes_zh.json", "ExportWeapons_zh.json",
]

UA = {"User-Agent": "WF-Assistant/1.1 (+https://github.com/wyz770928792/wf-assistant)"}


def _sources(fn):
    yield "https://raw.githubusercontent.com/calamity-inc/warframe-public-export/senpai/" + fn
    yield "https://cdn.jsdelivr.net/gh/calamity-inc/warframe-public-export@senpai/" + fn
    yield "https://fastly.jsdelivr.net/gh/calamity-inc/warframe-public-export@senpai/" + fn
    yield "https://gcore.jsdelivr.net/gh/calamity-inc/warframe-public-export@senpai/" + fn


def update_dir():
    """更新后的数据存这里（优先于程序自带的 data_zh.json）"""
    d = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "WF助手")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def cached_zh_path():
    return os.path.join(update_dir(), "data_zh.json")


def update_zh(progress=None, timeout=12, deadline=240):
    """下载并合并官方中文名。返回 (条数, 成功文件数, 失败文件数)"""
    out = {}
    okf, badf = 0, 0
    total = len(FILES)
    started = time.time()
    for idx, fn in enumerate(FILES, 1):
        if time.time() - started > deadline:
            if progress:
                progress(f"超时停止（已完成 {okf}/{total} 个文件）")
            break
        raw = None
        for src in _sources(fn):
            try:
                r = requests.get(src, timeout=timeout, headers=UA)
                if r.status_code == 200 and len(r.content) > 200:
                    raw = r.content
                    break
            except Exception:
                continue
        if raw is None:
            badf += 1
            if idx == 1:
                if progress:
                    progress("下载失败：网络不通（国内可先开 VPN，或稍后再试）")
                return 0, okf, badf
            if progress:
                progress(f"({idx}/{total}) 下载失败：{fn}")
            continue
        try:
            d = json.loads(raw.decode("utf-8", "ignore"))
            for _cat, items in d.items():
                if not isinstance(items, list):
                    continue
                for it in items:
                    if isinstance(it, dict) and it.get("uniqueName") and it.get("name"):
                        out[it["uniqueName"]] = it["name"]
            okf += 1
            if progress:
                progress(f"({idx}/{total}) 已更新 {fn}")
        except Exception:
            badf += 1
            if progress:
                progress(f"({idx}/{total}) 解析失败：{fn}")
    if not out:
        return 0, okf, badf
    try:
        path = cached_zh_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        if progress:
            progress(f"完成：{len(out)} 条中文名已保存")
    except Exception as e:
        if progress:
            progress(f"保存失败：{e}")
    return len(out), okf, badf


def update_all(progress=None):
    """更新中文名 + WM 物品表缓存"""
    n, okf, badf = update_zh(progress)
    try:
        import match
        match.load_items(force=True)
        if progress:
            progress(f"物品表已刷新（{len(match.load_items())} 条）")
    except Exception as e:
        if progress:
            progress(f"物品表刷新失败：{str(e)[:60]}")
    return n, okf, badf
