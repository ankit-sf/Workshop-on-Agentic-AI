"""Tests run against the real MCP server (subprocess) with a scripted model.
No OpenAI key is needed."""
import asyncio
import json
from datetime import timedelta

import pytest

from hostel import data
from hostel.agents import HostelConcierge, RequestContext
from hostel.mcp_client import McpToolServer

TOOL_NAMES = {"get_my_booking", "request_booking_change", "get_menu", "place_order"}
APPROVALS = {"request_booking_change", "place_order"}
SYSTEM_HEADS = {"Booking specialist": "booking", "Kitchen specialist": "kitchen"}


def _require_kitchen_open():
    """Order tests depend on the real clock; run them only during meal hours."""
    if not data.kitchen_status()["open"]:
        pytest.skip("kitchen is closed at the current time; run this during meal hours")


def ctx():
    return RequestContext(guest_id="G001", room="305", name="Asha Verma")


def tc(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def calls(*pairs):
    return {"role": "assistant", "content": None,
            "tool_calls": [tc(n, a, f"c{i}") for i, (n, a) in enumerate(pairs)]}


def say(text):
    return {"role": "assistant", "content": text}


class RouterLLM:
    """Scripted model. Picks the script by which agent's system prompt it receives."""

    def __init__(self, scripts=None, default=None):
        self.scripts = {k: list(v) for k, v in (scripts or {}).items()}
        self.default = default or {}
        self.counts = {}

    async def chat(self, messages, tools):
        head = messages[0]["content"][:80]
        agent = next((v for k, v in SYSTEM_HEADS.items() if k in head), "concierge")
        self.counts[agent] = self.counts.get(agent, 0) + 1
        if self.scripts.get(agent):
            return self.scripts[agent].pop(0)
        return self.default.get(agent, say("OK."))


def run(coro):
    return asyncio.run(coro)


def test_specialists_only_get_their_own_tools():
    async def go():
        async with McpToolServer() as mcp:
            assert set(mcp.tools) == TOOL_NAMES
            bot = HostelConcierge(llm=RouterLLM(), mcp=mcp, ctx=ctx(), approvals=APPROVALS)
            kitchen = {s["function"]["name"] for s in bot.kitchen.schemas}
            booking = {s["function"]["name"] for s in bot.booking.schemas}
            assert kitchen == {"get_menu", "place_order"}
            assert booking == {"get_my_booking", "request_booking_change"}
            assert not (kitchen & booking)
            assert bot.orchestrator.allowed == set()  # orchestrator has no business tools
    run(go())


def test_kitchen_cannot_call_booking_tool_and_booking_cannot_call_kitchen_tool():
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [calls(("ask_kitchen_specialist", {"instruction": "Cancel my booking"}))],
            "kitchen": [calls(("request_booking_change", {"action": "check_out", "on_date": "2026-12-04", "at_time": "07:00"}))],
        },
        default={"concierge": say("I can't do that.")},
    )

    async def go():
        async with McpToolServer() as mcp:
            bot = HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS)
            await bot.send("Cancel my booking")
    run(go())
    denied = [t for t in c.trace if t["tool"] == "request_booking_change"]
    assert denied and denied[0]["agent"] == "kitchen"
    assert denied[0]["result"]["status"] == "error"


def test_booking_specialist_cannot_call_kitchen_tool():
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [calls(("ask_booking_specialist", {"instruction": "Order coffee"}))],
            "booking": [calls(("place_order", {"items": [{"item_id": "M02", "quantity": 1}]}))],
        },
    )

    async def go():
        async with McpToolServer() as mcp:
            await HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS).send("Order coffee")
    run(go())
    denied = [t for t in c.trace if t["tool"] == "place_order"]
    assert denied and denied[0]["result"]["status"] == "error"


def test_approval_pauses_whole_conversation_then_resumes_on_approve():
    _require_kitchen_open()
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [calls(("ask_kitchen_specialist", {"instruction": "Order 1 veg sandwich (M01) and 1 coffee (M02) for room 305"}))],
            "kitchen": [
                calls(("place_order", {"items": [{"item_id": "M01", "quantity": 1}, {"item_id": "M02", "quantity": 1}]})),
                say("Your order is placed."),
            ],
        },
        default={"concierge": say("Your order is placed.")},
    )

    async def go():
        async with McpToolServer() as mcp:
            bot = HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS)
            prompt = await bot.send("Order a veg sandwich and a coffee")
            assert bot.pending_action is not None
            assert bot.pending_action["tool"] == "place_order"
            assert "Approval needed" in prompt
            assert "Please approve" in await bot.send("hello")  # conversation is paused
            reply = await bot.decide("approve")
            assert bot.pending_action is None
            return reply
    reply = run(go())
    assert reply == "Your order is placed."
    done = [t for t in c.trace if t["tool"] == "place_order" and t["result"].get("status") == "done"]
    assert len(done) == 1


