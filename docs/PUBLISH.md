# 发布与防盗版指南

## 一、首次上传 GitHub（一次性）

### 1. 装工具（二选一）
- **推荐**：[GitHub Desktop](https://desktop.github.com/)（图形界面，不用命令行）
- 或者装 Git：https://git-scm.com/download/win

### 2. 在 GitHub 建仓库
1. 打开 https://github.com/new
2. Repository name 填 `wf-assistant`
3. 选 **Public**（公开）
4. **不要**勾选 Add a README（我们已经有）
5. 点 Create repository

### 3. 上传代码
**用 GitHub Desktop：**
1. File → Add local repository → 选 `C:\Users\77092\WF助手`
2. 提示“不是仓库”时点 **create a repository**
3. 左边填一句说明（比如 `初始提交`），点 **Commit to main**
4. 点右上 **Publish repository** → 取消勾选 Keep this code private → Publish

**用命令行：**
```bash
cd C:\Users\77092\WF助手
git init
git add .
git commit -m "初始提交"
git branch -M main
git remote add origin https://github.com/你的用户名/wf-assistant.git
git push -u origin main
```

### 4. 替换占位符
把这两个文件里的占位符换成你的信息：
- `LICENSE`：`<YOUR_GITHUB_NAME>`、`<YOUR_GITHUB_REPO>`
- `installer/wf_assistant.iss`：`<YOUR_GITHUB_NAME>`、`<YOUR_REPO>`
- `config.py`：`REPO = "你的用户名/wf-assistant"`（用于检查更新）

---

## 二、发布新版本（以后每次）

1. 改代码、改 `config.py` 里的 `VERSION`（比如 1.0.1）
2. 提交并推送
3. 打版本标签（GitHub Desktop：Repository → 打 tag；或命令行）：
```bash
git tag v1.0.1
git push origin v1.0.1
```
4. 等 5-10 分钟，GitHub 的 **Actions** 会自动：
   - 打包 `WF-Assistant.exe`（绿色版）
   - 生成 `WF-Assistant-Setup-1.0.1.exe`（安装版）
   - 发布到 **Releases** 页面
5. 打开仓库 → Releases → 下载并检查

---

## 三、怎么保证“我是唯一官方源头”

### 法律层面（这才是真正的保护）
1. **著作权自动归你**：代码是你写的，版权天然归你，不需要注册。
2. **许可证锁定**：本项目用 **GPL-3.0**，别人可以改、可以分发，但必须：
   - 同样以 GPL-3.0 开源；
   - 保留你的著作权声明和仓库链接；
   - 不得声称他的改版是官方原版。
   （如果他们闭源盗用或去掉你的名字，属于违反许可证 → 可发 DMCA 下架。）
3. **不要用 MIT**：MIT 允许别人改完闭源商用，不推荐；GPL 才能“逼”衍生版开源署你名。

### 技术层面（只能做到这些）
- ⚠️ Python 打包的 exe **无法真正防破解**——懂技术的人能解开。所以别指望技术加密，靠法律和渠道。
- **官方标识**：只从你的仓库 Releases 发布，页面写清楚“唯一官方渠道”。
- **文件哈希**：Releases 里附上 exe 的 SHA256，用户可核对（GitHub Actions 可自动生成）。
- **代码签名证书**（可选、收费）：买一张 OV/EV 证书给 exe 签名，Windows 弹窗会显示你的名字，别人假冒会被系统警告。便宜的一年几百元，个人项目非必需。
- **水印**：工具内显示作者/仓库（已在「分享」弹窗显示官方渠道）。

### 发现盗版怎么办
1. GitHub 上别人 fork 后去掉你的名字 → 发 **DMCA 投诉**（GitHub 有专门表单）
2. 网盘/群里流传改版 → 在群里公告官方下载地址，提醒核对哈希
3. 恶意篡改版 → 收集证据（截图、链接）后投诉

---

## 四、常见问题

**Q：打包后 exe 多大？**
约 250-300 MB（含 OCR 模型），首次启动 5-10 秒。

**Q：Windows 提示“未知发布者”？**
正常，没买代码签名证书就会提示。点“更多信息 → 仍要运行”。

**Q：能不能加密防解包？**
不能真正防住。Python 程序可被反编译，加密壳也会被脱。靠 GPL + 官方渠道即可。

**Q：别人 fork 我的项目算侵权吗？**
GPL 下 fork 是允许的，只要保留你的署名并开源。但如果他们**去掉你的名字、声称原创、或闭源商用**，就是侵权。
