import json, sys
NC = ("cover", "debate", "colossal_stat")
for tag in sys.argv[1:]:
    d = json.load(open(f"an_{tag}.json"))
    print("==", tag)
    decks = {}
    for k, v in d.items():
        if v["kind"] == "story":
            continue
        decks.setdefault((v["run"], v["kind"]), []).append((k[-2:], v))
    n3 = 0
    for (run, kind), rows in sorted(decks.items()):
        cont = sorted({(v["band_edge"], v["stack_top"]) for s, v in rows if v["archetype"] not in NC})
        tops = sorted({v["stack_top"] for s, v in rows if v["archetype"] not in NC})
        nc = sorted({(v["archetype"][:4], v["band_edge"], v["stack_top"]) for s, v in rows if v["archetype"] in NC})
        n3 += len(tops) > 2
        print(run, kind, "content (edge,top):", cont, "| non-content:", nc)
    he = {k: v["hard_edge"] for k, v in d.items() if v.get("hard_edge")}
    top_edges = {k: [y for y in v if y < 300] for k, v in he.items()}
    print("decks with >2 content type tops:", n3, "| hard-edge slides:", len(he), "| hard edges above y300 (window tops under a band):",
          sum(1 for v in top_edges.values() if v), "| other rows:", sorted({y for v in he.values() for y in v if y >= 300}),
          "| ink bands:", sum(1 for v in d.values() if v.get("ink_band")))
