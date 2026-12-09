"""Kejadian: daftar, detail, tambah/ubah/hapus, ganti citra, foto, dan thumbnail."""

import json
import re
from collections import OrderedDict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response as RawResponse
from pydantic import BaseModel, Field, field_validator

try:
    from .. import penyimpanan, scenes, store
    from ..model import KELAS
    from ..umum import (
        wajib_user,
        KOLOM_KELAS,
        dengan_bool,
        status_kejadian,
        baris_insiden,
        ambil_scene,
        rapikan_teks,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import penyimpanan
    import scenes
    import store
    from model import KELAS
    from umum import (
        wajib_user,
        KOLOM_KELAS,
        dengan_bool,
        status_kejadian,
        baris_insiden,
        ambil_scene,
        rapikan_teks,
    )


router = APIRouter()


# Thumbnail PNG per kode citra (±100-300 KB). Dibatasi agar memori tidak terus bertambah.
_thumb_cache: "OrderedDict[str, bytes]" = OrderedDict()


MAKS_THUMBNAIL = 32


@router.get("/api/insiden")
def daftar_insiden(request: Request, q: str = "", status: str = ""):
    wajib_user(request)
    with store.koneksi() as db:
        rows = baris_insiden(db)
    if q:
        kata = q.lower()
        rows = [
            r for r in rows
            if kata in r["kode"].lower() or kata in r["nama"].lower() or kata in r["provinsi"].lower()
        ]
    if status:
        rows = [r for r in rows if r["status"].lower() == status.lower()]
    return rows


@router.get("/api/insiden/{insiden_id}")
def detail_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        insiden = db.execute(
            "SELECT i.*, (SELECT f.diunggah FROM foto_kejadian f WHERE f.insiden_id = i.id)"
            " AS foto_diunggah FROM incidents i WHERE i.id = ?",
            (insiden_id,),
        ).fetchone()
        if not insiden:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        titik = db.execute(
            f"SELECT p.*, c.id AS klasifikasi_id, {KOLOM_KELAS}, c.keyakinan, c.probabilitas, c.status,"
            " c.label_referensi, c.dnbr, c.modis, c.model"
            " FROM points p JOIN classifications c ON c.point_id = p.id"
            " WHERE p.insiden_id = ? ORDER BY p.kode",
            (insiden_id,),
        ).fetchall()
    data = dict(insiden)
    data["status"] = status_kejadian(
        sum(1 for t in titik if t["kelas"] == "Tinggi"),
        sum(1 for t in titik if t["kelas"] == "Sedang"),
    )
    data["titik"] = []
    for t in titik:
        item = dengan_bool(dict(t))
        item["probabilitas"] = json.loads(t["probabilitas"])
        data["titik"].append(item)
    data["distribusi"] = [
        {"kelas": k, "jumlah": sum(1 for t in titik if t["kelas"] == k)} for k in KELAS
    ]
    data["menunggu"] = sum(1 for t in titik if t["status"] == "menunggu_ahli")
    data["scene_info"] = ambil_scene(data["scene"]).meta()
    data["citra_unggahan"] = data["scene"] not in scenes.SCENES
    return data


class InsidenUbah(BaseModel):
    nama: str = Field(max_length=120)
    tahun: int = Field(ge=2000, le=2100)
    provinsi: str = Field(max_length=80)
    ringkasan: str = Field(default="", max_length=1000)

    @field_validator("nama")
    @classmethod
    def _nama(cls, v):
        return rapikan_teks(v, 3, "Nama kejadian")

    @field_validator("provinsi")
    @classmethod
    def _provinsi(cls, v):
        return rapikan_teks(v, 3, "Provinsi")

    @field_validator("ringkasan")
    @classmethod
    def _ringkasan(cls, v):
        return v.strip()


class Unggahan(BaseModel):
    """GeoTIFF yang sudah diunggah langsung ke penyimpanan lewat POST /api/unggah/citra."""
    kunci: str = Field(pattern=r"citra/[a-f0-9]{32}\.tif")


class InsidenBaru(InsidenUbah):
    # Pilih salah satu: area citra bawaan (`scene`) atau GeoTIFF unggahan (`citra`).
    scene: str | None = None
    citra: Unggahan | None = None
    # Awalan kode titik (mis. K002 -> K002-01). Default: kode area citra / K berikutnya.
    kode: str | None = Field(default=None, max_length=20)

    @field_validator("kode")
    @classmethod
    def _kode(cls, v):
        if v is None or not v.strip():
            return None
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_]{2,20}", v):
            raise ValueError("Kode hanya huruf, angka, atau garis bawah (2-20 karakter).")
        return v


