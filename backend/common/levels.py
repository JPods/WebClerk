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
#: An item is made unpublished: the company's own, read by every employee and by nobody outside until someone
#: publishes it by lowering its level (access.PUBLISHED_MODELS). It was made at 0, which hid it from the
#: person who had just added it.
UNPUBLISHED_LEVEL = EMPLOYEE_LEVEL
