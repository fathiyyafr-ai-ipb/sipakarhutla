import { useEffect, useState } from 'react'
import { api } from './api'

/** Pengaturan publik dari server (`GET /api/konfigurasi`). */
export interface Konfigurasi {
  /** Akun demo ditampilkan di layar masuk. */
  demo: boolean
  /** Ambang keyakinan model (0–1); di bawahnya titik masuk antrean ahli. */
  ambang: number
}

/** Dipakai sampai server menjawab (atau bila permintaan gagal). */
const SEMENTARA: Konfigurasi = { demo: false, ambang: 0.6 }

let simpanan: Promise<Konfigurasi> | null = null

/** Diambil sekali per halaman dibuka, lalu dipakai bersama semua komponen. */
function muat(): Promise<Konfigurasi> {
  simpanan ??= api<Konfigurasi>('/api/konfigurasi').catch(() => {
    simpanan = null // coba lagi lain kali
    return SEMENTARA
  })
  return simpanan
}

export function useKonfigurasi(): Konfigurasi {
  const [nilai, setNilai] = useState<Konfigurasi>(SEMENTARA)
  useEffect(() => {
    let aktif = true
    muat().then((k) => {
      if (aktif) setNilai(k)
    })
    return () => {
      aktif = false
    }
  }, [])
  return nilai
}

/** 0.6 -> "60%" */
export function persen(nilai: number) {
  return `${Math.round(nilai * 100)}%`
}
