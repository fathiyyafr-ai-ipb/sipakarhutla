import { useState } from 'react'
import { Pencil, Trash2, UserPlus } from 'lucide-react'
import { api } from '../api'
import { useAuth } from '../auth'
import { useApi } from '../hooks'
import type { Pengguna } from '../types'
import { PenggunaForm } from '../components/forms'
import { Avatar, ErrorState, Konfirmasi, Loader, Notice, PageHeader } from '../components/ui'

const LABEL_PERAN = { petugas: 'Petugas lapangan', ahli: 'Ahli verifikasi' } as const

export default function PenggunaPage() {
  const { user, refresh } = useAuth()
  const isAhli = user?.role === 'ahli'
  const { data, loading, error, reload } = useApi<Pengguna[]>(isAhli ? '/api/pengguna' : null)
  const [dialog, setDialog] = useState<
    { jenis: 'tambah' } | { jenis: 'ubah' | 'hapus'; p: Pengguna } | null
  >(null)
  const [info, setInfo] = useState('')

  if (!isAhli)
    return (
      <>
        <PageHeader eyebrow="Pengguna" title="Akun petugas dan ahli" />
        <Notice tone="warning">Hanya akun ahli yang dapat mengelola pengguna.</Notice>
      </>
    )
  if (loading) return <Loader label="Memuat pengguna…" />
  if (error || !data) return <ErrorState message={error ?? 'Data tidak tersedia.'} onRetry={reload} />

  const jumlahAhli = data.filter((p) => p.role === 'ahli').length

  return (
    <>
      <PageHeader
        eyebrow="Pengguna"
        title="Akun petugas dan ahli"
        description="Petugas menambah titik observasi; ahli memberi keputusan verifikasi. Minimal satu akun ahli harus tetap ada."
        actions={
          <button className="btn btn-primary" onClick={() => setDialog({ jenis: 'tambah' })}>
            <UserPlus size={17} /> Tambah pengguna
          </button>
        }
      />

      {info && <Notice tone="success">{info}</Notice>}

      {dialog?.jenis === 'tambah' && (
        <PenggunaForm
          onClose={() => setDialog(null)}
          onSaved={(p) => {
            setDialog(null)
            setInfo(`Pengguna ${p.username} ditambahkan.`)
            reload()
          }}
        />
      )}
      {dialog?.jenis === 'ubah' && (
        <PenggunaForm
          awal={dialog.p}
          onClose={() => setDialog(null)}
          onSaved={async (p) => {
            setDialog(null)
            setInfo(`Perubahan akun ${p.username} disimpan.`)
            if (p.id === user?.id) await refresh()
            reload()
          }}
        />
      )}
      {dialog?.jenis === 'hapus' && (
        <Konfirmasi
          judul={`Hapus pengguna ${dialog.p.username}?`}
          labelHapus="Hapus pengguna"
          onClose={() => setDialog(null)}
          onConfirm={async () => {
            await api(`/api/pengguna/${dialog.p.id}`, { method: 'DELETE' })
            setDialog(null)
            setInfo(`Pengguna ${dialog.p.username} dihapus.`)
            reload()
          }}
        >
          Akun {dialog.p.nama} tidak bisa dipakai masuk lagi. Tindakan ini tidak bisa dibatalkan.
        </Konfirmasi>
      )}

      <div className="card table-card">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Pengguna</th>
                <th>Peran</th>
                <th>Keputusan verifikasi</th>
                <th aria-label="Aksi" />
              </tr>
            </thead>
            <tbody>
              {data.map((p) => {
                const diriSendiri = p.id === user?.id
                const ahliTerakhir = p.role === 'ahli' && jumlahAhli <= 1
                const alasanTidakBisaHapus = diriSendiri
                  ? 'Akun yang sedang dipakai tidak bisa dihapus.'
                  : ahliTerakhir
                    ? 'Harus ada minimal satu akun ahli.'
                    : p.jumlah_verifikasi > 0
                      ? `Punya ${p.jumlah_verifikasi} keputusan verifikasi; hapus keputusan itu dulu.`
                      : ''
                return (
                  <tr key={p.id}>
                    <td>
                      <div className="user-cell">
                        <Avatar nama={p.nama} />
                        <div>
                          <strong>{p.nama}</strong>
                          <small className="cell-sub">
                            {p.username}
                            {diriSendiri && ' · Anda'}
                          </small>
                        </div>
                      </div>
                    </td>
                    <td>
                      <span className={`badge ${p.role === 'ahli' ? 'badge-ok' : 'badge-netral'}`}>
                        {LABEL_PERAN[p.role]}
                      </span>
                    </td>
                    <td>{p.jumlah_verifikasi}</td>
                    <td className="cell-action">
                      <span className="aksi-baris">
                        <button
                          className="icon-btn"
                          onClick={() => setDialog({ jenis: 'ubah', p })}
                          aria-label={`Ubah ${p.username}`}
                          title="Ubah"
                        >
                          <Pencil size={15} />
                        </button>
                        <button
                          className="icon-btn"
                          onClick={() => setDialog({ jenis: 'hapus', p })}
                          disabled={Boolean(alasanTidakBisaHapus)}
                          aria-label={`Hapus ${p.username}`}
                          title={alasanTidakBisaHapus || 'Hapus'}
                        >
                          <Trash2 size={15} />
                        </button>
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