def _insiden_satu(db, insiden_id):
    rows = baris_insiden(db, "WHERE i.id = ?", (insiden_id,))
    if not rows:
        raise HTTPException(404, "Kejadian tidak ditemukan.")
    return rows[0]


def _kode_insiden_berikutnya(db):
    angka = [
        int(m.group(1))
        for r in db.execute("SELECT kode FROM incidents")
        if (m := re.fullmatch(r"K(\d+)", r["kode"]))
    ]
    return f"K{max(angka, default=0) + 1:03d}"


def _citra_dari_unggahan(db, citra: Unggahan, *, tahun, nama):
    """Validasi GeoTIFF unggahan. Hasil: scene (belum dicatat di basis data)."""
    if db.execute("SELECT 1 FROM citra_unggahan WHERE lokasi = ?", (citra.kunci,)).fetchone():
        raise HTTPException(409, "File citra ini sudah dipakai kejadian lain; unggah ulang.")
    try:
        return store.siapkan_citra(citra.kunci, tahun=tahun, nama=nama)
    except scenes.CitraTidakValid as exc:
        raise HTTPException(400, f"Citra tidak bisa dipakai model: {exc}") from exc
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/api/insiden")
def tambah_insiden(body: InsidenBaru, request: Request):
    user = wajib_user(request)
    if (body.scene is None) == (body.citra is None):
        raise HTTPException(400, "Pilih area citra yang tersedia atau unggah GeoTIFF (salah satu).")
    scene_baru = None
    try:
        with store.koneksi() as db:
            if body.scene is not None:
                scene = scenes.SCENES.get(body.scene)
                if scene is None:
                    raise HTTPException(400, f"Area citra {body.scene} tidak tersedia.")
                dipakai = db.execute("SELECT kode FROM incidents WHERE scene = ?", (scene.kode,)).fetchone()
                if dipakai:
                    raise HTTPException(
                        409, f"Area citra {scene.kode} sudah dipakai kejadian {dipakai['kode']}."
                    )
                kode = body.kode or scene.kode
            else:
                kode = body.kode or _kode_insiden_berikutnya(db)
            if db.execute("SELECT 1 FROM incidents WHERE kode = ?", (kode,)).fetchone():
                raise HTTPException(409, f"Kode kejadian {kode} sudah dipakai.")
            if body.citra is not None:
                scene_baru = _citra_dari_unggahan(db, body.citra, tahun=body.tahun, nama=f"Citra unggahan {kode}")
                store.simpan_citra(db, scene_baru, body.citra.kunci, user["nama"])
                scene = scene_baru
            try:
                insiden_id = store.simpan_insiden(
                    db, scene, kode=kode, nama=body.nama, tahun=body.tahun,
                    provinsi=body.provinsi, ringkasan=body.ringkasan,
                )
            except store.IntegrityError as exc:
                raise HTTPException(409, f"Kode kejadian {kode} sudah dipakai.") from exc
            return _insiden_satu(db, insiden_id)
    except BaseException:
        # Unggahan yang tidak jadi dipakai dibuang dari penyimpanan.
        store.lupakan_scene(scene_baru)
        if body.citra is not None:
            store.buang_berkas([body.citra.kunci])
        raise


