import sys; tree=sys.argv[1]
sys.dont_write_bytecode=True
sys.path.insert(0,tree); sys.path.insert(0,tree+'/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs
from src import brand, masthead as m
from src.brand_system import tok
cfgs={'second':rs.second_brand(brand,'Montserrat'),'second-colours':rs.second_brand(brand,None)}
def dflt_with(text, pal=None):
    return brand.DEFAULT_BRAND.derive('probe', palette=pal or {}, text={'masthead':text})
d=brand.DEFAULT_BRAND
sw=lambda v:(v[2],v[1],v[0])
extra={'default+SECOND name':dflt_with('SECOND TEST BRAND'),
 'default name, second BONE':dflt_with(d.text.get('masthead'),{'BONE':sw(d.colour('BONE'))}),
 'default name, second INK':dflt_with(d.text.get('masthead'),{'INK':sw(d.colour('INK'))}),
 'default name, second BONE+INK':dflt_with(d.text.get('masthead'),{'BONE':sw(d.colour('BONE')),'INK':sw(d.colour('INK'))}),
 'second, default INK':cfgs['second-colours'].derive('p2',palette={'INK':d.colour('INK')}),
 'second, default BONE':cfgs['second-colours'].derive('p3',palette={'BONE':d.colour('BONE')}),
 'second, default BONE+INK':cfgs['second-colours'].derive('p4',palette={'BONE':d.colour('BONE'),'INK':d.colour('INK')}),
}
print('default text', d.text.get('masthead'), 'gate', tok('contrast.masthead_gate'))
w,h,x0,base,size,reach,room=m.VALIDATION_FRAME
for n,c in list(cfgs.items())+list(extra.items()):
    with brand.use(c, validate=False):
        g=m.stress_ground(*m.BRIGHT_STRESS[1:])
        _,_,rec=m.plan(g,x0,base,size,reach=reach,max_width=room,form='line')
        print(n, {k:rec.get(k) for k in ('shown','variant','contrast','best_tried','best_step','best_dark','best_light','halo','halo_exception','fit_floor_px','margin_short')}, 'BONE',brand.colour('BONE') if hasattr(brand,'colour') else c.colour('BONE'),'INK',c.colour('INK'),'shade',tok('plate.shade') , flush=True)
