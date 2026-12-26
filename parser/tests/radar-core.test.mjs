// Run: node --test parser/tests/radar-core.test.mjs
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { covers, findCitations, matchChanges, wordDiff } from '../../viewer/public/radar/core.mjs'

const data = (f) => JSON.parse(readFileSync(new URL(`../../viewer/public/data/changes/${f}`, import.meta.url)))
const names = data('names.json')
const cites = (text) => findCitations(text, names).citations.map((c) => `${c.section} ${c.law}`)

const cases = [
  ['§ 573 BGB', ['§ 573 bgb']],
  ['§573 Abs. 2 Nr. 2 BGB', ['§ 573 bgb']],
  ['§ 7 Abs. 1 S. 2 Nr. 3 lit. a UWG', ['§ 7 uwg_2004']],
  ['§§ 305 bis 307 BGB', ['§ 305 bgb', '§ 306 bgb', '§ 307 bgb']],
  ['§§ 305–307, 310 BGB', ['§ 305 bgb', '§ 306 bgb', '§ 307 bgb', '§ 310 bgb']],
  ['§§ 280 Abs. 1, 281 BGB', ['§ 280 bgb', '§ 281 bgb']],
  ['§§ 280 Abs. 1 und 3, 281 BGB', ['§ 280 bgb', '§ 281 bgb']],
  ['§ 305 f. BGB', ['§ 305 bgb', '§ 306 bgb']],
  ['§ 28e SGB IV', ['§ 28e sgb_4']],
  ['§ 92 SGB 5', ['§ 92 sgb_5']],
  ['Art. 5 Abs. 1 GG', ['Art 5 gg']],
  ['§ 1 des Kündigungsschutzgesetzes', ['§ 1 kschg']],
  ['§ 3 EFZG', ['§ 3 entgfg']],
  ['§ 25 TDDDG', ['§ 25 ttdsg']],
  ['§ 18b AufenthG und § 26 BDSG', ['§ 18b aufenthg_2004', '§ 26 bdsg_2018']],
  ['§ 573\u00a0BGB und nochmals § 573 BGB', ['§ 573 bgb']],
  ['§ 5 dieses Vertrages', []],
  ['Siehe § 4 Der Mieter zahlt', []],
]
for (const [text, expected] of cases) test(`finds: ${text}`, () => assert.deepEqual(cites(text), expected))

test('unknown and European laws are reported, never dropped', () => {
  assert.deepEqual(findCitations('Art. 6 DSGVO, § 9 QuatschG', names).unknown, [
    { name: 'DSGVO', count: 1, outOfScope: true },
    { name: 'QuatschG', count: 1, outOfScope: false },
  ])
})

test('covers handles ranges and repeated numbers', () => {
  assert.ok(covers('§§ 3 bis 6', '§ 5'))
  assert.ok(covers('§ 5 (2)', '§ 5'))
  assert.ok(!covers('§ 5a', '§ 5'))
  assert.ok(!covers('§ 55', '§ 5'))
})

test('real history: a replaced law flags documents that cite the old one', () => {
  const { citations } = findCitations('Haftung nach § 4 ProdHaftG', names)
  const hits = matchChanges(citations, data('index.json').events, '2026-01-01')
  assert.ok(hits.some((h) => h.event.kind === 'withdrawn' && h.event.seen === '2026-12-09'))
})

test('real history: identity check in § 8 GwG changed in December 2026, not after', () => {
  const { citations } = findCitations('§ 8 GwG', names)
  const { events } = data('index.json')
  assert.ok(matchChanges(citations, events, '2026-12-01').some((h) => h.change.section === '§ 8'))
  assert.equal(matchChanges(citations, events, '2026-12-13').length, 0)
})

test('word diff rebuilds both versions', () => {
  const [a, b] = ['Der Mieter zahlt 3 Monate lang Miete.', 'Der Mieter zahlt 2 Monate Miete sofort.']
  const parts = wordDiff(a, b)
  const join = (skip) => parts.filter(([op]) => op !== skip).map(([, t]) => t).join('')
  assert.equal(join('+'), a)
  assert.equal(join('-'), b)
})
