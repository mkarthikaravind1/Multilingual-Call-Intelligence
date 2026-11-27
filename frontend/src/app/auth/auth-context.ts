import { createContext } from 'react'

import type { AuthSessionState } from './session'

export interface AuthContextValue {
  session: AuthSessionState | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (email: string, password: string) => Promise<void>
  // Signs out here and on the server (every token the user holds ends).
  logout: () => void
  // Renews the access token; see useKeepSessionAlive.
  refreshSession: () => Promise<void>
  clearUnauthorized: () => void
  statusMessage: string | null
}

export const AuthContext = createContext<AuthContextValue | undefined>(undefined)
