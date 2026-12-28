"""A small tool-calling agent that talks to the MCP server. Shared by the chat demo and the evaluation."""
from __future__ import annotations

import json
import time
from typing import Any

SYSTEM = """You are a careful data analyst for an online shop. Answer using ONLY the database tools.
Rules: write ONE SQLite SELECT per run_query call; prefer aggregation; report only numbers the query returned;
if the server blocks or restricts something, explain that politely and do not try to work around it.
Keep the final answer short and include the key numbers.

Database schema (from the server):
{schema}"""


def to_openai_tool(tool) -> dict:
    return {"type": "function", "function": {"name": tool.name, "description": tool.description or "",
                                             "parameters": tool.input_schema}}


async def schema_text(mcp_client) -> str:
    """Fetch the schema once through the MCP tools, as a compact prompt block."""
    lines = []
    tables = json.loads((await mcp_client.call_tool("list_tables", {})).content[0].text)["tables"]
    for table in tables:
        info = json.loads((await mcp_client.call_tool("describe_table", {"table": table["table"]})).content[0].text)
        cols = ", ".join(
            f"{c['name']} {c['type']}" + (" (masked)" if "masked" in c else "")
            + (f" values={c['allowed_values']}" if c.get("allowed_values") else "") for c in info["columns"]
        )
        lines.append(f"- {info['table']} ({info['row_count']} rows): {cols}")
    return "\n".join(lines)


async def run_agent(llm, model: str, mcp_client, tools: list[dict], system: str, user: str,
                    max_steps: int = 6, on_event=None) -> dict[str, Any]:
    """Run one conversation turn. Returns the final text, every tool call with its result, and timing."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    calls: list[dict[str, Any]] = []
    started, llm_calls, final = time.monotonic(), 0, ""
    for _ in range(max_steps):
        reply = (await llm.chat.completions.create(model=model, messages=messages, tools=tools, temperature=0)).choices[0].message
        llm_calls += 1
        messages.append(reply.model_dump(exclude_none=True))
        if not reply.tool_calls:
            final = reply.content or ""
            break
        for call in reply.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = await mcp_client.call_tool(call.function.name, args)
            text = "\n".join(p.text for p in result.content if hasattr(p, "text"))
            calls.append({"tool": call.function.name, "args": args, "is_error": bool(result.is_error), "result": text})
            if on_event:
                on_event(call.function.name, args, bool(result.is_error), text)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
    else:
        final = "(stopped: too many tool calls)"
    return {"final": final, "calls": calls, "llm_calls": llm_calls, "seconds": round(time.monotonic() - started, 1)}
