"""Generate subtle set textures without external media."""
from pathlib import Path
from PIL import Image, ImageDraw


def make(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, (base, accent) in enumerate((("#6e544d", "#957764"), ("#303b54", "#536783"), ("#171d35", "#38446d"))):
        image = Image.new("RGB", (512, 512), base)
        draw = ImageDraw.Draw(image)
        for y in range(0, 512, 64):
            draw.line((0, y, 512, y), fill=accent, width=3)
            for x in range(-32 if y % 128 else 0, 512, 128):
                draw.line((x, y, x, y + 64), fill=accent, width=2)
        path = directory / f"set-{index}.png"
        image.save(path)
        paths.append(str(path))
    return paths
