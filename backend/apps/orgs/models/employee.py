from .base import OrgBase
from .constants import OrgType
from ._typed import _TypeFilteredManager, OrgTypeFinancialMixin


class Employee(OrgTypeFinancialMixin, OrgBase):
    FINANCIAL_ORG_TYPE = OrgType.EMPLOYEE

    class Meta:
        proxy = True
        verbose_name = "Employee"
        verbose_name_plural = "Employees"

    objects = _TypeFilteredManager(OrgType.EMPLOYEE)

    #: An employee's role is its contact's: the contact logs in, so the role is stored there
    #: once and read here for the list and form (Bill, 2026-11-28).
    COMPUTED_FIELDS = OrgBase.COMPUTED_FIELDS + ["role"]
    COMPUTED_FROM = {**OrgBase.COMPUTED_FROM, "role": "refs.links"}

    @property
    def role(self):
        links = (self.refs or {}).get('links') if isinstance(self.refs, dict) else None
        ids = [row.get('id') for row in (links or {}).get('contact') or [] if isinstance(row, dict)]
        if not ids:
            return ''
        from apps.core.models import Contact
        roles = dict(Contact.objects.filter(pk__in=ids).values_list('pk', 'role'))
        return next((roles[i] for i in ids if roles.get(i)), '')
