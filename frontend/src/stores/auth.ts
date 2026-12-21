import { create } from './createStore'
import type { User } from '@/types'
import { fetchCurrentUser } from '@/api/auth'
import { tokenStore } from '@/api/client'

interface AuthState {
  user: User | null
  loading: boolean
  setUser: (user: User | null) => void
  restore: () => Promise<void>
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  loading: true,
  setUser: (user) => set({ user, loading: false }),
  restore: async () => {
    if (!tokenStore.get()) {
      set({ user: null, loading: false })
      return
    }
    try {
      const user = await fetchCurrentUser()
      set({ user, loading: false })
    } catch {
      tokenStore.clear()
      set({ user: null, loading: false })
    }
  },
}))
