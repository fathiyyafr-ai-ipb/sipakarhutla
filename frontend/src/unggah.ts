import { api, ApiError } from './api'

/** Batas satu file citra (paket gratis Supabase Storage). Server memeriksa ulang. */
export const MAKS_CITRA_MB = 50
export const FOTO_SISI_MAKS = 2048

export interface Unggahan {
  /** Kunci berkas di penyimpanan, mis. `citra/3f2a….tif`. */
  kunci: string
}

interface TujuanUnggah {
  kunci: string
  url: string
  metode: 'PUT'
  headers: Record<string, string>
  penyimpanan: 'lokal' | 'supabase'
}

/** Unggah GeoTIFF langsung ke penyimpanan (Supabase Storage lewat URL bertanda tangan,
 *  atau folder lokal lewat API). File tidak lewat Vercel, jadi tidak kena batas 4,5 MB. */
export async function unggahCitra(file: File, onProgress?: (persen: number) => void): Promise<Unggahan> {
  if (file.size > MAKS_CITRA_MB * 1024 * 1024) {
    throw new Error(`File citra lebih dari ${MAKS_CITRA_MB} MB.`)
  }
  const tujuan = await api<TujuanUnggah>('/api/unggah/citra', {
    method: 'POST',
    body: JSON.stringify({ ukuran: file.size }),
  })
  await new Promise<void>((selesai, gagal) => {
    const xhr = new XMLHttpRequest()
    xhr.open(tujuan.metode, tujuan.url)
    // Cookie sesi hanya untuk API sendiri (penyimpanan lokal), tidak ke Supabase.
    xhr.withCredentials = tujuan.url.startsWith('/')
    for (const [k, v] of Object.entries(tujuan.headers)) xhr.setRequestHeader(k, v)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) return selesai()
      let pesan = `Unggah citra gagal (HTTP ${xhr.status}).`
      try {
        const b = JSON.parse(xhr.responseText)
        pesan = b.detail ?? b.message ?? b.error ?? pesan
      } catch {
        /* bukan JSON */
      }
      gagal(new ApiError(xhr.status, String(pesan)))
    }
    xhr.onerror = () => gagal(new Error('Koneksi terputus saat mengunggah citra.'))
    xhr.send(file)
  })
  return { kunci: tujuan.kunci }
}

/** Perkecil foto di browser (maks FOTO_SISI_MAKS px, JPEG) supaya cepat diunggah
 *  dan di bawah batas 4 MB. Orientasi EXIF diterapkan; metadata lain tidak ikut. */
export async function kecilkanFoto(file: File): Promise<Blob> {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) {
    throw new Error('Format foto harus JPG, PNG, atau WebP.')
  }
  const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
  const skala = Math.min(1, FOTO_SISI_MAKS / Math.max(bitmap.width, bitmap.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bitmap.width * skala)
  canvas.height = Math.round(bitmap.height * skala)
  canvas.getContext('2d')!.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
  bitmap.close()
  const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, 'image/jpeg', 0.88))
  if (!blob) throw new Error('Foto tidak bisa diproses.')
  return blob
}

export async function unggahFoto(insidenId: number, foto: Blob) {
  return api<{ foto_diunggah: string }>(`/api/insiden/${insidenId}/foto`, {
    method: 'PUT',
    body: foto,
    headers: { 'Content-Type': foto.type || 'image/jpeg' },
  })
}

export function urlFoto(insidenId: number, versi: string | null) {
  return `/api/insiden/${insidenId}/foto?v=${encodeURIComponent(versi ?? '')}`
}
