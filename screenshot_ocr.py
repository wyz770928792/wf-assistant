# -*- coding: utf-8 -*-
"""截图 + OCR 模块：找 Warframe 窗口截图，Windows OCR 识别物品名"""
import asyncio, ctypes, os, time
from PIL import Image, ImageDraw, ImageFont, ImageGrab

class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

# ---- 找窗口 ----
def find_window(title_substr):
    """按标题模糊找窗口，返回 (hwnd, rect)"""
    results = []
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if title_substr.lower() in title.lower():
                rect = RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                results.append((hwnd, (rect.left, rect.top, rect.right, rect.bottom)))
        return True
    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return results

def capture_warframe():
    """把游戏窗口提到前台后截取（标题精确等于 Warframe），返回 PIL Image"""
    user32 = ctypes.windll.user32
    for hwnd, rect in find_window("warframe"):
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.strip().lower() == "warframe":
            # 提到前台，避免截到浏览器等其它窗口
            user32.ShowWindow(hwnd, 9)          # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.6)
            img = ImageGrab.grab(bbox=rect)
            return img, rect
    return None, None

# ---- RapidOCR + 空间拼接（主用） ----
_RAPID = None

# 游戏 UI 干扰词（出现则丢弃，不是物品名）
_NOISE_WORDS = ["仓库", "出售", "售价", "搜寻", "预览", "总计", "退出", "选择",
                "制作部件", "杜卡德", "金币", "交换",
                "Frame", "Rate", "RAM", "VRAM", "Time", "fps", "FPS", "ms",
                "CPU", "GPU", "MHz", "RPM", "Temp", "Power", "延迟", "帧率",
                "内存", "显存", "录制", "截图", "全屏", "窗口", "已拥有", "已装备", "已入库"]


def _is_noise(text):
    import re
    t = (text or "").strip()
    if not t:
        return True
    if re.fullmatch(r'[\d,.\s%:：/|+\-]+', t):      # 纯数字/符号
        return True
    for w in _NOISE_WORDS:
        if w in t:
            return True
    return False


def _rapid_blocks(img, scale=1.0):
    """RapidOCR 原始识别（未过滤/未合并），坐标按识别时的缩放图"""
    global _RAPID
    from rapidocr_onnxruntime import RapidOCR
    if _RAPID is None:
        _RAPID = RapidOCR()
    if scale != 1.0:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                         Image.LANCZOS)
    result, _ = _RAPID(img)
    if not result:
        return []

    def rect(box):
        xs = [p[0] for p in box]; ys = [p[1] for p in box]
        return min(xs), min(ys), max(xs), max(ys)

    blocks = []
    for box, text, score in result:
        if _is_noise(text):
            continue
        x1, y1, x2, y2 = rect(box)
        blocks.append({"text": str(text).strip(), "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                       "score": float(score), "scale": scale})
    blocks.sort(key=lambda b: (b["y1"], b["x1"]))
    return blocks


def ocr_blocks(img, scale=1.0):
    """识别 + 过滤干扰，返回文字块列表（坐标已还原到原图尺度）"""
    blks = _rapid_blocks(img, scale=scale)
    if scale != 1.0 and blks:
        for b in blks:
            for k in ("x1", "y1", "x2", "y2"):
                b[k] = b[k] / scale
    return blks


def ocr_items(img, scale=1.0):
    """RapidOCR 识别 + 干扰过滤 + 空间拼接：把同一物品被折成两行的名字拼成完整名
    scale>1 时先放大（小字/漏字场景用）"""
    blocks = ocr_blocks(img, scale=scale)
    if not blocks:
        return []
    used = [False] * len(blocks)
    items = []
    for i, b in enumerate(blocks):
        if used[i]:
            continue
        used[i] = True
        text = b["text"]
        left, right, bottom = b["x1"], b["x2"], b["y2"]
        h0 = max(1.0, b["y2"] - b["y1"])
        for j in range(i + 1, len(blocks)):
            if used[j]:
                continue
            c = blocks[j]
            ov = max(0, min(right, c["x2"]) - max(left, c["x1"]))
            w = min(right - left, c["x2"] - c["x1"])
            h = max(1.0, c["y2"] - c["y1"])
            gap = c["y1"] - bottom
            if w <= 0 or ov / w < 0.55:
                continue
            mh = min(h0, h)
            if max(h0, h) / mh > 1.9:              # 高度差太大 → 不是同一物品的两行
                continue
            if -0.8 * mh <= gap <= 1.25 * mh:      # 只合并紧挨着的下一行（列表相邻行间距更大，不会误并）
                text += c["text"]
                used[j] = True
                right = max(right, c["x2"])
                bottom = c["y2"]
        items.append(text)
    return items


# ---- Windows OCR（备用） ----
def ocr_image(img):
    """用 Windows 自带 OCR 识别图片文字，返回文本行列表"""
    return asyncio.run(_ocr_async(img))

async def _ocr_async(img):
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.globalization import Language
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.storage.streams import InMemoryRandomAccessStream, DataWriter
    import io

    # 把 PIL 图转成内存流
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data)
    await writer.store_async()
    stream.seek(0)

    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        engine = OcrEngine.try_create_from_language(Language("en-US"))
    if not engine:
        return ["[OCR 引擎不可用]"]
    result = await engine.recognize_async(bitmap)
    return [line.text for line in result.lines]

if __name__ == "__main__":
    # 自测：画一张带英文文字的图，OCR 识别
    img = Image.new("RGB", (800, 400), "black")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 32)
    except Exception:
        font = ImageFont.load_default()
    texts = ["Nova Prime Set", "Rhino Prime Systems", "Ignis Wraith", "Platinum 56"]
    y = 30
    for t in texts:
        d.text((40, y), t, fill="white", font=font)
        y += 80
    path = os.path.join(os.path.dirname(__file__), "_test_ocr.png")
    img.save(path)
    print("测试图:", path)
    lines = ocr_image(img)
    print("识别结果:")
    for l in lines:
        print("  -", l)
