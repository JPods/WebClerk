# Contact

A contact is a person: one who may sign in, and who may belong to a customer, vendor, manufacturer, rep or
employee.

- The record page is `/contact/:id`, drawn by `src/components/common/DbForm.tsx` like every other record. What it
  shows comes from the contact model's layout (`config.layout.form.default`), not from a file in this folder.
- The list is the DataBrowser (`src/pages/admin/DataBrowser.tsx`).
- `types/contactType.ts` holds the TypeScript types; `src/validations/contact.ts` the form rules.
- The backend model is `backend/apps/core/models/contact.py`.

## The account email

When a contact is saved, the backend makes sure the sign-in email is among the contact's linked emails. If it is
not, it creates an Email record with `name` "account" and `is_primary` true, and links it in `refs.links.email`.
