---
name: setup-org-repo
description: Initialize an organization's cryptographically verifiable Credible AI Deals GitHub repository with Ed25519 signing keys (stored outside git), HONESTY_POLICY.md, append-only history/, Git LFS checkable proofs, free anchoring workflows, and clean-clone verification.
---

# Skill: Set Up an Organization's Credible AI Deals Repository

Use this skill to provision a new verifiable deals repository for your lab or organization with **$0 required spend**.

## Steps

1. **Install `credible-deals-infra`:**
   ```bash
   pip install credible-deals-infra
   # or from a local clone:
   pip install -e .
   ```

2. **Initialize the repository (keeps the Ed25519 private key OUTSIDE git at `0600`):**
   ```bash
   credible-deals init ./my-org-deals --git-init \
     --priv-key ~/.config/credible-deals/deals_ed25519.pem
   ```
   Verify that `~/.config/credible-deals/deals_ed25519.pem` has permissions `600` and is **NOT** inside `./my-org-deals`.

3. **Review and pin `HONESTY_POLICY.md` and `KEY_POLICY.md`:**
   - Edit `./my-org-deals/HONESTY_POLICY.md` if your org needs custom terms.
   - Re-export manifest & indexes:
     ```bash
     credible-deals export-site --repo ./my-org-deals
     ```

4. **Enable Git LFS for optional `--checkable-proofs` arithmetic traces:**
   ```bash
   cd ./my-org-deals
   git lfs install
   git lfs track "proofs/checkable/**"
   ```

5. **Make the initial commit and run the verifier:**
   ```bash
   git add .
   git commit -m "init: credible-deals-infra v0.1.0"
   credible-deals verify --repo . --all
   ```

6. **Push to GitHub and enable branch protection:**
   - Create a GitHub repo (`gh repo create <org>/<repo> --public --source=. --push`).
   - Enable branch protection on `main` (disable force-pushes and deletions; require the `Verify Cryptographic History & Free Anchor` GitHub Action to pass).
   - Enable GitHub Pages from Actions (`publish-mirrors.yml`) so `site/index.html`, `history/INDEX.md`, and `llms.txt` are publicly crawlable.

## Done Gate
- `credible-deals verify --repo . --all` exits `0` with `"ok": true`.
- GitHub Actions `Verify Cryptographic History & Free Anchor` workflow passes on `main`.
- Private Ed25519 key is verified NOT tracked by `git ls-files`.
