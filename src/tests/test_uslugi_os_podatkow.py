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
2026-04-10. Dochód miesiąca = przychod − koszty − składki społeczne z kartoteki. Kartoteka
testowa ma tylko składkę zdrowotną (`zasiej_zbieg_tytulow`), więc składki społeczne
wynoszą 0, chyba że test zasieje kartotekę składek (`zasiej_zus_wlasciciela` albo składki
preferencyjne 05 70). Tempo = suma z zamkniętych miesięcy / ich liczba.

Prognoza przekroczenia: pierwszy miesiąc, w którym tempo narastająco
PRZEKRACZA próg: floor(próg × miesiące / baza) + 1 w całych liczbach Decimal;
przy dosięgnięciu progu dokładnie („na progu") przekroczenie wypada miesiąc
później. Tempo ujemne albo zerowe nie daje miesiąca."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import remanent_miesieczny
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import straty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import os_podatkow
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from tests.conftest import (
    NIP_TESTOWY,
    PESEL_WLASCICIELA_TESTOWY,
    zasiej_zbieg_tytulow,
    zasiej_zus_wlasciciela,
)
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
    kol12: str = "0",
    kol14: str = "0",
    kol15: str = "0",
) -> None:
    """Jeden wiersz księgi: kol. 11 = `przychod`, kol. 13 = `koszty`, kol. 12, 14 i 15 z argumentów
    (domyślnie zero), kol. 16 = kol. 14 + kol. 15. Koszty do dochodu to kol. 12 + 13 + 16.
    `lp` liczone dynamicznie, bo Lp. 1 zajmuje wpis remanentu (wzorem
    `test_gui_rozliczenie_roczne._wpis_kosztowy`)."""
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
                  'wpis testowy', 0, ?, ?, ?, ?, ?, ?, ?, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (
            rok, nastepny_lp, miesiac, f"{miesiac}-15", przychod, przychod, kol12, koszty,
            kol14, kol15, str(Decimal(kol14) + Decimal(kol15)),
        ),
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


def _vat_sprzedaz_miesiecy(
    conn: sqlite3.Connection, *, netto_na_miesiac: dict[int, str], zamknij_do: int
) -> None:
    """Faktury sprzedaży VAT (netto na miesiąc, stawka 23 %), a potem zamknięcie
    miesięcy od stycznia do `zamknij_do`. Miesiące po `zamknij_do` zostają otwarte."""
    for numer, netto in sorted(netto_na_miesiac.items()):
        vat = str((Decimal(netto) * Decimal("0.23")).quantize(Decimal("0.01")))
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{ROK}/{numer}",
            data=f"{ROK}-{numer:02d}-05",
            pozycje=(("23", netto, vat),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
    for numer in range(1, zamknij_do + 1):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")


def _pozycja(dane: os_podatkow.DaneOsiPodatkow, fragment_nazwy: str) -> os_podatkow.PozycjaProgu:
    pasujace = [p for p in dane.pozycje if fragment_nazwy in p.nazwa]
    assert len(pasujace) == 1, [p.nazwa for p in dane.pozycje]
    return pasujace[0]


# --- przed progiem, na progu, po progu (dochód z księgi wobec progu skali) ----


def test_przed_progiem_z_prognoza_przekroczenia(tmp_path, conn):
    # 3 × 20 000 = 60 000 dochodu; próg 120 000; tempo 20 000 → rok 240 000,
    # przekroczenie: 6 × 20 000 = 120 000 (na progu w czerwcu), czyli lipiec.
    _rok_skala(conn, przychod="20000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    assert dane.forma_opodatkowania == "skala"
    assert dane.miesiace_zamkniete == 3
    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert skala.uzycie == Decimal("60000.00")
    assert skala.prog == PROG_SKALI
    assert skala.zapas_do_progu == Decimal("60000.00")
    assert skala.tempo == Decimal("20000.00")
    assert skala.prognoza_konca_roku == Decimal("240000.00")
    assert skala.miesiac_przekroczenia == "2026-07"
    assert "2026-07" in (skala.prognoza_opis or "")
    # Danina na tych samych liczbach — dolne oszacowanie wobec 1 mln zł.
    danina = _pozycja(dane, "Danina")
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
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
    assert skala.status == os_podatkow.STATUS_NA_PROGU_WG_KSIEGI
    assert skala.uzycie == Decimal("120000.00")
    assert skala.zapas_do_progu == Decimal("0.00")
    assert skala.miesiac_przekroczenia == "2026-04"
    assert "próg dosięgnięty" in (skala.prognoza_opis or "")


def test_po_progu_zapas_ujemny_bez_miesiaca_przekroczenia(tmp_path, conn):
    # 3 × 45 000 = 135 000 > próg → „po progu wg księgi”; zapas −15 000; miesiąca
    # przekroczenia nie prognozuje się (już jest).
    _rok_skala(conn, przychod="45000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_PO_PROGU_WG_KSIEGI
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


def test_koszty_kol12_do_kol16_wchodza_do_dochodu_skali(tmp_path, conn):
    # Trzy zamknięte miesiące po 100 000 zł przychodu. Koszty na miesiąc: kol. 12 = 10 000, kol. 13 = 5 000,
    # kol. 14 = 20 000 i kol. 15 = 15 000, więc kol. 16 = 35 000. Do dochodu wchodzi kol. 12 + 13 + 16 =
    # 50 000 zł na miesiąc: dochód 3 × (100 000 − 50 000) = 150 000 zł, po progu 120 000.
    # Bez kol. 12 wyszłoby 180 000 zł, bez kol. 13 165 000 zł, bez kol. 16 255 000 zł.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(
            conn,
            miesiac=f"{ROK}-{numer:02d}",
            przychod="100000.00",
            koszty="5000.00",
            kol12="10000.00",
            kol14="20000.00",
            kol15="15000.00",
        )
    _zamknij_trzy_miesiace(conn)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    skala = _pozycja(dane, "skali")
    assert skala.uzycie == Decimal("150000.00")
    assert skala.status == os_podatkow.STATUS_PO_PROGU_WG_KSIEGI


def test_liniowy_limit_zdrowotnej_a_skala_nie_dotyczy(tmp_path, conn):
    # Profil liniowy: wpłaty składki 500 + 400 = 900 kasowo w roku; limit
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
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI


def test_danina_liniowa_odejmuje_skladke_zdrowotna(tmp_path, conn):
    # Dwa zamknięte miesiące po 502 500 zł przychodu: dochod 1 005 000 (ponad 1 mln zl).
    # Składka zdrowotna zapłacona w roku 14 100 zł jest odliczana (art. 30h ust. 2 pkt 1
    # ustawy o PIT), więc podstawa daniny to 1 005 000 - 14 100 = 990 900 zł: PRZED progiem.
    # Bez odliczenia wyszłoby 1 005 000 zł, czyli "po progu wg księgi".
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="502500.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn, ile=2)
    _wplata_zdrowotnej(conn, data="2026-02-20", kwota="14100.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)

    danina = _pozycja(dane, "Danina")
    assert danina.uzycie == Decimal("990900.00")
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert danina.zastrzezenie is not None and danina.zastrzezenie.startswith("Dolne oszacowanie")
    # Odjęcie składki zdrowotnej ma być widoczne w zastrzeżeniu, nie tylko w podpowiedzi;
    # dla liniowego zastrzeżenie mówi o odjęciu, a nie o „odliczeniach” ogólnie.
    assert "składkę zdrowotną" in danina.zastrzezenie
    assert "art. 30h ust. 2 pkt 1" in danina.zastrzezenie
    assert "odliczeń" not in danina.zastrzezenie


def test_danina_liniowa_obcina_skladke_zdrowotna_do_limitu(tmp_path, conn):
    # Dwa zamknięte miesiące po 515 000 zł przychodu: dochód 1 030 000. Składka zdrowotna zapłacona
    # w lutym to 49 000 zł, ponad roczny limit 14 100 zł, więc od dochodu odejmuje się 14 100 zł
    # (art. 30h ust. 2 pkt 1 w zw. z art. 30c ust. 2 pkt 2 ustawy o PIT). Podstawa daniny
    # 1 030 000 − 14 100 = 1 015 900 zł: po progu. Bez cięcia odjęłoby się 49 000 zł i wyszłoby
    # 981 000 zł, czyli przed progiem.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="515000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn, ile=2)
    _wplata_zdrowotnej(conn, data="2026-02-20", kwota="49000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)

    danina = _pozycja(dane, "Danina")
    assert danina.uzycie == Decimal("1015900.00")
    assert danina.status == os_podatkow.STATUS_PO_PROGU_WG_KSIEGI


def test_danina_liniowa_prognoza_miesiac_i_tempo_z_jednej_serii(tmp_path, conn):
    # Jeden zamknięty miesiąc (styczeń): dochód z księgi 85 000 zł, wpłata składki
    # zdrowotnej 14 100 zł (limit odliczenia 2026: 14 100 zł).
    # Seria dla n = miesiąc koniec roku:
    #   P(n) = 85 000 * n - min(14 100 + 14 100 * (n - 1), 14 100) = 85 000 * n - 14 100
    # P(11) = 920 900 <= 1 000 000 < P(12) = 1 005 900, więc przekroczenie wypada w grudniu.
    # Kolumna tempo to tempo dochodu, 85 000 zł, z tego samego wzoru co prognoza, a nie
    # dochód po odjęciu składki (70 900 zł) z innego modelu.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis(conn, miesiac=f"{ROK}-01", przychod="85000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn, ile=1)
    _wplata_zdrowotnej(conn, data="2026-01-20", kwota="14100.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    danina = _pozycja(dane, "Danina")

    assert danina.tempo == Decimal("85000.00")
    assert danina.prognoza_konca_roku == Decimal("1005900.00")
    assert danina.prognoza_konca_roku == Decimal("85000.00") * 12 - Decimal("14100.00")
    assert danina.miesiac_przekroczenia == "2026-12"
    assert "2026-12" in (danina.prognoza_opis or "")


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


def test_vat_przekroczenie_bez_profilu_przy_czynnym_w_config_to_nieznany(tmp_path, conn):
    # Sprzedaż VAT 239 000 (styczeń) + 2 000 (luty) = 241 000 > 240 000,
    # przekroczenie 2026-02-05. Profilów brak, a config mówi „czynny": program
    # nie zna daty rejestracji, więc nie zgaduje „czynny od 1 stycznia" —
    # oś pokazuje „nieznany" z tym samym zdaniem co `NieustalonaUtrata`.
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac={1: "239000.00", 2: "2000.00"}, zamknij_do=3)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, status_vat="czynny"), conn, ROK, dzisiaj=DZISIAJ)
    licznik = uslugi_zwolnienie_vat.licznik(
        _cfg(tmp_path, status_vat="czynny"), conn, rok=ROK, dzisiaj=DZISIAJ
    )
    assert isinstance(licznik, uslugi_zwolnienie_vat.NieustalonaUtrata)
    vat = _pozycja(dane, "VAT")
    assert vat.status == os_podatkow.STATUS_NIEZNANY
    assert vat.uzycie is None and vat.prog is None
    # To samo zdanie co wspólny typ, nie parafraza: jedno źródło tekstu dla
    # skrzynki, osi i podsumowania.
    assert vat.powod == licznik.zdanie(spolka=False, status_w_configu=True)
    assert "program nie orzeka o utracie" in (vat.powod or "")


def test_vat_utrata_w_roku_z_profilem_to_pozycja_po_progu(tmp_path, conn):
    # Profil zwolniony obejmuje cały rok, VAT-R brak. Sprzedaż 239 000 + 2 000
    # = 241 000 > 240 000 (ręcznie), przekroczenie 2026-02-05: licznik zwraca
    # zużycie z utratą, a oś pokazuje liczby i status „po progu".
    _profil(conn, forma="skala", status_vat="zwolniony")
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac={1: "239000.00", 2: "2000.00"}, zamknij_do=3)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)
    vat = _pozycja(dane, "VAT")
    assert vat.status == os_podatkow.STATUS_PO_PROGU
    assert vat.uzycie == Decimal("241000.00")
    assert vat.prog == LIMIT_VAT_2026
    assert vat.zapas_do_progu == Decimal("-1000.00")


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


