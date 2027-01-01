'use client'

import { useState, type ChangeEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/api'

const TEMPLATE =
  'student_id,first_name,last_name,date_of_birth,grade_level,department,parent_first_name,parent_last_name,parent_relationship,parent_phone\n'

export function ImportStudents() {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState('')
  const [branch, setBranch] = useState('')

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setBusy(true)
    setResult('')
    try {
      const { data } = await apiClient.post('/api/students/import', {
        csv: await file.text(),
        branch: branch.trim().toUpperCase() || undefined,
      })
      await queryClient.invalidateQueries()
      setResult(
        [`Added ${data.students_added} students and ${data.parents_added} parents`, ...data.errors].join('\n')
      )
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setResult(typeof detail === 'string' ? detail : 'Import failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="text-right text-sm">
      <input
        aria-label="Import into branch"
        placeholder="Branch for import"
        value={branch}
        onChange={(e) => setBranch(e.target.value)}
        className="mr-3 w-40 rounded-md border border-gray-300 px-2 py-1"
      />
      <a
        href={`data:text/csv;charset=utf-8,${encodeURIComponent(TEMPLATE)}`}
        download="students-template.csv"
        className="mr-3 text-gray-500 underline"
      >
        Template
      </a>
      <label className="cursor-pointer font-medium text-primary-600">
        {busy ? 'Importing…' : 'Import CSV'}
        <input type="file" accept=".csv" onChange={upload} disabled={busy} className="sr-only" />
      </label>
      {result && <p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-line text-gray-600">{result}</p>}
    </div>
  )
}
