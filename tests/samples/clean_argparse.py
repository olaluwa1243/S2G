"""Resize all images in a folder."""
import argparse
from pathlib import Path

from PIL import Image


def main():
    parser = argparse.ArgumentParser(description="Bulk image resizer")
    parser.add_argument("input_folder", help="Folder with your images")
    parser.add_argument("--width", type=int, default=1280, help="New width in pixels")
    parser.add_argument("--format", choices=["jpg", "png", "webp"], default="jpg")
    parser.add_argument("--output-dir", default="resized", help="Where to save the results")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show every file")
    args = parser.parse_args()

    out = Path(args.output_dir)
    out.mkdir(exist_ok=True)
    for img_path in Path(args.input_folder).glob("*.*"):
        img = Image.open(img_path)
        ratio = args.width / img.width
        img = img.resize((args.width, int(img.height * ratio)))
        img.save(out / f"{img_path.stem}.{args.format}")
        if args.verbose:
            print("done:", img_path.name)


if __name__ == "__main__":
    main()
