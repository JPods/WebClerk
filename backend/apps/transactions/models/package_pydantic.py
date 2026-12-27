"""Pydantic schemas for Package: its JSON columns, and its envelopes."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import ShipToSnapshot


class _Tight(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class PackageItem(_Tight):
    """One order line's goods in the package. ``weight`` is theirs together."""
    line_id: int = Field(gt=0, description='The order line')
    item_id: Optional[int] = None
    ida: str = ''
    description: str = ''
    quantity: float = Field(gt=0)
    weight: float = Field(0.0, ge=0)
    lot: str = ''
    serials: list[str] = Field(default_factory=list, description='The serial numbers, as printed on the units')
    is_dunnage: bool = Field(False, description='Packing material, not a product')
    hazmat: str = ''


class PackageContents(_Tight):
    items: list[PackageItem] = Field(default_factory=list)


class PackageMeasure(_Tight):
    """Weights and sizes. ``weighed`` and ``weight_confirmed`` are the bench's check: weigh to count, and
    to catch the wrong item."""
    weight: float = Field(0.0, ge=0, description='With its carton: as weighed, else goods_weight and tare; 0 when neither is known')
    goods_weight: float = Field(0.0, ge=0, description='The goods alone, from their unit weights; 0 when one is not known')
    tare: float = Field(0.0, ge=0, description='The empty carton and its filling, as the packer weighed them')
    unit: Literal['lb'] = 'lb'
    weighed: bool = Field(False, description='A person or a scale gave the weight')
    weight_confirmed: bool = Field(False, description='It did not fit its goods, and a person said it is right')
    confirmed_by: str = Field('', description='Who said so')
    dt_confirmed: int = Field(0, ge=0, description='When, epoch ms UTC')
    length: float = Field(0.0, ge=0)
    width: float = Field(0.0, ge=0)
    height: float = Field(0.0, ge=0)
    dim_unit: Literal['in'] = 'in'
    declared_value: float = Field(0.0, ge=0)


class PackageLabel(_Tight):
    """The shipping label's life. ``request_key`` is made by the server before the carrier is called and
    sent with the call, so a retry cannot buy twice. ``document_id`` is the label file. No key or token of
    the carrier's is ever kept here."""
    state: Literal['none', 'requested', 'bought', 'voided', 'failed'] = 'none'
    request_key: str = ''
    dt_requested: Optional[int] = None
    dt_bought: Optional[int] = None
    dt_voided: Optional[int] = None
    carrier_shipment_id: str = ''
    document_id: int = Field(0, ge=0)
    format: str = ''


class PackageClaim(_Tight):
    number: str = ''
    dt_filed: Optional[int] = None
    amount: float = Field(0.0, ge=0)
    state: str = ''


class PackageInsurance(_Tight):
    """The premium is a cost: costs.insurance."""
    insured: bool = False
    insured_value: float = Field(0.0, ge=0, description='What the goods are insured for; starts from measure.declared_value')
    provider: str = Field('', description='The carrier, or a third party')
    policy: str = ''
    claim: PackageClaim = Field(default_factory=PackageClaim)


class PackageCosts(_Tight):
    """What we are charged. Every leaf is freight (access.figure_kind): held from everyone outside, read by a rep."""
    freight: float = Field(0.0, ge=0)
    fuel_surcharge: float = Field(0.0, ge=0)
    insurance: float = Field(0.0, ge=0, description='The premium')
    handling: float = Field(0.0, ge=0)
    actual: float = Field(0.0, ge=0, description='What the carrier charged in all')


class PackageEvent(_Tight):
    """One tracking event, as the carrier reports it."""
    dt: int = Field(ge=0, description='Epoch ms UTC')
    status: str = ''
    location: str = ''
    message: str = ''


class PackageShipTo(ShipToSnapshot):
    pass


#: Each JSON column that is one object, and its schema. ``events`` is a list of PackageEvent.
GROUPS = {'contents': PackageContents, 'measure': PackageMeasure, 'ship_to': PackageShipTo, 'label': PackageLabel,
          'insurance': PackageInsurance, 'costs': PackageCosts}


class PackageConfig(ConfigBase):
    pass


class PackageMetadata(MetadataBase):
    pass


class PackagePrefs(RecordPrefsBase):
    pass


class PackageRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
