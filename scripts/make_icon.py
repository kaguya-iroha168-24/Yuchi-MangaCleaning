"""Generate the rounded-square Yuchi desktop and web app icons from the master artwork."""
from pathlib import Path

from PIL import Image, ImageDraw


def build_rounded_square_master(source_path: Path) -> Image.Image:
    artwork = Image.open(source_path).convert("RGBA").resize((488, 488), Image.Resampling.LANCZOS)

    # 4x supersampled alpha mask and subtle inner outline for crisp anti-aliased edges
    mask_hi = Image.new("L", (2048, 2048), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle((48, 48, 2000, 2000), radius=440, fill=255)
    mask = mask_hi.resize((512, 512), Image.Resampling.LANCZOS)

    master = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas_art = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas_art.paste(artwork, (12, 12))
    master.paste(canvas_art, (0, 0), mask)

    border_hi = Image.new("RGBA", (2048, 2048), (0, 0, 0, 0))
    ImageDraw.Draw(border_hi).rounded_rectangle(
        (48, 48, 2000, 2000),
        radius=440,
        outline=(92, 52, 42, 110),
        width=10,
    )
    border = border_hi.resize((512, 512), Image.Resampling.LANCZOS)
    return Image.alpha_composite(master, border)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    folder = root / "src-tauri" / "icons"
    public_dir = root / "public"
    folder.mkdir(parents=True, exist_ok=True)
    public_dir.mkdir(parents=True, exist_ok=True)

    master = build_rounded_square_master(folder / "yuchi-avatar-source.jpg")
    icon_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    icon_256.save(folder / "icon.png")
    icon_256.save(public_dir / "yuchi-icon.png")
    master.save(
        folder / "icon.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(folder / "icon.ico")


if __name__ == "__main__":
    main()
