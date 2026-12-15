---
name: setup-gcp-tee
description: Deploy the reproducible `credible-deals-infra` MCP signer inside a GCP AMD SEV-SNP Confidential VM (or Confidential Space), fetch a hardware attestation quote binding `report_data`, verify the AMD certificate chain, and cross-anchor the measurement.
---

# Skill: Deploy & Attest on GCP Confidential Compute (AMD SEV-SNP)

Use this skill when you want hardware-backed TEE attestation proving the exact MCP server code and honesty policy running on your server.

## Prerequisites
- Authenticated `gcloud` CLI with Compute Engine enabled in your GCP project.
- Docker / Podman (or Cloud Build) to build the reproducible `Dockerfile` at repo root.

## Steps

1. **Build the reproducible container image and record its digest:**
   ```bash
   docker build --no-cache -t credible-deals-mcp:v0.1.0 .
   IMAGE_DIGEST=$(docker inspect --format='{{index .RepoDigests 0}}' credible-deals-mcp:v0.1.0 2>/dev/null || docker image inspect --format='{{.Id}}' credible-deals-mcp:v0.1.0)
   echo "IMAGE_DIGEST=$IMAGE_DIGEST"
   ```

2. **Provision a GCP AMD SEV-SNP Confidential VM (`n2d-standard-2` or `c3d-standard-4`):**
   ```bash
   gcloud compute instances create credible-deals-tee \
     --project="${GCP_PROJECT}" \
     --zone="us-central1-a" \
     --machine-type="n2d-standard-2" \
     --confidential-compute-type="SEV_SNP" \
     --maintenance-policy="TERMINATE" \
     --min-cpu-platform="AMD Milan" \
     --image-family="ubuntu-2404-lts-amd64" \
     --image-project="ubuntu-os-cloud" \
     --shielded-secure-boot \
     --shielded-vtpm \
     --shielded-integrity-monitoring
   ```

3. **Verify hardware SEV-SNP & `configfs-tsm` inside the VM:**
   ```bash
   dmesg | grep -i sev
   ls -la /sys/kernel/config/tsm/report || ls -la /dev/sev-guest
   ```

4. **Start the MCP HTTP server inside the TEE and request a live nonce-bound quote:**
   ```bash
   python3 -c '
   from pathlib import Path
   from credible_deals_infra import tee_gcp
   att = tee_gcp.request_tee_attestation("verify-nonce-001", Path("."))
   print(att["mode"], att["hardware_tee"], att.get("sev_snp_parsed", {}).get("measurement_hex"))
   '
   ```

5. **Cross-anchor the TEE measurement + image digest + Ed25519 pubkey + `HONESTY_POLICY.md` SHA-256:**
   - Publish a signed Markdown record in `history/records/` via `credible-deals commit-record --free-anchor` (pins simultaneously in GitHub, Sigstore Rekor, OpenTimestamps Bitcoin, and FreeTSA RFC 3161 — plus optional Base/ETH calldata).

## Done Gate
- `request_tee_attestation` returns `hardware_tee: true` and a valid 1,184-byte SEV-SNP quote whose `report_data[:32]` matches `challenge_sha256`.
- `tee_gcp.verify_sev_snp_report()` passes with AMD VCEK P-384 signature verification and expected launch measurement.
