import { Icon } from './Icon.jsx'

export function Card({ title, index, action, children, className = '', pad = true }) {
  return (
    <section className={`card ${className}`}>
      {(title || action || index) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          <div className="card-head-right">
            {action}
            {index && <span className="idx">[{index}]</span>}
          </div>
        </header>
      )}
      <div className={pad ? 'card-body' : ''}>{children}</div>
    </section>
  )
}

export function Badge({ tone = 'neutral', children }) {
  return <span className={`badge badge-${tone}`}>{children}</span>
}

export function Dot({ tone = 'ok' }) {
  return <span className={`dot dot-${tone}`} />
}

export function Bar({ value, max = 100, tone = 'ink' }) {
  return (
    <div className="bar">
      <div className={`bar-fill bar-${tone}`} style={{ width: `${Math.min(100, (value / max) * 100)}%` }} />
    </div>
  )
}

export function Toggle({ checked, onChange, label }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className={`toggle ${checked ? 'on' : ''}`}
      onClick={() => onChange(!checked)}
    >
      <span />
    </button>
  )
}

export function Eyebrow({ children }) {
  return (
    <div className="eyebrow">
      <span className="eyebrow-sq" />
      {children}
    </div>
  )
}

// Title with one word set in the pixel display face, e.g. hl="Safe" title="spaces near you".
export function PageHead({ eyebrow, hl, title, after, sub, children }) {
  return (
    <div className="page-head">
      <div>
        {eyebrow && <Eyebrow>{eyebrow}</Eyebrow>}
        <h1>
          {hl && <span className="px">{hl}</span>}
          {hl && ' '}
          {title}
          {after && <> <span className="px">{after}</span></>}
        </h1>
        {sub && <p>{sub}</p>}
      </div>
      {children && <div className="page-head-actions">{children}</div>}
    </div>
  )
}

// Primary call to action: arrow block + mono label, like the reference site.
export function Cta({ children, onClick, tone = 'blue', icon = 'arrow', type = 'button', className = '' }) {
  return (
    <button type={type} className={`cta cta-${tone} ${className}`} onClick={onClick}>
      <span className="cta-ico"><Icon name={icon} size={16} strokeWidth={2} /></span>
      <span className="cta-label">{children}</span>
    </button>
  )
}

export function Notice({ tone = 'warn', icon = 'alert', title, children, action }) {
  return (
    <div className={`notice notice-${tone}`}>
      <Icon name={icon} size={18} />
      <div className="notice-text">
        <strong>{title}</strong>
        <p>{children}</p>
      </div>
      {action}
    </div>
  )
}

export function Meter({ label, value, tone, caption }) {
  return (
    <div className="meter">
      <div className="meter-row">
        <span>{label}</span>
        <span className="num">{value}%</span>
      </div>
      <Bar value={value} tone={tone} />
      {caption && <small>{caption}</small>}
    </div>
  )
}

// Pixel-grid shield with a cross cut out, drawn from a bitmap.
const SHIELD = [
  '00011111000',
  '01111111110',
  '11111111111',
  '11111011111',
  '11111011111',
  '11100000111',
  '11111011111',
  '11111011111',
  '11111111111',
  '01111111110',
  '00111111100',
  '00011111000',
  '00001110000',
  '00000100000',
]

export function PixelShield({ cell = 10, gap = 2, fill = 'var(--accent)', className = '' }) {
  const w = SHIELD[0].length * (cell + gap)
  const h = SHIELD.length * (cell + gap)
  return (
    <svg className={className} width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      {SHIELD.flatMap((row, y) =>
        [...row].map((c, x) =>
          c === '1' ? (
            <rect key={`${x}-${y}`} x={x * (cell + gap)} y={y * (cell + gap)} width={cell} height={cell}
              style={{ fill }} />
          ) : null
        )
      )}
    </svg>
  )
}

// Four small square markers in the corners of a panel.
export function Corners() {
  return (
    <>
      <span className="corner tl" /><span className="corner tr" />
      <span className="corner bl" /><span className="corner br" />
    </>
  )
}
