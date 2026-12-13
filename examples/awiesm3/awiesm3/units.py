"""Units of AWI-ESM3 XIOS output variables, for files that carry no units attribute.

A fact about the model output, so it lives here once, not in every rule that reads the
variable. The input edge uses it only to fill a missing attribute, never over units a file
has; the rule's expected units are still checked against the result.
"""

XIOS = {
    "2t": "K",
    "t": "K",
    "tisr": "J m-2",
    "tsr": "J m-2",
}
