"""Run-scoped deterministic fixtures. Values never enter a live gateway."""

from secrets import randbelow
from .access import require

# Scenario responses are deliberately independent of the acceptance wording.
FIXTURES = {
    "T01": (
        "Profile B01 · test number ending 001 · email blank",
        "Denied · number does not match",
        "",
        "B01 · WhatsApp verified",
        "Consumed challenge · rejected",
        "",
        "SMS verified · B01 · buyer only · 1 account",
    ),
    "T02": (
        "GPS off · manual search enabled",
        "Makola Market pinned",
        "Latitude must be between −90 and 90",
        "Out of coverage · checkout disabled",
        "Delivery available",
        "Makola Market · Blue kiosk",
        "",
    ),
    "T03": (
        "2 stalls · fresh tomatoes",
        "Ama · GH₵20/kg",
        "Kojo · GH₵22/kg",
        "",
        "2 active stalls · closed stall hidden",
        "Image pending · placeholder",
        "Ama 20 · Kojo 22 · GHS/kg",
    ),
    "T04": (
        "",
        "Rejected · weight must be positive",
        "Rejected · choose multiples of 250 g",
        "Saved revision 1 · GH₵15",
        "",
        "Conflict · reload cart",
        "",
    ),
    "T05": (
        "2 groups · GH₵58",
        "Quote expired · review GH₵60",
        "GH₵60 · unpaid",
        "MoMo request #1 · pending",
        "MoMo status unknown · do not retry",
        "",
        "",
    ),
    "T06": (
        "Order 01 · 2 kg tomatoes",
        "Other stall · access denied",
        "5,000 g available",
        "Conflict · fresh inventory loaded",
        "",
        "",
        "",
    ),
    "T07": (
        "Purchase P01 · cap 4000 pesewas",
        "Authorization expired",
        "Assigned worker · mock MFA accepted",
        "Over budget · no purchase",
        "",
        "",
        "",
    ),
    "T08": (
        "Roma · 2 kg · assigned",
        "Hold · no Roma stock",
        "Proposal sent · GH₵40",
        "Blocked · waiting on buyer",
        "Roma → round · 2 kg each",
        "",
        "",
    ),
    "T09": (
        "Lot 12 · awaiting inspection",
        "Denied · independent review required",
        "Lot 12 · bruising detected",
        "",
        "",
        "",
        "",
    ),
    "T10": (
        "Missing line · release blocked",
        "All 3 lines packed",
        "S01 · driver pending",
        "S01 damaged · no transfer",
        "S02 replacement · ready",
        "",
        "",
    ),
    "T11": (
        "Assigned · Makola",
        "Offline · last pin stale",
        "Backup driver assigned",
        "Update denied · previous driver",
        "Blue kiosk · connected",
        "Private proof D01",
        "Already delivered · D01",
    ),
    "T12": (
        "Receipt R01 · tomatoes",
        "Case C01 · wrong product",
        "C01 · onions delivered",
        "Other thread · access denied",
        "Refund denied · support role",
        "",
        "",
    ),
    "T13": (
        "Draft · 6000 pesewas",
        "Denied · maker cannot approve",
        "Payee A · amount matched",
        "Posted once",
        "",
        "",
        "",
    ),
    "T14": (
        "Preview · queue empty",
        "Subscribed · Makola",
        "1 edition queued",
        "Consent withdrawn",
        "",
        "",
        "Subscribed → withdrawn · 0 deliveries",
    ),
    "T15": (
        "Lumi · Tomatoes, onions, peppers",
        "Draft only · GH₵0 paid",
        "Draft awaits confirmation",
        "Denied · original session required",
        "Expired · request a fresh claim",
        "",
        "",
    ),
}


