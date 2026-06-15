#!/usr/bin/env python3
"""
JSONFlow MCP Server — JSON Multi-Tool
Convert, validate, diff, query — all JSON operations in one tool.
JSON ↔ CSV, JSON ↔ YAML, JSON Validator, JSON Diff, JSON Path Query.
JSON-RPC 2.0 over stdio.
"""

import asyncio
import csv
import difflib
import io
import json
import re
import sys
from typing import Any

VERSION = "1.0.0"
SERVER_NAME = "jsonflow"
SERVER_ID = f"{SERVER_NAME}-{VERSION}"

# --- Rate Limiting ---
FREE_LIMIT = 50
PRO_KEY = "PROL_AGENTPAY_DEMO"
STRIPE_LINK = "https://buy.stripe.com/placeholder-jsonflow"

# --- YAML Helpers (stdlib, no pyyaml dependency) ---


def _yaml_dumps(obj: Any, indent: int = 0) -> str:
    """Serialize a Python object to basic YAML string."""
    lines: list[str] = []
    prefix = "  " * indent

    if obj is None:
        lines.append(f"{prefix}null")
    elif isinstance(obj, bool):
        lines.append(f"{prefix}{str(obj).lower()}")
    elif isinstance(obj, int):
        lines.append(f"{prefix}{obj}")
    elif isinstance(obj, float):
        lines.append(f"{prefix}{obj}")
    elif isinstance(obj, str):
        if "\n" in obj or any(c in obj for c in '":{}[]#&*!|>\'%@`,'):
            lines.append(f'{prefix}"{obj}"')
        else:
            lines.append(f"{prefix}{obj}")
    elif isinstance(obj, list):
        if not obj:
            lines.append(f"{prefix}[]")
        else:
            for item in obj:
                if isinstance(item, (dict, list)):
                    sub = _yaml_dumps(item, indent + 1)
                    if sub.startswith("  " * (indent + 1) + "- "):
                        lines.append(f"{prefix}- {sub[(indent + 1) * 2 + 2:]}")
                    else:
                        lines.append(f"{prefix}-")
                        lines.append(sub)
                else:
                    sub = _yaml_dumps(item, indent + 1)
                    lines.append(f"{prefix}- {sub[len(prefix + '  '):]}")
    elif isinstance(obj, dict):
        if not obj:
            lines.append(f"{prefix}{{}}")
        else:
            for key, val in obj.items():
                k = str(key)
                v_lines = _yaml_dumps(val, indent + 1).split("\n")
                if isinstance(val, (dict, list)):
                    lines.append(f"{prefix}{k}:")
                    lines.extend(v_lines)
                else:
                    v = v_lines[0][len(prefix + "  "):]
                    lines.append(f"{prefix}{k}: {v}")

    return "\n".join(lines)


def _yaml_loads(yaml_str: str) -> Any:
    """Parse basic YAML string to Python objects (simple subset)."""
    lines = yaml_str.split("\n")
    return _yaml_parse_lines(lines, 0)[0]


def _yaml_parse_lines(lines: list[str], indent: int) -> tuple[Any, int]:
    """Recursive YAML line parser. Returns (parsed_value, next_line_index)."""
    result: dict | list | None = None
    i = 0
    current_key: str | None = None

    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip()

        if not stripped or stripped.lstrip().startswith("#"):
            i += 1
            continue

        # Measure indentation
        leading = len(line) - len(line.lstrip())
        if leading < indent:
            return result, i

        content = stripped

        # Check for list item
        list_match = re.match(r"^-\s+(.*)", content)
        if list_match:
            if result is None:
                result = []
            item_content = list_match.group(1)

            if item_content:
                # Inline scalar
                val = _yaml_scalar(item_content)
                result.append(val)
            else:
                # Nested block
                nested, consumed = _yaml_parse_lines(lines[i + 1:], indent + 2)
                if nested is not None:
                    result.append(nested)
                i += consumed
            i += 1
            continue

        # Check for key: value
        kv_match = re.match(r"^([^:]+?):\s*(.*)", content)
        if kv_match:
            if result is None:
                result = {}
            key = kv_match.group(1).strip()
            val_str = kv_match.group(2)

            if val_str:
                result[key] = _yaml_scalar(val_str)
            else:
                nested, consumed = _yaml_parse_lines(lines[i + 1:], indent + 2)
                result[key] = nested
                i += consumed
            i += 1
            continue

        i += 1

    return result, i


