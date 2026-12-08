# WF-Assistant · Warframe 市场交易助手

> 一个帮你 **查价 → 上架 → 自动跟价 → 紫卡/玄骸/世界状态** 的桌面小工具。
> 非官方项目，与 Digital Extremes、warframe.market 无关。

[![Platform](https://img.shields.io/badge/platform-Windows-blue)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-green)]()
[![License](https://img.shields.io/badge/license-GPL--3.0-blue)]()

---

## 📥 官方下载

**唯一官方渠道：本仓库的 [Releases](../../releases) 页面**

- `WF-Assistant-Setup-x.y.z.exe` —— 安装版（推荐，自动创建快捷方式）
- `WF-Assistant.exe` —— 绿色版（免安装）

> ⚠️ 其他网站/群里下载到的版本**不是官方版**，可能被篡改或捆绑恶意程序。
> 请只从本仓库 Releases 下载，并核对 `SHA256SUMS.txt`。

## ©️ 版权与许可

- **作者与版权**：Copyright (C) 2026 **wyz770928792**（[https://github.com/wyz770928792/wf-assistant](https://github.com/wyz770928792/wf-assistant)）
- 本项目由作者原创并维护，著作权归作者所有，首次发布日期见 GitHub 提交历史。
- **开源许可**：[GPL-3.0](LICENSE)。你可以自由使用、修改、分发，但**必须**：
  1. 以 GPL-3.0 开源发布你的修改版；
  2. 保留原作者的著作权声明与仓库链接；
  3. 不得声称修改版是官方原版。
- 官方发布只来自本仓库 Tags/Releases；工具不收集、不上传任何账号信息。

---

## 🚀 功能总览

### 交易

| 功能 | 说明 |
|---|---|
| 🔍 **查价** | 输入物品名（中英文/昵称/简写），显示最低/平均/最高卖价；价格优先「游戏中」卖家，没有才降级到在线/全部 |
| 👥 **卖单列表** | 查价后显示真实卖家（游戏中优先），可一键复制 WM 标准交易私聊 |
| 📝 **手动上架** | 填物品名 + 价格直接挂单 |
| 📸 **截图批量上架** | 截图游戏仓库 → OCR 自动识别物品 → 查价 → 勾选后一键批量挂单 |
| ⚙️ **自动跟价** | 每隔 N 分钟（1~60 可选）自动把所有挂单改成「游戏中最低价 − 1」 |
| 📋 **我的订单** | 查看/改价/标记已售/删除 |
| 🟢 **在线状态** | 一键设置「游戏中 / 在线 / 不可见」（WebSocket 实时生效） |

### 市场

| 功能 | 说明 |
|---|---|
| 💎 **紫卡搜索** | 按武器搜拍卖，支持 3 个正面词条 + 1 个负面词条筛选；结果显示 **游戏中 → 在线 → 离线**，同状态内按价格排序 |
| 🐉 **玄骸搜索** | 玄骸/姐妹拍卖，按价格或元素伤害%排序，支持元素筛选、只看有幻纹 |
| 🔬 **紫卡分析** | 截图 OCR 识别紫卡（支持百分比/倍率/带括号说明的词条）→ 评分 → 词条好坏 → 热门正/负词条 → **白金参考价 + 推荐售价** |
| 🌍 **世界状态** | 突击 / 仲裁 / 虚空裂隙（含地点）/ 开放世界周期（希图斯·奥布山谷·魔胎之境）/ 虚空商人 / 入侵 |
| 📚 **资料库** | 全物品搜索，点一行直接跳查价 |
| 🛒 **商人** | 虚空商人（Baro）/ Darvo 每日特惠（对比市场价判断值不值）/ 泰辛钢铁之路 / 言录使苦栓商店 |

### 其他

- 🌏 **中英双语**：物品名、词条、元素可切换中文/English
- 💬 **联系卖家**：一键复制 WM 标准交易私聊（中英双语，如 `/w 卖家 Hi! I want to buy: "Kuva Bramma (60% Toxin) / 赤毒·布拉玛（60% 毒素）" for X platinum. (warframe.market)`）

---

## 🖥️ 界面

![主界面](docs/screenshot-main.png)

---

## 📋 系统要求

- Windows 10 / 11（64 位）
- 需要能访问 `warframe.market`（首次登录会启动浏览器授权）
- Warframe 游戏（用于截图识别）

---

## 🎯 快速开始

### 1. 安装
下载 Releases 里的 `WF-Assistant-Setup-x.y.z.exe`，双击安装（或直接用绿色版 exe）。

### 2. 首次登录
打开工具 → 点右上角「登录 / 刷新令牌」→ 弹出的浏览器里登录 warframe.market → 工具自动抓取令牌（有效期约 60 天，之后不用再开浏览器）。

### 3. 开始使用
- **查价**：输入物品名 → 回车
- **截图上架**：打开游戏仓库 → 工具点「截图批量上架」→ 框选区域 → 核对价格 → 一键挂单
- **紫卡分析**：打开紫卡详情 → 工具点「📷 截图分析」→ 框选紫卡 → 自动识别分析（也可用剪贴板/本地图片）

---

## ⚙️ 工作原理

- **认证**：通过浏览器一次性获取 warframe.market 的 JWT 令牌（存在 `%LOCALAPPDATA%\WF助手\token.json`），之后全部走官方 HTTP API，浏览器仅在令牌过期时使用
- **接口**：warframe.market 官方 v2 API（限速 3 请求/秒）+ 官方 worldState（世界状态）+ 社区维护的官方数据表（节点/任务/商人/物品名）
- **OCR**：RapidOCR（对游戏字体识别效果好），双尺度识别 + 空间拼接 + 干扰词过滤
- **紫卡分析**：OCR 识别词条 → 匹配官方词条库 → 按武器类型评估价值 → 查同词条拍卖给参考价

**隐私**：所有数据只在本机处理，不上传任何账号密码或个人信息。

---

## 🛠️ 从源码运行

```bash
# 需要 Python 3.10+
pip install -r requirements.txt
python app.py
```

## 📦 自行打包

```bash
# 1. 打包 exe（约 2-3 分钟，输出 dist\WF-Assistant.exe）
build.bat

# 2. 生成安装包（需先装 Inno Setup 6）
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\wf_assistant.iss
```

也可以在 GitHub 的 **Actions** 页面手动点 Run workflow，让云端自动打包（见 `.github/workflows/build.yml`）。

---

## ❓ 常见问题

**Q：Windows 提示「未知发布者」？**
正常。没买代码签名证书就会提示，点「更多信息 → 仍要运行」。

**Q：登录失败 / 令牌过期？**
点「登录 / 刷新令牌」重新授权一次即可。

**Q：截图识别不准？**
- 保持游戏窗口在前台、仓库界面静止
- 框选区域尽量只包含物品列表
- 截图分辨率越高越准

**Q：exe 启动慢？**
单文件版首次启动要解压（约 5-10 秒），属正常。

**Q：会不会被封号？**
工具只调用 warframe.market 官方 API（与网站行为一致），不修改游戏、不注入进程。但使用第三方工具的风险需自行评估，详见 [WM 规则](https://docs.warframe.market/docs/rules/)。

---

## ⚠️ 免责声明

- 本项目为**非官方**免费工具，与 Digital Extremes、warframe.market 无任何隶属关系
- 使用本工具产生的任何后果（包括但不限于交易纠纷、账号风险）由使用者自行承担
- 请遵守 warframe.market 的[使用规则](https://docs.warframe.market/docs/rules/)

## ❤️ 赞助

完全免费开源，赞助纯属自愿：见 [赞助页面](docs/sponsor.html) 或工具内「♥ 赞助」。

## 📄 许可证

[GPL-3.0](LICENSE) © WF-Assistant
