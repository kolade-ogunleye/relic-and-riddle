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
index. It never writes the root index, which is kept by hand, or another channel's files. The branch may not be `main` or
`master`.

It publishes through GitHub's API over https with one token (`src/github_branch.py`); production's service account has
no git, by design. One publishing is one commit with every changed file, and none when nothing changed. Where another
channel published first, ours is made again on top of theirs, at most four times, never forced. Before the branch moves,
the files GitHub stored are compared with the ones sent, and everything outside the section must be as it was. This
machine's copy of the section is brought up to date from the branch before each publishing: a page changed by hand on
GitHub is made again from its `credits.json`, and a damaged `credits.json` stops the publishing.

When a publishing fails, no post waits for it: a post whose page is not up carries its full credits. A booked episode's
page is tried again every half hour, six times in all; from the third time the bot says why, once. After six times,
`python main.py credits-pages backfill <run> --push` publishes it.

An episode keeps its address for good: its topic's name where that fits in 24 characters, else the name cut to fit, with
four characters of a digest. A new version of an episode joins its page, and an older version stays while it is posted or
may still be. A page's first line says whose it is and of which episode. Commits carry the neutral author of the
settings, never a person's.

## Settings (`.env`, listed in `.env.example`)

| Setting | Value |
| --- | --- |
| `CREDITS_PAGE_BASE_URL` | `https://getbestcontent.github.io` |
| `CREDITS_PAGE_CHANNEL_SLUG` | `rr`: short, because every caption prints it, and permanent |
| `CREDITS_PAGE_CHANNEL_NAME` | `Relic & Riddle` |
| `CREDITS_CONTACT` | the address for corrections, printed exactly as it is; empty: no such line |
| `CREDITS_PAGE_GIT_REMOTE` | `git@github.com:getbestcontent/getbestcontent.github.io.git` |
| `CREDITS_PAGE_GIT_BRANCH` | `pages` |
| `CREDITS_PAGE_TOKEN` | the token of step 1 below. A secret: it is masked in the logs and never printed |
| `CREDITS_PAGE_COMMIT_NAME`, `CREDITS_PAGE_COMMIT_EMAIL` | a neutral author; the defaults are neutral |

The contact is printed on a public page. Use an address meant for the public. `CREDITS_PAGE_DEPLOY_KEY` and
`CREDITS_PAGE_KNOWN_HOSTS`, the settings of the earlier way with git, are no longer read: a line left in `.env` does
nothing.

## Connecting production

Five steps, about ten minutes. GitHub already serves the site from the branch `pages`, so nothing is set up there. The
token can write to this one repository and nothing else.

1. **Make the token.** Signed in to GitHub as an owner of the organisation, open
   [this page](https://github.com/settings/personal-access-tokens/new?name=Credits+pages&description=Publishes+the+public+credits+pages&target_name=getbestcontent&expires_in=365&contents=write).
   The name, the owner `getbestcontent`, 365 days and "Contents: Read and write" are filled in. Under **Repository access**
   choose **Only select repositories** and pick `getbestcontent.github.io`. Under **Permissions** there must be only
   *Contents: Read and write* and *Metadata: Read-only* (GitHub adds that one). Click **Generate token**.
2. **Copy it** with the button beside it. GitHub shows it once. It begins with `github_pat_`. Do not put it in a chat or
   a file.
3. **Give it to production.** On the production machine open PowerShell with "Run as administrator" and paste this whole
   block, with nothing after it. It asks for the token: paste it there and press Enter (only stars are shown).

   ```powershell
   # credits page settings
   & {
       $ErrorActionPreference = 'Stop'
       $app = [string](Get-Content -LiteralPath 'C:\ProgramData\HNSHL\ContentRuntime\launch.json' -Raw | ConvertFrom-Json).app_root
       $file = Join-Path $app '.env'
       $token = [Net.NetworkCredential]::new('', (Read-Host -AsSecureString 'Paste the token, then Enter')).Password.Trim()
       if ($token -notmatch '^github_pat_[A-Za-z0-9_]{20,240}$') { throw 'That is not a whole fine-grained token. Nothing was changed.' }
       $new = [ordered]@{
           CREDITS_PAGE_BASE_URL     = 'https://getbestcontent.github.io'
           CREDITS_PAGE_CHANNEL_SLUG = 'rr'
           CREDITS_PAGE_CHANNEL_NAME = 'Relic & Riddle'
           CREDITS_PAGE_GIT_REMOTE   = 'git@github.com:getbestcontent/getbestcontent.github.io.git'
           CREDITS_PAGE_GIT_BRANCH   = 'pages'
           CREDITS_PAGE_TOKEN        = $token
       }
       $text = [IO.File]::ReadAllText($file)
       $end = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
       foreach ($name in $new.Keys) {
           $at = [regex]"(?m)^[ \t]*(?:export[ \t]+)?$name[ \t]*=[^\r\n]*"
           $line = "$name=$($new[$name])"
           if ($at.IsMatch($text)) { $text = $at.Replace($text, $line, 1) }
           else { $text = $text.TrimEnd("`r", "`n") + $end + $line + $end }
       }
       [IO.File]::WriteAllText($file, $text)
       Write-Host 'The credits page settings are in place. Now restart production.'
   }
   ```

4. **Restart production** with the block "Changing a setting: restart only" of `docs/deployment.md`.
5. **Check**, in the same window:

   ```powershell
   $app = [string](Get-Content -LiteralPath 'C:\ProgramData\HNSHL\ContentRuntime\launch.json' -Raw | ConvertFrom-Json).app_root
   & "$app\.venv\Scripts\python.exe" "$app\main.py" credits-pages status
   ```

   It must say "Short captions are on" and "The token can read the branch pages and may write to the repository", with the
   date the token ends. To prove the writing it stores one short text at GitHub that no page, branch or history shows,
   the same one each time. The first approved episode then puts its page up.

**Protect `main`, once.** The token may write to every branch of the repository, so a rule keeps `main` out of its reach:
in the repository, Settings, Rules, Rulesets, **New ruleset**, **New branch ruleset**. Name it "main is closed", set
Enforcement status to **Active** and leave the bypass list empty. Under Target branches choose Add target, **Include by
pattern**, `main` (not "Include default branch": that is `pages`). Tick **Restrict creations**, **Restrict updates** and
**Restrict deletions**, then **Create**.

`CREDITS_CONTACT`, the address for corrections, is yours to add in `.env`; without it the pages have no such line. Pages for
the episodes already posted: the command of step 5 with `credits-pages backfill --out <folder>` writes them as files to
look at, and with `credits-pages backfill --push` publishes them.

**When the token ends.** The bot says so once, 14 days before, and `status` always shows the date. Make a new token with
steps 1 to 4. The bot also says once when GitHub no longer accepts the token.

Development keeps the repository and the token empty: it must not publish to production's section.

## Turning it off, revoking

- **Off**: empty `CREDITS_PAGE_BASE_URL` in `.env` and restart. Every later post carries its full credits, including posts
  already approved. **The published pages must stay**: posts that are out name them.
- **Revoke the token**: on GitHub, your picture, Settings, Developer settings, Personal access tokens, Fine-grained
  tokens, "Credits pages", **Delete**. It takes effect at once and touches nothing else. Posts whose page is already up go
  on with the short captions; new ones carry their full credits until there is a new token.
- **If the token may have leaked**: delete it first, then look at the commits of the branch `pages` on GitHub and put back
  any page that was changed. Then make a new one with steps 1 to 4.
