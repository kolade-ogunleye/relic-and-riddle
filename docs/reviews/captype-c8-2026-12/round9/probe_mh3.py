import sys, time, logging, json
tree = sys.argv[1]; logging.disable(logging.WARNING)
sys.dont_write_bytecode = True
sys.path.insert(0, tree); sys.path.insert(0, tree + '/docs/reviews/quality-fixes-2026-11/QF-35a')
import render_surfaces as rs
from src import brand, masthead as m
cfgs = {'default': brand.DEFAULT_BRAND, 'second': rs.second_brand(brand, 'Montserrat'),
        'second-colours': rs.second_brand(brand, None), 'third': rs.third_brand(brand)}
only = sys.argv[3].split(',') if len(sys.argv) > 3 else list(cfgs)
out = {}
w, h, x0, base, size, reach, room = m.VALIDATION_FRAME
for n in only:
    c = cfgs[n]
    t = time.time()
    with brand.use(c, validate=False):
        r = m.light_ink_record()
        drawn = {}
        grounds = [(g[0], m.validation_ground(*g[1:])) for g in m.VALIDATION_GROUNDS] + [('stress', m.stress_ground(*m.BRIGHT_STRESS[1:]))]
        for gn, g in grounds:
            rec = m.plan(g, x0, base, size, reach=reach, max_width=room, form='line')[2]
            drawn[gn] = {k: rec.get(k) for k in ('shown', 'contrast', 'best_tried', 'variant', 'best_light', 'best_dark')}
    pp = m.palette_problems(c) if n != 'default' else []
    out[n] = {'ink': r, 'drawn_line': drawn, 'problems': pp, 'notes': m.palette_notes(c) if n != 'default' else []}
    print(n, r, drawn, pp, '%.0fs' % (time.time() - t), flush=True)
json.dump(out, open(sys.argv[2], 'w'), indent=1, default=list)
