"""Dokument wewnętrzny w rejestrze VAT: nieodpłatne przekazanie towaru, użycie
towaru i nieodpłatne świadczenie usługi (art. 7 ust. 2, art. 8 ust. 2 ustawy o VAT)
oraz progi prezentów (art. 7 ust. 3 i 4).

Oczekiwane kwoty liczone RĘCZNIE, nie funkcją programu. VAT = podstawa × stawka / 100,
zaokrąglone do grosza:
- towar 500,00 zł × 23 % = 115,00 zł (podstawa to cena nabycia, art. 29a ust. 2),
- prezent 15,00 zł, cena jednostkowa 15 zł nie przekracza 20 zł, poza ewidencją:
  wyłączenie z art. 7 ust. 2 (art. 7 ust. 4 pkt 2), VAT 0 zł,
- usługa 200,00 zł × 23 % = 46,00 zł (podstawa to koszt świadczenia, art. 29a ust. 5).

Testy jadą przez `uslugi.rejestr_vat.zapisz_dokument_wewnetrzny` (kontekst i zapis
w jednej transakcji), a wiersz JPK sprawdzają przez `jpk.dane.zbierz` i
`jpk.v7m.wiersz_sprzedazy`. Jeden test CLI idzie przez `main(argv)`."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import zegar
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane, v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

_OKRES = "2026-12"
_DATA = "2026-12-10"


@pytest.fixture(autouse=True)
def _zegar_po_datach_testow(monkeypatch):
    """Daty dokumentów w tych testach są z 2026 i 2027 r., a odmowa daty z przyszłości zależy od zegaru maszyny,
    więc zegar programu stoi po nich. Test odmowy podmienia go sam."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 12, 31, 10, 0).astimezone())


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(cfg):
    polaczenie = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: dokument wewnetrzny")


def _zapisz(cfg, conn, **kwargs):
    domyslne = {
        "kontekst": _kontekst(),
        "data_zdarzenia": _DATA,
        "nazwa_odbiorcy": "Anna Nowak",
    }
    return uslugi_rejestr_vat.zapisz_dokument_wewnetrzny(cfg, conn, **(domyslne | kwargs))


def _liczba_wierszy(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM rejestr_vat_wewnetrzny").fetchone()[0]


def test_towar_500_zl_daje_k19_500_i_k20_115(cfg, conn):
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    assert wynik.kwoty == {"k_19": Decimal("500.00"), "k_20": Decimal("115.00")}
    assert wynik.podatek == Decimal("115.00")
    assert wynik.powod_braku_vat is None
    assert wynik.okres == _OKRES
    assert wynik.dowod == "WEW/2026/0001"
    wiersz = conn.execute(
        "SELECT k_19, k_20, k_15, k_17, dowod_sprzedazy FROM rejestr_vat_wewnetrzny WHERE id = ?",
        (wynik.rejestr_id,),
    ).fetchone()
    assert tuple(wiersz) == ("500.00", "115.00", None, None, "WEW/2026/0001")


def test_zapis_dokumentu_zostawia_wpis_w_dzienniku_z_kwotami(cfg, conn):
    # Przekazanie 500,00 zł × 23 % = 115,00 zł (ręcznie): zapis idzie do dziennika w tej samej transakcji.
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.zapis'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, dane_po = wpisy[0]
    po = json.loads(dane_po)
    assert (encja, encja_id) == ("rejestr_vat_wewnetrzny", wynik.rejestr_id)
    assert po["dowod_sprzedazy"] == "WEW/2026/0001"
    assert (Decimal(po["k_19"]), Decimal(po["k_20"])) == (Decimal("500.00"), Decimal("115.00"))


def test_numer_dokumentu_rosnie_w_roku(cfg, conn):
    _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="10,00", stawka="23", odliczenie="tak")
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="10,00", stawka="23", odliczenie="tak")

    assert wynik.dowod == "WEW/2026/0002"


def test_dokument_wchodzi_do_jpk_jako_wew_bez_ksef(cfg, conn):
    _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    okres = dane.zbierz(conn, _OKRES)

    wiersze = [w for w in okres.sprzedaz if w.typ_dokumentu == "WEW"]
    assert len(wiersze) == 1
    wiersz = wiersze[0]
    assert wiersz.nr_kontrahenta == "BRAK"
    assert wiersz.nazwa_kontrahenta == "Anna Nowak"
    assert wiersz.dowod_sprzedazy == "WEW/2026/0001"
    assert wiersz.znacznik == "DI"
    assert wiersz.kwoty == {"k_19": Decimal("500.00"), "k_20": Decimal("115.00")}
    assert okres.k_19 == Decimal("500.00")
    assert okres.k_20 == Decimal("115.00")

    ewidencja = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(ewidencja, wiersz)
    assert ewidencja.find(".//TypDokumentu").text == "WEW"
    # WEW to dowód inny niż faktura (DI), nie faktura spoza KSeF (BFK).
    assert ewidencja.find(".//DI").text == "1"
    assert ewidencja.find(".//BFK") is None
    assert ewidencja.find(".//K_20").text == "115.00"
    assert ewidencja.find(".//NrKSeF") is None


