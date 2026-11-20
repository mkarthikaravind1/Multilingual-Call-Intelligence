// Keyboard shortcuts on the live call screen.

export type LiveShortcut = 'hold' | 'accept' | 'skip' | 'newest' | 'help'

export type ShortcutKeyEvent = {
  key: string
  ctrlKey: boolean
  altKey: boolean
  metaKey: boolean
  repeat: boolean
  defaultPrevented: boolean
}

// What the focused element is, as far as shortcuts care.
export type ShortcutTarget = {
  tagName: string
  isContentEditable: boolean
}

export const SHORTCUT_KEYS: { keys: string; action: string }[] = [
  { keys: 'H', action: 'Hold or resume the call' },
  { keys: 'A', action: 'Accept the top suggested question' },
  { keys: 'S', action: 'Skip the top suggested question' },
  { keys: 'Home', action: 'Jump to the newest line' },
  { keys: '?', action: 'Show or hide this list' },
]

const TYPING_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT'])

// The shortcut a key press means, or null when it means none: while typing,
// with Ctrl/Alt/Cmd held (so the browser's own Ctrl+A, Ctrl+S keep working),
// on a held-down key's repeats (holding H must not flip hold back and
// forth), or when something else already handled the key.
export function shortcutFor(
  event: ShortcutKeyEvent,
  target: ShortcutTarget | null,
): LiveShortcut | null {
  if (event.defaultPrevented || event.repeat) return null
  if (event.ctrlKey || event.altKey || event.metaKey) return null
  if (target && (TYPING_TAGS.has(target.tagName.toUpperCase()) || target.isContentEditable)) {
    return null
  }
  switch (event.key) {
    case 'h':
    case 'H':
      return 'hold'
    case 'a':
    case 'A':
      return 'accept'
    case 's':
    case 'S':
      return 'skip'
    case 'Home':
      return 'newest'
    case '?':
      return 'help'
    default:
      return null
  }
}
