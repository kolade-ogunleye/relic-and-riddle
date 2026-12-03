import sys; tree=sys.argv[1]
sys.dont_write_bytecode=True
sys.path.insert(0,tree); sys.path.insert(0,tree+'/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs, json
from src import brand
cfgs={'default':brand.DEFAULT_BRAND,'second':rs.second_brand(brand,'Montserrat'),'second-colours':rs.second_brand(brand,None),'third':rs.third_brand(brand)}
out={}
for n,c in cfgs.items():
    r=brand.caption_dim_record(c)
    out[n]={k:(round(v,3) if isinstance(v,float) else v) for k,v in r.items()}
    out[n]['problems']=brand.caption_dim_problems(c)
    print(n, r['rgb'], 'neutral', r.get('neutral_step'), 'dE bone %.3f gold %.3f on plate %.3f bone/dim %.3f'%(r['de_bone_dim'],r['de_gold_dim'],r['dim_on_plate'],r['bone_over_dim']), out[n]['problems'])
json.dump(out, open(sys.argv[2],'w'), indent=1, default=list)
