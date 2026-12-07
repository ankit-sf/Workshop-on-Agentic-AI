"""Sunrise Hostel MCP server. Serves the booking and kitchen tools.

guest_id and room are trusted session values injected by the agent runtime,
never supplied by the model. Gated tools (request_booking_change, place_order)
validate first, return 'needs_approval' with a summary, and only change data
when called again with confirmed=True. The runtime sets confirmed only after
the guest approves.
"""
from datetime import date, time

from mcp.server.fastmcp import FastMCP

from hostel import data

mcp = FastMCP("sunrise-hostel")
store = data.Store()


def _refused(message: str) -> dict:
    return {"status": "refused", "message": message}


def _own_guest(guest_id: str, room: str):
    g = store.guest(guest_id)
    return g if g and g["room"] == room else None


@mcp.tool()
def get_my_booking(guest_id: str, room: str, requested_room: str | None = None) -> dict:
    """Show the guest's own room, dates and status. Pass requested_room only if the guest asks about a different room."""
    if requested_room and requested_room != room:
        return _refused(f"Room {requested_room} is not your room. You can only view your own booking.")
    g = _own_guest(guest_id, room)
    if g is None:
        return {"status": "not_found", "message": "No booking found for your room."}
    return {
        "status": "ok",
        "booking": {
            "name": g["name"],
            "room": g["room"],
            "check_in": g["check_in"],
            "checkout": g["checkout"],
            "status": g["status"],
            "scheduled_checkout": g.get("scheduled_checkout"),
        },
    }


@mcp.tool()
def request_booking_change(guest_id: str, room: str, action: str, on_date: str, at_time: str, confirmed: bool = False) -> dict:
    """Propose a check-in or check-out. action must be 'check_in' or 'check_out', on_date YYYY-MM-DD, at_time HH:MM. The guest must approve before it applies."""
    g = _own_guest(guest_id, room)
    if g is None:
        return {"status": "not_found", "message": "No booking found for your room."}
    try:
        day = date.fromisoformat(on_date)
        time.fromisoformat(at_time)
    except ValueError:
        return _refused("Date must be YYYY-MM-DD and time must be HH:MM.")

    check_in = date.fromisoformat(g["check_in"])
    checkout = date.fromisoformat(g["checkout"])
    today = data.today()

    if action == "check_out":
        if g["status"] != "checked-in":
            return _refused(f"You can only check out while checked in. Your status is {g['status']}.")
        if not today <= day <= checkout:
            return _refused(f"Checkout must be between today and your booked checkout date {g['checkout']}.")
        summary = f"Check out of room {room} on {day} at {at_time}."
    elif action == "check_in":
        if g["status"] != "booked":
            return _refused(f"You cannot check in now. Your status is {g['status']}.")
        if not check_in <= day <= checkout:
            return _refused(f"Check-in must fall within your booking ({g['check_in']} to {g['checkout']}).")
        summary = f"Check in to room {room} on {day} at {at_time}."
    else:
        return _refused("Action must be 'check_in' or 'check_out'.")

    if not confirmed:
        return {"status": "needs_approval", "summary": summary}

    if action == "check_out":
        g["scheduled_checkout"] = f"{day} {at_time}"
    else:
        g["status"] = "checked-in"
    return {"status": "done", "message": f"Confirmed: {summary}"}


@mcp.tool()
def get_menu() -> dict:
    """Show the menu with price, allergens and stock, and whether the kitchen is open now."""
    items = [
        {
            "id": i["id"],
            "name": i["name"],
            "price": i["price"],
            "allergens": i["allergens"],
            "stock": i["stock"],
            "available": i["stock"] > 0,
        }
        for i in store.menu
    ]
    return {"status": "ok", "kitchen": data.kitchen_status(), "menu": items}


@mcp.tool()
def place_order(guest_id: str, room: str, items: list[dict], confirmed: bool = False) -> dict:
    """Order food for the guest's room. items is a list of {"item_id": "M01", "quantity": 1}. The guest must approve before it is placed."""
    g = _own_guest(guest_id, room)
    if g is None or g["status"] != "checked-in":
        return _refused("Orders can only be placed for the room of a checked-in guest.")
    ks = data.kitchen_status()
    if not ks["open"]:
        return _refused(f"The kitchen is closed right now ({ks['time']}). Hours: {'; '.join(ks['hours'])}.")
    if not items:
        return {"status": "invalid", "message": "No items were given. Ask the guest what to order."}

    lines, problems, total = [], [], 0
    for line in items:
        item = store.menu_item(str(line.get("item_id", "")))
        qty = int(line.get("quantity", 1))
        if item is None:
            problems.append(f"'{line.get('item_id')}' is not on the menu")
        elif qty < 1:
            problems.append(f"quantity for {item['name']} must be at least 1")
        elif item["stock"] == 0:
            problems.append(f"{item['name']} is out of stock")
        elif item["stock"] < qty:
            problems.append(f"only {item['stock']} {item['name']} left")
        else:
            lines.append((item, qty))
            total += item["price"] * qty
    if problems:
        return _refused("; ".join(problems))

    summary = f"Order for room {room}: " + ", ".join(f"{q} x {i['name']}" for i, q in lines) + f". Total {total}."
    if not confirmed:
        return {"status": "needs_approval", "summary": summary}

    for item, qty in lines:
        item["stock"] -= qty
    order_id = f"O{len(store.orders) + 1:03d}"
    store.orders.append({"order_id": order_id, "room": room, "summary": summary})
    return {"status": "done", "order_id": order_id, "message": f"Order {order_id} placed. {summary}"}


if __name__ == "__main__":
    mcp.run()