def test_brak_kartoteki_odmawia_tylko_pozycji_dochodowych(tmp_path, conn):
    # Zamknięte miesiące bez kartoteki ubezpieczonych: składek społecznych nie ma skąd
    # wziąć, więc dochód nie może być policzony.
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
    conn.execute("DELETE FROM podstawa_etatu")
    conn.execute("DELETE FROM ubezpieczony_status_historia")
    conn.execute("DELETE FROM ubezpieczony")
    conn.commit()

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    # Brak kartoteki odmawia tylko pozycji dochodowych (skala, danina)...
    skala = _pozycja(dane, "skali")
    assert skala.status == os_podatkow.STATUS_NIEZNANY
    assert skala.powod
    assert _pozycja(dane, "Danina").status == os_podatkow.STATUS_NIEZNANY
    # ...a VAT i terminy liczą się dalej, bez całej osi.
    assert _pozycja(dane, "VAT").status == os_podatkow.STATUS_PRZED_PROGIEM
    assert dane.terminy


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
    # Bez zamkniętych miesięcy dochodu z księgi nie ma: pozycje dochodowe to "nieznany" z powodem.
    for nazwa in ("skali", "Danina"):
        pozycja = _pozycja(dane, nazwa)
        assert pozycja.status == os_podatkow.STATUS_NIEZNANY
        assert "brak zamkniętych miesięcy" in (pozycja.powod or "")
    for p in dane.pozycje:
        if p.status in (
            os_podatkow.STATUS_PRZED_PROGIEM,
            os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI,
            os_podatkow.STATUS_NA_PROGU,
            os_podatkow.STATUS_NA_PROGU_WG_KSIEGI,
        ):
            assert p.tempo is None
            assert p.prognoza_opis is None
            assert p.prognoza_konca_roku is None
            assert p.uzycie == Decimal("0.00")


def test_formatuj_pokazuje_statusy_powody_i_zalozenie(tmp_path, conn):
    # Liniowiec: skala jest „nie dotyczy" (wiersz z powodem zamiast kwot),
    # danina „po progu wg księgi” (3 × 600 000 = 1 800 000 > 1 000 000).
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="600000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    wydruk = os_podatkow.formatuj(dane)

    assert "po progu wg księgi" in wydruk
    assert "1800000,00" in wydruk
    assert "nie dotyczy" in wydruk
    assert "Forma opodatkowania" in wydruk
    assert dane.zalozenie_tempa in wydruk


# --- rejestr i forma czytane na 1 grudnia roku osi -------------------------


