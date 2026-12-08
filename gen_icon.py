# -*- coding: utf-8 -*-
"""生成应用图标：深色圆角方块 + 白金菱形（简约大气）"""
from PIL import Image, ImageDraw, ImageFilter

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角背景 + 竖向渐变
bg = Image.new("RGB", (S, S), "#1b2740")
bd = ImageDraw.Draw(bg)
for y in range(S):
    t = y / S
    r = int(27 + (45 - 27) * t)
    g = int(39 + (74 - 39) * t)
    b = int(64 + (122 - 64) * t)
    bd.line([(0, y), (S, y)], fill=(r, g, b))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=110, fill=255)
img.paste(bg, (0, 0), mask)

# 细边框
d.rounded_rectangle([3, 3, S - 4, S - 4], radius=108, outline=(90, 120, 180, 90), width=3)

# 白金菱形（主体）—— 稍微上移，给下方柱状图留空间
cx, cy = S // 2, S // 2 - 46
w, h = 112, 148
top = (cx, cy - h)
bottom = (cx, cy + h)
left = (cx - w, cy)
right = (cx + w, cy)
# 左半（亮）
d.polygon([top, left, bottom, (cx, cy)], fill=(210, 232, 255, 255))
# 右半（暗）
d.polygon([top, right, bottom, (cx, cy)], fill=(140, 178, 230, 255))
# 中线高光
d.line([top, bottom], fill=(255, 255, 255, 220), width=4)
# 外描边
d.polygon([top, right, bottom, left], outline=(255, 255, 255, 200), width=4)

# 菱形上的"W"（简约标记）
try:
    from PIL import ImageFont
    font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 74)
    box = d.textbbox((0, 0), "W", font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text((cx - tw / 2 - box[0], cy - th / 2 - box[1]), "W", font=font, fill=(30, 48, 80, 235))
except Exception:
    pass

# 底部柱状图（价格趋势感）
base_y = cy + h + 78
for (dx, hh, c) in [(-72, 30, (110, 195, 255, 255)),
                    (-36, 48, (85, 165, 240, 255)),
                    (0, 66, (255, 205, 85, 255)),
                    (36, 40, (85, 165, 240, 255)),
                    (72, 26, (110, 195, 255, 255))]:
    d.rounded_rectangle([cx + dx - 11, base_y - hh, cx + dx + 11, base_y], radius=5, fill=c)

# 高光
glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
gd = ImageDraw.Draw(glow)
gd.ellipse([cx - 210, cy - 210, cx + 210, cy + 210], fill=(120, 180, 255, 26))
glow = glow.filter(ImageFilter.GaussianBlur(40))
img = Image.alpha_composite(glow, img)

img.save(r"C:\Users\77092\WF助手\app_icon.png")
# 生成多尺寸 ICO
img.save(r"C:\Users\77092\WF助手\app_icon.ico",
         sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("图标已生成: app_icon.png / app_icon.ico")
