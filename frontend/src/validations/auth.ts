/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import { z } from 'zod';

// Base login schema that can be extended
export const loginSchema = z.object({
  //  role: z.string()
  //   .min(1, 'Role is required'),
  email: z.string()
    .min(1, 'Email is required'),
  password: z.string()
    .min(6, 'Password must be at least 6 char.')
    .max(32, 'Password must be less than 32 char.'),
  //rememberMe: z.boolean().optional(),
});

// Type for TypeScript
export type LoginFormData = z.infer<typeof loginSchema>;
