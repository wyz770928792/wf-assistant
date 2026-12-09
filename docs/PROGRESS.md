# 开发进度（2026-12-09）

## ✅ 已完成

### 电脑版（C:\Users\77092\WF助手）
- 查价 / 手动上架 / 截图批量上架 / 自动跟价 / 我的订单
- 紫卡搜索（3正1负筛选，游戏中→在线→离线排序）
- 玄骸搜索（元素/幻纹/价格/伤害排序）
- 紫卡分析（截图OCR：百分比/倍率/括号词条 + 评分 + 推荐售价）
- 世界状态（突击/仲裁/裂隙含地点/开放世界周期/虚空商人/入侵）
- 资料库 / 商人（Baro / Darvo / 泰辛 / 言录使）
- 中英双语、在线状态设置、赞助/分享
- 代码已托管：https://github.com/wyz770928792/wf-assistant
- 发布 v1.0.0（安装版 + 绿色版）

### 手机版（C:\wfa-android）
- 安卓 APK 已生成：桌面 `WF助手-手机版-1.0.0.apk`（45KB）
- 技术方案：WebView + 本地 HTTP 服务（Java）+ 网页 UI
- 已实现：查价 / 紫卡 / 玄骸 / 世界状态 / 商人 / 我的订单（只读）/ 应用内登录
- 已验证：网页逻辑在电脑上实测通过（查价、紫卡、玄骸、世界、商人都正常）

## 🔧 手机版重新编译方法

```powershell
# 环境已装好：JDK17 + Android SDK + Gradle 8.7
$env:JAVA_HOME = "C:\Program Files\Microsoft\jdk-17.0.21.103-hotspot"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
& "$env:LOCALAPPDATA\gradle\gradle-8.7\bin\gradle.bat" -p C:\wfa-android assembleDebug --no-daemon

# 产物：C:\wfa-android\app\build\outputs\apk\debug\app-debug.apk
```

注意：项目路径不能有中文（否则 AGP 报错），所以放在了 `C:\wfa-android`。

## 📋 手机版待办（后续可加）

- [ ] 订单改价 / 删除 / 标记已售
- [ ] 自动跟价（Android 前台服务 + 定时任务）
- [ ] 紫卡截图分析（用系统分享图片 → OCR，需集成 OCR 库）
- [ ] 发布签名版 APK（当前是 debug 签名，可安装但非正式版）
- [ ] 把手机版源码也推到 GitHub 仓库

## 💡 备注

- 手机版不需要 VPN：warframe.market 的 API 国内直连可用
- 手机版登录：App 内打开 warframe.market 登录后自动抓 JWT 令牌
- 电脑版和手机版共用同一个 warframe.market 账号
