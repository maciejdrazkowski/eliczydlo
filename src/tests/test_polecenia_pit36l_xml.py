"""Adapter okna i strony dla pliku XML PIT-36L.

`klienci.polecenia.zapisz_xml_pit36l` woła tę samą usługę co CLI `podatki
pit36l-xml`, a wydruk kontrolny jest jednym tekstem dla trzech powłok:
konsola wypisuje dokładnie to, co adapter oddaje oknu i stronie."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.klienci import polecenia
from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki.wzory_pit36l import wzor_dla_roku
from tests.stare_fikstury import kontekst_testowy, oznacz_profil_vat, zasiej_koszt_kpir, zasiej_zbieg_tytulow
from tests.test_pit36l_xml import _GOLDEN_2026, _config, _zbuduj_rok_2026


def _baza(tmp_path: Path, **config):
    plik_config = _config(tmp_path, **config)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    return plik_config, cfg, conn


def _zbuduj_rok_strata_2026(conn) -> None:
    """Rok 2026 od 14.07 ze stratą: sam koszt 5 000 zł w sierpniu, bez przychodu,
    zerowe remanenty i wszystkie miesiące zamknięte. Dochód roku −5 000 zł."""
    zasiej_zbieg_tytulow(conn)
    oznacz_profil_vat(conn, kod_urzedu_skarbowego="0202")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    zasiej_koszt_kpir(conn, "2026-08", Decimal("5000"))
    for m in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )


def test_adapter_zapisuje_plik_przy_stracie_ze_strata_w_poz_31(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    _zbuduj_rok_strata_2026(conn)

    wynik = polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()

    assert wynik.pozycje.kwota("P_31") == Decimal("5000")
    wydruk = polecenia.wydruk_kontrolny_xml_pit36l(wynik)
    assert "| P_31 |" in wydruk and "| P_30 |" in wydruk
    assert wynik.sciezka.is_file()


def test_strata_5000_adapter_zapisuje_plik_zgodny_z_xsd_z_kwota_w_poz_31(tmp_path: Path):
    # Strata 5 000 zł w 2026 r. (sam koszt, bez przychodu): poz. 31 to 5 000,00 zł, a plik przechodzi XSD wzoru
    # roku. Adapter oddaje to samo oknu i stronie, więc ta droga musi dać plik, a nie odmowę.
    _plik_config, cfg, conn = _baza(tmp_path)
    _zbuduj_rok_strata_2026(conn)

    wynik = polecenia.zapisz_xml_pit36l(cfg, conn, 2026, kontekst=kontekst_testowy())
    conn.close()

    assert wynik.pozycje.kwota("P_31") == Decimal("5000")
    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / wzor_dla_roku(2026).plik_xsd).waliduj(wynik.xml).ok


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

    with pytest.raises(PodatkiError) as blad:
        polecenia.zapisz_xml_pit36l(cfg, conn, 2031, kontekst=kontekst_testowy())
    conn.close()

    assert blad.value.kod == "podatki.brak_wzoru_dla_roku"
    assert not (cfg.sciezka("biezace") / "2031" / "deklaracje" / "2031-pit36l.xml").exists()


def test_odmowa_nieobslugiwanego_zeznania_idzie_do_klienta_jako_wyjatek_domenowy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _plik_config, cfg, conn = _baza(tmp_path)

    def odmowa(*_a, **_k):
        raise PodatkiError("Rok 2026 kończy się stratą.")

    monkeypatch.setattr(polecenia.uslugi_podatki, "zeznanie_pit36l_xml", odmowa)

    with pytest.raises(PodatkiError, match="stratą"):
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
