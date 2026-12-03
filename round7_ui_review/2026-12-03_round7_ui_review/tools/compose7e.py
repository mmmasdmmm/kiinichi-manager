import sys, json
sys.argv = ['compose7.py', 'shots', 'mocks', 'out']
exec(open('compose7.py', encoding='utf-8').read().split('# ---------- 図1')[0])
def r(p): return load(p).crop((40, 62, 746, 732))
# 色の見本の帯
C = json.load(open('color/solid_colors.json', encoding='utf-8'))
sw = Image.new('RGB', (1640, 150), BG); d = ImageDraw.Draw(sw); f = font(22, bold=False); x = 24
for k, v in C.items():
    seg = tuple(int(v['seg'][i:i+2], 16) for i in (1, 3, 5)); chip = tuple(int(v['chip'][i:i+2], 16) for i in (1, 3, 5))
    d.rectangle((x, 10, x + 180, 70), fill=seg); d.rounded_rectangle((x + 40, 26, x + 140, 54), radius=7, fill=chip)
    d.text((x + 62, 27), '名前', font=font(20), fill=(244, 241, 232))
    d.text((x, 78), v['name'], font=f, fill=INK); d.text((x, 108), f"{v['seg']} / 札 {v['chip']}", font=font(18, bold=False), fill=INK); x += 200
top = panel([(r('mocks_d/d_chip.png'), '今（半透明の色）'), (r('mocks_e/e_solid.png'), '案：不透明の色'), (r('mocks_e/e_solid_disc.png'), '参考：輪の後ろに暗い円盤')],
            title='1日の輪の色：地の色を混ぜない、不透明の色にする', width=520,
            note='今の8色は半透明で、地の緑が混ざって濁る。案は8色を最初から不透明の色で決め直したもの（OKLCH で明るさ・鮮やかさをそろえ、青緑の系統と金の系統は D-111 のまま）。札は各色を深くした色で、白い文字と 5:1 以上。右の暗い円盤は色はさらに締まるが、輪の周りが重くなるので採らない。')
W = max(top.width, sw.width); out_im = Image.new('RGB', (W, top.height + sw.height), BG); out_im.paste(top, (0, 0)); out_im.paste(sw, (0, top.height))
save(out_im, 'mock13_ring_solid_colors.jpg')
save(panel([(r('mocks_e/e_sel.png'), '案の色で予定を選んだところ（つまみ W2）')], width=560), 'mock14_ring_solid_selected.jpg')
print('ok')
