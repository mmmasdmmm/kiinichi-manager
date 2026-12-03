exec(open('oncolor.py').read().split("WHITE=(244,241,232)")[0])
import json
d=json.load(open('final_colors.json'))
TXT=(244,241,232)
for k,v in d.items():
    seg=tuple(int(v['seg'][i:i+2],16) for i in (1,3,5)); h,l,s=hls(seg)
    L_=l-0.07; c=fromhls(h,L_,min(0.6,s*1.1))
    while cr(TXT,c)<5.0 and L_>0.05:
        L_-=0.01; c=fromhls(h,L_,min(0.6,s*1.1))
    v['chip']=hexc(c); v['chip_cr']=round(cr(TXT,c),2)
    print(k,v['name'],v['seg'],'->',v['chip'],v['chip_cr'])
json.dump(d,open('final_colors.json','w'),ensure_ascii=False,indent=1)
