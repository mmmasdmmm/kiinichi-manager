import sys, os
sys.argv = ['compose7.py', 'shots', 'mocks', 'out']
exec(open('compose7.py', encoding='utf-8').read().split('# ---------- 図1')[0])  # 道具（font, panel, annotate, load, save）だけ読む
MB = 'mocks_b'
crop = (0, 170, 786, 1050)
a = load(f'{MB}/rp_now.png').crop(crop); b = load(f'{MB}/rp_new.png').crop(crop)
save(panel([(a, '今'), (b, '提案をまとめて入れた見本')], title='1日の輪：太く・中の件数なし・名前に輪郭・「今日」なし', width=560,
           note='輪の太さ 32 → 48（内側の半径 98 → 86、外側 130 → 134）。名前は 10px → 12px に上げ、暗い輪郭 3px。中央の「予定2件」をなくす。上の日付は「12/3(木)」だけにし、今日を見ているときは右の「今日」が選ばれた見た目（白い縁＋太字）になる。'),
     'mock05_ring_proposal.jpg')
c = load(f'{MB}/rp_sel_now.png').crop(crop); d = load(f'{MB}/rp_sel_s4.png').crop(crop)
save(panel([(c, '今'), (d, '見本（つまみは S4 二重の菱）')], title='1日の輪：予定を長押しで選んだところ', width=560,
           note='選んでいる間は、輪の内側の短い名前（朝食・昼食など）と、つまみの下に来る名前・選んだ予定の名前（中央に出ている）を消す。弧の端には白い細い線。'),
     'mock06_ring_selected.jpg')
cr = (120, 560, 560, 900)
hs = [(load(f'{MB}/{n}.png').crop(cr), cap) for n, cap in (('rp_sel_now', '今'), ('rp_sel_s1', 'S1 細い菱形'), ('rp_sel_s2', 'S2 縦長の札'), ('rp_sel_s3', 'S3 金の菱形'), ('rp_sel_s4', 'S4 二重の菱'))]
save(panel(hs, title='つまみの案（太い輪の上で）', gap=24,
           note='S1：暗い菱形に白い細い縁と金の芯　S2：輪の向きに沿った細長い札と金の溝　S3：金の菱形に細い金の外枠（いちばん目立つ。今の時刻の金の線と色がかぶる）　S4：白い縁の菱形の中に金の菱形（紋章の重なった菱形と同じ考え）。どれも押せる範囲は今と同じ直径 44px。'),
     'mock07_ring_handles_v2.jpg')
print('ok')
