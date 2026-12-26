#!/usr/bin/env python3
"""アプリのアイコンを、利用者が描いた64マスのドット絵 data/icon/kinich-64.png から作る（D-227）。

絵の1マスを、どの大きさでも整数の画素数にして広げるので、ぼけたりマスの大きさがふぞろいになったりしない。
顔を枠いっぱいに寄せて下の端に付け、後ろに木もれ日の帯（上から、淡い黄・黄緑・耳飾りの緑・木かげの緑）を敷く。
帯の境目は、同じ大きさのマスを散らしてつなぐ。絵そのものは描き変えない。

  python3 scripts/build_icons.py      （Pillow が必要。pip install -r requirements-dev.txt）
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "icon" / "kinich-64.png"
DST = ROOT / "app" / "icons"
LIGHT = [(229, 233, 165), (185, 227, 95), (136, 225, 165), (79, 174, 134)]
EDGES = (8, 18, 32)  # 帯の境目（上から何マス目か。一辺 45 マスのとき）
BLEND = 3            # 境目の上下、何マスを散らしてつなぐか
SCATTER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))  # 散らす順
# 画像の大きさ: 1マスの画素数。180＝画面が3倍の iPhone、120＝2倍の iPhone（SE・11 など）、192・512＝マニフェスト
SIZES = {120: 3, 180: 4, 192: 4, 512: 11}


def art():
    """余白を切った顔"""
    img = Image.open(SRC).convert("RGBA")
    return img.crop(img.getbbox())


def grid(size):
    """一辺のマスの数。割り切れないときは1つ多く並べ、はみ出した分を左右と上で切る"""
    return -(-size // SIZES[size])


def dots(size):
    """1マス＝1画素の絵"""
    n = grid(size)
    img = Image.new("RGB", (n, n))
    for y in range(n):
        for x in range(n):
            band = 0
            for k, edge in enumerate(EDGES):
                if (y - (edge * n / 45 - BLEND)) / (2 * BLEND) > (SCATTER[y % 4][x % 4] + 0.5) / 16:
                    band = k + 1
            img.putpixel((x, y), LIGHT[band])
    face = art()
    img.paste(face, ((n - face.width + 1) // 2, n - face.height), face)
    return img


def icon(size):
    n, dot = grid(size), SIZES[size]
    img = dots(size).resize((n * dot, n * dot), Image.Resampling.NEAREST)
    over = n * dot - size
    return img.crop((over // 2, over, over // 2 + size, over + size))


if __name__ == "__main__":
    for size in SIZES:
        path = DST / f"kinich-{size}.png"
        icon(size).save(path, optimize=True)
        print(path.relative_to(ROOT), path.stat().st_size, "bytes")
