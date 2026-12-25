# Short captions and the public credits page

A post's caption carries one credit line. The complete credits of its photos and music stand on a public page of the
episode, `<site>/<channel>/<episode>`. This replaces the ruling of 2026-11-14 that every full credit stands in the
caption (owner's decision, 2026-12-24).

It is **off** until the site's address is set (the channel's section and name have defaults). While it is off, every
caption is exactly as before. `python main.py credits-pages status` says whether it is on, or what is missing.

## What a post does

1. The review card shows both forms of the post: the short captions, with "caption 372 of 400" and the page's address,
   and the captions with the full credits. Approve covers both.
2. Approve publishes the episode's page.
3. At the slot the page is read over HTTPS. It must show every credit of this very version: title, author, source,
   licence with its link, and what was changed; the share-alike licence; the music.
4. Only then do the short captions go out. In every other case (page not set up, not live, not complete, setting changed
   since the review) the captions with the full credits go out. A post is never held for the page, and never goes out
   without its credits.

The credit line is the same on every platform and always ends with the page's address: "📷 A, B and 3 more (CC BY / BY-SA,
cropped). 🎵 C (CC BY, edited). Credits: <address>". Photographers with a photo on a licence older than 4.0, and a museum
whose terms ask for its name, always stand in the line; the others while they fit. A credit never rests on a comment.
Facebook's caption is at most 400 characters with that line, the others' at most 480. Where the kept words do not name
the subject, its name opens the caption ("Gol Gumbaz: ...").

Edit text offers the whole stored caption without its credits. Both forms of the post are made from what is sent back.

With a share-alike picture (CC BY-SA) the post also offers our own edit of the pictures under CC BY-SA 4.0, never the
sound: the terms of our voice and music providers do not let us pass it on. The line then reads "(CC BY / BY-SA, cropped;
picture edit BY-SA 4.0)", the full captions have the whole sentence, and the page says what is and is not covered.
A post approved with the earlier sentence ("This video is licensed CC BY-SA 4.0") goes out as it was approved.

An approval made by an earlier release has no short captions and posts exactly what was approved. After a rollback to
such a release, a card from this one posts its full credits, since only that form is read. The documentary keeps its
description credits.

## The site

Several channels share one repository and one site. This program writes only inside its own section,
`<CREDITS_PAGE_CHANNEL_SLUG>/`: a page for each episode, a `credits.json` beside it (the page's source) and the section's
index. It never writes the root index, which is kept by hand, or another channel's files. A push that another channel
overtook is made again on top of theirs, at most four times, never forced. The branch may not be `main` or `master`.

An episode keeps its address for good: its topic's name where that fits in 24 characters, else the name cut to fit, with
four characters of a digest. A new version of an episode joins its page, and an older version stays while it is posted or
may still be. A page's first line says whose it is and of which episode. Commits carry the neutral author of the
settings, never the machine's git identity.

## Settings (`.env`, listed in `.env.example`)

| Setting | Value |
| --- | --- |
| `CREDITS_PAGE_BASE_URL` | `https://getbestcontent.github.io` |
| `CREDITS_PAGE_CHANNEL_SLUG` | `rr`: short, because every caption prints it, and permanent |
| `CREDITS_PAGE_CHANNEL_NAME` | `Relic & Riddle` |
| `CREDITS_CONTACT` | the address for corrections, printed exactly as it is; empty: no such line |
| `CREDITS_PAGE_GIT_REMOTE` | `git@github.com:getbestcontent/getbestcontent.github.io.git` |
| `CREDITS_PAGE_GIT_BRANCH` | `pages` |
| `CREDITS_PAGE_DEPLOY_KEY` | the path of the deploy key's private file |
| `CREDITS_PAGE_KNOWN_HOSTS` | the path of a file that names github.com's host key |
| `CREDITS_PAGE_COMMIT_NAME`, `CREDITS_PAGE_COMMIT_EMAIL` | a neutral author; the defaults are neutral |

The contact is printed on a public page. Use an address meant for the public.

## Connecting production (the owner's steps)

The key is made on the production machine and its private file never leaves it. It can write to this one repository and
nothing else.

1. **GitHub Pages**: in the repository, Settings, Pages: source "Deploy from a branch", branch `pages`, folder `/ (root)`,
   and "Enforce HTTPS" on.
2. **The folder**, in an elevated PowerShell on the production machine, readable by the pipeline's service account only:

   ```powershell
   $dir = 'C:\ProgramData\RelicAndRiddle\credits-page'
   New-Item -ItemType Directory -Force $dir
   icacls $dir /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' 'LAB\rr-pipeline$:(OI)(CI)R'
   ```

3. **The key**, without a passphrase because the service cannot type one:

   ```powershell
   ssh-keygen -t ed25519 -f "$dir\deploy_key" -C 'credits page, production' -N '""'
   icacls "$dir\deploy_key"
   ```

   The second line must list SYSTEM, Administrators and `LAB\rr-pipeline$` only. If `ssh` refuses the file as "too open"
   when it runs as the service, the service account must be its owner or the file's only other reader.
4. **GitHub's host key**: `ssh-keyscan -t ed25519 github.com | Out-File -Encoding ascii "$dir\known_hosts"`, then
   `ssh-keygen -lf "$dir\known_hosts"`. Compare the fingerprint with the one GitHub publishes ("GitHub's SSH key
   fingerprints" in its documentation) before using it.
5. **The deploy key**: in that repository only, Settings, Deploy keys, Add: paste `deploy_key.pub`, tick "Allow write
   access". Do not add it to an account: an account's key reaches every repository of the account.
6. **Protect the rest**: a branch rule on `main` that refuses pushes, so the key can change the publishing branch only.
7. **The network**: production must reach `github.com` on port 22 (the push) and the site on port 443 (the check). If
   port 22 is closed, use `ssh://git@ssh.github.com:443/getbestcontent/getbestcontent.github.io.git` as the remote and
   scan that host and port in step 4.
8. **The settings** above in production's `.env`, then the normal restart.
9. **Check**: `python main.py credits-pages status` says it is on. Then
   `python main.py credits-pages backfill --out <folder>` writes the pages of past episodes as files to look at, and
   `python main.py credits-pages backfill --push` publishes them, run as the service account so the key can be read.

Development keeps these settings empty, or sets them without a remote: it must not publish to production's section.

## Turning it off, and revoking the key

- **Off**: empty `CREDITS_PAGE_BASE_URL` and restart. Every later post carries its full credits, including posts already
  approved. **The published pages must stay**: posts that are out name them.
- **Revoke**: in the repository, Settings, Deploy keys, Delete. It takes effect at once and touches nothing else. Then
  delete `deploy_key` and `deploy_key.pub` on the production machine. Posts whose page is already live go on with the
  short captions; new ones carry their full credits.
- **If the key may have leaked**: revoke it first, then look at the commits on `pages`, restore any page that was changed,
  and make a new key with steps 3 and 5.