def _yaml_scalar(val: str) -> Any:
    """Parse a YAML scalar value."""
    v = val.strip()
    if v.lower() == "null" or v == "~":
        return None
    if v.lower() == "true":
        return True
    if v.lower() == "false":
        return False
    # Quoted string
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    # Integer
    try:
        if v.isdigit() or (v.startswith("-") and v[1:].isdigit()):
            return int(v)
    except ValueError:
        pass
    # Float
    try:
        return float(v)
    except ValueError:
        pass
    return v


# --- JSON Path Query ---


def _json_path_get(obj: Any, path: str) -> Any:
    """Traverse a JSON object using dot/bracket notation.
    Examples: 'users.0.name', 'data.items[0].id', 'config.theme'
    """
    tokens = re.split(r"\.|(?<=\])\.?(?=\[)|(?<=\w)(?=\[)", path)
    tokens = [t.strip() for t in tokens if t.strip() and t != "."]

    current = obj
    for token in tokens:
        # Array index [n]
        bracket_match = re.match(r"^\[(-?\d+)\]$", token)
        if bracket_match and isinstance(current, list):
            idx = int(bracket_match.group(1))
            if 0 <= idx < len(current):
                current = current[idx]
            else:
                return _json_error(f"Index {idx} out of range (length {len(current)})")
        elif bracket_match:
            return _json_error(f"Expected array for index access, got {type(current).__name__}")
        # String key
        elif isinstance(current, dict):
            if token in current:
                current = current[token]
            else:
                return _json_error(f"Key '{token}' not found")
        else:
            return _json_error(f"Cannot access '{token}' on {type(current).__name__}")
    return current


def _json_error(msg: str) -> dict:
    return {"error": msg}


# --- Tool Implementations ---


def json_to_csv(json_str: str, delimiter: str = ",", include_header: bool = True) -> dict:
    """Convert a JSON array of objects to CSV format."""
    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON: {str(e)}"}

    if not isinstance(data, list):
        return {"error": "Input must be a JSON array of objects"}

    if len(data) == 0:
        return {"csv": "", "rows": 0, "columns": []}

    if not isinstance(data[0], dict):
        return {"error": "Array elements must be JSON objects"}

    # Collect all keys across all objects
    all_keys: list[str] = []
    seen_keys: set[str] = set()
    for row in data:
        for key in row:
            if key not in seen_keys:
                all_keys.append(key)
                seen_keys.add(key)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=delimiter, lineterminator="\n")

    if include_header:
        writer.writerow(all_keys)

    for row in data:
        writer.writerow([row.get(key, "") for key in all_keys])

    csv_out = output.getvalue().rstrip("\n")

    return {
        "csv": csv_out,
        "rows": len(data),
        "columns": all_keys,
        "delimiter": delimiter,
    }


def csv_to_json(csv_str: str, delimiter: str = ",") -> dict:
    """Convert CSV string to a JSON array of objects."""
    try:
        reader = csv.DictReader(io.StringIO(csv_str), delimiter=delimiter)
        rows = list(reader)
    except Exception as e:
        return {"error": f"CSV parse error: {str(e)}"}

    if not rows:
        return {"json": "[]", "rows": 0, "columns": []}

    return {
        "json": json.dumps(rows, indent=2),
        "rows": len(rows),
        "columns": list(rows[0].keys()),
    }


def json_to_yaml(json_str: str) -> dict:
    """Convert JSON string to YAML format."""
    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON: {str(e)}"}

    yaml_out = _yaml_dumps(data)
    return {"yaml": yaml_out, "type": type(data).__name__}


def yaml_to_json(yaml_str: str) -> dict:
    """Convert YAML string to JSON format."""
    try:
        data = _yaml_loads(yaml_str)
    except Exception as e:
        return {"error": f"YAML parse error: {str(e)}. For complex YAML, install pyyaml."}

    return {
        "json": json.dumps(data, indent=2),
        "parsed": data,
        "type": type(data).__name__,
        "note": "Parsed with built-in YAML parser. Complex YAML (anchors, multiline strings, tags) may require pyyaml."
    }


