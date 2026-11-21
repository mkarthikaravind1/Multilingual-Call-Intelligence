// The order of the live transcript: newest line on top (the default) or
// oldest first, like a chat, with the newest line at the bottom.

export type LiveOrder = 'newest-first' | 'oldest-first'

export const LIVE_ORDER_LABELS: Record<LiveOrder, string> = {
  'newest-first': 'Newest first',
  'oldest-first': 'Oldest first',
}

// Remembered per browser; storage may be unavailable (private windows).
const ORDER_KEY = 'live-transcript-order'

export function storedLiveOrder(): LiveOrder {
  try {
    return window.localStorage.getItem(ORDER_KEY) === 'oldest-first'
      ? 'oldest-first'
      : 'newest-first'
  } catch {
    return 'newest-first'
  }
}

export function storeLiveOrder(order: LiveOrder) {
  try {
    window.localStorage.setItem(ORDER_KEY, order)
  } catch {
    // Not remembered; the choice still applies now.
  }
}

export type LiveRows<T> = {
  // In display order, top to bottom.
  rows: T[]
  // Earlier lines left out by the cap ("Show N earlier lines").
  hiddenCount: number
}

// The rows to show, from lines in spoken order (oldest first). Both orders
// keep the most recent `cap` lines; only where they sit differs.
export function liveRows<T>(
  spoken: readonly T[],
  order: LiveOrder,
  cap: number,
  showAll: boolean,
): LiveRows<T> {
  const hiddenCount = showAll ? 0 : Math.max(0, spoken.length - cap)
  const recent = spoken.slice(hiddenCount)
  return {
    rows: order === 'newest-first' ? [...recent].reverse() : recent,
    hiddenCount,
  }
}

// Oldest first: lines that arrived below the reader since they scrolled up
// from the bottom. `lastSeenBottomId` is the newest line on screen when
// they left; not found (it dropped out of the shown rows) counts every row.
export function unseenBelow(rowIds: readonly string[], lastSeenBottomId: string | null): number {
  if (lastSeenBottomId === null) return 0
  const index = rowIds.indexOf(lastSeenBottomId)
  return index === -1 ? rowIds.length : rowIds.length - 1 - index
}
