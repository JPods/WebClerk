// src/store/slices/demoEmailSlice.ts
import { createSlice, PayloadAction } from "@reduxjs/toolkit";

/** Where email the signed-in person causes goes now, as GET /wcapi/me/ says it (demo_email). */
export interface DemoEmail {
  /** real: live data, real recipients. demo: only to `address`. stopped: nowhere. */
  mode: "real" | "demo" | "stopped";
  address: string;
  why: string;
  message: string;
}

interface DemoEmailState extends DemoEmail {
  /** Why an email the person just caused was not sent; "" when there is nothing to tell. */
  notSent: string;
  open: boolean;
}

const initialState: DemoEmailState = { mode: "real", address: "", why: "", message: "", notSent: "", open: false };

const demoEmailSlice = createSlice({
  name: "demoEmail",
  initialState,
  reducers: {
    setDemoEmail: (state, action: PayloadAction<DemoEmail>) => ({ ...state, ...action.payload }),
    emailNotSent: (state, action: PayloadAction<string>) => ({ ...state, notSent: action.payload, open: true }),
    openDemoEmail: (state) => ({ ...state, open: true }),
    closeDemoEmail: (state) => ({ ...state, notSent: "", open: false }),
    forgetDemoEmail: () => initialState,
  },
});

export const { setDemoEmail, emailNotSent, openDemoEmail, closeDemoEmail, forgetDemoEmail } = demoEmailSlice.actions;
export default demoEmailSlice.reducer;