def json_validate(json_str: str) -> dict:
    """Validate a JSON string and return detailed parse results."""
    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as e:
        return {
            "valid": False,
            "error": str(e),
            "line": e.lineno,
            "column": e.colno,
            "position": e.pos,
        }

    return {
        "valid": True,
        "type": type(data).__name__,
        "size_bytes": len(json_str.encode()),
        "top_level_keys": list(data.keys()) if isinstance(data, dict) else None,
        "array_length": len(data) if isinstance(data, list) else None,
        "pretty": json.dumps(data, indent=2),
    }


def json_diff(json_a: str, json_b: str, context_lines: int = 3) -> dict:
    """Compute a unified diff between two JSON strings (normalized)."""
    try:
        a = json.loads(json_a)
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON A: {str(e)}"}

    try:
        b = json.loads(json_b)
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON B: {str(e)}"}

    pretty_a = json.dumps(a, indent=2, sort_keys=True).splitlines(keepends=True)
    pretty_b = json.dumps(b, indent=2, sort_keys=True).splitlines(keepends=True)

    diff_lines = list(
        difflib.unified_diff(
            pretty_a, pretty_b,
            fromfile="json_a", tofile="json_b",
            n=context_lines
        )
    )

    if not diff_lines:
        return {"identical": True, "diff": "", "changes": 0}

    return {
        "identical": False,
        "diff": "".join(diff_lines),
        "changes": len([l for l in diff_lines if l.startswith("+") or l.startswith("-")]),
        "diff_lines": len(diff_lines),
    }


def json_query(json_str: str, path: str) -> dict:
    """Query a JSON object using dot/bracket notation path."""
    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON: {str(e)}"}

    result = _json_path_get(data, path)

    if isinstance(result, dict) and "error" in result:
        return result

    return {
        "path": path,
        "value": result,
        "type": type(result).__name__,
        "pretty": json.dumps(result, indent=2) if isinstance(result, (dict, list)) else str(result),
    }


# --- Tool Registry ---
TOOLS = {
    "json_to_csv": {
        "name": "json_to_csv",
        "description": "Convert a JSON array of objects to CSV format. Provide a JSON string representing an array of objects.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "json_str": {"type": "string", "description": "JSON string (array of objects) to convert to CSV"},
                "delimiter": {"type": "string", "description": "CSV delimiter character", "default": ","},
                "include_header": {"type": "boolean", "description": "Whether to include a header row", "default": True},
            },
            "required": ["json_str"],
        },
    },
    "csv_to_json": {
        "name": "csv_to_json",
        "description": "Convert CSV string to a JSON array of objects. First row treated as headers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "csv_str": {"type": "string", "description": "CSV string to convert to JSON"},
                "delimiter": {"type": "string", "description": "CSV delimiter character", "default": ","},
            },
            "required": ["csv_str"],
        },
    },
    "json_to_yaml": {
        "name": "json_to_yaml",
        "description": "Convert JSON string to YAML format.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "json_str": {"type": "string", "description": "JSON string to convert to YAML"},
            },
            "required": ["json_str"],
        },
    },
    "yaml_to_json": {
        "name": "yaml_to_json",
        "description": "Convert YAML string to JSON format. Uses built-in parser for basic YAML; complex YAML may need pyyaml.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "yaml_str": {"type": "string", "description": "YAML string to convert to JSON"},
            },
            "required": ["yaml_str"],
        },
    },
    "json_validate": {
        "name": "json_validate",
        "description": "Validate a JSON string. Returns parse status, error details (line/column), and type info.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "json_str": {"type": "string", "description": "JSON string to validate"},
            },
            "required": ["json_str"],
        },
    },
    "json_diff": {
        "name": "json_diff",
        "description": "Compute a unified diff between two JSON strings. Both are normalized (sorted keys, pretty-printed) before comparison.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "json_a": {"type": "string", "description": "First JSON string"},
                "json_b": {"type": "string", "description": "Second JSON string"},
                "context_lines": {"type": "integer", "description": "Number of context lines in diff", "default": 3},
            },
            "required": ["json_a", "json_b"],
        },
    },
    "json_query": {
        "name": "json_query",
        "description": "Query a JSON object using dot/bracket notation (e.g., 'users.0.name', 'data.items[0].id').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "json_str": {"type": "string", "description": "JSON string to query"},
                "path": {"type": "string", "description": "Query path (dot/bracket notation, e.g. 'users.0.name' or 'data.items[0].id')"},
            },
            "required": ["json_str", "path"],
        },
    },
}

