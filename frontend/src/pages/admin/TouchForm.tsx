/* LastChecked: 2026-08-17 | WhereUsed: TouchBar (dialog), ActionFloatingWindow (inline) | WhoCreated: Bill+Claude */
import React, { useState, useEffect, useCallback } from 'react';
import { getRecord } from '@/api/wcapi';
import { LookupWidget } from '@/components/widgets/LookupWidget';
import { ContactPanel } from '@/apps/common/components/panels/ContactPanel';
import type { RefContact } from '@/apps/common/components/panels/ContactPanel';

// ---------------------------------------------------------------------------
// TouchForm — unified touch entry form, two rendering modes
//   dialog: modal overlay with full fields
//   inline: compact embedded form
// ---------------------------------------------------------------------------

type Channel = 'call' | 'email' | 'visit' | 'text' | 'meeting';

const CHANNELS: [Channel, string][] = [
  ['call', '☎ Call'], ['email', '✉ Email'], ['visit', '📋 Visit'],
  ['text', '💬 Text'], ['meeting', '🤝 Meeting'],
];

const OUTCOMES: [string, string][] = [
  ['', '—'], ['connected', 'Connected'], ['voicemail', 'Voicemail'],
  ['no-answer', 'No Answer'], ['bounced', 'Bounced'], ['rescheduled', 'Rescheduled'],
];

// ---------------------------------------------------------------------------
// TouchContact — one party of a touch, chosen by name with the standard lookup (Bill, Q903, 2026-12-30).
// The lookup is LookupWidget, as on every form: type a name, the matches are the contacts this login may
// read (/wcapi/contact/), click one. Around it: the label opens the contact (Shift-click reads it again),
// and the phone and email of the one chosen. The touch stores the choice as contact_id (or logged_by);
// the server writes the contact's element in refs.links.contact and its attention.
// ---------------------------------------------------------------------------

const copyBadge = (text: string, label: string) => (
  <button className="touch-copy-badge" title={`Copy ${label}`}
    onClick={(e) => { e.preventDefault(); e.stopPropagation(); navigator.clipboard.writeText(text); }}>
    {text} <span className="touch-copy-icon">⧉</span>
  </button>
);

export interface TouchParty { id: number; name: string; phone: string; email: string }

interface TouchContactProps {
  /** The touch's field this party is: contact_id (who it was with) or logged_by (who of ours). */
  field: 'contact_id' | 'logged_by';
  /** Which side of the touch this is, said on hover: the label itself is the field's name. */
  side: string;
  party: TouchParty;
  onChange: (party: TouchParty) => void;
  /** The compact form: the lookup alone, on the line that already shows the phone and email. */
  compact?: boolean;
}

const partyOf = (c: any, id: number, was: string): TouchParty => ({
  id, name: c?.attention || c?.display_name || c?.name || was, phone: c?.phone || '', email: c?.email || '',
});

const TouchContact: React.FC<TouchContactProps> = ({ field, side, party, onChange, compact }) => {
  const read = useCallback(async (id: number) => {
    const res: any = await getRecord('contact', id);
    return partyOf(res?.record || res, id, party.id === id ? party.name : '');
  }, [party.id, party.name]);

  // The lookup answers with the id alone; the name, phone and email shown beside it are read with it.
  // While a name is being typed the lookup holds nothing (null): the touch keeps the contact it has until one is picked.
  const pick = async (id: unknown) => {
    const chosen = Number(id);
    if (!chosen) return;
    try { onChange(await read(chosen)); } catch { onChange({ id: chosen, name: '', phone: '', email: '' }); }
  };

  const handleLabelClick = async (e: React.MouseEvent) => {
    if (!party.id) return;
    if (e.shiftKey) {
      try { onChange(await read(party.id)); } catch { /* the one shown stays */ }
    } else {
      window.open(`/contact/${party.id}`, `contact-${party.id}`, 'width=900,height=700');
    }
  };

  const lookup = (
    <LookupWidget name={field} model="contact" displayField="attention" className="touch-contact-search"
      value={party.id || null} onChange={pick} />
  );
  if (compact) return <span className="touch-contact touch-contact--compact" data-wc={`touch-${field}`}>{lookup}</span>;
  return (
    <div className="touch-contact" data-wc={`touch-${field}`}>
      <div className="db-label--default touch-contact-heading">
        <button className="touch-contact-label" onClick={handleLabelClick}
          title={party.id > 0 ? `${side}. Click: open contact · Shift-click: refresh` : side}>
          {field}
        </button>
      </div>
      <div className="touch-contact-row">
        {lookup}
        {copyBadge(party.phone || 'missing', party.phone ? 'phone' : 'no phone')}
        {copyBadge(party.email || 'missing', party.email ? 'email' : 'no email')}
      </div>
    </div>
  );
};

