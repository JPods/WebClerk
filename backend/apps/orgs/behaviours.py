"""The orgs' code hooks (core/services/behaviours.py): one branch for every org model."""
from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.orgs.services.contact_linking import (
    CONTACT_ROLES, contact_values, contacts_of, rename_contacts)

ORG_MODELS = ('customer', 'vendor', 'employee', 'manufacturer', 'rep', 'other_org')


class OrgBehaviour(ModelBehaviour):
    #: Bill, 2026-10-16: staff whose customer search on a contact finds nothing make the org
    #: from that contact. `new` carries the contact's id and what they typed; the org is
    #: saved populated (an individual: the contact's attention is the company) and the
    #: contact is linked to it. Duplicates are the users' to clean up.
    SIGNALS = {'_from_contact': int, '_company': str}

    def before_save(self, ctx: HookContext) -> None:
        source = None
        if (ctx.obj.config or {}).get('is_new'):
            source = _source_contact(ctx)
            if source is not None:
                _populate_from_contact(ctx.obj, source, ctx.data.get('_company'))
                _take_source_name(ctx, source.source_name)
        if source is None:
            _follow_primary_contact(ctx)
        _the_rate_is_a_number(ctx)
        # A new org is saved before anyone names it, and an org must have a company
        # (org_company_not_empty): the naked record carries a name to be replaced.
        if (ctx.obj.config or {}).get('is_new') and not (ctx.obj.company or '').strip():
            ctx.obj.company = f'New {type(ctx.obj)._meta.verbose_name}'

    def after_save(self, ctx: HookContext) -> None:
        if ctx.is_update and 'company' in ctx.changed:    # at birth the contact's own save takes the name
            _rename_contacts(ctx)
            from apps.transactions.services.party_rename import documents_take_the_name
            n = documents_take_the_name(ctx.obj, ctx.was.get('company') or '')
            if n:
                ctx.messages.append(f'{n} unposted document{"" if n == 1 else "s"} renamed to {ctx.obj.company}. '
                                    f'Posted ones keep the name they were posted with.')
        source = getattr(ctx.obj, '_from_contact', None)
        if source is None:
            return
        role = ctx.model_key if ctx.model_key in CONTACT_ROLES else None
        if role and getattr(source, f'{role}_id') != ctx.obj.pk:
            setattr(source, f'{role}_id', ctx.obj.pk)
            source.save()                         # Contact.save takes the company name
        # Populated, not naked: nothing for Alice's sweep of untouched new records.
        config = dict(ctx.obj.config or {})
        if config.pop('is_new', None) is not None:
            type(ctx.obj).objects.filter(pk=ctx.obj.pk).update(config=config)
            ctx.obj.config = config
        ctx.messages.append(f'{ctx.model_key} made from contact #{source.pk}')


def _the_rate_is_a_number(ctx: HookContext) -> None:
    """A rep's commission rate, financial.rep.commissions.rate_pct, is stored as a number (browser pass m29, defect
    37). Its box on the rep's page is a text box and the save keeps a leaf of ``financial`` as it is sent, so a rate
    typed there was stored as text: "0" was then read as a rate, and Populate Commission wrote the rep on the lines
    with 0.00. Here, where every save of an org passes: a number sent as text is stored as that number, an empty box
    as 0, and anything else is refused. This one leaf only; no other value is touched."""
    financial = ctx.obj.financial
    if 'financial' not in ctx.changed or not isinstance(financial, dict):
        return
    rep = financial.get('rep')
    commissions = rep.get('commissions') if isinstance(rep, dict) else None
    if not isinstance(commissions, dict) or 'rate_pct' not in commissions:
        return
    typed = commissions['rate_pct']
    if isinstance(typed, (int, float)) and not isinstance(typed, bool):
        return
    from apps.transactions.services.pricing.commission_compute import as_rate
    rate = as_rate(typed)
    if rate is None:
        from apps.core.services.door import Refused
        raise Refused(400, 'rate_not_a_number',
                      f'Not saved: the commission rate (financial.rep.commissions.rate_pct) is a number of percent, '
                      f'such as 10 for 10%, or 0 for none. {typed!r} is not a number. Type the number alone, '
                      f'without a % sign.', {'field': 'financial.rep.commissions.rate_pct', 'value': typed})
    ctx.obj.financial = {**financial, 'rep': {**rep, 'commissions': {**commissions, 'rate_pct': rate}}}


