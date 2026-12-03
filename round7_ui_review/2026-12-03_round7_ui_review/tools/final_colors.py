exec(open('oncolor.py').read().split("WHITE=(244,241,232)")[0])
import json
RING2=dict(RING); RING2['c6']=(232,196,92,.36); RING2['c7']=(242,161,74,.60); RING2['c8']=(98,184,224,.44)
out={}
for k,(r,g,b,a) in RING2.items():
    seg=over((r,g,b),a,base); h,l,s=hls(seg)
    def best(Ls,sat):
        for L_ in Ls:
            c=fromhls(h,L_,sat)
            if cr(c,seg)>=4.5: return c
        return fromhls(h,Ls[-1],sat)
    lt=best([0.94,0.95,0.96,0.97,0.98],0.38); dk=best([0.13,0.11,0.09,0.07,0.05],0.45)
    cl,cd=cr(lt,seg),cr(dk,seg)
    mode,txt,c=('light',lt,cl) if cl>=cd else ('dark',dk,cd)
    # にじみ：文字と同じ側（明るい文字なら区間より暗い同系色、暗い文字なら明るい同系色）
    halo=fromhls(h,max(0.07,l*0.5),min(0.6,s+0.1)) if mode=='light' else fromhls(h,min(0.9,l+(1-l)*0.5),min(0.5,s))
    out[k]=dict(name=NAMES[k],alpha=a,seg=hexc(seg),text=hexc(txt),mode=mode,contrast=round(c,2),halo=hexc(halo),rgba=f'rgba({r}, {g}, {b}, {a})')
    print(k,out[k])
json.dump(out,open('final_colors.json','w'),ensure_ascii=False,indent=1)
