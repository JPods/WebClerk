"""Names use "_"; values use "-" (Bill, 2026-12-19, Q399: "convert old values").

Every stored enumerated value that joined words with "_" is respelled with "-". The words are
listed below, each under the model and field that holds it, because the same word is often also
a name that must survive: finance_charge is a line type and a key of totals, credit_memo a cash
category and a model name, other_income an account type and a posting role. Nothing is replaced
that is not listed for the place it sits in. on_hold (0054) becomes on-hold.

Rewrites: the columns, the JSON fields, each wc:model Setting's lists, guards, layout options
and help, the dashboard cards, company profile and flight simulations, and the saved filters of
Reports. The functions below also converted the shipped bundles, so a bundle and a converted
database agree. No reverse: no code reads the old spellings.

The conversion and webserving apps are left alone: each keeps its own database.
"""
import datetime

from django.db import migrations, models, router
from django.db.models import CharField


def _w(text):
    """The old-to-new map of the words in text."""
    return {w: w.replace('_', '-') for w in text.split()}


# -- The words, by the place that holds them -----------------------------------------------------

#: The status column of every model, and every list, guard and filter on a status.
STATUS = _w('on_hold in_progress needs_review partially_paid partially_received partially_refunded '
            'in_service in_repair pending_sale signoff_request has_exceptions default_company')
#: The purpose of every model but Setting, whose purpose is a key the code looks a setting up by.
ANY_PURPOSE = _w('user_defined')

LINE_TYPE = _w('finance_charge')
METHODS = _w('write_off credit_card credit_transfer small_balance fx_gain fx_loss')
REASONS = _w('cycle_count count_correction bom_build bom_consume write_off transfer_in transfer_out '
             'invoice_save')
RATE_SOURCE = _w('costs_not_taxed item_exempt header_rate line_override line_amount')
SHIP_VIA = _w('will_call')
#: A campaign's name is the value a record stores in source_name, so the two change together.
CAMPAIGNS = _w('trade_show social_media cold_call mac_contacts email_campaign')
#: The category of a kanban week; its project's name and slug are names and stay.
KANBAN = _w(' '.join(f'kanban_{datetime.date(2025, 1, 1) + datetime.timedelta(weeks=n)}' for n in range(104)))
KIND = {**METHODS, **_w('cash_application')}
ACTION_PURPOSE = _w('episode_outcome security_check serial_service system_admin warranty_claim '
                    'connection_expired documents_waiting_review flagged_delete reports_reps '
                    'bundle_defects')
AUDIT_PURPOSE = _w('ai_calculation_audit ai_quantity_audit')
REPORT_CATEGORY = _w('admin_tool customer_facing vendor_facing touch_template sales_analysis')
ISSUE = _w('feature_request ui_ux')
DOCUMENT_PURPOSE = _w('support_qa team_memory wc3_go_live hook_review serial_trends demo_seed')
CLAUDE_PURPOSE = _w('alice_escalation conversion_column_map')

HEADERS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'requisition', 'workorder')
LINES = tuple(f'{h}_line' for h in HEADERS)

#: model key -> (app, model)
MODELS = {
    'action': ('core', 'Action'), 'log': ('core', 'Log'), 'pending': ('core', 'Pending'),
    'report': ('core', 'Report'),
    'alice_observation': ('ai_assistant', 'AliceObservation'),
    'alice_preset': ('ai_assistant', 'AlicePreset'), 'ai_message': ('ai_assistant', 'AIMessage'),
    'audit': ('accounts', 'Audit'), 'erosion': ('accounts', 'Erosion'),
    'gl_account': ('accounts', 'GlAccount'),
    'connection': ('sync', 'Connection'), 'sync_bundle': ('sync', 'Bundle'),
    'contact': ('core', 'Contact'), 'document': ('docs', 'Document'),
    'linkage': ('docs', 'LinkageEntry'), 'campaign': ('support', 'Campaign'),
    'item_xref': ('products', 'ItemXRef'),
    'email': ('communications', 'Email'), 'touch': ('communications', 'Touch'),
    'item': ('products', 'Item'), 'catalog_line': ('products', 'CatalogLine'),
    'serial': ('products', 'Serial'), 'inventory_movement': ('products', 'InventoryMovement'),
    'project': ('transactions', 'Project'), 'cash': ('transactions', 'Cash'),
    'quote': ('transactions', 'Quote'), 'order': ('transactions', 'Order'),
    'invoice': ('transactions', 'Invoice'), 'purchase': ('transactions', 'Purchase'),
    'receipt': ('transactions', 'Receipt'), 'requisition': ('transactions', 'Requisition'),
    'workorder': ('transactions', 'WorkOrder'),
    'quote_line': ('transactions', 'QuoteLine'), 'order_line': ('transactions', 'OrderLine'),
    'invoice_line': ('transactions', 'InvoiceLine'), 'purchase_line': ('transactions', 'PurchaseLine'),
    'receipt_line': ('transactions', 'ReceiptLine'),
    'requisition_line': ('transactions', 'RequisitionLine'),
    'workorder_line': ('transactions', 'WorkOrderLine'),
}