def test_prezent_15_zl_poza_ewidencja_daje_zero(cfg, conn):
    wynik = _zapisz(
        cfg,
        conn,
        rodzaj="prezent",
        wartosc="15,00",
        stawka="23",
        ilosc="1",
        odliczenie="tak",
        ewidencja="nie",
    )

    assert wynik.kwoty == {}
    assert wynik.podatek == Decimal("0")
    assert "art. 7 ust. 4 pkt 2" in wynik.powod_braku_vat
    assert _liczba_wierszy(conn) == 1, "dokument dostaje numer, także gdy VAT nie powstaje"
    okres = dane.zbierz(conn, _OKRES)
    assert not [w for w in okres.sprzedaz if w.typ_dokumentu == "WEW"]
    assert okres.k_20 == Decimal("0")


def test_prezent_ponad_roczny_limit_odmawia_i_wskazuje_wczesniejsze(cfg, conn):
    """60 zł + 40 zł = 100 zł: w granicy z art. 7 ust. 4 pkt 1, więc oba wyłączone. Kolejny 1 zł daje 101 zł:
    przepis nie wyłącza wtedy żadnego z tych prezentów. Dwa wcześniejsze są w rejestrze bez VAT, więc program
    odmawia i wskazuje je (razem 101,00 zł, nie 1,00 zł × 23 % = 0,23 zł), a nic nie zapisuje."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(cfg, conn, wartosc="60,00", **kw)
    drugi = _zapisz(cfg, conn, wartosc="40,00", **kw)
    assert pierwszy.powod_braku_vat is not None
    assert drugi.powod_braku_vat is not None

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, wartosc="1,00", **kw)

    komunikat = str(blad.value)
    assert f"{pierwszy.dowod} z 2026-12-10 (60.00 zł)" in komunikat
    assert f"{drugi.dowod} z 2026-12-10 (40.00 zł)" in komunikat
    assert "razem dadzą 101.00 zł" in komunikat
    assert _liczba_wierszy(conn) == 2


def test_odmowa_limitu_podaje_daty_zdarzen_i_droge_z_korekta_jpk(cfg, conn):
    """N3: odmowa pokazuje datę zdarzenia przy każdym wskazanym numerze, każe wpisać ponownie z tą samą datą zdarzenia
    co anulowany dokument (art. 19a ust. 1 ustawy o VAT) i wskazuje korektę JPK za okres, który już złożono. Ręcznie:
    60 zł z 10.12.2026 i 40 zł z 11.12.2026, razem 100 zł; kolejny 1 zł daje 101 zł, więc odmowa wskazuje oba."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(cfg, conn, wartosc="60,00", **kw)
    drugi = _zapisz(cfg, conn, wartosc="40,00", data_zdarzenia="2026-12-11", **kw)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, wartosc="1,00", **kw)

    komunikat = str(blad.value)
    assert f"{pierwszy.dowod} z 2026-12-10 (60.00 zł)" in komunikat
    assert f"{drugi.dowod} z 2026-12-11 (40.00 zł)" in komunikat
    assert "z tą samą datą zdarzenia co anulowany dokument (art. 19a ust. 1 ustawy o VAT)" in komunikat
    assert "Jeśli JPK za ten okres jest już złożony, złóż jego korektę." in komunikat


def test_nazwa_osoby_liczy_sie_bez_wzgledu_na_wielkosc_liter_i_odstepy(cfg, conn):
    """„Anna Nowak” 60 zł i „  anna   NOWAK ” 40 zł to jedna osoba: razem 100 zł, oba wyłączone. Kolejny 1 zł
    dla „ANNA NOWAK” przekracza limit, więc odmowa. Przy porównaniu dokładnym każdy zapis miałby osobny limit."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(cfg, conn, nazwa_odbiorcy="Anna Nowak", wartosc="60,00", **kw)
    drugi = _zapisz(cfg, conn, nazwa_odbiorcy="  anna   NOWAK ", wartosc="40,00", **kw)
    assert pierwszy.powod_braku_vat is not None
    assert drugi.powod_braku_vat is not None

    with pytest.raises(NieprawidloweDaneError):
        _zapisz(cfg, conn, nazwa_odbiorcy="ANNA NOWAK", wartosc="1,00", **kw)


def _anuluj(cfg, conn, dowod: str, powod: str = "pomyłka przy wpisie") -> str:
    return uslugi_rejestr_vat.anuluj_dokument_wewnetrzny(
        cfg, conn, kontekst=_kontekst(), dowod=dowod, powod=powod
    )


def test_anulowany_dokument_wypada_z_jpk_a_numer_sie_nie_zwalnia(cfg, conn):
    """Towar 5000 zamiast 500: po anulowaniu JPK nie ma tego wiersza, a poprawny dokument
    dostaje kolejny numer (WEW/2026/0002), bo numer anulowanego zostaje zajety. K_19 = 500,00."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    assert [w.dowod_sprzedazy for w in dane.zbierz(conn, _OKRES).sprzedaz if w.typ_dokumentu == "WEW"] == [
        "WEW/2026/0001"
    ]

    assert _anuluj(cfg, conn, pomylka.dowod) == "Anulowano WEW/2026/0001. Poprawny dokument wystaw od nowa."

    okres = dane.zbierz(conn, _OKRES)
    assert [w.dowod_sprzedazy for w in okres.sprzedaz if w.typ_dokumentu == "WEW"] == []
    assert okres.k_19 == Decimal("0")
    poprawny = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    assert poprawny.dowod == "WEW/2026/0002"
    assert dane.zbierz(conn, _OKRES).k_19 == Decimal("500.00")
    assert _liczba_wierszy(conn) == 2


