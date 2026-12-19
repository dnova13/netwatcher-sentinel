// 화면은 이 인터페이스만 쓴다. 저장 모드에 따라 구현이 바뀐다 (db: 서버 API, local: IndexedDB).
import type { Dashboard, Flagged, Item, Polarity, Site } from '../types'

export interface DataSource {
  listSites(): Promise<Site[]>
  getDashboard(siteId: string): Promise<Dashboard>
  listItems(siteId: string, polarity?: Polarity): Promise<Item[]>
  listFlagged(siteId?: string): Promise<Flagged[]>
}
