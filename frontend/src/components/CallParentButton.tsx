'use client'

import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api'
import type { CallResponse, ParentResponse } from '@/types'

interface Props {
  absentee: { attendance_id: string; student_id: string; student_name: string }
}

export function CallParentButton({ absentee }: Props) {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ first_name: '', last_name: '', primary_phone: '+91', relationship: 'mother' })

  async function addParent() {
    if (!form.first_name || !form.last_name || !/^\+\d{10,15}$/.test(form.primary_phone)) {
      setError('Enter the name and phone with country code')
      return
    }
    setError('')
    try {
      await apiClient.post('/api/parents', { ...form, student_id: absentee.student_id, is_primary_contact: true })
      setAdding(false)
      await call()
    } catch {
      setError('Could not save the parent')
    }
  }

  async function call() {
    setBusy(true)
    setError('')
    try {
      const { data: parents } = await apiClient.get<ParentResponse[]>('/api/parents', {
        params: { student_id: absentee.student_id },
      })
      const parent = parents.find((p) => p.is_primary_contact) ?? parents[0]
      if (!parent) {
        setAdding(true)
        return
      }
      const name = `${parent.first_name} ${parent.last_name}`
      if (!window.confirm(`Call ${name} now about ${absentee.student_name}'s absence?`)) return

      await apiClient.post<CallResponse>('/api/calls', {
        student_id: absentee.student_id,
        parent_id: parent.id,
        attendance_id: absentee.attendance_id,
        phone_number_called: parent.primary_phone,
      })
      await queryClient.invalidateQueries()
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(typeof detail === 'string' ? detail : 'Could not start the call')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="text-right">
      <button
        type="button"
        onClick={call}
        disabled={busy}
        className="text-sm font-medium text-primary-600 hover:text-primary-700 disabled:opacity-50"
      >
        {busy ? 'Working…' : 'Call parent'}
      </button>
      {adding && (
        <div className="mt-2 flex flex-wrap justify-end gap-2">
          {(['first_name', 'last_name', 'primary_phone'] as const).map((key) => (
            <input
              key={key}
              aria-label={key.replace('_', ' ')}
              placeholder={key.replace('_', ' ')}
              value={form[key]}
              onChange={(e) => setForm({ ...form, [key]: e.target.value })}
              className="w-36 rounded-md border border-gray-300 px-2 py-1 text-sm"
            />
          ))}
          <select
            aria-label="relationship"
            value={form.relationship}
            onChange={(e) => setForm({ ...form, relationship: e.target.value })}
            className="rounded-md border border-gray-300 px-2 py-1 text-sm"
          >
            <option value="mother">Mother</option>
            <option value="father">Father</option>
            <option value="guardian">Guardian</option>
          </select>
          <button type="button" onClick={addParent} className="text-sm font-medium text-primary-600">Save parent</button>
        </div>
      )}
      {error && <p className="text-xs text-red-600">{error}</p>}
    </div>
  )
}
