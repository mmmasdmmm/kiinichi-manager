import sys
sys.argv = ['compose7.py', 'shots', 'mocks', 'out']
exec(open('compose7.py', encoding='utf-8').read().split('# ---------- 図1')[0])
MC = 'mocks_c'
top = {k: 132 for k in ('c_black', 'c_l1', 'c_l2', 'c_l1_gap', 'c_sel_w1', 'c_sel_w2', 'c_sel_w3')}
def ring(n): t = top[n]; return load(f'{MC}/{n}.png').crop((40, t - 70, 746, t + 600))
save(panel([(ring('c_black'), '前回の見本（黒い縁）'), (ring('c_l1'), '案：同系色の文字＋弧の中'), (ring('c_l1_gap'), '案＋区切りの細い隙間')],
           title='1日の輪：短い予定の名前を弧の中へ、文字は区間と同じ色みで', width=520,
           note='文字の色：暗い区間（睡眠・仕事・入浴・タスク・そのほか）は区間と同じ色みのごく明るい色、明るい区間（食事・予定・自由時間）は同じ色みのごく暗い色。輪郭は使わず、どれも 4.5:1 以上。名前の向き：入るなら横書き → 12時・6時の近くは縦書き → それも入らなければ輪の向きに傾ける → それでも入らなければ「…」で短く、2文字も入らなければ出さない（押すと中央に出る・下の一覧にある）。右は区間と区間の間に地の色の細い隙間（1.6）を入れたもの。'),
     'mock08_ring_labels.jpg')
def hz(n):
    t = top[n]; im = load(f'{MC}/{n}.png').crop((170, t + 330, 400, t + 520)); return im.resize((im.width * 2, im.height * 2))
save(panel([(hz('c_sel_w1'), 'W1 白＋深緑の溝'), (hz('c_sel_w2'), 'W2 真珠色＋金の縁'), (hz('c_sel_w3'), 'W3 白＋金の菱形')],
           title='つまみ：縦長の札（S2）を白系に（2倍に拡大）', gap=28,
           note='W1：白い札に深緑の溝 2 本（つまむ所が分かる）　W2：白から生成りへのごく弱いグラデーションに金の細い縁と金の溝（金の差し色とそろう）　W3：白い札の真ん中に小さな金の菱形だけ。どれも黒い縁は使わず、輪の地と同じ深緑がかった柔らかい影で浮かせる。押せる範囲は直径 44px のまま。'),
     'mock09_ring_handles_white.jpg')
save(panel([(ring('c_sel_w2'), '予定を選んだところ（W2）')], width=560,
           note='選んでいる間は、選んだ予定の名前（中央に出ている）と、つまみの下の名前を消す。弧の端には白い細い線。'),
     'mock10_ring_selected_w2.jpg')
print('ok')
