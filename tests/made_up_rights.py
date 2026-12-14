"""Rights evidence for a made-up photo record in a test (2026-12-13).

Readiness counts only a photo the run ledger would record as rights-verified (src/credits.rights_verified): an
allowed licence and the source page it is documented on. A test that builds photo records to exercise something else
(tiers, counts, screening, layout) spreads RIGHTS into each record, so its photos are usable as real ones are. A test
about the rights rule itself builds its records whole.
"""
RIGHTS = {"license": "CC0", "source_url": "https://example.org/photo"}
