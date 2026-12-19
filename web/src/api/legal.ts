// 법적 검토·증거 API (db 모드 전용)
import { apiFetch, apiJson } from './http'
import type { Candidate, EvidenceFile, ReviewStatus } from '../types'

export function getCandidate(id: number): Promise<Candidate> {
  return apiJson<Candidate>(`/legal/candidates/${id}`)
}

export function updateCandidate(
  id: number,
  body: { status?: ReviewStatus; reviewer_note?: string | null },
): Promise<Candidate> {
  return apiJson<Candidate>(`/legal/candidates/${id}`, { method: 'PATCH', body: JSON.stringify(body) })
}

export function requestCapture(id: number): Promise<{ queued: boolean; evidence_status: string }> {
  return apiJson(`/legal/candidates/${id}/capture`, { method: 'POST' })
}

export async function uploadEvidence(id: number, file: File, note: string): Promise<EvidenceFile> {
  const form = new FormData()
  form.append('file', file)
  if (note.trim()) form.append('note', note.trim())
  const res = await apiFetch(`/legal/candidates/${id}/files`, { method: 'POST', body: form })
  return (await res.json()) as EvidenceFile
}

/** 짧게 유효한 열람 링크를 받아 새 창으로 연다 (링크를 만들 때마다 서버 감사 로그에 남는다). */
export async function openEvidence(fileId: number, part: 'file' | 'tsr' = 'file'): Promise<void> {
  // 팝업 차단을 피하려고 클릭 순간에 창을 먼저 열고 주소는 나중에 넣는다
  const win = window.open('', '_blank', 'noopener=no')
  try {
    const { url } = await apiJson<{ url: string }>(`/legal/files/${fileId}/link?part=${part}`, { method: 'POST' })
    if (win) {
      win.opener = null
      win.location.href = url
    } else {
      window.location.href = url
    }
  } catch (e) {
    win?.close()
    throw e
  }
}
