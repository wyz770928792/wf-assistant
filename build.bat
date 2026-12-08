@echo off
chcp 65001 >nul
echo ========================================
echo   WF-Assistant 打包脚本
echo ========================================
echo.

echo [1/3] 检查依赖...
python -m pip install -r requirements.txt --quiet
if errorlevel 1 (
  echo 依赖安装失败，请检查 requirements.txt
  pause
  exit /b 1
)

echo [2/3] 打包 exe...
python -m PyInstaller --onefile --windowed --name "WF-Assistant" ^
  --icon app_icon.ico ^
  --add-data "docs;docs" ^
  --add-data "data_nodes.json;." ^
  --add-data "data_steelpath.json;." ^
  --add-data "data_items.json;." ^
  --collect-all winsdk ^
  --collect-all rapidocr_onnxruntime ^
  --collect-all onnxruntime ^
  --collect-all websocket ^
  app.py
if errorlevel 1 (
  echo 打包失败
  pause
  exit /b 1
)

echo.
echo [3/3] 安装包（可选）
echo 如需生成安装包 Setup.exe，请：
echo   1. 安装 Inno Setup 6：https://jrsoftware.org/isdl.php
echo   2. 运行： "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\wf_assistant.iss
echo.
echo 打包完成：dist\WF-Assistant.exe
echo.
pause
