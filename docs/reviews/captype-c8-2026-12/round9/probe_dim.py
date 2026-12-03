import sys; tree=sys.argv[1]
sys.dont_write_bytecode=True
sys.path.insert(0,tree); sys.path.insert(0,tree+'/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs
from src import brand
cfgs={'default':brand.DEFAULT_BRAND,'second':rs.second_brand(brand,'Montserrat'),'second-colours':rs.second_brand(brand,None),'third':rs.third_brand(brand)}
for n,c in cfgs.items():
    r=brand.caption_dim_record(c)
    bone,gold,plate=c.colour('BONE'),c.colour('GOLD'),r['plate']
    print(n,'bone',bone,'gold',gold,'INK',c.colour('INK'),'INK2',c.colour('INK2'),'plate',plate,'dim',r['rgb'],'neutral',r['neutral_step'],'bone %.3f gold %.3f margin %.3f'%(r['de_bone_dim'],r['de_gold_dim'],r['de_gold_dim']-r['de_bone_dim']), 'onplate %.3f'%r['dim_on_plate'])
    # undimmed-by-neutral lightness-only dim
    base=c.colour('STONE_LT')
    best=None
    for k in range(101):
        s=k/100; cc=tuple(round(b*(1-s)+p*s) for b,p in zip(base,plate))
        if brand._ratio(cc,plate)+1e-12<5.0: break
        best=cc
    g=brand._grey_of(best)
    for k in range(0,101,10):
        t=k/100; cc=tuple(round(v*(1-t)+gg*t) for v,gg in zip(best,g))
        print('   t=%.2f'%t, cc, 'onplate %.3f bone %.3f gold %.3f margin %.3f'%(brand._ratio(cc,plate),brand.delta_e2000(bone,cc),brand.delta_e2000(gold,cc),brand.delta_e2000(gold,cc)-brand.delta_e2000(bone,cc)))
