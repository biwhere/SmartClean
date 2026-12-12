from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ASSETS_DIR = Path(__file__).parent / "assets"
ASSETS_DIR.mkdir(exist_ok=True)


def make_checkbox(name: str, bg_hex: str, border_hex: str, check_hex: str | None):
    """Create a 20x20 anti-aliased rounded checkbox from 80x80 supersampled canvas."""
    s = 80
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([6, 6, s - 6, s - 6], radius=18, fill=bg_hex, outline=border_hex, width=5)
    if check_hex:
        d.line([(22, 42), (34, 54), (58, 26)], fill=check_hex, width=8, joint="curve")
    img = img.resize((20, 20), Image.Resampling.LANCZOS)
    img.save(ASSETS_DIR / name)


def make_logo_and_ico():
    """Create modern shield+spark logo PNG (36x36) and multi-size app.ico."""
    s = 256
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded dark-blue gradient-like tile
    d.rounded_rectangle([12, 12, s - 12, s - 12], radius=56, fill="#0EA5E9")
    d.rounded_rectangle([20, 20, s - 20, s - 20], radius=48, fill="#0C4A6E")

    # Inner shield shape
    shield = [
        (128, 44),
        (202, 74),
        (196, 142),
        (128, 212),
        (60, 142),
        (54, 74),
    ]
    d.polygon(shield, fill="#0EA5E9", outline="#7DD3FC")

    # Clean check / spark inside shield
    d.line([(92, 128), (118, 154), (166, 98)], fill="#FFFFFF", width=18, joint="curve")

    img.save(
        ASSETS_DIR / "app.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    img.resize((34, 34), Image.Resampling.LANCZOS).save(ASSETS_DIR / "logo.png")


def make_hero_banner():
    """Create sleek dark mesh-gradient hero banner (700x145)."""
    w, h = 700, 145
    base = Image.new("RGBA", (w, h), "#131722")
    d = ImageDraw.Draw(base)

    # Subtle horizontal gradient overlay
    for x in range(w):
        t = x / w
        r = int(19 + t * 8)
        g = int(23 + t * 14)
        b = int(34 + t * 30)
        d.line([(x, 0), (x, h)], fill=(r, g, b, 255))

    # Glowing orbs for launcher-like depth
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([430, -70, 720, 170], fill=(14, 165, 233, 55))
    gd.ellipse([520, 20, 760, 210], fill=(56, 189, 248, 35))
    gd.ellipse([-80, 40, 180, 200], fill=(99, 102, 241, 28))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=34))

    combined = Image.alpha_composite(base, glow)

    # Subtle grid/accent lines on right
    ad = ImageDraw.Draw(combined)
    ad.rounded_rectangle([1, 1, w - 2, h - 2], radius=14, outline="#263044", width=1)

    # Mask rounded corners
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w, h], radius=14, fill=255)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(combined, (0, 0), mask)
    out.save(ASSETS_DIR / "hero_bg.png")


def make_folder_icon():
    """Create crisp 16x16 minimal folder icon."""
    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([6, 14, 30, 28], radius=4, fill="#94A3B8")
    d.rounded_rectangle([6, 20, 58, 52], radius=6, fill="#CBD5E1")
    img.resize((16, 16), Image.Resampling.LANCZOS).save(ASSETS_DIR / "folder.png")


def make_dot_icon(name: str, color_hex: str):
    """Create crisp 10x10 status dot."""
    s = 40
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([4, 4, s - 4, s - 4], fill=color_hex)
    img.resize((10, 10), Image.Resampling.LANCZOS).save(ASSETS_DIR / name)


def main():
    make_checkbox("chk_off.png", "#111520", "#3B4559", None)
    make_checkbox("chk_on.png", "#0EA5E9", "#38BDF8", "#FFFFFF")
    make_checkbox("chk_danger.png", "#F43F5E", "#FB7185", "#FFFFFF")
    make_logo_and_ico()
    make_hero_banner()
    make_folder_icon()
    make_dot_icon("dot_green.png", "#22C55E")
    make_dot_icon("dot_amber.png", "#F59E0B")
    make_dot_icon("dot_red.png", "#F43F5E")
    make_dot_icon("dot_blue.png", "#0EA5E9")
    print("Assets generated in:", ASSETS_DIR)


if __name__ == "__main__":
    main()