#: model key -> column -> words (status and user_defined are every model's, above).
COLUMNS = {
    'action': {'purpose': ACTION_PURPOSE, 'action_type': _w('follow_up'),
               'kanban_column': _w('in_progress')},
    'log': {'purpose': _w('refs_mismatch report_use document_download document_share')},
    'pending': {'purpose': _w(
        'inventory_line_add inventory_qty_change inventory_line_delete inventory_opening '
        'inventory_allocation inventory_deficit cash_application cash_application_receipt '
        'ledger_sync sync_bundle_out log_write links_refresh')},
    'report': {'category': REPORT_CATEGORY, 'purpose': _w('report_executable search_stored')},
    'alice_observation': {
        'category': _w('pii_correction bill_question field_change_request response_grade'),
        'source': _w('power_user console_capture')},
    'alice_preset': {'source': _w('power_user')},
    'ai_message': {'kind': _w('help_lookup')},
    'audit': {'purpose': AUDIT_PURPOSE},
    'erosion': {'category': _w('fx_loss late_payment return_credit bad_debt price_override')},
    'gl_account': {
        'type': _w('contra_asset contra_equity contra_revenue cost_of_sales other_income other_expense'),
        'category': _w('other_current_assets fixed_assets current_liabilities long_term_liabilities '
                       'cost_of_sales operating_expenses')},
    'connection': {
        'purpose': _w('catalog_source catalog_library image_library'),
        'type': _w('wchq_installation tax_service safety_alert google_calendar address_verification '
                   'domain_verification email_verification phone_verification')},
    'sync_bundle': {'purpose': _w('hook_review bundle_import')},
    'contact': {'purpose': _w('wchq_registration')},
    'document': {'purpose': DOCUMENT_PURPOSE},
    'linkage': {'purpose': _w('transaction_flow')},
    'email': {'opt_out': _w('opted_out spam_complaint')},
    'touch': {'purpose': _w('agent_prompt_alice'), 'outcome': _w('no_answer')},
    'item': {'kind': _w('non_inventory'), 'velocity_category': _w('dead_capital volume_driver')},
    'catalog_line': {'adjustment_type': _w('percent_off fixed_price amount_off price_level')},
    'inventory_movement': {'reason': REASONS},
    'project': {'category': {**_w('agent_ops agent_sprint episode_outcomes'), **KANBAN}},
    'cash': {'type': _w('cash_in cash_out'), 'method': METHODS,
             'category': _w('credit_memo write_off')},
    'invoice': {'invoice_type': _w('credit_note')},
    'receipt': {'source_type': _w('purchase_receipt inventory_adjustment small_sting')},
    **{line: {'line_type': LINE_TYPE} for line in LINES},
}
COLUMNS['invoice_line'] = {'line_type': LINE_TYPE, 'purpose': _w('cash_discount')}
COLUMNS['receipt_line'] = {'line_type': LINE_TYPE, 'adjustment_reason': REASONS}
for _head in HEADERS:
    COLUMNS.setdefault(_head, {})['ship_via'] = SHIP_VIA

#: Listed for a model (selectlists, behaviors) but held in JSON or in no row yet.
LISTED = {
    'contact': {'transaction_role': _w('warranty_holder')},
    'inventory_reservation': {'reason': _w('sales_order work_order')},
    **{h: {'shipping.carrier': SHIP_VIA, 'shipping.service': _w('next_day'),
           'shipping.status': _w('in_transit')} for h in HEADERS},
}