export interface TouchFormContext {
  /** Parent model name (action, contact, customer, etc.) */
  model: string;
  /** Parent record ID */
  recordId: number;
  /** Resolved contact ID (0 if none) */
  contactId: number;
  /** Contact display name */
  contactName: string;
  /** Contact phone */
  contactPhone: string;
  /** Contact email */
  contactEmail: string;
  /** Org ID (customer/vendor/manufacturer record ID) */
  orgId: number;
  /** Org model name */
  orgModel: string;
  /** Pre-fill subject from parent record */
  defaultSubject: string;
  /** Linkage group ID — ties touch to transaction graph */
  linkageId?: number;
  /** Default channel */
  defaultChannel?: Channel;
  /** Default direction */
  defaultDirection?: 'out' | 'in';
  /** URI action prefs — controls what fires on Save */
  phoneAction?: 'tel' | 'facetime' | 'facetime-audio' | 'log_only';
  emailAction?: 'mailto' | 'log_only';
  textAction?: 'sms' | 'log_only';
}

interface TouchFormProps {
  mode: 'dialog' | 'inline';
  ctx: TouchFormContext;
  fontSize?: number;
  onClose: () => void;
  onSaved?: () => void;
}

interface TouchTemplate {
  id: number;
  name: string;
  topic: string;
  channel: string;
  subject?: string;
  body: string;
}

