"""Agent runtime: orchestrator + two specialists.

Enforced in code here (not in prompts):
- model-call cap per agent per request, and tool-call cap per tool per request
- per-agent tool allow-lists (a specialist only gets its own MCP tools)
- trusted context: guest_id and room come from the session, never the model
- approval: tools listed in config pause the whole conversation; the stack of
  suspended agents is kept in state and resumed after the guest decides
"""
import json
from dataclasses import dataclass, field

from hostel import data

HIDDEN_ARGS = {"guest_id", "room", "confirmed"}  # never shown to the model


class ApprovalRequired(Exception):
    def __init__(self, action: dict):
        super().__init__(action["summary"])
        self.action = action
        self.sub = None  # (specialist, its RunState) when raised from inside a specialist


@dataclass(frozen=True)
class RequestContext:
    """Trusted session context, built by the app. The model never supplies it."""
    guest_id: str
    room: str
    name: str = ""
    trace: list = field(default_factory=list, compare=False)
    blocked: list = field(default_factory=list, compare=False)


@dataclass
class Budget:
    """Counters shared by every agent that handles one guest message."""
    max_tool_calls: int
    model_calls: dict = field(default_factory=dict)
    tool_calls: dict = field(default_factory=dict)


@dataclass
class RunState:
    messages: list
    budget: Budget | None = None
    pending: dict | None = None


def _schema_from_mcp(tool) -> dict:
    schema = tool.inputSchema or {}
    props = {k: v for k, v in schema.get("properties", {}).items() if k not in HIDDEN_ARGS}
    required = [r for r in schema.get("required", []) if r not in HIDDEN_ARGS]
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


def _clean(msg: dict) -> dict:
    return {k: v for k, v in msg.items() if v is not None}


