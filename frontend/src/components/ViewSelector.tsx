'use client'

import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import apiClient from '@/lib/api'
import { useAuth } from '@/context/AuthContext'

interface Account {
  id: string
  full_name: string
  role: string
  department: string | null
}

export function ViewSelector() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const [selected, setSelected] = useState('')
  useEffect(() => setSelected(localStorage.getItem('view_user') ?? ''), [])
  const { data } = useQuery({
    queryKey: ['users'],
    queryFn: () => apiClient.get<Account[]>('/api/auth/users').then((r) => r.data),
    enabled: isAdmin,
  })
  if (!isAdmin) return null

  function choose(id: string) {
    if (id) localStorage.setItem('view_user', id)
    else localStorage.removeItem('view_user')
    // Reload so nothing cached from the previous account stays on screen
    window.location.reload()
  }

  return (
    <label className="mb-4 flex flex-wrap items-center gap-2 text-sm text-gray-700">
      Showing data of
      <select value={selected} onChange={(e) => choose(e.target.value)} className="rounded-md border border-gray-300 px-3 py-2">
        <option value="">Everyone</option>
        {data?.filter((a) => a.role !== 'admin').map((a) => (
          <option key={a.id} value={a.id}>
            {[a.full_name, a.department, a.role].filter(Boolean).join(' · ')}
          </option>
        ))}
      </select>
    </label>
  )
}
