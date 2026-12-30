"""The security_level a new record is given, where models can read it (access.py imports no model)."""
#: What a person makes through the save door, an item apart (access.PUBLISHED_MODELS): its creator, every
#: employee whose role reads the model, and the customer, vendor or rep it belongs to, see it (Bill, 2026-09-23).
NEW_RECORD_LEVEL = 1
#: The employees' and the agents' ceiling: what they read and a rep, vendor or customer does not. The
#: owner's and the agent logins' own contacts and emails are made here (Bill, 2026-12-27, Q752: "set at 4.
#: Employees need to see").
EMPLOYEE_LEVEL = 4
#: The one rule for the level of a new row (browser pass m21, defect 2; Bill, 2026-11-28: "We want people to be
#: able to do their job"): a record a person may make is a record that person can then see, whoever writes its
#: rows. The save door gives NEW_RECORD_LEVEL to what a person makes. What the server writes itself as the
#: echo of that work (a journal's GL rows, its batch, an erosion, a stock layer, a movement) never passes the
#: door, and at the column's default, 0, only an admin read it: those models are common.models.ServerWritten,
#: whose default is NEW_RECORD_LEVEL too. The books are protected in the door (journalized, system dates, ids),
#: not by hiding rows.
#: An item is made unpublished, at 0 (Bill, 2026-12-30, Q889: an item is "set to 0 when it is unpublished. Should
#: be viewable by production and admin"). Who reads an unpublished record is said once, where read access is
#: decided: access.level_q. Publishing is raising the level above 0.
UNPUBLISHED_LEVEL = 0
#: What Workflow, Publish raises an item to (item~publish; the lead's decision, 2026-12-30, the owner has not ruled):
#: the level every published item of the shipped demonstration data carries, 1. Every employee reads it, and so
#: does whoever the catalogue is for: a rep, a vendor, a customer, the visitor (Bill, 2026-12-30: "released to
#: general view"). An item for employees only is raised to EMPLOYEE_LEVEL by a save instead.
PUBLISHED_LEVEL = 1
