/**
 * ValueLabel — a stored select value, read-only, as its label on the model's list (Bill, 2026-12-20, Q437).
 * For a screen that shows a value without the model's field behaviors at hand. A value the list does not
 * have, or a list that did not load, shows the value as stored.
 */
import React from 'react';
import { useModelBehaviors } from '@/hooks/useModelBehaviors';
import { labelOfValue, selectOptionsOf } from '@/utils/fieldBehaviorsOf';

const ValueLabel: React.FC<{ model: string; field: string; value: unknown }> = ({ model, field, value }) => (
  <>{labelOfValue(selectOptionsOf(useModelBehaviors(model)[field]), value)}</>
);

export default ValueLabel;
