/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
import apiClient, { notionClient } from "./axios"; // unified protected API client
import { IntegrationURL, PostLoginURL } from "../routes/network"; // Adjust the import path as necessary
import { createRecord } from "./wcapi";
import {
  NotionModule,
  NotionModuleUpdatePayload,
  NotionProgressResponse,
  NotionAuthStatus,
} from "../type/notion";

export const patchUserProfile = async (data:any) => {
  try {
  const res = await apiClient.patch(PostLoginURL.updateProfile,{...data});
    return res;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

/** A person's own phone or email, added on /profile. The owner is named: nothing links a record to
 *  whoever saved it (L1-001), so one sent without `contact_id` would belong to nobody. */
const ownedBy = (ownerId: string | number | null | undefined, data: Record<string, any>) => {
  const id = Number(ownerId);
  if (!Number.isInteger(id) || id <= 0) throw new Error('Not saved: nobody is signed in to own this record.');
  return { ...data, contact_id: id };
};

export const postPhone = (ownerId: string | number | null | undefined, data: Record<string, any>) =>
  createRecord('phone', ownedBy(ownerId, data));

export const getPhone = async (id:any = '') => {
  const url = PostLoginURL.record('phone', id);
  try {
  const res = await apiClient.get(url);
    return res.data;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

export const postEmail = (ownerId: string | number | null | undefined, data: Record<string, any>) =>
  createRecord('email', ownedBy(ownerId, data));

export const getEmail = async (id:any = '') => {
  const url = PostLoginURL.record('email', id);
  try {
  const res = await apiClient.get(url);
    return res.data;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

export const getAddress = async (id:any='') => {
   const url = PostLoginURL.record('address', id);
  try {
  const res = await apiClient.get(url);
    return res.data;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

export const getDomain = async (id:any='') => {
   const url = PostLoginURL.record('domain', id);
  try {
  const res = await apiClient.get(url);
    return res.data;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

export const getAction = async (id:any = '') => {
  const url = PostLoginURL.record('action', id);
  try {
  const res = await apiClient.get(url);
    return res;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};



export const deleteAction = async (id:any) => {
  try {
  const res = await apiClient.delete(PostLoginURL.record('action', id));
    return res;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};  

type WcapiQueryValue = string | number | boolean | null | undefined;

const buildWcapiQuery = (modelName: string, params?: Record<string, WcapiQueryValue | WcapiQueryValue[]>): string => {
  const searchParams = new URLSearchParams();

  if (params) {
    Object.entries(params).forEach(([key, rawValue]) => {
      if (rawValue === undefined || rawValue === null) {
        return;
      }
      const appendValue = (value: WcapiQueryValue) => {
        if (value === undefined || value === null) {
          return;
        }
        searchParams.append(key, String(value));
      };

      if (Array.isArray(rawValue)) {
        rawValue.forEach((value) => appendValue(value));
        return;
      }

      appendValue(rawValue);
    });
  }

  const queryString = searchParams.toString();
  return `${PostLoginURL.record(modelName)}?${queryString}`;
};

export const Actions = async (params?: Record<string, WcapiQueryValue | WcapiQueryValue[]>) => {
  try {
    const res = await apiClient.get(buildWcapiQuery("action", params));
    return res;
  }
  catch (error: any) { 
    throw error.response?.data || { message: error.message || 'Request failed' };
  }  
};

export const Projects = async (params?: Record<string, WcapiQueryValue | WcapiQueryValue[]>) => {
  try {
    const res = await apiClient.get(buildWcapiQuery("project", params));
    return res;
  }
  catch (error: any) {
    throw error.response?.data || { message: error.message || 'Request failed' };
  }
};


// --------------------
// Notion integration
// --------------------

const normalizeEnvelope = <T>(response: any): T => {
  if (!response) return {} as T;
  if (response?.data && response.data.data) return response.data.data as T;
  if (response?.data) return response.data as T;
  return response as T;
};

export const fetchNotionAuthStatus = async (): Promise<NotionAuthStatus> => {
  const res = await notionClient.get(IntegrationURL.notionStatus);
  return normalizeEnvelope<NotionAuthStatus>(res);
};

export const startNotionLogin = async (): Promise<{ url?: string }> => {
  const res = await notionClient.post(IntegrationURL.notionLogin);
  return normalizeEnvelope<{ url?: string }>(res);
};

export const fetchNotionProgress = async (): Promise<NotionProgressResponse> => {
  const res = await notionClient.get(IntegrationURL.notionProgress);
  return normalizeEnvelope<NotionProgressResponse>(res);
};

export const triggerNotionSync = async (): Promise<{ message: string }> => {
  const res = await notionClient.post(IntegrationURL.notionSync);
  return normalizeEnvelope<{ message: string }>(res);
};

export const updateNotionModule = async (
  moduleId: string,
  payload: NotionModuleUpdatePayload
): Promise<NotionModule> => {
  const res = await notionClient.patch(`${IntegrationURL.notionProgress}${moduleId}/`, payload);
  return normalizeEnvelope<NotionModule>(res);
};
