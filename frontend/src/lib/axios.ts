import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';
import toast from 'react-hot-toast';

// Empty/unset VITE_API_URL means "same origin as the page" (relative baseURL) —
// required when the app is accessed through a tunnel (ngrok) or any host other
// than localhost, since a public page hitting an explicit http://localhost:8000
// gets blocked by the browser's Private Network Access policy. `??` (not `||`)
// so an intentionally empty string isn't coerced back to the localhost default.
const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';

// AI_module (Bot Engine) — separate service, separate base URL. Its widget
// endpoints (/api/widget/*) are intentionally public/no-auth (same design as
// an embeddable chat widget), so this is a plain constant rather than a
// second axios instance with auth interceptors — BotChat.tsx uses it
// directly via fetch() for the SSE stream, same pattern this file's sibling
// backend streaming call already used.
export const AI_MODULE_URL = import.meta.env.VITE_AI_MODULE_URL || 'http://localhost:3001';

// Create axios instance
export const axiosInstance = axios.create({
  baseURL: API_URL,
  // Required so the browser sends the HttpOnly refresh_token cookie (set by
  // /console/api/auth/login) on the refresh call below.
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor to add auth token
axiosInstance.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const token = localStorage.getItem('token');
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error: AxiosError) => {
    return Promise.reject(error);
  }
);

// FastAPI's `detail` is sometimes a plain string, sometimes a structured
// {code, message} object (e.g. account_not_active, saml_required, mfa_setup_required) —
// extract a displayable string either way instead of risking "[object Object]".
function extractDetailMessage(detail: unknown): string | null {
  if (!detail) return null;
  if (typeof detail === 'string') return detail;
  if (typeof detail === 'object' && detail !== null && 'message' in detail) {
    return String((detail as { message: unknown }).message);
  }
  return null;
}

// Access tokens expire after 15 minutes (JWT_ACCESS_TOKEN_EXPIRES on the backend).
// A 30-day refresh token lives in an HttpOnly cookie set by /auth/login, scoped to
// /console/api/auth/refresh. Without this, every 401 was treated as "session over"
// and the user got booted to /login every ~15 minutes even though a valid refresh
// token existed the whole time. This silently exchanges it for a new access token
// and retries the original request instead of logging the user out.
let isRefreshing = false;
let refreshQueue: Array<(token: string | null) => void> = [];

function queueRequest(): Promise<string | null> {
  return new Promise((resolve) => {
    refreshQueue.push(resolve);
  });
}

function flushQueue(token: string | null) {
  refreshQueue.forEach((resolve) => resolve(token));
  refreshQueue = [];
}

async function refreshAccessToken(): Promise<string | null> {
  try {
    const response = await axios.post(
      `${API_URL}/console/api/auth/refresh`,
      {},
      { withCredentials: true }
    );
    const newToken = response.data?.data?.access_token as string | undefined;
    if (!newToken) return null;
    localStorage.setItem('token', newToken);
    return newToken;
  } catch {
    return null;
  }
}

function forceLogout() {
  localStorage.removeItem('token');
  localStorage.removeItem('user');
  window.location.href = '/login';
  toast.error('Session expired. Please login again.');
}

// Response interceptor for error handling
axiosInstance.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    if (error.response) {
      const status = error.response.status;
      const data = error.response.data as any;
      const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean };
      const isLoginRequest = originalRequest?.url?.includes('/auth/login');
      const isRefreshRequest = originalRequest?.url?.includes('/auth/refresh');

      switch (status) {
        case 401:
          if (isLoginRequest) {
            // Wrong credentials on the login form itself — show the real reason,
            // don't treat it as an expired session for an already-anonymous user.
            toast.error(extractDetailMessage(data?.detail) || 'Invalid email or password');
            break;
          }

          if (isRefreshRequest || originalRequest?._retry) {
            // The refresh call itself failed, or we already retried once —
            // the refresh token is gone/invalid, so this really is session over.
            forceLogout();
            break;
          }

          if (!originalRequest) {
            forceLogout();
            break;
          }

          originalRequest._retry = true;

          if (isRefreshing) {
            // A refresh is already in flight — wait for it instead of firing
            // a second /auth/refresh (which would rotate the token and race).
            const token = await queueRequest();
            if (!token) {
              forceLogout();
              return Promise.reject(error);
            }
            originalRequest.headers = originalRequest.headers ?? {};
            originalRequest.headers.Authorization = `Bearer ${token}`;
            return axiosInstance(originalRequest);
          }

          isRefreshing = true;
          try {
            const newToken = await refreshAccessToken();
            isRefreshing = false;
            flushQueue(newToken);

            if (!newToken) {
              forceLogout();
              return Promise.reject(error);
            }

            originalRequest.headers = originalRequest.headers ?? {};
            originalRequest.headers.Authorization = `Bearer ${newToken}`;
            return axiosInstance(originalRequest);
          } catch (refreshError) {
            isRefreshing = false;
            flushQueue(null);
            forceLogout();
            return Promise.reject(refreshError);
          }
        case 403:
          toast.error(
            extractDetailMessage(data?.detail) || 'You do not have permission to perform this action.'
          );
          break;
        case 404:
          toast.error(extractDetailMessage(data?.detail) || 'Resource not found');
          break;
        case 422:
          // Validation error
          if (data?.detail && Array.isArray(data.detail)) {
            const errors = data.detail.map((err: any) => err.msg).join(', ');
            toast.error(`Validation error: ${errors}`);
          } else {
            toast.error(extractDetailMessage(data?.detail) || 'Validation error');
          }
          break;
        case 500:
          toast.error('Server error. Please try again later.');
          break;
        default:
          toast.error(extractDetailMessage(data?.detail) || 'An error occurred');
      }
    } else if (error.request) {
      toast.error('Network error. Please check your connection.');
    } else {
      toast.error('An unexpected error occurred');
    }

    return Promise.reject(error);
  }
);

export default axiosInstance;
