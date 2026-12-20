import type { ReactNode } from 'react'
import { guideFor, type LinkFailure } from '../local/linkFailure'

/** 링크로 읽지 못한 상세 이유와 다음에 할 일. 붙여넣기를 권할 때는 children 에 방법을 적는다. */
export function LinkFailureNote({ failure, children }: { failure: LinkFailure; children?: ReactNode }) {
  const guide = guideFor(failure.reason)
  return (
    <div className="link-failure" role="alert">
      <strong>{guide.title}</strong>
      <p><span className="muted">이유</span> {failure.message}</p>
      {guide.paste ? (
        <>
          <p><strong>복사해서 붙여넣는 것을 권장합니다.</strong> 직접 연 페이지를 복사하면 같은 분석을 할 수 있습니다.</p>
          {children}
        </>
      ) : (
        <p>{guide.next}</p>
      )}
    </div>
  )
}
