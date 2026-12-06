import { useEffect, useMemo, useState } from 'react'
import { ImagePlus, Loader2, Trash2, Upload } from 'lucide-react'
import { api, ApiError } from '../api'
import { MAKS_CITRA_MB, kecilkanFoto, unggahBertahap, unggahFoto, urlFoto } from '../unggah'
import type {
  DetailTitik,
  Insiden,
  Kelas,
  Pengguna,
  Role,
  SceneArea,
  TitikDuplikatDetail,
  VerifikasiRecord,
} from '../types'
import { KELAS } from '../types'
import { Modal, Notice } from './ui'

const rapikan = (s: string) => s.trim().replace(/\s+/g, ' ')

/** Pesan galat yang ramah, termasuk 409 titik duplikat. */
export function pesanGalat(err: unknown, cadangan = 'Gagal menyimpan.'): Error {
  if (err instanceof ApiError && err.status === 409) {
    const d = err.detail as Partial<TitikDuplikatDetail> | undefined
    if (d && typeof d === 'object' && d.kode === 'titik_duplikat' && typeof d.jarak_m === 'number') {
      const jarak = d.jarak_m.toLocaleString('id-ID', { maximumFractionDigits: 1 })
      return new Error(`Titik ini berdekatan (± ${jarak} m) dengan titik ${d.titik_ada} yang sudah ada.`)
    }
  }
  return err instanceof Error ? err : new Error(cadangan)
}

async function kirim<T>(path: string, method: 'POST' | 'PUT', body: unknown): Promise<T> {
  try {
    return await api<T>(path, { method, body: JSON.stringify(body) })
  } catch (err) {
    throw pesanGalat(err)
  }
}

// ---------- kejadian ----------

type SumberCitra = 'tersedia' | 'unggah'

export interface InsidenAwal
  extends Pick<
    Insiden,
    'id' | 'kode' | 'nama' | 'tahun' | 'provinsi' | 'ringkasan' | 'scene' | 'foto_diunggah' | 'citra_unggahan'
  > {
  jumlahTitik: number
}

const ukuranMB = (b: number) => (b / 1024 / 1024).toLocaleString('id-ID', { maximumFractionDigits: 1 })

