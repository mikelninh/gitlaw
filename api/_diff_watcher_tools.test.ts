import { afterEach, expect, it, vi } from 'vitest'
import { _internals } from './_diff_watcher_tools'

const event = { id: '2026-12-12-gwg_2017', seen: '2026-12-12', law: 'gwg_2017', abbreviation: 'GwG 2017', kind: 'amended' }
const detail = {
  ...event,
  changes: [
    { section: '§ 8', kind: 'text', old: 'alt', new: 'neu' },
    { section: '§ 9', kind: 'text', minor: true, old: 'a', new: 'a,' },
    { section: '§ 10', kind: 'repealed', old: 'alt', new: '' },
  ],
}
const respond = (body: unknown) => new Response(JSON.stringify(body))

afterEach(() => vi.unstubAllGlobals())

it('reads exact sections from the published change log', async () => {
  vi.stubGlobal('fetch', async (url: string) =>
    respond(url.endsWith('/index.json') ? { events: [event, { ...event, id: 'old', seen: '2026-01-01' }] } : detail),
  )
  const { changes, source } = await _internals.listChangedParagraphs({ since_iso: '2026-12-08' })
  expect(source).toBe('change_log')
  expect(changes.map((c) => [c.law, c.section, c.change_kind])).toEqual([
    ['GwG 2017', '§ 8', 'modified'],
    ['GwG 2017', '§ 10', 'deleted'],
  ])
})

it('reports a failed download instead of "no changes"', async () => {
  vi.stubGlobal('fetch', async () => new Response('', { status: 503 }))
  const result = await _internals.listChangedParagraphs({ since_iso: '2026-12-08' })
  expect(result).toEqual({ changes: [], source: 'change_log_error' })
})
