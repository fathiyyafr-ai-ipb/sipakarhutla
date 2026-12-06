import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AlertTriangle, CheckCircle2, Inbox, Loader2, X } from 'lucide-react'
import type { Kelas, StatusInsiden, StatusKlasifikasi } from '../types'
import { WARNA_KELAS } from '../types'

export function KelasBadge({ kelas, kecil = false }: { kelas: Kelas; kecil?: boolean }) {
  return (
    <span className={`badge badge-kelas ${kecil ? 'badge-kecil' : ''}`} data-kelas={kelas}>
      <i />
      {kelas}
    </span>
  )
}

/** Penanda bahwa kelas yang tampil adalah koreksi ahli, bukan kelas model. */
export function DikoreksiTag({ kelasModel }: { kelasModel: Kelas }) {
  return (
    <span className="badge badge-koreksi badge-kecil" title={`Kelas model: ${kelasModel}`}>
      dikoreksi ahli
    </span>
  )
}

export function StatusKlasifikasiBadge({ status }: { status: StatusKlasifikasi }) {
  if (status === 'menunggu_ahli')
    return <span className="badge badge-menunggu">Menunggu ahli</span>
  if (status === 'terverifikasi') return <span className="badge badge-ok">Terverifikasi</span>
  return <span className="badge badge-netral">Estimasi model</span>
}

export function StatusInsidenBadge({ status }: { status: StatusInsiden }) {
  return <span className={`badge badge-status status-${status.toLowerCase()}`}>{status}</span>
}

export function ConfidenceBar({ value, kelas }: { value: number; kelas: Kelas }) {
  return (
    <div className="confidence">
      <div className="confidence-track">
        <span style={{ width: `${Math.max(2, value * 100)}%`, background: WARNA_KELAS[kelas] }} />
      </div>
      <b>{(value * 100).toFixed(1)}%</b>
    </div>
  )
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string
  title: string
  description?: ReactNode
  actions?: ReactNode
}) {
  return (
    <div className="page-header">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1>{title}</h1>
        {description && <p className="page-desc">{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  )
}

export function Loader({ label = 'Memuat data…' }: { label?: string }) {
  return (
    <div className="loader" role="status">
      <span className="spinner" />
      <p>{label}</p>
    </div>
  )
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: rows }).map((_, i) => (
        <span key={i} style={{ width: `${88 - i * 9}%` }} />
      ))}
    </div>
  )
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state-box state-error">
      <AlertTriangle size={22} />
      <div>
        <strong>Tidak bisa memuat data</strong>
        <p>{message}</p>
      </div>
      {onRetry && (
        <button className="btn btn-ghost" onClick={onRetry}>
          Coba lagi
        </button>
      )}
    </div>
  )
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="state-box state-empty">
      <Inbox size={24} />
      <div>
        <strong>{title}</strong>
        <p>{description}</p>
      </div>
      {action}
    </div>
  )
}

export function Notice({
  tone = 'info',
  children,
}: {
  tone?: 'info' | 'success' | 'warning'
  children: ReactNode
}) {
  return (
    <div className={`notice notice-${tone}`}>
      {tone === 'success' ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}
      <div>{children}</div>
    </div>
  )
}

export function Avatar({ nama }: { nama: string }) {
  const inisial = nama
    .split(' ')
    .filter((k) => k.length > 1)
    .slice(0, 2)
    .map((k) => k[0])
    .join('')
    .toUpperCase()
  return <span className="avatar">{inisial}</span>
}

export function formatTanggal(iso: string | null | undefined) {
  if (!iso) return '—'
  const tanggal = new Date(iso)
  if (Number.isNaN(tanggal.getTime())) return iso
  return new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'short', year: 'numeric' }).format(
    tanggal,
  )
}

/** Jendela dialog dengan form. `onSubmit` boleh async; galatnya ditampilkan di dalam dialog. */
export function Modal({
  judul,
  deskripsi,
  children,
  labelSimpan = 'Simpan',
  bahaya = false,
  nonaktif = false,
  onSubmit,
  onClose,
}: {
  judul: string
  deskripsi?: ReactNode
  children?: ReactNode
  labelSimpan?: string
  bahaya?: boolean
  nonaktif?: boolean
  onSubmit: () => Promise<void> | void
  onClose: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [galat, setGalat] = useState('')

  useEffect(() => {
    const tutup = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', tutup)
    return () => window.removeEventListener('keydown', tutup)
  }, [busy, onClose])

  const kirim = async (e: FormEvent) => {
    e.preventDefault()
    setGalat('')
    setBusy(true)
    try {
      await onSubmit()
    } catch (err) {
      setGalat(err instanceof Error ? err.message : 'Gagal menyimpan.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={() => !busy && onClose()}>
      <form
        className="modal card"
        role="dialog"
        aria-modal="true"
        aria-label={judul}
        onSubmit={kirim}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <h2>{judul}</h2>
            {deskripsi && <p>{deskripsi}</p>}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} disabled={busy} aria-label="Tutup">
            <X size={17} />
          </button>
        </div>
        {children && <div className="modal-body">{children}</div>}
        {galat && <div className="form-error">{galat}</div>}
        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Batal
          </button>
          <button className={`btn ${bahaya ? 'btn-danger' : 'btn-primary'}`} disabled={busy || nonaktif}>
            {busy && <Loader2 size={16} className="spin" />}
            {labelSimpan}
          </button>
        </div>
      </form>
    </div>
  )
}

/** Konfirmasi hapus. */
export function Konfirmasi({
  judul,
  children,
  labelHapus = 'Hapus',
  onConfirm,
  onClose,
}: {
  judul: string
  children: ReactNode
  labelHapus?: string
  onConfirm: () => Promise<void> | void
  onClose: () => void
}) {
  return (
    <Modal judul={judul} deskripsi={children} labelSimpan={labelHapus} bahaya onSubmit={onConfirm} onClose={onClose} />
  )
}

export function formatKoordinat(lat: number, lon: number) {
  return `${lat.toFixed(4)}°, ${lon.toFixed(4)}°`
}
