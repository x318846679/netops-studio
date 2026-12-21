/** 极简外部状态容器（避免额外依赖，后续可替换为 zustand）。 */
import { useSyncExternalStore } from 'react'

type Listener = () => void

export function create<T extends object>(
  initializer: (set: (partial: Partial<T>) => void, get: () => T) => T,
) {
  let state: T
  const listeners = new Set<Listener>()

  const set = (partial: Partial<T>) => {
    state = { ...state, ...partial }
    listeners.forEach((listener) => listener())
  }
  const get = () => state

  state = initializer(set, get)

  function useStore<S>(selector: (state: T) => S): S {
    return useSyncExternalStore(
      (listener) => {
        listeners.add(listener)
        return () => listeners.delete(listener)
      },
      () => selector(state),
      () => selector(state),
    )
  }

  useStore.getState = get
  useStore.setState = set
  return useStore
}
