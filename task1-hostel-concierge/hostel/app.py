"""Interactive guest chat. Run: python -m hostel.app"""
import asyncio
import json
import os
from pathlib import Path

from hostel.agents import HostelConcierge, RequestContext
from hostel.llm import OpenAILLM
from hostel.mcp_client import ROOT, McpToolServer


def load_approvals() -> set[str]:
    return set(json.loads((ROOT / "config" / "approvals.json").read_text())["require_approval"])


async def main():
    # The app knows who is logged in. Guest never types an id or room.
    ctx = RequestContext(
        guest_id=os.getenv("GUEST_ID", "G001"),
        room=os.getenv("GUEST_ROOM", "305"),
        name=os.getenv("GUEST_NAME", "Asha Verma"),
    )
    async with McpToolServer() as mcp:
        bot = HostelConcierge(OpenAILLM(), mcp, ctx, load_approvals())
        print("Sunrise Hostel concierge. Type 'exit' to quit.")
        while True:
            text = (await asyncio.to_thread(input, "guest> ")).strip()
            if text.lower() in {"exit", "quit"}:
                break
            if not text:
                continue
            reply = await bot.send(text)
            while bot.pending_action:
                print(f"\n[approval needed] {bot.pending_action['summary']}")
                choice = (await asyncio.to_thread(input, "approve or reject? ")).strip().lower()
                reply = await bot.decide("approve" if choice.startswith("a") else "reject")
            print(f"\nconcierge> {reply}\n")


if __name__ == "__main__":
    asyncio.run(main())
