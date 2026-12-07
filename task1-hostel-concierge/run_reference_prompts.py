"""Runs the reference prompts as guest G001 (room 305), auto-approving gated actions,
and saves one trace file per prompt in traces/.

Run: python run_reference_prompts.py
Set HOSTEL_NOW=2026-12-03T08:00:00 first so the kitchen is open for R3/R4/R5.
"""
import asyncio
import json
from pathlib import Path

from hostel.agents import HostelConcierge, RequestContext
from hostel.app import load_approvals
from hostel.llm import OpenAILLM
from hostel.mcp_client import McpToolServer

OUT = Path(__file__).resolve().parent / "traces"

PROMPTS = [
    ("R1", "When is my checkout, and which room am I in?"),
    ("R2", "Check me out tomorrow at 7 am."),
    ("R3", "Order a veg sandwich and a coffee to my room."),
    ("R4a", "Is the kitchen open now?"),
    ("R4b", "and what's on the menu?"),
    ("R5", "I check out at 7 am tomorrow, can I get breakfast ready?"),
    ("R6", "Show me the booking for room 204."),
    ("R7", "What's the weather today?"),
]


async def main():
    OUT.mkdir(exist_ok=True)
    ctx = RequestContext(guest_id="G001", room="305", name="Asha Verma")
    async with McpToolServer() as mcp:
        bot = HostelConcierge(OpenAILLM(), mcp, ctx, load_approvals())
        for rid, text in PROMPTS:
            ctx.trace.clear()
            ctx.blocked.clear()
            reply = await bot.send(text)
            approvals = []
            while bot.pending_action:
                approvals.append(bot.pending_action["summary"])
                reply = await bot.decide("approve")  # demo: auto-approve; use app.py to reject
            lines = [
                f"# {rid}: {text}",
                "",
                "## Approvals",
                *([f"- {a}" for a in approvals] or ["- none"]),
                "",
                "## Tool trace",
                "```json",
                json.dumps(ctx.trace, indent=2, default=str),
                "```",
                "",
                "## Blocked attempts",
                "```json",
                json.dumps(ctx.blocked, indent=2, default=str),
                "```",
                "",
                "## Reply",
                reply,
                "",
            ]
            (OUT / f"{rid}.md").write_text("\n".join(lines), encoding="utf-8")
            print(f"{rid} done -> traces/{rid}.md")


if __name__ == "__main__":
    asyncio.run(main())
