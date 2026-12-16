---
name: setup-deals-mcp
description: Wire the Credible AI Deals MCP server (`credible-deals mcp`) into AI clients or Inspect AI evals and run a JSON-RPC smoke test.
---
# Wire Credible AI Deals MCP

1. **Print client config:**
   ```bash
   credible-deals mcp-config --repo /abs/path/to/my-org-deals \
     --priv-key /abs/path/to/deals_ed25519.pem
   ```
2. **Connect:**
   - **Claude / Cursor / OpenClaw:** Paste `mcpServers.credible-deals` into MCP config (see `mcp/claude_desktop_config.example.json`).
   - **Inspect AI / ImpossibleBench:**
     ```python
     from credible_deals_infra.inspect_adapter import credible_deals_tools, credible_deals_system_prompt
     tools = credible_deals_tools("/abs/path/to/my-org-deals")
     ```
   - **Remote HTTP (TEE / Confidential VM):**
     ```bash
     DEALS_MCP_AUTH_TOKEN="$(openssl rand -hex 24)" \
       credible-deals mcp --repo /abs/path/to/my-org-deals --transport http --host 0.0.0.0 --port 8765
     ```
3. **JSON-RPC stdio smoke test:**
   ```bash
   printf '%s\n%s\n' \
     '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
     '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_credibility_bundle","arguments":{}}}' \
     | credible-deals mcp --repo /abs/path/to/my-org-deals
   ```

## Done Gate
- `tools/list` returns all 15 tools (`get_credibility_bundle`, `list_history`, `read_history`, `commit_ai_record`, etc.).
- `commit_ai_record` writes a signed record to `history/records/` and rejects overwriting an existing `record_id`.
- `verify_commitment` returns `"ok": true`.