def test_anulowany_prezent_nie_zuzywa_limitu_rocznego(cfg, conn):
    """Prezent 90 zł w ewidencji, anulowany: limit 100 zł jest znowu pusty. Wtedy 60 zł i 40 zł
    mieszczą się w granicy z art. 7 ust. 4 pkt 1 (oba wyłączone). Bez filtra anulowany 90 zł
    liczyłoby się w limit i 60 zł wychodziłoby ponad limit."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pomylka = _zapisz(cfg, conn, wartosc="90,00", **kw)
    _anuluj(cfg, conn, pomylka.dowod)

    pierwszy = _zapisz(cfg, conn, wartosc="60,00", **kw)
    drugi = _zapisz(cfg, conn, wartosc="40,00", **kw)

    assert pierwszy.powod_braku_vat is not None
    assert drugi.powod_braku_vat is not None


def test_anulowanie_odmawia_bez_powodu_i_drugi_raz(cfg, conn):
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    with pytest.raises(NieprawidloweDaneError, match="wymaga powodu"):
        _anuluj(cfg, conn, wynik.dowod, powod="   ")
    _anuluj(cfg, conn, wynik.dowod)
    with pytest.raises(NieprawidloweDaneError, match="już anulowany"):
        _anuluj(cfg, conn, wynik.dowod, powod="drugi raz")


def test_anulowanie_po_nieistniejacym_numerze_odmawia_bez_zmian(cfg, conn):
    _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    with pytest.raises(NieprawidloweDaneError, match="Brak dokumentu wewnętrznego WEW/2026/0009"):
        _anuluj(cfg, conn, "WEW/2026/0009")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_wewnetrzny WHERE anulowany_powod IS NULL").fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.anulowanie'"
    ).fetchone()[0] == 0


def test_anulowanie_zostawia_slad_w_dzienniku_z_kwotami_i_powodem(cfg, conn):
    """Anulowanie wpisuje do dziennika dane przed (w tym kwoty K) i po (numer, powód) w tej samej
    transakcji. Bez tego JPK traci wiersz i nie wiadomo, kiedy ani dlaczego."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    _anuluj(cfg, conn, pomylka.dowod, powod="pomyłka: 5000 zamiast 500")

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.anulowanie'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, przed, po = wpisy[0]
    assert (encja, encja_id) == ("rejestr_vat_wewnetrzny", pomylka.rejestr_id)
    przed = json.loads(przed)
    assert przed["dowod_sprzedazy"] == "WEW/2026/0001"
    assert przed["anulowany_powod"] is None
    assert (przed["k_19"], przed["k_20"]) == ("5000.00", "1150.00")
    assert json.loads(po) == {"dowod_sprzedazy": "WEW/2026/0001", "anulowany_powod": "pomyłka: 5000 zamiast 500"}


def test_zapis_dokumentu_zostawia_wpis_w_dzienniku_z_numerem_i_kwotami(cfg, conn):
    """Zapis WEW wpisuje do dziennika numer, okres i kwoty K w tej samej transakcji (AGENTS, reguła 3).
    Ręcznie: przekazanie 500,00 zł na 23 % z prawem do odliczenia: VAT 115,00 zł, K_19 500,00, K_20 115,00."""
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.zapis'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, po = wpisy[0]
    assert (encja, encja_id) == ("rejestr_vat_wewnetrzny", wynik.rejestr_id)
    po = json.loads(po)
    assert po["dowod_sprzedazy"] == "WEW/2026/0001"
    assert po["k_19"] == "500.00"
    assert po["k_20"] == "115.00"


def _zamknij_miesiac(conn, okres: str) -> None:
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES (?)", (okres,))
    conn.commit()


