/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import { z } from 'zod';

// Base login schema that can be extended
export const loginSchema = z.object({
  //  role: z.string()
  //   .min(1, 'Role is required'),
  email: z.string()
    .min(1, 'Email is required'),
  // No length here or on any other page: what a password must be is the server's rule alone
  // (settings.AUTH_PASSWORD_VALIDATORS), judged when one is chosen. Sign-in sends what was typed.
  password: z.string()
    .min(1, 'Password is required'),
  //rememberMe: z.boolean().optional(),
});

// Type for TypeScript
export type LoginFormData = z.infer<typeof loginSchema>;
