# Narrator listening qualification

The operator completed the anonymous three-script comparison on 2026-11-07 and
selected **B**, approving its 30-second sample. B is the existing designated
Relic & Riddle narrator, `Lw3t0NVPjUgkx9YLkoH0`. The narrator role is retained.
This is human listening evidence; independent implementation review and release
validation remain separate gates.

| Candidate | Warmth / 5 | Pace / 5 | Pronunciation / 5 | Identity |
| --- | ---: | ---: | ---: | --- |
| A | 3.67 | 4.33 | 4.33 | Existing alternate, preview 1 |
| **B** | **4.67** | **4.67** | **4.67** | **Existing narrator, preview 2** |
| C | 4.33 | 4.33 | 4.33 | Existing alternate, preview 3 |

Each dimension averages three scores, one per script. These scores record one
operator's preferences, not a population study or an automatic pronunciation
accuracy benchmark. The operator made the selection explicitly; no score threshold
or automated transcription substituted for that decision.

Selection reasons, preserved verbatim:

> Beyond its warmth, pace, and pronunciation strength, it also strikes a good balance between a documentary voice and accent that probably appeals to native English speakers.

The operator described B as "Natural" on all three scripts. All 27 scores and
nine observations are preserved unchanged in [the original review](listening/review.json).

## Reproducible evidence

- Frozen inputs: [listening-plan.json](listening-plan.json), three excerpts and three existing voices.
- Presented clips: [manifest.json](listening/manifest.json), nine original MP3 files.
- Anonymous identity mapping: [blind-key.json](listening/blind-key.json), revealed after submission.
- Selected sample: [sample-B.wav](listening/audio/sample-B.wav), exactly 30 seconds from the start of S2-B, decoded to 24-bit PCM without another synthesis request.
- Request and account evidence: [capture-receipt.json](listening/capture-receipt.json), [metadata-receipt.json](listening/metadata-receipt.json), and [profile.json](listening/profile.json).
- Validation: the QF-78 root-only `measure.py` verifies the original review, input/profile/account/capture hashes, nine complete score sets, audio decoding and format, selected identity and the approved sample.

Original review SHA-256:
`2264cc49c2f39c4c4fc52ee4a7bec3c58726c80c5f0bad793a22172cab404fea`

Approved sample SHA-256:
`e2495a5f20cc8b2099b3add19203848fb76be851848a64f69ba7b2ece810698f`

## Capture scope and limits

The operator explicitly approved four metadata requests and nine generation
requests, with no retries and a USD5 ceiling. All nine requests succeeded.
The conservative reservation was USD2.3385; it is not a measured invoice charge.
Response `character-cost` headers total 2,058 units for 4,677 input characters.
The account had sufficient included allowance and usage extensions disabled.
There were no repeated account checks, fallback takes or post-selection rerolls.

All candidates used `eleven_v4`, speed 1.0, stability 0.65, similarity 0.85,
seed 1 and 44.1 kHz mono MP3 at 192 kbps. These are the approved QF-08 candidate
settings. The deployed production source still used stability 0.50 and omitted
an explicit format and seed. The profile preserves that distinction; this
comparison does not claim the pending audio settings were already deployed.
The selected narrator matches production's configured voice. Actual environment
files, provider controls, service tasks and deployed code were not changed.

The capture used the explicitly authorized development credential at runtime.
No credential or complete environment file is part of this evidence. The live
authorization is exhausted; reproducing the audit uses committed audio and makes
no provider calls. Synthesizing new takes would require a new authorization.
