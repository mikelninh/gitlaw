/**
 * GitLaw Radar core: find citations in a document, match them with changed sections.
 * No dependencies and no DOM, so the page, the tests and a future API share it.
 */

const ROMAN = { I: 1, II: 2, III: 3, IV: 4, V: 5, VI: 6, VII: 7, VIII: 8, IX: 9, X: 10, XI: 11, XII: 12, XIV: 14 }
const MAX_RANGE = 60

const NUMBER = String.raw`\d+[a-z]?(?![\p{L}\d])`
// "Abs. 1 S. 2 Nr. 3 lit. a", "I 1", "ff.", and joined parts such as "Abs. 1 und 2"
const DETAIL = String.raw`(?:Abs(?:ätze|atz|\.)|S(?:ätze|atz|\.)|N(?:ummern?|rn?\.?)|Buchst(?:aben?|\.)|lit\.|Alt(?:ernative|\.)|Var(?:iante|\.)|Hs\.|HS|Halbsatz|Unterabs(?:atz|\.)|UAbs\.|ff?\.|[IVX]+(?=[\s,]))`
const PART = String.raw`(?:\s*(?:${DETAIL}|\d+[a-z]?\.?|[a-z]{1,2}\)?|,|und|oder|sowie|bis|u\.|[-–])(?![\p{L}]))*`
const GROUP = new RegExp(
  String.raw`(§§?|Art(?:ikeln?|\.)?)\s*(${NUMBER}(?:${PART}))\s*(?:(?:des|der|dem)\s+)?(\p{Lu}[\p{L}\-]*\p{Lu}[\p{L}\-]*|GG|\p{Lu}[\p{L}]*(?:gesetzbuch|gesetzes|gesetz))(?:\s+(\d{1,4}|[IVX]{1,4})(?![\p{L}\d]))?`,
  'gu',
)

// Common names that are neither the official nor the published abbreviation.
const LONG_NAMES = {
  EFZG: 'ENTGFG',
  'BÜRGERLICHES GESETZBUCH': 'BGB', GRUNDGESETZES: 'GG', GRUNDGESETZ: 'GG',
  KÜNDIGUNGSSCHUTZGESETZES: 'KSCHG', KÜNDIGUNGSSCHUTZGESETZ: 'KSCHG',
  ARBEITSZEITGESETZES: 'ARBZG', ARBEITSZEITGESETZ: 'ARBZG', BUNDESURLAUBSGESETZES: 'BURLG', BUNDESURLAUBSGESETZ: 'BURLG',
  MUTTERSCHUTZGESETZES: 'MUSCHG', MUTTERSCHUTZGESETZ: 'MUSCHG', HANDELSGESETZBUCH: 'HGB', STRAFGESETZBUCH: 'STGB',
}
// European law is cited the same way but is not part of the federal corpus.
export const OUT_OF_SCOPE = new Set(['DSGVO', 'DS-GVO', 'GDPR', 'EUV', 'AEUV', 'EMRK', 'GRCH', 'KI-VO', 'EGV'])

function resolve(name, suffix, names) {
  const upper = name.toUpperCase()
  if (suffix) {
    const number = ROMAN[suffix] ?? suffix
    for (const key of [`${upper} ${number}`, `${upper} ${suffix}`]) if (names[key]) return { law: names[key], used: true }
  }
  const key = LONG_NAMES[upper] ?? upper
  return { law: names[key] ?? null, used: false }
}

/** "305 bis 307, 310" -> [305, 306, 307, 310]; details such as "Abs. 1" are skipped. */
function sectionNumbers(body, plural) {
  const first = body.match(/^\d+[a-z]?/)[0]
  const found = [first]
  if (/^\d+[a-z]?\s*ff\./.test(body)) {
    for (let i = 1; i <= 4; i++) found.push(String(parseInt(first) + i))
  } else if (/^\d+[a-z]?\s*f\./.test(body)) {
    found.push(String(parseInt(first) + 1))
  }
  if (!plural) return found
  let inDetail = false
  let range = false
  for (const token of body.slice(first.length).match(/\p{L}+\.?|\d+[a-z]?|[,–-]/gu) ?? []) {
    if (/^(bis|–|-)$/.test(token)) range = !inDetail
    else if (/^(,|und|oder|sowie|u\.)$/.test(token)) range = false
    else if (/^\d/.test(token)) {
      const last = parseInt(found.at(-1))
      const value = parseInt(token)
      // After "Abs. 1," a larger number starts the next section: "§§ 280 Abs. 1, 281".
      if (inDetail && value < last) continue
      inDetail = false
      if (range) for (let i = last + 1; i < value && i - last < MAX_RANGE; i++) found.push(String(i))
      found.push(token)
      range = false
    } else if (!/^ff?\.$/.test(token)) inDetail = true
  }
  return found
}