def _follow_primary_contact(ctx: HookContext) -> None:
    """An org shows its primary contact's name and email (Bill, 2026-10-31): a de-normalized
    value is changed on the record it comes from, never typed here. Choosing another primary
    contact — one of this org's own — takes that contact's values."""
    from apps.core.services.door import Refused
    org = ctx.obj
    if 'contact_id' in ctx.changed and org.contact_id:
        if not contacts_of(org).filter(pk=org.contact_id).exists():
            raise Refused(400, 'not_this_orgs_contact',
                          f'Contact #{org.contact_id} is not one of this {ctx.model_key}\'s contacts: '
                          f'add it in the Contacts panel first.', {'contact_id': org.contact_id})
        for k, v in contact_values(org.contact_id).items():
            setattr(org, k, v)
        from apps.core.models import Contact
        _take_source_name(ctx, Contact.objects.filter(pk=org.contact_id)
                          .values_list('source_name', flat=True).first())
        return
    typed = sorted(k for k in ('attention', 'email') if k in ctx.changed)
    if typed and org.contact_id:
        raise Refused(400, 'copied_value',
                      f'{", ".join(typed)} {"is" if len(typed) == 1 else "are"} copied from contact '
                      f'#{org.contact_id}: change {"it" if len(typed) == 1 else "them"} on the contact, '
                      f'or choose another primary contact.', {'fields': typed, 'contact_id': org.contact_id})


def _take_source_name(ctx: HookContext, source_name) -> None:
    """An org made from, or given, a contact takes the contact's source_name when its own is
    blank (Bill, 2026-11-08: "it should transfer the source_name from the contact if one is
    assigned") — the blanks-only rule defaults follow: a source_name in the same payload wins."""
    if source_name and 'source_name' not in ctx.data and not (ctx.obj.source_name or '').strip():
        ctx.obj.source_name = source_name


def _rename_contacts(ctx: HookContext) -> None:
    """The org's name changed: its contacts follow (contact_linking.rename_contacts). Only a
    save that changed `company` pays for it."""
    result = rename_contacts(ctx.actor, ctx.obj)
    if result['renamed']:
        n = len(result['renamed'])
        ctx.messages.append(f'{n} contact{"" if n == 1 else "s"} renamed to {ctx.obj.company}')
    for held in result['held']:
        ctx.messages.append(f'contact #{held["id"]} is being edited by {held["held_by"]}: '
                            f'not renamed — save it again when they leave it')


def _source_contact(ctx: HookContext):
    """The contact named by _from_contact, if this actor can see it — else refused."""
    contact_id = ctx.data.get('_from_contact')
    if contact_id in (None, ''):
        return None
    from apps.core.services.door import Refused
    from apps.core.services.record_serialize import visible_queryset
    _cls, qs = visible_queryset('contact', actor=ctx.actor)
    contact = qs.filter(pk=contact_id).first()
    if contact is None:
        raise Refused(404, 'from_contact_not_found',
                      f'Contact #{contact_id} is not one you can make an org from.',
                      {'_from_contact': contact_id})
    role = ctx.model_key if ctx.model_key in CONTACT_ROLES else None
    if role and getattr(contact, f'{role}_id'):
        # The contact's own save refuses the same move (ContactBehaviour). For a portal login the
        # link decides whose records they see.
        raise Refused(409, 'delink_first',
                      f'This contact is linked to a {role}, and a new {role} does not take it off or '
                      f'move it. Use "Delink from {role}" on the contact first.',
                      {'field': role, 'id': getattr(contact, f'{role}_id')})
    return contact


def _populate_from_contact(org, contact, typed) -> None:
    """The org points at the contact's own communication records (they belong to the
    contact; one source, no copies) and takes the contact as its primary contact."""
    name = (contact.attention or contact.get_full_name() or '').strip()
    org.company = (typed or '').strip() or name or org.company
    org.attention = name or org.attention
    org.contact_id = contact.pk
    org.email = contact.email or org.email
    for pointer in ('email_id', 'phone_id', 'address_id', 'domain_id'):
        setattr(org, pointer, getattr(contact, pointer) or getattr(org, pointer))
    org._from_contact = contact


