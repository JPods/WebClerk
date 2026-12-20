// src/store/slices/unsentEmailSlice.ts
import { createSlice, PayloadAction } from "@reduxjs/toolkit";

/** A document email that did not go by itself, as contact~unsent_emails lists it. */
export interface UnsentEmail {
  model: string;
  id: number;
  ida: string;
  why: string;
  /** Why, in words. */
  detail: string;
  subject: string;
  to: string[];
  dt: number;
}

interface UnsentEmailState {
  emails: UnsentEmail[];
  /** Older ones the list no longer holds. */
  older: number;
  open: boolean;
  /** Goes up each time the server keeps one, so the list is read again. */
  told: number;
}

const initialState: UnsentEmailState = { emails: [], older: 0, open: false, told: 0 };

const unsentEmailSlice = createSlice({
  name: "unsentEmail",
  initialState,
  reducers: {
    setUnsentEmails: (state, { payload }: PayloadAction<{ emails: UnsentEmail[]; older: number }>) =>
      ({ ...state, emails: payload.emails, older: payload.older }),
    emailKept: (state) => ({ ...state, told: state.told + 1, open: true }),
    showUnsentEmails: (state, action: PayloadAction<boolean>) => ({ ...state, open: action.payload }),
    forgetUnsentEmails: () => initialState,
  },
});

export const { setUnsentEmails, emailKept, showUnsentEmails, forgetUnsentEmails } = unsentEmailSlice.actions;
export default unsentEmailSlice.reducer;