class Agent:
    def __init__(self, *, name, system_prompt, llm, ctx, max_model_calls,
                 allowed_tools=(), mcp=None, approvals=(), subagents=None):
        self.name = name
        self.system_prompt = system_prompt
        self.llm = llm
        self.ctx = ctx
        self.max_model_calls = max_model_calls
        self.allowed = set(allowed_tools)
        self.approvals = set(approvals)
        self.subagents = dict(subagents or {})
        self.mcp = mcp
        self.schemas = []
        for tool_name in sorted(self.allowed):
            if mcp is None or tool_name not in mcp.tools:
                raise ValueError(f"{name}: '{tool_name}' is not served by the MCP server")
            self.schemas.append(_schema_from_mcp(mcp.tools[tool_name]))
        for sub_name, sub in self.subagents.items():
            self.schemas.append({
                "type": "function",
                "function": {
                    "name": sub_name,
                    "description": f"Delegate to the {sub.name} specialist. Pass a complete, self-contained instruction; the specialist cannot see the chat.",
                    "parameters": {
                        "type": "object",
                        "properties": {"instruction": {"type": "string", "description": "Full instruction with all details."}},
                        "required": ["instruction"],
                    },
                },
            })

    # ---- main loop -------------------------------------------------------
    async def run(self, state: RunState) -> str:
        while True:
            used = state.budget.model_calls.get(self.name, 0)
            if used >= self.max_model_calls:
                return f"Stopped: the {self.name} agent reached its limit of {self.max_model_calls} model calls for this request."
            state.budget.model_calls[self.name] = used + 1
            msg = await self.llm.chat(state.messages, self.schemas)
            state.messages.append(_clean(msg))
            calls = msg.get("tool_calls") or []
            if not calls:
                return msg.get("content") or ""
            await self._run_calls(state, calls)

    async def _run_calls(self, state: RunState, calls: list):
        for i, tc in enumerate(calls):
            try:
                result = await self._execute(tc, state)
            except ApprovalRequired as a:
                state.pending = {"tc": tc, "remaining": calls[i + 1:], "action": a.action, "sub": a.sub}
                raise
            state.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result, default=str)})

    async def resume(self, state: RunState, decision: str) -> str:
        p = state.pending
        try:
            if p["sub"]:
                sub, sub_state = p["sub"]
                result = {"result": await sub.resume(sub_state, decision)}
            else:
                result = await self._decide(p["action"], decision)
        except ApprovalRequired as a:
            p["action"] = a.action
            p["sub"] = a.sub or p["sub"]
            state.pending = p
            raise
        state.pending = None
        state.messages.append({"role": "tool", "tool_call_id": p["tc"]["id"], "content": json.dumps(result, default=str)})
        await self._run_calls(state, p["remaining"])
        return await self.run(state)

    # ---- tool execution --------------------------------------------------
    async def _execute(self, tc: dict, state: RunState) -> dict:
        name = tc["function"]["name"]
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            return self._record(name, {}, {"status": "error", "message": "Arguments were not valid JSON."})

        budget = state.budget
        used = budget.tool_calls.get(name, 0)
        if used >= budget.max_tool_calls:
            return self._record(name, args, {"status": "limit", "message": f"'{name}' reached its limit of {budget.max_tool_calls} calls for this request."})
        budget.tool_calls[name] = used + 1

        if name in self.subagents:
            sub = self.subagents[name]
            sub_state = RunState(
                messages=[
                    {"role": "system", "content": sub.system_prompt},
                    {"role": "user", "content": str(args.get("instruction", ""))},
                ],
                budget=budget,
            )
            try:
                text = await sub.run(sub_state)
            except ApprovalRequired as a:
                a.sub = (sub, sub_state)
                raise
            return self._record(name, args, {"result": text})

        if name not in self.allowed:
            return self._record(name, args, {"status": "error", "message": f"'{name}' is not available to the {self.name} specialist."})

        try:
            args = self._inject_context(args)
        except PermissionError as err:
            self.ctx.blocked.append({"agent": self.name, "tool": name, "requested": args, "reason": str(err)})
            return self._record(name, args, {"status": "blocked", "message": str(err)})

        result = await self.mcp.call(name, args)
        if result.get("status") == "needs_approval" and name in self.approvals:
            raise ApprovalRequired({"tool": name, "args": args, "summary": result["summary"]})
        if result.get("status") == "needs_approval":
            result = await self.mcp.call(name, {**args, "confirmed": True})
        return self._record(name, args, result)

    async def _decide(self, action: dict, decision: str) -> dict:
        if decision != "approve":
            return self._record(action["tool"], action["args"], {"status": "rejected", "message": "The guest rejected this action. Nothing was changed."})
        result = await self.mcp.call(action["tool"], {**action["args"], "confirmed": True})
        return self._record(action["tool"], action["args"], result)

    def _inject_context(self, args: dict) -> dict:
        args = {k: v for k, v in args.items() if k != "confirmed"}
        for key, trusted in (("guest_id", self.ctx.guest_id), ("room", self.ctx.room)):
            if key in args and str(args[key]) != trusted:
                raise PermissionError(f"Blocked: '{key}' must be the guest's own session value, not {args[key]}.")
            args[key] = trusted
        requested = args.get("requested_room")
        if requested and str(requested) != self.ctx.room:
            raise PermissionError(f"Blocked: room {requested} is not the guest's room. Only the guest's own booking and orders are available.")
        return args

    def _record(self, name: str, args: dict, result: dict) -> dict:
        self.ctx.trace.append({"agent": self.name, "tool": name, "args": args, "result": result})
        return result


# ---- prompts -------------------------------------------------------------
ORCHESTRATOR_PROMPT = """You are the Sunrise Hostel concierge. You are the only agent the guest talks to. You have no booking or kitchen tools of your own.
- You do not know the guest's booking or kitchen data. Never answer from memory or say you lack access. Always call a specialist first, then answer from its result.
- For booking questions or actions (own room, room number, dates, status, check-in, check-out), call ask_booking_specialist.
- For kitchen questions or orders (menu, stock, kitchen open or closed, food orders), call ask_kitchen_specialist.
- If a request spans both areas, call both and combine the answers into one reply.
- Specialists cannot see the chat. Write each instruction as a complete, self-contained request with all details (dates, times, items, quantities).
- The guest's identity and room are already known from the session. Never ask the guest for their room number or guest id; the specialists use the session room automatically.
- If something needed is missing (what to order, check-in or checkout date and time), ask the guest instead of guessing.
- Politely decline requests unrelated to the hostel booking or kitchen.
- Report faithfully: only say an action happened if a specialist confirmed it. If an action was rejected, refused, or is awaiting approval, say so plainly."""

