"""R7 の比較画像と注釈つきの画像を作る。python3 compose7.py <shots> <mocks> <out>"""
import sys, os
from PIL import Image, ImageDraw, ImageFont

SH, MK, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
FONT_B = '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'
FONT_R = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
def font(size, bold=True):
    try:
        return ImageFont.truetype(FONT_B if bold else FONT_R, size, index=0)  # index 0 = JP
    except Exception:
        return ImageFont.load_default()
MARK = (255, 79, 163)       # 注釈の色（アプリの色と混ざらない桃色）
BG = (246, 244, 238); INK = (24, 30, 27)

def load(p): return Image.open(p).convert('RGB')

def annotate(im, boxes, scale=1.0):
    """boxes: (x0, y0, x1, y1, '①') をこの画像の座標で"""
    im = im.copy(); d = ImageDraw.Draw(im); f = font(int(30 * scale))
    for x0, y0, x1, y1, lab in boxes:
        d.rectangle((x0, y0, x1, y1), outline=MARK, width=max(3, int(4 * scale)))
        if lab:
            tw = d.textlength(lab, font=f); pad = int(6 * scale); h = int(40 * scale)
            bx, by = x0, max(0, y0 - h)
            d.rectangle((bx, by, bx + tw + pad * 2, by + h), fill=MARK)
            d.text((bx + pad, by + int(2 * scale)), lab, font=f, fill=(255, 255, 255))
    return im

def panel(items, title=None, gap=28, width=None, note=None):
    """items: [(image, caption)] を横に並べ、上に見出し、下に説明"""
    if width:
        items = [(im.resize((width, int(im.height * width / im.width))), c) for im, c in items]
    fc = font(30); ft = font(36); fn = font(26, bold=False)
    cap_h = 64; title_h = 74 if title else 0
    W = sum(im.width for im, _ in items) + gap * (len(items) + 1)
    H = title_h + cap_h + max(im.height for im, _ in items) + gap * 2
    note_lines = []
    if note:
        dd = ImageDraw.Draw(Image.new('RGB', (10, 10)))
        for para in note.split('\n'):
            cur = ''
            for ch in para:
                if dd.textlength(cur + ch, font=fn) > W - gap * 2:
                    note_lines.append(cur); cur = ch
                else:
                    cur += ch
            if cur: note_lines.append(cur)
    H += len(note_lines) * 40 + (16 if note_lines else 0)
    out = Image.new('RGB', (W, H), BG); d = ImageDraw.Draw(out)
    if title: d.text((gap, 18), title, font=ft, fill=INK)
    x = gap
    for im, cap in items:
        d.text((x, title_h + 14), cap, font=fc, fill=INK)
        out.paste(im, (x, title_h + cap_h)); x += im.width + gap
    y = title_h + cap_h + max(im.height for im, _ in items) + gap
    for line in note_lines:
        d.text((gap, y), line, font=fn, fill=INK); y += 40
    return out

def save(im, name):
    im.save(os.path.join(OUT, name), quality=88)

# ---------- 図1：ミニタスク（今）注釈 ----------
s = load(f'{SH}/tasks_subs.png').crop((0, 560, 786, 1590))
f1 = annotate(s, [
    (20, 150, 760, 200, '②'),            # 進み具合の帯（独立の行）
    (40, 225, 340, 265, '③'),            # 見込み
    (668, 280, 752, 610, '①'),           # 子のチェック（親と同じ列・ほぼ同じ大きさ）
    (40, 280, 330, 610, '⑤'),            # 子の文字（親とほぼ同じ見た目）
    (40, 630, 380, 700, '④'),            # 開いた親ごとの追加の行
    (20, 715, 760, 850, '⑥'),            # 次の親との境目
])
save(f1, 'fig01_subtasks_now.jpg')

# ---------- 図2：タスクの追加フォーム（今）注釈 ----------
fm = load(f'{SH}/task_add_full.png').crop((0, 1000, 786, 2900))
f2 = annotate(fm, [
    (22, 205, 470, 352, '①'),            # 期限
    (22, 372, 764, 522, '②'),            # 日付を選ぶ（期限の続き）
    (312, 918, 512, 1020, '③'),          # やる日「期限の日」
    (312, 250, 448, 348, ''),            # 期限「なし」
    (22, 1045, 764, 1197, '④'),          # くり返し
    (22, 1700, 764, 1898, '⑤'),          # フォームのすぐ下に一覧
])
save(f2, 'fig02_task_form_now.jpg')

# ---------- 図3：次の予定の数珠と優先度の色 ----------
home = load(f'{SH}/home.png').crop((20, 1296, 780, 1436))
home = annotate(home, [(4, 16, 32, 124, '')])
full = load(f'{SH}/task_add_full.png')
tags = [full.crop((30, 466, 254, 534)), full.crop((30, 922, 254, 990)), full.crop((30, 3306, 254, 3374))]
strip = Image.new('RGB', (sum(t.width for t in tags) + 40, tags[0].height), (17, 40, 32)); x = 0
for t in tags: strip.paste(t, (x, 0)); x += t.width + 20
f3 = panel([(home, 'ホーム「次の予定」の左の数珠（今）'), (strip, 'タスク画面の優先度の札（同じ3色）')], gap=28,
           note='数珠のライム・空色・橙は、タスク画面では ●中・▼低・▲高 の色。ホームでは意味がないのに、意味がありそうに見える。')
save(f3, 'fig03_next_beads_now.jpg')

