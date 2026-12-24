'use client'

import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api'
import { useAuth } from '@/context/AuthContext'
import { DashboardLayout } from '@/components/DashboardLayout'
import ProtectedRoute from '@/components/ProtectedRoute'

interface UserRow {
  id: string
  email: string
  full_name: string
  role: string
  department: string | null
  phone_number: string | null
  is_active: boolean
}

const EMPTY = { full_name: '', email: '', password: '', department: '', phone_number: '', role: 'faculty' }
const FIELDS = [
  ['full_name', 'Name', 'text'],
  ['email', 'Email', 'email'],
  ['password', 'Password (8+ characters)', 'password'],
  ['department', 'Branch', 'text'],
  ['phone_number', 'Mobile number', 'tel'],
] as const

export default function UsersPage() {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const isAdmin = user?.role === 'admin'
  const [form, setForm] = useState(EMPTY)
  const [message, setMessage] = useState('')
  const [editId, setEditId] = useState('')
  const users = useQuery({
    queryKey: ['users'],
    queryFn: () => apiClient.get<UserRow[]>('/api/auth/users').then((r) => r.data),
    enabled: isAdmin,
  })

  async function submit(event: FormEvent) {
    event.preventDefault()
    setMessage('')
    try {
      if (editId) {
        // A blank password keeps the current one
        await apiClient.put(`/api/auth/users/${editId}`, { ...form, password: form.password || undefined })
      } else {
        await apiClient.post('/api/auth/register', form)
      }
      setForm(EMPTY)
      setEditId('')
      setMessage(editId ? 'Changes saved' : 'User added')
      await queryClient.invalidateQueries({ queryKey: ['users'] })
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setMessage(typeof detail === 'string' ? detail : 'Check the email and password')
    }
  }

  async function remove(target: UserRow) {
    if (!window.confirm(`Delete the account for ${target.full_name}?`)) return
    try {
      const { data } = await apiClient.delete<{ result: string }>(`/api/auth/users/${target.id}`)
      setMessage(
        data.result === 'deleted'
          ? 'User deleted'
          : 'This user has saved records, so the account was deactivated instead'
      )
      await queryClient.invalidateQueries({ queryKey: ['users'] })
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setMessage(typeof detail === 'string' ? detail : 'Could not delete the user')
    }
  }

  const input = 'w-full rounded-md border border-gray-300 px-3 py-2 text-sm'

  return (
    <ProtectedRoute>
      <DashboardLayout>
        {!isAdmin ? (
          <p className="text-sm text-gray-600">Only an admin can manage users.</p>
        ) : (
          <div className="space-y-6">
            <h1 className="text-2xl font-bold text-gray-900">Users and faculty</h1>
            <form onSubmit={submit} className="grid gap-3 rounded-lg border border-gray-200 bg-white p-4 sm:grid-cols-3">
              {FIELDS.map(([key, label, type]) => (
                <label key={key} className="text-sm text-gray-700">
                  {label}
                  <input
                    type={type}
                    required={key === 'full_name' || key === 'email' || !editId}
                    minLength={key === 'password' ? 8 : undefined}
                    autoComplete={key === 'password' ? 'new-password' : 'off'}
                    value={form[key]}
                    onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                    className={input}
                  />
                </label>
              ))}
              <label className="text-sm text-gray-700">
                Role
                <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} className={input}>
                  <option value="faculty">Faculty</option>
                  <option value="staff">Staff</option>
                  <option value="admin">Admin</option>
                </select>
              </label>
              <div className="sm:col-span-3">
                <button type="submit" className="rounded-md bg-primary-600 px-4 py-2 text-sm font-medium text-white">
                  {editId ? 'Save changes' : 'Add user'}
                </button>
                {editId && (
                  <button type="button" onClick={() => { setEditId(''); setForm(EMPTY) }} className="ml-3 text-sm text-gray-600">
                    Cancel
                  </button>
                )}
                <span className="ml-3 text-sm text-gray-600">{message}</span>
              </div>
            </form>
            {users.isError && <p className="text-sm text-red-600">Could not load users.</p>}
            <ul className="divide-y divide-gray-200 rounded-lg border border-gray-200 bg-white">
              {users.data?.map((u) => (
                <li key={u.id} className="flex items-center justify-between gap-3 px-4 py-3 text-sm">
                  <div>
                  <p className="font-medium text-gray-900">{u.full_name} · <span className="capitalize">{u.role}</span></p>
                  <p className="text-gray-500">{[u.email, u.department, u.phone_number].filter(Boolean).join(' · ')}</p>
                  </div>
                  <button
                    type="button"
                    className="ml-auto font-medium text-primary-600"
                    onClick={() => {
                      setEditId(u.id)
                      setMessage(`Editing ${u.full_name}`)
                      setForm({ full_name: u.full_name, email: u.email, password: '', role: u.role,
                        department: u.department ?? '', phone_number: u.phone_number ?? '' })
                      window.scrollTo({ top: 0 })
                    }}
                  >
                    Edit
                  </button>
                  {!u.is_active ? (
                    <span className="text-gray-400">Deactivated</span>
                  ) : u.id !== user?.id ? (
                    <button type="button" onClick={() => remove(u)} className="font-medium text-red-600">
                      Delete
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        )}
      </DashboardLayout>
    </ProtectedRoute>
  )
}
