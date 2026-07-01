"""Form emitters: Canonical IR -> ITR JSON, dispatched by form code."""
from __future__ import annotations

from ..core.ir import TaxFacts
from . import itr1, itr2, itr3, itr4

EMITTERS = {"ITR1": itr1.emit, "ITR2": itr2.emit, "ITR3": itr3.emit, "ITR4": itr4.emit}


def emit(form: str, facts: TaxFacts) -> dict:
    """Emit the ITR JSON for ``form`` (``"ITR1".."ITR4"``)."""
    try:
        fn = EMITTERS[form.upper()]
    except KeyError:
        raise ValueError(f"unsupported form: {form!r}")
    return fn(facts)
