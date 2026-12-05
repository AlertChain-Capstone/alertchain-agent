import { readFile } from 'node:fs/promises'
import { readHistory, recordedSequences } from '../src/fa3/sequenceHistory.js'

const file = process.argv[2] ?? new URL('../data/sequence-history.json', import.meta.url)
const rows = readHistory(JSON.parse(await readFile(file, 'utf8')))
for (const length of [2, 3]) {
  const support = new Map()
  const eligible = { malicious: 0, benign: 0 }
  for (const row of rows) {
    const sequences = [...recordedSequences(row.events)].filter(([, events]) => events.length === length)
    if (sequences.length) eligible[row.label]++
    for (const [key] of sequences) {
      const labels = support.get(key) ?? []
      labels.push(row.label)
      support.set(key, labels)
    }
  }
  const counts = [...support.values()]
  console.log(`${length}-event sequences in ${rows.length} captures`)
  console.log(`  Eligible captures: ${eligible.malicious} attack, ${eligible.benign} routine`)
  console.log(`  Distinct sequences: ${counts.length}`)
  console.log(`  Repeated across captures: ${counts.filter(labels => labels.length > 1).length}`)
  console.log(`  Seen in both groups: ${counts.filter(labels => new Set(labels).size === 2).length}`)
}
