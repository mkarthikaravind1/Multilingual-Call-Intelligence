import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError } from '../api/errors'
import { useAuth } from '../auth/useAuth'
import { StatePanel } from '../components/StatePanel'
import { complaintRestService } from '../features/complaints/services/complaintRestService'
import { escalationRestService } from '../features/escalation/services/escalationRestService'
import { CallBrowser } from '../features/live-call/components/CallBrowser'
import { callRestService } from '../features/live-call/services/callRestService'

// One count on the dashboard, loaded on its own: one failing shows "—"
// in its tile and leaves the others.
type Count<T> = { data: T | null; error: string | null }

function useCount<T>(load: (() => Promise<T>) | null): Count<T> {
  const [count, setCount] = useState<Count<T>>({ data: null, error: null })
  // Loaded once per visit: the first render's loader is the one used.
  const loadRef = useRef(load)
  useEffect(() => {
    const run = loadRef.current
    if (!run) return
    let cancelled = false
    run()
      .then((data) => {
        if (!cancelled) setCount({ data, error: null })
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setCount({
            data: null,
            error: err instanceof ApiError ? err.message : 'Could not load this count.',
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [])
  return count
}

// Today as the call list's date filter takes it ("2026-11-21", local).
function todayParam(): string {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

function startOfTodaySeconds(): number {
  const now = new Date()
  return new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000
}

type TileProps = {
  label: string
  count: Count<unknown>
  value: number | undefined
  detail?: string
  // Where the tile leads; the count there matches the tile's number.
  to?: string
  highlight?: boolean
}

function Tile({ label, count, value, detail, to, highlight = false }: TileProps) {
  const className = [
    'dashboard-stat',
    to ? 'dashboard-stat--link' : '',
    highlight ? 'dashboard-stat--highlight' : '',
  ]
    .filter(Boolean)
    .join(' ')

  const body = (
    <>
      <span className="dashboard-stat__label">{label}</span>
      <strong title={count.error ?? undefined}>
        {count.data !== null ? (
          value
        ) : count.error ? (
          '—'
        ) : (
          <span className="spinner" aria-label="Loading" />
        )}
      </strong>
      {detail && count.data !== null && <span className="dashboard-stat__detail">{detail}</span>}
      {count.error && <span className="dashboard-stat__detail">Could not load</span>}
    </>
  )

  return to ? (
    <Link className={className} to={to}>
      {body}
    </Link>
  ) : (
    <div className={className}>{body}</div>
  )
}

export function DashboardPage() {
  const role = useAuth().session?.role
  const isSupervisor = role === 'SUPERVISOR'
  const isExecutive = role === 'ICR'
  // An admin reads the dashboard: counts and the finished calls, no way
  // into a call in progress, a complaint or an escalation.
  const isAdmin = role === 'ADMIN'
  const today = todayParam()

  // Each count only for the roles allowed to read it.
  const escalations = useCount(isSupervisor ? () => escalationRestService.getStats() : null)
  const liveCalls = useCount(isSupervisor ? () => callRestService.getLiveCalls(1, 0) : null)
  const complaints = useCount(
    isSupervisor || isExecutive ? () => complaintRestService.listQueue('open') : null,
  )
  const callStats = useCount(!isSupervisor ? () => callRestService.getCallStats() : null)
  const callsToday = useCount(() =>
    callRestService.listCalls(1, 0, { startedFrom: startOfTodaySeconds() }),
  )
  // Finished calls today whose summary found the customer unhappy.
  const negativeToday = useCount(() =>
    callRestService.listCalls(1, 0, { startedFrom: startOfTodaySeconds(), negativeTone: true }),
  )

  const followUps = complaints.data?.filter((c) => c.follow_up_required).length

  return (
    <section className="page-shell">
      <nav className="dashboard-stats" aria-label="What needs attention">
        {isSupervisor && (
          <Tile
            label="Open escalations"
            count={escalations}
            value={escalations.data?.unacknowledged}
            detail={
              escalations.data
                ? `${escalations.data.active} active · ${escalations.data.critical} critical`
                : undefined
            }
            to="/escalations?view=open"
            highlight={(escalations.data?.unacknowledged ?? 0) > 0}
          />
        )}

        {isSupervisor && (
          <Tile
            label="Live calls with an alert"
            count={liveCalls}
            value={liveCalls.data?.with_alerts}
            detail={
              liveCalls.data
                ? `${liveCalls.data.total} in progress · ${liveCalls.data.negative_tone} negative tone`
                : undefined
            }
            to="/live-calls?alerts=1"
            highlight={(liveCalls.data?.with_alerts ?? 0) > 0}
          />
        )}

        {(isExecutive || isAdmin) && (
          <Tile
            label="Calls in progress"
            count={callStats}
            value={callStats.data?.active}
            // An admin's list shows finished calls only, so no link there.
            to={isExecutive ? '/dashboard?status=active' : undefined}
          />
        )}

        {(isSupervisor || isExecutive) && (
          <Tile
            label="Follow-ups flagged"
            count={complaints}
            value={followUps}
            detail={complaints.data ? `of ${complaints.data.length} open complaints` : undefined}
            to="/complaints?follow_up=1"
            highlight={(followUps ?? 0) > 0}
          />
        )}

        <Tile
          label="Calls today"
          count={callsToday}
          value={callsToday.data?.total}
          to={`/dashboard?called_from=${today}`}
        />

        <Tile
          label="Negative-tone calls today"
          count={negativeToday}
          value={negativeToday.data?.total}
          detail="finished calls, from their summaries"
          to={`/dashboard?called_from=${today}&negative_tone=true`}
          highlight={(negativeToday.data?.total ?? 0) > 0}
        />

        {isAdmin && (
          <Tile
            label="Completed calls"
            count={callStats}
            value={callStats.data?.completed}
            to="/dashboard?status=completed"
          />
        )}
      </nav>

      <CallBrowser
        finishedCallsOnly={isAdmin}
        emptyState={
          <StatePanel
            title="No calls yet"
            description={
              isAdmin
                ? 'Calls appear here once executives take them.'
                : 'Start a call from Live Call or receive one through telephony to see it here.'
            }
            compact
          />
        }
      />
    </section>
  )
}
