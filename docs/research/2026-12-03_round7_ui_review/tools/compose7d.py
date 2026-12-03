import sys
sys.argv = ['compose7.py', 'shots', 'mocks', 'out']
exec(open('compose7.py', encoding='utf-8').read().split('# ---------- 図1')[0])
def r(n): return load(f'mocks_d/{n}.png').crop((40, 62, 746, 732))
save(panel([(load('mocks_c/c_l1.png').crop((40, 62, 746, 732)), '前回の案'), (r('d_chip'), '今回：名前の札'), (r('d_sel_w2'), '選んだところ（つまみ W2）')],
           title='1日の輪：横書きの名前の札（文字は全部同じ白、札は区間と同じ色みの濃い色、角丸）', width=520,
           note='文字はすべて生成りの白（#f4f1e8）。札の色は区間と同じ色相で少し深くした色（どれも文字と 5:1 以上）。向きは横で固定、弧からはみ出してもよい。札どうしが重なるときは、後に置く（弧が短い）方を輪の外側か内側へ半段ずらす。「空き」は札にしない。'),
     'mock11_ring_chips.jpg')
save(panel([(r('d_chip_gap'), '札＋区切りの細い隙間'), (load('mocks_d/d_se_chip.png').crop((0, 40, 750, 720)), 'SE（375×667）')], width=520), 'mock12_ring_chips_extra.jpg')
print('ok')