#: model key -> path inside a JSON column -> words. "[]" is each entry of a list, "*" each key.
JSON = {
    'action': {
        'config.serial.outcome': _w('to_customer to_stock'),
        'config.alice.details.kind': _w('over_receipt'),
        'metadata.type': _w('small_sting'), 'metadata.source': _w('question_for_bill'),
        'metadata.source.type': _w('user_complaint web_inquiry'),
        'metadata.review.state': _w('not_required'),
        'metadata.category': ISSUE, 'metadata.issue_type': ISSUE,
        'refs.tags[]': ISSUE,
        'refs.alice.source': {**ACTION_PURPOSE, **_w('bundle_import')}},
    'audit': {'refs.tags[]': AUDIT_PURPOSE, 'recommendations.source': _w('ai_audit')},
    'cash': {'metadata.type': METHODS,
             'metadata.processing_fees[].type': _w('dual_pricing_surcharge'),
             # a posting named for its adjustment; one named for its GL role keeps the role's name
             'metadata.gl_accounts.postings[].purpose':
                 {**METHODS, **_w('dual_pricing_surcharge fx_rounding_absorption')}},
    'connection': {'config.conflict_resolution': _w('wc3_wins newest_wins')},
    'contact': {'metadata.health.lifecycle': _w('at_risk')},
    'document': {'config.source': _w('readme_mining'), 'config.purpose': DOCUMENT_PURPOSE, 'metadata.purpose': DOCUMENT_PURPOSE,
                 'config.decision': _w('auto_cleared'), 'config.status': _w('auto_cleared'),
                 'config.quarantine.actions_taken[]': _w(
                     'sanitized_svg re_encoded_image checked_pdf virus_scanned checksum_updated')},
    'order': {'refs.links.bundle[].status': _w('pending_approval')},
    'pending': {'changes.kind': KIND, 'changes.reason': REASONS, 'config.reason': REASONS,
                'config.event.reason': REASONS,
                'changes.layer.create.source_doc_type': _w('opening_balance')},
    'orgbase': {'config.defaults.fields.ship_via': SHIP_VIA},
    'project': {'logistics.resources[]': _w('project_manager'),
                'refs.links.contact[].authority': _w('read_only read_write add_to_comment')},
    'purchase': {'capital_asset.depreciation_method':
                 _w('straight_line declining_balance units_of_production')},
    'report': {'config.hooks.athena.state': _w('under_review')},
    'serial': {'config.actions[].status_before': STATUS, 'config.actions[].status_after': STATUS,
               'warranty.started_by': _w('shelf_life')},
    'sync_bundle': {'config.purpose': CLAUDE_PURPOSE},
    'workorder_line': {'refs.bom.role': _w('subassembly_used'), 'comments.process[].mgs': REASONS},
}
for _key in HEADERS + LINES + ('cash',):            # a model without one of these columns passes it by
    JSON.setdefault(_key, {}).update({
        'metadata.gl_accounts.event': _w('invoice_created cash_received cash_disbursed'),
        'comments.process[].source': _w('data_fix'),
        'events[].kind': KIND, 'events[].method': KIND, 'events[].reason': REASONS,
        'totals.rate_source': RATE_SOURCE, 'metadata.tax_decisions.lines[].source': RATE_SOURCE,
        'metadata.tax_decisions.lines[].rate_source': RATE_SOURCE})
#: Inside the refs of any model.
REFS = {'refs.links.email[].opt_out': _w('opted_out spam_complaint'),
        'refs.contacts[].role': _w('warranty_holder')}
#: In any organization's financial envelope.
FINANCIAL = {'financial.customer.complaints[].type': _w('bad_check')}

#: The config of a Setting that is not a model's definition.
CARD_METRICS = {'*.metrics[].exclude.method__in[]': METHODS,
                '*.distribution.labels[]': STATUS}
PROFILE = {'select_lists.status.options[]': STATUS,
           'service[].rate_method': _w('percent_of_goods'),
           'alice_coaching.wchq_level': _w('receive_only send_only'),
           'commission.pay_on': _w('invoice_journalized'),
           'sync.conflict_resolution': _w('wc3_wins newest_wins')}
SIMULATION = {'steps[].expected_invoice.status': STATUS}
FEEDBACK = {'prefs.parade_feedback.choice': _w('needs_work dont_understand needs_fix wont_fix'),
            'prefs.parades.*.decision': _w('dont_need')}
