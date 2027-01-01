'use client'
import { BranchSelect } from '@/components/BranchSelect'

import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api'
import { DashboardLayout } from '@/components/DashboardLayout'
import ProtectedRoute from '@/components/ProtectedRoute'
import { CallParentButton } from '@/components/CallParentButton'
import type { AttendanceResponse, AttendanceStatus, StudentResponse } from '@/types'

const STATUSES = ['present', 'absent', 'late', 'excused'] as AttendanceStatus[]

function today() {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().split('T')[0]
}

async function fetchAll<T>(url: string, params: object = {}): Promise<T[]> {
  const rows: T[] = []
  for (let skip = 0; ; skip += 100) {
    const { data } = await apiClient.get<T[]>(url, { params: { ...params, skip, limit: 100 } })
    rows.push(...data)
    if (data.length < 100) return rows
  }
}

export default function AttendancePage() {
  const queryClient = useQueryClient()
  const [date, setDate] = useState(today)
  const [grade, setGrade] = useState('')
  const [branch, setBranch] = useState('')
  const [search, setSearch] = useState('')
  const [changes, setChanges] = useState<Record<string, AttendanceStatus>>({})
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')

  const students = useQuery({
    queryKey: ['students', 'all'],
    queryFn: () => fetchAll<StudentResponse>('/api/students'),
  })
  const records = useQuery({
    queryKey: ['attendance', 'day', date],
    queryFn: () => fetchAll<AttendanceResponse>('/api/attendance', { date_from: date, date_to: date }),
  })

  const saved = new Map((records.data ?? []).filter((r) => !r.period).map((r) => [r.student_id, r]))
  const all = (students.data ?? []).filter((s) => s.is_active)
  const grades = Array.from(new Set(all.map((s) => s.grade_level))).sort((a, b) => a - b)
  const shown = all.filter(
    (s) =>
      (!grade || String(s.grade_level) === grade) &&
      (!branch || s.department?.toUpperCase() === branch) &&
      `${s.first_name} ${s.last_name} ${s.student_id}`.toLowerCase().includes(search.toLowerCase())
  )
  const statusOf = (id: string) => changes[id] ?? saved.get(id)?.status
  const count = (status: AttendanceStatus) => shown.filter((s) => statusOf(s.id) === status).length
  const pending = Object.keys(changes).length

  function markRestPresent() {
    const next = { ...changes }
    shown.forEach((s) => {
      if (!statusOf(s.id)) next[s.id] = 'present' as AttendanceStatus
    })
    setChanges(next)
  }

  async function save() {
    setSaving(true)
    setMessage('')
    try {
      await apiClient.put('/api/attendance/day', {
        records: Object.entries(changes).map(([student_id, status]) => ({ student_id, status, date })),
      })
      await queryClient.invalidateQueries()
      setChanges({})
      setMessage('Attendance saved')
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setMessage(typeof detail === 'string' ? detail : 'Could not save attendance')
    } finally {
      setSaving(false)
    }
  }

  const input = 'rounded-md border border-gray-300 px-3 py-2 text-sm'

  return (
    <ProtectedRoute>
      <DashboardLayout>
        <div className="space-y-4">
          <h1 className="text-2xl font-bold text-gray-900">Mark attendance</h1>

          <div className="flex flex-wrap gap-2">
            <input
              type="date"
              aria-label="Date"
              value={date}
              max={today()}
              onChange={(e) => {
                if (pending && !window.confirm('Discard unsaved changes?')) return
                setChanges({})
                setMessage('')
                setDate(e.target.value)
              }}
              className={input}
            />
            <BranchSelect value={branch} onChange={setBranch} />
            <select aria-label="Grade" value={grade} onChange={(e) => setGrade(e.target.value)} className={input}>
              <option value="">All grades</option>
              {grades.map((g) => (
                <option key={g} value={g}>Grade {g}</option>
              ))}
            </select>
            <input placeholder="Search name or ID" value={search} onChange={(e) => setSearch(e.target.value)} className={input} />
            <button type="button" onClick={markRestPresent} className={input}>Mark unmarked as present</button>
            <button
              type="button"
              onClick={save}
              disabled={!pending || saving}
              className="rounded-md bg-primary-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {saving ? 'Saving…' : `Save (${pending})`}
            </button>
          </div>

          <p className="text-sm text-gray-600">
            {shown.length} students · {count('present' as AttendanceStatus)} present · {count('absent' as AttendanceStatus)} absent
            {message && ` · ${message}`}
          </p>

          {students.isLoading || records.isLoading ? (
            <p className="text-sm text-gray-500">Loading…</p>
          ) : students.isError || records.isError ? (
            <p className="text-sm text-red-600">Could not load attendance.</p>
          ) : shown.length === 0 ? (
            <p className="text-sm text-gray-500">No students found. Add them on the Students page.</p>
          ) : (
            <ul className="divide-y divide-gray-200 rounded-lg border border-gray-200 bg-white">
              {shown.map((s) => {
                const record = saved.get(s.id)
                const name = `${s.first_name} ${s.last_name}`
                return (
                  <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                    <div>
                      <p className="text-sm font-medium text-gray-900">{name}</p>
                      <p className="text-xs text-gray-500">{s.student_id} · Grade {s.grade_level}{s.department && ` · ${s.department}`}</p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {STATUSES.map((status) => (
                        <button
                          key={status}
                          type="button"
                          aria-pressed={statusOf(s.id) === status}
                          onClick={() => setChanges({ ...changes, [s.id]: status })}
                          className={`rounded-md border px-3 py-1 text-sm capitalize ${
                            statusOf(s.id) === status
                              ? 'border-primary-600 bg-primary-600 text-white'
                              : 'border-gray-300 text-gray-700'
                          }`}
                        >
                          {status}
                        </button>
                      ))}
                      {record?.status === 'absent' && !changes[s.id] && (
                        <CallParentButton absentee={{ attendance_id: record.id, student_id: s.id, student_name: name }} />
                      )}
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </DashboardLayout>
    </ProtectedRoute>
  )
}
