const inventory = ['ListSecrets', 'DescribeParameters', 'GetParameters']

function example(id, day, names) {
  return names.map((eventName, i) => ({
    id: `${id}-${i + 1}`, eventName, principal: 'sample-role',
    eventTime: `2026-10-${day}T10:0${i}:00Z`,
  }))
}

export const events = example('current', 17, inventory)
export const history = [
  ['Replay A', 10, 'malicious', inventory],
  ['Replay B', 11, 'malicious', [...inventory, 'ListSecrets']],
  ['Replay C', 12, 'malicious', ['ListSecrets', 'GetParameters', 'DescribeParameters']],
  ['Replay D', 13, 'benign', inventory],
  ['Replay E', 14, 'benign', ['DescribeParameters', 'GetParameters', 'ListSecrets']],
  ['Replay F', 15, 'benign', ['ListSecrets', 'GetParameters', 'GetParameters']],
].map(([id, day, label, names]) => ({ id, label, events: example(id, day, names) }))
