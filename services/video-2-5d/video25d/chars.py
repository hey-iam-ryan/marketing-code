"""Draw reusable transparent paper characters with different expressions."""
from pathlib import Path
from PIL import Image, ImageDraw


def make(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for expression in range(3):
        image = Image.new("RGBA", (512, 768), (0, 0, 0, 0))
        d = ImageDraw.Draw(image)
        ink = "#222238"
        d.line([(179, 503), (142, 714)], fill=ink, width=25)
        d.line([(332, 503), (370, 714)], fill=ink, width=25)
        d.rounded_rectangle((145, 300, 369, 550), radius=70, fill="#e2a66e", outline=ink, width=13)
        d.line([(160, 359), (66, 488)], fill=ink, width=24)
        d.line([(354, 359), (446, 470)], fill=ink, width=24)
        d.ellipse((101, 38, 411, 350), fill="#f8d6aa", outline=ink, width=13)
        d.pieslice((101, 38, 411, 265), 180, 355, fill="#35344e")
        for x in (207, 305):
            d.ellipse((x - 10, 174, x + 10, 199), fill=ink)
        if expression == 0:
            d.arc((210, 190, 302, 269), 10, 170, fill=ink, width=9)
        elif expression == 1:
            d.ellipse((239, 219, 274, 254), outline=ink, width=8)
        else:
            d.line((220, 242, 291, 231), fill=ink, width=8)
        path = directory / f"host-{expression}.png"
        image.save(path)
        paths.append(str(path))
    return paths
