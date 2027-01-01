/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
/**
 * issueApi.ts — the issue categories the IssueReporter offers; its priorities are an Action's (apps/utils/shared/priority).
 * The issue itself is an Action (IssueReporter creates it with createRecord).
 */

/* ------------------------------------------------------------------ */
/*  Shared types                                                       */
/* ------------------------------------------------------------------ */

export type IssueCategory =
  | "bug"
  | "feature-request"
  | "question"
  | "performance"
  | "ui-ux"
  | "data"
  | "other";

export const ISSUE_CATEGORIES: { value: IssueCategory; label: string }[] = [
  { value: "bug", label: "Bug / Error" },
  { value: "feature-request", label: "Feature Request" },
  { value: "question", label: "Question" },
  { value: "performance", label: "Performance" },
  { value: "ui-ux", label: "UI / UX" },
  { value: "data", label: "Data Issue" },
  { value: "other", label: "Other" },
];