#: Help and instructions that name a value in a sentence: Setting name or model key -> words.
TEXT = {'action': _w('in_progress'), 'project': _w('on_hold'), 'ai_message': _w('help_lookup'),
        'Cash Lifecycle': _w('cash_application partially_paid')}


# -- The walkers: they return a new node and change nothing they are not told to ------------------

def _word(value, words):
    """One value, or a comma-joined filter of values."""
    if not isinstance(value, str):
        return value
    if ',' in value:
        return ','.join(words.get(p.strip(), p) for p in value.split(','))
    return words.get(value, value)


def _option(option, words):
    """A list option: {value, label} or the bare value. A label that only repeats the value follows it."""
    if not isinstance(option, dict):
        return _word(option, words)
    out = dict(option)
    if out.get('value') in words:
        if out.get('label') == out['value']:
            out['label'] = words[out['value']]
        out['value'] = words[out['value']]
    return out


def _value(option):
    value = option.get('value') if isinstance(option, dict) else option
    return value if isinstance(value, (str, int, float)) else None


def _convert(value, words):
    """A value, an option, or a list of either."""
    if isinstance(value, list):
        held = {_value(entry) for entry in value}
        out = [(entry, _convert(entry, words)) for entry in value]
        return [new for entry, new in out              # both spellings listed: one stays
                if new == entry or _value(new) not in held]
    return _option(value, words) if isinstance(value, dict) else _word(value, words)


def at(node, path, words):
    """node with the value at path respelled."""
    head, _, rest = path.partition('.')
    if head.endswith('[]'):
        name = head[:-2]
        if not isinstance(node, dict) or not isinstance(node.get(name), list):
            return node
        if not rest:
            return {**node, name: _convert(node[name], words)}
        return {**node, name: [at(entry, rest, words) for entry in node[name]]}
    if not isinstance(node, dict):
        return node
    if head == '*':
        return {k: at(v, rest, words) for k, v in node.items()}
    if head not in node:
        return node
    if not rest:
        return {**node, head: _word(node[head], words)}
    return {**node, head: at(node[head], rest, words)}


def at_all(node, paths):
    for path, words in paths.items():
        node = at(node, path, words)
    return node


def words_for(model_key, field):
    """The words a field of a model holds; {} when it holds none. A filter's lookup is dropped
    and its JSON path read: config__purpose, status__in."""
    path = (field or '').replace('__', '.')
    for lookup in ('.in', '.exact', '.iexact'):
        path = path.removesuffix(lookup)
    words = dict(COLUMNS.get(model_key, {}).get(path, {}))
    words.update(LISTED.get(model_key, {}).get(path, {}))
    words.update(JSON.get(model_key, {}).get(path, {}))
    if path == 'status':
        words.update(STATUS)
    if path == 'source_name' and model_key != 'item_xref':      # there it is the supplier's text
        words.update(CAMPAIGNS)
    if path == 'purpose' and model_key != 'setting':
        words.update(ANY_PURPOSE)
    return words


