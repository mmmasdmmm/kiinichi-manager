"""アプリのアイコンと小さな顔が、利用者の64マスの絵から作ったままになっているかを確かめる（D-227・D-235）。

絵か scripts/build_icons.py を直したら、python3 scripts/build_icons.py で作り直す。
"""
import sys
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_icons  # noqa: E402


class IconsTest(unittest.TestCase):
    def test_icons_are_built_from_the_drawing(self):
        for size in build_icons.SIZES:
            with self.subTest(size=size):
                file = Image.open(build_icons.DST / f"kinich-{size}.png").convert("RGB")
                self.assertEqual(file.tobytes(), build_icons.icon(size).tobytes())

    def test_mini_face_is_built_from_the_drawing(self):
        """週次サマリーの顔も同じ絵から。まわりに付けるのは1マス分の縁だけで、絵は1マスも描き変えない"""
        file = Image.open(build_icons.FACE).convert("RGBA")
        self.assertEqual(file.tobytes(), build_icons.mini_face().tobytes())
        art = build_icons.art()
        dot = build_icons.FACE_DOT
        self.assertEqual(file.size, ((art.width + 2) * dot, (art.height + 2) * dot))
        for y in range(art.height):
            for x in range(art.width):
                if art.getpixel((x, y))[3]:
                    self.assertEqual(file.getpixel(((x + 1) * dot, (y + 1) * dot)), art.getpixel((x, y)), (x, y))

    def test_dots_stay_square_and_sharp(self):
        """どの大きさでも、1マスが同じ大きさの単色の四角（ぼけた中間の色がない。端で切れるマスのほかは、ふぞろいにならない）"""
        for size, dot in build_icons.SIZES.items():
            with self.subTest(size=size):
                img = Image.open(build_icons.DST / f"kinich-{size}.png").convert("RGB")
                over = build_icons.grid(size) * dot - size  # 割り切れない分は、左右と上の端のマスで切る
                self.assertLess(over, dot)
                small = build_icons.dots(size)
                for y in range(size):
                    for x in range(size):
                        self.assertEqual(img.getpixel((x, y)), small.getpixel(((x + over // 2) // dot, (y + over) // dot)))

    def test_drawing_is_unchanged_and_face_is_not_cut(self):
        """顔の絵は1マスも描き変えない。上と下は切れない（頭の上のはねた毛と、あごが残る）。目・口・耳飾りは、iPhone が切り落とす四隅にかからない"""
        art = build_icons.art()
        self.assertEqual((Image.open(build_icons.SRC).size, art.size), ((64, 64), (48, 39)))
        for size in build_icons.SIZES:
            with self.subTest(size=size):
                n = build_icons.grid(size)
                img = build_icons.dots(size)
                left, top = (n - art.width + 1) // 2, n - art.height
                self.assertGreaterEqual(top, 1)
                self.assertLessEqual(-left, 4)  # 左右で切れるのは毛先の4マスまで
                corner = n * 0.225  # iPhone の角の丸みの半径（およそ）
                for y in range(art.height):
                    for x in range(art.width):
                        r, g, b, a = art.getpixel((x, y))
                        px, py = left + x, top + y
                        if a and 0 <= px < n:
                            self.assertEqual(img.getpixel((px, py)), (r, g, b), (x, y))
                        if (r, g, b) in ((223, 104, 23), (108, 90, 85), (136, 225, 165)) and a:  # 目の橙・口・耳飾り
                            dx, dy = max(corner - px, px + 1 - (n - corner), 0), max(corner - py, py + 1 - (n - corner), 0)
                            self.assertLess((dx ** 2 + dy ** 2) ** 0.5, corner, (x, y))


if __name__ == "__main__":
    unittest.main()
