import colorsys, json
BG=(28,60,49); FREE=(244,241,232,.06)
def over(c,a,b): return tuple(round(c[i]*a+b[i]*(1-a)) for i in range(3))
base=over(FREE[:3],FREE[3],BG)
RING={'c1':(38,108,138,.85),'c2':(66,160,132,.55),'c3':(140,215,188,.62),'c4':(196,226,214,.30),'c5':(232,196,92,.70),'c6':(232,196,92,.42),'c7':(242,161,74,.55),'c8':(98,184,224,.50)}
NAMES={'c1':'睡眠','c2':'仕事','c3':'食事','c4':'入浴','c5':'予定','c6':'タスク','c7':'自由時間','c8':'そのほか(空色)'}
def L(c):
    f=lambda v:(v/255)/12.92 if v/255<=0.03928 else ((v/255+0.055)/1.055)**2.4
    return 0.2126*f(c[0])+0.7152*f(c[1])+0.0722*f(c[2])
def cr(a,b):
    la,lb=L(a),L(b); return (max(la,lb)+.05)/(min(la,lb)+.05)
def hexc(c): return '#%02x%02x%02x'%c
def hls(c): return colorsys.rgb_to_hls(*[v/255 for v in c])
def fromhls(h,l,s): return tuple(round(v*255) for v in colorsys.hls_to_rgb(h,l,s))
WHITE=(244,241,232); INK=(12,27,22)
out={}
for k,(r,g,b,a) in RING.items():
    seg=over((r,g,b),a,base)
    h,l,s=hls(seg)
    # 候補：同じ色相のごく明るい色／ごく暗い色。4.5:1 を超える範囲で、いちばん地の色に近い明るさ
    light=None
    for L_ in [x/100 for x in range(80,99)]:
        c=fromhls(h,L_,min(0.45,s+0.15))
        if cr(c,seg)>=4.5: light=c; break
    dark=None
    for L_ in [x/100 for x in range(30,4,-1)]:
        c=fromhls(h,L_,min(0.55,s+0.1))
        if cr(c,seg)>=4.5: dark=c; break
    # どちらにするか：明るい区間（輝度が高い）は暗い文字
    use = 'dark' if L(seg)>0.18 else 'light'
    pick = dark if use=='dark' else light
    if pick is None:
        if light is None and dark is None:
            cl=fromhls(h,0.98,0.2); cd=fromhls(h,0.05,0.4)
            pick,use=(cl,'light') if cr(cl,seg)>=cr(cd,seg) else (cd,'dark')
        else:
            pick = dark or light; use = 'dark' if pick==dark else 'light'
    # 同系色のにじみ（ハロー）：区間の色をさらに暗く／明るく
    halo = fromhls(h, max(0.08,l*0.45), min(0.6,s+0.1)) if use=='light' else fromhls(h, min(0.92,l+ (1-l)*0.55), min(0.5,s))
    out[k]=dict(name=NAMES[k],seg=hexc(seg),text=hexc(pick),mode=use,cr_text=round(cr(pick,seg),2),cr_white=round(cr(WHITE,seg),2),cr_ink=round(cr(INK,seg),2),halo=hexc(halo),light=hexc(light) if light else None,dark=hexc(dark) if dark else None)
for k,v in out.items(): print(k,v)
json.dump(out,open('/home/claude/work/r7/color/oncolor.json','w'),ensure_ascii=False,indent=1)
print('base',hexc(base))
