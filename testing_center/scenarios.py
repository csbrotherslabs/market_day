"""Versioned, synthetic scenario scripts. Never call marketplace providers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    seat: str
    instruction: str
    expected: str
    action: str

    @property
    def role(self):
        return self.seat.split("-")[0]


@dataclass(frozen=True)
class Script:
    title: str
    channel: str
    steps: tuple

    @property
    def seats(self):
        return tuple(dict.fromkeys(s.seat for s in self.steps))


def script(title, channel, lines):
    return Script(
        title,
        channel,
        tuple(Step(*line.split("|")) for line in lines.strip().splitlines()),
    )


SCRIPTS = {
    "T01": script(
        "Buyer registration",
        "WhatsApp & SMS",
        """
buyer|Open the invited buyer profile without email.|A test number is assigned. Email stays optional.|Open profile
buyer|Try a different number on the invitation.|The mismatch is rejected without consuming the invite.|Try mismatch
buyer|Request a WhatsApp verification code.|Only your mock inbox receives a code.|Request WhatsApp
buyer|Enter the six digits from your private inbox.|The number is verified once.|Verify WhatsApp
buyer|Replay the consumed code.|A duplicate registration is refused.|Replay
buyer|Simulate confirmed WhatsApp rejection on a new challenge.|SMS fallback is offered only after rejection.|Request SMS
buyer|Enter the SMS code and check the account count.|One buyer remains. No staff privileges are granted.|Verify SMS
""",
    ),
    "T02": script(
        "Choose your market",
        "Map",
        """
buyer|Decline location permission.|Manual market selection remains available.|Deny GPS
buyer|Choose Makola manually.|Makola is the selected market.|Select Makola
buyer|Try a latitude of 95 degrees.|Invalid coordinates are rejected.|Check latitude
buyer|Place the pin outside the service zone.|Checkout is blocked outside the zone.|Outside zone
buyer|Move the pin back to the illustrated market gate.|Delivery eligibility returns.|Inside zone
buyer|Add the landmark Blue kiosk.|The pin remains unchanged and the landmark is visible.|Add landmark
buyer|Reopen the address summary.|Makola and Blue kiosk are restored.|Review pin
""",
    ),
    "T03": script(
        "Compare offers",
        "Market",
        """
buyer|Search for fresh tomatoes.|Two approved offers appear for Makola.|Search
buyer|Inspect Ama’s stall.|Tomatoes cost GH₵20 per kg.|Inspect Ama
buyer|Inspect Kojo’s stall.|Tomatoes cost GH₵22 per kg.|Inspect Kojo
buyer|Compare prices using the same unit.|Ama costs GH₵2 less per kg.|Compare
buyer|Include a closed stall in the search.|The inactive offer is excluded.|Check visibility
buyer|Inspect an image awaiting review.|A placeholder replaces the unapproved photo.|Inspect image
buyer|Refresh both offers.|Prices remain unchanged at GH₵20 and GH₵22 per kg.|Refresh offers
""",
    ),
    "T04": script(
        "Shopping cart",
        "Cart",
        """
buyer|Add 0.75 kg of tomatoes at GH₵20/kg.|The line total is GH₵15.00.|Add tomatoes
buyer|Try to add a negative quantity.|The cart remains at 0.75 kg.|Reject negative
buyer|Try 0.001 kg against a 0.25 kg step.|The invalid increment is rejected.|Check increment
buyer|Save a copy of the cart revision.|The saved revision shows GH₵15.00.|Copy revision
buyer|Change the active cart to 1 kg.|The updated total is GH₵20.00.|Change weight
buyer|Submit the earlier revision.|A refresh is required before checkout.|Submit stale
buyer|Reload the updated cart.|One line remains at 1 kg and GH₵20.00.|Reload
""",
    ),
    "T05": script(
        "Multi-seller checkout",
        "Mobile Money",
        """
buyer|Combine GH₵40 and GH₵18 from two sellers.|Two seller groups total GH₵58.00 before fees.|Build quote
buyer|Let the second offer rise to GH₵20.|The old quote is rejected.|Change quote
buyer|Confirm the revised total.|GH₵60.00 is awaiting payment.|Confirm total
buyer|Submit the same checkout twice.|One payment request exists.|Request payment
buyer|Simulate an uncertain callback.|Fulfillment remains on hold.|Unknown payment
buyer|Confirm the exact synthetic amount.|One funded order is shown.|Confirm payment
buyer|Replay the callback.|The funded balance stays GH₵60.00.|Replay payment
""",
    ),
    "T06": script(
        "Reserve stock",
        "Seller",
        """
seller|Open the assigned stall order.|The stall sees a 2 kg request.|Open order
seller|Try to act for another stall.|The unrelated stall stays inaccessible.|Check scope
seller|Inspect current tomato stock.|The stall has 5 kg available.|View stock
seller|Simulate another stock revision.|An old acceptance must refresh.|Change stock
seller|Accept the current 2 kg request.|Exactly 2 kg is reserved.|Accept order
seller|Repeat the acceptance.|No second reservation is created.|Retry reserve
seller|Check remaining stock.|3 kg remains available.|Review balance
""",
    ),
    "T07": script(
        "Procurement receipt",
        "Procurement",
        """
errand|Review the assigned purchase.|The spend limit is GH₵40.|Review budget
errand|Attempt acceptance with expired authorization.|The purchase is blocked.|Check expiry
errand|Confirm renewed mock authorization.|The assigned worker can continue.|Confirm authority
errand|Try to spend GH₵41.|No excess spend is accepted.|Test limit
errand|Submit a synthetic GH₵38 receipt.|One receipt is recorded.|Submit receipt
errand|Submit the same receipt again.|The duplicate is ignored.|Retry receipt
qa|Independently compare receipt and limit.|GH₵38 is within budget by GH₵2.|Review receipt
""",
    ),
    "T08": script(
        "Shortage and substitution",
        "Stew basket",
        """