export const TouchForm: React.FC<TouchFormProps> = ({ mode, ctx, fontSize = 12, onClose, onSaved }) => {
  const [channel, setChannel] = useState<Channel>(ctx.defaultChannel || 'call');
  const [direction, setDirection] = useState<'out' | 'in'>(ctx.defaultDirection || 'out');
  const [subject, setSubject] = useState(ctx.defaultSubject);
  const [summary, setSummary] = useState('');
  const [duration, setDuration] = useState('');
  const [emailId, setEmailId] = useState('');
  const [outcome, setOutcome] = useState('');
  const [impact, setImpact] = useState(0);
  const [plan, setPlan] = useState(0);
  const [purpose, setPurpose] = useState('');
  const [purposeOptions, setPurposeOptions] = useState<{value: string; label: string}[]>([]);
  const [templates, setTemplates] = useState<TouchTemplate[]>([]);
  const [selectedTopic, setSelectedTopic] = useState('');

  // Fetch purpose selectlist from wc-model-touch Setting
  useEffect(() => {
    (async () => {
      try {
        const { getRecords } = await import('@/api/wcapi');
        const res = await getRecords('setting', { ida: 'wc-model-touch', limit: 1 }) as any;
        const rec = res?.results?.[0];
        const opts = rec?.config?.selectlists?.purpose || [];
        setPurposeOptions(opts);
      } catch { /* no purpose options */ }
    })();
  }, []);

  // Fetch touch templates
  useEffect(() => {
    (async () => {
      try {
        const { getRecords } = await import('@/api/wcapi');
        const res = await getRecords('report', {
          category: 'touch-template',
          is_active: true,
          limit: 100,
        }) as any;
        const records = res?.results || [];
        setTemplates(records.map((r: any) => ({
          id: r.id,
          name: r.name,
          topic: r.config?.topic || 'general',
          channel: r.config?.channel || 'email',
          subject: r.config?.subject,
          body: r.config?.body || '',
        })));
      } catch { /* no templates */ }
    })();
  }, []);

  // From/To contacts — auto-filled, user-changeable
  const loggedByUser = (window as any).__WC_USER_ID || 0;
  const loggedByName = (window as any).__WC_USER_NAME || 'Me';
  const [fromContact, setFromContact] = useState({ id: loggedByUser, name: loggedByName, phone: '', email: '' });
  const [toContact, setToContact] = useState({ id: ctx.contactId, name: ctx.contactName, phone: ctx.contactPhone, email: ctx.contactEmail });

  // Resolve {{tokens}} in template text
  const resolveTokens = useCallback((text: string) => {
    const companyName = (window as any).__WC_COMPANY_NAME || '';
    return text
      .replace(/\{\{contact_name\}\}/g, toContact.name || ctx.contactName || '')
      .replace(/\{\{company_name\}\}/g, toContact.name || ctx.contactName || '')
      .replace(/\{\{user_name\}\}/g, fromContact.name || loggedByName)
      .replace(/\{\{our_company\}\}/g, companyName)
      .replace(/\{\{subject\}\}/g, ctx.defaultSubject || subject)
      .replace(/\{\{record_ida\}\}/g, `${ctx.model}-${ctx.recordId}`)
      .replace(/\{\{follow_up_date\}\}/g, plan > 0
        ? new Date(Date.now() + plan * 86400000).toLocaleDateString()
        : '');
  }, [ctx, subject, plan, toContact.name, fromContact.name, loggedByName]);

  const [selectedTemplate, setSelectedTemplate] = useState<TouchTemplate | null>(null);

  const applyTemplate = useCallback((tpl: TouchTemplate) => {
    // Only fill subject if user hasn't typed more than 3 characters
    if (subject.trim().length <= 3) {
      setSubject(tpl.subject ? resolveTokens(tpl.subject) : tpl.name);
    }
    setSelectedTemplate(tpl);
    if (tpl.channel === 'email' || tpl.channel === 'text') {
      setChannel(tpl.channel as Channel);
    }
  }, [resolveTokens, subject]);

  // Filter templates by channel and topic
  const channelTemplates = templates.filter(t => t.channel === channel);
  const topics = [...new Set(channelTemplates.map(t => t.topic))].sort();
  const visibleTemplates = selectedTopic
    ? channelTemplates.filter(t => t.topic === selectedTopic)
    : channelTemplates;
  const [saving, setSaving] = useState(false);
  const [linkedContacts, setLinkedContacts] = useState<RefContact[]>([]);

  const [touchId, setTouchId] = useState<number | null>(null);
  const [sent, setSent] = useState(false);

  // Build touch data from current form state
  const buildTouchData = () => {
    const fromId = direction === 'out' ? fromContact.id : toContact.id;
    const toId = direction === 'out' ? toContact.id : fromContact.id;
    const externalContactId = toContact.id || ctx.contactId;
    const parents: Record<string, number | null> = {
      from: fromId || null, to: toId || null, contact: externalContactId || null,
      customer: ctx.orgModel === 'customer' ? ctx.orgId : null,
      vendor: ctx.orgModel === 'vendor' ? ctx.orgId : null,
      manufacturer: ctx.orgModel === 'manufacturer' ? ctx.orgId : null,
      rep: ctx.orgModel === 'rep' ? ctx.orgId : null,
      action: ctx.model === 'action' ? ctx.recordId : null,
    };
    const contactLinks = linkedContacts.map(c => ({
      id: c.contact_id, purpose: c.purpose || 'primary',
      attention: c.attention, email: c.email, phone: c.phone,
    }));
    return {
      ...(touchId ? { id: touchId } : {}),
      contact_id: externalContactId || null, channel, direction, subject, summary,
      duration: duration ? parseInt(duration, 10) : null,
      email_message_id: emailId || null, outcome: outcome || null,
      impact: impact || 0, plan: plan || 0, purpose: purpose || null,
      action_id: ctx.model === 'action' ? ctx.recordId : null,
      org_id: ctx.orgId || null, org_model: ctx.orgModel || null,
      linkage_id: ctx.linkageId || null,
      logged_by: fromContact.id || loggedByUser,
      config: { template_id: selectedTemplate?.id || null, template_name: selectedTemplate?.name || null },
      refs: { parents, links: { contact: contactLinks } },
    };
  };

  // Save — record the touch, stay open
  const handleSave = async () => {
    setSaving(true);
    try {
      const { saveRecord, createRecord } = await import('@/api/wcapi');
      const values = buildTouchData();
      const res: any = touchId ? await saveRecord('touch', values) : await createRecord('touch', values);
      const id = res?.id;
      if (id) setTouchId(id);
      onSaved?.();
    } catch (err) {
      console.error('Failed to save touch:', err);
    } finally {
      setSaving(false);
    }
  };

  // URI links in the contact line handle send — no programmatic URI firing needed

  // Update — save changes after send (email_message_id, summary notes, outcome)
  const handleUpdate = async () => {
    if (!touchId) return;
    setSaving(true);
    try {
      const { saveRecord } = await import('@/api/wcapi');
      await saveRecord('touch', {
        id: touchId,
        summary,
        email_message_id: emailId || null,
        outcome: outcome || null,
        impact: impact || 0,
      });
      onSaved?.();
      onClose();
    } catch (err) {
      console.error('Failed to update touch:', err);
    } finally {
      setSaving(false);
    }
  };

  // -- Inline mode --
  if (mode === 'inline') {
    return (
      <div className="touch-form-inline">
        <div className="touch-form-row">
          <span className="touch-form-channel-label">
            {CHANNELS.find(([c]) => c === channel)?.[1] || '☎ Call'}
          </span>
          <select value={channel} onChange={(e) => setChannel(e.target.value as Channel)}
            className="touch-form-select">
            {CHANNELS.map(([c, label]) => <option key={c} value={c}>{label}</option>)}
          </select>
          <select value={direction} onChange={(e) => setDirection(e.target.value as 'out' | 'in')}
            className="touch-form-select">
            <option value="out">→ Out</option>
            <option value="in">← In</option>
          </select>
          <select value={outcome} onChange={(e) => setOutcome(e.target.value)}
            className="touch-form-select">
            {OUTCOMES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
          {purposeOptions.length > 0 && (
            <select value={purpose} onChange={(e) => setPurpose(e.target.value)}
              className="touch-form-select">
              {purposeOptions.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          )}
        </div>
        <div className="touch-form-contact-line">
          <span className="touch-contact-side">{direction === 'out' ? 'To:' : 'From:'}</span>
          <TouchContact compact field="contact_id" side={direction === 'out' ? 'To' : 'From'} party={toContact} onChange={setToContact} />
          {toContact.phone && <a href={`tel:${toContact.phone}`} className="touch-copy-badge" title="Dial">📞 {toContact.phone}</a>}
          {toContact.phone && (() => {
            const body = selectedTemplate ? resolveTokens(selectedTemplate.body) : subject;
            const qs = body ? `?body=${encodeURIComponent(body)}` : '';
            return <a href={`sms:${toContact.phone}${qs}`} className="touch-copy-badge" title="Text">💬</a>;
          })()}
          {toContact.email && (() => {
            const p = new URLSearchParams();
            if (subject) p.set('subject', subject);
            const body = selectedTemplate ? resolveTokens(selectedTemplate.body) : '';
            if (body) p.set('body', body);
            const qs = p.toString();
            return <a href={`mailto:${toContact.email}${qs ? '?' + qs : ''}`} target="_blank" className="touch-copy-badge" title="Email">✉ {toContact.email}</a>;
          })()}
        </div>
        {/* Template selector */}
        {(channel === 'email' || channel === 'text') && channelTemplates.length > 0 && (
          <div className="touch-form-row">
            {topics.length > 1 && (
              <select value={selectedTopic} onChange={e => setSelectedTopic(e.target.value)}
                className="touch-form-select">
                <option value="">all</option>
                {topics.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
            )}
            <select value="" onChange={e => {
              const tpl = templates.find(t => t.id === Number(e.target.value));
              if (tpl) applyTemplate(tpl);
            }} className="touch-form-select" style={{ flex: 1 }}>
              <option value="">— template —</option>
              {visibleTemplates.map(t => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
          </div>
        )}
        <input type="text" value={subject} onChange={(e) => setSubject(e.target.value)}
          placeholder="subject" className="touch-form-input" />
        <textarea value={summary} onChange={(e) => setSummary(e.target.value)}
          placeholder="summary / notes" rows={2}
          className="touch-form-input touch-form-textarea" />
        {/* Send link — real <a> tags, not buttons, so browser handles protocol natively */}
        {!sent && (() => {
          // The opened record's phone and email stand in only for the contact it was opened with, never for another one chosen here.
          const opened = toContact.id === ctx.contactId;
          const phone = toContact.phone || (opened ? ctx.contactPhone : '') || '';
          const email = toContact.email || (opened ? ctx.contactEmail : '') || '';
          if (channel === 'call' && phone) {
            return <a href={`tel:${phone}`}
              className="touch-form-btn touch-form-btn--save" style={{ width: '100%', textAlign: 'center', textDecoration: 'none', display: 'block' }}
              onClick={() => { setSent(true); handleSave(); }}>📞 Dial {phone}</a>;
          }
          if (channel === 'text' && phone) {
            const body = subject ? `?body=${encodeURIComponent(subject)}` : '';
            return <a href={`sms:${phone}${body}`}
              className="touch-form-btn touch-form-btn--save" style={{ width: '100%', textAlign: 'center', textDecoration: 'none', display: 'block' }}>💬 Text {phone}</a>;
          }
          if (channel === 'email' && email) {
            const p = new URLSearchParams();
            if (subject) p.set('subject', subject);
            const tplBody = selectedTemplate ? resolveTokens(selectedTemplate.body) : '';
            if (tplBody) p.set('body', tplBody);
            else if (summary) p.set('body', summary);
            const qs = p.toString();
            return <a href={`mailto:${email}${qs ? '?' + qs : ''}`} target="_blank"
              className="touch-form-btn touch-form-btn--save" style={{ width: '100%', textAlign: 'center', textDecoration: 'none', display: 'block' }}>✉ Send to {email}</a>;
          }
          return null;
        })()}
        <div className="touch-form-row">
          <div className="touch-form-impact">
            {[1,2,3,4,5].map(n => (
              <button key={n} className={`touch-impact-dot${impact === n ? ' touch-impact-dot--active' : ''}`}
                onClick={() => setImpact(impact === n ? 0 : n)} title={`Impact ${n}`}>{n}</button>
            ))}
          </div>
          <span style={{ flex: 1 }} />
          <button onClick={onClose} className="touch-form-btn">{sent ? 'Close' : 'Cancel'}</button>
          {sent ? (
            <button onClick={handleUpdate} disabled={saving}
              className="touch-form-btn touch-form-btn--save">
              {saving ? 'Saving...' : 'Save & Close'}
            </button>
          ) : (
            <button onClick={handleSave} disabled={saving || !subject.trim()}
              className="touch-form-btn touch-form-btn--save">
              {saving ? 'Saving...' : 'Log Only'}
            </button>
          )}
        </div>
      </div>
    );
  }

  // -- Dialog mode --
  return (
    <div data-wc="touch-dialog-backdrop" className="db-md-overlay"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div data-wc="touch-dialog" className="db-md-dialog"
        style={{ width: 520, maxHeight: '80vh' }}>
        {/* Header — actions at top, most-likely first */}
        <div className="db-md-header" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="db-md-title" style={{ fontSize: fontSize + 1 }}>
            {sent ? '✓ Sent' : 'Log Touch'}
          </span>
          <span style={{ flex: 1 }} />
          {sent ? (
            <>
              <button className="db-btn db-btn--small db-btn--save" onClick={handleUpdate} disabled={saving}>
                {saving ? 'Saving...' : 'Save & Close'}
              </button>
              <button className="db-btn db-btn--small" onClick={onClose}>Close</button>
            </>
          ) : (
            <>
              <button className="db-btn db-btn--small" onClick={handleSave} disabled={saving || !subject.trim()}>
                {saving ? 'Saving...' : 'Log Only'}
              </button>
              <button className="db-btn db-btn--small" onClick={onClose}>Cancel</button>
            </>
          )}
          <button className="db-md-close" onClick={onClose}>&times;</button>
        </div>

        {/* Channel selector */}
        <div className="db-border-bottom" style={{ padding: '12px 16px', display: 'flex', gap: 6 }}>
          {CHANNELS.map(([ch, label]) => (
            <button key={ch}
              className={channel === ch ? 'touch-channel-btn touch-channel-btn--active' : 'touch-channel-btn'}
              onClick={() => setChannel(ch)} style={{ fontSize }}>
              {label}
            </button>
          ))}
        </div>

        {/* Template selector — topic then template */}
        {(channel === 'email' || channel === 'text') && channelTemplates.length > 0 && (
          <div className="db-border-bottom" style={{ padding: '8px 16px', display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <label className="db-label--default" style={{ fontSize: fontSize - 1 }}>Template</label>
            {topics.length > 1 && (
              <select value={selectedTopic} onChange={e => setSelectedTopic(e.target.value)}
                className="db-input" style={{ fontSize, width: 100, padding: '2px 4px' }}>
                <option value="">all</option>
                {topics.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
            )}
            <select value="" onChange={e => {
              const tpl = templates.find(t => t.id === Number(e.target.value));
              if (tpl) applyTemplate(tpl);
            }} className="db-input" style={{ fontSize, flex: 1, padding: '2px 4px' }}>
              <option value="">— select template —</option>
              {visibleTemplates.map(t => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
          </div>
        )}

        {/* Body */}
        <div className="db-md-body" style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* Direction */}
          <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
            <label className="db-label--default" style={{ fontSize: fontSize - 1 }}>Direction</label>
            <label className="db-text" style={{ cursor: 'pointer' }}>
              <input type="radio" name="touch-dir" value="out" checked={direction === 'out'}
                onChange={() => setDirection('out')} style={{ marginRight: 4 }} /> Outbound
            </label>
            <label className="db-text" style={{ cursor: 'pointer' }}>
              <input type="radio" name="touch-dir" value="in" checked={direction === 'in'}
                onChange={() => setDirection('in')} style={{ marginRight: 4 }} /> Inbound
            </label>
          </div>

          {/* From / To: who of ours logged it (logged_by) and who it was with (contact_id), in the order the touch went */}
          <div className="touch-contact-pair">
            {(direction === 'out' ? ['logged_by', 'contact_id'] as const : ['contact_id', 'logged_by'] as const).map((field, at) => (
              <TouchContact key={field} field={field}
                side={`${at === 0 ? 'From' : 'To'} (${field === 'logged_by' ? 'you' : 'external'})`}
                party={field === 'logged_by' ? fromContact : toContact}
                onChange={field === 'logged_by' ? setFromContact : setToContact} />
            ))}
          </div>

          <div>
            <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Subject</label>
            <input className="db-input" value={subject} onChange={(e) => setSubject(e.target.value)}
              style={{ fontSize }} />
          </div>
          <div>
            <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Summary</label>
            <textarea className="db-input" value={summary} onChange={(e) => setSummary(e.target.value)}
              rows={4} placeholder="What happened, what was discussed, next steps..."
              style={{ fontSize, resize: 'vertical' }} />
          </div>

          {/* Purpose + Outcome + Impact + Plan row */}
          <div style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
            {purposeOptions.length > 0 && (
              <div>
                <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Purpose</label>
                <select className="db-input" value={purpose} onChange={(e) => setPurpose(e.target.value)}
                  style={{ fontSize, width: 130 }}>
                  {purposeOptions.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </div>
            )}
            <div>
              <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Outcome</label>
              <select className="db-input" value={outcome} onChange={(e) => setOutcome(e.target.value)}
                style={{ fontSize, width: 130 }}>
                {OUTCOMES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </select>
            </div>
            <div>
              <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Impact</label>
              <div style={{ display: 'flex', gap: 4 }}>
                {[1,2,3,4,5].map(n => (
                  <button key={n} className={`touch-impact-dot${impact === n ? ' touch-impact-dot--active' : ''}`}
                    onClick={() => setImpact(impact === n ? 0 : n)} title={`Impact ${n}`}
                    style={{ fontSize }}>{n}</button>
                ))}
              </div>
            </div>
            <div>
              <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Follow-up (days)</label>
              <input className="db-input" type="number" min="0" value={plan || ''} placeholder="0"
                onChange={(e) => setPlan(parseInt(e.target.value, 10) || 0)}
                style={{ width: 70, fontSize }} />
            </div>
          </div>

          {(channel === 'call' || channel === 'meeting') && (
            <div>
              <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Duration (minutes)</label>
              <input className="db-input" type="number" value={duration} onChange={(e) => setDuration(e.target.value)}
                style={{ width: 100, fontSize }} />
            </div>
          )}
          {channel === 'email' && (
            <div>
              <label className="db-label--default" style={{ fontSize: fontSize - 1, display: 'block', marginBottom: 4 }}>Email Message ID (paste from email program)</label>
              <input className="db-input" value={emailId} onChange={(e) => setEmailId(e.target.value)}
                placeholder="<abc123@mail.example.com>" style={{ fontSize }} />
            </div>
          )}
        </div>

        {/* Contacts panel — additional people in this touch */}
        <div style={{ padding: '0 16px 12px' }}>
          <ContactPanel
            contacts={linkedContacts}
            isEditing={true}
            parent_model="touch"
            onChange={setLinkedContacts}
            title="Contacts"
            defaultCollapsed={linkedContacts.length === 0}
          />
        </div>

        {/* Footer removed — Save/Cancel in header per WC3 standard: actions top-down by priority */}
      </div>
    </div>
  );
};

export default TouchForm;
