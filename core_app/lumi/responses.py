from .contracts import Response

COPY = {
    "pending": "Waiting for the mock worker.",
    "guide": "Open your Market Day workspace to continue. This is a Lumi rehearsal.",
    "limits": "This rehearsal cannot access business information or perform actions.",
    "expired": "The rehearsal expired.",
    "denied": "Request unavailable.",
    "failed": "The rehearsal could not finish. Use the regular workspace.",
}


def present(row):
    execution = getattr(row, "execution", None)
    code = execution.result if execution else "pending"
    return Response(
        row.pk,
        row.conversation_id,
        row.message_id,
        execution.response_id if execution else None,
        code,
        COPY[code],
    )
