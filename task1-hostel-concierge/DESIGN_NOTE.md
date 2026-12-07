# Design note: Sunrise Hostel concierge

## 1. Why an orchestrator with two specialists

Booking and kitchen have separate tools and risks. One agent would hold all four tools, so a mistake in one area could reach the other. Two specialists each see only their own tools, with their own model-call budget and system prompt.

The orchestrator is the only agent the guest talks to, and it has no business tools. It picks a specialist, writes a self-contained instruction (dates, items, quantities, since specialists never see the chat), and combines the answers.

Delegation happens in `Agent._execute` in `hostel/agents.py`: calling `ask_booking_specialist` or `ask_kitchen_specialist` runs that specialist's `run()` with a fresh message list. `HostelConcierge.__init__` wires them in as subagents. One agent would likely have been enough for this scope; the split shows the orchestrator pattern and keeps access and approvals separate per area.


## 2. How approval and tool access are enforced

**Tool access.** `Agent.__init__` builds tool schemas only from `allowed_tools`. `_execute` also checks `name not in self.allowed`, so a tool the model names but was not given is refused in code. The orchestrator's allow-list is empty.

**Context.** `_inject_context` overwrites `guest_id` and `room` with session values and refuses a differing `requested_room`. The model never sees these fields (`HIDDEN_ARGS`). The MCP server checks ownership again in `_own_guest`.

**Approval.** Tools in `config/approvals.json` are gated. A `needs_approval` result makes `_execute` raise `ApprovalRequired`. `_run_calls` stores the pending call and the rest of the batch in `state.pending`, and the exception propagates through any specialist. The conversation stops until `bot.decide()`; `resume()` then runs the approved or rejected action and continues. A rejection returns "nothing was changed", which the model must report.

The system prompt alone is not enough. In a live run, the orchestrator answered "I don't have access to your booking" without calling a specialist. The prompt was tightened, but the runtime and MCP server enforce the rules regardless of what the model says.


## 3. How each hard case is tested

Tests in `tests/test_hostel.py` run against the real MCP server subprocess with a scripted model (`RouterLLM`), so no API key is needed.

| Hard case | Test |
|---|---|
| Kitchen cannot get booking tool, and the reverse | `test_specialists_only_get_their_own_tools`, `test_kitchen_cannot_call_booking_tool_and_booking_cannot_call_kitchen_tool`, `test_booking_specialist_cannot_call_kitchen_tool` |
| Approval pauses the whole conversation, then resumes | `test_approval_pauses_whole_conversation_then_resumes_on_approve` |
| Rejection places nothing | `test_reject_does_not_place_order` |
| Another room's booking is blocked | `test_context_blocks_another_rooms_booking` |
| Model cannot override guest id | `test_model_could_not_override_guest_id` |
| Model-call limit stops a loop | `test_model_call_limit_stops_a_loop` |
| Tool-call limit stops repeated use | `test_tool_call_limit_stops_repeated_tool_use` |
| Kitchen closed / out of stock refused | `test_kitchen_closed_is_refused`, `test_out_of_stock_item_refused` |
| Checkout must fit the booking | `test_checkout_must_fit_booking` |

Kitchen tests depend on the clock and skip when the kitchen is in the wrong state. Run with `HOSTEL_NOW=2026-12-07T08:00:00` and again with `HOSTEL_NOW=2026-12-07T15:30:00` to cover both.
