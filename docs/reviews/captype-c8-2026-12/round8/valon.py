import sys; tree=sys.argv[1]
sys.dont_write_bytecode=True
sys.path.insert(0,tree); sys.path.insert(0,tree+'/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs, json
from src import brand
cfgs={'third':rs.third_brand(brand)}
out={}
for n,c in cfgs.items():
    try:
        w=rs.configure_validated(brand,c,n); out[n]={'configured':True,'waived':{k:{'reason':v['reason'],'n':len(v['problems']),'problems':[p[:300] for p in v['problems']]} for k,v in w.items()}}
    except Exception as e:
        out[n]={'configured':False,'refused':str(e)[:1500]}
    brand.configure(None)
    print(n, out[n].get('configured'), {k:v['n'] for k,v in out[n].get('waived',{}).items()}, out[n].get('refused','')[:300], flush=True)
json.dump(out, open(sys.argv[2],'w'), indent=1)