def test_zapis_wew_w_zamknietym_miesiacu_odmawia_bez_wiersza(cfg, conn):
    _zamknij_miesiac(conn, _OKRES)

    with pytest.raises(NieprawidloweDaneError, match="jest zamknięty") as blad:
        _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert "CO ZROBIĆ: JPK za 2026-12 nie jest złożony" in str(blad.value)
    assert _liczba_wierszy(conn) == 0


def test_zapis_wew_w_zamknietym_miesiacu_z_jpk_podaje_korekte_w_ciagu_14_dni(cfg, conn):
    _zamknij_miesiac(conn, _OKRES)
    _zloz_jpk(conn, "JPK_V7M", _OKRES)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    assert "CO ZROBIĆ: JPK za 2026-12 jest już przyjęty" in str(blad.value)
    assert "w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT)" in str(blad.value)
    assert _liczba_wierszy(conn) == 0


def test_anulowanie_wew_w_zamknietym_miesiacu_odmawia_i_nie_anuluje(cfg, conn):
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zamknij_miesiac(conn, _OKRES)

    with pytest.raises(NieprawidloweDaneError, match="Anulowanie dokumentu WEW wpisuje się") as blad:
        _anuluj(cfg, conn, pomylka.dowod)

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert conn.execute("SELECT anulowany_powod FROM rejestr_vat_wewnetrzny").fetchone() == (None,)


def test_anulowanie_wew_w_zamknietym_miesiacu_kaze_usunac_wpis_z_jpk(cfg, conn):
    """Wycofanie usuwa wpis z JPK, więc odmowa każe go usunąć poza programem, a nie dopisać. Miesiąc zamknięty, JPK
    za niego nie złożony: zdanie o JPK to "usuń ją z tego JPK poza programem, przed złożeniem"."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zamknij_miesiac(conn, _OKRES)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _anuluj(cfg, conn, pomylka.dowod)

    assert "usuń ją z tego JPK poza programem, przed złożeniem." in str(blad.value)
    assert "dopisz" not in str(blad.value)


def test_zamkniety_miesiac_nie_blokuje_zapisu_w_otwartym(cfg, conn):
    _zamknij_miesiac(conn, "2026-11")

    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    assert wynik.okres == _OKRES


def test_zapis_wew_w_otwartym_miesiacu_z_jpk_dopisuje_korekte(cfg, conn):
    _zloz_jpk(conn, "JPK_V7M", _OKRES)

    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    assert wynik.uwaga == (
        "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
        " (art. 109 ust. 3e ustawy o VAT)."
    )
    assert wynik.opis.endswith(wynik.uwaga)


def _zloz_jpk(conn, rodzaj: str, okres: str, status: str = "przyjete") -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, '2027-01-20', ?, 'recznie')",
        (rodzaj, okres, status),
    )
    conn.commit()


def test_anulowanie_bez_przyjetego_jpk_nie_przypomina_o_korekcie(cfg, conn):
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7M", _OKRES, status="odrzucone")

    assert _anuluj(cfg, conn, pomylka.dowod) == "Anulowano WEW/2026/0001. Poprawny dokument wystaw od nowa."


def test_anulowanie_za_miesiac_z_przyjetym_jpk_przypomina_o_korekcie(cfg, conn):
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7M", _OKRES)

    assert _anuluj(cfg, conn, pomylka.dowod).endswith(
        "trzeba wysłać korektę ewidencji w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT)."
    )


def test_anulowanie_za_grudzien_z_plikiem_programu_v7k_za_listopad_nie_przypomina_o_korekcie(cfg, conn):
    """Plik programu za listopad niesie ewidencję tylko listopada. Dokument z 10.12.2026 nie jest w tym pliku,
    więc nie ma czego korygować: zdania o korekcie nie ma."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_v7k_z_programu(conn, "2026-11")

    assert "14 dni" not in _anuluj(cfg, conn, pomylka.dowod)


def test_anulowanie_za_grudzien_z_wpisem_recznym_v7k_za_listopad_przypomina_o_korekcie(cfg, conn):
    """Wpis ręczny nie mówi, za który miesiąc jest, więc obejmuje cały kwartał (październik-grudzień)."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7K", "2026-11")

    assert "14 dni" in _anuluj(cfg, conn, pomylka.dowod)


def test_anulowanie_za_grudzien_z_przyjetym_v7k_za_grudzien_przypomina_o_korekcie(cfg, conn):
    """JPK_V7K za grudzień niesie ewidencję grudnia i deklarację kwartalną, więc dokument z 10.12.2026 jest
    w złożonym pliku i trzeba go skorygować."""
    pomylka = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7K", _OKRES)

    assert "14 dni" in _anuluj(cfg, conn, pomylka.dowod)


def _zloz_v7k_z_programu(conn, okres: str) -> None:
    """Wysyłka programu w `zlozenie`: kanał `jpk_v7k` (gałąź `v_zlozenie` dla wysyłek), nie wpis ręczny."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPK_V7K', ?, '2027-01-20', 'przyjete', 'program')",
        (okres,),
    )
    conn.commit()


