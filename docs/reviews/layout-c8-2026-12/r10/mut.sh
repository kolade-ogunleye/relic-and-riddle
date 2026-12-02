#!/bin/bash
# mut.sh: each mutation in its own scratch export of the worktree; the round-10 credit tests must fail on each
PY=${PY:-python}
R=C:/tmp/qf-scratch-c8/layout/r10
W=C:/tmp/qf-w-layout-c8
export PYTHONDONTWRITEBYTECODE=1
mut() { # name python-replace-old python-replace-new file
  T=$R/mut_$1; rm -rf $T; mkdir -p $T
  (cd $W && git archive HEAD | tar -x -C $T); cp $W/tests/test_layout_c8_r10.py $T/tests/
  $PY - "$T/$4" "$2" "$3" <<'P'
import sys
p, old, new = sys.argv[1:4]
s = open(p, encoding="utf-8", newline="").read()
assert s.count(old) == 1, ("not unique", old)
open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new))
P
  (cd $T && /usr/bin/timeout 900 $PY -m pytest -q -p no:cacheprovider tests/test_layout_c8_r10.py 2>&1 | tail -1 | sed "s/^/$1: /") >> $R/mut.log
  rm -rf $T
}
: > $R/mut.log
mut credit_not_drawn "im, plates = story_credit_plates(im, x, c_top" "_im_kept, plates = story_credit_plates(im.copy(), x, c_top" src/multi_format.py
mut pd_rule_for_all "    if not needs_attribution(entry):
        return {\"required\": False, \"reason\": \"licence asks for no attribution\"" "    if True:
        return {\"required\": False, \"reason\": \"licence asks for no attribution\"" src/multi_format.py
mut gate_trusts_record "        if not expected[\"required\"]:
            continue
        if drawn.get(\"lines\")" "        if not expected[\"required\"] or not drawn.get(\"lines\"):
            continue
        if drawn.get(\"lines\")" src/multi_format.py
cat $R/mut.log
