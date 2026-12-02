import { Link, useLocation } from 'react-router'
import { navSections } from './areas.js'
import { isMockMode } from './api.js'
import './prototype.css'
import './shell.css'

// Minimal stroke icons for the nav rail (Wiz-style).
const ICONS = {
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z',
  bell: 'M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0',
  search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35',
  shield: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z',
  plug: 'M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0zM12 17v5',
}

function NavIcon({ name }) {
  return (
    <svg className="app-nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICONS[name]} />
    </svg>
  )
}

export default function AppLayout({ activeArea, children, signOut }) {
  const { pathname } = useLocation()
  const contentId = activeArea ? `${activeArea}-content` : 'app-content'
  return (
    <div className="app-shell">
      <a className="app-skip" href={`#${contentId}`} onClick={(event) => {
        event.preventDefault()
        document.getElementById(contentId)?.focus()
      }}>Skip to content</a>
      <div className="app-body">
        <aside className="app-sidebar">
          <Link to="/" className="app-brand">
            <span className="app-mark" aria-hidden="true">A</span>
            <span className="app-brand-name">AlertChain<small>AI SOC Platform</small></span>
          </Link>
          <nav aria-label="Application" className="app-nav">
            {navSections.map((section) => (
              <div key={section.title} className="app-nav-group">
                <p className="app-nav-label">{section.title}</p>
                {section.items.map((item) => {
                  const active = item.match(pathname)
                  return (
                    <Link key={item.path} to={item.path} className="app-nav-link"
                      aria-current={active ? 'page' : undefined}>
                      <NavIcon name={item.icon} />
                      <span>{item.label}</span>
                    </Link>
                  )
                })}
              </div>
            ))}
          </nav>
          {isMockMode() && (
            <p className="app-prototype">
              <span aria-hidden="true">●</span> Prototype<br />
              <small>Fictional data · AWS sandbox</small>
            </p>
          )}
        </aside>
        <div className="app-main">
          <header className="app-header">
            <div className="app-search" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
                strokeLinecap="round"><path d="M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35" /></svg>
              <span>Search alerts, incidents, actors…</span>
            </div>
            {signOut ? <button type="button" onClick={signOut}>Sign out</button> : <span className="app-user">
              <span className="app-avatar" aria-hidden="true">SA</span>
              <span className="app-user-name">SOC Analyst<small>security@alertchain</small></span>
            </span>}
          </header>
          <div className="app-content-wrap">{children}</div>
        </div>
      </div>
    </div>
  )
}
