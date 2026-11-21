import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react'

import { unseenBelow, type LiveOrder } from '../liveOrder'

// How close to the newest end (px) still counts as "at" it.
const EDGE_SLACK_PX = 8

type Anchor = {
  utteranceId: string
  // The line's distance below the top of the visible area when last seen.
  offset: number
}

export interface TranscriptFollow {
  onScroll: () => void
  // Lines that arrived at the newest end since the reader scrolled away.
  unseenCount: number
  jumpToLatest: () => void
}

type FollowState = {
  // The order these values belong to; a new order starts at the newest end.
  order: LiveOrder
  // Whether the reader is at the newest end: the top (newest first) or the
  // bottom (oldest first).
  atNewest: boolean
  // The newest line on screen when the reader left that end.
  lastSeenNewestId: string | null
}

// Keeps the live transcript readable while it grows.
// Newest first (it grows at the top):
// - At the top, the reader just sees each new line appear (nothing to do).
// - Scrolled down to read older lines, the line they are reading stays where
//   it is on screen as new lines are added above it.
// Oldest first (it grows at the bottom, like a chat):
// - At the bottom, the list follows each new line down.
// - Scrolled up, new lines below do not move anything; lines added above
//   ("Show earlier lines") keep the line being read in place.
// Either way unseenCount says how many lines arrived meanwhile.
// `listRef` is the scrolling list; `rowIds` is the displayed order, and
// each row carries data-utterance-id.
export function useTranscriptFollow(
  listRef: RefObject<HTMLDivElement | null>,
  rowIds: string[],
  enabled: boolean,
  order: LiveOrder = 'newest-first',
): TranscriptFollow {
  const anchorRef = useRef<Anchor | null>(null)
  // The order the list was last laid out in, to land on the newest line
  // when it changes (and when the list first appears).
  const laidOutOrderRef = useRef<LiveOrder | null>(null)

  const [state, setState] = useState<FollowState>({
    order,
    atNewest: true,
    lastSeenNewestId: null,
  })
  // Adjusting state during render: React's pattern for reacting to a prop.
  if (state.order !== order) {
    setState({ order, atNewest: true, lastSeenNewestId: null })
  }
  const atNewest = state.order === order ? state.atNewest : true

  const newestOnScreenId =
    (order === 'newest-first' ? rowIds[0] : rowIds[rowIds.length - 1]) ?? null

  const onScroll = useCallback(() => {
    const list = listRef.current
    if (!list || !enabled) return

    const atEdge =
      order === 'newest-first'
        ? list.scrollTop <= EDGE_SLACK_PX
        : list.scrollHeight - list.scrollTop - list.clientHeight <= EDGE_SLACK_PX
    if (atEdge !== atNewest) {
      setState((current) => ({
        order: current.order,
        atNewest: atEdge,
        lastSeenNewestId: atEdge ? current.lastSeenNewestId : newestOnScreenId,
      }))
    }

    if (atEdge) {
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
  }, [atNewest, enabled, listRef, newestOnScreenId, order])

  // After the rows change: at the newest end of an oldest-first list, follow
  // the new line down; away from it, scroll by exactly the height added
  // above so the line being read does not move. Done by hand rather than
  // with the browser's scroll anchoring, which Safari lacks.
  useLayoutEffect(() => {
    const list = listRef.current
    if (!enabled || !list) return

    if (laidOutOrderRef.current !== order) {
      laidOutOrderRef.current = order
      anchorRef.current = null
      list.scrollTop = order === 'newest-first' ? 0 : list.scrollHeight
      return
    }

    if (atNewest) {
      if (order === 'oldest-first') list.scrollTop = list.scrollHeight
      return
    }

    const anchor = anchorRef.current
    if (!anchor) return
    const row = list.querySelector<HTMLElement>(
      `[data-utterance-id="${CSS.escape(anchor.utteranceId)}"]`,
    )
    if (row) {
      list.scrollTop = row.offsetTop - anchor.offset
    }
  }, [rowIds, enabled, atNewest, listRef, order])

  // Instant, not smooth: a line arriving mid-animation would re-anchor the
  // view and stop it short of the newest line.
  const jumpToLatest = useCallback(() => {
    const list = listRef.current
    if (!list) return
    anchorRef.current = null
    list.scrollTop = order === 'newest-first' ? 0 : list.scrollHeight
    setState((current) => ({ ...current, atNewest: true }))
  }, [listRef, order])

  let unseenCount = 0
  if (enabled && !atNewest) {
    const lastSeen = state.lastSeenNewestId
    if (order === 'newest-first') {
      const index = lastSeen === null ? -1 : rowIds.indexOf(lastSeen)
      // Not found: the line seen last has dropped out of the visible history.
      unseenCount = index === -1 ? (lastSeen === null ? 0 : rowIds.length) : index
    } else {
      unseenCount = unseenBelow(rowIds, lastSeen)
    }
  }

  return { onScroll, unseenCount, jumpToLatest }
}
