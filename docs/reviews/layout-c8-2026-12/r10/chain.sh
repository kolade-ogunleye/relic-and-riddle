#!/bin/bash
PY=${PY:-python}
DEV=${DEV:?the development checkout}
S=C:/tmp/qf-scratch-c8/layout/r10
MK=C:/tmp/qf-scratch-c8/rereview-layout/mk_social.py
TREE=${TREE:-C:/tmp/qf-scratch-c8/layout/r10/tree_a}
export PYTHONDONTWRITEBYTECODE=1
run() { # name mode palette
  echo "== $1 $(date +%T) $($TREE)" >> $S/chain.log
  (cd $TREE && /usr/bin/timeout 2400 $PY $MK $TREE $DEV $S/r/$1 $2 $3 > $S/r_$1.log 2>&1)
  echo "   exit $? $(date +%T)" >> $S/chain.log
}
for spec in "$@"; do set -- $spec; run $1 $2 $3; done
echo "== done $(date +%T)" >> $S/chain.log
