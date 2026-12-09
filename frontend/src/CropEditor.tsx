import { useRef, useState } from 'react'
import type { Point } from './api.ts'

const FULL: Point[] = [
  [0, 0],
  [1, 0],
  [1, 1],
  [0, 1],
]
const CORNERS = ['haut gauche', 'haut droit', 'bas droit', 'bas gauche']
const STEP = 0.005

/** A quarter turn clockwise: the corner at the bottom left becomes the top left. */
const turn = (q: Point[]): Point[] => [q[3], q[0], q[1], q[2]]

/** How many quarter turns the quad holds: which corner sits nearest the photo's top left. */
function turnsOf(q: Point[]): number {
  const d = q.map(([x, y]) => x * x + y * y)
  return d.indexOf(Math.min(...d))
}

const clamp = (v: number) => Math.min(Math.max(v, 0), 1)

/**
 * Manual crop on the original photo: four draggable corners (the perspective is
 * straightened), quarter turns, whole photo, or back to the automatic crop.
 */
export default function CropEditor({
  src,
  initial,
  busy,
  onApply,
  onCancel,
}: {
  src: string
  initial: Point[] | null | undefined
  busy: boolean
  onApply: (quad: Point[] | null) => void
  onCancel: () => void
}) {
  const [quad, setQuad] = useState<Point[]>(() => initial?.map(([x, y]) => [clamp(x), clamp(y)] as Point) ?? FULL)
  const frame = useRef<HTMLDivElement>(null)
  const drag = useRef<number | null>(null)

  const move = (i: number, p: Point) => setQuad((q) => q.map((c, j) => (j === i ? p : c)))
  const pointAt = (e: React.PointerEvent): Point => {
    const r = frame.current!.getBoundingClientRect()
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)]
  }
  const whole = () => {
    let q = FULL
    for (let i = 0; i < turnsOf(quad); i++) q = turn(q)
    setQuad(q)
  }

  const poly = quad.map(([x, y]) => `${x},${y}`).join(' ')
  const [[tx0, ty0], [tx1, ty1]] = quad
  return (
    <div className="crop">
      <div className="crop-bar">
        <button type="button" className="icon-btn text" onClick={() => setQuad(turn(quad))}>
          ↻ Pivoter
        </button>
        <button type="button" className="icon-btn text" onClick={whole}>
          Photo entière
        </button>
        <button type="button" className="icon-btn text" disabled={busy} onClick={() => onApply(null)}>
          Automatique
        </button>
        <span className="spacer" />
        <button type="button" className="secondary small-btn" onClick={onCancel}>
          Annuler
        </button>
        <button type="button" className="small-btn" disabled={busy} onClick={() => onApply(quad)}>
          Appliquer
        </button>
      </div>
      <p className="muted crop-hint">
        Place les 4 coins sur les bords du justificatif. Le bord marqué « haut » deviendra le haut de l’image.
      </p>
      <div className="page-scroll">
        <div className="crop-frame" ref={frame}>
          <img src={src} alt="Photo d’origine à recadrer" draggable={false} />
          <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
            <path d={`M0,0H1V1H0Z M${poly.replaceAll(' ', ' L')}Z`} fillRule="evenodd" className="crop-shade" />
            <polygon points={poly} className="crop-edge" />
            <line x1={tx0} y1={ty0} x2={tx1} y2={ty1} className="crop-top" />
          </svg>
          <span className="crop-top-label" style={{ left: `${((tx0 + tx1) / 2) * 100}%`, top: `${((ty0 + ty1) / 2) * 100}%` }}>
            haut
          </span>
          {quad.map(([x, y], i) => (
            <button
              key={i}
              type="button"
              className="crop-handle"
              aria-label={`Coin ${CORNERS[i]}`}
              style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
              onPointerDown={(e) => {
                drag.current = i
                e.currentTarget.setPointerCapture?.(e.pointerId)
              }}
              onPointerMove={(e) => {
                if (drag.current === i) move(i, pointAt(e))
              }}
              onPointerUp={() => {
                drag.current = null
              }}
              onKeyDown={(e) => {
                const d: Record<string, Point> = {
                  ArrowLeft: [-STEP, 0],
                  ArrowRight: [STEP, 0],
                  ArrowUp: [0, -STEP],
                  ArrowDown: [0, STEP],
                }
                const delta = d[e.key]
                if (!delta) return
                e.preventDefault()
                move(i, [clamp(x + delta[0]), clamp(y + delta[1])])
              }}
            />
          ))}
        </div>
      </div>
    </div>
  )
}