def test_v7k_wyslany_przez_program_za_kwiecien_nie_oznacza_maja(cfg, conn):
    _zloz_v7k_z_programu(conn, "2026-04")

    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-04") is True
    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-05") is False
    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-06") is False


def test_v7k_wyslany_przez_program_za_ostatni_miesiac_kwartalu_obejmuje_caly_kwartal(cfg, conn):
    """Plik za czerwiec niesie deklarację kwartalną, więc obejmuje kwartał kwietniowy i majowy, a lipca nie."""
    _zloz_v7k_z_programu(conn, "2026-06")

    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-06") is True
    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-04") is True
    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-05") is True
    assert uslugi_rejestr_vat.jpk_zlozony_za_okres(conn, "2026-07") is False


def test_limit_roczny_liczy_tylko_te_osobe(cfg, conn):
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    _zapisz(cfg, conn, wartosc="90,00", nazwa_odbiorcy="Anna Nowak", **kw)
    inna = _zapisz(cfg, conn, wartosc="90,00", nazwa_odbiorcy="Piotr Zieliński", **kw)

    assert inna.powod_braku_vat is not None, "90 zł innej osoby mieści się w 100 zł"


def test_prezent_jednostkowa_cena_liczona_z_ilosci(cfg, conn):
    """45 zł za 2 sztuki to 22,50 zł za sztukę, ponad 20 zł: VAT 45 × 23 % = 10,35 zł."""
    wynik = _zapisz(
        cfg,
        conn,
        rodzaj="prezent",
        wartosc="45,00",
        stawka="23",
        ilosc="2",
        odliczenie="tak",
        ewidencja="nie",
    )

    assert wynik.kwoty == {"k_19": Decimal("45.00"), "k_20": Decimal("10.35")}


def test_brak_prawa_do_odliczenia_nie_rodzi_vat(cfg, conn):
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="nie")

    assert wynik.kwoty == {}
    assert "art. 7 ust. 2" in wynik.powod_braku_vat
    okres = dane.zbierz(conn, _OKRES)
    assert not [w for w in okres.sprzedaz if w.typ_dokumentu == "WEW"]


def test_nieodplatna_usluga_bez_odliczenia_200_zl_daje_k20_46(cfg, conn):
    wynik = _zapisz(cfg, conn, rodzaj="usluga", wartosc="200,00", stawka="23")

    assert wynik.kwoty == {"k_19": Decimal("200.00"), "k_20": Decimal("46.00")}


def test_uzycie_towaru_stawka_8_uzywa_k17_k18(cfg, conn):
    """80 zł × 8 % = 6,40 zł; stawka 8 % ma własną parę K_17/K_18."""
    wynik = _zapisz(cfg, conn, rodzaj="uzycie", wartosc="80,00", stawka="8", odliczenie="tak")

    assert wynik.kwoty == {"k_17": Decimal("80.00"), "k_18": Decimal("6.40")}


def test_przekazanie_bez_prawa_do_odliczenia_jest_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="prawo do odliczenia"):
        _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23")
    assert _liczba_wierszy(conn) == 0


def test_czesciowe_prawo_do_odliczenia_daje_vat_od_calej_ceny(cfg, conn):
    """Art. 7 ust. 2: prawo przysługujące "w całości lub w części" wyłącza przekazanie z odliczenia, więc VAT
    należy się od całej ceny nabycia (art. 29a ust. 2), bez proporcji. Ręcznie: 500,00 zł × 23 % = 115,00 zł."""
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="czesciowe")

    assert wynik.kwoty == {"k_19": Decimal("500.00"), "k_20": Decimal("115.00")}
    assert wynik.powod_braku_vat is None
    # Migracja 0169 zna tylko `pelne` i `brak` (CHECK), więc częściowe zapisuje się jako `pelne`.
    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_wewnetrzny WHERE id = ?", (wynik.rejestr_id,)
    ).fetchone()[0]
    assert prawo == "pelne"


def test_prezent_bez_ewidencji_jest_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="ewidencj"):
        _zapisz(cfg, conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak")


def test_prawo_do_odliczenia_dla_uslugi_jest_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="nie dotyczy"):
        _zapisz(cfg, conn, rodzaj="usluga", wartosc="200,00", stawka="23", odliczenie="tak")


def test_wartosc_z_trzecim_miejscem_po_przecinku_jest_odmowa_bez_zapisu(cfg, conn):
    # 500,005 zł × 23 % = 115,00115 zł. Bez odmowy K_19 = 500.005, a JPK_V7M odrzuciłby miesiąc (TKwotowy).
    with pytest.raises(NieprawidloweDaneError, match="dwa miejsca"):
        _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="500,005", stawka="23", odliczenie="tak")
    assert _liczba_wierszy(conn) == 0


def test_stawka_spoza_listy_jest_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="Stawka"):
        _zapisz(cfg, conn, rodzaj="usluga", wartosc="200,00", stawka="0")