@router.post("/api/insiden/{insiden_id}/citra")
def ganti_citra(insiden_id: int, body: Unggahan, request: Request):
    """Ganti citra GeoTIFF yang dipakai model untuk kejadian ini. Semua titiknya
    diklasifikasi ulang; bila ada titik yang tidak tercakup citra baru, dibatalkan (409)."""
    user = wajib_user(request)
    scene_baru = None
    try:
        with store.koneksi() as db:
            insiden = db.execute("SELECT * FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
            if not insiden:
                raise HTTPException(404, "Kejadian tidak ditemukan.")
            scene_baru = _citra_dari_unggahan(
                db, body, tahun=insiden["tahun"], nama=f"Citra unggahan {insiden['kode']}"
            )
            titik = db.execute(
                "SELECT p.id, p.kode, p.lat, p.lon, c.id AS klasifikasi_id FROM points p"
                " JOIN classifications c ON c.point_id = p.id WHERE p.insiden_id = ? ORDER BY p.kode",
                (insiden_id,),
            ).fetchall()
            try:
                jumlah, verifikasi_dihapus = store.klasifikasi_ulang(db, titik, scene_baru)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            store.simpan_citra(db, scene_baru, body.kunci, user["nama"])
            pusat = store.pusat_scene(scene_baru)
            db.execute(
                "UPDATE incidents SET scene = ?, lat = ?, lon = ?, cakupan_ha = ? WHERE id = ?",
                (scene_baru.kode, pusat[0], pusat[1], scene_baru.cakupan_ha, insiden_id),
            )
            buang = store.hapus_citra_bila_yatim(db, insiden["scene"])
    except BaseException:
        store.lupakan_scene(scene_baru)
        store.buang_berkas([body.kunci])
        raise
    store.buang_berkas(buang)
    _thumb_cache.pop(insiden["scene"], None)
    return {
        "ok": True,
        "scene": scene_baru.kode,
        "titik_diklasifikasi_ulang": jumlah,
        "verifikasi_dihapus": verifikasi_dihapus,
    }


@router.put("/api/insiden/{insiden_id}/foto")
async def unggah_foto(insiden_id: int, request: Request):
    user = wajib_user(request)
    data = await request.body()
    if not data:
        raise HTTPException(400, "Foto kosong.")
    if len(data) > store.MAKS_FOTO_BYTE:
        raise HTTPException(413, "Foto lebih dari 4 MB.")
    try:
        jpeg, lebar, tinggi = store.olah_foto(data)
    except store.FotoTidakValid as exc:
        raise HTTPException(400, str(exc)) from exc
    with store.koneksi() as db:
        if not db.execute("SELECT 1 FROM incidents WHERE id = ?", (insiden_id,)).fetchone():
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        try:
            diunggah, buang = store.simpan_foto(db, insiden_id, jpeg, lebar, tinggi, user["nama"])
        except penyimpanan.GagalPenyimpanan as exc:
            raise HTTPException(502, str(exc)) from exc
    store.buang_berkas(buang)
    return {"ok": True, "foto_diunggah": diunggah, "lebar": lebar, "tinggi": tinggi}


@router.get("/api/insiden/{insiden_id}/foto")
def foto_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT lokasi FROM foto_kejadian WHERE insiden_id = ?", (insiden_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Kejadian ini belum punya foto.")
    p = penyimpanan.aktif()
    try:
        url = p.url_unduh(row["lokasi"])
        if url:  # Supabase: browser mengambil langsung dari Storage (tautan berlaku 1 jam)
            return RedirectResponse(url, status_code=302, headers={"Cache-Control": "private, max-age=300"})
        return FileResponse(
            p.path_lokal(row["lokasi"]), media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )
    except penyimpanan.BerkasTidakAda as exc:
        raise HTTPException(404, "File foto tidak ditemukan di penyimpanan.") from exc
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, str(exc)) from exc


@router.delete("/api/insiden/{insiden_id}/foto")
def hapus_foto(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        buang = store.hapus_foto(db, insiden_id)
        if not buang:
            raise HTTPException(404, "Kejadian ini belum punya foto.")
    store.buang_berkas(buang)
    return {"ok": True}


@router.put("/api/insiden/{insiden_id}")
def ubah_insiden(insiden_id: int, body: InsidenUbah, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        n = db.execute(
            "UPDATE incidents SET nama = ?, tahun = ?, provinsi = ?, ringkasan = ? WHERE id = ?",
            (body.nama, body.tahun, body.provinsi, body.ringkasan, insiden_id),
        ).rowcount
        if not n:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        return _insiden_satu(db, insiden_id)


@router.delete("/api/insiden/{insiden_id}")
def hapus_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        insiden = db.execute("SELECT scene FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
        if not insiden:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        ids = [r["id"] for r in db.execute("SELECT id FROM points WHERE insiden_id = ?", (insiden_id,))]
        terhapus = store.hapus_titik(db, ids)
        buang = store.hapus_foto(db, insiden_id)
        db.execute("DELETE FROM incidents WHERE id = ?", (insiden_id,))
        # Citra unggahan milik kejadian ini ikut dihapus; citra bawaan tetap.
        buang += store.hapus_citra_bila_yatim(db, insiden["scene"])
    store.buang_berkas(buang)
    _thumb_cache.pop(insiden["scene"], None)
    return {"ok": True, "titik_terhapus": terhapus}


@router.get("/api/insiden/{insiden_id}/thumbnail")
def thumbnail(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT scene FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Kejadian tidak ditemukan.")
    kode = row["scene"]
    png = _thumb_cache.get(kode)
    if png is None:
        png = scenes.thumbnail_png(ambil_scene(kode))
        _thumb_cache[kode] = png
        while len(_thumb_cache) > MAKS_THUMBNAIL:
            _thumb_cache.popitem(last=False)
    else:
        _thumb_cache.move_to_end(kode)
    return RawResponse(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
