# Runbook: Upload-Post not reachable or refused

**Symptom.** `python main.py health --live` (and the pre-flight a real run makes) fails with one of:

- `Upload-Post rejected the API key (HTTP 401)` or `(HTTP 403)`: the key is wrong, revoked or out of plan.
- `Upload-Post has no profile <name> for this API key (HTTP 404)`: `UPLOAD_POST_USER` names a profile the key
  cannot see.
- `Upload-Post unreachable (<error>)`, `did not answer (HTTP 5xx)` or `gave an answer that is not a profile`:
  no usable answer from Upload-Post.

An unreachable answer is asked once more after a few seconds; a refused key (401, 403 or 404) is not. A real run's
failing probe stops the run before anything is spent; nothing was uploaded. A dry run publishes nothing, so for it
an unreachable Upload-Post is only a note, while a refused key still stops it.

**Check.**

1. Run `python main.py health --live` again. A one-off `unreachable` or `5xx` that passes now was transient.
2. Sign in to the Upload-Post dashboard as the operator. Confirm that the plan is active, that the API key matches
   the one set as `UPLOAD_POST_API_KEY` in that environment's `.env` (compare its last characters only), and that
   the profile named by `UPLOAD_POST_USER` exists with Instagram and Facebook connected.
3. If it stays `unreachable`, check the Upload-Post status page and the host's outbound network.

**Fix.**

- Refused key: create a new key in the dashboard. Put it in the environment's own `.env`, never a copied one. Then
  restart through the environment's managed task (production: the elevated procedure in `docs/deployment.md`).
- Missing profile: correct `UPLOAD_POST_USER` to the profile's exact name, then restart the same way.
- "Upload-Post needs you to re-authenticate" (the publishing check): reconnect that platform in the Upload-Post
  dashboard. No restart is needed.
- Then run `python main.py health --live` and expect `Upload-Post profile <name> OK`.
