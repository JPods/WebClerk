# Checklists and signoff
**Status:** built 2026-12-26 on branch `checklists` (Bill, Q695, Q697) | **Design:** Bill, 2026-07-04

## Why
A checklist is not a form. It is the mechanism for:
- **Signoff**: an installation is done and an action is complete when someone says so, by name.
- **Retrospection**: the same question asked again, and across many efforts. The gap between answers is where the lesson is.
- **Preemption**: the same small defect on many records shows a batch or vendor problem before a failure.
- **Wisdom of the many**: a question has the same uuid in every company, so companies that agree to can compare.

## What is what

| Thing | Where it is kept |
|---|---|
| Set of questions | Document, purpose `checklist`, `config.questions[]` |
| Standard answers | one Document, purpose `standard-answers`, `config.answers[]` |
| Round | `question_answer` rows, purpose `checklist`, one per question, with the same `document_id` and `round` |
| Signoff | one `question_answer` row, purpose `signoff`, holding a copy of the round and its sha256 |

A set is known by its `purpose`, not by a keyword: a save writes `refs.keywords` anew.
Each row keeps the question and the offered answers as they were when asked. A later edit of the set changes nothing already asked.

## Ids

| Id | Scope | Use |
|---|---|---|
| `id` | one company | tallies |
| `uuid` | every company | comparing the same question or answer between companies |
| `rev` | the words | goes up when the words change; the ids stay |

The server gives the ids when the Document is saved. The same standard answer, such as "Yes", has one id in every set.

## Commands

| Command | Body | What it does |
|---|---|---|
| `POST /wcapi/<record>/<id>/ask_set/` | `document_id`, `corrects?` | asks a set as a new round |
| `POST /wcapi/question_answer/<id>/answer/` | `answer_ids?`, `text?` | answers one question |
| `POST /wcapi/<record>/<id>/sign_off/` | `document_id?`, `round?`, `for_name?`, `for_id?`, `note?` | signs a round, or the record itself |
| `POST /wcapi/document/<id>/tally/` | `question_id?`, `parent_model?`, `parent_id?`, `by?`, `rounds?` | counts the answers to this set's questions, wherever they were asked |

Records that can be asked: quote, order, invoice, purchase, receipt, workorder, project, action, customer, vendor, contact, item, serial.

## Rules
- Standard answers are a trail, not a fence: any words are taken.
- Open questions do not stop a signoff. They are counted and listed in what is signed.
- Someone may sign for another person (Q697: "The assistant can note the phone call in comments.process"). The login that signed, the name signed for and the note are all kept. The company sets its own ethical practice.
- An agent login (Alice) asks, answers and comments; a person signs. A company may let agents sign: Defaults, "Agents may sign off" (`POST /wcapi/setting/<company profile id>/agent_sign_off/ {on}`, the owner or an admin; kept in `config.sign_off.agents`, off as shipped). The signoff then says that an agent signed, and which login. A file never turns it on, and no save of the profile changes it, a superuser's included.
- Who answered is the login that saved the answer. A payload that names someone else is not believed.
- A signed round is not changed. To correct one, ask the set again with `corrects`: the new round starts from the signed answers and takes the signed round's place in the tally.
- A repeat without `corrects` counts as its own round.
- An Action is complete when the last round of each of its sets is signed.

## On the screen
The `qa` tab: `+ checklist` asks a set, the answer is the select, `sign off` and `correct` stand in each round's heading. The report **Checklist Signoff** prints a signoff row and works its hash out again, so a changed copy says so.

## Not built
- An editor for sets (they are Documents: edit `config.questions`), and choosing several answers on the screen.
- Rounds that follow a quote to its order and invoice.
- Photos on an answer, and a customer signing through the portal.
- Sharing tallies with WCHQ. Bill's rule for it: `none`, `aggregate_only` or `full`, chosen by the company.

## Files
`services/checklists.py` (the rules), `behaviours.py` (what a save may change), `management/commands/seed_qa_templates.py` (the shipped sets), `frontend/src/apps/common/components/panels/ChecklistPanel.tsx`, `tests/test_checklists.py`.
