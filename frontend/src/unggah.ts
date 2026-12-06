import { api } from './api'

/** Vercel membatasi badan permintaan ±4,5 MB, jadi file besar dikirim per potongan 3 MB. */
const POTONGAN = 3 * 1024 * 1024
export const MAKS_CITRA_MB = 80
export const FOTO_SISI_MAKS = 2048

export interface Unggahan {
  upload_id: string
  jumlah: number
}

function idUnggahan() {
  const acak = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(acak, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** Kirim file per potongan; dirakit server saat dipakai (tambah kejadian / ganti citra). */
export async function unggahBertahap(file: Blob, onProgress?: (persen: number) => void): Promise<Unggahan> {
  if (file.size > MAKS_CITRA_MB * 1024 * 1024) {
    throw new Error(`File citra lebih dari ${MAKS_CITRA_MB} MB.`)
  }
  const upload_id = idUnggahan()
  const jumlah = Math.max(1, Math.ceil(file.size / POTONGAN))
  for (let i = 0; i < jumlah; i++) {
    const isi = file.slice(i * POTONGAN, (i + 1) * POTONGAN)
    await api(`/api/unggah/${upload_id}/${i}`, {
      method: 'PUT',
      body: isi,
      headers: { 'Content-Type': 'application/octet-stream' },
    })
    onProgress?.(Math.round(((i + 1) / jumlah) * 100))
  }
  return { upload_id, jumlah }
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
