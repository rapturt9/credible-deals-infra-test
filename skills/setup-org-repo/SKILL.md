---
name: setup-org-repo
description: Initialize a verifiable Credible AI Deals GitHub repo with off-repo Ed25519 keys, HONESTY_POLICY.md, Git LFS proofs, and free anchoring.
---
# Set Up an Organization's Credible AI Deals Repository ($0)

1. **Install:** `pip install credible-deals-infra` (or `pip install -e .`).
2. **Initialize (keep Ed25519 private key outside git at mode `600`):**
   ```bash
   credible-deals init ./my-org-deals --git-init \
     --priv-key ~/.config/credible-deals/deals_ed25519.pem
   ```
   Confirm `~/.config/credible-deals/deals_ed25519.pem` is `600` and outside `./my-org-deals`.
3. **Customize & export:** Edit `HONESTY_POLICY.md`/`KEY_POLICY.md` if needed, then run `credible-deals export-site --repo ./my-org-deals`.
4. **Enable Git LFS (for `--checkable-proofs`):**
   ```bash
   cd ./my-org-deals && git lfs install && git lfs track "proofs/checkable/**"
   ```
5. **Commit & verify:**
   ```bash
   git add . && git commit -m "init: credible-deals-infra v0.1.0"
   credible-deals verify --repo . --all
   ```
6. **Publish:** `gh repo create <org>/<repo> --public --source=. --push`; protect `main` (block force-push/deletion, require `Verify Cryptographic History & Free Anchor`); enable GitHub Pages from Actions (`publish-mirrors.yml`).

## Done Gate
- `credible-deals verify --repo . --all` exits `0` with `"ok": true`.
- `Verify Cryptographic History & Free Anchor` workflow passes on `main`.
- `git ls-files` does not contain the Ed25519 private key.
