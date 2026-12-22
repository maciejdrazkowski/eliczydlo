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
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane, v7m
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_OKRES = "2026-12"
_DATA = "2026-12-10"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: dokument wewnetrzny")


def _zapisz(conn, **kwargs):
    domyslne = {
        "kontekst": _kontekst(),
        "data_zdarzenia": _DATA,
        "nazwa_odbiorcy": "Anna Nowak",
    }
    return uslugi_rejestr_vat.zapisz_dokument_wewnetrzny(conn, **(domyslne | kwargs))


def _liczba_wierszy(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM rejestr_vat_wewnetrzny").fetchone()[0]


def test_towar_500_zl_daje_k19_500_i_k20_115(conn):
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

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


def test_zapis_dokumentu_zostawia_wpis_w_dzienniku_z_kwotami(conn):
    # Przekazanie 500,00 zł × 23 % = 115,00 zł (ręcznie): zapis idzie do dziennika w tej samej transakcji.
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.zapis'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, dane_po = wpisy[0]
    po = json.loads(dane_po)
    assert (encja, encja_id) == ("rejestr_vat_wewnetrzny", wynik.rejestr_id)
    assert po["dowod_sprzedazy"] == "WEW/2026/0001"
    assert (Decimal(po["k_19"]), Decimal(po["k_20"])) == (Decimal("500.00"), Decimal("115.00"))


def test_numer_dokumentu_rosnie_w_roku(conn):
    _zapisz(conn, rodzaj="przekazanie", wartosc="10,00", stawka="23", odliczenie="tak")
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="10,00", stawka="23", odliczenie="tak")

    assert wynik.dowod == "WEW/2026/0002"


def test_dokument_wchodzi_do_jpk_jako_wew_bez_ksef(conn):
    _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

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


