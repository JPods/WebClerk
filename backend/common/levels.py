"""The security_level a new record is given, where models can read it (access.py imports no model)."""
#: Every new record but an item, which starts unpublished (access.PUBLISHED_MODELS): its creator, and
#: every employee whose role reads the model, sees it (Bill, 2026-09-23).
NEW_RECORD_LEVEL = 1
