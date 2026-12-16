---
name: setup-gcp-tee
description: Deploy `credible-deals-infra` MCP signer on a GCP AMD SEV-SNP Confidential VM, verify the AMD attestation quote, and cross-anchor the measurement.
---
# Deploy & Attest on GCP Confidential Compute (AMD SEV-SNP)

Requires authenticated `gcloud` (Compute Engine enabled) and Docker/Podman/Cloud Build.

1. **Build reproducible container & record digest:**
   ```bash
   docker build --no-cache -t credible-deals-mcp:v0.1.0 .
   IMAGE_DIGEST=$(docker inspect --format='{{index .RepoDigests 0}}' credible-deals-mcp:v0.1.0 2>/dev/null || docker image inspect --format='{{.Id}}' credible-deals-mcp:v0.1.0)
   echo "IMAGE_DIGEST=$IMAGE_DIGEST"
   ```
2. **Provision SEV-SNP Confidential VM (`n2d-standard-2` or `c3d-standard-4`):**
   ```bash
   gcloud compute instances create credible-deals-tee \
     --project="${GCP_PROJECT}" --zone="us-central1-a" --machine-type="n2d-standard-2" \
     --confidential-compute-type="SEV_SNP" --maintenance-policy="TERMINATE" \
     --min-cpu-platform="AMD Milan" --image-family="ubuntu-2404-lts-amd64" \
     --image-project="ubuntu-os-cloud" --shielded-secure-boot \
     --shielded-vtpm --shielded-integrity-monitoring
   ```
3. **Verify SEV-SNP & `configfs-tsm` inside VM:**
   ```bash
   dmesg | grep -i sev
   ls -la /sys/kernel/config/tsm/report || ls -la /dev/sev-guest
   ```
4. **Request live nonce-bound quote:**
   ```bash
   python3 -c '
   from pathlib import Path
   from credible_deals_infra import tee_gcp
   att = tee_gcp.request_tee_attestation("verify-nonce-001", Path("."))
   print(att["mode"], att["hardware_tee"], att.get("sev_snp_parsed", {}).get("measurement_hex"))
   '
   ```
5. **Cross-anchor** TEE measurement + image digest + Ed25519 pubkey + `HONESTY_POLICY.md` SHA-256 via `credible-deals commit-record --free-anchor`.

## Done Gate
- `request_tee_attestation` returns `hardware_tee: true` and a 1,184-byte SEV-SNP quote with `report_data[:32] == challenge_sha256`.
- `tee_gcp.verify_sev_snp_report()` verifies AMD VCEK P-384 signature and launch measurement.
