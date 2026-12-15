"""Invariant test for this repository's monthly close/open chain.

``hledger check`` passes on a ledger whose monthly chain is broken, because a
month that never received its ``closing balances`` transaction lets the
balances roll forward without violating any assertion. This test runs the
verifier that does notice, against the repository's own journals, so the defect
outlives the person who measured it.
"""

import pytest

from scripts.clopen import verify_family
from scripts.utils.files import get_ledger_folder
from scripts.utils.journals import find_monthly_journals, resolve_now_month

"""Public symbols exported by this module (none)."""
__all__ = ()

"""Why this test is skipped, in the terms the owner needs to lift it."""
SKIP_REASON = (
    "monthly boundary chain unrepaired: "
    "`uv run --locked -m scripts.clopen verify` still reports defects, the "
    "repair waits on the owner fixing the transactions those defects sit in, "
    "and `.agents/skills/migrate/SKILL.md` holds the procedure. "
    "A clean report does not prove every month is closed, because a month "
    "after both of a family's bounds expects neither block and is listed as "
    "pending instead of reported. "
    "Remove this skip only after that command reports no defects."
)


@pytest.mark.skip(reason=SKIP_REASON)
@pytest.mark.anyio
async def test_repository_boundary_chain_is_complete() -> None:
    """Assert that every monthly journal of this repository is boundary-clean.

    The current month is derived the way ``scripts.clopen`` derives it when
    ``--now`` is omitted, and the journals are the ones ``verify`` discovers, so
    this test cannot disagree with ``scripts.clopen verify``. Any defect
    fails the test with the same ``journal:month: kind: detail`` lines the
    command prints; the pending months the command reports are information and
    fail nothing.
    """
    journals = await find_monthly_journals(get_ledger_folder(), None)
    report = await verify_family(journals, resolve_now_month(None))
    defects = report.defects
    listing = "\n".join(
        f"{defect.journal}:{defect.month}: {defect.kind}: {defect.detail}"
        for defect in defects
    )
    assert not defects, f"{len(defects)} boundary defect(s):\n{listing}"
