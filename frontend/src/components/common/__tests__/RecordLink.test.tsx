/** A work order's and a receipt's number open that record (they led to a 404 and to the whole list). */
import { expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import RecordLink from '../RecordLink';

const Where = () => <p>at {useLocation().pathname}</p>;
it.each([['workorder', 26], ['receipt', 22]])('a %s number opens it', (model, id) => {
  render(<MemoryRouter><RecordLink model={model} id={id} label="it" /><Where /></MemoryRouter>);
  fireEvent.click(screen.getByText('it'));
  expect(screen.getByText(`at /${model}/${id}`)).toBeTruthy();
});
