import sys; tree=sys.argv[1]
sys.dont_write_bytecode=True
sys.path.insert(0,tree); sys.path.insert(0,tree+'/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs
from src import brand
from src.brand_system import validate_display
from src.masthead import palette_problems
cfgs={'default':brand.DEFAULT_BRAND,'second':rs.second_brand(brand,'Montserrat'),'second-colours':rs.second_brand(brand,None)}
for n,c in cfgs.items():
    r=brand.caption_dim_record(c)
    print(n,'GOLD',c.colour('GOLD'),'BONE',c.colour('BONE'),'STONE_LT',c.colour('STONE_LT'),'INK',c.colour('INK'))
    print('  dim',r['rgb'],'step',r['step'],'plate',r['plate'],'dim_on_plate %.2f bone/dim %.2f gold/dim %.2f dE bone %.1f dE gold %.1f'%(r['dim_on_plate'],r['bone_over_dim'],r['gold_over_dim'],r['de_bone_dim'],r['de_gold_dim']))
    print('  L*a*b* bone',[round(x,1) for x in brand._lab(c.colour('BONE'))],'gold',[round(x,1) for x in brand._lab(c.colour('GOLD'))],'dim',[round(x,1) for x in brand._lab(r['rgb'])])
    for nm,f in (('display',validate_display),('mapfill',brand.map_fill_problems),('handoff',brand.handoff_problems),('capdim',brand.caption_dim_problems),('palette',palette_problems)):
        p=f(c); print('  ',nm,len(p),[x[:160] for x in p[:3]])