def test_rok_osi_czyta_limit_zdrowotnej_z_1_grudnia_tego_roku(tmp_path, conn):
    # Dzień odczytu w 2026, rok osi 2027: limit z 1.12.2027 (15 100 zł), nie zł 14 100 zł
    # z dzisiejszego dnia. I odwrotnie: rok 2026 odczytany w lutym 2027.
    _profil(conn, forma="liniowy", status_vat="zwolniony")

    dane_2027 = os_podatkow.os_podatkow(
        _cfg(tmp_path, forma="liniowy"), conn, 2027, dzisiaj=DZISIAJ
    )
    assert _pozycja(dane_2027, "zdrowotnej").prog == Decimal("15100.00")

    dane_2026 = os_podatkow.os_podatkow(
        _cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=date(2027, 2, 10)
    )
    assert _pozycja(dane_2026, "zdrowotnej").prog == LIMIT_ZDROWOTNEJ_2026.quantize(Decimal("0.01"))


def test_rok_2028_liniowy_bez_wartosci_limitu_to_nieznany(tmp_path, conn):
    # Forma liniowa na 1.12.2028 jest znana z profilu, ale rejestr nie ma limitu
    # na ten rok: pozycja dostaje „nieznany” z powodem, nie kwotę z innego roku.
    _profil(conn, forma="liniowy", status_vat="zwolniony")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, 2028, dzisiaj=DZISIAJ)

    zdrowotna = _pozycja(dane, "zdrowotnej")
    assert zdrowotna.status == os_podatkow.STATUS_NIEZNANY
    assert zdrowotna.prog is None and zdrowotna.powod


def test_brak_profilu_na_1_grudnia_roku_to_forma_nieznana(tmp_path, conn):
    # Profil zaczyna się 2026-01-01, rok osi 2025: na 1.12.2025 profilu nie ma.
    # Forma nie jest zgadywana (dawniej po cichu „liniowy”), pozycje formy
    # dostają „nieznany” z powodem.
    _profil(conn, forma="liniowy", status_vat="zwolniony")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, 2025, dzisiaj=DZISIAJ)

    assert dane.forma_opodatkowania == os_podatkow.FORMA_NIEZNANA
    for fragment in ("skali", "zdrowotnej", "Danina"):
        pozycja = _pozycja(dane, fragment)
        assert pozycja.status == os_podatkow.STATUS_NIEZNANY, fragment
        assert pozycja.powod and "1.12.2025" in pozycja.powod, fragment


# --- tempo ujemne albo zerowe nie daje miesiąca przekroczenia ---------------


@pytest.mark.parametrize(("przychod", "koszty"), [("10000.00", "20000.00"), ("0.00", "0.00")])
def test_tempo_ujemne_lub_zerowe_nie_daje_miesiaca_przekroczenia(tmp_path, conn, przychod, koszty):
    # Strata (3 × −10 000 = −30 000) albo zero: tempo nie idzie ku progowi,
    # więc nie ma miesiąca przekroczenia ani „2026--11” z ujemnego numeru.
    _rok_skala(conn, przychod=przychod, koszty=koszty)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    for fragment in ("skali", "Danina"):
        pozycja = _pozycja(dane, fragment)
        assert pozycja.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI, fragment
        assert pozycja.miesiac_przekroczenia is None
        assert "--" not in (pozycja.prognoza_opis or "")
        assert "nie wiadomo bez innych dochodów" in (pozycja.prognoza_opis or "")


def test_strata_daje_ujemna_prognoze_konca_roku_bez_przekroczenia(tmp_path, conn):
    _rok_skala(conn, przychod="10000.00", koszty="20000.00")

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.uzycie == Decimal("-30000.00")
    assert skala.tempo == Decimal("-10000.00")
    assert skala.prognoza_konca_roku == Decimal("-120000.00")


# --- zastrzeżenie dochodu z księgi widoczne i statusy „wg księgi” ----------


def test_dochod_z_ksiegi_ma_widoczne_zastrzezenie_i_status_wg_ksiegi(tmp_path, conn):
    _rok_skala(conn, przychod="20000.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)
    skala = _pozycja(dane, "skali")
    danina = _pozycja(dane, "Danina")

    for pozycja in (skala, danina):
        assert pozycja.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
        assert pozycja.zastrzezenie and "Dolne oszacowanie" in pozycja.zastrzezenie
        # Prognoza z księgi nie może zapewniać, że próg nie zostanie przekroczony.
        assert "nie zostanie przekroczony" not in (pozycja.prognoza_opis or "")
    assert _pozycja(dane, "zdrowotnej").zastrzezenie is None
    assert _pozycja(dane, "VAT").zastrzezenie is None

    wydruk = os_podatkow.formatuj(dane)
    assert wydruk.count("zastrzeżenie: Dolne oszacowanie") == 2
    assert "przed progiem wg księgi" in wydruk


# --- mianownik tempa z zamkniętych miesięcy, wpłaty po dacie ---------------


def _wplata_zdrowotnej(
    conn: sqlite3.Connection, *, data: str, kwota: str, okres: str | None = None
) -> None:
    """Okres domyślnie to miesiąc wpłaty. Składka za inny miesiąc podaje `okres` jawnie."""
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES (?, ?, ?, ?)",
        ("skladka_zdrowotna", data, okres or data[:7], kwota),
    )


def test_prognoza_danina_liniowa_nie_ekstrapoluje_odliczenia_ponad_limit(tmp_path, conn):
    # Jeden zamknięty miesiąc (styczeń) z dochodem 1 000 000, wpłata roczna zdrowotnej 14 100
    # w styczniu (= limit). Prognoza podstawy: dochód z tempa 12 000 000 minus odliczenie ucięte
    # limitem, 14 100 (nie 14 100 + 14 100 × 11 = 169 200 ponad limit): 12 000 000 − 14 100 = 11 985 900.
    # Ekstrapolacja bez cięcia dałaby 11 830 800.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis(conn, miesiac=f"{ROK}-01", przychod="1000000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn, ile=1)
    _wplata_zdrowotnej(conn, data="2026-01-20", kwota="14100.00")

    dane = os_podatkow.os_podatkow(
        _cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=date(ROK, 2, 10)
    )
    danina = _pozycja(dane, "Danina")

    assert danina.prognoza_konca_roku == Decimal("11985900.00")


