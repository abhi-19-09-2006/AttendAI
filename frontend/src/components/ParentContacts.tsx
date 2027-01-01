'use client'

import { useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api'
import type { ParentResponse } from '@/types'

const EMPTY = { first_name: '', last_name: '', relationship: 'mother', primary_phone: '+91', is_primary_contact: false }

export function ParentContacts({ studentId, parents }: { studentId: string; parents: ParentResponse[] }) {
  const queryClient = useQueryClient()
  // null: form closed, '': adding, otherwise the parent being edited
  const [editId, setEditId] = useState<string | null>(null)
  const [form, setForm] = useState(EMPTY)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  function open(parent?: ParentResponse) {
    setError('')
    setEditId(parent?.id ?? '')
    setForm(
      parent
        ? {
            first_name: parent.first_name,
            last_name: parent.last_name,
            relationship: parent.relationship,
            primary_phone: parent.primary_phone,
            is_primary_contact: parent.is_primary_contact,
          }
        : { ...EMPTY, is_primary_contact: parents.length === 0 }
    )
  }

  async function save(event: FormEvent) {
    event.preventDefault()
    const primary_phone = form.primary_phone.replace(/[\s-]/g, '')
    if (!/^\+\d{10,15}$/.test(primary_phone)) {
      setError('Enter the phone with country code, e.g. +91 followed by 10 digits')
      return
    }
    setSaving(true)
    setError('')
    try {
      const values = { ...form, primary_phone }
      if (editId) await apiClient.put(`/api/parents/${editId}`, values)
      else await apiClient.post('/api/parents', { ...values, student_id: studentId })
      // Only one contact can be primary, as calls go to that one
      if (form.is_primary_contact) {
        for (const other of parents.filter((p) => p.id !== editId && p.is_primary_contact)) {
          await apiClient.put(`/api/parents/${other.id}`, { is_primary_contact: false })
        }
      }
      await queryClient.invalidateQueries()
      setEditId(null)
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(typeof detail === 'string' ? detail : 'Could not save the contact')
    } finally {
      setSaving(false)
    }
  }

  const input = 'w-full rounded-md border border-gray-300 px-3 py-2 text-sm'

  return (
    <div className="text-sm">
      {parents.length === 0 && <p className="text-gray-500">No contacts recorded.</p>}
      <ul className="space-y-4">
        {parents.map((p) => (
          <li key={p.id} className="flex items-start justify-between gap-2">
            <div>
              <p className="font-medium text-gray-900">
                {p.first_name} {p.last_name}{' '}
                <span className="text-xs uppercase text-gray-500">({p.relationship})</span>
              </p>
              <p className="font-mono text-xs text-gray-600">{p.primary_phone}</p>
              {p.is_primary_contact && <p className="text-xs text-primary-600">Primary contact</p>}
            </div>
            <button type="button" onClick={() => open(p)} className="font-medium text-primary-600">Edit</button>
          </li>
        ))}
      </ul>

      {editId === null ? (
        <button type="button" onClick={() => open()} className="mt-3 font-medium text-primary-600">
          + Add parent
        </button>
      ) : (
        <form onSubmit={save} className="mt-4 space-y-2 border-t pt-3">
          {(['first_name', 'last_name', 'primary_phone'] as const).map((key) => (
            <input
              key={key}
              required
              aria-label={key.replace('_', ' ')}
              placeholder={key.replace('_', ' ')}
              value={form[key]}
              onChange={(e) => setForm({ ...form, [key]: e.target.value })}
              className={input}
            />
          ))}
          <select
            aria-label="relationship"
            value={form.relationship}
            onChange={(e) => setForm({ ...form, relationship: e.target.value })}
            className={input}
          >
            <option value="mother">Mother</option>
            <option value="father">Father</option>
            <option value="guardian">Guardian</option>
            {!['mother', 'father', 'guardian'].includes(form.relationship) && (
              <option value={form.relationship}>{form.relationship}</option>
            )}
          </select>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.is_primary_contact}
              onChange={(e) => setForm({ ...form, is_primary_contact: e.target.checked })}
            />
            Primary contact (receives the calls)
          </label>
          {error && <p className="text-red-600">{error}</p>}
          <button type="submit" disabled={saving} className="rounded-md bg-primary-600 px-3 py-1.5 font-medium text-white disabled:opacity-50">
            {saving ? 'Saving…' : 'Save'}
          </button>
          <button type="button" onClick={() => setEditId(null)} className="ml-3 text-gray-600">Cancel</button>
        </form>
      )}
    </div>
  )
}
