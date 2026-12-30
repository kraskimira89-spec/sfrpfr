"""PNG новогодней открытки из макета (Pillow)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
OUT = Path("docs/marketing-sales/assets/max-newyear-stazh-postcard-2026.png")


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = (
        ["segoeuib.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    )
    windir = Path("C:/Windows/Fonts")
    for name in names:
        p = windir / name
        if p.is_file():
            return ImageFont.truetype(str(p), size=size)
    return ImageFont.load_default()


def main() -> None:
    img = Image.new("RGB", (W, H), "#0f2247")
    draw = ImageDraw.Draw(img)

    for y in range(H):
        t = y / H
        r = int(11 + 30 * t)
        g = int(29 + 50 * t)
        b = int(61 + 80 * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b))

    # warm glow
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse([W - 520, -100, W + 60, 400], fill=(255, 200, 120, 90))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(img)

    # snow dots
    import random

    random.seed(42)
    for _ in range(140):
        x, y = random.randint(0, W - 1), random.randint(0, H - 1)
        s = random.choice((1, 2, 2, 3))
        draw.ellipse([x, y, x + s, y + s], fill=(255, 255, 255))

    # window
    wx, wy, ww, wh = W - 388, 52, 340, 260
    draw.rounded_rectangle([wx, wy, wx + ww, wy + wh], radius=12, fill="#132a52", outline="#c9a86a", width=6)
    draw.rounded_rectangle([wx + 18, wy + 18, wx + ww - 18, wy + wh - 18], radius=6, fill="#1e3f73")

    # table + cup + folder (simple shapes)
    draw.rounded_rectangle([420, H - 100, 700, H - 82], radius=8, fill="#6b4428")
    draw.rounded_rectangle([500, H - 140, 552, H - 96], radius=6, fill="#f0e8dc", outline="#b8a990", width=2)
    draw.rounded_rectangle([580, H - 138, 644, H - 92], radius=4, fill="#e8c96a")
    draw.rectangle([580, H - 150, 614, H - 138], fill="#e8c96a")

    title_font = _font(50, bold=True)
    body_font = _font(28)
    sign_font = _font(22)

    draw.text((56, 36), "✦", font=_font(36), fill="#ffd98a")
    draw.text((56, 78), "С Новым годом!", font=title_font, fill="#ffd98a")
    draw.multiline_text(
        (56, 168),
        "Пусть в новом году будет\nспокойствие, здоровье\nи ясность по стажу.",
        font=body_font,
        fill=(255, 255, 255),
        spacing=8,
    )
    draw.multiline_text(
        (56, 380),
        "С уважением,\nсервис «Проверка стажа»",
        font=sign_font,
        fill=(210, 220, 235),
        spacing=6,
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, format="PNG", optimize=True)
    print(OUT.resolve(), OUT.stat().st_size)


if __name__ == "__main__":
    main()