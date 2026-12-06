// Route ownership remains available even when a team's folder is absent.
export const areas = [
  { id: 'fa3', title: 'Dashboard & Incidents', label: 'FA3 · Review & Ask the Agent', path: '/' },
  { id: 'fa1', title: 'Alerts & Sources', label: 'FA1 · Security signals', path: '/sources' },
  { id: 'fa2', title: 'Investigations', label: 'FA2 · Reasoning & correlation', path: '/investigations' },
]

// Unified SOC-workflow navigation: one product, grouped by what the analyst is doing — not by
// which team built the area. `area` ties a nav item to the route owner for mounting.
export const navSections = [
  {
    title: 'Monitor',
    items: [
      { label: 'Overview', path: '/', area: 'fa3', icon: 'grid', match: (p) => p === '/' },
      { label: 'Alerts', path: '/alerts', area: 'fa1', icon: 'bell', match: (p) => p.startsWith('/alerts') },
    ],
  },
  {
    title: 'Investigate',
    items: [
      { label: 'Investigations', path: '/investigations', area: 'fa2', icon: 'search',
        match: (p) => p.startsWith('/investigations') },
      { label: 'Incidents', path: '/incidents', area: 'fa3', icon: 'shield',
        match: (p) => p.startsWith('/incidents') },
      // TEMPORARY: internal reference check for the team, remove before the final demo.
      { label: 'Evaluation', path: '/evaluation', area: 'fa2', icon: 'grid',
        match: (p) => p.startsWith('/evaluation') },
    ],
  },
  {
    title: 'Configure',
    items: [
      { label: 'Sources', path: '/sources', area: 'fa1', icon: 'plug', match: (p) => p.startsWith('/sources') },
    ],
  },
]

const modules = import.meta.glob('../fa[123]/routes.jsx', { eager: true, import: 'default' })
const fallback = {
  fa1: [{ path: '/sources' }, { path: '/alerts' }, { path: '/alerts/:id' }],
  fa2: [{ path: '/investigations' }, { path: '/investigations/:id' }, { path: '/incidents/:id/chain' }],
  fa3: [{ path: '/' }, { path: '/incidents' }, { path: '/incidents/:id' }, { path: '/incidents/:id/ask' }],
}

export const routeTable = areas.flatMap(({ id }) =>
  (modules[`../${id}/routes.jsx`]?.routes ?? fallback[id]).map((route) => ({ ...route, area: id })),
)
