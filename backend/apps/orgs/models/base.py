from __future__ import annotations

from django.db import models
from django.utils import timezone
from django.contrib.postgres.indexes import GinIndex


from common.models import BaseModel
from common.link_mixins import StandardLinksMixin
from common.stats_mixin import StatsMixin
from common.relationship_stats_mixin import RelationshipStatsMixin

from .constants import *
from apps.orgs.choices import ORG_STATUS_CHOICES
from apps.accounts.services.gl_defaults import get_org_role_gl_defaults


# ---------------- Unified model -----------------
class OrgBase(StandardLinksMixin, RelationshipStatsMixin, StatsMixin, BaseModel):
	"""Unified organization entity with flexible aspect JSON envelopes.

	Key columns kept minimal for performance & indexing; JSON aspects capture
	heterogeneous data per org_type. Proxies provide ergonomic type scoping.
	"""

	# Fields snapshot into refs.links when this model appears in another
	# record's denormalized links.  Authoritative — denorm_registry falls
	# back to this when present.  All org-role keys (customer, vendor,
	# manufacturer, rep, employee) resolve here.
	DENORM_FIELDS = ["ida", "company", "email", "phone", "address_full", "attention", "status"]

	feature_flags = BaseModel.feature_flags | {"org", "stats", "relationship_stats"}

	# Per-aspect item count soft limits (govern snapshot size). Tune as needed.
	ASPECT_LIMITS: dict[str, int] = {
		"contacts": 15,
		"addresses": 10,
		"domains": 10,
		"phones": 10,
		"emails": 10,
		"relations": 50,  # relation lists are IDs mostly
		"financial": 1,    # treated as singleton object; limit means placeholder only
		"docs": 25,
		"connections": 1,  # small dict pointer
		"config": 1,         # misc small dict (not a list, limit semantic only docs)
		"metrics": 1,
		"gl_accounts": 1,
	}

	org_type = models.CharField(max_length=20, choices=OrgType.choices, db_index=True, blank=True, null=True,
		help_text="What this organization is to us: customer, vendor, rep, employee, manufacturer or other. Set by the system from the kind of record")
	# What everyone calls it. An individual customer's company is their own name, and
	# people are content with that — a neutral word for the rare case made the common one
	# worse, and labels are the field names users read (Bill, 2026-09-20).
	company = models.CharField(max_length=255, db_index=True,
		help_text="The name everyone uses. For an individual it is the person's own name. Required")
	# Primary contact — value, not FK. Independent lifecycle.
	# The org's contacts come from the contacts' own FK (orgs.services.contact_linking), served at GET.
	contact_id = models.BigIntegerField(null=True, blank=True, db_index=True,
		help_text="The primary contact, who must be one of this organization's contacts. Name, email, phone and address are copied from that contact")

	attention = models.CharField(max_length=255, blank=True, null=True,
		help_text="The person mail is addressed to. Copied from the primary contact when there is one: change it on the contact")  # optional attention line for mailing
	# Rep assignment (Bill, 2026-09-20). A value, not a ForeignKey: a rep org is a
	# reference, and deleting one must never cascade into the customers it served.
	rep_id = models.BigIntegerField(null=True, blank=True, db_index=True,
		help_text="The sales rep for this customer. New documents start with this rep, who earns the commission")
	attention_rep = models.CharField(max_length=255, blank=True, null=True,
		help_text="The person at the sales rep who looks after this customer")
	address_id = models.IntegerField(blank=True, null=True,
		help_text="The primary address record; the address shown is read from it. Follows the primary contact")  # optional FK to an Address record for the primary address
	email = models.EmailField(blank=True, null=True,
		help_text="Primary email address. Copied from the primary contact when there is one: change it on the contact")  # optional primary email (could be denormalized from emails aspect)
	email_id = models.IntegerField(blank=True, null=True,
		help_text="The primary email record. Follows the primary contact")  # optional FK to an Email record for the primary email
	phone_id = models.IntegerField(blank=True, null=True,
		help_text="The primary phone record; the phone shown is read from it. Follows the primary contact")  # optional FK to a Phone record for the primary phone
	domain_id = models.IntegerField(blank=True, null=True,
		help_text="The primary web domain record; the domain shown is read from it. Follows the primary contact")  # optional FK to a Domain record for the primary domain
	# address_full, phone, domain removed — read from FK pointer records (PJPV)
	price_level = models.CharField(max_length=30, blank=True, null=True,
		help_text="Which price this customer pays: retail, wholesale, distributor or sample. Blank means list price")  # e.g. retail, wholesale; optional for future use
	terms = models.CharField(max_length=30, blank=True, null=True,
		help_text="Payment terms code, such as N30, COD or 2pct10N30. Copied to new documents; blank means the company default")  # a Term ida (N30, 2pct10N30, COD); empty = company default
	# status — inherited from CoreModel

	def build_company_snapshot(self, contact=None) -> dict:
		"""Build the canonical company snapshot dict for transaction headers.

		Contact drives communication fields (attention, full_address, phone,
		email, domain).  OrgBase provides company identity (id, ida, name).
		One contact = all roles until explicitly split.

		Args:
			contact: a Contact instance to pull communication from.
			         Falls back to self.contact_id → Contact lookup.
			         Falls back to OrgBase's own FK pointers as last resort.
		"""
		# Resolve contact: explicit arg → org's primary contact → None
		if contact is None and self.contact_id:
			from apps.core.models import Contact as ContactModel
			contact = ContactModel.objects.filter(pk=self.contact_id).first()

		if contact:
			attention = contact.attention or ''
			full_address = contact.address_full or ''
			phone = contact.phone or ''
			email = contact.email or ''
			domain = contact.domain or ''
			contact_id = contact.pk
		else:
			# Last resort: read from OrgBase's own FK pointers
			attention = getattr(self, 'attention', '') or ''
			full_address = self.address_full or ''
			phone = self.phone or ''
			email = getattr(self, 'email', '') or ''
			domain = self.domain or ''
			contact_id = None

		return {
			'id': self.id,
			'ida': self.ida or '',
			'name': self.company or '',
			'contact_id': contact_id,
			'is_individual': getattr(self, 'is_individual', False),
			'attention': attention,
			'full_address': full_address,
			'phone': phone,
			'email': email,
			'domain': domain,
		}

	#: Values read through the org's pointers (to its contact's own records), served
	#: to a role that may view the pointer (field_projection.filter_response_data).
	#: Bill, 2026-10-16: a customer made from a contact showed blank phone/address.
	COMPUTED_FIELDS = ["phone", "address_full", "domain", "display_name"]
	COMPUTED_FROM = {"phone": "phone_id", "address_full": "address_id",
	                 "domain": "domain_id", "display_name": "company"}

	#: A computed value that is one column's own value. A list is filtered on that column when a
	#: person filters on the value (core/views/wcapi.py, _parse_filters): every party list ships
	#: display_name as its name column, and its filter answered 400 (browser pass 2026-12-26, defect 7).
	COMPUTED_COLUMN = {"display_name": "company"}

	@property
	def display_name(self):
		return self.company or ''

	@property
	def address_full(self):
		"""Read from primary address record via FK pointer."""
		if self.address_id:
			from apps.communications.models import Address
			addr = Address.objects.filter(pk=self.address_id).values_list('full', flat=True).first()
			return addr or ''
		return ''

	@property
	def phone(self):
		"""Read from primary phone record via FK pointer."""
		if self.phone_id:
			from apps.communications.models import Phone
			ph = Phone.objects.filter(pk=self.phone_id).values_list('number', flat=True).first()
			return ph or ''
		return ''

	@property
	def domain(self):
		"""Read from primary domain record via FK pointer."""
		if self.domain_id:
			from apps.communications.models import Domain
			dom = Domain.objects.filter(pk=self.domain_id).values_list('path', flat=True).first()
			return dom or ''
		return ''

	def __repr__(self) -> str:
		"""Dev-friendly repr showing key value pairs for data cleanup."""
		pairs = [
			f"id={self.pk}",
			f"company={self.company!r}",
			f"attention={self.attention!r}",
			f"email={self.email!r}",
		]
		return f"<OrgBase({', '.join(pairs)})>"

	# Aspect JSONB fields -------------------------------------------------
	# denormalized hybrid of table data into a flatter structure
	contacts = models.JSONField(default=default_contacts,
		help_text="List of people at this organization. WebClerk does not fill it in; the people shown come from the contact records linked to it")
	addresses = models.JSONField(default=default_addresses,
		help_text="Addresses for new documents: prime, bill to and ship to")
	domains = models.JSONField(default=default_domains,
		help_text="List of web domains of this organization. WebClerk does not fill it in; domain_id names the primary one")
	phones = models.JSONField(default=default_phones,
		help_text="Phone numbers for new documents: prime, bill to and ship to")
	emails = models.JSONField(default=default_emails,
		help_text="Email addresses for new documents: prime, bill to and ship to")
	docs = models.JSONField(default=default_docs,
		help_text="List of files kept with this organization. WebClerk does not fill it in")
	connections = models.JSONField(default=default_connections,
		help_text="Names the outside services this organization uses. Never a password. WebClerk does not fill it in")
	
	relations = models.JSONField(default=default_relations,
		help_text="Other organizations this one belongs to, owns or is connected with. WebClerk does not fill it in")
	financial = models.JSONField(default=default_financial,
		help_text="Balances, credit, aging, sales and standing choices. Most figures are set by the system; the credit limit and tax exemption are typed")
	config = models.JSONField(default=default_data,
		help_text="This organization's own settings, such as what its new documents start with")
	metrics = models.JSONField(default=default_metrics,
		help_text="Sales, payment and contact figures worked out from this organization's documents. Set by the system")
	gl_accounts = models.JSONField(default=default_gl_accounts,
		help_text="Ledger accounts for this organization. Each must be in the chart of accounts")

	# Tax — propagates to quotes, orders, invoices
	tax_jurisdiction = models.ForeignKey(
		'accounts.TaxJurisdiction', on_delete=models.SET_NULL,
		null=True, blank=True, db_column='tax_jurisdiction_id',
		related_name='orgs',
		help_text="The place whose sales tax rate new documents use. When blank, the ship-to ZIP code is used")
	tax_exempt_code = models.CharField(
		max_length=80, blank=True, default='',
		db_index=True,
		help_text="Blank means taxable. An exemption certificate number means no sales tax. DoTax means charge tax as usual")
	# Where the org came from, the same list as a contact's (Bill, 2026-11-07: every org, for
	# consistency); a document takes it from its party like terms (party_fill).
	source_name = models.CharField(max_length=80, blank=True, default='', db_index=True,
		help_text="How we came to know them, such as referral, website or trade show. Copied to new documents")

	class Meta:
		indexes = [
			GinIndex(fields=["contacts"], name="org_contacts_gin"),
			GinIndex(fields=["relations"], name="org_rel_gin"),
			GinIndex(fields=["financial"], name="org_financial_gin"),
			GinIndex(fields=["domains"], name="org_domains_gin"),
		]
		constraints = [
			models.CheckConstraint(condition=~models.Q(company=""), name="org_company_not_empty"),
		]
		verbose_name = "Organization"
		verbose_name_plural = "Organizations"

	# -------- Helpers ---------------------------------------------------
	def add_contact(self, contact_id: int | None, name: str, role: str | None = None, **extras):
		entry = {"id": contact_id, "name": name, "role": role}
		if extras:
			entry.update(extras)
		self.contacts.append(entry)
		# flag keywords for refresh (KeywordsMixin semantics)
		self.mark_keywords_dirty()
		self._prune_aspect("contacts")
		self._update_aspect_meta("contacts")

	def credit_utilization(self) -> float:
		credit = self.financial.get("credit", {}) if isinstance(self.financial, dict) else {}
		limit_ = credit.get("limit") or 0
		used = credit.get("used") or 0
		return float(used) / float(limit_) if limit_ else 0.0

	def primary_domain(self) -> str | None:
		if isinstance(self.domains, list) and self.domains:
			return self.domains[0].get("domain")
		return None

	# -------- Validation (Pydantic schemas) ------------------------------
	def validate_aspects(self, partial: bool = False, data: dict | None = None):
		"""Validate current (or provided) aspect JSON blobs against pydantic schemas.

		Returns (ok: bool, errors: list[str]). When partial=True uses OrgSnapshotPatch schema
		allowing sparse keys (e.g., for patch payload validation before applying).

		Parameters:
		- partial: validate a patch dict instead of full snapshot.
		- data: for partial, the patch payload; for full, overrides to merge into the built snapshot.

		Note: This method does not mutate or save the model; caller decides what to do
		with any validation failures. Intended for service layer or management commands.
		"""
		try:
			from apps.orgs.pydantic_schemas import (
				OrgSnapshot, OrgSnapshotPatch, build_org_snapshot
			)
		except Exception as imp_err:  # pragma: no cover - import failure path
			return False, [f"pydantic schemas unavailable: {imp_err}"]
		if partial:
			payload = data or {}
			model_cls = OrgSnapshotPatch
		else:
			# Build snapshot defensively: if core scalar fields themselves are invalid (e.g., org_type)
			# allow caller to override by passing data dict (e.g., during creation before save())
			try:
				base_payload = build_org_snapshot(self).dict()
			except Exception:
				base_payload = {
					"org_type": getattr(self, 'org_type', None),
					"company": getattr(self, 'company', ''),
					"status": getattr(self, 'status', None),
					"is_active": getattr(self, 'is_active', True),
					"contacts": [],
					"addresses": [],
					"domains": [],
					"phones": [],
					"emails": [],
					"relations": {},
					"financial": {},
					"docs": [],
					"connections": {},
					"config": {},
					"metrics": {},
					"gl_accounts": {},
				}
			if data:
				base_payload.update(data)
			payload = base_payload
			model_cls = OrgSnapshot
		try:
			model_cls(**payload)  # instantiate for validation side effects
			return True, []
		except Exception as e:  # capture ValidationError generically
			errs: list[str] = []
			if hasattr(e, 'errors'):
				for err in e.errors():  # type: ignore[attr-defined]
					loc = '.'.join(str(p) for p in err.get('loc', []))
					msg = err.get('msg') or 'invalid'
					errs.append(f"{loc}: {msg}")
			else:
				errs.append(str(e))
			return False, errs

	def _org_type_from_proxy(self):
		"""A Customer, Vendor, Rep, Employee or Manufacturer is that org_type."""
		if getattr(self._meta, 'proxy', False) and self.__class__.__name__ in (
				'Customer', 'Vendor', 'Rep', 'Employee', 'Manufacturer'):
			self.org_type = self.__class__.__name__.lower()

	def api_validate_payload(self, data: dict, is_update: bool):  # called by universal save view when enabled
		"""Universal API integration hook.

		Returns (ok, errors). Delegates to validate_aspects with partial flag for updates.
		Filters patch payload to aspect + core fields so unrelated metadata fields do not cause noise.
		"""
		# The model decides the type: a sent org_type that contradicts it is refused, not overwritten.
		sent = data.get('org_type')
		self._org_type_from_proxy()
		if sent and self.org_type and sent != self.org_type:
			return False, [f"org_type: '{sent}' is not a {self.org_type}; a {self.__class__.__name__} is saved as {self.org_type}"]
		aspect_keys = set(self.ASPECT_LIMITS.keys()) | {"org_type","company","status","is_active"}
		if is_update:
			patch_subset = {k: v for k, v in data.items() if k in aspect_keys and k != 'org_type'}
			return self.validate_aspects(partial=True, data=patch_subset)
		# full create (no id): validate the whole snapshot, its type set as save would
		return self.validate_aspects(partial=False)

	# Example: customize universal dict to expose org_type & company directly
	def to_universal_dict(self):  # type: ignore[override]
		base = super().to_universal_dict()
		base.update({
			"org_type": self.org_type,
			"company": self.company,
			"status": self.status,
			"is_active": self.is_active,
		})
		return base

	# Provide a text blob for keyword generation (KeywordsMixin scans char/text fields only)
	@property
	def keywords_source(self) -> str:  # optional: used indirectly by keyword refresh if added later
		contact_names = []
		if isinstance(self.contacts, list):
			for c in self.contacts[:10]:  # cap to avoid huge strings
				n = c.get('name')
				if n:
					contact_names.append(n)
		domain_list = []
		if isinstance(self.domains, list):
			for d in self.domains[:10]:
				dm = d.get('domain')
				if dm:
					domain_list.append(dm)
		return " ".join(filter(None, [self.company, self.status] + contact_names + domain_list))
	# -------- Aspect governance helpers ---------------------------------
	def _prune_aspect(self, aspect: str):
		"""Prune list-like aspect to its ASPECT_LIMITS count (in-place, keep earliest items).

		For non-list aspects (dict/singleton) no action. This is invoked on mutation paths
		(e.g. add_contact) and by refresh methods for uniform enforcement.
		"""
		limit = self.ASPECT_LIMITS.get(aspect)
		if not limit or limit < 1:
			return
		val = getattr(self, aspect, None)
		if isinstance(val, list) and len(val) > limit:
			# Keep first N (could later apply priority heuristics)
			del val[limit:]

	def _update_aspect_meta(self, aspect: str):
		"""Update metadata.versioning.aspects entry for given aspect with count & dt_refreshed."""
		if not hasattr(self, "metadata"):
			return
		aspects_meta = self.metadata.setdefault("versioning", {}).setdefault("aspects", {})  # type: ignore[attr-defined]
		val = getattr(self, aspect, None)
		count = 0
		if isinstance(val, list):
			count = len(val)
		elif isinstance(val, dict):
			count = len(val.keys())
		aspects_meta[aspect] = {
			"count": count,
			"dt_refreshed": int(timezone.now().timestamp() * 1000),
		}

	def refresh_aspects(self, prune: bool = True, aspects: list[str] | None = None):
		"""Refresh & optionally prune selected aspects; update metadata counts.

		Currently acts mainly as governance (prune + metadata). Future hook: repopulate
		from normalized child tables when they exist.
		"""
		target_aspects = aspects or [
			"contacts","addresses","domains","phones","emails","relations","financial","docs","connections","data","metrics","gl_accounts"
		]
		for a in target_aspects:
			if prune:
				self._prune_aspect(a)
			self._update_aspect_meta(a)

	def refresh_and_save(self, prune: bool = True, aspects: list[str] | None = None, expected_version: int | None = None):
		"""Public convenience to refresh governance metadata then save with optional optimistic lock."""
		self.refresh_aspects(prune=prune, aspects=aspects)
		self.save(expected_version=expected_version)
	
	def save(self, *args, **kwargs):
		"""Override save to ensure org_type is set correctly for proxy models."""
		self._org_type_from_proxy()

		# The org's own defaults for its documents (config.defaults; readme 106): the gate is the
		# model's save, so every path obeys it.
		if isinstance(self.config, dict) and 'defaults' in self.config:
			from django.core.exceptions import ValidationError
			from apps.core.services.defaults import checked_org_defaults
			try:
				self.config['defaults'] = checked_org_defaults(self.config['defaults'])
			except ValueError as e:
				raise ValidationError(str(e))

		if not isinstance(self.gl_accounts, dict):
			self.gl_accounts = {}
		role_defaults = get_org_role_gl_defaults(self.org_type)
		for key, value in role_defaults.items():
			if value and not self.gl_accounts.get(key):
				self.gl_accounts[key] = value
		from apps.accounts.services.chart import validate_gl_map
		validate_gl_map(self.gl_accounts, owner=f'{self.org_type or "org"} {self.ida or "(new)"} gl_accounts')

		super().save(*args, **kwargs)

