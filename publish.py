# -*- coding: utf-8 -*-
"""一键发布到 GitHub（无需安装 git）

用法：
    1. 运行本脚本（双击 一键发布.bat 也可以）
    2. 粘贴 GitHub token（https://github.com/settings/tokens/new 生成，勾选 repo + workflow）
    3. 等它跑完，会打印发布地址

脚本会：创建仓库 → 上传全部源码 → 创建 v1.0.0 Release → 上传 exe/安装包 → 生成校验文件
"""
import base64
import getpass
import hashlib
import json
import os
import sys

try:
    import requests
except ImportError:
    print("缺少 requests，请先 pip install requests")
    sys.exit(1)

REPO_NAME = "wf-assistant"
VERSION = "1.0.0"
TAG = f"v{VERSION}"
DESCRIPTION = "Warframe 市场交易助手 · 查价/上架/自动跟价/紫卡分析/世界状态/商人"
API = "https://api.github.com"
ROOT = os.path.dirname(os.path.abspath(__file__))

SKIP_DIRS = {".git", "build", "dist", "__pycache__", ".idea", ".vscode", ".pytest_cache"}
SKIP_FILES = {"items_cache.json", "token.json", "WF-Assistant.spec", "一键发布.bat"}


def hdr(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def collect_files():
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = os.path.relpath(dirpath, ROOT)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        if any(p in SKIP_DIRS for p in parts):
            continue
        for fn in filenames:
            if fn in SKIP_FILES:
                continue
            if fn.endswith((".pyc", ".log", ".exe")) or fn.startswith("_"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
            files.append((full, rel))
    return files


def create_repo(h, user):
    r = requests.get(f"{API}/repos/{user}/{REPO_NAME}", headers=h, timeout=20)
    if r.status_code == 200:
        print(f"仓库已存在：https://github.com/{user}/{REPO_NAME}")
        return True
    r = requests.post(f"{API}/user/repos", headers=h, timeout=30, json={
        "name": REPO_NAME, "description": DESCRIPTION,
        "private": False, "auto_init": False,
    })
    if r.status_code == 201:
        print(f"仓库已创建：https://github.com/{user}/{REPO_NAME}")
        return True
    print("建仓库失败：", r.status_code, r.text[:300])
    return False


def ensure_initial_commit(h, user):
    """空仓库必须先有初始提交，否则创建 blob 会报 409"""
    r = requests.get(f"{API}/repos/{user}/{REPO_NAME}/contents/README.md",
                     headers=h, timeout=20)
    if r.status_code == 200:
        return True
    content = base64.b64encode(b"# wf-assistant\n").decode()
    r = requests.put(f"{API}/repos/{user}/{REPO_NAME}/contents/README.md", headers=h,
                     json={"message": "初始化仓库", "content": content}, timeout=30)
    if r.status_code in (200, 201):
        print("已创建初始提交")
        return True
    print("初始化仓库失败：", r.status_code, r.text[:200])
    return False


def upload_code(h, user, files):
    print(f"上传 {len(files)} 个文件…")
    tree = []
    for i, (full, rel) in enumerate(files, 1):
        with open(full, "rb") as fp:
            content = base64.b64encode(fp.read()).decode()
        r = requests.post(f"{API}/repos/{user}/{REPO_NAME}/git/blobs", headers=h,
                          json={"content": content, "encoding": "base64"}, timeout=120)
        if r.status_code not in (200, 201):
            print(f"  失败 {rel}: {r.status_code} {r.text[:150]}")
            return None
        tree.append({"path": rel, "mode": "100644", "type": "blob",
                     "sha": r.json()["sha"]})
        if i % 10 == 0:
            print(f"  {i}/{len(files)}")
    r = requests.post(f"{API}/repos/{user}/{REPO_NAME}/git/trees", headers=h,
                      json={"tree": tree}, timeout=120)
    if r.status_code not in (200, 201):
        print("创建目录树失败：", r.text[:300])
        return None
    tree_sha = r.json()["sha"]

    r = requests.post(f"{API}/repos/{user}/{REPO_NAME}/git/commits", headers=h,
                      json={"message": f"初始提交：WF-Assistant {TAG}",
                            "tree": tree_sha, "parents": []}, timeout=60)
    if r.status_code not in (200, 201):
        print("提交失败：", r.text[:300])
        return None
    commit_sha = r.json()["sha"]

    r = requests.post(f"{API}/repos/{user}/{REPO_NAME}/git/refs", headers=h,
                      json={"ref": "refs/heads/main", "sha": commit_sha}, timeout=60)
    if r.status_code not in (200, 201):
        r = requests.patch(f"{API}/repos/{user}/{REPO_NAME}/git/refs/heads/main",
                           headers=h, json={"sha": commit_sha, "force": True},
                           timeout=60)
        if r.status_code not in (200, 201):
            print("更新分支失败：", r.text[:300])
            return None
    print("代码已上传 ✅")
    return commit_sha


def release_body(user):
    return f"""## 下载

- **安装版（推荐）**：`WF-Assistant-Setup-{VERSION}.exe`（自动创建快捷方式，可卸载）
- **绿色版**：`WF-Assistant.exe`（免安装，双击运行）

## 说明

- 首次使用需在工具内点「登录 / 刷新令牌」授权一次 warframe.market
- 完全免费开源，官方唯一发布渠道为本仓库 Releases
- 下载后可用 `SHA256SUMS.txt` 校验文件完整性（防篡改）

## 功能

查价 · 手动/截图批量上架 · 自动跟价 · 我的订单 · 在线状态
紫卡搜索（3正1负筛选）· 玄骸搜索 · 紫卡截图分析（推荐售价）· 世界状态 · 资料库 · 商人

详见 [README](https://github.com/{{user}}/{REPO_NAME}#readme)
"""


def make_release(h, user, assets):
    body = release_body(user)
    r = requests.post(f"{API}/repos/{user}/{REPO_NAME}/releases", headers=h, timeout=30,
                      json={"tag_name": TAG, "name": f"WF-Assistant {TAG}",
                            "body": body, "draft": False, "prerelease": False})
    if r.status_code == 201:
        rel = r.json()
        print(f"Release 已创建：{rel['html_url']}")
    elif r.status_code == 422:
        rel = requests.get(f"{API}/repos/{user}/{REPO_NAME}/releases/tags/{TAG}",
                           headers=h, timeout=20).json()
        print(f"Release 已存在：{rel.get('html_url')}")
    else:
        print("创建 Release 失败：", r.status_code, r.text[:300])
        return None

    upload_url = rel["upload_url"].split("{")[0]
    for path in assets:
        name = os.path.basename(path)
        size = os.path.getsize(path)
        print(f"上传 {name}（{size // 1024 // 1024} MB）…")
        with open(path, "rb") as fp:
            rr = requests.post(upload_url, headers={**h,
                              "Content-Type": "application/octet-stream"},
                              params={"name": name}, data=fp,
                              timeout=1800)
        if rr.status_code in (200, 201):
            print(f"  ✅ {name}")
        else:
            print(f"  ❌ {name}: {rr.status_code} {rr.text[:200]}")
    return rel


def write_checksums():
    dist = os.path.join(ROOT, "dist")
    if not os.path.isdir(dist):
        return None
    lines = []
    for fn in sorted(os.listdir(dist)):
        if fn.lower().endswith(".exe"):
            p = os.path.join(dist, fn)
            h = hashlib.sha256(open(p, "rb").read()).hexdigest().upper()
            lines.append(f"{h}  {fn}")
    if not lines:
        return None
    path = os.path.join(dist, "SHA256SUMS.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("已生成 SHA256SUMS.txt")
    return path


def main():
    if sys.platform != "win32":
        pass
    token = ""
    # 优先读环境变量，方便自动化
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("=" * 60)
        print("  一键发布到 GitHub")
        print("=" * 60)
        print()
        print("需要你的 GitHub token（只用于这次发布，用完可删）：")
        print("  1. 打开 https://github.com/settings/tokens/new")
        print("  2. Note 填 wf-assistant，Expiration 选 30 days")
        print("  3. 勾选 repo 和 workflow")
        print("  4. 点 Generate token，复制 ghp_ 开头那串")
        print()
        token = getpass.getpass("请粘贴 token（输入时不显示）：").strip()
    if not token:
        print("没有输入 token，退出")
        return

    h = hdr(token)
    r = requests.get(f"{API}/user", headers=h, timeout=20)
    if r.status_code != 200:
        print("token 无效或没权限：", r.status_code, r.text[:200])
        return
    user = r.json()["login"]
    print(f"登录成功：{user}\n")

    if not create_repo(h, user):
        return
    if not ensure_initial_commit(h, user):
        return
    files = collect_files()
    if not files:
        print("没有可上传的文件")
        return
    if not upload_code(h, user, files):
        return

    checks = write_checksums()
    assets = []
    dist = os.path.join(ROOT, "dist")
    if os.path.isdir(dist):
        for fn in sorted(os.listdir(dist)):
            if fn.lower().endswith(".exe"):
                assets.append(os.path.join(dist, fn))
    if checks:
        assets.append(checks)
    if assets:
        make_release(h, user, assets)
    else:
        print("\n本地没有 dist 里的 exe，跳过 Release。")
        print("你可以推 tag 让 GitHub Actions 自动打包（见 .github/workflows/build.yml）")

    print()
    print("=" * 60)
    print(f"完成！仓库地址：https://github.com/{user}/{REPO_NAME}")
    print(f"下载地址：https://github.com/{user}/{REPO_NAME}/releases")
    print("=" * 60)


if __name__ == "__main__":
    main()
