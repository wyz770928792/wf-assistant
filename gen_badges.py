# -*- coding: utf-8 -*-
"""生成四档赞助徽章：铜牌 / 银徽章 / 金徽章 / 钻石徽章"""
from PIL import Image, ImageDraw, ImageFilter

S = 512
TIERS = [
    ("bronze",  (184, 115, 51),  (222, 165, 106), (120, 70, 30)),
    ("silver",  (168, 176, 184), (226, 232, 238), (110, 118, 126)),
    ("gold",    (212, 175, 55),  (245, 220, 130), (146, 112, 20)),
    ("diamond", (127, 227, 240), (224, 251, 255), (70, 150, 170)),
]


def draw_badge(name, c1, c2, c3):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = S // 2, S // 2 - 10

    # 外圈盾形（八边形）
    r_out = 205
    pts = []
    import math
    for i in range(8):
        a = math.radians(22.5 + i * 45)
        pts.append((cx + r_out * math.cos(a), cy + r_out * math.sin(a)))
    # 渐变填充
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        col = (int(c1[0] + (c2[0] - c1[0]) * t),
               int(c1[1] + (c2[1] - c1[1]) * t),
               int(c1[2] + (c2[2] - c1[2]) * t), 255)
        gd.line([(0, y), (S, y)], fill=col)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    img.paste(grad, (0, 0), mask)

    # 描边
    d.polygon(pts, outline=c3 + (255,), width=6)

    # 内圈层叠（只描边 + 轻微填充，保持层次）
    for i, scale in enumerate([0.80, 0.63, 0.46]):
        rr = int(r_out * scale)
        inner = []
        for k in range(6):
            a = math.radians(90 + k * 60)
            inner.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        d.polygon(inner, fill=(c2[0], c2[1], c2[2], 40 + i * 18))
        d.polygon(inner, outline=c3 + (255,), width=6)

    # 中心宝石
    gr = 58
    gem = [(cx, cy - gr), (cx + gr * 0.8, cy), (cx, cy + gr), (cx - gr * 0.8, cy)]
    d.polygon(gem, fill=c2 + (255,), outline=(255, 255, 255, 230), width=3)
    d.polygon([(cx, cy - gr), (cx, cy), (cx - gr * 0.8, cy)], fill=(255, 255, 255, 70))
    # 宝石高光
    d.ellipse([cx - 12, cy - 26, cx + 8, cy - 6], fill=(255, 255, 255, 150))

    # 高光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([cx - 190, cy - 190, cx + 190, cy + 190],
                                 fill=c2 + (28,))
    glow = glow.filter(ImageFilter.GaussianBlur(50))
    img = Image.alpha_composite(glow, img)
    return img


for name, c1, c2, c3 in TIERS:
    img = draw_badge(name, c1, c2, c3)
    img.save(rf"C:\Users\77092\WF助手\docs\badge_{name}.png")
    print("已生成 badge_%s.png" % name)