def test_zmiana_progu_w_rejestrze_zmienia_wynik(cfg, conn, monkeypatch):
    """Próg jednostkowy obniżony do 10 zł: prezent 15 zł przestaje być wyłączony."""
    zmienione = tuple(
        dataclasses.replace(r, wartosc=Decimal("10.00"))
        if r.klucz == rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY
        else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)

    wynik = _zapisz(
        cfg, conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak", ewidencja="nie"
    )

    assert wynik.kwoty == {"k_19": Decimal("15.00"), "k_20": Decimal("3.45")}


def test_brak_progu_w_rejestrze_jest_odmowa(cfg, conn, monkeypatch):
    bez_progu = tuple(r for r in rejestr_regul.REGULY if r.klucz != rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY)
    monkeypatch.setattr(rejestr_regul, "REGULY", bez_progu)

    with pytest.raises(PodatkiError):
        _zapisz(cfg, conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak", ewidencja="nie")
    assert _liczba_wierszy(conn) == 0


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_cli_towar_500_zl(repo):
    kod = main(
        [
            "--config",
            str(repo / "config.toml"),
            "rejestr-vat",
            "dokument-wewnetrzny",
            "--rodzaj",
            "przekazanie",
            "--data",
            _DATA,
            "--odbiorca",
            "Anna Nowak",
            "--wartosc",
            "500,00",
            "--stawka",
            "23",
            "--odliczenie",
            "tak",
        ]
    )

    assert kod == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT dowod_sprzedazy, k_19, k_20 FROM rejestr_vat_wewnetrzny"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("WEW/2026/0001", "500.00", "115.00")


def test_cli_prezent_bez_ewidencji_jest_odmowa_z_komunikatem(repo, capsys):
    kod = main(
        [
            "--config",
            str(repo / "config.toml"),
            "rejestr-vat",
            "dokument-wewnetrzny",
            "--rodzaj",
            "prezent",
            "--data",
            _DATA,
            "--odbiorca",
            "Anna Nowak",
            "--wartosc",
            "15,00",
            "--stawka",
            "23",
            "--ilosc",
            "1",
            "--odliczenie",
            "tak",
        ]
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_cli_anuluj_dokument_wewnetrzny_zostawia_numer_i_wychodzi_z_jpk(repo, capsys):
    argv = ["--config", str(repo / "config.toml"), "rejestr-vat"]
    assert main(argv + [
        "dokument-wewnetrzny", "--rodzaj", "przekazanie", "--data", _DATA, "--odbiorca", "Anna Nowak",
        "--wartosc", "5000,00", "--stawka", "23", "--odliczenie", "tak",
    ]) == 0

    assert main(argv + ["dokument-wewnetrzny-anuluj", "--numer", "WEW/2026/0001", "--powod", "pomy\u0142ka: 5000 zamiast 500"]) == 0
    assert "Anulowano WEW/2026/0001" in capsys.readouterr().out

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT anulowany_powod FROM rejestr_vat_wewnetrzny WHERE id = 1").fetchone()[0] == (
            "pomy\u0142ka: 5000 zamiast 500"
        )
    finally:
        conn.close()

    assert main(argv + ["dokument-wewnetrzny-anuluj", "--numer", "WEW/2026/0001", "--powod", "drugi raz"]) == 1
    assert "ju\u017c anulowany" in capsys.readouterr().out


def test_przekazanie_ponad_limit_przy_zwolnionym_prezencie_jest_odmowa_z_lista(cfg, conn):
    """N2: prezent 60 zł w ewidencji jest zwolniony (w limicie). Przekazanie 50 zł z pełnym odliczeniem podnosi
    sumę tej osoby do 110 zł ponad 100 zł, więc przepis nie wyłącza prezentu 60 zł. Program odmawia tak samo jak
    przy prezencie: wskazuje 60 zł i niczego nie zapisuje. Przed poprawką przekazanie 50 zł przechodziło z VAT 11,50 zł,
    a 60 zł zostawało bez VAT, czyli brakowało 13,80 zł (60 × 23 %). Droga z komunikatu działa do końca: po anulowaniu
    prezentu i wpisaniu 60 zł jako przekazanie 50 zł ma już VAT 11,50 zł, bo zwolnionych nie ma."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    zwolniony = _zapisz(cfg, conn, wartosc="60,00", **kw)
    assert zwolniony.powod_braku_vat is not None

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="50,00", stawka="23", odliczenie="tak")

    komunikat = str(blad.value)
    assert f"{zwolniony.dowod} z 2026-12-10 (60.00 zł)" in komunikat
    assert "razem dadzą 110.00 zł" in komunikat
    assert _liczba_wierszy(conn) == 1

    _anuluj(cfg, conn, zwolniony.dowod)
    _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="60,00", stawka="23", odliczenie="tak")
    po_rozliczeniu = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="50,00", stawka="23", odliczenie="tak")
    assert po_rozliczeniu.kwoty == {"k_19": Decimal("50.00"), "k_20": Decimal("11.50")}


def test_przekazanie_z_vat_nie_wchodzi_do_odmowy_prezentu(cfg, conn):
    """Przekazanie 30 zł z VAT mieści się w sumie 90 zł, więc dostaje VAT 6,90 zł. Kolejny prezent 20 zł daje 110 zł:
    odmowa wskazuje tylko zwolnione 60 zł, nie przekazanie z VAT."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    zwolniony = _zapisz(cfg, conn, wartosc="60,00", **kw)
    przekazanie = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="30,00", stawka="23", odliczenie="tak")
    assert przekazanie.kwoty == {"k_19": Decimal("30.00"), "k_20": Decimal("6.90")}

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, wartosc="20,00", **kw)

    komunikat = str(blad.value)
    assert f"{zwolniony.dowod} z 2026-12-10 (60.00 zł)" in komunikat
    assert przekazanie.dowod not in komunikat
    assert "razem dadzą 110.00 zł" in komunikat
    assert _liczba_wierszy(conn) == 2