def exercise(run, post):
    data = run.simulation.copy()
    step = run.step
    pos = run.position
    code = run.code
    require("response" not in data)
    # Restore the pre-action state on retest, including a pending mock challenge.
    data["baseline"] = data.copy()
    message = FIXTURES[code][pos]
    if code == "T01":
        if pos in (2, 5):
            data["pin"] = str(100000 + randbelow(900000))
            data["channel"] = "WhatsApp" if pos == 2 else "SMS"
            message = data["channel"] + " · One code delivered to your mock inbox."
        if pos in (3, 6):
            if not data.get("pin") or post.get("pin") != data["pin"]:
                return "Code mismatch. Check the mock inbox and try again."
            data.pop("pin")
            data["verified"] = True
        if pos == 4:
            require(data.get("verified") and "pin" not in data)
    elif code == "T02":
        if pos in (1, 3, 4):
            data["map"] = "Outside" if pos == 3 else "Makola"
        if pos == 5:
            data["landmark"] = "Blue kiosk"
        if pos == 6:
            message = data["map"] + " · " + data["landmark"]
    elif code == "T03":
        data.setdefault("prices", {"Ama": 2000, "Kojo": 2200})
        if pos == 3:
            message = f'Price spread · GH₵{(max(data["prices"].values())-min(data["prices"].values()))/100:.2f}/kg'
    elif code == "T04":
        if pos in (0, 4):
            data["grams"] = 750 if pos == 0 else 1000
        if pos == 3:
            data["old"] = data["grams"]
        if pos == 5:
            require(data["old"] != data["grams"])
        if pos in (0, 4, 6):
            message = f'{data["grams"]} g · GH₵{data["grams"]*20//1000}.00'
    elif code == "T05":
        if pos == 3:
            data["payment"] = "Pending"
        if pos == 4:
            data["payment"] = "Held"
        if pos == 5 and data.get("payment") == "Held":
            data.update(payment="Funded", credit=6000, debit=6000)
        if pos >= 5:
            require(data["credit"] == data["debit"] == 6000)
            message = "Mock MoMo · one GH₵60.00 payment · balance difference GH₵0.00"
    elif code == "T06":
        if pos >= 4:
            data.setdefault("reserved", 2000)
            message = f'Stock · {5000-data["reserved"]} g free · {data["reserved"]} g reserved'
    elif code == "T07":
        if pos >= 4:
            data.setdefault("receipt", 3800)
            message = f'RC-01 · 1 receipt · {4000-data["receipt"]} pesewas remaining'
    elif code == "T08":
        if pos == 5:
            require(post.get("choice") in ("Approve", "Decline"))
            data["swap"] = post["choice"]
        if pos >= 5:
            message = (
                "Round tomatoes included · GH₵40.00"
                if data["swap"] == "Approve"
                else "Replacement excluded · GH₵0.00 for this line"
            )
    elif code == "T09":
        if pos in (3, 4, 5, 6):
            data["inspection"] = ["pending", "rejected", "resubmitted", "accepted"][
                pos - 3
            ]
            message = f'Lot 12 · {data["inspection"]} · release {"allowed" if pos==6 else "blocked"}'
    elif code == "T10":
        if pos in (2, 3, 4):
            data["seal"] = ["S01", "broken", "S02"][pos - 2]
        if pos >= 5:
            require(data.get("seal") == "S02")
            data.setdefault("custody", "Transfer 1 · QA + driver · seal S02")
            message = data["custody"]
    elif code == "T11":
        if pos in (0, 1, 2, 4, 5):
            data["map"] = {
                0: "Makola",
                1: "Offline",
                2: "Reassigned",
                4: "Blue kiosk",
                5: "Delivered",
            }[pos]
    elif code == "T12":
        if pos == 1:
            data["case"] = "C01 · open"
        if pos >= 5:
            data["case"] = "C01 · escalated"
            message = data["case"] + " · 0 refunds"
    elif code == "T13":
        if pos == 0:
            data["amount"] = 6000
        if pos == 3:
            data["posted"] = data["amount"]
        if pos in (4, 5):
            data["variance"] = data["posted"] - (5900 if pos == 4 else 6000)
            data.setdefault("history", []).append(data["variance"])
            message = f'Statement difference · {data["variance"]} pesewas · ' + (
                "hold" if data["variance"] else "balanced"
            )
        if pos == 6:
            message = "Variance history (pesewas) · " + " → ".join(
                map(str, data["history"])
            )
    elif code == "T14":
        if pos in (1, 3):
            data["consent"] = pos == 1
        if pos in (4, 5):
            require(data.get("consent") is False)
            message = "WhatsApp · suppressed · 0 sent"
    elif code == "T15":
        if pos == 0:
            data["basket"] = "Tomatoes, onions, peppers"
        if pos == 2:
            data["notice"] = "WhatsApp · Return to Lumi to confirm your draft"
        if pos >= 5:
            data["cart"] = 1
            message = "Lumi · " + data["basket"] + " · 1 basket · unpaid"
    data["response"] = message
    run.simulation = data
    return ""
