/** Context для управления аутентификацией */

import { createContext, useContext } from 'react';
import type { LegalAcceptancePayload, RegistrationPayload, User } from '../types/api';

export interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  unauthenticatedReason: 'session_expired' | null;
  isMaintenanceMode: boolean;
  maintenanceMessage: string | null;
  login: (email: string, password: string) => Promise<void>;
  loginWithToken: (accessToken: string, refreshToken?: string | null) => Promise<User>;
  register: (data: RegistrationPayload) => Promise<void>;
  acceptLegalDocuments: (data: LegalAcceptancePayload) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  clearMaintenanceMode: () => void;
}

export const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
};