seller|Confirm the 2 kg Roma tomato order.|The basket is assigned for collection.|Confirm stall
errand|Report missing Roma tomatoes.|The affected line is placed on hold.|Report shortage
errand|Offer 2 kg of round tomatoes at GH₵40.|The buyer receives a same-price proposal.|Offer swap
errand|Attempt to replace before approval.|No substitution is made.|Try early swap
buyer|Compare the proposed item with the original.|Weight and price match. The variety differs.|Compare swap
buyer|Choose whether to accept the proposed swap. Test refusal first.|The buyer’s choice controls the line and no extra charge is added.|Decide swap
qa|Check the buyer decision against the package.|Only authorized lines may proceed.|Check decision
""",
    ),
    "T09": script(
        "Quality inspection",
        "Inspection",
        """
errand|Offer a collected basket to QA.|The inspection is pending.|Submit basket
errand|Attempt to inspect your own collection.|Self-review is denied.|Try self-review
qa|Open the assigned inspection.|The lot contains a damaged tomato.|Inspect lot
qa|Try evidence from an unrelated order.|The unrelated image is denied.|Check scope
qa|Reject the damaged lot.|The package cannot be released.|Reject lot
errand|Replace the damaged item and resubmit.|A new inspection is required.|Resubmit
qa|Inspect the corrected lot.|Only the corrected lot can proceed.|Accept lot
""",
    ),
    "T10": script(
        "Package custody",
        "Custody",
        """
qa|Pack a basket with one line missing.|The incomplete package cannot be released.|Omit item
qa|Restore the missing line.|All accepted units are accounted for.|Complete basket
qa|Seal and release the complete package.|The transfer awaits driver confirmation.|Seal package
driver|Report a broken seal.|Custody remains with QA.|Reject seal
qa|Reinspect and apply a new seal.|The replacement seal is recorded.|Reseal
driver|Match the replacement seal and acknowledge.|Both acknowledgements are present.|Receive basket
driver|Replay the same acknowledgement.|Exactly one transfer remains.|Retry handoff
""",
    ),
    "T11": script(
        "Delivery and tracking",
        "Map",
        """
driver-first|Start a simulated route while parked.|The assigned driver sees the route.|Start route
driver-first|Simulate a network interruption.|Tracking becomes stale.|Disconnect
driver-first|Simulate reassignment to the backup driver.|The old assignment ends.|Reassign
driver-first|Try to update the prior route.|The old driver is denied.|Retry tracking
driver-second|Reconnect at the delivery landmark.|Only the new assignment is active.|Reconnect
driver-second|Submit synthetic delivery evidence.|A private delivery record is created.|Deliver
driver-second|Repeat delivery confirmation.|One delivery is recorded.|Retry proof
""",
    ),
    "T12": script(
        "Wrong item and refund",
        "Support",
        """
buyer|Open the delivered basket.|The order belongs to the buyer.|Open receipt
buyer|Report onions instead of tomatoes.|A wrong-item case is created.|Report item
support|Read the assigned complaint.|Only the assigned conversation is shown.|Open case
support|Check an unrelated customer case.|The other conversation stays private.|Check scope
support|Attempt a direct refund.|Support cannot move money.|Try refund
support|Escalate to financial review.|An escalation appears without a payout.|Escalate
buyer|Review the case timeline.|The request remains pending independent review.|View timeline
""",
    ),
    "T13": script(
        "Settlement reconciliation",
        "Finance",
        """
finance-maker|Prepare a synthetic GH₵60 settlement.|The draft awaits independent approval.|Prepare
finance-maker|Attempt to authorize your own draft.|Self-approval is denied.|Try self-approval
finance-checker|Independently review the settlement.|The amount and payee match the draft.|Review
finance-checker|Approve the synthetic entry.|One mock posting is recorded.|Authorize
finance-reviewer|Compare a GH₵59 statement with the posting.|The GH₵1 discrepancy is held.|Compare amounts
finance-reviewer|Load the corrected GH₵60 statement.|The reconciliation difference is zero.|Correct statement
finance-reviewer|Verify original exception history.|The mismatch remains traceable. No money moved.|Review history
""",
    ),
    "T14": script(
        "Morning price consent",
        "WhatsApp",
        """
buyer|Preview morning prices without subscribing.|No briefing is queued.|Preview
buyer|Opt into the Makola briefing.|Consent is active.|Opt in
buyer|Queue the morning edition.|One mock delivery is pending.|Queue
buyer|Withdraw consent before dispatch.|The subscription is disabled.|Withdraw
buyer|Attempt to dispatch the queued message.|The withdrawn delivery is suppressed.|Dispatch
buyer|Retry the same message.|No message is delivered.|Retry dispatch
buyer|Review consent history.|Opt-in and withdrawal are both retained.|Review consent
""",
    ),
    "T15": script(
        "Lumi shopping assistant",
        "Lumi",
        """
buyer|Ask Lumi for a tomato stew basket.|Lumi drafts tomatoes, onions and peppers.|Draft basket
buyer|Review the proposed basket.|No order or payment exists.|Inspect draft
buyer|Continue through mock WhatsApp.|The draft waits for in-app confirmation.|Continue draft
buyer|Try confirmation from another session.|The unbound confirmation is denied.|Wrong session
buyer|Simulate expired confirmation.|The expired claim is rejected.|Expire claim
buyer|Approve a fresh claim in the original session.|One draft is added to the simulated cart.|Approve draft
buyer|Replay the confirmation.|There is still one basket and no purchase.|Replay claim
""",
    ),
}
