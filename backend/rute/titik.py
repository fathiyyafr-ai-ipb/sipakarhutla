"""Titik observasi: daftar, detail, tambah (ekstraksi + inferensi CNN), ubah, hapus, patch."""

import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response as RawResponse
from pydantic import BaseModel, Field, field_validator

try:
    from .. import penyimpanan, scenes, store
    from ..model import KELAS, MODEL_NAMA, klasifikasi_patch
    from ..umum import (
        wajib_user,
        KOLOM_KELAS,
        dengan_bool,
        ambil_scene,
        baris_titik,
        KELAS_EFEKTIF,
        galat_duplikat,
        rapikan_teks,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import penyimpanan
    import scenes
    import store
    from model import KELAS, MODEL_NAMA, klasifikasi_patch
    from umum import (
        wajib_user,
        KOLOM_KELAS,
        dengan_bool,
        ambil_scene,
        baris_titik,
        KELAS_EFEKTIF,
        galat_duplikat,
        rapikan_teks,
    )


router = APIRouter()


@router.get("/api/titik")
def daftar_titik(request: Request, insiden_id: int | None = None, kelas: str = "", status: str = ""):
    wajib_user(request)
    # Filter langsung di SQL supaya basis data tidak mengirim semua titik setiap kali.
    syarat, nilai = [], []
    if insiden_id:
        syarat.append("p.insiden_id = ?")
        nilai.append(insiden_id)
    if kelas:
        syarat.append(f"LOWER({KELAS_EFEKTIF}) = ?")
        nilai.append(kelas.lower())
    if status:
        syarat.append("c.status = ?")
        nilai.append(status)
    where = "WHERE " + " AND ".join(syarat) if syarat else ""
    with store.koneksi() as db:
        return baris_titik(db, where, nilai)


@router.get("/api/titik/{point_id}")
def detail_titik(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute(
            "SELECT p.*, i.kode AS insiden, i.id AS insiden_id, i.nama AS insiden_nama,"
            " i.provinsi, i.tahun,"
            f" c.id AS klasifikasi_id, {KOLOM_KELAS}, c.probabilitas, c.keyakinan, c.status,"
            " c.label_referensi, c.dnbr, c.modis, c.model, c.dibuat AS diklasifikasi"
            " FROM points p JOIN incidents i ON i.id = p.insiden_id"
            " JOIN classifications c ON c.point_id = p.id WHERE p.id = ?",
            (point_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Titik tidak ditemukan.")
        verifikasi = db.execute(
            "SELECT v.*, u.nama AS ahli FROM verifications v JOIN users u ON u.id = v.user_id"
            " WHERE v.classification_id = ? ORDER BY v.id DESC",
            (row["klasifikasi_id"],),
        ).fetchall()
    data = dengan_bool(dict(row))
    data["probabilitas"] = json.loads(row["probabilitas"])
    data["lat"] = round(row["lat"], 5)
    data["lon"] = round(row["lon"], 5)
    data["verifikasi"] = [dict(v) for v in verifikasi]
    data["scene_info"] = ambil_scene(data["scene"]).meta()
    return data


class TitikBaru(BaseModel):
    # Nama lokasi (desa/kecamatan), wajib. Kode titik selalu dibuat server.
    nama: str = Field(max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    insiden_id: int | None = None
    catatan: str = Field(default="", max_length=500)

    @field_validator("nama")
    @classmethod
    def rapikan_nama(cls, nilai: str) -> str:
        nilai = " ".join(nilai.split())
        if len(nilai) < 3:
            raise ValueError("Nama lokasi minimal 3 karakter.")
        return nilai


@router.post("/api/titik")
def tambah_titik(body: TitikBaru, request: Request):
    user = wajib_user(request)
    with store.koneksi() as db:
        if body.insiden_id:
            insiden = db.execute("SELECT * FROM incidents WHERE id = ?", (body.insiden_id,)).fetchone()
            if not insiden:
                raise HTTPException(404, "Kejadian tidak ditemukan.")
            scene = ambil_scene(insiden["scene"])
            posisi = scenes.baris_kolom(scene, body.lat, body.lon)
            if posisi is None:
                raise HTTPException(
                    400,
                    f"Koordinat berada di luar area citra {scene.kode}. "
                    f"Batas: {scene.lat_min:.4f}–{scene.lat_max:.4f} L, "
                    f"{scene.lon_min:.4f}–{scene.lon_max:.4f} B.",
                )
        else:
            scene, posisi = scenes.cari_scene(body.lat, body.lon, store.scene_kandidat(db))
            if scene is None:
                raise HTTPException(
                    400,
                    "Koordinat berada di luar area citra kejadian yang tersedia. "
                    "Pilih kejadian yang mencakup titik ini, atau tambahkan kejadian dengan citranya.",
                )
            insiden = db.execute("SELECT * FROM incidents WHERE scene = ?", (scene.kode,)).fetchone()
            if not insiden:
                # points.insiden_id NOT NULL: titik tanpa kejadian belum bisa disimpan.
                raise HTTPException(400, f"Belum ada kejadian untuk area citra {scene.kode}.")
        # Cek duplikat sebelum ekstraksi & inferensi supaya tidak membuang waktu.
        dekat = store.cari_titik_dekat(db, body.lat, body.lon)
        if dekat:
            raise galat_duplikat(dekat["kode"], dekat["jarak_m"])
        try:
            titik = scenes.ekstrak(scene, *posisi)
        except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
            raise HTTPException(400, str(exc)) from exc
        hasil = klasifikasi_patch([titik["patch"]])[0]
        try:
            point_id, kode, klasifikasi_id, status = store.simpan_titik(
                db,
                insiden_id=insiden["id"],
                kode_insiden=insiden["kode"],
                nama=body.nama,
                lat=body.lat,
                lon=body.lon,
                scene=scene.kode,
                catatan=body.catatan.strip() or f"Ditambahkan oleh {user['nama']}.",
                hasil=hasil,
                titik=titik,
                # Diulang di dalam kunci tulis untuk menutup celah balapan.
                cek_duplikat=True,
            )
        except store.TitikDuplikat as exc:
            raise galat_duplikat(exc.titik_ada, exc.jarak_m) from exc
    return {
        "id": point_id,
        "kode": kode,
        "klasifikasi_id": klasifikasi_id,
        "nama": body.nama,
        "kelas": hasil["kelas"],
        "keyakinan": hasil["keyakinan"],
        "status": status,
        "scene": scene.kode,
    }


class TitikUbah(BaseModel):
    nama: str = Field(max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    catatan: str = Field(default="", max_length=500)

    @field_validator("nama")
    @classmethod
    def _nama(cls, v):
        return rapikan_teks(v, 3, "Nama lokasi")


# Pergeseran di bawah ini dianggap koordinat tidak berubah (pembulatan tampilan).
GESER_MIN_M = 1.0


@router.put("/api/titik/{point_id}")
def ubah_titik(point_id: int, body: TitikUbah, request: Request):
    """Ubah nama/catatan; bila koordinat berubah, titik diklasifikasi ulang
    dan verifikasi lamanya dihapus (tidak berlaku untuk patch baru)."""
    wajib_user(request)
    with store.koneksi() as db:
        lama = db.execute(
            "SELECT p.*, c.id AS klasifikasi_id FROM points p"
            " JOIN classifications c ON c.point_id = p.id WHERE p.id = ?",
            (point_id,),
        ).fetchone()
        if not lama:
            raise HTTPException(404, "Titik tidak ditemukan.")
        dipindah = store.jarak_m(lama["lat"], lama["lon"], body.lat, body.lon) >= GESER_MIN_M
        verifikasi_dihapus = 0
        if dipindah:
            scene = ambil_scene(lama["scene"])
            posisi = scenes.baris_kolom(scene, body.lat, body.lon)
            if posisi is None:
                raise HTTPException(
                    400,
                    f"Koordinat baru berada di luar area citra {scene.kode}. "
                    f"Batas: {scene.lat_min:.4f}–{scene.lat_max:.4f} L, "
                    f"{scene.lon_min:.4f}–{scene.lon_max:.4f} B.",
                )
            dekat = store.cari_titik_dekat(db, body.lat, body.lon, kecuali_id=point_id)
            if dekat:
                raise galat_duplikat(dekat["kode"], dekat["jarak_m"])
            try:
                titik = scenes.ekstrak(scene, *posisi)
            except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
                raise HTTPException(400, str(exc)) from exc
            hasil = klasifikasi_patch([titik["patch"]])[0]
            verifikasi_dihapus = db.execute(
                "DELETE FROM verifications WHERE classification_id = ?", (lama["klasifikasi_id"],)
            ).rowcount
            db.execute(
                "UPDATE classifications SET kelas = ?, probabilitas = ?, keyakinan = ?, status = ?,"
                " label_referensi = ?, dnbr = ?, modis = ?, model = ?, dibuat = ? WHERE id = ?",
                (
                    hasil["kelas"],
                    json.dumps(hasil["probabilitas"]),
                    hasil["keyakinan"],
                    store.status_dari_keyakinan(hasil["keyakinan"]),
                    KELAS[titik["label_index"]],
                    titik["dnbr"],
                    1 if titik["modis"] else 0,
                    MODEL_NAMA,
                    store.sekarang(),
                    lama["klasifikasi_id"],
                ),
            )
        db.execute(
            "UPDATE points SET nama = ?, catatan = ?, lat = ?, lon = ? WHERE id = ?",
            (
                body.nama,
                body.catatan.strip(),
                body.lat if dipindah else lama["lat"],
                body.lon if dipindah else lama["lon"],
                point_id,
            ),
        )
    return {"ok": True, "diklasifikasi_ulang": dipindah, "verifikasi_dihapus": verifikasi_dihapus}


@router.delete("/api/titik/{point_id}")
def hapus_titik(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        if not store.hapus_titik(db, [point_id]):
            raise HTTPException(404, "Titik tidak ditemukan.")
    return {"ok": True}


@router.get("/api/titik/{point_id}/patch.png")
def patch(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT scene, lat, lon FROM points WHERE id = ?", (point_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Titik tidak ditemukan.")
    scene = ambil_scene(row["scene"])
    posisi = scenes.baris_kolom(scene, row["lat"], row["lon"])
    if posisi is None:
        raise HTTPException(404, "Koordinat titik tidak valid.")
    try:
        titik = scenes.ekstrak(scene, *posisi)
    except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
        raise HTTPException(404, str(exc)) from exc
    return RawResponse(
        scenes.patch_png(titik["rgb10"]), media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/api/scene-areas")
def scene_areas(request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        contoh = {
            r["scene"]: dict(r)
            for r in db.execute(
                "SELECT scene, lat, lon, kode FROM points WHERE id IN"
                " (SELECT MIN(id) FROM points GROUP BY scene)"
            )
        }
        insiden = {
            r["scene"]: {"id": r["id"], "kode": r["kode"]}
            for r in db.execute("SELECT id, kode, scene FROM incidents")
        }
    # Area bawaan + citra unggahan yang dipakai kejadian.
    daftar = list(scenes.SCENES.values())
    for kode in sorted(set(insiden) - set(scenes.SCENES)):
        try:
            daftar.append(scenes.ambil(kode))
        except (KeyError, penyimpanan.GagalPenyimpanan):
            continue  # citra hilang/tak terjangkau: area lain tetap ditampilkan
    hasil = []
    for scene in daftar:
        contoh_titik = contoh.get(scene.kode)
        hasil.append(
            {
                **scene.meta(),
                "unggahan": scene.kode not in scenes.SCENES,
                "insiden": insiden.get(scene.kode),
                "contoh": (
                    {"lat": round(contoh_titik["lat"], 5), "lon": round(contoh_titik["lon"], 5),
                     "kode": contoh_titik["kode"]}
                    if contoh_titik
                    else None
                ),
            }
        )
    return hasil