def test_prezent_15_zl_poza_ewidencja_daje_zero(conn):
    wynik = _zapisz(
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


def test_prezent_w_ewidencji_do_100_zl_w_roku_wyłaczony_a_ponad_opodatkowany(conn):
    """60 zł + 40 zł = 100 zł: w granicy z art. 7 ust. 4 pkt 1, więc oba wyłączone.
    Kolejny 1 zł daje 101 zł, więc ten dokument rodzi VAT: 1,00 × 23 % = 0,23 zł."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(conn, wartosc="60,00", **kw)
    drugi = _zapisz(conn, wartosc="40,00", **kw)
    trzeci = _zapisz(conn, wartosc="1,00", **kw)

    assert pierwszy.powod_braku_vat is not None
    assert drugi.powod_braku_vat is not None
    assert trzeci.powod_braku_vat is None
    assert trzeci.kwoty == {"k_19": Decimal("1.00"), "k_20": Decimal("0.23")}


def test_przekroczenie_progu_wymienia_wczesniejsze_prezenty_z_brakujacym_vat(conn):
    """Ręcznie: 60 zł × 23 % = 13,80 zł, 40 zł × 23 % = 9,20 zł, razem 23,00 zł VAT należnego, którego
    program nie naliczył wcześniej. Ten 1 zł daje VAT 0,23 zł. Program ich nie koryguje, tylko ostrzega.
    Przy 100 zł (60 + 40) próg jeszcze nie jest przekroczony, więc tam ostrzeżenia nie ma."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pierwszy = _zapisz(conn, wartosc="60,00", **kw)
    drugi = _zapisz(conn, wartosc="40,00", **kw)
    assert "przekracza" not in drugi.opis
    trzeci = _zapisz(conn, wartosc="1,00", **kw)

    assert trzeci.kwoty == {"k_19": Decimal("1.00"), "k_20": Decimal("0.23")}
    assert pierwszy.dowod == "WEW/2026/0001" and drugi.dowod == "WEW/2026/0002"
    assert "WEW/2026/0001 (60,00 zł, VAT 13,80 zł)" in trzeci.opis
    assert "WEW/2026/0002 (40,00 zł, VAT 9,20 zł)" in trzeci.opis
    assert "razem 23,00 zł" in trzeci.opis
    assert pierwszy.powod_braku_vat is not None, "wcześniejszy prezent zostaje bez VAT w swoim wierszu"


def _anuluj(conn, dowod: str, powod: str = "pomyłka przy wpisie") -> str:
    return uslugi_rejestr_vat.anuluj_dokument_wewnetrzny(
        conn, kontekst=_kontekst(), dowod=dowod, powod=powod
    )


def test_anulowany_dokument_wypada_z_jpk_a_numer_sie_nie_zwalnia(conn):
    """Towar 5000 zamiast 500: po anulowaniu JPK nie ma tego wiersza, a poprawny dokument
    dostaje kolejny numer (WEW/2026/0002), bo numer anulowanego zostaje zajety. K_19 = 500,00."""
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    assert [w.dowod_sprzedazy for w in dane.zbierz(conn, _OKRES).sprzedaz if w.typ_dokumentu == "WEW"] == [
        "WEW/2026/0001"
    ]

    assert _anuluj(conn, pomylka.dowod) == "Anulowano WEW/2026/0001. Poprawny dokument wystaw od nowa."

    okres = dane.zbierz(conn, _OKRES)
    assert [w.dowod_sprzedazy for w in okres.sprzedaz if w.typ_dokumentu == "WEW"] == []
    assert okres.k_19 == Decimal("0")
    poprawny = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    assert poprawny.dowod == "WEW/2026/0002"
    assert dane.zbierz(conn, _OKRES).k_19 == Decimal("500.00")
    assert _liczba_wierszy(conn) == 2


def test_anulowany_prezent_nie_zuzywa_limitu_rocznego(conn):
    """Prezent 90 zł w ewidencji, anulowany: limit 100 zł jest znowu pusty. Wtedy 60 zł i 40 zł
    mieszczą się w granicy z art. 7 ust. 4 pkt 1 (oba wyłączone). Bez filtra anulowany 90 zł
    liczyłoby się w limit i 60 zł wychodziłoby ponad limit."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    pomylka = _zapisz(conn, wartosc="90,00", **kw)
    _anuluj(conn, pomylka.dowod)

    pierwszy = _zapisz(conn, wartosc="60,00", **kw)
    drugi = _zapisz(conn, wartosc="40,00", **kw)

    assert pierwszy.powod_braku_vat is not None
    assert drugi.powod_braku_vat is not None


def test_anulowanie_odmawia_bez_powodu_i_drugi_raz(conn):
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    with pytest.raises(NieprawidloweDaneError, match="wymaga powodu"):
        _anuluj(conn, wynik.dowod, powod="   ")
    _anuluj(conn, wynik.dowod)
    with pytest.raises(NieprawidloweDaneError, match="już anulowany"):
        _anuluj(conn, wynik.dowod, powod="drugi raz")


def test_anulowanie_po_nieistniejacym_numerze_odmawia_bez_zmian(conn):
    _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")
    with pytest.raises(NieprawidloweDaneError, match="Brak dokumentu wewnętrznego WEW/2026/0009"):
        _anuluj(conn, "WEW/2026/0009")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_wewnetrzny WHERE anulowany_powod IS NULL").fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.dokument_wewnetrzny.anulowanie'"
    ).fetchone()[0] == 0


def test_anulowanie_zostawia_slad_w_dzienniku_z_kwotami_i_powodem(conn):
    """Anulowanie wpisuje do dziennika dane przed (w tym kwoty K) i po (numer, powód) w tej samej
    transakcji. Bez tego JPK traci wiersz i nie wiadomo, kiedy ani dlaczego."""
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")

    _anuluj(conn, pomylka.dowod, powod="pomyłka: 5000 zamiast 500")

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


def test_zapis_dokumentu_zostawia_wpis_w_dzienniku_z_numerem_i_kwotami(conn):
    """Zapis WEW wpisuje do dziennika numer, okres i kwoty K w tej samej transakcji (AGENTS, reguła 3).
    Ręcznie: przekazanie 500,00 zł na 23 % z prawem do odliczenia: VAT 115,00 zł, K_19 500,00, K_20 115,00."""
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="tak")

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


def _zloz_jpk(conn, rodzaj: str, okres: str, status: str = "przyjete") -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, '2027-01-20', ?, 'recznie')",
        (rodzaj, okres, status),
    )
    conn.commit()


def test_anulowanie_bez_przyjetego_jpk_nie_przypomina_o_korekcie(conn):
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7M", _OKRES, status="odrzucone")

    assert _anuluj(conn, pomylka.dowod) == "Anulowano WEW/2026/0001. Poprawny dokument wystaw od nowa."


def test_anulowanie_za_miesiac_z_przyjetym_jpk_przypomina_o_korekcie(conn):
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7M", _OKRES)

    assert _anuluj(conn, pomylka.dowod).endswith(
        "trzeba wysłać korektę ewidencji w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT)."
    )


def test_anulowanie_za_grudzien_z_v7k_za_listopad_nie_przypomina_o_korekcie(conn):
    """JPK_V7K za listopad (miesiąc 2 kwartału) niesie ewidencję tylko za listopad. Dokument z 10.12.2026
    nie jest w tym pliku, więc nie ma czego korygować: zdania o korekcie nie ma."""
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7K", "2026-11")

    assert "14 dni" not in _anuluj(conn, pomylka.dowod)


def test_anulowanie_za_grudzien_z_przyjetym_v7k_za_grudzien_przypomina_o_korekcie(conn):
    """JPK_V7K za grudzień (miesiąc 3 kwartału) niesie ewidencję grudnia i deklarację kwartalną,
    więc dokument z 10.12.2026 jest w złożonym pliku i trzeba go skorygować."""
    pomylka = _zapisz(conn, rodzaj="przekazanie", wartosc="5000,00", stawka="23", odliczenie="tak")
    _zloz_jpk(conn, "JPK_V7K", _OKRES)

    assert "14 dni" in _anuluj(conn, pomylka.dowod)


def test_limit_roczny_liczy_tylko_te_osobe(conn):
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    _zapisz(conn, wartosc="90,00", nazwa_odbiorcy="Anna Nowak", **kw)
    inna = _zapisz(conn, wartosc="90,00", nazwa_odbiorcy="Piotr Zieliński", **kw)

    assert inna.powod_braku_vat is not None, "90 zł innej osoby mieści się w 100 zł"


def test_prezent_jednostkowa_cena_liczona_z_ilosci(conn):
    """45 zł za 2 sztuki to 22,50 zł za sztukę, ponad 20 zł: VAT 45 × 23 % = 10,35 zł."""
    wynik = _zapisz(
        conn,
        rodzaj="prezent",
        wartosc="45,00",
        stawka="23",
        ilosc="2",
        odliczenie="tak",
        ewidencja="nie",
    )

    assert wynik.kwoty == {"k_19": Decimal("45.00"), "k_20": Decimal("10.35")}


def test_brak_prawa_do_odliczenia_nie_rodzi_vat(conn):
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="nie")

    assert wynik.kwoty == {}
    assert "art. 7 ust. 2" in wynik.powod_braku_vat
    okres = dane.zbierz(conn, _OKRES)
    assert not [w for w in okres.sprzedaz if w.typ_dokumentu == "WEW"]


def test_nieodplatna_usluga_bez_odliczenia_200_zl_daje_k20_46(conn):
    wynik = _zapisz(conn, rodzaj="usluga", wartosc="200,00", stawka="23")

    assert wynik.kwoty == {"k_19": Decimal("200.00"), "k_20": Decimal("46.00")}


def test_uzycie_towaru_stawka_8_uzywa_k17_k18(conn):
    """80 zł × 8 % = 6,40 zł; stawka 8 % ma własną parę K_17/K_18."""
    wynik = _zapisz(conn, rodzaj="uzycie", wartosc="80,00", stawka="8", odliczenie="tak")

    assert wynik.kwoty == {"k_17": Decimal("80.00"), "k_18": Decimal("6.40")}


def test_przekazanie_bez_prawa_do_odliczenia_jest_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError, match="prawo do odliczenia"):
        _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23")
    assert _liczba_wierszy(conn) == 0


def test_czesciowe_prawo_do_odliczenia_daje_vat_od_calej_ceny(conn):
    """Art. 7 ust. 2: prawo przysługujące "w całości lub w części" wyłącza przekazanie z odliczenia, więc VAT
    należy się od całej ceny nabycia (art. 29a ust. 2), bez proporcji. Ręcznie: 500,00 zł × 23 % = 115,00 zł."""
    wynik = _zapisz(conn, rodzaj="przekazanie", wartosc="500,00", stawka="23", odliczenie="czesciowe")

    assert wynik.kwoty == {"k_19": Decimal("500.00"), "k_20": Decimal("115.00")}
    assert wynik.powod_braku_vat is None
    # Migracja 0169 zna tylko `pelne` i `brak` (CHECK), więc częściowe zapisuje się jako `pelne`.
    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_wewnetrzny WHERE id = ?", (wynik.rejestr_id,)
    ).fetchone()[0]
    assert prawo == "pelne"


def test_prezent_bez_ewidencji_jest_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError, match="ewidencj"):
        _zapisz(conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak")


def test_prawo_do_odliczenia_dla_uslugi_jest_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError, match="nie dotyczy"):
        _zapisz(conn, rodzaj="usluga", wartosc="200,00", stawka="23", odliczenie="tak")


def test_wartosc_z_trzecim_miejscem_po_przecinku_jest_odmowa_bez_zapisu(conn):
    # 500,005 zł × 23 % = 115,00115 zł. Bez odmowy K_19 = 500.005, a JPK_V7M odrzuciłby miesiąc (TKwotowy).
    with pytest.raises(NieprawidloweDaneError, match="dwa miejsca"):
        _zapisz(conn, rodzaj="przekazanie", wartosc="500,005", stawka="23", odliczenie="tak")
    assert _liczba_wierszy(conn) == 0


def test_stawka_spoza_listy_jest_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError, match="Stawka"):
        _zapisz(conn, rodzaj="usluga", wartosc="200,00", stawka="0")


def test_zmiana_progu_w_rejestrze_zmienia_wynik(conn, monkeypatch):
    """Próg jednostkowy obniżony do 10 zł: prezent 15 zł przestaje być wyłączony."""
    zmienione = tuple(
        dataclasses.replace(r, wartosc=Decimal("10.00"))
        if r.klucz == rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY
        else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)

    wynik = _zapisz(
        conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak", ewidencja="nie"
    )

    assert wynik.kwoty == {"k_19": Decimal("15.00"), "k_20": Decimal("3.45")}


def test_brak_progu_w_rejestrze_jest_odmowa(conn, monkeypatch):
    bez_progu = tuple(r for r in rejestr_regul.REGULY if r.klucz != rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY)
    monkeypatch.setattr(rejestr_regul, "REGULY", bez_progu)

    with pytest.raises(PodatkiError):
        _zapisz(conn, rodzaj="prezent", wartosc="15,00", stawka="23", ilosc="1", odliczenie="tak", ewidencja="nie")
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


def test_rada_z_ostrzezenia_zostawia_kwoty_w_sumie_roku(conn):
    """Ręcznie: 60 zł i 40 zł bez VAT (razem 100 zł, w granicy progu), potem 1 zł z VAT: razem 101 zł, więc
    ostrzeżenie. Rada: anulować każdy wcześniejszy prezent i od razu wpisać go od nowa jako prezent w ewidencji,
    zanim anulujesz następny. Wtedy każdy ponownie wpisany prezent widzi sumę 101 zł i dostaje VAT: 60 zł × 23 % =
    13,80 zł, 40 zł × 23 % = 9,20 zł. Kolejne 50 zł: razem 151 zł, VAT 50 × 23 % = 11,50 zł."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", odliczenie="tak", ewidencja="tak")
    _zapisz(conn, wartosc="60,00", **kw)
    _zapisz(conn, wartosc="40,00", **kw)
    trzeci = _zapisz(conn, wartosc="1,00", **kw)

    assert "jako prezent" in trzeci.opis
    assert "jako przekazanie" not in trzeci.opis

    _anuluj(conn, "WEW/2026/0001")
    po_60 = _zapisz(conn, wartosc="60,00", **kw)
    _anuluj(conn, "WEW/2026/0002")
    po_40 = _zapisz(conn, wartosc="40,00", **kw)
    assert po_60.kwoty == {"k_19": Decimal("60.00"), "k_20": Decimal("13.80")}
    assert po_40.kwoty == {"k_19": Decimal("40.00"), "k_20": Decimal("9.20")}

    ostatni = _zapisz(conn, wartosc="50,00", **kw)
    assert ostatni.kwoty == {"k_19": Decimal("50.00"), "k_20": Decimal("11.50")}
    assert "przekracza" not in ostatni.opis


def test_ostrzezenie_nie_wymienia_prezentu_bez_prawa_do_odliczenia(conn):
    """Ręcznie: 60 zł bez prawa do odliczenia (VAT nigdy nie przysługiwał, art. 7 ust. 2), potem 50 zł z prawem:
    razem 110 zł > 100 zł, więc 50 zł podlega VAT: 50 × 23 % = 11,50 zł. Ostrzeżenie nie wymienia 60 zł."""
    kw = dict(rodzaj="prezent", stawka="23", ilosc="1", ewidencja="tak")
    bez_prawa = _zapisz(conn, wartosc="60,00", odliczenie="nie", **kw)
    assert bez_prawa.powod_braku_vat is not None

    z_prawem = _zapisz(conn, wartosc="50,00", odliczenie="tak", **kw)

    assert z_prawem.kwoty == {"k_19": Decimal("50.00"), "k_20": Decimal("11.50")}
    assert "przekracza" not in z_prawem.opis
