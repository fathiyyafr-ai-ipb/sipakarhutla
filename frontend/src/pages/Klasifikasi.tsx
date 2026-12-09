import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  ArrowLeft,
  Pencil,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { api } from '../api'
import { useApi } from '../hooks'
import { persen, useKonfigurasi } from '../konfigurasi'
import { useAuth } from '../auth'
import type { DetailTitik, VerifikasiRecord } from '../types'
import { KELAS, WARNA_KELAS } from '../types'
import { TitikForm, VerifikasiForm } from '../components/forms'
import {
  ErrorState,
  KelasBadge,
  Konfirmasi,
  Loader,
  Notice,
  PageHeader,
  StatusKlasifikasiBadge,
  formatKoordinat,
  formatTanggal,
} from '../components/ui'

export default function KlasifikasiPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const baru = params.get('baru') === '1'
  const navigate = useNavigate()
  const { user } = useAuth()
  const { ambang } = useKonfigurasi()
  const { data, loading, error, reload } = useApi<DetailTitik>(id ? `/api/titik/${id}` : null)
  const [dialog, setDialog] = useState<
    | { jenis: 'ubah' | 'hapus' }
    | { jenis: 'ubah-v' | 'hapus-v'; v: VerifikasiRecord }
    | null
  >(null)
  const [info, setInfo] = useState('')

  if (loading) return <Loader label="Memuat hasil klasifikasi…" />
  if (error || !data) return <ErrorState message={error ?? 'Titik tidak ditemukan.'} onRetry={reload} />

  const confidence = data.keyakinan

  return (
    <>
      <Link to="/titik" className="back-link">
        <ArrowLeft size={15} /> Titik observasi
      </Link>

      {baru && !info && (
        <Notice tone="success">
          Titik {data.kode} berhasil ditambahkan. Hasil di bawah ini adalah estimasi model, belum
          merupakan verifikasi lapangan.
        </Notice>
      )}
      {info && <Notice tone="success">{info}</Notice>}

      {dialog?.jenis === 'ubah' && (
        <TitikForm
          titik={data}
          onClose={() => setDialog(null)}
          onSaved={(hasil) => {
            setDialog(null)
            setInfo(
              hasil.diklasifikasi_ulang
                ? `Titik ${data.kode} dipindah dan diklasifikasi ulang` +
                    (hasil.verifikasi_dihapus ? `; ${hasil.verifikasi_dihapus} keputusan ahli lama dihapus.` : '.')
                : `Perubahan titik ${data.kode} disimpan.`,
            )
            reload()
          }}
        />
      )}
      {dialog?.jenis === 'hapus' && (
        <Konfirmasi
          judul={`Hapus titik ${data.kode}?`}
          labelHapus="Hapus titik"
          onClose={() => setDialog(null)}
          onConfirm={async () => {
            await api(`/api/titik/${data.id}`, { method: 'DELETE' })
            navigate('/titik')
          }}
        >
          Titik "{data.nama}", hasil klasifikasinya
          {data.verifikasi.length > 0 && `, dan ${data.verifikasi.length} keputusan ahli`} akan dihapus.
          Kode {data.kode} tidak akan dipakai ulang selama masih ada kode yang lebih besar. Tindakan ini
          tidak bisa dibatalkan.
        </Konfirmasi>
      )}
      {dialog?.jenis === 'ubah-v' && (
        <VerifikasiForm
          verifikasi={dialog.v}
          onClose={() => setDialog(null)}
          onSaved={() => {
            setDialog(null)
            setInfo('Keputusan verifikasi diperbarui.')
            reload()
          }}
        />
      )}
      {dialog?.jenis === 'hapus-v' && (
        <Konfirmasi
          judul="Hapus keputusan verifikasi?"
          onClose={() => setDialog(null)}
          onConfirm={async () => {
            await api(`/api/verifikasi/${dialog.v.id}`, { method: 'DELETE' })
            setDialog(null)
            setInfo('Keputusan verifikasi dihapus.')
            reload()
          }}
        >
          Keputusan "{dialog.v.kelas_final}" oleh {dialog.v.ahli} akan dihapus.
          {data.verifikasi.length === 1 &&
            ' Karena ini satu-satunya keputusan, status titik kembali mengikuti keyakinan model.'}
        </Konfirmasi>
      )}

      <PageHeader
        eyebrow={`Hasil klasifikasi · ${data.insiden}`}
        title={data.nama}
        description={`Patch 330 m × 330 m dari citra Sentinel-2 yang dinilai CNN. Kode titik ${data.kode}.`}
        actions={
          <>
            <StatusKlasifikasiBadge status={data.status} />
            <button className="btn btn-ghost" onClick={() => setDialog({ jenis: 'ubah' })}>
              <Pencil size={16} /> Ubah
            </button>
            <button className="btn btn-ghost btn-hapus" onClick={() => setDialog({ jenis: 'hapus' })}>
              <Trash2 size={16} /> Hapus
            </button>
            {user?.role === 'ahli' && data.status !== 'terverifikasi' && (
              <Link to="/verifikasi" className="btn btn-primary">
                <ShieldCheck size={17} /> Verifikasi
              </Link>
            )}
          </>
        }
      />

      <section className="result-grid">
        <div className="card result-main">
          <div className="patch-wrap">
            <img
              src={`/api/titik/${data.id}/patch.png`}
              alt={`Patch citra 330 m area ${data.insiden}`}
              className="patch-img"
            />
            <span className="patch-tag">Patch 330 m × 330 m · RGB</span>
          </div>

          <div className="result-summary">
            <div className="result-class">
              <KelasBadge kelas={data.kelas_model} />
              <div>
                <p className="result-label">Kelas keparahan (estimasi model)</p>
                <h2 style={{ color: WARNA_KELAS[data.kelas_model] }}>{data.kelas_model}</h2>
              </div>
            </div>

            <div
              className="confidence-ring"
              style={
                {
                  '--p': `${confidence * 100}%`,
                  '--ring-color': WARNA_KELAS[data.kelas_model],
                } as React.CSSProperties
              }
            >
              <div className="ring-inner">
                <strong>{Math.round(confidence * 100)}%</strong>
                <span>keyakinan</span>
              </div>
            </div>
          </div>

          {data.dikoreksi && (
            <Notice tone="warning">
              Dikoreksi ahli: kelas yang dipakai adalah <strong>{data.kelas}</strong> (model:{' '}
              {data.kelas_model}).
            </Notice>
          )}

          {data.status === 'menunggu_ahli' && (
            <Notice tone="warning">
              Keyakinan model di bawah {persen(ambang)}. Titik ini masuk antrean verifikasi ahli; hasil di
              samping adalah estimasi, bukan keputusan final.
            </Notice>
          )}

          <div className="prob-block">
            <h3>Probabilitas per kelas</h3>
            {KELAS.map((k) => (
              <div className="prob-row" key={k}>
                <span className="prob-name">{k}</span>
                <div className="prob-track">
                  <span
                    style={{ width: `${Math.max(1, data.probabilitas[k] * 100)}%`, background: WARNA_KELAS[k] }}
                  />
                </div>
                <b>{(data.probabilitas[k] * 100).toFixed(1)}%</b>
              </div>
            ))}
          </div>
        </div>

        <div className="card result-side">
          <div className="card-head">
            <div>
              <h2>Informasi titik</h2>
              <p>Metadata dan referensi dari citra.</p>
            </div>
          </div>
          <dl className="info-list">
            <div>
              <dt>Kode titik</dt>
              <dd>{data.kode}</dd>
            </div>
            <div>
              <dt>Area / kejadian</dt>
              <dd>
                {data.insiden} · {data.tahun}
              </dd>
            </div>
            <div>
              <dt>Koordinat</dt>
              <dd className="mono">{formatKoordinat(data.lat, data.lon)}</dd>
            </div>
            <div>
              <dt>Label referensi dNBR</dt>
              <dd>
                <KelasBadge kelas={data.label_referensi} kecil /> <span className="muted-inline">dari satelit</span>
              </dd>
            </div>
            <div>
              <dt>dNBR</dt>
              <dd>{data.dnbr.toFixed(3)}</dd>
            </div>
            <div>
              <dt>MODIS terbakar</dt>
              <dd>{data.modis ? 'Ya' : 'Tidak'}</dd>
            </div>
            <div>
              <dt>Model</dt>
              <dd>{data.model}</dd>
            </div>
            <div>
              <dt>Diklasifikasi</dt>
              <dd>{formatTanggal(data.diklasifikasi)}</dd>
            </div>
            {data.catatan && (
              <div>
                <dt>Catatan</dt>
                <dd>{data.catatan}</dd>
              </div>
            )}
          </dl>

          {user?.role === 'ahli' ? (
            <button
              className="btn btn-primary btn-block"
              onClick={() => navigate('/verifikasi')}
            >
              <ShieldCheck size={17} /> Buka antrean verifikasi
            </button>
          ) : (
            <Notice tone="info">
              Masuk sebagai ahli untuk mengonfirmasi atau mengoreksi hasil ini.
            </Notice>
          )}

          {data.verifikasi.length > 0 && (
            <div className="verify-history">
              <h3>Riwayat verifikasi</h3>
              {data.verifikasi.map((v) => (
                <div className="verify-item" key={v.id}>
                  <div className="verify-head">
                    <span className={`badge badge-keputusan ${v.keputusan}`}>
                      {v.keputusan === 'dikonfirmasi' ? 'Dikonfirmasi' : 'Dikoreksi'}
                    </span>
                    <strong>{v.kelas_final}</strong>
                  </div>
                  <p>{v.ahli} · {formatTanggal(v.dibuat)}</p>
                  {v.catatan && <blockquote>{v.catatan}</blockquote>}
                  {user?.role === 'ahli' && (
                    <div className="verify-aksi">
                      <button className="btn btn-tiny" onClick={() => setDialog({ jenis: 'ubah-v', v })}>
                        <Pencil size={13} /> Ubah
                      </button>
                      <button
                        className="btn btn-tiny btn-hapus"
                        onClick={() => setDialog({ jenis: 'hapus-v', v })}
                      >
                        <Trash2 size={13} /> Hapus
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </>
  )
}
