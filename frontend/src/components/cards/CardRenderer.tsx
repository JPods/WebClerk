/**
 * CardRenderer — renders a single card from its JSON spec.
 *
 * Pure JSON cards render as FieldRow grids. Cards with a registered
 * component delegate to that component, passing the default field
 * rendering as children. Footers render below the fields.
 *
 * Uses --db-* CSS variables so cards follow the DataBrowser theme
 * (light or dark) without Tailwind dark: prefix.
 */
import React from 'react';
import FieldRow, { labelColumnStyle } from '@/apps/transactions/components/detail/FieldRow';
import { getCardComponent, getFooterComponent } from './cardRegistry';
import type { CardSpec } from './cardRegistry';
import { selectOptionsOf } from '@/utils/fieldBehaviorsOf';
import { leafLabel } from '@/utils/leafLabel';

interface CardRendererProps {
  spec: CardSpec;
  data: any;
  isEditing: boolean;
  onChange: (field: string, value: unknown) => void;
  /** The model's field behaviors (useModelBehaviors): a select's options and a lookup's model come from here, never from the card. */
  behaviors?: Record<string, any>;
}

const CardRenderer: React.FC<CardRendererProps> = ({ spec, data, isEditing, onChange, behaviors = {} }) => {
  const CardComponent = spec.component ? getCardComponent(spec.component) : undefined;
  const FooterComponent = spec.footer ? getFooterComponent(spec.footer) : undefined;

  // Title bar
  const titleIdaValue = spec.title_ida && data?.[spec.title_ida];
  const titleBar = (
    <div className="db-font-sm db-font-bolder" style={{ color: 'var(--db-text)', marginBottom: 8, borderBottom: '1px solid var(--db-border)', paddingBottom: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
      <span>{spec.title}</span>
      {titleIdaValue != null && (
        <span className="db-font-xs db-font-mono" style={{ color: 'var(--db-text-muted)' }}>
          #{typeof titleIdaValue === 'object' ? titleIdaValue.id : titleIdaValue}
        </span>
      )}
    </div>
  );

  // Default field rendering
  const fieldRows = spec.fields.map((f) => {
    const beh = behaviors[f.field] || {};
    return (
      <FieldRow
        key={f.field}
        field={f.field}
        label={f.label || beh.label || leafLabel(f.field)}
        data={data}
        isEditing={isEditing}
        options={selectOptionsOf(beh)}
        fieldType={f.type || beh.type}
        lookup={beh.type === 'lookup' && beh.model ? { model: beh.model, valueField: beh.value, display: beh.display, pick: beh.pick } : undefined}
        help={f.help}
        onChange={onChange}
      />
    );
  });

  // Card shell — uses CSS variables for theme-aware styling
  return (
    <div style={{
      background: 'var(--db-surface)',
      borderRadius: 8,
      border: '1px solid var(--db-border)',
      padding: 12,
      color: 'var(--db-text)',
      ...labelColumnStyle(spec.fields.map((f) => f.label || (behaviors[f.field] || {}).label || leafLabel(f.field))),
    }}>
      {titleBar}
      {CardComponent ? (
        <CardComponent spec={spec} data={data} isEditing={isEditing} onChange={onChange}>
          {fieldRows}
        </CardComponent>
      ) : (
        fieldRows
      )}
      {FooterComponent && (
        <FooterComponent spec={spec} data={data} isEditing={isEditing} onChange={onChange} />
      )}
    </div>
  );
};

export default CardRenderer;
