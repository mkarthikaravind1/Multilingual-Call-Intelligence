import { useCallback, useEffect, useRef, useState } from 'react'

import { shortcutFor, type LiveShortcut } from '../liveShortcuts'

// Single-key shortcuts clash with screen readers' own keys, so they can be
// turned off (WCAG 2.1.4). Remembered per browser; storage may be blocked.
const SETTING_KEY = 'live-call-shortcuts-enabled'

function readSetting(): boolean {
  try {
    return window.localStorage.getItem(SETTING_KEY) !== 'false'
  } catch {
    return true
  }
}

export function useShortcutSetting(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabledState] = useState(readSetting)
  const setEnabled = useCallback((value: boolean) => {
    setEnabledState(value)
    try {
      window.localStorage.setItem(SETTING_KEY, String(value))
    } catch {
      // Not remembered; the switch still works for this visit.
    }
  }, [])
  return [enabled, setEnabled]
}

// Calls `onShortcut` for each shortcut pressed while `enabled`. The key's
// default (Home scrolling the page) is prevented only when it was used.
export function useLiveShortcuts(
  onShortcut: (shortcut: LiveShortcut) => void,
  enabled: boolean,
) {
  // The latest handler, so the listener is not re-added on every render.
  const handlerRef = useRef(onShortcut)
  useEffect(() => {
    handlerRef.current = onShortcut
  })

  useEffect(() => {
    if (!enabled) return
    const handleKeyDown = (event: KeyboardEvent) => {
      const focused = document.activeElement as HTMLElement | null
      const shortcut = shortcutFor(
        event,
        focused ? { tagName: focused.tagName, isContentEditable: focused.isContentEditable } : null,
      )
      if (shortcut === null) return
      event.preventDefault()
      handlerRef.current(shortcut)
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [enabled])
}
