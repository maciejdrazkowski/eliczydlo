"""Testy `uslugi.os_podatkow` — oś podatków i progów do końca roku.

Rachunek ręczny liczb w teście:

- próg skali 120 000 zł (art. 27 ust. 1 ustawy o PIT; rejestr reguł);
- limit odliczenia składki zdrowotnej 14 100 zł na 2026 r. (M.P. 2025
  poz. 1274; rejestr reguł);
- próg daniny solidarnościowej 1 000 000 zł (art. 30h ust. 2 ustawy o PIT;
  rejestr reguł);
- limit zwolnienia z VAT 240 000 zł na 2026 r. (art. 113 ust. 1 ustawy o
  VAT w brzmieniu od 1.01.2026, Dz.U. 2025 poz. 896; przez
  `uslugi.zwolnienie_vat`, czyli moduł stawek 2026).

Zamknięte miesiące księgi: styczeń–marzec 2026 (3 miesiące), dzień odczytu
2026-04-10. Dochód miesiąca = przychod − koszty (składki społeczne przy
zbiegu tytułów = 0). Tempo = dotychczasowa kwota / 3.

Prognoza przekroczenia: pierwszy miesiąc, w którym tempo narastająco
PRZEKRACZA próg — podłoga z (próg/tempo) + 1; przy dosięgnięciu progu
dokładnie („na progu") przekroczenie wypada miesiąc później."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.podatki.ubezpieczenie import BrakOkresuUbezpieczeniaError
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import os_podatkow
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

DZISIAJ = date(2026, 4, 10)
ROK = 2026
PROG_SKALI = Decimal("120000")
LIMIT_ZDROWOTNEJ_2026 = Decimal("14100")
PROG_DANINY = Decimal("1000000")
LIMIT_VAT_2026 = Decimal("240000")


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(
    tmp_path: Path,
    *,
    forma: str = "skala",
    status_vat: str = "zwolniony",
    forma_prawna: str = "jdg",
) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa",
                "nip": NIP_TESTOWY,
                "forma_prawna": forma_prawna,
            },
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "status_vat": status_vat if status_vat != "zwolniony" else "niezarejestrowany",
            },
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def _profil(conn: sqlite3.Connection, *, forma: str, status_vat: str) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania=forma,
        status_vat=status_vat,
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def _wpis(
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    przychod: str,
    koszty: str,
) -> None:
    """Jeden wiersz księgi: kol. 11 = `przychod`, koszty do dochodu
    (kol. 12+13+16) = `koszty`. `lp` liczone dynamicznie, bo Lp. 1 zajmuje
    wpis remanentu (wzorem `test_gui_rozliczenie_roczne._wpis_kosztowy`)."""
    rok = int(miesiac[:4])
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Kontrahent', 'ul. Testowa 2',
                  'wpis testowy', 0, ?, ?, 0, ?, 0, 0, 0, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15", przychod, przychod, koszty),
    )


def _zamknij_trzy_miesiace(conn: sqlite3.Connection, *, ile: int = 3) -> None:
    for numer in range(1, ile + 1):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")


def _rok_skala(
    conn: sqlite3.Connection, *, przychod: str, koszty: str = "0.00", ile: int = 3
) -> None:
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, ile + 1):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod=przychod, koszty=koszty)
    _zamknij_trzy_miesiace(conn, ile=ile)


def _pozycja(dane: os_podatkow.DaneOsiPodatkow, fragment_nazwy: str) -> os_podatkow.PozycjaProgu:
    pasujace = [p for p in dane.pozycje if fragment_nazwy in p.nazwa]
    assert len(pasujace) == 1, [p.nazwa for p in dane.pozycje]
    return pasujace[0]


# --- przed progiem, na progu, po progiem (dochód wobec progu skali) ----


def test_przed_progiem_z_prognoza_przekroczenia(tmp_path, conn):
    # 3 × 20 000 = 60 000 dochodu; próg 120 000; tempo 20 000 → rok 240 000,
    # przekroczenie: 6 × 20 000 = 120 000 (na progu w czerwcu), czyli lipiec.
    _rok_skala(conn, przychod="20000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    assert dane.forma_opodatkowania == "skala"
    assert dane.miesiace_zamkniete == 3
    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert skala.uzycie == Decimal("60000.00")
    assert skala.prog == PROG_SKALI
    assert skala.zapas_do_progu == Decimal("60000.00")
    assert skala.tempo == Decimal("20000.00")
    assert skala.prognoza_konca_roku == Decimal("240000.00")
    assert skala.miesiac_przekroczenia == "2026-07"
    assert "2026-07" in (skala.prognoza_opis or "")
    # Danina na tych samych liczbach — dolne oszacowanie wobec 1 mln zł.
    danina = _pozycja(dane, "Danina")
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert danina.uzycie == Decimal("60000.00")
    assert danina.prog == PROG_DANINY
    assert "WSZYSTKICH" in (danina.uzycie_opis or "")
    # Terminy: dzień odczytu jest w środku roku, więc terminarz ma pozycje
    # i wszystkie mieszczą się w oknie do 31.12.
    assert dane.terminy
    assert all(DZISIAJ <= t.data <= date(2026, 12, 31) for t in dane.terminy)
    assert [t.data for t in dane.terminy] == sorted(t.data for t in dane.terminy)


def test_na_progu_przekroczenie_w_nastepnym_miesiacu(tmp_path, conn):
    # 3 × 40 000 = 120 000 == próg → „na progu"; tempo 40 000 → przekroczenie
    # (4 × 40 000 = 160 000 > próg) w miesiącu czwartym.
    _rok_skala(conn, przychod="40000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_NA_PROGU
    assert skala.uzycie == Decimal("120000.00")
    assert skala.zapas_do_progu == Decimal("0.00")
    assert skala.miesiac_przekroczenia == "2026-04"
    assert "na progu" in (skala.prognoza_opis or "")


def test_po_progiem_zapas_ujemny_bez_miesiaca_przekroczenia(tmp_path, conn):
    # 3 × 45 000 = 135 000 > próg → „po progiem"; zapas −15 000; miesiąca
    # przekroczenia nie prognozuje się (już jest).
    _rok_skala(conn, przychod="45000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_PO_PROGIEM
    assert skala.uzycie == Decimal("135000.00")
    assert skala.zapas_do_progu == Decimal("-15000.00")
    assert skala.miesiac_przekroczenia is None
    assert "już przekroczony" in (skala.prognoza_opis or "")
    assert skala.prognoza_konca_roku == Decimal("540000.00")


def test_dochod_liczy_koszty_nie_samo_przychod(tmp_path, conn):
    # 2 × (50 000 przychodu − 10 000 kosztów) = 80 000 dochodu — nie 100 000
    # przychodu. Próg skali stoi na dochodzie (podstawie opodatkowania).
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis(conn, miesiac="2026-01", przychod="50000.00", koszty="10000.00")
    _wpis(conn, miesiac="2026-02", przychod="50000.00", koszty="10000.00")
    _zamknij_trzy_miesiace(conn, ile=2)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.uzycie == Decimal("80000.00")
    assert dane.miesiace_zamkniete == 2
    assert skala.tempo == Decimal("40000.00")


# --- liniowy: limit odliczenia składki i „nie dotyczy" dla skali --------


def test_liniowy_limit_zdrowotnej_a_skala_nie_dotyczy(tmp_path, conn):
    # Profil liniowy: wpłaty składki 500 + 400 = 900 kasem w roku; limit
    # 14 100 → przed progiem; tempo 900/3 = 300; rok 3 600. Pozycja progu
    # skali dla liniowca to „nie dotyczy", danina liczona z dochodu dalej.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="20000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 2, 20),
        okres="2026-01",
        kwota=Decimal("500.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 3, 20),
        okres="2026-02",
        kwota=Decimal("400.00"),
    )

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_NIE_DOTYCZY
    assert skala.uzycie is None and skala.prog is None
    assert "liniowy" in (skala.powod or "")
    zdrowotna = _pozycja(dane, "zdrowotnej")
    assert zdrowotna.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert zdrowotna.uzycie == Decimal("900.00")
    assert zdrowotna.prog == LIMIT_ZDROWOTNEJ_2026
    assert zdrowotna.zapas_do_progu == Decimal("13200.00")
    assert zdrowotna.tempo == Decimal("300.00")
    assert zdrowotna.prognoza_konca_roku == Decimal("3600.00")
    assert zdrowotna.miesiac_przekroczenia is None
    assert "nie zostanie przekroczony" in (zdrowotna.prognoza_opis or "")
    danina = _pozycja(dane, "Danina")
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM


# --- VAT: czynny podatnik, zużycie limitu, rok bez wartości --------------


def test_czynny_podatnik_vat_ma_pozycje_nie_dotyczy(tmp_path, conn):
    # Profil czynny od razu — drugi `zapisz` na otwartym profilu odmawiałby
    # nakładaniem (`uq_profil_podatkowy_otwarty`). Księga: trzy zamknięte
    # miesiące po 20 000 zł jak w pozostałych testach.
    _profil(conn, forma="skala", status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="20000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, status_vat="czynny"), conn, ROK, dzisiaj=DZISIAJ)

    vat = _pozycja(dane, "VAT")
    assert vat.status == os_podatkow.STATUS_NIE_DOTYCZY
    assert vat.uzycie is None and vat.prog is None
    assert "czynnym podatnikiem VAT" in (vat.powod or "")


def test_vat_zuzycie_limitu_widok(tmp_path, conn):
    # Zwolniony: sprzedaż 2 × 3 000 netto (luty, marzec) → 6 000 z 240 000;
    # tempo 6 000/3 = 2 000; rok 24 000 → przekroczenia do końca roku nie ma.
    _rok_skala(conn, przychod="20000.00")
    for numer, numer_fv in ((2, 1), (3, 2)):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{ROK}/{numer_fv}",
            data=f"{ROK}-0{numer}-05",
            pozycje=(("23", "3000.00", "690.00"),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    vat = _pozycja(dane, "VAT")
    assert vat.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert vat.uzycie == Decimal("6000.00")
    assert vat.prog == LIMIT_VAT_2026
    assert vat.zapas_do_progu == Decimal("234000.00")
    assert vat.tempo == Decimal("2000.00")
    assert vat.prognoza_konca_roku == Decimal("24000.00")
    assert vat.miesiac_przekroczenia is None
    assert "nie zostanie przekroczony" in (vat.prognoza_opis or "")


def test_rok_2028_bez_wartosci_to_nieznane_lub_nie_dotyczy(tmp_path, conn):
    # Brak wartości na rok 2028: modułu stawek nie ma (dochód niepoliczony),
    # limitu zdrowotnej nie ma w rejestrze (okno do 31.12.2027), limitu VAT
    # nie ma w stawkach 2028. Żadna pozycja nie dostaje wartości domyślnej;
    # zdrowotna dla formy „skala" jest natomiast „nie dotyczy" — najpierw
    # rozstrzyga forma, dopiero potem brak wartości.
    _rok_skala(conn, przychod="20000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, 2028, dzisiaj=DZISIAJ)

    for p in dane.pozycje:
        assert p.status in (os_podatkow.STATUS_NIEZNANY, os_podatkow.STATUS_NIE_DOTYCZY), p.nazwa
        assert p.uzycie is None and p.prog is None
        assert p.powod, p.nazwa
    assert _pozycja(dane, "skali").status == os_podatkow.STATUS_NIEZNANY
    assert _pozycja(dane, "Danina").status == os_podatkow.STATUS_NIEZNANY
    assert _pozycja(dane, "VAT").status == os_podatkow.STATUS_NIEZNANY
    assert _pozycja(dane, "zdrowotnej").status == os_podatkow.STATUS_NIE_DOTYCZY
    assert "2028" in (_pozycja(dane, "skali").powod or "")
    # Rok 2028 jest jeszcze przed nami, więc terminarz liczy dalej.
    assert all(t.data <= date(2028, 12, 31) for t in dane.terminy)


# --- odmowy i granice -----------------------------------------------------


def test_spolka_odmawia(tmp_path, conn):
    with pytest.raises(RuntimeError):
        os_podatkow.os_podatkow(_cfg(tmp_path, forma_prawna="sp_zoo"), conn, ROK, dzisiaj=DZISIAJ)


def test_brak_zbiegu_tytulow_odmawia_dochodu(tmp_path, conn):
    # Zamknięte miesiące bez kartoteki ubezpieczonych: dochód byłby
    # zgadnięty (składki społeczne „zero" bez potwierdzenia zbiegu).
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis(conn, miesiac="2026-01", przychod="20000.00", koszty="0.00")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    # Kasowanie od liści: zakres składek i ulga wiszą na okresie, okres na
    # ubezpieczonym — w innej kolejności FOREIGN KEY odmawia.
    conn.execute("DELETE FROM zakres_skladek_okresu")
    conn.execute("DELETE FROM ulga_skladkowa")
    conn.execute("DELETE FROM okres_ubezpieczenia")
    conn.execute("DELETE FROM ubezpieczony")
    conn.commit()

    with pytest.raises(BrakOkresuUbezpieczeniaError):
        os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)


def test_miesiace_zamkniete_po_dniu_odczytu_nie_licza_sie(tmp_path, conn):
    # Zamknięte styczeń–kwiecień: dzień odczytu 10 kwietnia liczy cztery
    # miesiące (kwietniowy jest ≤ miesiąca odczytu), ale MAJ zamknięty
    # „z przyszłości" już nie — i dochód go nie widzi.
    _rok_skala(conn, przychod="20000.00", ile=4)
    zamkniecie.zamknij_miesiac(conn, "2026-05")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    assert dane.miesiace_zamkniete == 4
    skala = _pozycja(dane, "skali")
    assert skala.uzycie == Decimal("80000.00")
    assert skala.tempo == Decimal("20000.00")


def test_bez_zamknietych_miesiecy_progi_stoja_a_prognozy_brak(tmp_path, conn):
    # Świeży rok bez żadnego zamknięcia: dochód 0, progi znane, statusy
    # „przed progiem", ale prognozy nie ma — dzielenie przez 0 miesięcy
    # byłoby wymyśloną liczbą.
    _profil(conn, forma="skala", status_vat="zwolniony")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    assert dane.miesiace_zamkniete == 0
    for p in dane.pozycje:
        if p.status in (os_podatkow.STATUS_PRZED_PROGIEM, os_podatkow.STATUS_NA_PROGU):
            assert p.tempo is None
            assert p.prognoza_opis is None
            assert p.prognoza_konca_roku is None
            assert p.uzycie == Decimal("0.00")


def test_formatuj_pokazuje_statusy_powody_i_zalozenie(tmp_path, conn):
    # Liniowiec: skala jest „nie dotyczy" (wiersz z powodem zamiast kwot),
    # danina „po progiem" (3 × 600 000 = 1 800 000 > 1 000 000).
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="600000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    wydruk = os_podatkow.formatuj(dane)

    assert "po progiem" in wydruk
    assert "1800000,00" in wydruk
    assert "nie dotyczy" in wydruk
    assert "Forma opodatkowania" in wydruk
    assert dane.zalozenie_tempa in wydruk
