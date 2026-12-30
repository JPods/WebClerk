/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import type React from "react";
import {
  createContext,
  useState,
  useContext,
  useEffect,
  useCallback,
  useMemo,
} from "react";
import apiClient from "@/api/axios";
import { useAppSelector } from "@/store/hooks";
import type {
  UserPermissions,
  ModelPermissions,
  RoleName,
} from "../type/permissions";
import {
  hasRole as checkHasRole,
  hasModelAccess as checkModelAccess,
  canViewField as checkCanViewField,
  canEditField as checkCanEditField,
} from "../type/permissions";

interface PermissionsContextType {
  /** User's permissions, null if not loaded or not authenticated */
  permissions: UserPermissions | null;
  /** Whether permissions are currently being loaded */
  loading: boolean;
  /** Error message if permissions failed to load */
  error: string | null;
  /** Refresh permissions from the server */
  refresh: () => Promise<void>;
  /** Check if user has any of the specified roles */
  hasRole: (roles: RoleName | RoleName[]) => boolean;
  /** Check if user has access to a model operation */
  hasModelAccess: (
    model: string,
    operation: "view" | "edit" | "create" | "delete"
  ) => boolean;
  /** Check if user can view a specific field */
  canViewField: (model: string, field: string) => boolean;
  /** Check if user can edit a specific field */
  canEditField: (model: string, field: string) => boolean;
  /** Why a screen does not ask for a model's records: the words to show when this login's role
   *  does not view them. Null when it does, and while that is not known (the server answers then). */
  viewRefusal: (model: string) => string | null;
  /** What an empty list says when this login's role reads only some purposes of a model, so it is
   *  not read as "there are none". Null when the role is held to no purpose. */
  viewLimit: (model: string) => string | null;
  /** Get permissions for a specific model */
  getModelPermissions: (model: string) => ModelPermissions | null;
  /** Whether user is authenticated (has permissions loaded) */
  isAuthenticated: boolean;
  /** Whether user is a superuser */
  isSuperuser: boolean;
}

const PermissionsContext = createContext<PermissionsContextType | undefined>(
  undefined
);

interface PermissionsProviderProps {
  children: React.ReactNode;
  /** API base URL (defaults to relative /wcapi/) */
  apiBaseUrl?: string;
}

