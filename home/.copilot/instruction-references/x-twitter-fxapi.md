---
keywords: [x, twitter, tweet, thread, fx, fxtwitter]
last_verified: 2026-12-21
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: Reading X/Twitter via `fx` (FxTwitter API)

`fx` (`~/.dotfiles/home/.local/bin/fx`, symlinked into `~/.local/bin`) is a
stdlib-only Python wrapper over the public FxTwitter API
(`https://api.fxtwitter.com/2`, docs https://docs.fxembed.com/api/). No auth,
no API key; rate limit is 1000 req/min per IP. Read-only — it cannot post.

```sh
fx post <id|x.com URL>              # one post (text, media URLs, quote, stats)
fx thread <id|URL>                  # author's unrolled thread
fx conversation <id|URL> [--cursor C]   # thread + replies, paginated
fx reposts <id|URL>
fx profile|statuses|media|articles|followers|following|about <handle|@h|URL> [--count N] [--cursor C]
fx trends [--count N]
fx raw /status/<id>                 # any /2 path; see https://api.fxtwitter.com/2/openapi.json
fx --json <cmd> ...                 # raw API JSON instead of the text rendering
```

Accepts x.com, twitter.com, fxtwitter.com and fixupx.com URLs. Every response
has a `code` field; `fx` exits 1 and prints the error JSON when `code != 200`.

## Known upstream state (checked 2026-12-21)

- Working: `/2/status`, `/2/thread`, `/2/conversation`.
- Broken upstream for every handle tried: `/2/profile/{h}` returns 404
  "User not found"; `/2/profile/{h}/statuses` returns 500. Raw curl gives the
  same result, so it's an upstream problem, not `fx`. Re-test before telling the
  user that a profile does not exist.
- `/2/trends` returns an empty list.
- The OpenAPI spec marks `/2/search`, `/2/search/users`, `/2/typeahead` and
  `/2/status/{id}/quotes` as unavailable, so there is no keyword search. To
  find posts, get the URL elsewhere (e.g. web search) and then use `fx post`.
- Bluesky has the same API shape at `https://api.fxbsky.app/2` (not wrapped).
