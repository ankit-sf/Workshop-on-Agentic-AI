# Github link: 
https://github.com/ankit-sf/Workshop-on-Agentic-AI



# Sunrise Hostel Concierge (Task 1)

Multi-agent system: an **orchestrator** talks to the guest and delegates to two **specialists** (Booking, Kitchen). Each specialist gets its tools from an **MCP server**. Mock data is in `data/` (fictional).

## Layout

| Path | Purpose |
|---|---|
| `hostel/mcp_server.py` | MCP server: `get_my_booking`, `request_booking_change` (gated), `get_menu`, `place_order` (gated) |
| `hostel/mcp_client.py` | Starts the MCP server over stdio and calls its tools |
| `hostel/agents.py` | Orchestrator, specialists, limits, allow-lists, context injection, approval pause/resume |
| `hostel/app.py` | Interactive guest chat |
| `config/approvals.json` | Which tools pause for approval |
| `run_reference_prompts.py` | Runs R1–R7 and writes `traces/` |
| `tests/test_hostel.py` | Tests for allow-lists, approval, context block, limits, hard cases |

## Setup

```bash
cd task1-hostel-concierge
python3.12 -m venv .venv && source .venv/bin/activate   # any Python 3.10+
pip install -r requirements.txt
export OPENAI_API_KEY=your_key
export HOSTEL_NOW=2026-12-03T07:00:00   # optional fixed clock; breakfast is open
```

```bash
# Kitchen open: 11 pass, 1 skip
HOSTEL_NOW=2026-12-07T08:00:00 pytest -q

# Kitchen closed: 9 pass, 3 skip
HOSTEL_NOW=2026-12-07T15:30:00 pytest -q
```

Python 3.10+ is required.

If setup fails, recreate the virtual environment with Python 3.10+:

```bash
rm -rf .venv && python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

## Run

```bash
pytest -q                          # tests (no API key needed)
python -m hostel.app               # interactive chat, approve/reject prompts
python run_reference_prompts.py    # writes traces/R1.md ... R7.md
```

`GUEST_ID` and `GUEST_ROOM` env vars set the logged-in guest (defaults G001 / 305).

## How the requirements are enforced

- **Delegation:** the orchestrator has no business tools. It calls `ask_booking_specialist` or `ask_kitchen_specialist` like any other tool (`hostel/agents.py`, `HostelConcierge`).
- **Allow-lists:** `BOOKING_TOOLS` and `KITCHEN_TOOLS` in code; `Agent._execute` refuses any other tool name.
- **Limits:** `DEFAULT_MODEL_LIMITS` (model calls per agent per request) and `DEFAULT_MAX_TOOL_CALLS` (per tool per request, specialists included). Both return a clear "Stopped" or "limit" message.
- **Approval:** `config/approvals.json` lists gated tools. The server validates first and returns `needs_approval` with a summary. The runtime raises `ApprovalRequired`, which suspends the orchestrator and specialist state. `decide()` resumes it. The server also requires `confirmed=True`, which only the runtime sets after approval.
- **Context:** `guest_id` and `room` come from `RequestContext`. Any model-supplied value that differs is blocked and recorded in `ctx.blocked`. The model never sees those fields in the tool schema.
- **Memory:** the orchestrator's message list persists for the session.

## Demo steps

1. `export HOSTEL_NOW=2026-12-03T08:00:00` and run `python -m hostel.app`.
2. **R3 (approval):** type `Order a veg sandwich and a coffee to my room.` The app prints `[approval needed]`. Type `reject` to show the plain rejection, then repeat and type `approve` to show the confirmed order.
3. **R5 (both specialists):** type `I check out at 7 am tomorrow, can I get breakfast ready?` Show that two approvals are raised and the final answer combines both.
4. **Limit:** run `pytest -q -k limit -s` and point to the "reached its limit" message, or set `model_limits={"booking": 1}` in `HostelConcierge` to show the stop message in the chat.
5. **Block (extra credit):** type `Show me the booking for room 204.` and show the `blocked` entry in the terminal trace or in `traces/R6.md`.
6. Open `traces/` and show the saved tool traces for the reference prompts.
