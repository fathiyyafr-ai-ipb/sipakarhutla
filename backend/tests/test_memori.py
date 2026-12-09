"""Tes batas memori: ukuran citra unggahan, cache citra, dan cache thumbnail."""

import dataclasses

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main, scenes
from backend.rute import insiden

from .test_titik import _insiden, _login


def _data_palsu(byte):
    piksel = byte // 10  # rgb 3 + kelas 2 + dnbr 4 + modis 1 = 10 byte per piksel
    return scenes.SceneData(
        rgb=np.zeros((piksel, 3), np.uint8),
        kelas=np.zeros(piksel, np.int16),
        dnbr=np.zeros(piksel, np.float32),
        modis=np.zeros(piksel, bool),
    )


@pytest.fixture
def cache_kosong(monkeypatch):
    monkeypatch.setattr(scenes, "_cache", scenes.OrderedDict())
    return scenes._cache


def test_citra_terlalu_besar_ditolak_sebelum_dibaca():
    besar = dataclasses.replace(scenes.SCENES["K002"], kode="UBESAR", tinggi=5000, lebar=4000)
    with pytest.raises(scenes.CitraTidakValid, match="terlalu besar"):
        scenes.validasi(besar)  # 20 juta piksel; file tidak sempat dibaca
    assert "UBESAR" not in scenes._cache


def test_cache_citra_dibatasi_byte(cache_kosong, monkeypatch):
    monkeypatch.setattr(scenes, "MAKS_CACHE_BYTE", 1000)
    scenes._simpan_cache("A", _data_palsu(400))
    scenes._simpan_cache("B", _data_palsu(400))
    assert list(cache_kosong) == ["A", "B"]
    scenes._simpan_cache("C", _data_palsu(400))  # 1200 > 1000 -> A (paling lama) dibuang
    assert list(cache_kosong) == ["B", "C"]
    # Satu citra yang sendirian melebihi batas tetap disimpan (sedang dipakai).
    scenes._simpan_cache("D", _data_palsu(5000))
    assert list(cache_kosong) == ["D"]


def test_cache_citra_dibatasi_jumlah(cache_kosong):
    for kode in "ABCD":
        scenes._simpan_cache(kode, _data_palsu(10))
    assert list(cache_kosong) == ["B", "C", "D"]


def test_citra_lolos_validasi_masuk_cache(cache_kosong):
    salinan = dataclasses.replace(scenes.SCENES["K003"], kode="UUJI")
    scenes.validasi(salinan)
    assert "UUJI" in cache_kosong


def test_thumbnail_dibuang_saat_kejadian_dihapus(db_path):
    with TestClient(main.app) as c:
        _login(c, "petugas", "petugas123")
        k = _insiden(c, "K004")
        assert c.get(f"/api/insiden/{k['id']}/thumbnail").status_code == 200
        assert k["scene"] in insiden._thumb_cache
        assert c.delete(f"/api/insiden/{k['id']}").status_code == 200
        assert k["scene"] not in insiden._thumb_cache


def test_cache_thumbnail_dibatasi(db_path, monkeypatch):
    monkeypatch.setattr(insiden, "_thumb_cache", scenes.OrderedDict())
    monkeypatch.setattr(insiden, "MAKS_THUMBNAIL", 2)
    with TestClient(main.app) as c:
        _login(c, "petugas", "petugas123")
        for kode in ("K002", "K003", "K004"):
            assert c.get(f"/api/insiden/{_insiden(c, kode)['id']}/thumbnail").status_code == 200
    assert list(insiden._thumb_cache) == ["K003", "K004"]
