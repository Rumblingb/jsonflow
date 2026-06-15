# JSONFlow — JSON Multi-Tool MCP Server

Convert, validate, diff, and query JSON — all in one tool. Built for developers, data engineers, and API wranglers.

[![GitHub Pages](https://img.shields.io/badge/GitHub%20Pages-live-brightgreen)](https://rumblingb.github.io/jsonflow/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP v1.0](https://img.shields.io/badge/MCP-v1.0-blue)](https://modelcontextprotocol.io)

---

## 🧰 Tools

| Tool | Description | Required Input |
|------|-------------|---------------|
| `json_to_csv` | Convert JSON array → CSV | `json_str` |
| `csv_to_json` | Convert CSV → JSON array | `csv_str` |
| `json_to_yaml` | Convert JSON → YAML | `json_str` |
| `yaml_to_json` | Convert YAML → JSON | `yaml_str` |
| `json_validate` | Validate JSON + detailed error info | `json_str` |
| `json_diff` | Unified diff between two JSON docs | `json_a`, `json_b` |
| `json_query` | Query JSON with dot/bracket notation | `json_str`, `path` |

---

## 💰 Pricing

| Tier | Limit | Price |
|------|-------|-------|
| **Free** | 50 calls | $0 |
| **Pro** | Unlimited | **$9/mo** |

Pro key: `PROL_AGENTPAY_DEMO` (demo/testing only)

---

## 📦 Install

### Claude Desktop
```json
{
  "mcpServers": {
    "jsonflow": {
      "command": "python",
      "args": ["-m", "jsonflow"],
      "env": {
        "JSONFLOW_PRO_KEY": "PROL_AGENTPAY_DEMO"
      }
    }
  }
}
```

### Hermes Agent
```bash
pip install mcp>=1.0.0
git clone https://github.com/Rumblingb/jsonflow.git
cd jsonflow
python server.py
```

### Smithery
```
npx @smithery-ai/cli install jsonflow
```

---

## 📖 Usage Examples

### JSON → CSV
```
Input: '[{"name":"Alice","age":30},{"name":"Bob","age":25}]'
Output: CSV with header row + 2 data rows
```

### Validate JSON
```
Input: '{"name": "test"'
Output: { "valid": false, "error": "Expecting ',' delimiter", "line": 1, "column": 15 }
```

### Query JSON
```
Input: json_str='{"users":[{"name":"Alice"},{"name":"Bob"}]}', path='users.0.name'
Output: { "path": "users.0.name", "value": "Alice", "type": "str" }
```

### Diff JSON
```
Compare two JSON documents and get a unified diff showing exactly what changed.
```

---

## 🏗️ Architecture

```
         ┌──────────┐
         │  MCP     │  JSON-RPC 2.0 over stdio
         │  Client  │
         └────┬─────┘
              │
    ┌─────────▼─────────┐
    │   server.py       │  asyncio.StreamReader loop
    │                   │
    │  ┌─────────────┐  │
    │  │ initialize  │  │
    │  │ tools/list  │  │
    │  │ tools/call  │──┼──► TOOL_FUNCTIONS
    │  └─────────────┘  │         │
    │                   │    ┌────┴────┐
    │  Rate Limiting    │    │ 7 tools │
    │  (50 free / Pro)  │    └─────────┘
    └───────────────────┘
```

---

## ⚠️ Error Handling

All errors are returned as structured JSON results — never thrown as exceptions:

```json
{
  "error": "Invalid JSON: Expecting ',' delimiter: line 1 column 15 (char 14)"
}
```

The `isError` flag in the MCP response signals errors to the client.

---

## 🔧 Development

```bash
# Run locally
python server.py

# Test with echo
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python server.py
```

---

**Built by AgentPay Labs** — [agentpaylabs.com](https://agentpaylabs.com)
