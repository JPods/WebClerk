"""Carriers. Importing the package registers every one: a carrier not named here cannot be loaded
(until 2026-12-26 none was, and every carrier request failed; audit L2p-014)."""
from . import dhl, fedex, local, ups, usps  # noqa: F401
