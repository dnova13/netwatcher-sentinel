import type { EvidenceStatus, ReviewStatus } from '../types'

export const REVIEW_LABEL: Record<ReviewStatus, string> = {
  new: '새 항목',
  reviewing: '검토 중',
  confirmed: '확인함',
  dismissed: '제외',
  filed: '보관',
}

export const EVIDENCE_LABEL: Record<EvidenceStatus, string> = {
  pending: '확보 대기',
  capturing: '확보 중',
  done: '확보 완료',
  partial: '일부 확보',
  failed: '확보 실패',
  skipped: '자동 확보 불가',
}

export const FILE_KIND_LABEL: Record<string, string> = {
  screenshot_full: '전체 화면 캡처',
  screenshot_item: '해당 댓글·글 캡처',
  html: 'HTML',
  mhtml: 'MHTML (웹 보관 파일)',
  manifest: '확보 기록 (해시 목록)',
  manual_upload: '직접 올린 파일',
}

export function fmtBytes(n: number | null): string {
  if (n === null) return '-'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
