# -*- coding: utf-8 -*-
"""生成应用图标：暖深棕圆角方块 + 琥珀金菱形（简约大气 · 暖色暗黑）"""
from PIL import Image, ImageDraw, ImageFilter

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角背景 + 竖向渐变（暖棕）
bg = Image.new("RGB", (S, S), "#2a2017")
bd = ImageDraw.Draw(bg)
for y in range(S):
    t = y / S
    r = int(36 + (76 - 36) * t)
    g = int(27 + (56 - 27) * t)
    b = int(19 + (36 - 19) * t)
    bd.line([(0, y), (S, y)], fill=(r, g, b))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=110, fill=255)
img.paste(bg, (0, 0), mask)

# 细边框（暖金棕）
d.rounded_rectangle([3, 3, S - 4, S - 4], radius=108, outline=(170, 124, 66, 110), width=3)

# 菱形（琥珀金主体）—— 稍微上移，给下方柱状图留空间
cx, cy = S // 2, S // 2 - 46
w, h = 112, 148
top = (cx, cy - h)
bottom = (cx, cy + h)
left = (cx - w, cy)
right = (cx + w, cy)
# 左半（亮金）
d.polygon([top, left, bottom, (cx, cy)], fill=(246, 214, 160, 255))
# 右半（暗金）
d.polygon([top, right, bottom, (cx, cy)], fill=(206, 152, 86, 255))
# 中线高光
d.line([top, bottom], fill=(255, 240, 210, 230), width=4)
# 外描边
d.polygon([top, right, bottom, left], outline=(255, 226, 176, 220), width=4)

# 菱形上的"W"（深棕）
try:
    from PIL import ImageFont
    font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 74)
    box = d.textbbox((0, 0), "W", font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text((cx - tw / 2 - box[0], cy - th / 2 - box[1]), "W", font=font, fill=(40, 28, 16, 235))
except Exception:
    pass

# 底部柱状图（价格趋势感）—— 暖金/米色调
base_y = cy + h + 78
for (dx, hh, c) in [(-72, 30, (226, 172, 104, 255)),
                    (-36, 48, (210, 152, 86, 255)),
                    (0, 66, (246, 214, 160, 255)),
                    (36, 40, (210, 152, 86, 255)),
                    (72, 26, (226, 172, 104, 255))]:
    d.rounded_rectangle([cx + dx - 11, base_y - hh, cx + dx + 11, base_y], radius=5, fill=c)

# 高光（暖光）
glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
gd = ImageDraw.Draw(glow)
gd.ellipse([cx - 210, cy - 210, cx + 210, cy + 210], fill=(255, 178, 90, 26))
glow = glow.filter(ImageFilter.GaussianBlur(40))
img = Image.alpha_composite(glow, img)

img.save(r"C:\Users\77092\WF助手\app_icon.png")
img.save(r"C:\Users\77092\WF助手\app_icon.ico",
         sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("app_icon.png / app_icon.ico 暖色生成 OK")
