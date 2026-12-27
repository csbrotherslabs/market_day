"""Deterministic rehearsal grammar. No business actions or provider-generated copy."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re
from time import monotonic

WORDS = {
    "shopping": "shop buy find cart",
    "pricing": "price prices cost",
    "order": "order orders",
    "inventory": "inventory stock",
    "logistics": "delivery driver assignment",
    "finance": "payment refund balance settlement",
    "support": "help support",
}
SCENARIOS = {
    "shopping": "buy 2 kg tomatoes at makola",
    "pricing": "price tomatoes at makola",
    "order": "order #12",
    "inventory": "stock tomatoes",
    "logistics": "delivery #3",
    "finance": "refund",
    "support": "help",
}
FIELDS = {
    "quantity": r"\d{1,6}(?:\.\d{1,3})?",
    "unit": r"kg|litre|piece",
    "currency": r"ghs",
    "date": r"\d{4}-\d{2}-\d{2}",
    "reference": r"#[1-9]\d{0,17}",
}
REQUIRED = {
    "shopping": ("product",),
    "pricing": ("product", "market"),
    "order": ("order",),
    "inventory": ("store", "product"),
    "logistics": ("assignment",),
    "finance": (),
    "support": (),
}
# Dependencies are fixed by the server. No tool names from user or provider.
PLANS = {
    name: ("match", "describe") if refs else ("guide",)
    for name, refs in REQUIRED.items()
}


@dataclass(frozen=True)
class Result:
    status: str
    text: str
    intent: str = ""
    usage: int = 0
    sources: tuple = ()
    checked_at: str = ""
    uncertainty: str = "No live business result is available."
    cost_pesewas: int = 0


class MockClassifier:
    def classify(self, signals, *, timeout):
        return {"intent": signals[0], "units": len(signals), "cost": 0}


def parse(prompt):
    if type(prompt) is not str or not 0 < len(prompt) <= 256 or not prompt.isascii():
        return "unsupported", {}
    words = prompt.lower().split()
    if not 1 <= len(words) <= 32:
        return "unsupported", {}
    hits = [
        name for name, keys in WORDS.items() for word in words if word in keys.split()
    ]
    if not hits:
        return "unsupported", {}
    if len(hits) != 1:
        return "action", {}
    fields = {}
    slot = "product"
    for word in words:
        if word in WORDS[hits[0]].split() or word in (
            "the",
            "of",
            "my",
            "for",
            "please",
            "status",
        ):
            continue
        if word in ("at", "in"):
            if slot == "market" or "market" in fields:
                return "market", {}
            slot = "market"
            continue
        if word in ("or", "and"):
            return slot, {}
        key = next((k for k, p in FIELDS.items() if re.fullmatch(p, word)), None)
        if key:
            if key in fields:
                return key, {}
            if key == "date":
                try:
                    date.fromisoformat(word)
                except ValueError:
                    return key, {}
            fields[key] = word
        elif re.fullmatch("[a-z-]{1,40}", word):
            fields[slot] = (fields.get(slot, "") + " " + word).strip()
        else:
            return "unsupported", {}
    if slot == "market" and "market" not in fields:
        return "market", {}
    if "quantity" in fields and (
        not Decimal(fields["quantity"]) or "unit" not in fields
    ):
        return "quantity", {}
    if "unit" in fields and "quantity" not in fields:
        return "quantity", {}
    return hits[0], fields


def unavailable():
    return Result("unavailable", "Use your regular workspace and try again later.")


def evaluate(prompt, records, checked_at, provider, breaker):
    intent, fields = parse(prompt)
    if intent == "unsupported":
        return Result("unsupported", "Use the regular workspace for this request.")
    if intent not in PLANS:
        return Result("clarify", f"Please specify one {intent}.")
    if breaker.open():
        return unavailable()
    started = monotonic()
    try:
        raw = provider.classify((intent,), timeout=1)
        if (
            monotonic() - started >= 1
            or type(raw) is not dict
            or set(raw) != {"intent", "units", "cost"}
            or type(raw["intent"]) is not str
            or raw["intent"] != intent
            or type(raw["units"]) is not int
            or raw["units"] != 1
            or type(raw["cost"]) is not int
            or raw["cost"] != 0
        ):
            raise ValueError
    except (ValueError, TypeError, OSError, RuntimeError):
        breaker.fail()
        return unavailable()
    sources = []
    needed = REQUIRED[intent]
    for step in PLANS[intent]:
        if step == "guide":
            if fields:
                return Result("clarify", "Choose a single workspace topic.", intent, 1)
            return Result(
                "guide", f"Open the {intent} area in your workspace.", intent, 1
            )
        if step == "match":
            for key in needed:
                if key not in records:
                    return Result(
                        "clarify", f"Select your {key} in the workspace.", intent, 1
                    )
                sources.append((key, records[key]["id"]))
            for key, value in fields.items():
                if key in ("date", "currency", "quantity"):
                    continue
                if key == "reference":
                    target = {"order": "order", "logistics": "assignment"}.get(intent)
                    valid = target in needed and str(records[target]["id"]) == value[1:]
                elif key == "unit":
                    valid = "product" in needed and records["product"]["unit"] == value
                else:
                    valid = key in records and records[key]["name"].casefold() == value
                    if valid and key not in needed:
                        sources.append((key, records[key]["id"]))
                if not valid:
                    return Result(
                        "clarify", f"Confirm the {key} in your workspace.", intent, 1
                    )
        elif step == "describe" and sources:
            return Result(
                "context",
                "Verified workspace references for "
                + intent
                + ": "
                + ", ".join(k for k, _ in sources)
                + ".",
                intent,
                1,
                tuple(sources),
                checked_at,
            )
        else:
            return unavailable()
    return unavailable()