class ContactBehaviour(ModelBehaviour):
    """A contact's customer, vendor, manufacturer or rep, once set, is not cleared or changed by
    a save (Bill, 2026-12-10, Q111: "Yes"). contact~delink is the one way off, with its warning;
    a save still fills an empty one."""

    def before_save(self, ctx: HookContext) -> None:
        if 'email' in ctx.changed:
            # The card's answer, not the database's: the address is another contact's.
            from apps.communications.signals import refuse_address_in_use
            refuse_address_in_use(ctx.obj.email, ctx.obj.pk, ctx.actor)
            from apps.communications.services.login_address import by_our_own
            if ctx.is_update and ctx.obj.email and not by_our_own(ctx.actor) and ctx.actor.user_id != ctx.obj.pk:
                ctx.messages.append(f'{ctx.obj.email} is kept as this person\'s address. It opens no login until one '
                                    f'of the company\'s employees confirms it (Invite on this contact): ask one if '
                                    f'they should be able to sign in.')
        if not ctx.is_update:
            return
        from apps.core.services.door import Refused
        if 'email' in ctx.changed and not (ctx.obj.email or '').strip():
            from apps.communications.signals import refuse_the_last_way_in
            refuse_the_last_way_in(ctx.obj)
        self._old_links_die(ctx)
        self._other_addresses_are_shown(ctx)
        for role in CONTACT_ROLES:
            if role in ctx.changed and ctx.was.get(role):
                raise Refused(409, 'delink_first',
                              f'This contact is linked to a {role}, and a save does not take it '
                              f'off or move it. Use "Delink from {role}" on the contact first; '
                              f'then another {role} can be chosen.',
                              {'field': role, 'id': ctx.was.get(role)})


    @staticmethod
    def _old_links_die(ctx: HookContext) -> None:
        """A link handed out for a login as it was does not open the login as it becomes: when a
        contact invited and not yet signed up is given another role or ticked is_superuser or is_staff,
        every link made so far stops working (review of fix/w9, item 6). The token is made from
        the password hash, so a new unusable password is a new hash."""
        obj = ctx.obj
        raised = ('role' in ctx.changed or ('is_superuser' in ctx.changed and obj.is_superuser is True)
                  or ('is_staff' in ctx.changed and obj.is_staff is True))
        if raised and obj.password and not obj.has_usable_password():     # invited, not yet accepted
            obj.set_unusable_password()
            ctx.messages.append('If an invitation link was sent to this contact before this change, it '
                                'no longer works. Run Invite to sign in again.')

    @staticmethod
    def _other_addresses_are_shown(ctx: HookContext) -> None:
        """A contact raised to admin or superuser keeps the Email records it had. None of them becomes
        the login by itself (Q812), but an admin may choose one. Whoever promotes is shown them (review of
        changes A to D, finding 2): an address added while the contact was an ordinary
        employee was not judged as an admin's."""
        from apps.core.views.save_view import login_authority
        obj = ctx.obj
        was = type(obj)(role=ctx.was.get('role') or '', is_superuser=bool(ctx.was.get('is_superuser')))
        if not login_authority(obj) or login_authority(was) == login_authority(obj):
            return
        from apps.communications.models import Email
        others = list(Email.objects.filter(contact_id=obj.pk).exclude(pk=obj.email_id)
                      .order_by('pk').values_list('email', flat=True))
        if others:
            ctx.messages.append(
                f"This contact is now {'a superuser' if login_authority(obj) == 'superuser' else 'an admin'} "
                f"and has {len(others)} other email address(es): {', '.join(others)}. None of them "
                f"signs this contact in unless it is chosen as the login address. Delete any that is not theirs.")

    def before_delete(self, ctx: HookContext) -> None:
        """The last superuser is deleted by nobody, and a superuser's contact by a superuser only
        (review of fix/w9, changes 3 and 5). Every delete of a contact comes through the delete
        door and so through here: the REST delete, the admin, and a merge's losers."""
        from apps.core.services.access import own_role
        from apps.core.services.door import Refused
        from apps.core.views.save_view import last_superuser_denial
        why = last_superuser_denial(ctx.obj)
        if why:
            raise Refused(409, 'last_superuser', why)
        from apps.core.services.agent_logins import change_denial
        why = change_denial(ctx.actor.user, ctx.obj) if ctx.actor.is_guarded else ''
        if why:
            raise Refused(403, 'agent_login', why)
        if ctx.actor.is_guarded and ctx.obj.is_superuser and own_role(ctx.actor.user) != 'superuser':
            raise Refused(403, 'superuser_only',
                          "Only a superuser deletes a superuser's contact. Ask one, or have one "
                          "untick is_superuser on it first.")


def register_orgs() -> None:
    for key in ORG_MODELS:
        register(key, OrgBehaviour())
    register('contact', ContactBehaviour())
