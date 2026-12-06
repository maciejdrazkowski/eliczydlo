"""Adapter okna i strony dla pliku XML PIT-36L.

`klienci.polecenia.zapisz_xml_pit36l` woła tę samą usługę co CLI `podatki
pit36l-xml`, a wydruk kontrolny jest jednym tekstem dla trzech powłok:
konsola wypisuje dokładnie to, co adapter oddaje oknu i stronie."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.podatki.pit36l_xml import ZeznanieNieobslugiwaneError
from eliczydlo.podatki.wzory_pit36l import BrakWzoruDlaRokuError
from tests.conftest import kontekst_testowy
from tests.test_pit36l_xml import _GOLDEN_2026, _config, _zbuduj_rok_2026


def _baza(tmp_path: Path, **config):
    plik_config = _config(tmp_path, **config)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    return plik_config, cfg, conn


def test_adapter_zapisuje_ten_sam_plik_co_usluga_i_oddaje_sha256(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    _zbuduj_rok_2026(conn)

    wynik = polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()

    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert wynik.sciezka == sciezka
    assert sciezka.read_bytes() == wynik.xml == _GOLDEN_2026.read_bytes()
    assert wynik.sha256 == hashlib.sha256(wynik.xml).hexdigest()


def test_wydruk_kontrolny_adaptera_to_dokladnie_wyjscie_cli(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path)
    _zbuduj_rok_2026(conn)
    wynik = polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()
    wydruk = polecenia.wydruk_kontrolny_xml_pit36l(wynik)
    capsys.readouterr()

    kod = main(["--config", str(plik_config), "podatki", "pit36l-xml", "--rok", "2026"])

    assert kod == 0
    assert capsys.readouterr().out == wydruk + "\n"
    assert f"SHA-256: {wynik.sha256}" in wydruk
    assert f"Zapisano: {wynik.sciezka}" in wydruk
    assert "ul. Testowa 1, 00-001 Testowo" in wydruk
    assert "| P_28 |" in wydruk and "| PIT/B " in wydruk


def test_zdanie_o_wysylce_przez_wlasciciela_jest_jedno_dla_okna_i_strony():
    assert "wysyła właściciel sam" in polecenia.ZDANIE_WYSYLKA_XML_PIT36L


def test_adapter_odmawia_z_nazwa_klucza_i_bez_pliku(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path, bez="adres_zamieszkania")
    _zbuduj_rok_2026(conn)

    with pytest.raises(RuntimeError, match="adres_zamieszkania"):
        polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()

    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_adapter_przepuszcza_odmowe_rok_bez_wzoru(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    _zbuduj_rok_2026(conn)

    with pytest.raises(BrakWzoruDlaRokuError):
        polecenia.zapisz_xml_pit36l(cfg, conn, 2031, kontekst=kontekst_testowy())
    conn.close()


def test_odmowa_nieobslugiwanego_zeznania_idzie_do_klienta_jako_wyjatek_domenowy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _plik_config, cfg, conn = _baza(tmp_path)

    def odmowa(*_a, **_k):
        raise ZeznanieNieobslugiwaneError("Rok 2026 kończy się stratą.")

    monkeypatch.setattr(polecenia.uslugi_podatki, "zeznanie_pit36l_xml", odmowa)

    with pytest.raises(ZeznanieNieobslugiwaneError, match="stratą"):
        polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()


def test_zly_format_daty_urodzenia_odmowa_bez_wartosci_w_komunikacie(tmp_path: Path):
    plik_config = _config(tmp_path)
    plik_config.write_text(
        plik_config.read_text(encoding="utf-8").replace(
            'data_urodzenia = "1990-01-01"', 'data_urodzenia = "1990-13-45-TAJNE"'
        ),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)

    with pytest.raises(KonfiguracjaError) as blad:
        polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()

    assert "data_urodzenia" in str(blad.value)
    assert "TAJNE" not in str(blad.value) and "1990" not in str(blad.value)
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()