def test_skladka_za_grudzien_zaplacona_w_styczniu_odlicza_sie_w_roku_zaplaty(tmp_path, conn):
    # Składka za grudzień 2025 zapłacona 25 stycznia 2026 odlicza się w 2026 (art. 30c ust. 2 pkt 2
    # ustawy o PIT: składka zapłacona w roku podatkowym), tak samo jak składka za luty 2026 zapłacona
    # 20 lutego. Razem 300 + 300 = 600 zł. Tempo z zamkniętych styczeń–marzec: (300 + 300 + 0) / 3 = 200 zł.
    # Liczenie po okresie (grudzień 2025 poza rokiem 2026) dałoby 300 zł i tempo 100 zł.
    # Grudzień 2025 potrzebuje formy: zamknięty profil liniowy na 2025 r. (bez niego wpłata za okres bez profilu odmawia).
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2, 3):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="0.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)
    _wplata_zdrowotnej(conn, data="2026-01-25", kwota="300.00", okres="2025-12")
    _wplata_zdrowotnej(conn, data="2026-02-20", kwota="300.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    zdrowotna = _pozycja(dane, "zdrowotnej")

    assert zdrowotna.uzycie == Decimal("600.00")
    assert zdrowotna.tempo == Decimal("200.00")


def test_luka_w_zamknietych_miesiacach_nie_zaniza_tempa_wplat(tmp_path, conn):
    # Zamknięte styczeń i marzec, luty otwarty z wpłatą 900 zł. Tempo to wpłaty
    # z zamkniętych miesięcy / ich liczba: (300 + 300) / 2 = 300. Kumulacja do marca
    # dałaby 1500 / 3 = 500, wariant mieszany 1500 / 2 = 750.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2, 3):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="0.00", koszty="0.00")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    zamkniecie.zamknij_miesiac(conn, "2026-03")
    _wplata_zdrowotnej(conn, data="2026-01-20", kwota="300.00")
    _wplata_zdrowotnej(conn, data="2026-02-20", kwota="900.00")
    _wplata_zdrowotnej(conn, data="2026-03-20", kwota="300.00")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    zdrowotna = _pozycja(dane, "zdrowotnej")

    assert dane.miesiace_zamkniete == 2
    assert zdrowotna.uzycie == Decimal("1500.00")
    assert zdrowotna.tempo == Decimal("300.00")
    # Rzut: 1500 wpisane (ostatni wpis w marcu) plus 300 za każdy z dziewięciu miesięcy bez wpisu.
    assert zdrowotna.prognoza_konca_roku == Decimal("4200.00")
    assert zdrowotna.miesiac_przekroczenia is None


def test_tempo_wplat_pomija_wplate_za_zamkniety_miesiac_zaplacona_w_otwartym(tmp_path, conn):
    # Zamknięte 1–3. Składka za marzec zapłacona 5 kwietnia: do użycia (kasowo, do dnia)
    # wchodzi, do tempa NIE (data wpłaty leży w otwartym kwietniu).
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2, 3):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="0.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn)
    _wplata_zdrowotnej(conn, data="2026-01-20", kwota="300.00")
    _wplata_zdrowotnej(conn, data="2026-02-20", kwota="300.00")
    _wplata_zdrowotnej(conn, data="2026-04-05", kwota="300.00", okres="2026-03")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ)
    zdrowotna = _pozycja(dane, "zdrowotnej")

    assert zdrowotna.uzycie == Decimal("900.00")
    assert zdrowotna.tempo == Decimal("200.00")
    # Ostatni miesiąc z wpisem to kwiecień (wpłata w kwietniu), nie marzec.
    # Rzut: 900 wpisane plus 200 za każdy z ośmiu miesięcy (V–XII) = 2 500. Przy `ostatni` = 3
    # wyszłoby 900 + 200 × 9 = 2 700, więc asercja rozstrzyga o gałęzi `max(...)`.
    assert zdrowotna.prognoza_konca_roku == Decimal("2500.00")


# --- ryczałt nie odmawia osi i nie potrzebuje zbiegu tytułów ---------------


def test_ryczalt_dostaje_os_bez_zbiegu_tytulow(tmp_path, conn):
    # Ryczałtowiec nie ma dochodu liczonego przez silnik, więc brak potwierdzonego
    # zbiegu tytułów nie może odmawiać mu całej osi (tracone byłyby VAT i terminy).
    _profil(conn, forma="ryczalt", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis(conn, miesiac="2026-01", przychod="20000.00", koszty="0.00")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    conn.execute("DELETE FROM zakres_skladek_okresu")
    conn.execute("DELETE FROM ulga_skladkowa")
    conn.execute("DELETE FROM okres_ubezpieczenia")
    conn.execute("DELETE FROM podstawa_etatu")
    conn.execute("DELETE FROM ubezpieczony_status_historia")
    conn.execute("DELETE FROM ubezpieczony")
    conn.commit()

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)

    assert dane.forma_opodatkowania == "ryczalt"
    assert _pozycja(dane, "skali").status == os_podatkow.STATUS_NIE_DOTYCZY
    assert _pozycja(dane, "zdrowotnej").status == os_podatkow.STATUS_NIE_DOTYCZY
    # Danina z ryczałtu: przychód z ryczałtu nie wchodzi do podstawy (art. 30h ust. 2), więc
    # pozycja jest „nie dotyczy” z podstawą w powodzie, a nie „nieznany”.
    danina = _pozycja(dane, "Danina")
    assert danina.status == os_podatkow.STATUS_NIE_DOTYCZY
    assert danina.uzycie is None and danina.prog is None
    assert "art. 30h ust. 2" in (danina.powod or "")
    # Rejestr sprzedaży pusty: licznik VAT liczy 0, więc pozycja jest liczbowa i przed progiem.
    assert _pozycja(dane, "VAT").status == os_podatkow.STATUS_PRZED_PROGIEM


# --- dochód z księgi zaokrąglony do złotych przed porównaniem --------------


def test_dochod_z_ksiegi_zaokraglony_do_zlotych_przed_progiem(tmp_path, conn):
    # 3 × 40 000,13 = 120 000,39: co do grosza ponad progiem (po progu), ale po
    # zaokrągleniu ROUND_HALF_UP do złotych równo 120 000 = próg (na progu), jak w
    # rocznym silniku PIT.
    _rok_skala(conn, przychod="40000.13")

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.uzycie == Decimal("120000.00")
    assert skala.status == os_podatkow.STATUS_NA_PROGU_WG_KSIEGI


def test_dochod_z_ksiegi_polowka_grosza_zaokragla_w_gore(tmp_path, conn):
    # 40 000,10 + 40 000,20 + 40 000,20 = 120 000,50. ROUND_HALF_UP daje 120 001, więc
    # po progu wg księgi. Domyślne HALF_EVEN dałoby 120 000 i „na progu”.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer, przychod in ((1, "40000.10"), (2, "40000.20"), (3, "40000.20")):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod=przychod, koszty="0.00")
    _zamknij_trzy_miesiace(conn)

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.uzycie == Decimal("120001.00")
    assert skala.zapas_do_progu == Decimal("-1.00")
    assert skala.status == os_podatkow.STATUS_PO_PROGU_WG_KSIEGI


@pytest.mark.parametrize(
    ("uzycie", "status"),
    [
        ("239999.99", os_podatkow.STATUS_PRZED_PROGIEM),
        ("240000.00", os_podatkow.STATUS_NA_PROGU),
        ("240000.40", os_podatkow.STATUS_PO_PROGU),
    ],
)
def test_vat_porownanie_co_do_grosza_bez_zaokraglenia_do_zlotych(uzycie, status):
    # Zaokrąglenie do złotych dotyczy wyłącznie dochodu z księgi. VAT i składka
    # porównują się co do grosza, więc 240 000,40 jest już po progu.
    pozycja = os_podatkow._pozycja_z_prog(
        nazwa="Limit zwolnienia z VAT (art. 113)",
        klucz="test",
        przepis="test",
        uzycie_opis="test",
        uzycie=Decimal(uzycie),
        baza=Decimal("0"),
        prog=Decimal("240000"),
        miesiace=0,
        ostatni=0,
        rok=ROK,
        z_ksiegi=False,
        zastrzezenie=None,
    )

    assert pozycja.status == status
    assert pozycja.zapas_do_progu == Decimal("240000") - Decimal(uzycie)


def _wyczysc_kartoteke(conn: sqlite3.Connection) -> None:
    """Kasuje kartotekę z `zasiej_zbieg_tytulow`, żeby test zasiał własny okres (jeden właściciel)."""
    conn.execute("DELETE FROM zakres_skladek_okresu")
    conn.execute("DELETE FROM ulga_skladkowa")
    conn.execute("DELETE FROM okres_ubezpieczenia")
    conn.execute("DELETE FROM podstawa_etatu")
    conn.execute("DELETE FROM ubezpieczony_status_historia")
    conn.execute("DELETE FROM ubezpieczony")
    conn.commit()


