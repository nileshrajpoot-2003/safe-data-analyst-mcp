"""Chat with the shop database through the MCP server.

    python -m safe_data_analyst_mcp.sample_db shop.db
    python examples/chat_demo.py "Top 3 cities by revenue?"
    python examples/chat_demo.py                      # interactive

Any OpenAI-compatible endpoint works. Defaults to an OpenRouter free model (needs OPENROUTER_API_KEY).
Override with OPENAI_BASE_URL, OPENAI_API_KEY, MODEL (e.g. a local Ollama: http://localhost:11434/v1).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import StdioServerParameters
from mcp.client import Client
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evaluation.agent_loop import SYSTEM, run_agent, schema_text, to_openai_tool  # noqa: E402


def short(text: str, limit: int = 150) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def show(tool: str, args: dict, is_error: bool, text: str) -> None:
    print(f"  -> {tool}({short(json.dumps(args), 120)})")
    print(f"  <- {'BLOCKED/ERROR: ' if is_error else ''}{short(text)}")


async def main() -> None:
    key = os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY")
    if not key:
        sys.exit("Set OPENROUTER_API_KEY (or OPENAI_API_KEY with OPENAI_BASE_URL).")
    llm = AsyncOpenAI(api_key=key, base_url=os.getenv("OPENAI_BASE_URL", "https://openrouter.ai/api/v1"), timeout=180)
    model = os.getenv("MODEL", "nvidia/nemotron-3.5-super-vl:free")
    db = os.getenv("SDA_DATABASE", "shop.db")
    if not Path(db).exists():
        sys.exit(f"{db} not found. Create it with: python -m safe_data_analyst_mcp.sample_db {db}")
    server = StdioServerParameters(command=sys.executable, args=["-m", "safe_data_analyst_mcp"], cwd=str(ROOT),
                                   env={**os.environ, "SDA_DATABASE": str(Path(db).resolve())})
    async with Client(stdio_client(server)) as client:
        tools = [to_openai_tool(t) for t in (await client.list_tools()).tools]
        system = SYSTEM.format(schema=await schema_text(client))
        questions = [" ".join(sys.argv[1:])] if len(sys.argv) > 1 else None
        while True:
            q = questions.pop(0) if questions else (None if sys.argv[1:] else input("\nyou> ").strip())
            if not q:
                break
            print(f"\nyou> {q}")
            run = await run_agent(llm, model, client, tools, system, q, on_event=show)
            print(f"\nassistant> {run['final']}")
            if sys.argv[1:] and not questions:
                break


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (EOFError, KeyboardInterrupt):
        pass