export function InsidenForm({
  awal,
  area,
  onClose,
  onSaved,
}: {
  /** Kosong = tambah kejadian baru. */
  awal?: InsidenAwal
  /** Area citra (wajib saat menambah). */
  area?: SceneArea[]
  onClose: () => void
  /** `catatan`: pesan untuk ditampilkan setelah disimpan (mis. hasil klasifikasi ulang). */
  onSaved: (hasil: Insiden, catatan?: string) => void
}) {
  const kosong = (area ?? []).filter((a) => !a.insiden && !a.unggahan)
  const [sumber, setSumber] = useState<SumberCitra>(kosong.length ? 'tersedia' : 'unggah')
  const [scene, setScene] = useState(kosong[0]?.kode ?? '')
  const [kode, setKode] = useState('')
  const [nama, setNama] = useState(awal?.nama ?? '')
  const [tahun, setTahun] = useState(String(awal?.tahun ?? kosong[0]?.tahun ?? new Date().getFullYear()))
  const [provinsi, setProvinsi] = useState(awal?.provinsi ?? 'Kalimantan')
  const [ringkasan, setRingkasan] = useState(awal?.ringkasan ?? '')
  const [citra, setCitra] = useState<File | null>(null)
  const [foto, setFoto] = useState<File | null>(null)
  const [hapusFoto, setHapusFoto] = useState(false)
  const [langkah, setLangkah] = useState('')

  const pratinjau = useMemo(() => (foto ? URL.createObjectURL(foto) : null), [foto])
  useEffect(
    () => () => {
      if (pratinjau) URL.revokeObjectURL(pratinjau)
    },
    [pratinjau],
  )

  const valid =
    rapikan(nama).length >= 3 &&
    rapikan(provinsi).length >= 3 &&
    Number(tahun) >= 2000 &&
    Boolean(awal || (sumber === 'tersedia' ? scene : citra))

  const kirimCitra = async (file: File) => {
    setLangkah('Mengunggah citra… 0%')
    const hasil = await unggahBertahap(file, (p) => setLangkah(`Mengunggah citra… ${p}%`))
    setLangkah('Memeriksa citra dan menjalankan model…')
    return hasil
  }

  const simpan = async () => {
    const data = {
      nama: rapikan(nama),
      tahun: Number(tahun),
      provinsi: rapikan(provinsi),
      ringkasan: ringkasan.trim(),
    }
    const catatan: string[] = []
    let hasil: Insiden
    try {
      if (awal) {
        // Citra dulu: paling mungkin gagal (mis. ada titik di luar citra baru).
        if (citra) {
          const r = await kirim<{ titik_diklasifikasi_ulang: number; verifikasi_dihapus: number }>(
            `/api/insiden/${awal.id}/citra`,
            'POST',
            await kirimCitra(citra),
          )
          catatan.push(
            `Citra diganti; ${r.titik_diklasifikasi_ulang} titik diklasifikasi ulang` +
              (r.verifikasi_dihapus ? `, ${r.verifikasi_dihapus} keputusan ahli lama dihapus.` : '.'),
          )
        }
        setLangkah('Menyimpan data kejadian…')
        hasil = await kirim<Insiden>(`/api/insiden/${awal.id}`, 'PUT', data)
      } else {
        const sumberData = sumber === 'tersedia' ? { scene } : { citra: await kirimCitra(citra as File) }
        setLangkah('Menyimpan kejadian…')
        hasil = await kirim<Insiden>('/api/insiden', 'POST', {
          ...data,
          ...sumberData,
          kode: kode.trim() || null,
        })
      }
    } catch (err) {
      setLangkah('')
      throw err
    }
    // Kejadian sudah tersimpan: galat foto dilaporkan tanpa membatalkan.
    try {
      if (foto) {
        setLangkah('Mengunggah foto…')
        await unggahFoto(hasil.id, await kecilkanFoto(foto))
        catatan.push('Foto disimpan.')
      } else if (hapusFoto && awal?.foto_diunggah) {
        await api(`/api/insiden/${hasil.id}/foto`, { method: 'DELETE' })
        catatan.push('Foto dihapus.')
      }
    } catch (err) {
      catatan.push(`Kejadian tersimpan, tetapi foto gagal: ${err instanceof Error ? err.message : 'galat'}`)
    }
    setLangkah('')
    onSaved(hasil, catatan.join(' ') || undefined)
  }

  const fotoLama = Boolean(awal?.foto_diunggah) && !hapusFoto && !foto

  return (
    <Modal
      judul={awal ? `Ubah kejadian ${awal.kode}` : 'Tambah kejadian'}
      deskripsi={
        awal
          ? 'Kode kejadian tetap karena dipakai sebagai awalan kode titik.'
          : 'Kejadian memakai satu citra Sentinel-2 untuk model: area yang tersedia, atau GeoTIFF hasil skrip Earth Engine Sipakarhutla.'
      }
      labelSimpan={awal ? 'Simpan perubahan' : 'Tambah kejadian'}
      nonaktif={!valid}
      onClose={onClose}
      onSubmit={simpan}
    >
      {!awal && (
        <>
          <div className="pilihan-sumber" role="radiogroup" aria-label="Sumber citra untuk model">
            <label className={sumber === 'tersedia' ? 'aktif' : ''}>
              <input
                type="radio"
                name="sumber-citra"
                checked={sumber === 'tersedia'}
                onChange={() => setSumber('tersedia')}
                disabled={kosong.length === 0}
              />
              <span>
                Area citra tersedia
                <small>{kosong.length ? `${kosong.length} area belum dipakai` : 'semua sudah dipakai'}</small>
              </span>
            </label>
            <label className={sumber === 'unggah' ? 'aktif' : ''}>
              <input
                type="radio"
                name="sumber-citra"
                checked={sumber === 'unggah'}
                onChange={() => setSumber('unggah')}
              />
              <span>
                Unggah GeoTIFF
                <small>citra baru dari Earth Engine</small>
              </span>
            </label>
          </div>
          {sumber === 'tersedia' ? (
            <label className="field">
              <span>Area citra</span>
              <select
                value={scene}
                onChange={(e) => {
                  setScene(e.target.value)
                  const a = area?.find((x) => x.kode === e.target.value)
                  if (a) setTahun(String(a.tahun))
                }}
              >
                {kosong.map((a) => (
                  <option key={a.kode} value={a.kode}>
                    {a.kode} · {a.tahun}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <BerkasCitra file={citra} onChange={setCitra} />
          )}
          <label className="field">
            <span>Kode kejadian (opsional)</span>
            <input
              value={kode}
              onChange={(e) => setKode(e.target.value.toUpperCase())}
              placeholder={sumber === 'tersedia' ? scene || 'K002' : 'otomatis, mis. K008'}
              maxLength={20}
            />
          </label>
        </>
      )}

      <label className="field">
        <span>
          Nama kejadian<span className="field-wajib">*</span>
        </span>
        <input value={nama} onChange={(e) => setNama(e.target.value)} maxLength={120} required />
      </label>
      <div className="field-row">
        <label className="field">
          <span>Tahun</span>
          <input
            type="number"
            value={tahun}
            onChange={(e) => setTahun(e.target.value)}
            min={2000}
            max={2100}
            required
          />
        </label>
        <label className="field">
          <span>
            Provinsi<span className="field-wajib">*</span>
          </span>
          <input value={provinsi} onChange={(e) => setProvinsi(e.target.value)} maxLength={80} required />
        </label>
      </div>
      <label className="field">
        <span>Ringkasan</span>
        <textarea value={ringkasan} onChange={(e) => setRingkasan(e.target.value)} rows={2} maxLength={1000} />
      </label>

      <div className="field">
        <span>Foto area pasca karhutla (opsional)</span>
        <div className="foto-pilih">
          {(pratinjau || (fotoLama && awal)) && (
            <img
              src={pratinjau ?? urlFoto(awal!.id, awal!.foto_diunggah)}
              alt="Pratinjau foto kejadian"
              className="foto-pratinjau"
            />
          )}
          <div className="foto-aksi">
            <label className="btn btn-tiny">
              <ImagePlus size={13} /> {foto || fotoLama ? 'Ganti foto' : 'Pilih foto'}
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp"
                hidden
                onChange={(e) => {
                  setFoto(e.target.files?.[0] ?? null)
                  setHapusFoto(false)
                  e.target.value = ''
                }}
              />
            </label>
            {foto && (
              <button type="button" className="btn btn-tiny" onClick={() => setFoto(null)}>
                Batalkan
              </button>
            )}
            {fotoLama && (
              <button type="button" className="btn btn-tiny btn-hapus" onClick={() => setHapusFoto(true)}>
                <Trash2 size={13} /> Hapus foto
              </button>
            )}
            {hapusFoto && !foto && (
              <span className="field-hint">
                Foto akan dihapus.{' '}
                <button type="button" className="link-btn" onClick={() => setHapusFoto(false)}>
                  Urungkan
                </button>
              </span>
            )}
          </div>
        </div>
        <small className="field-hint">
          JPG, PNG, atau WebP dari kamera, drone, atau tangkapan layar. Hanya untuk tampilan; tidak mengubah
          hasil model. Diperkecil otomatis sebelum diunggah.
        </small>
      </div>

      {awal && (
        <div className="field">
          <span>Citra untuk model</span>
          <small className="field-hint">
            Sekarang: {awal.citra_unggahan ? 'GeoTIFF unggahan' : `citra bawaan area ${awal.scene}`}. Ganti bila ada
            citra yang lebih jernih (lebih sedikit awan/kabut).
          </small>
          <BerkasCitra file={citra} onChange={setCitra} label="GeoTIFF pengganti (opsional)" />
          {citra && (
            <Notice tone="warning">
              {awal.jumlahTitik} titik di kejadian ini akan diklasifikasi ulang dari citra baru, dan keputusan ahli
              untuk titik-titik itu dihapus. Bila ada titik di luar citra baru, penggantian dibatalkan.
            </Notice>
          )}
        </div>
      )}

      {langkah && (
        <p className="langkah" role="status">
          <Loader2 size={14} className="spin" /> {langkah}
        </p>
      )}
    </Modal>
  )
}

function BerkasCitra({
  file,
  onChange,
  label = 'File GeoTIFF',
}: {
  file: File | null
  onChange: (f: File | null) => void
  label?: string
}) {
  const [galat, setGalat] = useState('')
  return (
    <div className="field">
      <span>{label}</span>
      <div className="foto-aksi">
        <label className="btn btn-tiny">
          <Upload size={13} /> {file ? 'Ganti file' : 'Pilih file .tif'}
          <input
            type="file"
            accept=".tif,.tiff,image/tiff"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null
              e.target.value = ''
              if (f && f.size > MAKS_CITRA_MB * 1024 * 1024) {
                setGalat(`File ${ukuranMB(f.size)} MB; maksimal ${MAKS_CITRA_MB} MB.`)
                return
              }
              setGalat('')
              onChange(f)
            }}
          />
        </label>
        {file && (
          <>
            <span className="nama-berkas">
              {file.name} · {ukuranMB(file.size)} MB
            </span>
            <button type="button" className="btn btn-tiny" onClick={() => onChange(null)}>
              Batalkan
            </button>
          </>
        )}
      </div>
      {galat ? (
        <small className="form-error">{galat}</small>
      ) : (
        <small className="field-hint">
          6 pita (R, G, B, kelas, dNBR×1000, MODIS), UTM, resolusi 10 m — sama dengan ekspor skrip Earth Engine.
        </small>
      )}
    </div>
  )
}

// ---------- titik ----------

export function TitikForm({
  titik,
  onClose,
  onSaved,
}: {
  titik: Pick<DetailTitik, 'id' | 'kode' | 'nama' | 'catatan' | 'lat' | 'lon' | 'verifikasi'>
  onClose: () => void
  onSaved: (hasil: { diklasifikasi_ulang: boolean; verifikasi_dihapus: number }) => void
}) {
  const [nama, setNama] = useState(titik.nama)
  const [catatan, setCatatan] = useState(titik.catatan)
  const [lat, setLat] = useState(String(titik.lat))
  const [lon, setLon] = useState(String(titik.lon))
  const dipindah = Number(lat) !== titik.lat || Number(lon) !== titik.lon
  const angkaValid = Number.isFinite(Number(lat)) && Number.isFinite(Number(lon)) && lat !== '' && lon !== ''

  return (
    <Modal
      judul={`Ubah titik ${titik.kode}`}
      deskripsi="Kode titik tetap. Mengubah koordinat akan mengklasifikasi ulang titik dari citra."
      labelSimpan={dipindah ? 'Simpan & klasifikasi ulang' : 'Simpan perubahan'}
      nonaktif={rapikan(nama).length < 3 || !angkaValid}
      onClose={onClose}
      onSubmit={async () => {
        const hasil = await kirim<{ diklasifikasi_ulang: boolean; verifikasi_dihapus: number }>(
          `/api/titik/${titik.id}`,
          'PUT',
          { nama: rapikan(nama), catatan: catatan.trim(), lat: Number(lat), lon: Number(lon) },
        )
        onSaved(hasil)
      }}
    >
      <label className="field">
        <span>
          Nama lokasi (desa/kecamatan)<span className="field-wajib">*</span>
        </span>
        <input value={nama} onChange={(e) => setNama(e.target.value)} maxLength={120} required />
      </label>
      <div className="field-row">
        <label className="field">
          <span>Latitude</span>
          <input value={lat} onChange={(e) => setLat(e.target.value)} inputMode="decimal" required />
        </label>
        <label className="field">
          <span>Longitude</span>
          <input value={lon} onChange={(e) => setLon(e.target.value)} inputMode="decimal" required />
        </label>
      </div>
      {dipindah && (
        <Notice tone="warning">
          Koordinat berubah: model akan menilai ulang patch di lokasi baru
          {titik.verifikasi.length > 0 &&
            `, dan ${titik.verifikasi.length} keputusan ahli untuk titik ini akan dihapus`}
          .
        </Notice>
      )}
      <label className="field">
        <span>Catatan</span>
        <textarea value={catatan} onChange={(e) => setCatatan(e.target.value)} rows={3} maxLength={500} />
      </label>
    </Modal>
  )
}

// ---------- verifikasi ----------

export function VerifikasiForm({
  verifikasi,
  onClose,
  onSaved,
}: {
  verifikasi: VerifikasiRecord
  onClose: () => void
  onSaved: () => void
}) {
  const [kelas, setKelas] = useState<Kelas>(verifikasi.kelas_final)
  const [catatan, setCatatan] = useState(verifikasi.catatan)
  return (
    <Modal
      judul="Ubah keputusan verifikasi"
      deskripsi={`Keputusan oleh ${verifikasi.ahli}. Status dikonfirmasi/dikoreksi dihitung ulang dari kelas model.`}
      onClose={onClose}
      onSubmit={async () => {
        await kirim(`/api/verifikasi/${verifikasi.id}`, 'PUT', { kelas_final: kelas, catatan: catatan.trim() })
        onSaved()
      }}
    >
      <label className="field">
        <span>Kelas final</span>
        <select value={kelas} onChange={(e) => setKelas(e.target.value as Kelas)}>
          {KELAS.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Catatan</span>
        <textarea value={catatan} onChange={(e) => setCatatan(e.target.value)} rows={3} maxLength={500} />
      </label>
    </Modal>
  )
}

// ---------- pengguna ----------

export function PenggunaForm({
  awal,
  onClose,
  onSaved,
}: {
  /** Kosong = tambah pengguna. */
  awal?: Pengguna
  onClose: () => void
  onSaved: (hasil: Pengguna) => void
}) {
  const [username, setUsername] = useState(awal?.username ?? '')
  const [nama, setNama] = useState(awal?.nama ?? '')
  const [role, setRole] = useState<Role>(awal?.role ?? 'petugas')
  const [password, setPassword] = useState('')

  const usernameValid = /^[a-z0-9_.]{3,32}$/.test(username.trim().toLowerCase())
  const sandiValid = awal ? password === '' || password.length >= 6 : password.length >= 6
  const valid = usernameValid && rapikan(nama).length >= 3 && sandiValid

  return (
    <Modal
      judul={awal ? `Ubah pengguna ${awal.username}` : 'Tambah pengguna'}
      labelSimpan={awal ? 'Simpan perubahan' : 'Tambah pengguna'}
      nonaktif={!valid}
      onClose={onClose}
      onSubmit={async () => {
        const data = {
          username: username.trim().toLowerCase(),
          nama: rapikan(nama),
          role,
          password: password || null,
        }
        const hasil = awal
          ? await kirim<Pengguna>(`/api/pengguna/${awal.id}`, 'PUT', data)
          : await kirim<Pengguna>('/api/pengguna', 'POST', data)
        onSaved(hasil)
      }}
    >
      <div className="field-row">
        <label className="field">
          <span>
            Nama pengguna<span className="field-wajib">*</span>
          </span>
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            maxLength={32}
            autoComplete="off"
            required
          />
          <small className="field-hint">Huruf kecil, angka, titik, atau garis bawah.</small>
        </label>
        <label className="field">
          <span>Peran</span>
          <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
            <option value="petugas">Petugas lapangan</option>
            <option value="ahli">Ahli verifikasi</option>
          </select>
        </label>
      </div>
      <label className="field">
        <span>
          Nama lengkap<span className="field-wajib">*</span>
        </span>
        <input value={nama} onChange={(e) => setNama(e.target.value)} maxLength={80} required />
      </label>
      <label className="field">
        <span>
          Kata sandi{!awal && <span className="field-wajib">*</span>}
        </span>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          maxLength={128}
          autoComplete="new-password"
          placeholder={awal ? 'Kosongkan bila tidak diganti' : 'Minimal 6 karakter'}
        />
      </label>
    </Modal>
  )
}