def test_przekazanie_ponad_limit_bez_zwolnionych_dostaje_vat(cfg, conn):
    """Samo przekazanie 150 zł nie jest prezentem i nie ma zwolnień do cofnięcia: VAT 150 × 23 % = 34,50 zł, bez odmowy."""
    wynik = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="150,00", stawka="23", odliczenie="tak")
    assert wynik.kwoty == {"k_19": Decimal("150.00"), "k_20": Decimal("34.50")}


def test_po_rozliczeniu_zwolnionych_kolejny_prezent_dostaje_vat(cfg, conn):
    """A1 i A2: droga z komunikatu do końca. 60 zł zwolnione, 50 zł odmowa (60 + 50 = 110 zł). Po anulowaniu 60 zł
    i wpisaniu 60 zł i 50 zł jako przekazanie z VAT: 60 × 23 % = 13,80 zł, 50 × 23 % = 11,50 zł. Prezent 40 zł:
    razem 150 zł, zwolnionych nie ma, więc VAT 40 × 23 % = 9,20 zł. Okres: K_19 150,00, K_20 34,50 (13,80 + 11,50 + 9,20)."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(cfg, conn, wartosc="60,00", **kw)
    with pytest.raises(NieprawidloweDaneError, match="razem dadzą 110.00 zł"):
        _zapisz(cfg, conn, wartosc="50,00", **kw)

    _anuluj(cfg, conn, pierwszy.dowod)
    przekazany_60 = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="60,00", stawka="23", odliczenie="tak")
    przekazany_50 = _zapisz(cfg, conn, rodzaj="przekazanie", wartosc="50,00", stawka="23", odliczenie="tak")
    assert przekazany_60.kwoty == {"k_19": Decimal("60.00"), "k_20": Decimal("13.80")}
    assert przekazany_50.kwoty == {"k_19": Decimal("50.00"), "k_20": Decimal("11.50")}

    kolejny = _zapisz(cfg, conn, wartosc="40,00", **kw)

    assert kolejny.powod_braku_vat is None
    assert kolejny.kwoty == {"k_19": Decimal("40.00"), "k_20": Decimal("9.20")}
    okres = dane.zbierz(conn, _OKRES)
    assert okres.k_19 == Decimal("150.00")
    assert okres.k_20 == Decimal("34.50")


def test_prezent_z_vat_nie_jest_wskazywany_jako_zwolniony(cfg, conn):
    """A2: prezent 150 zł w ewidencji sam przekracza 100 zł, więc ma VAT: 150 × 23 % = 34,50 zł. Nie jest zwolnieniem.
    Następny prezent 10 zł nie dostaje odmowy: suma 160 zł, ale zwolnionych nie ma. VAT 10 × 23 % = 2,30 zł.
    Przed poprawką odmowa wskazywała 150 zł jako zapisane bez VAT."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(cfg, conn, wartosc="150,00", **kw)
    assert pierwszy.kwoty == {"k_19": Decimal("150.00"), "k_20": Decimal("34.50")}

    drugi = _zapisz(cfg, conn, wartosc="10,00", **kw)

    assert drugi.kwoty == {"k_19": Decimal("10.00"), "k_20": Decimal("2.30")}