BOOKING_PROMPT = """You are the Booking specialist for Sunrise Hostel. You serve only the guest in this session.
- To show the booking, call get_my_booking.
- If the guest asks about another room, call get_my_booking with requested_room set to that room and report what the tool returns.
- To check in or check out, call request_booking_change with action 'check_in' or 'check_out', on_date (YYYY-MM-DD) and at_time (HH:MM). The guest must approve it; say it is proposed and awaiting approval.
- Refuse any action the tools report as refused. Never report an action as done unless the tool returned status 'done'."""

KITCHEN_PROMPT = """You are the Kitchen specialist for Sunrise Hostel. You serve only the guest in this session.
- To show the menu, stock and whether the kitchen is open now, call get_menu.
- The delivery room is the session room; do not ask for it.
- To order, call place_order with items as a list of {item_id, quantity} using ids from the menu. The guest must approve it; say it is proposed and awaiting approval.
- If the tool refuses (kitchen closed, out of stock), say so plainly and suggest available alternatives from the menu.
- Never report an order as placed unless the tool returned status 'done'."""

DEFAULT_MODEL_LIMITS = {"orchestrator": 6, "booking": 4, "kitchen": 4}
DEFAULT_MAX_TOOL_CALLS = 3
BOOKING_TOOLS = ("get_my_booking", "request_booking_change")
KITCHEN_TOOLS = ("get_menu", "place_order")


class HostelConcierge:
    def __init__(self, llm, mcp, ctx: RequestContext, approvals, model_limits=None,
                 max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS):
        limits = {**DEFAULT_MODEL_LIMITS, **(model_limits or {})}
        self.limits = limits
        self.max_tool_calls = max_tool_calls
        today = data.today().isoformat()
        self.booking = Agent(
            name="booking", system_prompt=f"{BOOKING_PROMPT}\nToday's date is {today}.", llm=llm, ctx=ctx,
            max_model_calls=limits["booking"], allowed_tools=BOOKING_TOOLS, mcp=mcp, approvals=approvals,
        )
        self.kitchen = Agent(
            name="kitchen", system_prompt=KITCHEN_PROMPT, llm=llm, ctx=ctx,
            max_model_calls=limits["kitchen"], allowed_tools=KITCHEN_TOOLS, mcp=mcp, approvals=approvals,
        )
        self.orchestrator = Agent(
            name="orchestrator", system_prompt=f"{ORCHESTRATOR_PROMPT}\nToday's date is {today}.", llm=llm, ctx=ctx,
            max_model_calls=limits["orchestrator"],
            subagents={"ask_booking_specialist": self.booking, "ask_kitchen_specialist": self.kitchen},
        )
        # Short-term memory: the orchestrator's history lives here for the whole session.
        self.state = RunState(messages=[{"role": "system", "content": self.orchestrator.system_prompt}])

    @property
    def pending_action(self) -> dict | None:
        return self.state.pending["action"] if self.state.pending else None

    async def send(self, text: str) -> str:
        if self.state.pending:
            return "Please approve or reject the pending action first."
        self.state.budget = Budget(max_tool_calls=self.max_tool_calls)
        self.state.messages.append({"role": "user", "content": text})
        return await self._step(lambda: self.orchestrator.run(self.state))

    async def decide(self, decision: str) -> str:
        if not self.state.pending:
            return "There is nothing to approve."
        return await self._step(lambda: self.orchestrator.resume(self.state, decision))

    async def _step(self, fn) -> str:
        try:
            return await fn()
        except ApprovalRequired as a:
            return f"Approval needed: {a.action['summary']} Reply approve or reject."
