import math, json
def oklch(L,C,h):
    a=C*math.cos(math.radians(h)); b=C*math.sin(math.radians(h))
    l_=L+0.3963377774*a+0.2158037573*b; m_=L-0.1055613458*a-0.0638541728*b; s_=L-0.0894841775*a-1.2914855480*b
    l,m,s=l_**3,m_**3,s_**3
    r=4.0767416621*l-3.3077115913*m+0.2309699292*s; g=-1.2684380046*l+2.6097574011*m-0.3413193965*s; bb=-0.0041960863*l-0.7034186147*m+1.7076147010*s
    f=lambda x: 12.92*x if x<=0.0031308 else 1.055*x**(1/2.4)-0.055
    return tuple(max(0,min(255,round(f(v)*255))) for v in (r,g,bb))
def L(c):
    f=lambda v:(v/255)/12.92 if v/255<=0.03928 else ((v/255+0.055)/1.055)**2.4
    return 0.2126*f(c[0])+0.7152*f(c[1])+0.0722*f(c[2])
def cr(a,b): la,lb=L(a),L(b); return (max(la,lb)+.05)/(min(la,lb)+.05)
hexc=lambda c:'#%02x%02x%02x'%c
TXT=(244,241,232)
spec={'c1':('深い青緑(睡眠)',.52,.085,235),'c2':('青緑(仕事)',.60,.10,168),'c3':('明るい青緑(食事)',.78,.10,165),'c4':('淡い青緑(入浴)',.68,.07,205),
      'c5':('金(予定)',.80,.13,90),'c6':('淡い金(タスク)',.66,.10,110),'c7':('琥珀(自由時間)',.70,.13,60),'c8':('空色',.72,.10,235)}
out={}
for k,(n,l,c,h) in spec.items():
    seg=oklch(l,c,h)
    ll=l-0.07; chip=oklch(ll,c*0.8,h)
    while cr(TXT,chip)<5.0: ll-=0.01; chip=oklch(ll,c*0.8,h)
    out[k]=dict(name=n,seg=hexc(seg),chip=hexc(chip),chip_cr=round(cr(TXT,chip),2),oklch=f'oklch({l} {c} {h})',chipL=round(ll,2))
    print(k,out[k])
json.dump(out,open('solid_colors.json','w'),ensure_ascii=False,indent=1)
print(','.join(v['seg'] for v in out.values()))
