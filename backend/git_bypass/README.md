# git_bypass: local files that must not be pushed

This folder is for a machine's own settings. Git ignores `save_env` here, and nothing else: any other file put
in this folder can be committed.

- `save_env`: this machine's environment values, secrets included. It is never committed. Build it from
  `backend/.env.template` and the local secret sources.

The instruction files that used to be copied here have one home now: `backend/.github/instructions/` and
`frontend/.github/instructions/`. Edit them there.

Never put a production secret in a committed file.