export const PermissionsProvider: React.FC<PermissionsProviderProps> = ({
  children,
  apiBaseUrl = "/wcapi/",
}) => {
  const [permissions, setPermissions] = useState<UserPermissions | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const userId = useAppSelector((state) => state.auth.user?.id ?? null);

  const fetchPermissions = useCallback(async () => {
    if (userId === null) {
      setPermissions(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);

    try {
      const response = await apiClient.get(`${apiBaseUrl}_permissions/`);
      setPermissions(response.data.data);
    } catch (err: any) {
      if (err?.response?.status === 401) {
        // Not authenticated
        setPermissions(null);
      } else {
        const message = err instanceof Error ? err.message : "Unknown error";
        setError(message);
        setPermissions(null);
      }
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, userId]);

  // Read at sign-in, and again when another person signs in
  useEffect(() => {
    fetchPermissions();
  }, [fetchPermissions]);

  // Memoized helper functions
  const hasRole = useCallback(
    (roles: RoleName | RoleName[]) => checkHasRole(permissions, roles),
    [permissions]
  );

  const hasModelAccess = useCallback(
    (model: string, operation: "view" | "edit" | "create" | "delete") =>
      checkModelAccess(permissions, model, operation),
    [permissions]
  );

  const canViewField = useCallback(
    (model: string, field: string) =>
      checkCanViewField(permissions, model, field),
    [permissions]
  );

  const canEditField = useCallback(
    (model: string, field: string) =>
      checkCanEditField(permissions, model, field),
    [permissions]
  );

  const viewRefusal = useCallback(
    (model: string) =>
      permissions?.models[model]?.view === false
        ? `Your role does not view ${model} records.`
        : null,
    [permissions]
  );

  const viewLimit = useCallback(
    (model: string) => {
      const purposes = permissions?.models[model]?.purposes;
      return purposes?.length
        ? `Your role sees only ${purposes.join(" and ")} ${model} records, and none is here. There may be others.`
        : null;
    },
    [permissions]
  );

  const getModelPermissions = useCallback(
    (model: string): ModelPermissions | null => {
      if (!permissions) return null;
      return permissions.models[model] || null;
    },
    [permissions]
  );

  const value = useMemo(
    () => ({
      permissions,
      loading,
      error,
      refresh: fetchPermissions,
      hasRole,
      hasModelAccess,
      canViewField,
      canEditField,
      viewRefusal,
      viewLimit,
      getModelPermissions,
      isAuthenticated: permissions !== null,
      isSuperuser: permissions?.is_superuser ?? false,
    }),
    [
      permissions,
      loading,
      error,
      fetchPermissions,
      hasRole,
      hasModelAccess,
      canViewField,
      canEditField,
      viewRefusal,
      viewLimit,
      getModelPermissions,
    ]
  );

  return (
    <PermissionsContext.Provider value={value}>
      {children}
    </PermissionsContext.Provider>
  );
};

/**
 * Hook to access RBAC permissions
 *
 * @example
 * ```tsx
 * const { hasRole, canEditField, loading } = usePermissions();
 *
 * if (loading) return <Spinner />;
 *
 * if (!hasRole("sales")) {
 *   return <AccessDenied />;
 * }
 *
 * return (
 *   <Form>
 *     <Input
 *       name="status"
 *       disabled={!canEditField("order", "status")}
 *     />
 *   </Form>
 * );
 * ```
 */
export const usePermissions = () => {
  const context = useContext(PermissionsContext);
  if (context === undefined) {
    throw new Error("usePermissions must be used within a PermissionsProvider");
  }
  return context;
};

/**
 * Hook to check model-level permissions
 *
 * @example
 * ```tsx
 * const { canView, canEdit, canCreate, canDelete } = useModelPermissions("order");
 *
 * return (
 *   <div>
 *     {canCreate && <CreateButton />}
 *     {canDelete && <DeleteButton />}
 *   </div>
 * );
 * ```
 */
/** For a widget that reads another model on its own (a lookup's name, a list of choices): may this login view that
 *  model at all. The server has said no only where its answer holds view: false; with no answer yet, or no provider
 *  (a widget rendered alone), nothing is known and the read is made as before. `loading` is true until the answer is
 *  in, so the read waits for it: a rep's quote form asked for the terms record and was answered 400 on every page
 *  (browser pass m21, defect 17). */
export const useMayView = (): { mayView: (model: string) => boolean; loading: boolean } => {
  const context = useContext(PermissionsContext);
  const mayView = useCallback((model: string) => !context?.viewRefusal(model), [context]);
  return { mayView, loading: context?.loading ?? false };
};

export const useModelPermissions = (model: string) => {
  const { hasModelAccess, getModelPermissions, loading, permissions } =
    usePermissions();

  const modelPerms = getModelPermissions(model);

  return {
    loading,
    canView: hasModelAccess(model, "view"),
    canEdit: hasModelAccess(model, "edit"),
    canCreate: hasModelAccess(model, "create"),
    canDelete: hasModelAccess(model, "delete"),
    viewFields: modelPerms?.view_fields ?? [],
    editFields: modelPerms?.edit_fields ?? [],
    isSuperuser: permissions?.is_superuser ?? false,
  };
};

/**
 * Hook to check field-level permissions for a model
 *
 * @example
 * ```tsx
 * const { canView, canEdit } = useFieldPermissions("order", "status");
 *
 * return canView ? (
 *   <StatusBadge editable={canEdit} />
 * ) : null;
 * ```
 */
export const useFieldPermissions = (model: string, field: string) => {
  const { canViewField, canEditField, loading, permissions } = usePermissions();

  return {
    loading,
    canView: canViewField(model, field),
    canEdit: canEditField(model, field),
    isSuperuser: permissions?.is_superuser ?? false,
  };
};

export default PermissionsContext;
