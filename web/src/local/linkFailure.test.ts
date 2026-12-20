import { describe, expect, it } from 'vitest'
import { guideFor, knownFailure } from './linkFailure'

describe('링크 실패 안내', () => {
  it('막힌 사이트는 서버에 묻지 않고 이유를 안다', () => {
    expect(knownFailure('https://n.news.naver.com/article/001/01')?.message).toContain('네이버 뉴스는 robots.txt')
    expect(knownFailure('https://v.daum.net/v/1')?.message).toContain('다음 뉴스는')
    expect(knownFailure('https://www.fmkorea.com/1')?.message).toContain('에펨코리아는')
    for (const url of ['https://youtu.be/a', 'https://gall.dcinside.com/board/lists/?id=x', '', 'x'])
      expect(knownFailure(url)).toBeNull()
  })

  it('사이트가 막은 경우에만 붙여넣기를 권한다', () => {
    for (const r of ['robots_site', 'robots_page', 'blocked', 'captcha', 'unknown_site', 'unsupported_page', 'layout'])
      expect(guideFor(r).paste).toBe(true)
    for (const r of ['not_found', 'comments_off', 'network', 'site_error', 'api_key', 'quota']) {
      expect(guideFor(r).paste).toBe(false)
      expect(guideFor(r).next).toBeTruthy() // 대신 할 일을 알려준다
    }
    expect(guideFor('처음 보는 값').paste).toBe(true)
  })
})
