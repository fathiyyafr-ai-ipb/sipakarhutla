import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  ArrowUpRight,
  CalendarDays,
  Compass,
  Layers,
  MapPin,
  Pencil,
  PlusCircle,
  Satellite,
  ShieldQuestion,
  Trash2,
} from 'lucide-react'
import { api } from '../api'
import { useApi } from '../hooks'
import { persen, useKonfigurasi } from '../konfigurasi'
import { InsidenForm } from '../components/forms'
import { urlFoto } from '../unggah'
import type { DetailInsiden } from '../types'
import { KELAS, WARNA_KELAS } from '../types'
import {
  ConfidenceBar,
  DikoreksiTag,
  EmptyState,
  ErrorState,
  KelasBadge,
  Konfirmasi,
  Loader,
  Notice,
  PageHeader,
  StatusInsidenBadge,
  StatusKlasifikasiBadge,
  formatKoordinat,
  formatTanggal,
} from '../components/ui'

export default function InsidenDetail() {
  const { id } = useParams()
  const { data, loading, error, reload } = useApi<DetailInsiden>(id ? `/api/insiden/${id}` : null)
  const { ambang } = useKonfigurasi()
  const navigate = useNavigate()
  const lokasi = useLocation()
  const [dialog, setDialog] = useState<'ubah' | 'hapus' | null>(null)
  const [info, setInfo] = useState<string>(() => (lokasi.state as { info?: string } | null)?.info ?? '')

  if (loading) return <Loader label="Memuat detail kejadian…" />
  if (error || !data) return <ErrorState message={error ?? 'Kejadian tidak ditemukan.'} onRetry={reload} />

  const { scene_info: scene } = data

  return (
    <>
      <Link to="/insiden" className="back-link">
        <ArrowLeft size={15} /> Semua kejadian
      </Link>

      <PageHeader
        eyebrow={`Kejadian ${data.kode} · ${data.tahun}`}
        title={data.nama}
        description={data.ringkasan}
        actions={
          <>
            <StatusInsidenBadge status={data.status} />
            <button className="btn btn-ghost" onClick={() => setDialog('ubah')}>
              <Pencil size={16} /> Ubah
            </button>
            <button className="btn btn-ghost btn-hapus" onClick={() => setDialog('hapus')}>
              <Trash2 size={16} /> Hapus
            </button>
            <Link to={`/titik/baru?insiden=${data.id}`} className="btn btn-primary">
              <PlusCircle size={17} /> Tambah titik
            </Link>
          </>
        }
      />

      {info && <Notice tone="success">{info}</Notice>}

      {dialog === 'ubah' && (
        <InsidenForm
          awal={{ ...data, jumlahTitik: data.titik.length }}
          onClose={() => setDialog(null)}
          onSaved={(_, catatan) => {
            setDialog(null)
            setInfo(`Perubahan kejadian ${data.kode} disimpan.${catatan ? ` ${catatan}` : ''}`)
            reload()
          }}
        />
      )}
      {dialog === 'hapus' && (
        <Konfirmasi
          judul={`Hapus kejadian ${data.kode}?`}
          labelHapus="Hapus kejadian"
          onClose={() => setDialog(null)}
          onConfirm={async () => {
            await api(`/api/insiden/${data.id}`, { method: 'DELETE' })
            navigate('/insiden')
          }}
        >
          {data.titik.length > 0
            ? `${data.titik.length} titik di kejadian ini, beserta hasil klasifikasi dan keputusan ahlinya, ikut terhapus. Tindakan ini tidak bisa dibatalkan.`
            : 'Tindakan ini tidak bisa dibatalkan.'}{' '}
          {data.citra_unggahan
            ? 'Foto dan citra GeoTIFF unggahan kejadian ini juga ikut dihapus.'
            : `Citra bawaan area ${data.scene} tidak dihapus dan bisa dipakai lagi untuk kejadian baru.`}
        </Konfirmasi>
      )}

      <div className="meta-row">
        <span>
          <MapPin size={14} /> {data.provinsi}
        </span>
        <span>
          <CalendarDays size={14} /> {data.tahun}
        </span>
        <span>
          <Layers size={14} /> {data.cakupan_ha.toLocaleString('id-ID')} ha cakupan
        </span>
        <span>
          <Satellite size={14} /> Sentinel-2 · {scene.zona_utm}
        </span>
      </div>

      {data.foto_diunggah && (
        <figure className="card foto-kejadian">
          <img src={urlFoto(data.id, data.foto_diunggah)} alt={`Foto area pasca karhutla ${data.kode}`} />
          <figcaption>
            Foto area pasca karhutla · diunggah {formatTanggal(data.foto_diunggah)}. Hanya dokumentasi; model
            menilai dari citra satelit di bawah.
          </figcaption>
        </figure>
      )}

      <section className="detail-grid">
        <div className="card scene-card">
          <div className="scene-frame">
            <img
              src={`/api/insiden/${data.id}/thumbnail?v=${data.scene}`}
              alt={`Citra RGB area ${data.kode}`}
            />
            <span className="scene-tag">
              {data.citra_unggahan ? 'Komposit RGB · citra unggahan' : 'Komposit RGB'}
            </span>
          </div>
          <div className="scene-caption">
            <div>
              <strong>Citra area {data.kode}</strong>
              <p>
                {scene.lat_min.toFixed(4)}–{scene.lat_max.toFixed(4)} L ·{' '}
                {scene.lon_min.toFixed(4)}–{scene.lon_max.toFixed(4)} B
              </p>
            </div>
            <span className="chip-soft">{scene.cakupan_ha.toLocaleString('id-ID')} ha</span>
          </div>
        </div>

        <div className="card summary-card">
          <div className="card-head">
            <div>
              <h2>Ringkasan keparahan</h2>
              <p>{data.titik.length} titik sudah diklasifikasi model.</p>
            </div>
          </div>
          <div className="class-rows">
            {KELAS.map((k) => {
              const jumlah = data.distribusi.find((d) => d.kelas === k)?.jumlah ?? 0
              const porsi = data.titik.length ? (jumlah / data.titik.length) * 100 : 0
              return (
                <div className="class-row" key={k}>
                  <span className="dot" style={{ background: WARNA_KELAS[k] }} />
                  <span className="class-name">{k}</span>
                  <div className="class-bar">
                    <span style={{ width: `${porsi}%`, background: WARNA_KELAS[k] }} />
                  </div>
                  <b>{jumlah}</b>
                </div>
              )
            })}
          </div>

          {data.menunggu > 0 ? (
            <Link to="/verifikasi" className="inline-alert">
              <ShieldQuestion size={17} />
              <span>
                <strong>{data.menunggu} titik menunggu ahli</strong>
                <small>Keyakinan model di bawah {persen(ambang)}.</small>
              </span>
              <ArrowUpRight size={15} />
            </Link>
          ) : (
            <div className="inline-ok">Semua titik sudah cukup yakin atau terverifikasi.</div>
          )}

          <dl className="coord-list">
            <div>
              <dt>Pusat area</dt>
              <dd>{formatKoordinat(data.lat, data.lon)}</dd>
            </div>
            <div>
              <dt>Zona UTM</dt>
              <dd>{scene.zona_utm}</dd>
            </div>
            <div>
              <dt>Tahun citra</dt>
              <dd>{data.tahun}</dd>
            </div>
          </dl>
        </div>
      </section>

      <div className="card">
        <div className="card-head">
          <div>
            <h2>Titik observasi</h2>
            <p>Klik titik untuk melihat probabilitas dan riwayat verifikasi.</p>
          </div>
          <span className="chip-soft">{data.titik.length} titik</span>
        </div>

        {data.titik.length === 0 ? (
          <EmptyState
            title="Belum ada titik di area ini"
            description="Tambahkan titik untuk menjalankan model pada citra area ini."
            action={
              <Link className="btn btn-primary" to={`/titik/baru?insiden=${data.id}`}>
                <PlusCircle size={16} /> Tambah titik
              </Link>
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Titik</th>
                  <th>Kelas</th>
                  <th>Keyakinan</th>
                  <th>dNBR</th>
                  <th>Status</th>
                  <th aria-label="Aksi" />
                </tr>
              </thead>
              <tbody>
                {data.titik.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <Link to={`/titik/${t.id}`} className="table-link">
                        {t.kode}
                      </Link>
                      <small className="cell-sub">
                        {formatKoordinat(t.lat, t.lon)}
                      </small>
                    </td>
                    <td>
                      <KelasBadge kelas={t.kelas} kecil />
                      {t.dikoreksi && <DikoreksiTag kelasModel={t.kelas_model} />}
                    </td>
                    <td>
                      <ConfidenceBar value={t.keyakinan} kelas={t.kelas} />
                    </td>
                    <td>{t.dnbr.toFixed(3)}</td>
                    <td>
                      <StatusKlasifikasiBadge status={t.status} />
                    </td>
                    <td className="cell-action">
                      <Link to={`/titik/${t.id}`} className="icon-btn" aria-label={`Buka ${t.kode}`}>
                        <Compass size={16} />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  )
}