def _zasiej_skladki_preferencyjne(conn: sqlite3.Connection) -> None:
    """Właściciel na 05 70 00 z podstawą 1 441,80 zł (30% minimalnego 2026, 4 806 zł) od 1.01.2025
    z ulgą `preferencyjne_skladki`. Składki liczy kartoteka, nie stała."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
    )
    okres = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 70 00",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="1441.80",
    )
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )


def test_skladka_spoleczna_z_pelnego_zus_odejmowana_za_kazdy_zamkniety_miesiac(tmp_path, conn):
    # Pełny ZUS właściciela (05 10 00, podstawa 5 652,00 zł) z kartoteki: odliczenie PIT za miesiąc
    # 1 788,29 zł (E 1 103,27 + R 452,16 + C 138,47 + W 94,39; FP/FS nie wchodzą). Trzy zamknięte
    # miesiące po 20 000,00 zł przychodu dają dochód 3 × (20 000,00 − 1 788,29) = 54 635,13 zł.
    # Pozycja skali zaokrągla dochód z księgi do pełnych złotych (ROUND_HALF_UP, `_pozycja_z_prog`, d822e7fe8),
    # więc pokazuje 54 635 zł. Bez składki dochód byłby 60 000,00 zł.
    _rok_skala(conn, przychod="20000.00")
    _wyczysc_kartoteke(conn)
    zasiej_zus_wlasciciela(conn, rok=ROK)

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.uzycie == Decimal("54635.00")


def test_dochod_osi_za_zamkniety_rok_rowny_silnikowi_zaliczki(tmp_path, conn):
    # Skala 2026, cały rok zamknięty (odczyt 2027-02-10). Każdy miesiąc: przychód 20 000 zł, bez kosztów.
    # Pełny ZUS właściciela 1 788,29 zł za miesiąc, zapłacony poza czerwcem. Odlicza się składka ZAPŁACONA
    # (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT): 11 × 1 788,29 = 19 671,19 zł, nie 12 należnych (21 459,48 zł).
    # Spis remanentu w czerwcu 40 000 zł ponad początkowy 0 zł: korekta 40 000 zł wchodzi do dochodu czerwca,
    # a w lipcu, który nie ma spisu, wraca z minusem 40 000 zł (`roznica_narastajaco`, reguła:
    # różnica wchodzi tylko za miesiąc ze spisem). Spisu na 31.12 w tym teście nie ma, więc korekta nie zostaje
    # w dochodzie roku. Dochód roku: 12 × 20 000 − 19 671,19 + 40 000 − 40 000 = 220 328,81 zł. Silnik zaliczki
    # (`wylicz_narastajaco`) liczy tę samą kwotę; pozycja skali pokazuje ją zaokrągloną do pełnych złotych: 220 329 zł.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 13):
        miesiac = f"{ROK}-{numer:02d}"
        _wpis(conn, miesiac=miesiac, przychod="20000.00", koszty="0.00")
        if numer == 6:
            remanent_miesieczny.zapisz_remanent_miesieczny(
                conn, miesiac=miesiac, wartosc=Decimal("40000")
            )
        zamkniecie.zamknij_miesiac(conn, miesiac)
    _wyczysc_kartoteke(conn)
    zasiej_zus_wlasciciela(conn, rok=ROK, pominiete_miesiace=(6,))

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(2027, 2, 10))

    assert _pozycja(dane, "skali").uzycie == Decimal("220329.00")
    silnik = podatki_deklaracja.wylicz_narastajaco(conn, f"{ROK}-01", f"{ROK}-12")
    assert silnik.dochod_narastajaco == Decimal("220328.81")


def test_nieoplacona_skladka_nie_zmniejsza_dochodu_osi_skali(tmp_path, conn):
    # Ta sama kartoteka co wyżej (1 788,29 zł za miesiąc), ale bez wpłaty za marzec (`pominiete_miesiace`).
    # Odlicza się zapłacone: 2 × 1 788,29 = 3 576,58 zł. Dochód 3 × 20 000,00 − 3 576,58 = 56 423,42 zł,
    # a po zaokrągleniu do pełnych złotych 56 423 zł. Przed poprawką odejmowała się składka należna za marzec
    # i pozycja pokazywała 54 635 zł (zaliczka PIT liczy tak samo jak teraz).
    _rok_skala(conn, przychod="20000.00")
    _wyczysc_kartoteke(conn)
    zasiej_zus_wlasciciela(conn, rok=ROK, pominiete_miesiace=(3,))

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.uzycie == Decimal("56423.00")


def test_skladki_preferencyjne_z_kartoteki_nie_odmawiaja_osi_skali(tmp_path, conn):
    # Przedsiębiorca na składkach preferencyjnych (05 70, podstawa 1 441,80 zł) nie ma zbiegu 05 10,
    # więc bramka zbiegu nie może odmawiać mu pozycji dochodowych. Składka za miesiąc z kartoteki:
    # E 281,44 + R 115,34 + C 35,32 + W 24,08 = 456,18 zł (19,52%, 8%, 2,45%, 1,67% z 1 441,80 zł).
    # Dochód 3 × (20 000,00 − 456,18) = 58 631,46 zł. Dochód z księgi program zaokrągla do pełnych złotych
    # (ROUND_HALF_UP, `_pozycja_z_prog`, jak podstawę w rocznym silniku PIT), więc pozycja pokazuje 58 631 zł.
    _rok_skala(conn, przychod="20000.00")
    _wyczysc_kartoteke(conn)
    _zasiej_skladki_preferencyjne(conn)
    # Składka za każdy z trzech miesięcy zapłacona w tym miesiącu: oś odlicza składkę zapłaconą
    # (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT), a bez wpłaty nie ma czego odliczać.
    for numer in range(1, 4):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(ROK, numer, 10),
            okres=f"{ROK}-{numer:02d}",
            kwota=Decimal("456.18"),
        )

    skala = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "skali")

    assert skala.status != os_podatkow.STATUS_NIEZNANY
    assert not skala.powod
    assert skala.uzycie == Decimal("58631.00")


@pytest.mark.parametrize(
    ("sprzedaz", "vat", "status"),
    [
        ("250000.00", "57500.00", os_podatkow.STATUS_PRAWO_UTRACONE),
        ("240000.00", "55200.00", os_podatkow.STATUS_PRZED_PROGIEM),
    ],
)
def test_sprzedaz_ponad_limit_odbiera_prawo_w_roku_nastepnym(tmp_path, conn, sprzedaz, vat, status):
    # Sprzedaż 2026 netto ponad 240 000 zł: w 2027 zwolnienie nie przysługuje od 1 stycznia.
    # Dokładnie 240 000,00 prawa nie odbiera (porównanie ścisłe).
    _profil(conn, forma="skala", status_vat="zwolniony")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/1",
        data="2026-06-05",
        pozycje=(("23", sprzedaz, vat),),
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, 2027, dzisiaj=date(2027, 2, 10))

    assert _pozycja(dane, "VAT").status == status


def test_vat_prognoza_nie_spada_ponizej_zuzycia_z_miesiecy_otwartych(tmp_path, conn):
    # Zamknięte styczeń–marzec po 10 000 zł netto (tempo 10 000), w kwietniu otwartym 150 000 zł
    # (wpisany). Rzut: 180 000 wpisane plus 10 000 za każdy z ośmiu miesięcy bez wpisu
    # (maj–grudzień) = 260 000. Próg 240 000 osiągają październik (na progu), listopad go przekracza.
    _rok_skala(conn, przychod="20000.00")
    for numer, pozycje in (
        (1, (("23", "10000.00", "2300.00"),)),
        (2, (("23", "10000.00", "2300.00"),)),
        (3, (("23", "10000.00", "2300.00"),)),
        (4, (("23", "150000.00", "34500.00"),)),
    ):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn, numer=f"FV/{ROK}/{numer}", data=f"{ROK}-0{numer}-05", pozycje=pozycje
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)

    vat = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "VAT")

    assert vat.uzycie == Decimal("180000.00")
    assert vat.tempo == Decimal("10000.00")
    assert vat.prognoza_konca_roku == Decimal("260000.00")
    assert vat.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert vat.miesiac_przekroczenia == "2026-11"
    assert "2026-11" in (vat.prognoza_opis or "")


def test_vat_biezacy_miesiac_czesciowo_wpisany_dolicza_tempo(tmp_path, conn):
    # Zamknięte I–X po 20 000 zł netto (200 000, tempo 20 000). Listopad otwarty z wpisem
    # 20 000. Grudzień (bieżący miesiąc) z JEDNĄ fakturą 1 000: zużycie 221 000. Bieżący
    # miesiąc jest tylko częściowo wpisany, więc do niego dolicza się brakujące tempo:
    # 20 000 − 1 000 = 19 000, prognoza 240 000 (na progu). Model, w którym bieżący miesiąc liczy się
    # jako pełny, dałby prognozę 221 000 i zapewniałby zapas, którego nie ma. Mutacja „bieżący
    # miesiąc jako pełny” musi tu paść.
    _profil(conn, forma="skala", status_vat="zwolniony")
    for numer in range(1, 11):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{ROK}/{numer}",
            data=f"{ROK}-{numer:02d}-05",
            pozycje=(("23", "20000.00", "4600.00"),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
    for numer, netto, vat in ((11, "20000.00", "4600.00"), (12, "1000.00", "230.00")):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{ROK}/{numer}",
            data=f"{ROK}-{numer:02d}-05",
            pozycje=(("23", netto, vat),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
    for numer in range(1, 11):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")

    dane = os_podatkow.os_podatkow(
        _cfg(tmp_path), conn, ROK, dzisiaj=date(ROK, 12, 7)
    )
    vat = _pozycja(dane, "VAT")

    assert vat.uzycie == Decimal("221000.00")
    assert vat.tempo == Decimal("20000.00")
    assert vat.prognoza_konca_roku == Decimal("240000.00")
    assert vat.miesiac_przekroczenia is None
    assert "nie zostanie przekroczony" in (vat.prognoza_opis or "")


def test_vat_dopelnienie_przekracza_prog_miesiac_przekroczenia_to_biezacy(tmp_path, conn):
    # Zamknięte I–X po 20 000 zł netto (tempo 20 000), listopad otwarty 25 000, grudzień
    # (bieżący) z jedną fakturą 1 000. Zużycie 226 000 jest pod progiem, ale z dopełnieniem
    # 19 000 do bieżącego miesiąca wynosi 245 000 > 240 000. Przekroczenie wypada w grudniu, czyli
    # w miesiącu odczytu, nie w „ostatni + 1” (tam już nie ma miesiąca), i zdanie o braku
    # przekroczenia byłoby fałszywe. Prognoza to 245 000.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    netto = {m: "20000.00" for m in range(1, 11)}
    netto.update({11: "25000.00", 12: "1000.00"})
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac=netto, zamknij_do=10)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(ROK, 12, 7))
    vat = _pozycja(dane, "VAT")

    assert vat.uzycie == Decimal("226000.00")
    assert vat.prognoza_konca_roku == Decimal("245000.00")
    assert vat.miesiac_przekroczenia == "2026-12"
    assert "2026-12" in (vat.prognoza_opis or "")
    assert "nie zostanie przekroczony" not in (vat.prognoza_opis or "")


def test_vat_przekroczenie_w_biezacym_miesiacu_z_dopelnieniem(tmp_path, conn):
    # Zamknięte I–IX po 20 000 zł netto (tempo 20 000), październik otwarty 45 000, listopad
    # (bieżący, 15.11) z 5 000. Zużycie 230 000 pod progiem, a z dopełnieniem 15 000 do
    # listopada 245 000 > 240 000. Przekroczenie wypada w listopadzie (`2026-11`), a nie w grudniu.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    netto = {m: "20000.00" for m in range(1, 10)}
    netto.update({10: "45000.00", 11: "5000.00"})
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac=netto, zamknij_do=9)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(ROK, 11, 15))
    vat = _pozycja(dane, "VAT")

    assert vat.uzycie == Decimal("230000.00")
    assert vat.miesiac_przekroczenia == "2026-11"
    assert vat.prognoza_konca_roku == Decimal("265000.00")


def test_vat_dopelnienie_biezacego_gdy_wpis_pozniejszy_niz_biezacy(tmp_path, conn):
    # Zamknięte I–X po 20 000 zł (tempo 20 000), listopad (bieżący, otwarty) 5 000, grudzień 1 000
    # wpisany pozniej niż miesiąc odczytu. Zużycie z całego roku to 206 000. Listopad dostaje brakującą
    # część tempa (15 000), a grudzień jako ostatni wpisany jest już w zużyciu, więc prognoza to
    # 206 000 + 15 000 = 221 000 zł. Próg 240 000 nie jest przekroczony, bez miesiąca.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    netto = {m: "20000.00" for m in range(1, 11)}
    netto.update({11: "5000.00", 12: "1000.00"})
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac=netto, zamknij_do=10)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(ROK, 11, 15))
    vat = _pozycja(dane, "VAT")

    assert vat.uzycie == Decimal("206000.00")
    assert vat.prognoza_konca_roku == Decimal("221000.00")
    assert vat.miesiac_przekroczenia is None


@pytest.mark.parametrize(
    ("biezacy", "wpisane_biezacy"),
    [
        (miesiac, Decimal(wpis))
        for miesiac in range(2, 13)
        for wpis in ("0", "1000", "5000", "19000", "20000", "25000", "45000")
    ],
)
def test_vat_niezmiennik_brak_miesiaca_iff_prognoza_nie_przekracza_progu(
    tmp_path, conn, biezacy, wpisane_biezacy
):
    # Niezmiennik dla KAŻDEGO miesiąca odczytu 2–12 (grudzień włącznie) i dla wpisu w nim od 0 do
    # ponad tempo: miesiąc przekroczenia jest None dokładnie wtedy, gdy prognoza końca roku nie
    # przekracza progu. Zamknięte miesiące 1–(bieżący − 1) po 20 000 (tempo 20 000); bieżący
    # ma wpis `wpisane_biezacy` (0 = brak wpisu, wtedy nie ma dopełnienia i miesiąc bieżący nie jest
    # ostatnim wpisanym).
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    netto = {m: "20000.00" for m in range(1, biezacy)}
    if wpisane_biezacy > 0:
        netto[biezacy] = str(wpisane_biezacy)
    _vat_sprzedaz_miesiecy(conn, netto_na_miesiac=netto, zamknij_do=biezacy - 1)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(ROK, biezacy, 7))
    vat = _pozycja(dane, "VAT")
    assert vat.prog is not None and vat.uzycie is not None
    assert vat.prognoza_konca_roku is not None

    if vat.uzycie > vat.prog:
        # Zużycie już przekracza próg: przekroczenie minêło, więc miesiąc przyszły to None
        # z założenia (status „po progu”). Niezmiennik dotyczy tylko przyszłego przekroczenia.
        assert vat.status == os_podatkow.STATUS_PO_PROGU
        assert vat.miesiac_przekroczenia is None
        assert vat.prognoza_konca_roku > vat.prog
        return

    przekracza = vat.prognoza_konca_roku > vat.prog
    assert (vat.miesiac_przekroczenia is None) == (not przekracza), (
        biezacy,
        wpisane_biezacy,
        vat.prognoza_konca_roku,
        vat.miesiac_przekroczenia,
    )


def test_rok_zakonczony_nie_ma_prognozy_ani_miesiaca_przekroczenia(tmp_path, conn):
    # Rok 2026 już zakończony (odczyt 2027-02-10). Zamknięte 1–11 po 20 000 zł netto:
    # zużycie 220 000, tempo 20 000, ostatni 11. Gdyby rzut został policzony, wyszłoby
    # 220 000 + 20 000 × 1 = 240 000 i przekroczenie w grudniu, czyli prognoza na miesiące, które
    # już minęły. Wynik roku to zużycie, bez miesiąca przyszłego.
    _profil(conn, forma="skala", status_vat="zwolniony")
    # Remanent jest pozycją nr 1 księgi, więc idzie przed wpisami (jak w `_rok_skala`).
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 12):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{ROK}/{numer}",
            data=f"{ROK}-{numer:02d}-05",
            pozycje=(("23", "20000.00", "4600.00"),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="0.00", koszty="0.00")
    for numer in range(1, 12):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(2027, 2, 10))
    vat = _pozycja(dane, "VAT")

    assert vat.uzycie == Decimal("220000.00")
    assert vat.tempo == Decimal("20000.00")
    assert vat.prognoza_konca_roku == Decimal("220000.00")
    assert vat.miesiac_przekroczenia is None


@pytest.mark.parametrize(
    ("forma", "fragment", "przychod", "wplata_zdrowotnej"),
    [
        ("skala", "Próg skali", "12000.00", None),
        ("liniowy", "zdrowotnej", "0.00", "2500.00"),
        ("liniowy", "Danina", "120000.00", None),
    ],
)
def test_rok_zakonczony_bez_rzutu_w_skali_skladce_i_daninie(
    tmp_path, conn, forma, fragment, przychod, wplata_zdrowotnej
):
    # Rok 2026 zakończony (odczyt 2027-02-10), zamknięte 1–5. Każda z tych pozycji jest pod progiem,
    # a tempo z pięciu miesięcy dałoby przekroczenie w 2026: skala w miesiącu 11 (60 000 + 12 000 × n,
    # próg 120 000), składka w miesiącu 6 (12 500 + 2 500 × n, limit 14 100), danina w miesiącu 9
    # (seria 120 000 × n, próg 1 000 000). Dla roku zakończonego wynik to zużycie, bez miesiąca.
    _profil(conn, forma=forma, status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 6):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod=przychod, koszty="0.00")
        if wplata_zdrowotnej is not None:
            _wplata_zdrowotnej(conn, data=f"{ROK}-{numer:02d}-20", kwota=wplata_zdrowotnej)
    _zamknij_trzy_miesiace(conn, ile=5)

    dane = os_podatkow.os_podatkow(
        _cfg(tmp_path, forma=forma), conn, ROK, dzisiaj=date(2027, 2, 10)
    )
    pozycja = _pozycja(dane, fragment)

    assert pozycja.uzycie is not None
    assert pozycja.prognoza_konca_roku == pozycja.uzycie
    assert pozycja.miesiac_przekroczenia is None
    assert "rok zakończony" in (pozycja.prognoza_opis or "")


def test_rok_zakonczony_z_wpisem_w_otwartym_grudniu_mowi_ze_wynik_to_zamkniete(tmp_path, conn):
    # Rok 2026 zakończony (odczyt 2027-02-10). Zamknięte 1–5 po 20 000 zł przychodu: dochód 100 000,
    # pod progiem 120 000. Grudzień zostaje otwarty z 50 000 zł przychodu. Gdyby wszedł do wyniku,
    # dochód wyniósłby 150 000 i przekroczyłby próg. Opis ma to powiedzieć i wskazać 2026-12.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 6):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="20000.00", koszty="0.00")
    _wpis(conn, miesiac=f"{ROK}-12", przychod="50000.00", koszty="0.00")
    _zamknij_trzy_miesiace(conn, ile=5)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(2027, 2, 10))
    skala = _pozycja(dane, "skali")

    assert skala.uzycie == Decimal("100000.00")
    assert skala.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert skala.miesiac_przekroczenia is None
    assert "tylko zamknięte miesiące" in (skala.prognoza_opis or "")
    assert "2026-12" in (skala.prognoza_opis or "")


def test_skladka_za_okres_na_innej_formie_nie_zuzywa_limitu_liniowca(tmp_path, conn):
    # Skala w 2026, liniowy od 2027. Składka za grudzień 2026 (forma skali) zapłacona 20.01.2027 nie
    # należy do odliczenia liniowca. Składka za styczeń 2027 (liniowy) zapłacona 25.01.2027 należy.
    # Zużycie limitu 2027 to 400 zł, a nie 900 zł.
    _profil(conn, forma="skala", status_vat="zwolniony")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        wylaczenia_art113=(),
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("500.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 25),
        okres="2027-01",
        kwota=Decimal("400.00"),
    )

    dane = os_podatkow.os_podatkow(
        _cfg(tmp_path, forma="liniowy"), conn, 2027, dzisiaj=date(2027, 2, 10)
    )

    assert _pozycja(dane, "zdrowotnej").uzycie == Decimal("400.00")


def test_strata_z_lat_ubieglych_obniza_dochod_do_progu_skali(tmp_path, conn):
    # Skala 2026: dochód z ksiąg 150 000 (3 × 50 000 zamknięte). Strata z 2025 (80 000) odliczona w 2026
    # w kwocie 40 000 (50 % straty). Próg skali liczy się od 150 000 − 40 000 = 110 000: pod progiem 120 000,
    # zapas 10 000. Bez odliczenia wyszedłby dochod 150 000, po progu.
    _rok_skala(conn, przychod="50000.00")
    strata = straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=Decimal("80000"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=ROK, kwota=Decimal("40000"), jednorazowe=False)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)
    skala = _pozycja(dane, "skali")

    assert skala.uzycie == Decimal("110000.00")
    assert skala.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert skala.zapas_do_progu == Decimal("10000.00")
    # Danina za 2026 nie odlicza straty (art. 30h ust. 2 w brzmieniu Dz.U. 2026 poz. 592): podstawa 150 000.
    assert _pozycja(dane, "Danina").uzycie == Decimal("150000.00")


def test_danina_2027_odlicza_strate_a_2026_nie(tmp_path, conn):
    # Od daniny za 2027 strata z art. 9 pomniejsza podstawę (art. 30h ust. 2 pkt 1 lit. a w brzmieniu
    # Dz.U. 2026 poz. 1585). Dochód z ksiąg 2027: 3 × 50 000 = 150 000, strata 80 000 odliczona w 2027
    # w kwocie 40 000. Podstawa daniny 2027 to 110 000 zł.
    _profil(conn, forma="skala", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"2027-{numer:02d}", przychod="50000.00", koszty="0.00")
        zamkniecie.zamknij_miesiac(conn, f"2027-{numer:02d}")
    strata = straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=Decimal("80000"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=2027, kwota=Decimal("40000"), jednorazowe=False)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, 2027, dzisiaj=date(2027, 4, 10))

    assert _pozycja(dane, "Danina").uzycie == Decimal("110000.00")


def test_strata_schodzi_raz_od_wyniku_tempo_i_prognoza_przed_strata(tmp_path, conn):
    # Skala 2026: zamknięte I–III po 30 000 zł przychodu, dochód 90 000 zł przed stratą. Strata z lat
    # ubiegłych 60 000 zł odliczona w 2026 jednorazowo (art. 9 ust. 3 pkt 2). Tempo to 30 000 zł na miesiąc
    # PRZED stratą. Prognoza końca roku: 30 000 × 12 − 60 000 = 300 000 zł. Wynik po stracie w miesiącu n to
    # 30 000 × n − 60 000, więc przekroczenie 120 000 zł (30 000 × n > 180 000) wypada w n = 7, czyli w lipcu.
    # Bieżące zużycie zostaje po stracie: 90 000 − 60 000 = 30 000 zł.
    _rok_skala(conn, przychod="30000.00")
    strata = straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=Decimal("60000"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=ROK, kwota=Decimal("60000"), jednorazowe=True)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ)
    skala = _pozycja(dane, "skali")

    assert skala.uzycie == Decimal("30000.00")
    assert skala.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert skala.tempo == Decimal("30000.00")
    assert skala.prognoza_konca_roku == Decimal("300000.00")
    assert skala.miesiac_przekroczenia == "2026-07"
    # Danina za 2026 nie odlicza straty, więc jej podstawa to 90 000 zł.
    assert _pozycja(dane, "Danina").uzycie == Decimal("90000.00")


def test_danina_liniowa_2027_strata_schodzi_od_tempa_i_kazdego_punktu_serii(tmp_path, conn):
    # Liniowy 2027, zamknięte I–III po 300 000 zł przychodu, bez kosztów i bez wpłat składki zdrowotnej:
    # dochód 900 000 zł przed stratą, tempo 300 000 zł na miesiąc. Strata z lat ubiegłych 200 000 zł
    # odliczona w 2027 jednorazowo. Bieżące zużycie po stracie: 900 000 − 200 000 = 700 000 zł.
    # Seria po stracie: P(n) = 300 000 × n − 200 000. P(4) = 1 000 000 nie przekracza progu (równość to
    # „na progu”), P(5) = 1 300 000 przekracza, więc przekroczenie w maju, 2027-05. Prognoza końca roku:
    # P(12) = 3 600 000 − 200 000 = 3 400 000 zł.
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        _wpis(conn, miesiac=f"2027-{numer:02d}", przychod="300000.00", koszty="0.00")
        zamkniecie.zamknij_miesiac(conn, f"2027-{numer:02d}")
    strata = straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=Decimal("200000"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=2027, kwota=Decimal("200000"), jednorazowe=True)

    dane = os_podatkow.os_podatkow(_cfg(tmp_path), conn, 2027, dzisiaj=date(2027, 4, 10))
    danina = _pozycja(dane, "Danina")

    assert danina.uzycie == Decimal("700000.00")
    assert danina.status == os_podatkow.STATUS_PRZED_PROGIEM_WG_KSIEGI
    assert danina.tempo == Decimal("300000.00")
    assert danina.prognoza_konca_roku == Decimal("3400000.00")
    assert danina.miesiac_przekroczenia == "2027-05"


def test_luka_w_zamknietych_nie_daje_miesiaca_juz_zamknietego(tmp_path, conn):
    # Zamknięte styczeń i marzec, po 5 000 zł składki zdrowotnej w każdym: wpisane 10 000.
    # Tempo 5 000 na kolejny miesiąc daje 15 000 > 14 100 w kwietniu. Marzec jest już zamknięty
    # i wpisany, więc nie może wypaść jako miesiąc przekroczenia (bez tej podpory wyszedłby 2026-03).
    _profil(conn, forma="liniowy", status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in (1, 2, 3):
        _wpis(conn, miesiac=f"{ROK}-{numer:02d}", przychod="0.00", koszty="0.00")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    zamkniecie.zamknij_miesiac(conn, "2026-03")
    _wplata_zdrowotnej(conn, data="2026-01-20", kwota="5000.00")
    _wplata_zdrowotnej(conn, data="2026-03-20", kwota="5000.00")

    zdrowotna = _pozycja(
        os_podatkow.os_podatkow(_cfg(tmp_path, forma="liniowy"), conn, ROK, dzisiaj=DZISIAJ),
        "zdrowotnej",
    )

    assert zdrowotna.tempo == Decimal("5000.00")
    assert zdrowotna.miesiac_przekroczenia == "2026-04"


def test_status_vat_czytany_na_dzien_odczytu_nie_na_1_grudnia(tmp_path, conn):
    # Zwolnienie do końca sierpnia, czynny podatnik od września. Odczyt w kwietniu widzi zwolnienie
    # (licznik liczbowy), odczyt w październiku widzi czynnego podatnika. Forma i rejestr czytane są na
    # koniec roku, status VAT na dzień odczytu.
    _profil(conn, forma="skala", status_vat="zwolniony")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 9, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )

    wiosna = _pozycja(os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=DZISIAJ), "VAT")
    jesien = _pozycja(
        os_podatkow.os_podatkow(_cfg(tmp_path), conn, ROK, dzisiaj=date(2026, 10, 10)), "VAT"
    )

    assert wiosna.status == os_podatkow.STATUS_PRZED_PROGIEM
    assert jesien.status == os_podatkow.STATUS_NIE_DOTYCZY


def test_wydruk_osi_wcina_kolejne_linie_opisu_terminu() -> None:
    """Termin z dopiskiem po nowej linii (np. „Zeznanie złożone”) ma w wydruku osi wcięcie, tak jak w konsoli CLI.
    Bez wcięcia dopisek zaczyna się w kolumnie 0 i wygląda jak kolejny nagłówek sekcji. Termin przesunięty z dnia
    wolnego dostaje „(ustawowo …)” przy pierwszej linii, a nie na końcu dopisku."""
    from datetime import date as data_

    from eliczydlo.terminarz.model import Termin

    terminy = (
        Termin(data=data_(2027, 4, 30), opis="Zaliczka za 2026\nZeznanie złożone", data_ustawowa=data_(2027, 4, 30)),
        Termin(data=data_(2027, 5, 3), opis="CIT-8 za 2026\nSprawdź dane", data_ustawowa=data_(2027, 5, 1)),
    )
    dane = os_podatkow.DaneOsiPodatkow(
        rok=2026,
        na_dzien=data_(2027, 1, 10),
        forma_opodatkowania="skala",
        miesiace_zamkniete=0,
        pozycje=(),
        terminy=terminy,
        zalozenie_tempa="zalozenie",
    )
    tekst = os_podatkow.formatuj(dane)
    assert "  2027-04-30  Zaliczka za 2026\n                Zeznanie złożone" in tekst
    assert "  2027-05-03  CIT-8 za 2026 (ustawowo 2027-05-01)\n                Sprawdź dane" in tekst