/**
 * @param {string} text
 * @param {Record<string, string>} names upper-case law name -> law file
 */
export function findCitations(text, names) {
  const known = new Map()
  const unknown = new Map()
  for (const m of text.normalize('NFC').replace(/[\u00a0\u202f\s]+/g, ' ').matchAll(GROUP)) {
    const [raw, marker, body, name, suffix] = m
    const { law, used } = resolve(name, suffix, names)
    const label = used ? `${name} ${suffix}` : name
    if (!law) {
      unknown.set(label, (unknown.get(label) ?? 0) + 1)
      continue
    }
    const sign = marker.startsWith('§') ? '§' : 'Art'
    const plural = marker === '§§' || marker === 'Artikeln' || /\bbis\b|–/.test(body)
    for (const number of sectionNumbers(body, plural)) {
      const section = `${sign} ${number}`
      const key = `${law}|${section}`
      const entry = known.get(key) ?? { law, section, label, count: 0, raw: raw.trim() }
      entry.count++
      known.set(key, entry)
    }
  }
  return {
    citations: [...known.values()],
    unknown: [...unknown].map(([name, count]) => ({ name, count, outOfScope: OUT_OF_SCOPE.has(name.toUpperCase()) })),
  }
}

/** Does a corpus key such as "§§ 3 bis 6" or "§ 573 (2)" cover "§ 5"? */
export function covers(key, section) {
  if (key === section || key.startsWith(`${section} (`)) return true
  const range = key.match(/^(§§?|Art)\s*(\d+)[a-z]?\s*(?:bis|und|u\.|-)\s*(\d+)/)
  if (!range) return false
  const [sign, number] = section.split(' ')
  if (!range[1].startsWith(sign)) return false
  const value = parseInt(number)
  return value >= parseInt(range[2]) && value <= parseInt(range[3])
}

/** Every change since `since` (YYYY-MM-DD) that touches a cited section, newest first. */
export function matchChanges(citations, events, since) {
  const byLaw = Map.groupBy ? Map.groupBy(citations, (c) => c.law) : groupBy(citations)
  const hits = []
  for (const event of events) {
    if (event.seen <= since || event.kind === 'new_law') continue
    if (event.kind === 'withdrawn') {
      // A replaced law keeps its name: "ProdHaftG" now resolves to "ProdHaftG 2026",
      // but the document cites the version that was withdrawn.
      const base = baseName(event.abbreviation)
      for (const citation of citations)
        if (citation.law === event.law || baseName(citation.label) === base) hits.push({ citation, event, change: null })
      continue
    }
    for (const citation of byLaw.get(event.law) ?? []) {
      for (const change of event.changes)
        if (covers(change.section, citation.section) || change.renumbered_from === citation.section)
          hits.push({ citation, event, change })
    }
  }
  return hits.sort((a, b) => b.event.seen.localeCompare(a.event.seen))
}

const baseName = (name) => name.toUpperCase().replace(/ (18|19|20)\d\d$/, '')

function groupBy(items) {
  const map = new Map()
  for (const item of items) map.set(item.law, [...(map.get(item.law) ?? []), item])
  return map
}

/** Word diff as [op, text] with op '=', '-' or '+'. */
export function wordDiff(before, after) {
  const a = before.match(/\s+|[^\s]+/g) ?? []
  const b = after.match(/\s+|[^\s]+/g) ?? []
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let endA = a.length
  let endB = b.length
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) endA--, endB--
  const x = a.slice(start, endA)
  const y = b.slice(start, endB)
  const out = []
  const push = (op, value) => {
    if (!value) return
    if (out.at(-1)?.[0] === op) out.at(-1)[1] += value
    else out.push([op, value])
  }
  push('=', a.slice(0, start).join(''))
  if (x.length * y.length > 4_000_000) {
    push('-', x.join(''))
    push('+', y.join(''))
  } else {
    const width = y.length + 1
    const lcs = new Uint16Array((x.length + 1) * width)
    for (let i = x.length - 1; i >= 0; i--)
      for (let j = y.length - 1; j >= 0; j--)
        lcs[i * width + j] = x[i] === y[j] ? lcs[(i + 1) * width + j + 1] + 1 : Math.max(lcs[(i + 1) * width + j], lcs[i * width + j + 1])
    let i = 0
    let j = 0
    while (i < x.length || j < y.length) {
      if (i < x.length && j < y.length && x[i] === y[j]) push('=', x[i]), i++, j++
      else if (i < x.length && (j === y.length || lcs[(i + 1) * width + j] >= lcs[i * width + j + 1])) push('-', x[i++])
      else push('+', y[j++])
    }
  }
  push('=', a.slice(endA).join(''))
  return out
}