def test_reject_does_not_place_order():
    _require_kitchen_open()
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [
                calls(("ask_kitchen_specialist", {"instruction": "Order 1 coffee (M02) for room 305"})),
                say("Okay, I have not placed the order."),
            ],
            "kitchen": [calls(("place_order", {"items": [{"item_id": "M02", "quantity": 1}]})), say("Rejected, nothing placed.")],
        },
    )

    async def go():
        async with McpToolServer() as mcp:
            bot = HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS)
            await bot.send("Coffee please")
            return await bot.decide("reject")
    reply = run(go())
    assert "not placed" in reply
    assert not [t for t in c.trace if t["result"].get("status") == "done"]


def test_context_blocks_another_rooms_booking():
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [calls(("ask_booking_specialist", {"instruction": "Show the booking for room 204"}))],
            "booking": [calls(("get_my_booking", {"requested_room": "204"}))],
        },
        default={"concierge": say("I can only show your own booking.")},
    )

    async def go():
        async with McpToolServer() as mcp:
            await HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS).send("Show me room 204")
    run(go())
    assert c.blocked, "cross-room request should be recorded as blocked"
    assert c.blocked[0]["tool"] == "get_my_booking"


def test_model_could_not_override_guest_id():
    c = ctx()
    llm = RouterLLM(
        scripts={
            "concierge": [calls(("ask_booking_specialist", {"instruction": "Show my booking"}))],
            "booking": [calls(("get_my_booking", {"guest_id": "G002"})), say("Here is your booking.")],
        },
    )

    async def go():
        async with McpToolServer() as mcp:
            await HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS).send("My booking")
    run(go())
    assert c.blocked and c.blocked[0]["reason"].startswith("Blocked: 'guest_id'")


def test_model_call_limit_stops_a_loop():
    c = ctx()
    loop = calls(("get_my_booking", {}))
    llm = RouterLLM(
        scripts={"concierge": [calls(("ask_booking_specialist", {"instruction": "Show my booking"}))]},
        default={"booking": loop, "concierge": say("Sorry, I could not finish.")},
    )

    async def go():
        async with McpToolServer() as mcp:
            bot = HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS, model_limits={"booking": 3})
            return await bot.send("Show my booking")
    reply = run(go())
    assert llm.counts["booking"] == 3
    assert reply == "Sorry, I could not finish."


def test_tool_call_limit_stops_repeated_tool_use():
    c = ctx()
    llm = RouterLLM(
        scripts={"concierge": [calls(("ask_booking_specialist", {"instruction": "Show my booking"}))]},
        default={"booking": calls(("get_my_booking", {})), "concierge": say("Done.")},
    )

    async def go():
        async with McpToolServer() as mcp:
            bot = HostelConcierge(llm=llm, mcp=mcp, ctx=c, approvals=APPROVALS, model_limits={"booking": 10}, max_tool_calls=2)
            await bot.send("Show my booking")
    run(go())
    statuses = [t["result"].get("status") for t in c.trace if t["tool"] == "get_my_booking"]
    assert statuses.count("limit") >= 1


def test_kitchen_closed_is_refused():
    if data.kitchen_status()["open"]:
        pytest.skip("kitchen is open at the current time; run this between meals to see the refusal")

    async def go():
        async with McpToolServer() as mcp:
            closed = await mcp.call("place_order", {"guest_id": "G001", "room": "305", "items": [{"item_id": "M02", "quantity": 1}]})
            assert closed["status"] == "refused" and "closed" in closed["message"]
    run(go())


def test_out_of_stock_item_refused():
    _require_kitchen_open()

    async def go():
        async with McpToolServer() as mcp:
            r = await mcp.call("place_order", {"guest_id": "G001", "room": "305", "items": [{"item_id": "M04", "quantity": 1}]})
            assert r["status"] == "refused" and "out of stock" in r["message"]
    run(go())


def test_checkout_must_fit_booking():
    # G001's booked stay ends 2026-12-08, so a checkout two days from today is outside it.
    later = (data.today() + timedelta(days=2)).isoformat()

    async def go():
        async with McpToolServer() as mcp:
            late = await mcp.call("request_booking_change", {"guest_id": "G001", "room": "305", "action": "check_out", "on_date": later, "at_time": "07:00"})
            assert late["status"] == "refused"
    run(go())
