/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
/**
 * RBAC Permission Types
 * 
 * Type definitions for role-based access control from the backend.
 */

/** Per-model permission configuration */
export interface ModelPermissions {
  /** Whether user can view records of this model */
  view: boolean;
  /** The leaves the role may view: all of them for the documents and records whose screens ask field by
   *  field (backend views/permissions.py FIELD_MODELS); for every other model the comments' text alone. */
  view_fields?: string[];
  /** Whether user can edit records of this model */
  edit: boolean;
  /** The leaves the role may edit, sent as view_fields are */
  edit_fields?: string[];
  /** Whether user can create new records */
  create: boolean;
  /** Whether user can delete records */
  delete: boolean;
  /** The only purposes the role reads, where it is held to some (a rep's documents: checklist) */
  purposes?: string[];
}

/** User's complete permissions response from /wcapi/_permissions/ */
export interface UserPermissions {
  /** Django user ID */
  user_id: number;
  /** User's assigned roles */
  roles: string[];
  /** Org IDs user is associated with by type */
  org_ids: {
    customer: number[];
    vendor: number[];
    manufacturer: number[];
    employee: number[];
  };
  /** Contact record ID if linked */
  contact_id: number | null;
  /** Whether user is a superuser */
  is_superuser: boolean;
  /** Per-model permissions */
  models: Record<string, ModelPermissions>;
}

/** Role identifiers — the one vocabulary (backend apps/core/services/access.py). */
export type RoleName =
  | "superuser"
  | "admin"
  | "accounting"
  | "sales"
  | "production"
  | "warehouse"
  | "employee"
  | "agent"
  | "rep"
  | "customer"
  | "buyer"
  | "vendor"
  | "manufacturer";

/** People outside the company. A rep is staff (backend access.STAFF_ROLES). */
export const PORTAL_ROLES: RoleName[] = ["customer", "buyer", "vendor", "manufacturer"];

/** Common model names for type safety */
export type ModelName =
  | "order"
  | "invoice"
  | "quote"
  | "purchase"
  | "workorder"
  | "customer"
  | "vendor"
  | "manufacturer"
  | "contact"
  | "action"
  | "document"
  | "item"
  | "category";

/** Check if a field is in allowed list (handles "*" wildcard) */
export function isFieldAllowed(
  field: string,
  allowedFields: string[] | undefined
): boolean {
  if (!allowedFields || allowedFields.length === 0) {
    return false;
  }
  
  if (allowedFields.includes("*")) {
    return true;
  }
  
  // Exact match
  if (allowedFields.includes(field)) {
    return true;
  }
  
  // Parent path allows children (e.g., "totals" allows "totals.total")
  const parts = field.split(".");
  for (let i = 0; i < parts.length; i++) {
    const parent = parts.slice(0, i + 1).join(".");
    if (allowedFields.includes(parent)) {
      return true;
    }
  }
  
  return false;
}

/** Check if user has any of the specified roles */
export function hasRole(
  permissions: UserPermissions | null,
  roles: RoleName | RoleName[]
): boolean {
  if (!permissions) return false;
  if (permissions.is_superuser) return true;
  
  const roleArray = Array.isArray(roles) ? roles : [roles];
  return roleArray.some((role) => permissions.roles.includes(role));
}

/** Check if user has access to a model for a specific operation */
export function hasModelAccess(
  permissions: UserPermissions | null,
  model: string,
  operation: "view" | "edit" | "create" | "delete"
): boolean {
  if (!permissions) return false;
  if (permissions.is_superuser) return true;
  
  const modelPerms = permissions.models[model];
  if (!modelPerms) return false;
  
  return modelPerms[operation] as boolean;
}

/** Check if user can view a specific field on a model */
export function canViewField(
  permissions: UserPermissions | null,
  model: string,
  field: string
): boolean {
  if (!permissions) return false;
  if (permissions.is_superuser) return true;
  
  const modelPerms = permissions.models[model];
  if (!modelPerms || !modelPerms.view) return false;
  
  return isFieldAllowed(field, modelPerms.view_fields);
}

/** Check if user can edit a specific field on a model */
export function canEditField(
  permissions: UserPermissions | null,
  model: string,
  field: string
): boolean {
  if (!permissions) return false;
  if (permissions.is_superuser) return true;
  
  const modelPerms = permissions.models[model];
  if (!modelPerms || !modelPerms.edit) return false;
  
  return isFieldAllowed(field, modelPerms.edit_fields);
}
