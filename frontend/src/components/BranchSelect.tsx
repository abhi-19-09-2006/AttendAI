'use client'

import { useQuery } from '@tanstack/react-query'
import apiClient from '@/lib/api'

export function BranchSelect({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const { data } = useQuery({
    queryKey: ['students', 'departments'],
    queryFn: () => apiClient.get<string[]>('/api/students/departments').then((r) => r.data),
  })

  return (
    <select
      aria-label="Branch"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="rounded-md border border-gray-300 px-3 py-2 text-sm"
    >
      <option value="">All branches</option>
      {data?.map((name) => (
        <option key={name} value={name}>{name}</option>
      ))}
    </select>
  )
}
