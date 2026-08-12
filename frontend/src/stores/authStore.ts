import { create } from 'zustand';
import { User } from '@/types';
import { authService } from '@/services/authService';

interface AuthState {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  setUser: (user: User | null) => void;
  setToken: (token: string | null) => void;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  initAuth: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  token: null,
  isAuthenticated: false,
  isLoading: true,

  setUser: (user) => set({ user, isAuthenticated: !!user }),
  
  setToken: (token) => set({ token }),

  login: async (email, password) => {
    try {
      const response = await authService.login({ email, password });
      if (response.success && response.data) {
        const user: User = {
          id: response.data.account.id,
          email: response.data.account.email,
          name: response.data.account.name,
          role: response.data.tenants?.[0]?.role || 'user',
          tenant_id: response.data.tenants?.[0]?.tenant_id || '',
          created_at: new Date().toISOString(),
        };
        authService.saveToken(response.data.access_token);
        authService.saveUser(user);
        set({
          token: response.data.access_token,
          user,
          isAuthenticated: true,
        });
      } else {
        throw new Error('Login failed');
      }
    } catch (error) {
      throw error;
    }
  },

  logout: async () => {
    try {
      await authService.logout();
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      authService.removeToken();
      set({
        user: null,
        token: null,
        isAuthenticated: false,
      });
    }
  },

  initAuth: () => {
    const token = authService.getToken();
    const user = authService.getUser();
    set({
      token,
      user,
      isAuthenticated: !!(token && user),
      isLoading: false,
    });
  },
}));
