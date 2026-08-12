import axiosInstance from '@/lib/axios';
import { AuthResponse, LoginRequest, RegisterRequest, RegisterResponse, User } from '@/types';

export const authService = {
  async login(credentials: LoginRequest): Promise<AuthResponse> {
    const response = await axiosInstance.post<AuthResponse>('/console/api/auth/login', {
      email: credentials.email,
      password: credentials.password,
    });
    return response.data;
  },

  async register(data: RegisterRequest): Promise<RegisterResponse> {
    const response = await axiosInstance.post<RegisterResponse>('/console/api/auth/register', {
      email: data.email,
      password: data.password,
      name: data.name,
    });
    return response.data;
  },

  async getCurrentUser(): Promise<User> {
    const response = await axiosInstance.get<any>('/console/api/auth/me');
    // Transform backend response to frontend User type
    if (response.data?.success && response.data?.data?.account) {
      const account = response.data.data.account;
      const tenants = response.data.data.tenants || [];
      return {
        id: account.id,
        email: account.email,
        name: account.name,
        role: tenants[0]?.role || 'user',
        tenant_id: tenants[0]?.tenant_id || '',
        created_at: account.created_at || new Date().toISOString(),
      };
    }
    throw new Error('Invalid response format');
  },

  async logout(): Promise<void> {
    await axiosInstance.post('/console/api/auth/logout');
  },

  saveToken(token: string): void {
    localStorage.setItem('token', token);
  },

  getToken(): string | null {
    return localStorage.getItem('token');
  },

  removeToken(): void {
    localStorage.removeItem('token');
    localStorage.removeItem('user');
  },

  saveUser(user: User): void {
    localStorage.setItem('user', JSON.stringify(user));
  },

  getUser(): User | null {
    const userStr = localStorage.getItem('user');
    return userStr ? JSON.parse(userStr) : null;
  },
};