def definition(node, model_key):
    """The lists, guards and layout options in a Setting's config, read by the model it is for."""
    if isinstance(node, list):
        return [definition(entry, model_key) for entry in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key == 'selectlists' and isinstance(value, dict):
            out[key] = {f: _convert(options, words_for(model_key, f)) for f, options in value.items()}
        elif key == 'behaviors' and isinstance(value, dict):
            out[key] = {f: ({**b, 'options': _convert(b['options'], words_for(model_key, f))}
                            if isinstance(b, dict) and isinstance(b.get('options'), list) else b)
                        for f, b in value.items()}
        elif key == 'defaults' and isinstance(value, dict):
            fields = value.get('fields')
            out[key] = {f: _word(v, words_for(model_key, f)) for f, v in value.items()}
            if isinstance(fields, dict):
                out[key]['fields'] = {f: _word(v, words_for(model_key, f)) for f, v in fields.items()}
        elif key == 'locked_statuses':
            out[key] = _convert(value, STATUS)
        elif key == 'status_transitions' and isinstance(value, dict):
            out[key] = {STATUS.get(s, s): _convert(to, STATUS) for s, to in value.items()}
        elif key == 'options' and isinstance(node.get('field'), str) and isinstance(value, list):
            out[key] = _convert(value, words_for(model_key, node['field']))
        else:
            out[key] = definition(value, model_key)
    return out


def text(node, words):
    """Sentences that name a value."""
    if isinstance(node, dict):
        return {k: text(v, words) for k, v in node.items()}
    if isinstance(node, list):
        return [text(v, words) for v in node]
    if isinstance(node, str):
        for old, new in words.items():
            node = node.replace(old, new)
    return node


def setting_config(config, *, purpose, name, parent_model):
    if not isinstance(config, dict):
        return config
    config = definition(config, parent_model or '')
    if purpose == 'wc:model':
        if parent_model in TEXT and 'help' in config:
            config = {**config, 'help': text(config['help'], TEXT[parent_model])}
        return config
    config = at_all(config, PROFILE)
    if isinstance(config.get('cards'), dict):
        config = {**config, 'cards': at_all(config['cards'], CARD_METRICS)}
    if isinstance(config.get('steps'), list):
        config = at_all(config, SIMULATION)
        if name in TEXT:
            config = {**config, 'steps': [
                {k: (text(v, TEXT[name]) if k in ('instruction', 'explanation') else v)
                 for k, v in step.items()} if isinstance(step, dict) else step
                for step in config['steps']]}
    return config


def report_config(config, target_model):
    """A Report's fields and saved filters, read by the model it reports on."""
    if not isinstance(config, dict):
        return config
    out = at_all({'config': config}, {'config.hooks.athena.state': JSON['report']['config.hooks.athena.state']})['config']
    if isinstance(out.get('fields'), dict):
        out = {**out, 'fields': {
            f: ({**spec, 'options': _convert(spec['options'], words_for(target_model, f))}
                if isinstance(spec, dict) and isinstance(spec.get('options'), list) else spec)
            for f, spec in out['fields'].items()}}
    for part in ('filter', 'request_filters'):
        if isinstance(out.get(part), dict):
            filters = {}
            for f, spec in out[part].items():
                if isinstance(spec, dict) and 'value' in spec:
                    words = words_for(target_model, spec.get('field') or f)
                    filters[f] = {**spec, 'value': _convert(spec['value'], words)}
                else:
                    filters[f] = spec if isinstance(spec, dict) else _convert(spec, words_for(target_model, f))
            out = {**out, part: filters}
    return out


_PUNCTUATION = '.,!?;:"()[]{}'


def _tokens(value):
    """The search words a text gives, as the keyword builder splits them (record_keywords)."""
    return {w for w in (part.strip(_PUNCTUATION) for part in value.replace(',', ' ').lower().split()) if w}


def _changed(before, after):
    """(old, new) for each string the conversion respelled."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [pair for k in before if k in after for pair in _changed(before[k], after[k])]
    if isinstance(before, list) and isinstance(after, list):
        words = [(b, b.replace('_', '-')) for b in before if isinstance(b, str) and b not in after]
        return ([(old, new) for old, new in words if new in after]
                + [pair for b, a in zip(before, after) if not isinstance(b, str) for pair in _changed(b, a)])
    return [(before, after)] if isinstance(before, str) and isinstance(after, str) and before != after else []


def rebuild_keywords(before, after):
    """refs.keywords is built from the record, so it is built again from the record as it now
    reads: a word a respelled value gave is replaced by the word the new spelling gives, unless
    another of the record's own texts still gives the old one. (The service builds from live
    models, which a migration may not import; the words from other records do not change here.)"""
    refs = after.get('refs')
    words = refs.get('keywords') if isinstance(refs, dict) else None
    if not isinstance(words, list):
        return after
    still = set().union(*(_tokens(v) for v in after.values() if isinstance(v, str)), set())
    now = list(words)
    for old, new in _changed(before, after):
        for token in _tokens(old) - _tokens(new):
            if token in now:
                built = token.replace('_', '-')
                if token not in still:
                    now.remove(token)
                if built not in now:
                    now.append(built)
    if now == words:
        return after
    return {**after, 'refs': {**refs, 'keywords': sorted(now, key=str)}}


def record(model_key, values):
    """One record's fields, {field: value}, converted: columns, JSON and the keywords built from
    them. The shipped bundles' records were converted by this too."""
    out = {f: (_word(v, words_for(model_key, f)) if isinstance(v, str) else v)
           for f, v in values.items()}
    out = at_all(out, {**JSON.get(model_key, {}), **REFS, **FINANCIAL, **FEEDBACK})
    if model_key == 'report':
        out['config'] = report_config(out.get('config'), out.get('target_model') or '')
        if 'config' not in values:
            del out['config']
    return rebuild_keywords(values, out)


