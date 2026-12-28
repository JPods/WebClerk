/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
/**
 * Data Set Identification Utility
 *
 * Helps verify that frontend and backend are connected to the same data set.
 * Use this to prevent accidentally mixing DEV/STAGING/PRODUCTION data.
 */

import apiClient from "../api/axios";

export interface DataSetInfo {
  id: string;
  name: string;
  /** From the server only: it and its database both say the data is demo. */
  is_demo?: boolean;
}

/** What anyone is told. A signed-in person is told more: see fetchSignedInSystemInfo. */
export interface SystemInfo {
  data_set: DataSetInfo;
  message: string;
}

export interface SignedInSystemInfo extends SystemInfo {
  instance_uuid: string;
  wchq: { url: string };
}

/**
 * Get frontend data set configuration from environment variables
 */
export function getFrontendDataSet(): DataSetInfo {
  return {
    id: String(import.meta.env.VITE_DATA_SET_KIND || "live").replace(
      /['"]/g,
      "",
    ),
    name: String(import.meta.env.VITE_DATA_SET_NAME || "Unknown").replace(
      /['"]/g,
      "",
    ),
  };
}

/**
 * Fetch backend system info including data set identification.
 * Returns null if the endpoint is not available (expected in some environments).
 */
export async function fetchBackendSystemInfo(
  apiBaseUrl: string = "",
): Promise<SystemInfo | null> {
  // /wcapi/_system_info/ is public: it is asked without a login, and no cookie is sent with it.
  const primaryUrl = `${apiBaseUrl}/wcapi/_system_info/`;

  try {
    const response = await fetch(primaryUrl, {
      method: "GET",
      headers: { "Content-Type": "application/json" },
    });

    if (response.ok) {
      const json = await response.json();
      // Unwrap envelope if present (AutoEnvelopeMiddleware wraps responses)
      if (json.data && typeof json.data === "object" && json.data.data_set) {
        return json.data;
      }
      if (json.data_set) {
        return json;
      }
    }
  } catch {
    // The endpoint did not answer
  }

  // No system info available - this is expected in some environments
  return null;
}

/** The same address asked with the login: the instance's id and its WC HQ link. Throws when it is not answered. */
export async function fetchSignedInSystemInfo(): Promise<SignedInSystemInfo> {
  const { data } = await apiClient.get("/wcapi/_system_info/");
  return data?.data ?? data;
}

/**
 * Check if frontend and backend data sets match
 */
export function validateDataSetMatch(
  frontend: DataSetInfo,
  backend: DataSetInfo,
): { isMatch: boolean; message: string } {
  const isMatch = frontend.id === backend.id;

  if (isMatch) {
    return {
      isMatch: true,
      message: `✓ Data sets match: ${frontend.id} (${frontend.name})`,
    };
  }

  return {
    isMatch: false,
    message: `⚠️ DATA SET MISMATCH! Frontend: ${frontend.id} (${frontend.name}) vs Backend: ${backend.id} (${backend.name})`,
  };
}

/**
 * Log data set info to console (useful for debugging)
 */
export function logDataSetInfo(
  frontend: DataSetInfo,
  backend?: SystemInfo,
): void {
  console.group("🔍 Data Set Identification");
  console.log("Frontend:", frontend.id, "-", frontend.name);

  if (backend?.data_set) {
    console.log("Backend:", backend.data_set.id, "-", backend.data_set.name);
    const validation = validateDataSetMatch(frontend, backend.data_set);
    if (validation.isMatch) {
      console.log("%c" + validation.message, "color: green; font-weight: bold");
    } else {
      console.warn(validation.message);
    }
  } else if (backend) {
    console.warn("Backend responded but data_set is missing from response");
  }

  console.groupEnd();
}
