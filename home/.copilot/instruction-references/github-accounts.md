---
keywords: [github account, gh auth, account switching, github mention, xuxife, xingfeixu_microsoft, msft.ghe.com]
last_verified: 2026-12-18
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 180
---

# Reference: GitHub accounts

I have two GitHub identities and two `gh` CLI accounts authenticated locally:

| Host / org | gh account |
|---|---|
| `github.com/microsoft/*`, `github.com/Azure/*` | `xuxife` |
| `github.com/azure-management-and-platforms/*` (EMU) | `xingfeixu_microsoft` |
| `github.com/xuxife/*` and other personal repos | `xuxife` |
| `msft.ghe.com` | `xingfeixu` |

Rules:

- **Pick the right account per host/org** using the table above.
  `xingfeixu_microsoft` is only for `azure-management-and-platforms`; it is not
  a member of `microsoft` (private repos such as
  `microsoft/component-detection-internal` return 404 with it).
- For a one-off command, avoid switching the global active account:
  `GH_TOKEN=$(gh auth token -u xuxife) gh repo clone microsoft/<repo>`.
- Check which account is active before running `gh` ops:
  ```sh
  gh auth status
  ```
- Switch with:
  ```sh
  gh auth switch -u <account>
  ```
- When @-mentioning Microsoft folks in corp-repo issues/PRs, the convention
  is `@<alias>_microsoft` (not the bare alias). Verify the handle exists
  with `gh api users/<login>` first.