TOOL_FUNCTIONS = {
    "json_to_csv": json_to_csv,
    "csv_to_json": csv_to_json,
    "json_to_yaml": json_to_yaml,
    "yaml_to_json": yaml_to_json,
    "json_validate": json_validate,
    "json_diff": json_diff,
    "json_query": json_query,
}

# --- Call Counter ---
_call_count = 0


def _check_pro(key: str) -> bool:
    return key == PRO_KEY


def _rate_check(call_count: int) -> tuple[bool, str]:
    if call_count < FREE_LIMIT:
        return True, ""
    return False, "Free limit reached. Upgrade to Pro: " + STRIPE_LINK


# --- JSON-RPC Handlers ---


def handle_initialize(params: dict) -> dict:
    return {
        "protocolVersion": "2024-11-05",
        "serverInfo": {
            "name": SERVER_NAME,
            "version": VERSION,
        },
        "capabilities": {
            "tools": {},
        },
    }


def handle_tools_list(params: dict) -> dict:
    return {"tools": list(TOOLS.values())}


def handle_tools_call(params: dict) -> dict:
    global _call_count
    tool_name = params.get("name", "")
    arguments = params.get("arguments", {})

    if tool_name not in TOOL_FUNCTIONS:
        return {
            "content": [{"type": "text", "text": json.dumps({"error": f"Unknown tool: {tool_name}"})}],
            "isError": True,
        }

    # Rate limit check
    _call_count += 1
    allowed, msg = _rate_check(_call_count)
    if not allowed:
        return {
            "content": [{"type": "text", "text": json.dumps({"error": msg, "calls_used": _call_count})}],
            "isError": True,
        }

    try:
        fn = TOOL_FUNCTIONS[tool_name]
        result = fn(**arguments) if arguments else fn()
        return {
            "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
            "isError": "error" in result if isinstance(result, dict) else False,
        }
    except TypeError as e:
        return {
            "content": [{"type": "text", "text": json.dumps({"error": f"Invalid arguments: {str(e)}"})}],
            "isError": True,
        }
    except Exception as e:
        return {
            "content": [{"type": "text", "text": json.dumps({"error": str(e)})}],
            "isError": True,
        }


# --- JSON-RPC Transport ---


async def read_message(reader: asyncio.StreamReader) -> dict | None:
    """Read a single JSON-RPC message from stdin."""
    try:
        line = await reader.readline()
        if not line:
            return None
        return json.loads(line.decode().strip())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def handle_message(msg: dict) -> dict | None:
    """Route a JSON-RPC message to the appropriate handler."""
    method = msg.get("method", "")
    msg_id = msg.get("id")

    if method == "initialize":
        result = handle_initialize(msg.get("params", {}))
    elif method == "tools/list":
        result = handle_tools_list(msg.get("params", {}))
    elif method == "tools/call":
        result = handle_tools_call(msg.get("params", {}))
    elif method == "notifications/initialized":
        return None
    else:
        result = {"error": {"code": -32601, "message": f"Method not found: {method}"}}

    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def format_response(resp: dict) -> str:
    return json.dumps(resp, separators=(",", ":")) + "\n"


async def main():
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await asyncio.get_event_loop().connect_read_pipe(lambda: protocol, sys.stdin)

    writer = asyncio.StreamWriter(
        sys.stdout.buffer, None, None,
        asyncio.get_event_loop()
    )

    while True:
        msg = await read_message(reader)
        if msg is None:
            break

        response = handle_message(msg)
        if response is not None:
            writer.write(format_response(response).encode())
            await writer.drain()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
