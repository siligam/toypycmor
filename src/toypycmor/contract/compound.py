"""CMIP7 compound names: ``realm.root.branding.frequency.region``.

Example: ``atmos.tas.tavg-h2m-hxy-u.mon.glb``. The branding has four labels (temporal,
vertical, horizontal, area), and the branded variable name is ``root_branding``
(``tas_tavg-h2m-hxy-u``), which is how the CMOR tables key their entries.

Case is kept as written: realms are camel case (``seaIce``, ``ocnBgchem``) and some regions are
upper case (``30S-90S``), so lowercasing everything would break real names.
"""

from dataclasses import dataclass


class CompoundNameError(ValueError):
    """A string that isn't a well-formed CMIP7 compound name."""


@dataclass(frozen=True)
class CompoundName:
    realm: str
    root: str
    branding: str
    frequency: str
    region: str

    @classmethod
    def parse(cls, text: str) -> CompoundName:
        parts = text.strip().split(".")
        if len(parts) != 5 or not all(parts):
            raise CompoundNameError(
                f"{text!r} is not a CMIP7 compound name: expected "
                "realm.root.branding.frequency.region, e.g. atmos.tas.tavg-h2m-hxy-u.mon.glb"
            )
        realm, root, branding, frequency, region = parts
        labels = branding.split("-")
        if len(labels) != 4 or not all(labels):
            raise CompoundNameError(
                f"{text!r}: branding {branding!r} should have four labels "
                "(temporal-vertical-horizontal-area), e.g. tavg-h2m-hxy-u"
            )
        return cls(realm, root, branding, frequency, region)

    @property
    def branded_name(self) -> str:
        return f"{self.root}_{self.branding}"

    @property
    def temporal_label(self) -> str:
        """``tavg``, ``tpt``, ``tmax``, ... (first branding label)."""
        return self.branding.split("-")[0]

    def __str__(self) -> str:
        return f"{self.realm}.{self.root}.{self.branding}.{self.frequency}.{self.region}"
