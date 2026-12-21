"""Phase 3: the pickup order and the call's state, independent of any voice framework.

The voice pipeline only turns speech into text and back. Every decision about the
order goes through OrderSession, which enforces the rules in code rather than
trusting the model to follow its prompt.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

E164_US = re.compile(r"^\+1[2-9]\d{9}$")


@dataclass
class Item:
    name: str
    quantity: int = 1
    notes: str = ""


@dataclass
class Order:
    restaurant: str
    phone: str
    items: list[Item]
    customer_name: str
    pickup_time: str = "as soon as possible"
    callback_number: str | None = None
    budget: float | None = None  # maximum total you'll accept, before tip
    allow_substitutions: bool = False
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Order":
        data = dict(data)
        data["items"] = [Item(**i) if isinstance(i, dict) else Item(str(i)) for i in data.get("items", [])]
        return cls(**data)

    @classmethod
    def load(cls, path: Path) -> "Order":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> list[str]:
        problems = []
        if not self.restaurant.strip():
            problems.append("The order needs the restaurant's name.")
        if not E164_US.match(self.phone):
            problems.append("The restaurant's phone must be a US number like +13125550123.")
        if not self.items:
            problems.append("The order has no items.")
        for item in self.items:
            if not item.name.strip():
                problems.append("An item has no name.")
            if not 1 <= item.quantity <= 20:
                problems.append(f"{item.name}: quantity must be 1 to 20.")
        if not self.customer_name.strip():
            problems.append("The order needs the name to put it under.")
        if self.callback_number and not E164_US.match(self.callback_number):
            problems.append("The callback number must be a US number like +13125550123.")
        if self.budget is not None and self.budget <= 0:
            problems.append("The budget must be more than zero.")
        return problems

    def describe(self) -> str:
        items = "; ".join(f"{i.quantity} x {i.name}" + (f" ({i.notes})" if i.notes else "") for i in self.items)
        budget = f", up to ${self.budget:.2f}" if self.budget else ""
        return (f"Pickup order from {self.restaurant} ({self.phone}) under {self.customer_name}: {items}. "
                f"Pickup {self.pickup_time}{budget}. Pay at pickup.")


@dataclass
class CallOutcome:
    status: str = "in_progress"  # placed | not_placed | handed_off | aborted | in_progress
    confirmed: list[dict] = field(default_factory=list)
    unavailable: list[dict] = field(default_factory=list)
    pickup_time: str | None = None
    total_quoted: float | None = None
    reason: str = ""
    events: list[str] = field(default_factory=list)
    transcript: list[str] = field(default_factory=list)

    def to_dict(self, include_transcript: bool = False) -> dict:
        data = asdict(self)
        if not include_transcript:
            data.pop("transcript")
        return data

    def report(self, order: Order) -> str:
        head = {
            "placed": f"Order placed at {order.restaurant}.",
            "not_placed": f"The order at {order.restaurant} wasn't placed.",
            "handed_off": f"{order.restaurant} needs you to call them yourself.",
            "aborted": f"I ended the call to {order.restaurant} early.",
            "in_progress": f"The call to {order.restaurant} didn't finish.",
        }[self.status]
        lines = [head]
        if self.confirmed:
            lines.append("Confirmed: " + "; ".join(f"{c['quantity']} x {c['name']}" for c in self.confirmed))
        if self.unavailable:
            lines.append("Unavailable: " + "; ".join(u["name"] for u in self.unavailable))
        if self.pickup_time:
            lines.append(f"Pickup: {self.pickup_time}")
        if self.total_quoted is not None:
            lines.append(f"Total they quoted: ${self.total_quoted:.2f}")
        if self.reason:
            lines.append(f"Why: {self.reason}")
        return "\n".join(lines)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


class OrderSession:
    """Tool handlers the model calls during the call. Each returns a short instruction for the model."""

    def __init__(self, order: Order):
        self.order = order
        self.outcome = CallOutcome()
        self.ended = False

    def _find(self, name: str) -> Item | None:
        target = _norm(name)
        for item in self.order.items:
            n = _norm(item.name)
            if n == target or n in target or target in n:
                return item
        return None

    def _resolved(self) -> set[str]:
        return {_norm(c["name"]) for c in self.outcome.confirmed} | {_norm(u["name"]) for u in self.outcome.unavailable}

    def confirm_item(self, name: str, quantity: int) -> dict:
        item = self._find(name)
        if item is None:
            return {"ok": False, "say": "That item isn't on the order. Only order what's on the list."}
        if int(quantity) != item.quantity:
            return {"ok": False, "say": f"The order is for {item.quantity} of {item.name}. Correct the quantity."}
        if _norm(item.name) not in self._resolved():
            self.outcome.confirmed.append({"name": item.name, "quantity": item.quantity})
            self.outcome.events.append(f"confirmed {item.quantity} x {item.name}")
        return {"ok": True, "remaining": self.remaining()}

    def mark_unavailable(self, name: str, offered_alternative: str = "") -> dict:
        item = self._find(name)
        if item is None:
            return {"ok": False, "say": "That item isn't on the order."}
        if _norm(item.name) not in self._resolved():
            self.outcome.unavailable.append({"name": item.name, "offered": offered_alternative})
            self.outcome.events.append(f"unavailable: {item.name}")
        say = ("Skip it; substitutions aren't approved."
               if not self.order.allow_substitutions else "You may accept a close substitute at a similar price.")
        return {"ok": True, "say": say, "remaining": self.remaining()}

    def set_pickup_time(self, time: str) -> dict:
        self.outcome.pickup_time = str(time).strip()
        self.outcome.events.append(f"pickup time {self.outcome.pickup_time}")
        return {"ok": True}

    def set_total(self, amount: float) -> dict:
        try:
            total = float(amount)
        except (TypeError, ValueError):
            return {"ok": False, "say": "Ask them to repeat the total."}
        self.outcome.total_quoted = total
        self.outcome.events.append(f"total quoted ${total:.2f}")
        if self.order.budget is not None and total > self.order.budget:
            return {"ok": False, "over_budget": True,
                    "say": "The total is over the approved budget. Politely cancel the order and end the call."}
        return {"ok": True}

    def remaining(self) -> list[str]:
        done = self._resolved()
        return [i.name for i in self.order.items if _norm(i.name) not in done]

    def end_call(self, status: str, reason: str = "") -> dict:
        if status == "placed":
            problems = []
            if self.remaining():
                problems.append("these items aren't confirmed yet: " + ", ".join(self.remaining()))
            if not self.outcome.confirmed:
                problems.append("nothing was confirmed")
            if not self.outcome.pickup_time:
                problems.append("no pickup time yet")
            if (self.order.budget is not None and self.outcome.total_quoted is not None
                    and self.outcome.total_quoted > self.order.budget):
                problems.append("the total is over budget")
            if problems:
                return {"ok": False, "say": "You can't end as placed: " + "; ".join(problems) + "."}
        if status not in {"placed", "not_placed", "handed_off", "aborted"}:
            status = "not_placed"
        self.outcome.status = status
        self.outcome.reason = reason
        self.ended = True
        return {"ok": True, "say": "Say a short thank-you and goodbye. The call will end."}