# -- The database --------------------------------------------------------------------------------

def _records(apps, db):
    for app, name in MODELS.values():
        apps.get_model(app, name)                  # a model renamed since fails here, not silently
    keys = {pair: key for key, pair in MODELS.items()}
    for model in apps.get_models():
        meta = model._meta
        # conversion and webserving keep databases of their own, which this migration does not reach
        if meta.proxy or not meta.managed or not router.allow_migrate_model(db, model):
            continue
        key = keys.get((meta.app_label, meta.object_name), meta.model_name)
        fields = {f.name: f for f in meta.local_concrete_fields}
        text_fields = [n for n, f in fields.items() if isinstance(f, (CharField, models.TextField))]
        roots = {p.split('.')[0].removesuffix('[]')
                 for p in {**JSON.get(key, {}), **REFS, **FINANCIAL, **FEEDBACK}}
        held = [n for n, f in fields.items() if isinstance(f, models.JSONField)
                and (n in roots or (key == 'report' and n == 'config'))]
        coded = [n for n in text_fields if words_for(key, n)]
        if not held and not coded:
            continue
        for row in model.objects.using(db).values('pk', *text_fields, *held).iterator():
            pk = row.pop('pk')
            now = record(key, row)
            changed = {n: now[n] for n in row if now[n] != row[n]}
            if changed:
                model.objects.using(db).filter(pk=pk).update(**changed)


def _campaigns(apps, db):
    Campaign = apps.get_model('support', 'Campaign')
    for old, new in CAMPAIGNS.items():
        campaign = Campaign.objects.using(db).filter(name=old)
        if Campaign.objects.using(db).filter(name=new).exists():
            campaign.update(status='closed')       # the name is unique: the records go to the one that has it
        else:
            campaign.update(name=new)


def _settings(apps, db):
    Setting = apps.get_model('core', 'Setting')
    for row in Setting.objects.using(db).values('pk', 'config', 'purpose', 'name', 'parent_model').iterator():
        config = setting_config(row['config'], purpose=row['purpose'], name=row['name'],
                                parent_model=row['parent_model'])
        if config != row['config']:
            Setting.objects.using(db).filter(pk=row['pk']).update(config=config)


def forward(apps, schema_editor):
    db = schema_editor.connection.alias
    _records(apps, db)
    _campaigns(apps, db)
    _settings(apps, db)


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0091_action_project_lookup'),
        ('accounts', '0022_gl_journal_dt_document'),
        ('ai_assistant', '0014_doc_chunk'),
        ('communications', '0013_attention_from_contact'),
        ('docs', '0011_share_link'),
        ('orgs', '0014_org_defaults_in_config'),
        ('products', '0030_serial_site_geo_access_leaves'),
        ('support', '0001_campaign'),
        ('sync', '0011_connection_role_support'),
        ('transactions', '0067_time_tracking_values'),
    ]
    operations = [
        migrations.AlterField('action', 'action_type', models.CharField(
            blank=True, choices=[
                ('', ''), ('call', 'Call'), ('email', 'Email'), ('visit', 'Visit'),
                ('meeting', 'Meeting'), ('demo', 'Demo'), ('marketing', 'Marketing'),
                ('referral', 'Referral'), ('social', 'Social Media'), ('event', 'Event'),
                ('follow-up', 'Follow-up'), ('inquiry', 'Inquiry'), ('other', 'Other')],
            db_index=True, default='', help_text='Type of selling action: call, email, visit, demo, etc.',
            max_length=50)),
        migrations.RemoveConstraint('pending', 'uniq_pending_links_refresh_open'),
        migrations.RunPython(forward, migrations.RunPython.noop),
        migrations.AddConstraint('pending', models.UniqueConstraint(
            fields=['model_name', 'record_id'],
            condition=models.Q(('dt_processed', 0), ('purpose', 'links-refresh')),
            name='uniq_pending_links_refresh_open')),
    ]
