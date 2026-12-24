"""A video of an ISBN barcode, for a browser's fake camera to show.

Chromium plays a Y4M file in place of a camera when it is started with
``--use-file-for-fake-video-capture``. The barcode is drawn here, from
the EAN-13 tables, so the test needs no image committed beside it.
"""

from PIL import Image, ImageDraw

# The left-hand digits' two codings, and the right-hand digits', as
# bars (1) and spaces (0), seven modules each.
L_CODES = [
    "0001101", "0011001", "0010011", "0111101", "0100011",
    "0110001", "0101111", "0111011", "0110111", "0001011",
]  # fmt: skip
R_CODES = ["".join("1" if m == "0" else "0" for m in c) for c in L_CODES]
G_CODES = [c[::-1] for c in R_CODES]
# Which coding each left-hand digit takes, set by the first digit.
PARITY = [
    "LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
    "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL",
]  # fmt: skip


def ean13_modules(digits: str) -> str:
    """The 95 modules of the EAN-13 symbol for *digits*."""
    first, left, right = int(digits[0]), digits[1:7], digits[7:]
    bars = "101"
    for coding, digit in zip(PARITY[first], left, strict=True):
        table = L_CODES if coding == "L" else G_CODES
        bars += table[int(digit)]
    bars += "01010"
    for digit in right:
        bars += R_CODES[int(digit)]
    return bars + "101"


def barcode_frame(digits: str, size=(1280, 720), module=6) -> Image.Image:
    """A frame with the barcode for *digits* in its middle."""
    frame = Image.new("L", size, 255)
    draw = ImageDraw.Draw(frame)
    modules = ean13_modules(digits)
    left = (size[0] - len(modules) * module) // 2
    top, bottom = size[1] // 2 - 150, size[1] // 2 + 150
    for i, m in enumerate(modules):
        if m == "1":
            x = left + i * module
            draw.rectangle([x, top, x + module - 1, bottom], fill=0)
    return frame


def write_barcode_video(path, digits: str, frames=2):
    """Write a Y4M video of the barcode for *digits* to *path*."""
    frame = barcode_frame(digits).convert("YCbCr")
    width, height = frame.size
    y, cb, cr = frame.split()
    half = (width // 2, height // 2)
    planes = (
        y.tobytes()
        + cb.resize(half, Image.Resampling.BOX).tobytes()
        + cr.resize(half, Image.Resampling.BOX).tobytes()
    )
    with open(path, "wb") as out:
        out.write(
            f"YUV4MPEG2 W{width} H{height} F30:1 Ip A1:1 C420jpeg\n".encode()
        )
        out.writelines(b"FRAME\n" + planes for _ in range(frames))
