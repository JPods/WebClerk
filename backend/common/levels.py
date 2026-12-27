"""The security_level a new record is given, where models can read it (access.py imports no model)."""
#: Every new record but an item, which starts unpublished (access.PUBLISHED_MODELS): its creator, and
#: every employee whose role reads the model, sees it (Bill, 2026-09-23).
NEW_RECORD_LEVEL = 1
#: The employees' and the agents' ceiling: what they read and a rep, vendor or customer does not. The
#: owner's and the agent logins' own contacts and emails are made here (Bill, 2026-12-27, Q752: "set at 4.
#: Employees need to see").
EMPLOYEE_LEVEL = 4
