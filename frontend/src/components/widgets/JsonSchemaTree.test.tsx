/** The tree of a model's fields is drawn from the server's definition, and a click on a leaf copies its path. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

const api = vi.hoisted(() => ({ getModelJson: vi.fn() }));
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), ...api }));
import { JsonSchemaTree, shapeOf } from './JsonSchemaTree';

const FOUND = {
  model: 'order', label: 'Order', example: {}, undefined: ['events'], withheld: 2,
  columns: [{ name: 'status', type: 'CharField', description: 'Where it stands' }],
  help: { refs: 'Other records it belongs with', events: 'What happened to it' } as Record<string, string>,
  schema: { refs: { type: 'object', properties: { links: { $ref: '#/$defs/Links' } },
    $defs: { Links: { type: 'object', description: 'Who it is for', properties: {
      customer: { anyOf: [{ $ref: '#/$defs/Ref' }, { type: 'null' }] }, tags: { type: 'array', items: { type: 'string' } } } },
      Ref: { type: 'object', properties: { id: { type: 'integer', description: 'the customer' } } } } } },
};
const write = vi.fn();
beforeEach(() => { write.mockReset(); Object.assign(navigator, { clipboard: { writeText: write } }); api.getModelJson.mockReset(); });
afterEach(cleanup);

it('copies the dot-path of a column, a nested leaf and a field with no definition', async () => {
  api.getModelJson.mockResolvedValue(FOUND);
  render(<JsonSchemaTree modelName="order" />);
  fireEvent.click(await screen.findByTitle('Click to copy: status'));
  fireEvent.click(screen.getByText('customer'));                       // below the second level it opens on a click
  fireEvent.click(screen.getByTitle('Click to copy: refs.links.customer.id'));
  fireEvent.click(screen.getByTitle('Click to copy: events'));
  expect(write.mock.calls.map(([p]) => p)).toEqual(['status', 'refs.links.customer.id', 'events']);
  expect(screen.getByText('Copied: events')).toBeTruthy();
  expect(screen.getByText('JSON, no definition')).toBeTruthy();
  expect(screen.getByText(/your role does not view them: 2/)).toBeTruthy();
});

it('says what the model says of a JSON field, with or without a definition', async () => {
  api.getModelJson.mockResolvedValue(FOUND);
  render(<JsonSchemaTree modelName="order" />);
  expect(await screen.findByText('— Other records it belongs with')).toBeTruthy();
  expect(screen.getByText('— What happened to it')).toBeTruthy();
  expect(screen.getByText('— Who it is for')).toBeTruthy();
});

it('says what the server answered when the model is refused', async () => {
  api.getModelJson.mockRejectedValue({ response: { status: 403, data: { message: 'These tools are for company staff.' } } });
  render(<JsonSchemaTree modelName="order" />);
  expect((await screen.findByRole('alert')).textContent).toContain('These tools are for company staff.');
});

it('reads a list of objects as its object\'s fields, and a choice of types as both', () => {
  expect(shapeOf({ type: 'array', items: { $ref: '#/$defs/Ref' } }, FOUND.schema.refs.$defs)).toMatchObject({ type: 'array of object', children: { id: { type: 'integer' } } });
  expect(shapeOf({ anyOf: [{ type: 'number' }, { type: 'string' }, { type: 'null' }] }, {}).type).toBe('number or string');
});
