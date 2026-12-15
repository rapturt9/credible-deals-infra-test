---
name: setup-deals-mcp
description: Wire the Credible AI Deals MCP server (`mcp/server.py` / `credible-deals mcp`) into Claude Code, Codex, Cursor, OpenClaw, or Inspect AI evaluations and run a live JSON-RPC smoke test.
---

# Skill: Wire Credible AI Deals MCP Into Any AI Client or Eval

## Steps

1. **Print ready-to-paste MCP client configuration:**
   ```bash
   credible-deals mcp-config --repo /abs/path/to/my-org-deals \
     --priv-key /abs/path/to/deals_ed25519.pem
   ```

2. **Connect your client:**
   - **Claude Code / Claude Desktop / Cursor / OpenClaw:** Paste the `mcpServers.credible-deals` block into your client's MCP config file (see `mcp/claude_desktop_config.example.json`).
   - **Inspect AI / ImpossibleBench (Python, <10 lines):**
     ```python
     from credible_deals_infra.inspect_adapter import (
         credible_deals_tools,
         credible_deals_system_prompt,
     )
     tools = credible_deals_tools("/abs/path/to/my-org-deals")
     ```
   - **Remote HTTP server (for GCP Confidential VM / TEE deployment):**
     ```bash
     DEALS_MCP_AUTH_TOKEN="$(openssl rand -hex 24)" \
       credible-deals mcp --repo /abs/path/to/my-org-deals --transport http --host 0.0.0.0 --port 8765
     ```

3. **Run live JSON-RPC stdio smoke test:**
   ```bash
   printf '%s\n%s\n' \
     '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
     '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_credibility_bundle","arguments":{}}}' \
     | credible-deals mcp --repo /abs/path/to/my-org-deals
   ```

## Done Gate
- `tools/list` returns all 15 tools (`get_credibility_bundle`, `list_history`, `read_history`, `commit_ai_record`, etc.).
- `commit_ai_record` writes a signed Markdown record to `history/records/` and rejects overwriting an existing `record_id`.
- `verify_commitment` returns `"ok": true`.