def test_prezent_bez_prawa_do_odliczenia_nie_liczy_sie_do_limitu(cfg, conn):
    """A2: prezent 150 zł w ewidencji bez prawa do odliczenia nie rodzi VAT i nie jest zwolnieniem z limitu.
    Prezent 10 zł tej samej osoby: suma z prawem do odliczenia to 10 zł, więc zwolnienie z art. 7 ust. 4 pkt 1,
    bez odmowy i bez VAT."""
    _zapisz(cfg, conn, wartosc="150,00", rodzaj="prezent", stawka="23", ilosc="1", odliczenie="nie", ewidencja="tak")

    drugi = _zapisz(cfg, conn, wartosc="10,00", rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")

    assert drugi.kwoty == {}
    assert "art. 7 ust. 4 pkt 1" in drugi.powod_braku_vat


def test_raport_kasy_i_wewnetrzny_z_data_z_przyszlosci_sa_odrzucane(cfg, conn, monkeypatch):
    # Zegar programu 10.12.2026: raport RO i dokument WEW z 5.01.2027 są z przyszłości. Odmowa przed transakcją,
    # więc ani numer RO, ani numer WEW nie powstaje.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 12, 10, 10, 0).astimezone())

    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        uslugi_rejestr_vat.zapisz_raport_kasy(
            cfg, conn, kontekst=_kontekst(), data_raportu="2027-01-05", brutto="1230,00", stawka="23"
        )
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        _zapisz(cfg, conn, data_zdarzenia="2027-01-05", rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_raport_kasy").fetchone()[0] == 0
    assert _liczba_wierszy(conn) == 0


def _przychod_kpir_z_raportu(conn, numer: str) -> None:
    # Przychód netto raportu 1000,00 zł w grudniu 2026, zaksięgowany pod numerem dowodu raportu.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-12",
        data_zdarzenia=date(2026, 12, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Sklep",
        opis="Sprzedaż z kasy",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu=numer,
    )


def test_usuniecie_raportu_zaksiegowanego_w_kpir_podaje_lp_wpisu(cfg, conn):
    wynik = uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg, conn, kontekst=_kontekst(), data_raportu="2026-12-10", brutto="1230,00", stawka="23"
    )
    assert wynik.dowod == "RO/2026/0001"
    _przychod_kpir_z_raportu(conn, "RO/2026/0001")
    lp = conn.execute("SELECT lp FROM kpir_wpis WHERE kol4_nr_dowodu = ?", ("RO/2026/0001",)).fetchone()[0]

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert komunikat.startswith("Usunięto raport RO/2026/0001. Ślad zostaje w dzienniku zdarzeń.")
    assert f"Lp {lp}" in komunikat
    assert "Storno raportu kasy RO/2026/0001" in komunikat


_PREZENT_EWIDENCJA = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")


def test_prezent_po_zamknietym_miesiacu_ze_zwolnionym_wchodzi_z_vat_i_wskazuje_marcowy_dokument(cfg, conn):
    """Marzec: prezent 60 zł w ewidencji, w granicy 100 zł rocznego limitu, więc zwolniony. Marzec zamykamy.
    Czerwiec: kolejny prezent 60 zł tej osoby. Razem 120 zł ponad limit, ale marcowy jest w zamkniętym miesiącu,
    więc program go nie koryguje i nie odmawia. Czerwcowy wchodzi z VAT: 60 × 23 % = 13,80 zł, a uwaga podaje
    numer marcowego dokumentu do korekty JPK poza programem. Kod sprzed poprawki odmawia i każe anulować marzec."""
    marzec = _zapisz(cfg, conn, data_zdarzenia="2026-03-10", wartosc="60,00", **_PREZENT_EWIDENCJA)
    assert marzec.powod_braku_vat is not None
    _zamknij_miesiac(conn, "2026-03")

    czerwiec = _zapisz(cfg, conn, data_zdarzenia="2026-06-10", wartosc="60,00", **_PREZENT_EWIDENCJA)

    assert czerwiec.powod_braku_vat is None
    assert czerwiec.kwoty == {"k_19": Decimal("60.00"), "k_20": Decimal("13.80")}
    assert f"{marzec.dowod} z 2026-03-10 (60.00 zł)" in czerwiec.uwaga
    assert "Program ich nie koryguje" in czerwiec.uwaga


def test_odmowa_limitu_wskazuje_tylko_zwolnione_z_otwartych_miesiecy(cfg, conn):
    """Marzec (60 zł) zamknięty i kwiecień (40 zł) otwarty, oba zwolnione, razem 100 zł. Czerwcowy prezent 60 zł daje
    160 zł: odmowa wskazuje tylko kwietniowy dokument, bo marcowego nie da się już anulować w programie."""
    marzec = _zapisz(cfg, conn, data_zdarzenia="2026-03-10", wartosc="60,00", **_PREZENT_EWIDENCJA)
    kwiecien = _zapisz(cfg, conn, data_zdarzenia="2026-04-10", wartosc="40,00", **_PREZENT_EWIDENCJA)
    assert kwiecien.powod_braku_vat is not None
    _zamknij_miesiac(conn, "2026-03")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, data_zdarzenia="2026-06-10", wartosc="60,00", **_PREZENT_EWIDENCJA)

    komunikat = str(blad.value)
    assert f"{kwiecien.dowod} z 2026-04-10 (40.00 zł)" in komunikat
    assert marzec.dowod not in komunikat