# ---------- 図4：1日の輪（選んだとき）注釈 ----------
ring = load(f'{SH}/ring_sel.png').crop((40, 690, 746, 1430))
f4 = annotate(ring, [
    (140, 425, 300, 560, '①'),           # つまみ（白い丸）と隠れる名前
    (395, 485, 495, 560, '②'),           # 予定の区間の白文字（歯医者）
    (165, 120, 340, 270, '③'),           # 小さな文字（空き・入浴・夕食）
    (40, 655, 670, 735, '④'),            # 凡例
])
save(f4, 'fig04_ring_now.jpg')

# ---------- 図5：SE の輪（選んだとき） ----------
se = load(f'{SH}/se_ring_sel.png').crop((0, 690, 750, 1334))
f5 = annotate(se, [(150, 420, 320, 540, '①')])
save(f5, 'fig05_ring_se.jpg')

# ---------- 図6：設定の通知の表 ----------
st = load(f'{SH}/settings_full.png').crop((0, 1060, 786, 1575))
save(st, 'fig06_settings_matrix.jpg')

# ---------- 図7：週次サマリーのアイコンと予定のタブ ----------
hm = load(f'{SH}/home.png')
a = hm.crop((600, 84, 680, 164)).resize((160, 160)); b = hm.crop((196, 1606, 276, 1686)).resize((160, 160))
f7 = panel([(a, 'ホーム右上＝週次サマリー'), (b, '下のタブ＝予定')], gap=40)
save(f7, 'fig07_icons.jpg')

# ---------- 案A：ミニタスク（今と案） ----------
n1 = load(f'{SH}/tasks_subs.png').crop((0, 380, 786, 1590)); m1 = load(f'{MK}/sub_mock.png').crop((0, 200, 786, 1410))
save(panel([(n1, '今'), (m1, '案（見本）')], title='① ミニタスク：子を一段弱く、面でまとめ、済みはたたむ', width=520,
           note='案：子の文字は一段弱い色（大きさは今の 15px）／チェック 18px（押せる範囲 44px は同じ）／子の一覧に暗い面と金の縦線／進み具合は親の行のすぐ下に小さく／\n済みの子は「済み◯件」にたたむ／「＋ 追加」は小さな文字。※見本は今のアプリに見た目を差し込んで撮ったもの（コードは変えていない）'),
     'mock01_subtasks.jpg')

# ---------- 案：タスクのフォーム（今と案） ----------
n2 = load(f'{MK}/form_now_full.png'); n2 = n2.crop((0, 1000, 786, 2650))
m2 = load(f'{MK}/form_mock.png').crop((0, 0, 786, 1590))
save(panel([(n2, '今'), (m2, '案（見本）')], title='③④ タスクの追加：日にちを1つの面にまとめ、選ぶものは帯に', width=520,
           note='案：「やる日」を上、「期限」を下に並べ、ひとことの説明を添える／「日付を選ぶ」の欄をなくし、各行の「日付…」で選ぶ（見込み時間の「時間を入力」と同じ作り）／\n「期限の日」→「決めない」／期限・優先度・見込み時間・やる日は、くり返しと同じ1本の帯に（箱 13 個 → 帯 4 本）／優先度の記号に色／フォームに地の面。'),
     'mock02_task_form.jpg')

# ---------- 案：数珠 ----------
crop = (20, 1296, 780, 1436)
nx = [(load(f'{MK}/{n}.png').crop(crop), c) for n, c in (('next_now', '今'), ('next_a', 'A 残り時間'), ('next_b', 'B 種類の色'), ('next_ab', 'A×B'))]
nx = [(annotate(im, [(4, 16, 32, 124, '')]), c) for im, c in nx]
rows = []
for i in range(0, 4, 2):
    rows.append(panel(nx[i:i + 2], gap=24))
W = max(r.width for r in rows); H = sum(r.height for r in rows)
combo = Image.new('RGB', (W, H + 220), BG); y = 0
d = ImageDraw.Draw(combo); d.text((24, 16), '② 次の予定の数珠（8:25、次は 9:00 仕事開始・あと35分）', font=font(36), fill=INK); y = 74
for r in rows: combo.paste(r, (0, y)); y += r.height
fn = font(26, bold=False)
for k, line in enumerate(['A 残り時間：4粒＝あと1時間。15分ごとに上から1粒ずつ暗くなる（35分なら3粒）。',
                          'B 種類の色：次の予定の種類を、1日の輪と同じ色で（毎日の時刻＝青緑、カレンダーの予定＝金…）。',
                          'A×B：粒の数＝あとどれくらい、色＝何の予定か。']):
    d.text((24, y + 6 + k * 40), line, font=fn, fill=INK)
save(combo.crop((0, 0, W, y + 140)), 'mock03_next_beads.jpg')

# ---------- 案：つまみ ----------
cr = (100, 1040, 560, 1300)
hs = [(load(f'{MK}/{n}.png').crop(cr), c) for n, c in (('handle_now', '今'), ('handle_a', 'A 菱形'), ('handle_b', 'B 細い板'), ('handle_c', 'C 矢じり'))]
hs = hs
save(panel(hs, title='⑥ 1日の輪のつまみ（14:00〜15:00 の予定を長押しで選んだところ）', gap=24,
           note='A：暗い菱形に白い縁、芯に金（紋章や吊り飾りの菱形と同じ形）　B：輪をまたぐ細い板と金の溝（「ここを引く」が分かる）\nC：伸ばす向きを指す矢じり（始まりは戻る向き、終わりは進む向き）。どれも押せる範囲は今と同じ直径 44px。'),
     'mock04_ring_handles.jpg')
print('ok')
