"""スタイルの決まりごとの検証（M2-01, V3-01）。"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "app" / "style.css"


def strip_token_blocks(css):
    """:root と body[data-period=…] のブロック（トークンの定義場所）とコメントを除く。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r":root\s*\{.*?\n\}", "", css, flags=re.S)
    css = re.sub(r"body\[data-period=[^{]*\{.*?\n\}", "", css, flags=re.S)  # 夜と深夜をまとめた塊も（D-195）
    return css


class StyleTest(unittest.TestCase):
    def test_contrast_check_passes(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "contrast_check.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_css_uses_tokens(self):
        rest = strip_token_blocks(CSS.read_text(encoding="utf-8"))
        problems = []
        for i, line in enumerate(rest.splitlines(), 1):
            if re.search(r"#[0-9a-fA-F]{3,8}\b", line):
                problems.append(f"色コード: {line.strip()}")
            if re.search(r"\b(rgba?|hsla?)\(", line):
                problems.append(f"rgba/hsla: {line.strip()}")
            for num in re.findall(r"(?<![\w.-])(\d*\.?\d+)px\b", line):
                if num not in ("1", "1.5", "2"):
                    problems.append(f"{num}px: {line.strip()}")
            if re.search(r"(?<![\w-])\d*\.?\d+rem\b", line):
                problems.append(f"rem: {line.strip()}")
        self.assertEqual(problems, [], "トークンを使ってください（M2-01）:\n" + "\n".join(problems))

    def test_contrast_check_covers_night(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "contrast_check.py")], capture_output=True, text=True)
        self.assertIn("| 夜 |", r.stdout.splitlines()[0])

    def test_no_placeholder_frame(self):
        """「立ち絵（仮）」の破線枠は出さない。立ち絵の枠（#portrait）は残す（CR-P01）。"""
        html = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="portrait"', html)
        self.assertNotIn("立ち絵<br>（仮）", html)
        self.assertNotIn("dashed", CSS.read_text(encoding="utf-8").split(".portrait {", 1)[1].split("}", 1)[0])

    def test_english_label_once_per_screen(self):
        """英字の小見出しは各画面に 1 つまで・読み上げない（CR-T02, D-021 Q-R3）。"""
        html = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
        for view in ("home", "schedule", "tasks", "timer", "report", "settings", "system"):
            part = html.split(f'id="view-{view}"', 1)[1].split("<section id=\"view-", 1)[0].split("</nav>", 1)[0]
            labels = re.findall(r'<span class="label-en"([^>]*)>', part)
            self.assertEqual(len(labels), 1, view)
            self.assertIn('aria-hidden="true"', labels[0], view)

    def test_decoration_images_are_cached(self):
        """装飾の画像はすべて Service Worker の ASSETS に入っている（オフラインでも同じ見た目）。立ち絵は任意なので除く。"""
        sw = (ROOT / "app" / "sw.js").read_text(encoding="utf-8")
        imgs = sorted(set(re.findall(r'url\("img/([^"/]+)"\)', CSS.read_text(encoding="utf-8"))))  # 画面で使っているもの
        self.assertTrue(imgs)
        for name in imgs:
            self.assertIn(f"'./img/{name}'", sw, name)

    def test_manifest_colors_match_ground(self):
        m = json.loads((ROOT / "app" / "manifest.webmanifest").read_text(encoding="utf-8"))
        css = CSS.read_text(encoding="utf-8")
        self.assertIn(f"--color-bg-top: {m['theme_color']};", css)
        self.assertIn(f"--color-bg: {m['background_color']};", css)


if __name__ == "__main__":
    unittest.main()
