// 링크로 읽지 못한 이유를 사용자에게 설명하는 글 (이유 종류는 서버 collectors/base.py 의 FailReason)
import { cleanUrl, needsPaste } from './paste'

export interface LinkFailure {
  reason: string
  /** 서버가 준 상세 이유 */
  message: string
}

interface Guide {
  title: string
  /** 복사해서 붙여넣기를 권할지 */
  paste: boolean
  /** 붙여넣기로 풀리지 않을 때 할 일 */
  next?: string
}

const GUIDES: Record<string, Guide> = {
  robots_site: { title: '이 사이트는 링크로 읽을 수 없습니다', paste: true },
  robots_page: { title: '이 주소는 링크로 읽을 수 없습니다', paste: true },
  blocked: { title: '사이트가 접속을 거절했습니다', paste: true },
  captcha: { title: '사이트가 사람인지 확인을 요구했습니다', paste: true },
  unknown_site: { title: '아직 링크로 읽지 못하는 사이트입니다', paste: true },
  unsupported_page: { title: '이 주소는 링크로 읽을 수 없습니다', paste: true },
  layout: { title: '글이나 댓글 위치를 찾지 못했습니다', paste: true },
  not_found: { title: '글을 찾을 수 없습니다', paste: false, next: '주소가 맞는지, 글이 지워지지 않았는지 확인해 주세요.' },
  comments_off: { title: '댓글을 볼 수 없는 글입니다', paste: false, next: '댓글이 열려 있는 다른 글의 링크를 넣어 주세요.' },
  network: { title: '사이트에 연결하지 못했습니다', paste: false, next: '인터넷 연결을 확인하고 잠시 뒤 다시 분석해 주세요.' },
  site_error: { title: '사이트에서 오류가 났습니다', paste: false, next: '잠시 뒤 다시 분석해 주세요. 계속되면 위의 [붙여넣기]를 쓰세요.' },
  api_key: { title: 'API 키를 확인해야 합니다', paste: false, next: '.env 의 YOUTUBE_API_KEY 를 확인하고 서버를 다시 켜 주세요.' },
  quota: { title: '오늘 쓸 수 있는 API 한도를 다 썼습니다', paste: false, next: '내일 다시 분석하거나, 오늘 꼭 필요하면 위의 [붙여넣기]를 쓰세요.' },
}

const OTHER: Guide = { title: '링크를 읽지 못했습니다', paste: true }

export function guideFor(reason: string): Guide {
  return GUIDES[reason] ?? OTHER
}

/** 서버에 묻지 않아도 링크로 읽지 못하는 것을 아는 사이트 */
export function knownFailure(url: string): LinkFailure | null {
  if (!needsPaste(url)) return null
  const host = new URL(cleanUrl(url)!).hostname
  const name = host.endsWith('naver.com') ? '네이버 뉴스' : host.endsWith('daum.net') ? '다음 뉴스' : '에펨코리아'
  return {
    reason: 'robots_site',
    message: `${name}는 robots.txt(프로그램 접속 규칙)에서 사이트 전체의 자동 접속을 금지합니다. 그래서 이 프로그램은 접속하지 않습니다.`,
  }
}
