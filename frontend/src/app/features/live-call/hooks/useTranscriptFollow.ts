import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react'

// How close to the top (px) still counts as "at the top".
const TOP_SLACK_PX = 8

type Anchor = {
  utteranceId: string
  // The line's distance below the top of the visible area when last seen.
  offset: number
}

export interface TranscriptFollow {
  onScroll: () => void
  // Lines that arrived above the reader since they scrolled away from the top.
  unseenCount: number
  jumpToLatest: () => void
}

// Keeps a newest-first transcript readable while it grows at the top.
// - At the top, the reader just sees each new line appear (nothing to do).
// - Scrolled down to read older lines, the line they are reading stays where
//   it is on screen as new lines are added above it, and unseenCount says how
//   many arrived meanwhile.
// `listRef` is the scrolling list; `rowIds` is the displayed order, and
// each row carries data-utterance-id.
export function useTranscriptFollow(
  listRef: RefObject<HTMLDivElement | null>,
  rowIds: string[],
  enabled: boolean,
): TranscriptFollow {
  const anchorRef = useRef<Anchor | null>(null)

  const [isAtTop, setIsAtTop] = useState(true)
  // The newest line on screen when the reader left the top.
  const [lastSeenTopId, setLastSeenTopId] = useState<string | null>(null)

  const topId = rowIds[0] ?? null

  const onScroll = useCallback(() => {
    const list = listRef.current
    if (!list || !enabled) return

    const atTop = list.scrollTop <= TOP_SLACK_PX
    if (atTop !== isAtTop) {
      setIsAtTop(atTop)
      if (!atTop) {
        setLastSeenTopId(topId)
      }
    }

    if (atTop) {
      anchorRef.current = null
      return
    }

    // Remember the first line still (partly) visible, and where it sits.
    const rows = list.querySelectorAll<HTMLElement>('[data-utterance-id]')
    for (const row of rows) {
      if (row.offsetTop + row.offsetHeight > list.scrollTop) {
        anchorRef.current = {
          utteranceId: row.dataset.utteranceId ?? '',
          offset: row.offsetTop - list.scrollTop,
        }
        break
      }
    }
  }, [enabled, isAtTop, listRef, topId])

  // After new lines render above the reader, scroll by exactly the height
  // they added so the line being read does not move. Done by hand rather
  // than with the browser's scroll anchoring, which Safari lacks.
  useLayoutEffect(() => {
    const list = listRef.current
    const anchor = anchorRef.current
    if (!enabled || isAtTop || !list || !anchor) return

    const row = list.querySelector<HTMLElement>(
      `[data-utterance-id="${CSS.escape(anchor.utteranceId)}"]`,
    )
    if (row) {
      list.scrollTop = row.offsetTop - anchor.offset
    }
  }, [rowIds, enabled, isAtTop, listRef])

  // Instant, not smooth: a line arriving mid-animation would re-anchor the
  // view and stop it short of the top.
  const jumpToLatest = useCallback(() => {
    const list = listRef.current
    if (!list) return
    anchorRef.current = null
    list.scrollTop = 0
    setIsAtTop(true)
  }, [listRef])

  let unseenCount = 0
  if (enabled && !isAtTop) {
    const index = lastSeenTopId === null ? -1 : rowIds.indexOf(lastSeenTopId)
    // Not found: the line seen last has dropped out of the visible history.
    unseenCount = index === -1 ? (lastSeenTopId === null ? 0 : rowIds.length) : index
  }

  return { onScroll, unseenCount, jumpToLatest }
}
