"""Składki społeczne z działalności: dispatch trybów, Fundusz Pracy
(art. 259–261 ustawy o rynku pracy) i wzór podstawy Małego ZUS Plus
(art. 18c u.s.u.s.).

Liczby oczekiwane policzone RĘCZNIE z reguł z `podatki.rejestr_regul`
(2026: minimalne 4 806 zł, prognoza 9 420 zł, dolna granica pełnego ZUS
5 652,00 zł; 2027: minimalne 4 950 zł, prognoza 10 033 zł, dolna granica
6 019,80 zł; stawki 19,52/8/2,45/1,67%, FP 1,0% + FS 1,45% = 2,45%) i
porównane ze stroną zus.pl „Wysokość składek…” (138,47 zł od podstawy
5 652 zł). Odnowienie progu wiekowego: PESEL-y testowe mają
poprawną sumę kontrolną, daty urodzenia w treści testu."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import skladka_roczna
from eliczydlo.podatki import skladki_spoleczne
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_pit36l_xml import _config
from tests.test_uslugi_podatki_skladka_i_platnosci import _cfg

#: Mężczyzna ur. 1990-01-01 (36 lat w 2026 — pod progiem FP).
PESEL_MEZCZYZNA_36 = "90010100016"
#: Kobieta ur. 1970-01-01 (56 lat w 2026 — po progu 55).
PESEL_KOBIETA_56 = "70010100025"
#: Mężczyzna ur. 1966-07-15 (59 lat w dniu 2026-07-14 — pod progiem 60).
PESEL_MEZCZYZNA_59 = "66071500014"
#: Mężczyzna ur. 1966-07-14 (60 lat dokładnie 2026-07-14 — próg osiągnięty).
PESEL_MEZCZYZNA_60 = "66071400017"

ZAKRES_PELNY = ("emerytalne", "rentowe", "chorobowe", "wypadkowe")
ZAKRES_BEZ_CHOROBOWEJ = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")


def _baza(
    tmp_path: Path, pesel: str = PESEL_MEZCZYZNA_36
) -> tuple[sqlite3.Connection, int]:
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=pesel, rola="wlasciciel"
    )
    return conn, uid


def _okres(
    conn: sqlite3.Connection,
    uid: int,
    kod_tytulu: str,
    *,
    od: date = date(2025, 1, 1),
    do: date | None = None,
    podstawa: str | None = None,
    zakres: tuple[str, ...] = ZAKRES_PELNY,
    podstawa_er_z_etatu: str | None = None,
    mzp_rok: int | None = None,
) -> int:
    """Okres ubezpieczenia; podstawa z etatu idzie do kartoteki podstaw za miesiące
    okresu, jak w kartotece osoby (nie w okresie). Podstawa MZP idzie na `mzp_rok`,
    a gdy go nie ma, na rok początku okresu; test liczyący miesiące innego roku podaje go jawnie."""
    mzp = kod_tytulu.replace(" ", "")[:4] in podatki_ubezpieczenie.KODY_MZP
    okres_id = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod_tytulu,
        obowiazuje_od=od,
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None if mzp else podstawa,
        zakres_skladek=zakres,
    )
    if mzp and podstawa is not None:
        # Podstawa MZP jest na rok kalendarzowy (migracja 0251), nie w okresie.
        podatki_ubezpieczenie.zapisz_podstawe_mzp(
            conn, ubezpieczony_id=uid, rok=mzp_rok or od.year, kwota=Decimal(podstawa)
        )
    if podstawa_er_z_etatu is not None:
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn,
            ubezpieczony_id=uid,
            miesiac_od=od.strftime("%Y-%m"),
            miesiac_do=do.strftime("%Y-%m") if do else None,
            kwota=Decimal(podstawa_er_z_etatu),
        )
    return okres_id


def _ulga(
    conn: sqlite3.Connection,
    okres_id: int,
    rodzaj: str,
    *,
    od: date = date(2026, 1, 1),
    do: date | None = date(2026, 12, 31),
) -> int:
    # Odpowiedź o byłego pracodawcę ćwiczy test_podatki_ubezpieczenie; tu domyślnie „nie” tam, gdzie ulga ją niesie,
    # a przy wakacjach i Małym ZUS Plus pola nie ma.
    return podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj=rodzaj,
        obowiazuje_od=od,
        obowiazuje_do=do,
        podstawa_prawna="test",
        byly_pracodawca=False if rodzaj in ("ulga_na_start", "preferencyjne_skladki") else None,
    )


# --- dispatch trybów i Fundusz Pracy ----------------------------------------


def test_pelny_zus_2026_kwoty_recznie_i_fp(tmp_path: Path):
    """Podstawa 5 652 zł, mężczyzna 36 lat, 2026: E 1 103,27 (19,52%),
    R 452,16 (8%), W 94,39 (1,67%), chorobowa 138,47 (2,45%), FP+FS
    138,47 (2,45% = 138,474 → w dół); odliczenie PIT bez FP/FS."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.kod_tytulu == "051000"
    assert wynik.podstawa == Decimal("5652.00")
    assert wynik.emerytalne == Decimal("1103.27")
    assert wynik.rentowe == Decimal("452.16")
    assert wynik.wypadkowe == Decimal("94.39")
    assert wynik.chorobowe == Decimal("138.47")
    assert wynik.fp_fs == Decimal("138.47")
    assert wynik.fgsp == Decimal("0.00")
    # art. 26 ust. 1 pkt 2 lit. a ustawy o PIT: FP/FS nie odliczają od dochodu
    assert wynik.odliczenie_pit == Decimal("1788.29")
    # IX.02 DRA: IV.37 + VII.03
    assert wynik.suma_do_zaplaty == Decimal("1926.76")


def test_podstawa_ponizej_dolnej_granicy_60_procent_odmowa(tmp_path: Path):
    """Dolna granica pełnego ZUS to 60% prognozy (art. 18 ust. 8), nie
    minimalne wynagrodzenie: w 2026 r. 5 652,00 zł. Podstawa tuż pod nią —
    odmowa, choć jest wyższa od minimalnego wynagrodzenia 4 806 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="5651.99", od=date(2026, 1, 1))

    with pytest.raises(
        PodatkiError,
        match="60% prognozowanego",
    ):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()


def test_podstawa_miedzy_minimum_a_60_procentem_2027_odmowa(tmp_path: Path):
    """Podstawa między minimalnym wynagrodzeniem (4 950 zł) a 60% prognozy
    (6 019,80 zł) w 2027 r. to NIE pełny ZUS — odmowa z art. 18 ust. 8 i
    kwotą 6 019,80 zł, bo przyjęcie jej zaniżałoby DRA o 177,20 zł na
    miesiąc."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="5500.00", od=date(2027, 1, 1))

    with pytest.raises(
        PodatkiError,
        match="6019.80",
    ):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()


def test_fp_zero_dla_kobiety_po_55(tmp_path: Path):
    conn, uid = _baza(tmp_path, pesel=PESEL_KOBIETA_56)
    _okres(conn, uid, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.fp_fs == Decimal("0.00")
    # same składki społeczne — tylko FP znika
    assert wynik.emerytalne == Decimal("1103.27")


def test_fp_przed_progiem_i_po_urodzinach(tmp_path: Path):
    """Mężczyzna ur. 1966-07-15: w lipcu 2026 ma 59 lat — płaci; ur.
    1966-07-14 od sierpnia 2026 ma 60 lat (art. 261) — nie płaci. Program
    liczy wiek na PIERWSZY dzień miesiąca, więc w samym miesiącu
    urodzin FP jeszcze jest (do potwierdzenia z poradnikiem ZUS o FP)."""
    conn, uid = _baza(tmp_path, pesel=PESEL_MEZCZYZNA_59)
    _okres(conn, uid, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    assert wynik.fp_fs == Decimal("138.47")
    conn.close()

    conn2, uid2 = _baza(tmp_path / "druga", pesel=PESEL_MEZCZYZNA_60)
    _okres(conn2, uid2, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))
    wynik2 = skladki_spoleczne.tryb_skladek_w_miesiacu(conn2, "2026-08")
    assert wynik2.fp_fs == Decimal("0.00")
    conn2.close()


def test_fp_pesel_z_bledna_data_odmowa(tmp_path: Path):
    """Baza (CHECK) wymaga 11 cyfr, więc „brak PESEL-u" nie istnieje —
    odmową jest PESEL, którego nie da się odczytać jako daty (dzień 00):
    próg wiekowy art. 261 jest wtedy nieweryfikowalny."""
    conn, uid = _baza(tmp_path)
    conn.execute("UPDATE ubezpieczony SET pesel = '90010000012' WHERE id = ?", (uid,))
    conn.commit()
    _okres(conn, uid, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))

    with pytest.raises(
        NieprawidloweDaneError,
        match="kontroli daty urodzenia",
    ):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()


def test_fp_rok_bez_ustawy_budzetowej_nie_odmawia_odliczenia(tmp_path: Path):
    """FP i FS za 2027 czekają na ustawę budżetową. Brak stawki nie odmawia trybu składek ani odliczenia do PIT,
    bo odliczenie to `suma` bez FP i FS. Kwota FP zostaje nieznana (None), a odmowa pada dopiero przy sumie do zapłaty.
    Ręcznie: 6 019,80 × 19,52 % = 1 175,06; × 8 % = 481,58; × 2,45 % = 147,49; × 1,67 % = 100,53;
    suma 1 175,06 + 481,58 + 147,49 + 100,53 = 1 904,66 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="6019.80", od=date(2027, 1, 1))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2027-01").odliczenie_pit
    conn.close()

    assert wynik.fp_fs is None
    assert wynik.odliczenie_pit == Decimal("1904.66")
    assert odliczenie == Decimal("1904.66")
    with pytest.raises(PodatkiError) as blad:
        _ = wynik.suma_do_zaplaty
    # odmowa bierze się z braku reguły FP_STAWKA na 2027 (ustawa budżetowa nie ogłoszona), tym samym kodem co wcześniej
    assert blad.value.kod == "podatki.brak_reguly"
    assert "fp_stawka" in str(blad.value)
    assert "ustawy budżetowej" in str(blad.value)


def test_limit_2027_nie_uznaje_miesiaca_z_nieznanym_fp_za_nieznany(tmp_path: Path):
    """Miesiąc z nieznaną stawką FP ma znaną podstawę, więc limit rocznej podstawy liczy go jako pewny.
    Ręcznie: limit 2027 to 300 990 zł (art. 19 ust. 1 u.s.u.s.); styczeń 200 000 zł zostawia na luty 100 990 zł.
    Emerytalna lutego: 100 990 × 19,52 % = 19 713,248, czyli 19 713,25 zł. Gdyby styczeń liczył się jako nieznany,
    luty odmawiałby z `OdmowaMiesiacaRecznego`."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="200000.00", od=date(2027, 1, 1))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-02")
    conn.close()

    assert wynik.przekroczenie_limitu
    assert wynik.podstawa_er == Decimal("100990.00")
    assert wynik.emerytalne == Decimal("19713.25")
    assert wynik.fp_fs is None


def test_zbieg_fp_zero(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=("zdrowotne",),
        podstawa=None, podstawa_er_z_etatu="5000.00",
    )

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.suma == Decimal("0.00")
    assert wynik.fp_fs == Decimal("0.00")


def test_ulga_na_start_fp_zero(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 40 00", od=date(2026, 4, 1), zakres=("zdrowotne",))
    _ulga(conn, okres, "ulga_na_start", od=date(2026, 4, 1), do=date(2026, 9, 30))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.suma == Decimal("0.00")
    assert wynik.fp_fs == Decimal("0.00")


def test_preferencyjne_fp_zero(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    okres = _okres(
        conn, uid, "05 70 00", od=date(2026, 1, 1),
        podstawa="1441.80",
    )
    _ulga(conn, okres, "preferencyjne_skladki")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("281.44")  # 19,52% × 1441,80
    assert wynik.fp_fs == Decimal("0.00")  # 30% minimalnego < próg FP


def test_mzp_fp_od_podstawy_ponizej_minimum_zero(tmp_path: Path):
    """MZP z podstawą wyliczoną ze wzoru (2 465,76) jest niższa od
    minimalnego wynagrodzenia, więc FP nie powstaje (art. 259 ust. 2) —
    składki społeczne są, FP nie."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1), podstawa="2465.76", mzp_rok=2026)
    _ulga(conn, okres, "maly_zus_plus")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("481.32")  # 19,52% × 2465,76
    assert wynik.fp_fs == Decimal("0.00")


def test_mzp_fp_od_podstawy_co_najmniej_minimum(tmp_path: Path):
    """MZP z podstawą zadeklarowaną wyżej niż wzór (ust. 8), tu 4 806 zł:
    podstawa ≥ minimalnego wynagrodzenie, więc FP powstaje — 2,45% ×
    4 806 = 117,747 → 117,75 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1), podstawa="4806.00", mzp_rok=2026)
    _ulga(conn, okres, "maly_zus_plus")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("938.13")  # 19,52% × 4806
    assert wynik.fp_fs == Decimal("117.75")


def test_preferencyjna_fp_od_podstawy_ponad_minimum(tmp_path: Path):
    """Preferencyjna podstawa zadeklarowana 5 000,00 zł: art. 259 ust. 1
    ustawy o rynku pracy (t.j. Dz.U. 2026 poz. 1575) nie wyłącza podstawy
    z art. 18a u.s.u.s., więc FP/FS powstaje od podstawy ≥ minimalnego
    wynagrodzenia — 2,45% × 5 000 = 122,50 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="5000.00")
    _ulga(conn, okres, "preferencyjne_skladki")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("976.00")  # 19,52% × 5000
    assert wynik.fp_fs == Decimal("122.50")  # 2,45% × 5000


def test_preferencyjna_fp_od_30_procent_minimum_zero(tmp_path: Path):
    """Preferencyjna podstawa 1 441,80 zł (30% minimalnego): poniżej progu
    FP (minimalne wynagrodzenie, art. 259 ust. 2), więc FP/FS zero, choć
    składki społeczne są."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("281.44")  # 19,52% × 1441,80
    assert wynik.fp_fs == Decimal("0.00")


def test_preferencyjna_z_chorobowa_35_32(tmp_path: Path):
    """Preferencyjna podstawa 1 441,80 zł (30% minimalnego) z dobrowolną
    chorobową: C = 2,45% × 1 441,80 = 35,32 zł, składki społeczne są, FP/FS
    zero (poniżej progu minimalnego wynagrodzenia)."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.chorobowe == Decimal("35.32")
    assert wynik.fp_fs == Decimal("0.00")


def test_dwa_okresy_0510_rozne_podstawy_odmowa(tmp_path: Path):
    """Dwa okresy 05 10 w jednym miesiącu z różnymi podstawami
    deklarowanymi (6 000,00 i 6 500,00 zł): odmowa — program nie wybiera
    pierwszej podstawy po cichu, bo DRA potrzebuje jednej podstawy na
    miesiąc (miesiąc ze zmianą podstawy idzie do e-Płatnika)."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 8, 10),
        podstawa="6000.00",
    )
    _okres(conn, uid, "05 10 00", od=date(2026, 8, 11), do=None, podstawa="6500.00")

    with pytest.raises(PodatkiError, match="różne zadeklarowane podstawy"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()


def test_pierwszy_miesiac_niepelny_pelny_zus_liczy_proporcje(tmp_path: Path):
    """Pełny ZUS od 13. lipca 2026 z najniższą podstawą 5 652,00 zł (art. 18 ust. 9 u.s.u.s.):
    19 dni podlegania z 31 dni miesiąca, więc 5 652,00 × 19 / 31 = 3 464,13 zł. Składki od tej
    podstawy: emerytalna 19,52%, rentowa 8%, wypadkowa 1,67%, chorobowa 2,45%. FP i FS (2,45%)
    liczy się od podstawy 5 652,00 zł w przeliczeniu na cały miesiąc (art. 259 ust. 1 ustawy
    o rynku pracy), więc próg minimalnego wynagrodzenia jest spełniony."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="5652.00")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()

    assert wynik.podstawa == Decimal("3464.13")
    assert wynik.emerytalne == Decimal("676.20")  # 3 464,13 × 19,52%
    assert wynik.rentowe == Decimal("277.13")  # 3 464,13 × 8%
    assert wynik.chorobowe == Decimal("84.87")  # 3 464,13 × 2,45%
    assert wynik.wypadkowe == Decimal("57.85")  # 3 464,13 × 1,67%
    assert wynik.fp_fs == Decimal("84.87")  # 3 464,13 × 2,45%


def test_pierwszy_miesiac_luty_proporcja_z_28_dni(tmp_path: Path):
    """Start 13.02.2026: 16 dni z 28 w lutym, 5 652,00 × 16 / 28 = 3 229,71 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 2, 13), podstawa="5652.00")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-02")
    conn.close()

    assert wynik.podstawa == Decimal("3229.71")


def test_pierwszy_miesiac_pelny_zus_wyzsza_podstawa_odmowa(tmp_path: Path):
    """Podstawa 6 000,00 zł w miesiącu startu w trakcie: ust. 8a i ust. 9 dają tu dwa wyniki,
    a program nie zgaduje, który użyć, więc odmowa z art. 18 ust. 8a i 9."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="6000.00")

    with pytest.raises(PodatkiError, match="art. 18 ust. 8a i 9") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_pierwszy_miesiac_zbieg_bez_odmowy(tmp_path: Path):
    """Zbieg tytułów od 13. dnia miesiąca (zakres wyłącznie zdrowotny, bez podstawy)
    za lipiec: składki społeczne zerowe, bez odmowy. Kwoty właściciela się nie
    zmieniają."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 7, 13), zakres=("zdrowotne",),
        podstawa_er_z_etatu="5000.00",
    )

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()

    assert wynik.suma_do_zaplaty == Decimal("0.00")


def test_pierwszy_miesiac_preferencyjna_liczy_proporcje(tmp_path: Path):
    """Preferencyjna podstawa 05 70 od 13. lipca 2026: najniższa to 30% minimalnego 4 806 zł,
    czyli 1 441,80 zł, a za 19 dni z 31 wychodzi 1 441,80 × 19 / 31 = 883,68 zł. W przeliczeniu
    na cały miesiąc podstawa nie osiąga minimalnego wynagrodzenia, więc FP i FS zero."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2026, 7, 13), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()

    assert wynik.podstawa == Decimal("883.68")
    assert wynik.emerytalne == Decimal("172.49")  # 883,68 × 19,52%
    assert wynik.fp_fs == Decimal("0.00")


def test_pierwszy_miesiac_preferencyjna_wyzsza_podstawa_odmowa(tmp_path: Path):
    """Preferencyjna podstawa 2 000,00 zł od 13. dnia miesiąca: taka jak przy pełnym ZUS, odmowa."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2026, 7, 13), podstawa="2000.00")
    _ulga(conn, okres, "preferencyjne_skladki")

    with pytest.raises(PodatkiError, match="art. 18 ust. 8a i 9") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_pierwszy_miesiac_maly_zus_plus_odmowa(tmp_path: Path):
    """Mały ZUS Plus od 13. dnia miesiąca z podstawą 2 465,76 zł (w widełkach
    art. 18c ust. 2): za część miesiąca odmowa z zasad podstawy MZP (art. 18c ust. 3–4),
    a nie z warunków ust. 11. Proporcji najniższej podstawy tu nie ma."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 7, 13), podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus")

    with pytest.raises(PodatkiError, match="art. 18c ust. 3") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_ciaglosc_dwoch_okresow_w_miesiacu_bez_odmowy(tmp_path: Path):
    """Drugi okres 05 10 zaczyna się 15.08.2026, ale pierwszy trwa do 14.08
    bez przerwy: to kontynuacja ubezpieczenia, nie objęcie w trakcie
    miesiąca, więc art. 18 ust. 9 nie działa i odmowy nie ma. Składka
    emerytalna za pełny miesiąc: 19,52% × 5 652 = 1 103,27 zł."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 8, 14),
        podstawa="5652.00",
    )
    _okres(conn, uid, "05 10 00", od=date(2026, 8, 15), podstawa="5652.00")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()

    assert wynik.emerytalne == Decimal("1103.27")


def test_zakres_rozny_w_miesiacu_pelny_zus_odmowa(tmp_path: Path):
    """Przykład z kontroli: 01-14.09 bez chorobowej, 15-30.09 z chorobową,
    ta sama podstawa 5 652,00 zł. Program nie bierze zakresu pierwszego
    okresu po cichu, bo chorobowa za drugą połowę miesiąca to 138,47 zł."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 9, 1), do=date(2026, 9, 14),
        podstawa="5652.00", zakres=ZAKRES_BEZ_CHOROBOWEJ,
    )
    _okres(conn, uid, "05 10 00", od=date(2026, 9, 15), podstawa="5652.00")

    with pytest.raises(PodatkiError, match="różne zakresy składek") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


ZBIEG_ZDROWOTNA = ("zdrowotne",)


@pytest.mark.parametrize(
    ("miesiac", "podstawa_z_etatu", "odmowa"),
    [
        # Minimalne wynagrodzenie 2026: 4 806 zł (art. 18 ust. 4 pkt 5a). Równe
        # minimum nie jest niższe, więc zbieg się potwierdza.
        ("2026-12", "4806.00", False),
        ("2026-12", "4800.00", True),
        # Minimalne wynagrodzenie 2027: 4 950 zł.
        ("2027-01", "4950.00", False),
        ("2027-01", "4900.00", True),
    ],
)
def test_zbieg_art_9_ust_1a_progi_minimum_miesiaca(
    tmp_path: Path, miesiac: str, podstawa_z_etatu: str, odmowa: bool
):
    """Zbieg z podstawą z etatu równą minimum potwierdza się (składki z działalności
    tylko zdrowotne, zero), a podstawa o grosz niższa odmawia (art. 9 ust. 1a)."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA,
        podstawa_er_z_etatu=podstawa_z_etatu,
    )
    if odmowa:
        with pytest.raises(PodatkiError, match="art. 9 ust. 1a") as blad:
            skladki_spoleczne.tryb_skladek_w_miesiacu(conn, miesiac)
        assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
    else:
        wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, miesiac)
        assert wynik.suma_do_zaplaty == Decimal("0.00")
    conn.close()


def test_zbieg_zmiana_pensji_to_nowy_okres_marzec_przechodzi_kwiecien_odmawia(tmp_path: Path):
    """Pensja 5 000,00 zł do 31.03.2027 i 4 900,00 zł od 1.04.2027: marzec przechodzi
    (5 000 zł ≥ 4 950 zł), kwiecień odmawia (4 900 zł < 4 950 zł)."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2027, 1, 1), do=date(2027, 3, 31),
        zakres=ZBIEG_ZDROWOTNA, podstawa_er_z_etatu="5000.00",
    )
    _okres(
        conn, uid, "05 10 00", od=date(2027, 4, 1),
        zakres=ZBIEG_ZDROWOTNA, podstawa_er_z_etatu="4900.00",
    )

    marzec = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-03")
    assert marzec.suma_do_zaplaty == Decimal("0.00")
    with pytest.raises(PodatkiError, match="art. 9 ust. 1a") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-04")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zbieg_bez_podstawy_z_etatu_w_miesiacu_otwartym_odmawia(tmp_path: Path):
    """Brak podstawy z etatu za miesiąc otwarty: program nie wie, czy działalność
    podlega emerytalnemu i rentowym, więc nie przyjmuje zbiegu za pewnik."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA)

    with pytest.raises(PodatkiError, match="podstawy emerytalnej i rentowej z etatu") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zbieg_zamkniety_miesiac_bez_podstawy_odmawia_jak_otwarty(tmp_path: Path):
    """Zamknięcie miesiąca w KPiR nie potwierdza zbiegu. Grudzień 2026 zamknięty, zbieg, brak
    podstawy z etatu: odmowa, tak jak w miesiącu otwartym. Zbiegu bez podstawy nie wolno przyjąć
    za pokrycie, więc zero zł za ten miesiąc (dawne zachowanie) było błędem."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-12')")
    conn.commit()

    with pytest.raises(PodatkiError, match="podstawy emerytalnej i rentowej z etatu") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zbieg_zamkniety_miesiac_z_podstawa_ponizej_minimum_odmawia(tmp_path: Path):
    """Grudzień 2026 zamknięty, zbieg, podstawa z etatu 2 403,00 zł to połowa minimum 2026 (4 806,00 zł).
    Zbieg nie zachodzi, bo osoba podlega też emerytalnemu z działalności: odmowa, zero nie."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA,
        podstawa_er_z_etatu="2403.00",
    )
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-12')")
    conn.commit()

    with pytest.raises(PodatkiError, match="niższa niż minimalne wynagrodzenie 4806") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zbieg_zamkniety_miesiac_z_podstawa_rowna_minimum_potwierdza_zbieg(tmp_path: Path):
    """Grudzień 2026 zamknięty, podstawa z etatu 4 806,00 zł (równa minimum 2026) potwierdza zbieg:
    składki z działalności zero, bez odmowy."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA,
        podstawa_er_z_etatu="4806.00",
    )
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-12')")
    conn.commit()

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert wynik.suma_do_zaplaty == Decimal("0.00")


def test_preferencyjne_zbieg_zdrowotny_przy_etacie_rownym_minimum_daje_zero(tmp_path: Path):
    """Kod 05 70 00, zakres tylko zdrowotny, etat 4 806,00 zł = minimum 2026. Art. 9 ust. 1 i 1a u.s.u.s.: etat od
    minimum wyłącza emerytalną i rentową z działalności, więc preferencyjna podstawa 1 441,80 zł (30 % minimum) nie
    liczy E, R ani W. Składki społeczne z działalności to 0,00 zł, bez odmowy, bo etat potwierdza zbieg."""
    conn, uid = _baza(tmp_path)
    okres = _okres(
        conn, uid, "05 70 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA,
        podstawa="1441.80", podstawa_er_z_etatu="4806.00",
    )
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2026, 1, 1), do=date(2026, 12, 31))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert wynik.suma_do_zaplaty == Decimal("0.00")


def test_maly_zus_plus_zbieg_zdrowotny_przy_etacie_rownym_minimum_daje_zero(tmp_path: Path):
    """Kod 05 90 00, zakres tylko zdrowotny, etat 4 806,00 zł = minimum 2026: jak wyżej, podstawa MZP 3 000 zł nie
    liczy E, R ani W z działalności (art. 9 ust. 1 i 1a u.s.u.s.). Suma składek społecznych to 0,00 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(
        conn, uid, "05 90 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA,
        podstawa="3000.00", podstawa_er_z_etatu="4806.00",
    )
    _ulga(conn, okres, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert wynik.suma_do_zaplaty == Decimal("0.00")


def test_wakacje_pelny_zus_z_chorobowa_przy_etacie_od_minimum_odmawia(tmp_path: Path):
    """Pełny ZUS 5 652,00 zł z chorobowym, wakacje składkowe we wrześniu 2026 i etat 4 806,00 zł (minimum). Chorobowa
    z działalności nie przysługuje przy etacie od minimum (art. 9 ust. 1 i 1a, art. 11 ust. 2). Kontrola wypada przed
    zwolnieniem z art. 17a, a nie po nim, więc odmowa pada także w miesiącu wakacji."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00", podstawa_er_z_etatu="4806.00")
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 9, 1), do=date(2026, 9, 30))

    with pytest.raises(PodatkiError, match="nie są obowiązkowe"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()


def test_zmiana_podstawy_od_miesiaca_nastepnego_liczy_sie_z_nowej_kwoty(tmp_path: Path):
    """Podstawa z etatu jest kwotą za miesiąc, więc zmiana pensji daje nową kwotę
    od miesiąca, który ją obejmuje. Grudzień z 4 900 zł (≥ 4 806 zł) przechodzi,
    listopad z 5 000 zł też; nie ma tu odmowy za to, że okresy się zmieniają."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 11, 30),
        zakres=ZBIEG_ZDROWOTNA, podstawa_er_z_etatu="5000.00",
    )
    _okres(
        conn, uid, "05 10 00", od=date(2026, 12, 1),
        zakres=ZBIEG_ZDROWOTNA, podstawa_er_z_etatu="4900.00",
    )

    listopad = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert listopad.suma_do_zaplaty == Decimal("0.00")
    assert grudzien.suma_do_zaplaty == Decimal("0.00")


def test_pole_podstawa_4806_od_lipca_2026_i_4950_od_stycznia_2027(tmp_path: Path):
    """Przypadek z pola: 4 806,00 zł od 07.2026 i 4 950,00 zł od 01.2027. Lipiec 2026
    i styczeń 2027 przechodzą (podstawa równa minimum potwierdza zbieg), a okno 2026
    zamyka się na 12.2026, bo zmiana od stycznia zamyka tylko otwarte okno wcześniejsze."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 1), zakres=ZBIEG_ZDROWOTNA)
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2027-01", miesiac_do=None, kwota=Decimal("4950.00")
    )

    okna = [(w.miesiac_od, w.miesiac_do) for w in podatki_ubezpieczenie.lista_podstaw_etatu(conn, uid)]
    lipiec = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    styczen = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()

    assert okna == [("2027-01", None), ("2026-07", "2026-12")]
    assert lipiec.suma_do_zaplaty == Decimal("0.00")
    assert styczen.suma_do_zaplaty == Decimal("0.00")


def test_pole_podstawa_4900_od_stycznia_2027_odmawia_z_nazwa_przepisu(tmp_path: Path):
    """4 900,00 zł od 01.2027 jest poniżej minimum 4 950,00 zł (art. 18 ust. 4 pkt 5a),
    więc styczeń odmawia, a poprzednie okno 2026 nie ma wpływu na tę odmowę."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 1), zakres=ZBIEG_ZDROWOTNA)
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2027-01", miesiac_do=None, kwota=Decimal("4900.00")
    )

    with pytest.raises(PodatkiError, match="art. 18 ust. 4 pkt 5a") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_brak_podstawy_z_etatu_odmowa_podaje_polecenie_do_uzupelnienia(tmp_path: Path):
    """Brak podstawy za miesiąc otwarty: komunikat podaje polecenie, którym człowiek
    ją wpisze (program nie zgaduje kwoty)."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 1), zakres=ZBIEG_ZDROWOTNA)

    with pytest.raises(PodatkiError, match="podatki podstawa-etatu") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_wymagaj_zbiegu_art_9_ust_1a_granica_i_brak_podstawy():
    """Funkcja publiczna dla wołających spoza składek z działalności: 4 806,00 zł
    za 12.2026 potwierdza zbieg, 4 805,99 zł i brak podstawy odmawiają."""
    skladki_spoleczne.wymagaj_zbiegu_art_9_ust_1a(Decimal("4806.00"), "2026-12")
    with pytest.raises(PodatkiError, match="art. 9 ust. 1a"):
        skladki_spoleczne.wymagaj_zbiegu_art_9_ust_1a(Decimal("4805.99"), "2026-12")
    with pytest.raises(PodatkiError, match="podstawy emerytalnej i rentowej z etatu"):
        skladki_spoleczne.wymagaj_zbiegu_art_9_ust_1a(None, "2026-12")


def test_podstawa_z_etatu_czytana_z_kartoteki_podstaw_dziesietnie(tmp_path: Path):
    """Kwota z kartoteki podstaw wraca dziesiętnie z dwoma miejscami po przecinku,
    za miesiące okna i tylko za nie."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), zakres=ZBIEG_ZDROWOTNA)
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-03", miesiac_do="2026-06", kwota=Decimal("4806")
    )

    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-06"
    ) == Decimal("4806.00")
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-07"
    ) is None
    conn.close()


def test_zakres_rozny_zbieg_bez_podstawy_odmowa(tmp_path: Path):
    """Dziura w zbiegu: pierwszy okres ma tylko zdrowotną, a od 15. dnia
    dopisano emerytalne bez podstawy. Bez kontroli zakresu zbieg z pierwszego
    okresu wygrywa po cichu i miesiąc wychodzi z zerem."""
    conn, uid = _baza(tmp_path)
    _okres(
        conn, uid, "05 10 00", od=date(2026, 9, 1), do=date(2026, 9, 14),
        zakres=("zdrowotne",),
    )
    _okres(
        conn, uid, "05 10 00", od=date(2026, 9, 15),
        zakres=("emerytalne", "zdrowotne"),
    )

    with pytest.raises(PodatkiError, match="różne zakresy składek") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zakres_rozny_w_miesiacu_preferencyjna_odmowa(tmp_path: Path):
    """Ta sama sytuacja co przy pełnym ZUS, na preferencyjnej podstawie 05 70:
    pierwszy okres bez chorobowej, drugi z chorobową, podstawa 5 652,00 zł."""
    conn, uid = _baza(tmp_path)
    pierwszy = _okres(
        conn, uid, "05 70 00", od=date(2026, 9, 1), do=date(2026, 9, 14),
        podstawa="5652.00", zakres=ZAKRES_BEZ_CHOROBOWEJ,
    )
    _ulga(conn, pierwszy, "preferencyjne_skladki")
    drugi = _okres(conn, uid, "05 70 00", od=date(2026, 9, 15), podstawa="5652.00")
    _ulga(conn, drugi, "preferencyjne_skladki")

    with pytest.raises(PodatkiError, match="różne zakresy składek") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_zakres_rozny_w_miesiacu_maly_zus_plus_odmowa(tmp_path: Path):
    """Mały ZUS Plus, ta sama sytuacja: pierwszy okres bez chorobowej, drugi
    z chorobową, podstawa 5 652,00 zł (górna granica widełek, dopuszczalna)."""
    conn, uid = _baza(tmp_path)
    pierwszy = _okres(
        conn, uid, "05 90 00", od=date(2026, 9, 1), do=date(2026, 9, 14),
        podstawa="5652.00", zakres=ZAKRES_BEZ_CHOROBOWEJ,
    )
    _ulga(conn, pierwszy, "maly_zus_plus")
    drugi = _okres(conn, uid, "05 90 00", od=date(2026, 9, 15), podstawa="5652.00")
    _ulga(conn, drugi, "maly_zus_plus")

    with pytest.raises(PodatkiError, match="różne zakresy składek") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_pierwszy_miesiac_proporcja_wchodzi_do_odliczenia_pit(tmp_path: Path):
    """Odliczenie za lipiec dla zaliczki PIT i karty składki zdrowotnej bierze składki od
    proporcjonalnej podstawy 3 464,13 zł: emerytalna 676,20 + rentowa 277,13 + chorobowa 84,87
    + wypadkowa 57,85 = 1 096,05 zł. Zaliczka PIT narastająco przestaje być odmową."""
    conn, uid = _baza(tmp_path)
    oznacz_profil_vat(conn)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="5652.00")

    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-07")
    conn.close()

    assert odliczenie.odliczenie_pit == Decimal("1096.05")
    assert odliczenie.reczna is False


def test_mzp_podstawa_ponad_gorna_granica_przyjeta_jako_granica(tmp_path: Path):
    """Widełki art. 18c ust. 2: podstawa zadeklarowana ponad 60% prognozy
    (5 652,00 zł w 2026 r.) nie wchodzi w należności. Program przyjmuje granicę
    5 652,00 zł, a Mały ZUS Plus nadal przysługuje."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1), podstawa="5652.01", mzp_rok=2026)
    _ulga(conn, okres, "maly_zus_plus")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()
    assert wynik.podstawa == Decimal("5652.00")
    assert wynik.emerytalne == Decimal("1103.27")  # 5 652,00 × 19,52%


def _rok_2026_z_dwiema_kwotami_minimalnego(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rejestr zna jedną kwotę minimalnego wynagrodzenia na rok, więc rok z dwiema
    kwotami trzeba podmienić w fiksturze: 4 806 zł od 1 stycznia (kwota z rejestru),
    a od 1 lipca kwota FIKCYJNA 5 000 zł, żeby dolna granica z lipca dała inną liczbę."""
    reguly: list[rejestr_regul.Regula] = []
    for regula in rejestr_regul.REGULY:
        if (
            regula.klucz == rejestr_regul.MINIMALNE_WYNAGRODZENIE
            and regula.obowiazuje_od == date(2026, 1, 1)
        ):
            reguly.append(replace(regula, obowiazuje_do=date(2026, 6, 30)))
            reguly.append(
                replace(
                    regula,
                    wartosc=Decimal("5000.00"),
                    obowiazuje_od=date(2026, 7, 1),
                    obowiazuje_do=date(2026, 12, 31),
                    zrodlo="fikstura testu: kwota fikcyjna od 1 lipca 2026, nie z rozporządzenia",
                )
            )
        else:
            reguly.append(regula)
    monkeypatch.setattr(rejestr_regul, "REGULY", tuple(reguly))


def test_mzp_dolna_granica_z_minimalnego_ze_stycznia_nie_z_lipca(
    monkeypatch: pytest.MonkeyPatch,
):
    """Art. 18c ust. 2: podstawa nie może być niższa niż 30% minimalnego obowiązującego
    w styczniu. Ręcznie: 30% × 4 806 zł = 1 441,80 zł; 30% z kwoty fikcyjnej z lipca
    dałoby 1 500,00 zł, czyli błąd. Górna granica: 60% × 9 420 zł = 5 652,00 zł."""
    _rok_2026_z_dwiema_kwotami_minimalnego(monkeypatch)
    assert skladki_spoleczne.granice_mzp(date(2026, 7, 1)) == (
        Decimal("1441.80"),
        Decimal("5652.00"),
    )
    assert skladki_spoleczne.granice_mzp(date(2026, 1, 1)) == (
        Decimal("1441.80"),
        Decimal("5652.00"),
    )


def test_mzp_od_lipca_podstawa_nizsza_od_dolnej_liczona_z_minimum_ze_stycznia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Podstawa zadeklarowana 1 000 zł za lipiec 2026 w roku z dwiema kwotami minimalnego
    (4 806 zł od 1 stycznia, fikcyjne 5 000 zł od 1 lipca) przyjmuje dolną granicę z
    kwoty ze stycznia: 1 441,80 zł. Ręcznie: 19,52% × 1 441,80 zł = 281,44 zł (emerytalne)."""
    _rok_2026_z_dwiema_kwotami_minimalnego(monkeypatch)
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1), podstawa="1000.00", mzp_rok=2026)
    _ulga(conn, okres, "maly_zus_plus")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")
    conn.close()
    assert wynik.podstawa == Decimal("1441.80")
    assert wynik.emerytalne == Decimal("281.44")


def test_limit_mzp_okresy_60_miesiecy_otwiera_nowy_okres(tmp_path: Path):
    """Ręcznie (art. 18c ust. 11a–11c): okres 60 miesięcy działalności zaczyna się
    od 11.2021 (pierwszy miesiąc z podstawą) i kończy 10.2026. Z podstawą były
    11–12.2021 (2) i 01.2024–10.2026 (34): razem 36, czyli limit. Drugi okres zaczyna się
    od 11.2026: 11–12.2026 z podstawą (2) i 01.2027 (1) to 3 z 36, więc przyjmuje się.
    Okno kroczące 60 miesięcy dla 01.2027 (02.2022–01.2027) liczyłoby 34 + 2 + 1 = 37
    i odmawiałoby, więc test odróżnia bloki od okna."""
    conn, uid = _baza(tmp_path)
    mzp_a = _okres(conn, uid, "05 90 00", od=date(2021, 11, 1), do=date(2021, 12, 31), podstawa="4000.00")
    _ulga(conn, mzp_a, "maly_zus_plus", od=date(2021, 11, 1), do=date(2021, 12, 31))
    _okres(conn, uid, "05 10 00", od=date(2022, 1, 1), do=date(2023, 12, 31))
    mzp_b = _okres(conn, uid, "05 90 00", od=date(2024, 1, 1), do=date(2026, 10, 31), podstawa="4000.00")
    _ulga(conn, mzp_b, "maly_zus_plus", od=date(2024, 1, 1), do=date(2026, 10, 31))
    mzp_c = _okres(conn, uid, "05 90 00", od=date(2026, 11, 1), do=date(2026, 12, 31), podstawa="4000.00")
    _ulga(conn, mzp_c, "maly_zus_plus", od=date(2026, 11, 1), do=date(2026, 12, 31))
    _okres(conn, uid, "05 10 00", od=date(2027, 1, 1))
    skladki_spoleczne._limit_mzp_36_z_60(conn, uid, date(2027, 1, 1))
    conn.close()


def test_limit_mzp_zawieszone_miesiace_nie_zjadaja_limitu_36(tmp_path: Path):
    """36 kolejnych miesięcy z ulgą MZP (01.2024–12.2026), z nich 6 w całości zawieszonych (01–06.2024).
    Miesiąc zawieszony w całości nie podlega ubezpieczeniu (art. 36a ust. 2), więc nie zjada limitu 36 z 60
    (art. 18c ust. 11c). Zostaje 30 miesięcy z podstawą; 37. miesiąc kalendarzowy (01.2027) to 31. Limit nie
    jest przekroczony."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2024, 1, 1), do=date(2026, 12, 31), podstawa="4000.00")
    _ulga(conn, okres, "maly_zus_plus", od=date(2024, 1, 1), do=date(2026, 12, 31))
    _zawieszenie(conn, date(2024, 1, 1), date(2024, 6, 30))
    skladki_spoleczne._limit_mzp_36_z_60(conn, uid, date(2027, 1, 1))
    conn.close()


def test_limit_mzp_37_miesiac_w_okresie_odmowa(tmp_path: Path):
    """11.2021–10.2024 to 36 miesięcy z podstawą; 11.2024 jako 37. w tym samym
    okresie 60 miesięcy przekracza limit."""
    conn, uid = _baza(tmp_path)
    mzp = _okres(conn, uid, "05 90 00", od=date(2021, 11, 1), do=date(2024, 10, 31), podstawa="4000.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2021, 11, 1), do=date(2024, 10, 31))
    _okres(conn, uid, "05 10 00", od=date(2024, 11, 1))
    with pytest.raises(PodatkiError, match="limit Małego ZUS Plus"):
        skladki_spoleczne._limit_mzp_36_z_60(conn, uid, date(2024, 11, 1))
    conn.close()


def test_wakacje_pelny_zus_podstawa_60_procent_z_budzetu(tmp_path: Path):
    """Wakacje 12.2026 przy pełnym ZUS (art. 18d): podstawa 60% prognozy 2026
    = 9 420 × 60% = 5 652,00 zł. Emerytalna 5 652 × 19,52% = 1 103,27 zł, rentowa
    5 652 × 8% = 452,16 zł. Całość z budżetu (art. 16 ust. 4a): ubezpieczony 0,00 zł,
    FP i FS 0,00 zł. Zadeklarowana w kartotece podstawa 10 000 zł nie jest brana pod uwagę (C294#3)."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="10000.00")
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 1), do=date(2026, 12, 31))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert wynik.podstawa == Decimal("5652.00")
    assert wynik.emerytalne == Decimal("1103.27")
    assert wynik.rentowe == Decimal("452.16")
    assert wynik.budzet_emerytalne == Decimal("1103.27")
    assert wynik.budzet_rentowe == Decimal("452.16")
    assert wynik.suma == Decimal("0.00")
    assert wynik.odliczenie_pit == Decimal("0.00")
    assert wynik.fp_fs == Decimal("0.00")


def test_odliczenie_miesiaca_z_wakacjami_ma_flage_i_zero(tmp_path: Path):
    """Ten sam miesiąc 12.2026 co wyżej: składki idą do budżetu, więc odliczenie z działalności
    to 0,00 zł. Flaga `wakacje` mówi wołającym, że zero ma powód inny niż zbieg czy ulga na start."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1))
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 1), do=date(2026, 12, 31))
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-12")
    conn.close()
    assert odliczenie.wakacje is True
    assert odliczenie.odliczenie_pit == Decimal("0")


def test_wakacje_maly_zus_plus_podstawa_z_art_18c(tmp_path: Path):
    """Wakacje 12.2026 przy Małym ZUS Plus: podstawa z art. 18c z kartoteki 4 000,00 zł
    (w widełkach 1 441,80–5 652,00). Emerytalna 4 000 × 19,52% = 780,80 zł idzie
    do budżetu, ubezpieczony 0,00 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1), podstawa="4000.00", mzp_rok=2026)
    _ulga(conn, okres, "maly_zus_plus")
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 1), do=date(2026, 12, 31))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert wynik.podstawa == Decimal("4000.00")
    assert wynik.budzet_emerytalne == Decimal("780.80")
    assert wynik.suma == Decimal("0.00")


def test_wakacje_zbieg_bez_skladek_odmowa(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), zakres=("zdrowotne",))
    # Wiersz wprost: zapis ulgi odmawia przy okresie bez pełnych składek, a ten test sprawdza odmowę liczenia.
    conn.execute(
        "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
        "podstawa_prawna) VALUES (?, 'wakacje_skladkowe', '2026-12-01', '2026-12-31', 'art. 17a')",
        (okres,),
    )
    with pytest.raises(PodatkiError, match="pełnymi składkami"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()


def test_wakacje_zapis_tylko_na_caly_miesiac(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1))
    with pytest.raises(NieprawidloweDaneError, match="jednego pełnego miesiąca"):
        _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 2), do=date(2026, 12, 31))
    with pytest.raises(NieprawidloweDaneError, match="jednego pełnego miesiąca"):
        _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 1), do=date(2027, 1, 31))
    conn.close()


def test_wakacje_drugi_miesiac_tego_samego_roku_odmawia(tmp_path: Path):
    # Zwolnienie przysługuje za jeden miesiąc kalendarzowy w roku. Marzec 2027 zapisany: lipiec 2027 odmawia
    # i nie trafia do ulga_skladkowa (DRA liczy wtedy zaniżone składki). Lipiec 2028 to inny rok i przechodzi.
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1))
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2027, 3, 1), do=date(2027, 3, 31))
    with pytest.raises(NieprawidloweDaneError, match="2027-03"):
        _ulga(conn, okres, "wakacje_skladkowe", od=date(2027, 7, 1), do=date(2027, 7, 31))
    assert conn.execute("SELECT COUNT(*) FROM ulga_skladkowa WHERE rodzaj = 'wakacje_skladkowe'").fetchone()[0] == 1
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2028, 7, 1), do=date(2028, 7, 31))
    assert conn.execute("SELECT COUNT(*) FROM ulga_skladkowa WHERE rodzaj = 'wakacje_skladkowe'").fetchone()[0] == 2
    conn.close()


def test_wspolpracujacy_0511_odmowa(tmp_path: Path):
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 11 00", od=date(2026, 1, 1))

    with pytest.raises(
        PodatkiError, match="WSPÓŁPRACUJĄCEJ"
    ):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()


# --- wzór podstawy Małego ZUS Plus (art. 18c) --------------------------------


def test_mzp_wzor_skala_z_dwoma_zaokragleniami():
    """Ręcznie: przeciętny miesięczny dochód = 60 000 × 30 / 365 =
    4 931,5068… → 4 931,51 (ust. 4), podstawa × 0,5 = 2 465,755 →
    2 465,76 (ust. 3); widełki 2026: 1 441,80 – 5 652,00
    (60% × 9 420 zł prognozy)."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("60000"),
        przychod_roczny=Decimal("100000"),
        dni=365,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("2465.76")
    assert wynik.dolna == Decimal("1441.80")
    assert wynik.gorna == Decimal("5652.00")


def test_mzp_wzor_ryczalt_przychod_polowa_dwa_razy():
    """Ryczałt: dochód wg ust. 12 = przychód × 0,5 (50 000), potem wzór
    ust. 4 i 3: 50 000 × 30/365 = 4 109,589… → 4 109,59; × 0,5 →
    2 054,795 → 2 054,80."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="ryczalt",
        dochod_roczny=None,
        przychod_roczny=Decimal("100000"),
        dni=365,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("2054.80")


def test_mzp_limit_od_przychodu_przekroczony():
    with pytest.raises(
        PodatkiError, match="120 000"
    ):
        skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2025,
            forma_opodatkowania="skala",
            dochod_roczny=Decimal("60000"),
            przychod_roczny=Decimal("120000.01"),
            dni=365,
            skladki_w_kup=Decimal("0"),
            na_dzien=date(2026, 1, 1),
        )


def test_mzp_limit_proporcjonalny_do_dni_rok_przestepny():
    """2024 (366 dni), 100 dni działalności: limit = 120 000 × 100/366 =
    32 786,885… → 32 786,89 (ust. 7)."""
    # na_dzien 2026: rejestr nie ma reguł widełek na 2025-01-01; rok 2024
    # służy tylko mianownikowi 366 dni.
    z_granica = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2024,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("20000"),
        przychod_roczny=Decimal("32786.89"),
        dni=100,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert z_granica.wyliczona == Decimal("3000.00")  # 20 000 × 30/100 × 0,5

    with pytest.raises(
        PodatkiError, match="limit"
    ):
        skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2024,
            forma_opodatkowania="skala",
            dochod_roczny=Decimal("20000"),
            przychod_roczny=Decimal("32786.90"),
            dni=100,
            skladki_w_kup=Decimal("0"),
            na_dzien=date(2026, 1, 1),
        )


def test_mzp_wynik_ponizej_dolnej_granicy_przyjmuje_30_procent():
    """Ręcznie: 20 000 × 30 / 365 = 1 643,835… → 1 643,84 (ust. 4); × 0,5 =
    821,92 (ust. 3). Poniżej 30% minimalnego (1 441,80 zł na 2026 r.) przyjmuje
    się dolną granicę (ust. 2), a nie odmowę."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("20000"),
        przychod_roczny=Decimal("50000"),
        dni=365,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("821.92")
    assert wynik.podstawa == Decimal("1441.80")


def test_mzp_wynik_ponad_gorna_granica_przyjmuje_60_procent():
    """Ręcznie: 200 000 × 30 / 365 = 16 438,356… → 16 438,36; × 0,5 = 8 219,18.
    Powyżej 60% prognozy 2026 (9 420 zł × 60% = 5 652,00 zł) przyjmuje się górną
    granicę (ust. 2)."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("200000"),
        przychod_roczny=Decimal("119000"),
        dni=365,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("8219.18")
    assert wynik.podstawa == Decimal("5652.00")


def test_mzp_widelki_2027_pelna_sciezka_przyjmuje_wzor():
    """Przychód i dochód 120 000 zł, 365 dni 2026: 120 000 × 30 / 365 =
    9 863,013… → 9 863,01 (ust. 4); × 0,5 = 4 931,505 → 4 931,51 (ust. 3).
    Widełki 2027: 30% z 4 950 zł = 1 485,00 i 60% z 10 033 zł = 6 019,80."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2026,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("120000"),
        przychod_roczny=Decimal("120000"),
        dni=365,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2027, 1, 1),
    )
    assert wynik.wyliczona == Decimal("4931.51")
    assert wynik.podstawa == Decimal("4931.51")
    assert wynik.dolna == Decimal("1485.00")
    assert wynik.gorna == Decimal("6019.80")


def test_mzp_wzor_ponizej_30_procent_dla_malego_przychodu_przyjmuje_granice():
    """Przeciętny dochód 1 600 zł (30 dni): × 0,5 = 800,00 zł, poniżej 1 441,80 zł."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("1600"),
        przychod_roczny=Decimal("2000"),
        dni=30,
        skladki_w_kup=Decimal("0"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("800.00")
    assert wynik.podstawa == Decimal("1441.80")


def test_mzp_ust_4a_dodaje_skladki_w_kup_do_dochodu():
    """Ręcznie: dochód 60 000 zł + składki w KUP 10 000 zł = 70 000 zł; 70 000 × 30 / 365 =
    5 753,424… → 5 753,42 (ust. 4); × 0,5 = 2 876,71 (ust. 3). Bez składek (60 000 zł) wyszłoby 2 465,76 zł."""
    wynik = skladki_spoleczne.wylicz_podstawe_mzp(
        rok=2025,
        forma_opodatkowania="skala",
        dochod_roczny=Decimal("60000"),
        przychod_roczny=Decimal("100000"),
        dni=365,
        skladki_w_kup=Decimal("10000"),
        na_dzien=date(2026, 1, 1),
    )
    assert wynik.wyliczona == Decimal("2876.71")
    assert wynik.podstawa == Decimal("2876.71")
    assert wynik.skladki_w_kup == Decimal("10000")


def test_mzp_ust_4a_nie_dotyczy_ryczaltu_ani_karty():
    """Przy ryczałcie dochód to przychód × 0,5 (ust. 12), więc składki w KUP nie mogą go powiększać:
    podanie kwoty to odmowa, a zero przechodzi. Ręcznie przy zerze: przychód 100 000 × 0,5 = 50 000;
    50 000 × 30 / 365 = 4 109,589… → 4 109,59; × 0,5 = 2 054,795 → 2 054,80."""
    for forma in ("ryczalt", "karta"):
        with pytest.raises(PodatkiError, match="ust. 4a"):
            skladki_spoleczne.wylicz_podstawe_mzp(
                rok=2025,
                forma_opodatkowania=forma,
                dochod_roczny=None,
                przychod_roczny=Decimal("100000"),
                dni=365,
                skladki_w_kup=Decimal("1000"),
                na_dzien=date(2026, 1, 1),
            )
        wynik = skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2025,
            forma_opodatkowania=forma,
            dochod_roczny=None,
            przychod_roczny=Decimal("100000"),
            dni=365,
            skladki_w_kup=Decimal("0"),
            na_dzien=date(2026, 1, 1),
        )
        assert wynik.wyliczona == Decimal("2054.80")


def test_mzp_ust_4a_odmawia_ujemnych_skladek():
    with pytest.raises(PodatkiError, match="nie mogą być ujemne"):
        skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2025,
            forma_opodatkowania="skala",
            dochod_roczny=Decimal("60000"),
            przychod_roczny=Decimal("100000"),
            dni=365,
            skladki_w_kup=Decimal("-1"),
            na_dzien=date(2026, 1, 1),
        )


def test_mzp_brak_danych_odmowa():
    for kwargs in (
        dict(forma="skala", dochod=Decimal("60000"), przychod=None),  # brak przychodu
        dict(forma="skala", dochod=None, przychod=Decimal("100000")),  # brak dochodu
        dict(forma="skala", dochod=Decimal("60000"), przychod=Decimal("100000"), dni=0),
    ):
        with pytest.raises(
            PodatkiError
        ):
            skladki_spoleczne.wylicz_podstawe_mzp(
                rok=2025,
                forma_opodatkowania=kwargs["forma"],
                dochod_roczny=kwargs["dochod"],
                przychod_roczny=kwargs["przychod"],
                dni=kwargs.get("dni", 365),
                skladki_w_kup=Decimal("0"),
                na_dzien=date(2026, 1, 1),
            )


# --- CLI `podatki mzp-podstawa` ----------------------------------------------


def _plik_config(tmp_path: Path) -> Path:
    return _config(tmp_path)


def test_cli_mzp_podstawa_od_uzytkownika(tmp_path: Path, capsys):
    plik_config = _plik_config(tmp_path)

    kod = main(
        [
            "--config", str(plik_config),
            "podatki", "mzp-podstawa",
            "--rok", "2026",
            "--forma", "skala",
            "--dochod", "60000",
            "--przychod", "100000",
            "--dni", "365",
            "--skladki-w-kup", "0",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "2465.76" in wyjscie
    assert "1441.80" in wyjscie and "5652.00" in wyjscie
    assert "mzp-zapisz --ubezpieczony ID --rok 2026 --kwota 2465.76" in wyjscie


def test_cli_mzp_podstawa_kwota_z_kropka_jako_tysiace_odmawia(tmp_path: Path, capsys):
    """`200.000` może być 200 zł albo 200 000 zł: program nie zgaduje i odmawia przed wyliczeniem podstawy."""
    plik_config = _plik_config(tmp_path)

    kod = main(
        [
            "--config", str(plik_config),
            "podatki", "mzp-podstawa",
            "--rok", "2026",
            "--forma", "skala",
            "--dochod", "60000",
            "--przychod", "200.000",
            "--dni", "365",
            "--skladki-w-kup", "0",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "można czytać na dwa sposoby" in wyjscie
    assert "Podstawa Małego ZUS Plus" not in wyjscie
    assert "Traceback" not in wyjscie


def test_cli_mzp_podstawa_kwota_z_przecinkiem_i_spacja_jak_bez_nich(tmp_path: Path, capsys):
    """`60000,00` i `60 000 zł` to ta sama kwota co `60000`: wydruk ma być identyczny."""
    plik_config = _plik_config(tmp_path)

    def _wydruk(dochod: str) -> str:
        kod = main(
            [
                "--config", str(plik_config),
                "podatki", "mzp-podstawa",
                "--rok", "2026",
                "--forma", "skala",
                "--dochod", dochod,
                "--przychod", "100000",
                "--dni", "365",
                "--skladki-w-kup", "0",
            ]
        )
        wyjscie = capsys.readouterr().out
        assert kod == 0, wyjscie
        return wyjscie

    wzorcowy = _wydruk("60000")
    assert "2465.76" in wzorcowy
    assert _wydruk("60000,00") == wzorcowy
    assert _wydruk("60 000 zł") == wzorcowy


def test_cli_mzp_podstawa_skladki_w_kup_dodane_do_dochodu(tmp_path: Path, capsys):
    plik_config = _plik_config(tmp_path)

    kod = main(
        [
            "--config", str(plik_config),
            "podatki", "mzp-podstawa",
            "--rok", "2026",
            "--forma", "skala",
            "--dochod", "60000",
            "--przychod", "100000",
            "--dni", "365",
            "--skladki-w-kup", "10000",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "2876.71" in wyjscie
    assert "dodane do dochodu (art. 18c ust. 4a): 10000 zł." in wyjscie


def test_cli_mzp_podstawa_rok_niezamkniety_odmowa(tmp_path: Path, capsys):
    plik_config = _plik_config(tmp_path)

    kod = main(
        [
            "--config", str(plik_config),
            "podatki", "mzp-podstawa",
            "--rok", "2026",
            "--forma", "skala",
            "--skladki-w-kup", "0",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie jest zamknięty" in wyjscie
    assert "Traceback" not in wyjscie


def test_cli_mzp_podstawa_ryczalt_bez_przychodu_odmowa(tmp_path: Path, capsys):
    plik_config = _plik_config(tmp_path)

    kod = main(
        [
            "--config", str(plik_config),
            "podatki", "mzp-podstawa",
            "--rok", "2026",
            "--forma", "ryczalt",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie prowadzi księgi" in wyjscie
    assert "Traceback" not in wyjscie


# --- ręczna suma składek za pierwszy niepełny miesiąc -----------------------


def _profil_skala(conn: sqlite3.Connection) -> None:
    """Profil podatkowy (skala) od początku 2026 r.: zaliczka i karta potrzebują
    formy opodatkowania, a te testy badają składki."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )


def test_reczna_suma_odblokowuje_zaliczke_i_karte_za_pierwszy_miesiac(tmp_path: Path):
    """Mały ZUS Plus od 13. dnia miesiąca z podstawą 2 465,76 zł: bez ręcznej sumy zaliczka i karta
    odmawiają. Po wpisaniu sumy za lipiec program odlicza właśnie tę kwotę, a grudzień
    dalej liczy się z kartoteki. Karta składki zdrowotnej czyta ten sam odczyt za miesiąc
    (`odliczenie_miesiaca`). Całej karty roku składkowego 2026 tu nie liczymy: sięga
    stycznia 2027, a stawki FP na 2027 r. jeszcze nie ma w programie. Pełny ZUS od połowy
    miesiąca już nie wymaga sumy ręcznej (liczy się z proporcji), więc tu jest MZP."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 7, 13), podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus")
    _profil_skala(conn)

    with pytest.raises(PodatkiError, match="zaliczkę PIT"):
        deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07", od_dzialalnosci=date(2026, 7, 13))

    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1234.56"))

    lipiec = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07", od_dzialalnosci=date(2026, 7, 13))
    assert lipiec.skladki_spoleczne_miesiac == Decimal("1234.56")
    assert lipiec.skladki_reczne is True

    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-07")
    conn.close()
    assert odliczenie.reczna is True
    assert odliczenie.odliczenie_pit == Decimal("1234.56")


def test_reczna_suma_za_miesiac_zamkniecia_dzialalnosci(tmp_path: Path):
    """Działalność i okres kończą się 15.03.2026, więc marzec ma 15 dni z 31 i program odmawia (pierwszy niepełny
    miesiąc). Kwotę ręczną wpisuje się z datą końca działalności: bez niej kartoteka ma dziurę po 15.03 i odmawia
    o braku pokrycia. Odliczenie z tą samą datą zwraca wpisaną kwotę."""
    conn, uid = _baza(tmp_path)
    koniec = date(2026, 3, 15)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=koniec, podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus", od=date(2026, 1, 1), do=koniec)

    skladki_spoleczne.zapisz_skladke_reczna(
        conn, miesiac="2026-03", kwota=Decimal("1234.56"), data_zakonczenia=koniec
    )

    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-03", data_zakonczenia=koniec)
    wierszy = conn.execute("SELECT COUNT(*) FROM skladka_reczna_miesiaca").fetchone()[0]
    conn.close()
    assert wierszy == 1
    assert odliczenie.reczna is True
    assert odliczenie.odliczenie_pit == Decimal("1234.56")


def test_usluga_reczna_suma_za_miesiac_zamkniecia_zapisuje_wiersz(tmp_path: Path):
    """Usługa (CLI, okno, strona) podaje datę końca z configu. Bez niej zapis za marzec 2026 odmawia
    o braku pokrycia, bo kartoteka kończy się 15.03, a program nie zna końca działalności. Test woła usługę
    z configu i sprawdza jeden wiersz w `skladka_reczna_miesiaca`."""
    conn, uid = _baza(tmp_path)
    oznacz_podmiot(conn)
    koniec = date(2026, 3, 15)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=koniec, podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus", od=date(2026, 1, 1), do=koniec)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 1, 1), data_zakonczenia=koniec)

    uslugi_podatki.zapisz_skladke_reczna(
        cfg,
        conn,
        kontekst=kontekst_testowy("ręczna suma za miesiąc zamknięcia"),
        miesiac="2026-03",
        kwota_tekst="1234,56",
    )
    wierszy = conn.execute(
        "SELECT COUNT(*) FROM skladka_reczna_miesiaca WHERE miesiac = ?", ("2026-03",)
    ).fetchone()[0]
    conn.close()
    assert wierszy == 1


def test_reczna_suma_tylko_za_miesiac_odmowy(tmp_path: Path):
    """Ręczną sumę przyjmuje tylko miesiąc, za który program odmawia. Za miesiąc,
    który program liczy z kartoteki, wpis byłby drugim rozsądkiem obok wyliczenia,
    więc nie zostaje zapisany."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="5652.00")

    with pytest.raises(NieprawidloweDaneError, match="program liczy sam"):
        skladki_spoleczne.zapisz_skladke_reczna(
            conn, miesiac="2026-08", kwota=Decimal("1234.56")
        )
    wierszy = conn.execute("SELECT COUNT(*) FROM skladka_reczna_miesiaca").fetchone()[0]
    conn.close()
    assert wierszy == 0


def test_reczna_suma_walidacja_miesiaca_i_kwoty(tmp_path: Path):
    """C295#1: walidacja miesiąca i kwoty ma być sprawdzana na miesiącu, który program odmawia
    (Mły ZUS Plus od 13.07.2026). Na miesiącu liczonym z kartoteki odmowa "program liczy sam"
    zasłoniąaby brak walidacji, bo test przechodziłby bez niej. Każdy przypadek ma sprawdzoną treść
    błędu: format RRRR-MM dla złego miesiąca, a dla kwoty dodatnią i z groszami."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 7, 13), podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus")

    for miesiac, kwota, komunikat in (
        ("2026-7", Decimal("1234.56"), "RRRR-MM"),
        ("2026-13", Decimal("1234.56"), "RRRR-MM"),
        ("2026-07", Decimal("0"), "dodatnia i podana z groszami"),
        ("2026-07", Decimal("-10.00"), "dodatnia i podana z groszami"),
        ("2026-07", Decimal("1234.567"), "dodatnia i podana z groszami"),
    ):
        with pytest.raises(NieprawidloweDaneError, match=komunikat):
            skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac=miesiac, kwota=kwota)

    wierszy = conn.execute("SELECT COUNT(*) FROM skladka_reczna_miesiaca").fetchone()[0]
    conn.close()
    assert wierszy == 0


def test_wylicz_narastajaco_liczy_kazdy_miesiac_najwyzej_raz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pełny ZUS z podstawą 5 652,00 zł przez 2026, wpłaty składek za 01–11 w pełnej kwocie (1 926,76 zł: E 1 103,27,
    R 452,16, W 94,39, chorobowa 138,47, FP+FS 138,47). Każdy miesiąc liczy się raz na przebieg, więc
    `_okresy_w_miesiacu` idzie najwyżej 12 razy dla 12 miesięcy. Dotychczas każdy miesiąc przeliczał wszystkie
    wcześniejsze, czyli setki wywołań. Kwoty z jednego przebiegu muszą być takie same jak z osobnych wywołań."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    for numer in range(1, 12):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, numer + 1, 10),
            okres=f"2026-{numer:02d}",
            kwota=Decimal("1926.76"),
        )
    _profil_skala(conn)

    wywolania: list[date] = []
    oryginal = skladki_spoleczne._okresy_w_miesiacu

    def licznik(conn_, ubezpieczony_id, poczatek, koniec):
        wywolania.append(poczatek)
        return oryginal(conn_, ubezpieczony_id, poczatek, koniec)

    monkeypatch.setattr(skladki_spoleczne, "_okresy_w_miesiacu", licznik)
    deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12", od_dzialalnosci=date(2026, 1, 1))
    assert len(wywolania) <= 12

    monkeypatch.setattr(skladki_spoleczne, "_okresy_w_miesiacu", oryginal)
    wspolna: dict = {}
    for numer in range(1, 13):
        miesiac = f"2026-{numer:02d}"
        assert skladki_spoleczne.odliczenie_miesiaca(conn, miesiac, pamiec=wspolna) == (
            skladki_spoleczne.odliczenie_miesiaca(conn, miesiac)
        )
    conn.close()


def test_pelny_zus_pierwszy_miesiac_z_wyzsza_podstawa_przyjmuje_kwote_reczna(tmp_path: Path):
    """C064#12: pełny ZUS od 13.07.2026 z podstawą 6 000,00 zł, wyższą niż najniższa 5 652,00 zł.
    Program nie ma reguły proporcji dla takiej podstawy za część miesiąca, więc odmawia jako
    `OdmowaMiesiacaRecznego`, którą zastępuje kwota ręczna (zaliczka PIT i karta składki zdrowotnej).
    Dni: 19 z 31 (13-31.07). Przed poprawką odmowa była zwykłym `PodatkiError`, którego kwota ręczna nie odblokowywała."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="6000.00")

    with pytest.raises(skladki_spoleczne.OdmowaMiesiacaRecznego):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07")

    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1234.56"))
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-07")
    conn.close()
    assert odliczenie.reczna is True
    assert odliczenie.odliczenie_pit == Decimal("1234.56")


def test_reczna_suma_poprawka_nadpisuje_wpis(tmp_path: Path):
    """Drugi zapis za ten sam miesiąc nadpisuje kwotę, nie dokłada wiersza. Kwota
    trafia do bazy napisem z dwoma miejscami (konwencja kwot programu, nie REAL)."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2026, 7, 13), podstawa="2465.76")
    _ulga(conn, okres, "maly_zus_plus")

    pierwszy, bez_poprzedniej, _ = skladki_spoleczne.zapisz_skladke_reczna(
        conn, miesiac="2026-07", kwota=Decimal("1234.56")
    )
    drugi, poprzednia, _ = skladki_spoleczne.zapisz_skladke_reczna(
        conn, miesiac="2026-07", kwota=Decimal("1300.00")
    )
    wiersze = conn.execute("SELECT kwota, typeof(kwota) FROM skladka_reczna_miesiaca").fetchall()
    conn.close()
    assert bez_poprzedniej is None
    assert poprzednia == Decimal("1234.56")
    assert drugi == pierwszy
    assert [tuple(w) for w in wiersze] == [("1300.00", "text")]


def test_licznik_preferencji_od_rozpoczecia_dzialalnosci(tmp_path: Path):
    """05 10 od 1.01.2026 do 30.06.2026, potem 05 70 od 1.07.2026 z ulgą liczoną od rozpoczęcia działalności
    (art. 18a ust. 1 u.s.u.s.). Licznik idzie od 1.01.2026: lipiec 2026 to miesiąc 7, grudzień 2027 to 24, a styczeń 2028
    to 25, czyli poza limitem 24 miesięcy. Podstawa 1 485,00 zł = 30% minimalnego 2027."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 6, 30))
    oid = _okres(conn, uid, "05 70 00", od=date(2026, 7, 1), podstawa="1485.00")
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    assert skladki_spoleczne._numer_preferencji(conn, oid, date(2026, 7, 1)) == 7
    assert skladki_spoleczne._numer_preferencji(conn, oid, date(2027, 12, 1)) == 24
    assert skladki_spoleczne._numer_preferencji(conn, oid, date(2028, 1, 1)) == 25
    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-12")
    conn.close()
    assert grudzien.podstawa == Decimal("1485.00")


def test_licznik_preferencji_po_uldze_na_start_zaczyna_sie_od_pierwszego_05_70(tmp_path: Path):
    """05 40 z ulgą na start od 1.01.2026 do 30.06.2026, potem 05 10 od 1.07.2026 do 31.12.2026, potem 05 70 z ulgą
    od 1.01.2027. Po uldze na start licznik składek preferencyjnych idzie od pierwszego 05 70 (art. 18aa ust. 1 i 3 u.s.u.s.):
    styczeń 2027 to miesiąc 1, grudzień 2028 to 24."""
    conn, uid = _baza(tmp_path)
    start = _okres(conn, uid, "05 40 00", od=date(2026, 1, 1), do=date(2026, 6, 30))
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=start,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 1), do=date(2026, 12, 31))
    oid = _okres(conn, uid, "05 70 00", od=date(2027, 1, 1), podstawa="1485.00")
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    assert skladki_spoleczne._numer_preferencji(conn, oid, date(2027, 1, 1)) == 1
    assert skladki_spoleczne._numer_preferencji(conn, oid, date(2028, 12, 1)) == 24
    conn.close()


def test_preferencja_24_miesiace_od_ulgi_dwudziesty_piaty_odmowa(tmp_path: Path):
    """Licznik z kartoteki (art. 18a ust. 1 u.s.u.s.): ulga od 1.01.2025 obejmuje miesiące 1 do 24, czyli
    do grudnia 2026 włącznie. Miesiąc 25 to styczeń 2027 i odmowa przed liczeniem kwot. Podstawa
    1 441,80 zł = 30% minimalnego wynagrodzenia 2026 (4 806 zł x 30%), więc grudzień 2026 przechodzi."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2025, 1, 1), do=None)

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    assert wynik.podstawa == Decimal("1441.80")
    with pytest.raises(PodatkiError, match="24 miesiące") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert blad.value.kod == "podatki.preferencja_24_miesiace"


def test_preferencja_od_15_dnia_liczy_24_od_nastepnego_miesiaca(tmp_path: Path):
    """C065#6: ulga od 15.03.2025 (start w trakcie miesiąca). Marzec 2025 nie jest pełnym miesiącem z limitu,
    więc miesiąc nr 1 to kwiecień 2025, a miesiąc nr 24 to marzec 2027. Marzec 2027 przechodzi: podstawa
    1 485,00 zł = 30% minimalnego 2027 (4 950 zł x 30%), E 1 485,00 x 19,52% = 289,87 zł, R 1 485,00 x 8% = 118,80 zł.
    Kwiecień 2027 to miesiąc nr 25 i odmowa przed kwotami. Start 1.03.2025 daje odwrotnie: luty 2027 to miesiąc 24,
    marzec 2027 to miesiąc 25."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 3, 15), podstawa="1485.00")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2025, 3, 15), do=None)

    marzec = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-03")
    with pytest.raises(PodatkiError, match="miesiąc nr 25") as kwiecien:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-04")
    conn.close()
    assert (marzec.podstawa, marzec.emerytalne, marzec.rentowe) == (
        Decimal("1485.00"), Decimal("289.87"), Decimal("118.80"),
    )
    assert kwiecien.value.kod == "podatki.preferencja_24_miesiace"

    (tmp_path / "pierwszy").mkdir()
    conn, uid = _baza(tmp_path / "pierwszy")
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 3, 1), podstawa="1485.00")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2025, 3, 1), do=None)
    luty = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-02")
    with pytest.raises(PodatkiError, match="miesiąc nr 25"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-03")
    conn.close()
    assert luty.podstawa == Decimal("1485.00")


def test_podzial_okresu_preferencyjnego_ciagnie_ulge_i_24_miesiace(tmp_path: Path):
    """F04-G1 (wysoka): 05 70 od 1.01.2025, ulga od 1.01.2025 (miesiąc 1), 24 miesiące kończą się 31.12.2026.
    Marzec 2026 opłacony: poprawa na 1 500,00 zł odmawia (zamknij na 31.03.2026). Po zamknięciu nowy okres od 1.04.2026
    z podstawą 1 500,00 zł. Ulga zapisana z datą nowego okresu to restart i odmawia; z datą pierwotną przechodzi.
    Kwiecień 2026 to miesiąc 16 licznika: emerytalna 1 500,00 x 19,52 % = 292,80 zł. Grudzień 2026 to miesiąc 24,
    styczeń 2027 to miesiąc 25 i odmowa przed kwotami."""
    conn, uid = _baza(tmp_path)
    stary = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, stary, "preferencyjne_skladki", od=date(2025, 1, 1), do=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 4, 10),
        okres="2026-03",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-03") as blad:
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=stary, podstawa_deklarowana="1500.00")
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"

    podatki_ubezpieczenie.zamknij_okres(conn, okres_id=stary, obowiazuje_do=date(2026, 3, 31))
    nowy = _okres(conn, uid, "05 70 00", od=date(2026, 4, 1), podstawa="1500.00")

    with pytest.raises(NieprawidloweDaneError) as restart:
        _ulga(conn, nowy, "preferencyjne_skladki", od=date(2026, 4, 1), do=None)
    assert restart.value.kod == "podatki.ulga_ciaglosc_preferencji"
    _ulga(conn, nowy, "preferencyjne_skladki", od=date(2025, 1, 1), do=None)

    kwiecien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-04")
    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    with pytest.raises(PodatkiError) as dwudziesty_piaty:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert kwiecien.podstawa == Decimal("1500.00")
    assert kwiecien.emerytalne == Decimal("292.80")
    assert grudzien.podstawa == Decimal("1500.00")
    assert dwudziesty_piaty.value.kod == "podatki.preferencja_24_miesiace"


def test_preferencyjna_minimum_2027_to_1485(tmp_path: Path):
    """Preferencyjna podstawa w 2027 r.: 30% minimalnego wynagrodzenia 4 950 zł (art. 18a ust. 1)
    daje 1 485,00 zł. Podstawa 1 485,00 zł przechodzi, 1 484,99 zł to odmowa."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2027, 1, 1), podstawa="1485.00")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2027, 1, 1), do=date(2027, 12, 31))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    assert wynik.podstawa == Decimal("1485.00")
    conn.close()

    (tmp_path / "ponizej").mkdir()
    conn, uid = _baza(tmp_path / "ponizej")
    okres = _okres(conn, uid, "05 70 00", od=date(2027, 1, 1), podstawa="1484.99")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2027, 1, 1), do=date(2027, 12, 31))
    with pytest.raises(PodatkiError, match="1485.00") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


# --- zawieszenie i okres ubezpieczenia (C064#1, C065#1, C064#2, C065#2, C067#1, C069#2) ---


def _zawieszenie(conn: sqlite3.Connection, od: date, do: date | None) -> None:
    """Zawieszenie działalności z CEIDG (tabela `okres_zawieszenia`, migracja 0185)."""
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, 'ceidg')",
        (od.isoformat(), do.isoformat() if do else None, "test"),
    )


def test_zawieszenie_od_2_marca_tnie_podstawe_pelnego_zus_do_jednego_dnia(tmp_path: Path):
    """C064#1: pełny ZUS, podstawa 5 652,00 zł, zawieszenie od 2.03.2026. Marzec liczy się za 1 dzień z 31:
    5652 x 1/31 = 182,32 zł (art. 18 ust. 9 i art. 36a ust. 2 u.s.u.s.), emerytalna 182,32 x 19,52 % = 35,59 zł
    (182,32 x 0,1952 = 35,588864, zaokrąglone do grosza: 35,59)."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    _zawieszenie(conn, date(2026, 3, 2), None)

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()
    assert wynik.podstawa == Decimal("182.32")
    assert wynik.emerytalne == Decimal("35.59")


def test_wznowienie_w_polowie_marca_liczy_szesnascie_dni(tmp_path: Path):
    """C064#1 (wznowienie w połowie marca): zawieszenie 1.02-15.03.2026, podstawa 5 652,00 zł: w marcu za 16 dni
    z 31, czyli 2 917,16 zł (5 652,00 x 16 / 31). Zawieszenie zaczyna się 1.02, bo CEIDG przyjmuje tylko okres
    co najmniej 30 dni (art. 23 ust. 1 Prawo przedsiębiorców, CHECK z migracji 0185); 1.03-15.03 to 15 dni."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    _zawieszenie(conn, date(2026, 2, 1), date(2026, 3, 15))

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()
    assert wynik.podstawa == Decimal("2917.16")


def test_zawieszenie_od_10_wrzesnia_tnie_podstawe_na_dziewiec_dni(tmp_path: Path):
    """C065#1: zawieszenie od 10.09.2026, podstawa 5 652,00 zł: za 9 z 30 dni to 1 695,60 zł,
    emerytalna 330,98 zł, rentowa 135,65 zł (art. 18 ust. 9 u.s.u.s.)."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    _zawieszenie(conn, date(2026, 9, 10), None)

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert wynik.podstawa == Decimal("1695.60")
    assert wynik.emerytalne == Decimal("330.98")
    assert wynik.rentowe == Decimal("135.65")


def test_mzp_zawieszenie_w_czesci_miesiaca_odmawia(tmp_path: Path):
    """C064#1 przy Małym ZUS Plus: podstawy nie da się ściąć proporcją bez reguły, więc odmowa
    (ta sama, którą można zastąpić kwotą ręczną za miesiąc)."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1))
    _ulga(conn, okres, "maly_zus_plus", od=date(2025, 1, 1), do=None)
    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76"))
    _zawieszenie(conn, date(2026, 3, 2), None)

    with pytest.raises(skladki_spoleczne.OdmowaMiesiacaRecznego):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()


def test_mzp_podstawa_jest_na_rok_i_bez_wpisu_na_rok_odmawia(tmp_path: Path):
    """C064#2 / C065#2: podstawa Małego ZUS Plus jest na rok. Styczeń 2027 bez wpisu na 2027 odmawia z nazwą
    polecenia; po wpisaniu 4 000,00 zł na 2027 emerytalna 780,80 zł (19,52 %). Podstawa 2026 nie przechodzi."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1))
    _ulga(conn, okres, "maly_zus_plus", od=date(2025, 1, 1), do=None)
    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76"))

    wynik_2026 = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    assert wynik_2026.podstawa == Decimal("2465.76")
    with pytest.raises(PodatkiError, match="mzp-zapisz") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    assert blad.value.kod == "podatki.podstawa_mzp_brak"

    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2027, kwota=Decimal("4000.00"))
    wynik_2027 = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert wynik_2027.emerytalne == Decimal("780.80")


def test_okres_zamkniety_i_nowy_z_nowa_podstawa_liczy_z_nowej(tmp_path: Path):
    """C067#1: otwarty okres blokuje następny; po zamknięciu 31.12.2025 nowy okres od 1.01.2026 z podstawą
    6 019,80 zł daje za 01.2026 emerytalną 1 175,06 zł i rentową 481,58 zł. Nie zostaje stara podstawa.
    Test stoi na 2026, bo dla 2027 program nie ma stawki Funduszu Pracy (art. 25 ustawy budżetowej) i odmawia;
    stawki 2025 i 2026 są w rejestrze. Dolna granica pełnego ZUS: 5 203,80 zł w 2025, 5 652,00 zł w 2026."""
    conn, uid = _baza(tmp_path)
    stary = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    with pytest.raises(PodatkiError, match="nachodzi"):
        _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="6019.80")

    przed, po = podatki_ubezpieczenie.zamknij_okres(conn, okres_id=stary, obowiazuje_do=date(2025, 12, 31))
    assert przed.obowiazuje_do is None and po.obowiazuje_do == date(2025, 12, 31)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="6019.80")

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-01")
    conn.close()
    assert wynik.emerytalne == Decimal("1175.06")
    assert wynik.rentowe == Decimal("481.58")


def test_poprawa_podstawy_odmawia_gdy_okres_ma_oplacony_miesiac(tmp_path: Path):
    """F04-1 (podstawa wstecz): okres od 1.01.2026 z podstawą 5 652,00 zł, za styczeń wpłacona składka.
    Poprawa na 6 019,80 zł zmieniłaby styczeń po cichu (emerytalna 1 103,27 zł na 1 175,06 zł), więc program
    odmawia bez potwierdzenia korekty DRA za styczeń. Podstawa w bazie zostaje 5652.00.
    Ręcznie: 5 652,00 x 19,52 % = 1 103,27 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-01") as blad:
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=okres, podstawa_deklarowana="6019.80")
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    podstawa = conn.execute(
        "SELECT podstawa_deklarowana FROM okres_ubezpieczenia WHERE id = ?", (okres,)
    ).fetchone()[0]
    conn.close()
    assert podstawa == "5652.00"


def test_poprawa_podstawy_odmawia_gdy_miesiac_oplacony_skladkami_platnika(tmp_path: Path):
    """F04-1 niska: miesiąc opłacony rodzajem `skladki_zus_platnika` (DRA płatnika, właściciel JDG z pracownikiem)
    jest rozliczony. Okres od 1.01.2026 z podstawą 5 652,00 zł, za styczeń tylko przelew składek płatnika:
    poprawa odmawia bez potwierdzenia korekty DRA za styczeń. Podstawa w bazie zostaje 5652.00."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-01") as blad:
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=okres, podstawa_deklarowana="6019.80")
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    podstawa = conn.execute(
        "SELECT podstawa_deklarowana FROM okres_ubezpieczenia WHERE id = ?", (okres,)
    ).fetchone()[0]
    conn.close()
    assert podstawa == "5652.00"


def test_zmiana_podstawy_mzp_za_rok_z_rozliczonym_miesiacem_odmawia(tmp_path: Path):
    """F04-1 (strażnik przy zapisie MZP): podstawa 2026 wpisana 2 465,76 zł, za luty 2026 opłacona składka.
    Zmiana kwoty na 4 000,00 zł przeliczyłaby luty po cichu, więc odmowa i kwota zostaje 2 465,76 zł.
    Luty leży w okresie MZP, więc zmiana idzie tylko z potwierdzeniem korekty DRA.
    Pierwszy wpis na rok przechodzi, a rok bez rozliczonych miesięcy (2027) można zmienić."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 90 00", od=date(2025, 1, 1))
    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 3, 10),
        okres="2026-02",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-02") as blad:
        podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("4000.00"))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    zostaje = podatki_ubezpieczenie.podstawa_mzp_roku(conn, ubezpieczony_id=uid, rok=2026)

    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2027, kwota=Decimal("3000.00"))
    _, poprzednia = podatki_ubezpieczenie.zapisz_podstawe_mzp(
        conn, ubezpieczony_id=uid, rok=2027, kwota=Decimal("3500.00")
    )
    conn.close()
    assert zostaje == Decimal("2465.76")
    assert poprzednia == Decimal("3000.00")


def test_zamkniecie_przed_rozliczonym_miesiacem_wymaga_potwierdzenia_korekty(tmp_path: Path):
    """F04-1: okres od 1.01.2025 z wpłatą za grudzień 2026. Zamknięcie na 31.12.2025 zostawia grudzień 2026
    poza okresem, więc zmiana przechodzi tylko z potwierdzeniem korekty DRA za ten miesiąc. Bez potwierdzenia okres
    zostaje otwarty, z potwierdzeniem zamyka się, a wpłata za grudzień nie znika."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="2026-12") as blad:
        podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2025, 12, 31))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert podatki_ubezpieczenie.okres_o_id(conn, okres).obowiazuje_do is None

    _, po = podatki_ubezpieczenie.zamknij_okres(
        conn, okres_id=okres, obowiazuje_do=date(2025, 12, 31), potwierdzam_korekte_dra=True
    )
    conn.close()
    assert po.obowiazuje_do == date(2025, 12, 31)


def test_poprawa_podstawy_po_zamknieciu_zmienia_tylko_miesiace_od_nowego_okresu(tmp_path: Path):
    """F04-1: zamknięcie okresu na 31.01.2026 i nowy okres od 1.02.2026 z podstawą 6 019,80 zł.
    Styczeń zostaje przy 5 652,00 zł: 5 652,00 x 19,52 % = 1 103,27 zł. Luty z 6 019,80 zł:
    6 019,80 x 19,52 % = 1 175,06 zł (1 175,064960 zaokrąglone)."""
    conn, uid = _baza(tmp_path)
    stary = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )
    podatki_ubezpieczenie.zamknij_okres(conn, okres_id=stary, obowiazuje_do=date(2026, 1, 31))
    _okres(conn, uid, "05 10 00", od=date(2026, 2, 1), podstawa="6019.80")

    stycznia = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-01")
    lutego = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-02")
    conn.close()
    assert stycznia.podstawa == Decimal("5652.00")
    assert stycznia.emerytalne == Decimal("1103.27")
    assert lutego.podstawa == Decimal("6019.80")
    assert lutego.emerytalne == Decimal("1175.06")


def test_poprawa_podstawy_odmawia_gdy_dra_za_miesiac_zlozona(tmp_path: Path):
    """F04-1: DRA za marzec 2026 złożona (rejestr złożeń, nieodrzucona) zamyka marzec dla poprawy wstecz.
    Okres od 1.01.2026 z podstawą 5 652,00 zł: ostatni rozliczony miesiąc to 03.2026, więc zamknięcie na 31.03.2026."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-03", zlozono="2026-04-20 10:00"
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-03"):
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=okres, podstawa_deklarowana="6019.80")
    conn.close()


def test_poprawa_podstawy_odmawia_w_zamknietym_okresie_z_rozliczonym_miesiacem(tmp_path: Path):
    """F04-1: okres zamknięty na 31.12.2026 z wpłatą za lipiec obejmuje rozliczony miesiąc, więc poprawa odmawia
    odmawia bez potwierdzenia korekty DRA za lipiec: zamkniętego okresu nie zmienia się wstecz bez potwierdzenia."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="rozliczone miesiące 2026-07"):
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=okres, podstawa_deklarowana="6019.80")
    conn.close()


def test_poprawa_podstawy_dziala_gdy_okres_nie_ma_rozliczonego_miesiaca(tmp_path: Path):
    """Okres bez wpłaty i bez złożonej DRA: poprawa literówki w podstawie przechodzi, a dziennik nie jest potrzebny do
    odczytu. Ustawa: podstawa obowiązuje od 1 stycznia roku, ale przed pierwszą wpłatą nic nie zmienia się wstecz."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")

    przed, po = podatki_ubezpieczenie.popraw_podstawe_okresu(
        conn, okres_id=okres, podstawa_deklarowana="6019.80"
    )
    conn.close()
    assert przed.podstawa_deklarowana == "5652.00"
    assert po.podstawa_deklarowana == "6019.80"


def test_miesiace_w_calosci_zawieszone_nie_wchodza_do_podlegania(tmp_path: Path):
    """C069#2: okres otwarty od 2020, zawieszenie 1.07-31.12.2026: w roku 2026 podlega 6 miesięcy,
    więc minimalna roczna podstawa liczy się z 6, a nie z 12 (art. 81 ust. 2b ustawy o świadczeniach)."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2020, 1, 1))
    _zawieszenie(conn, date(2026, 7, 1), date(2026, 12, 31))

    liczba = skladki_spoleczne.miesiace_podlegania_w_roku(conn, 2026)
    conn.close()
    assert liczba == 6


def test_zamkniecie_w_srodku_rozliczonego_miesiaca_wymaga_potwierdzenia_korekty(tmp_path: Path):
    """F04-1 (zamknięcie w środku miesiąca): okres od 1.01.2025 z wpłatą za grudzień 2026. Zamknięcie na 15.12.2026
    zostawia grudzień częściowo w okresie, więc miesiąc należy do okresu i zmiana przechodzi dopiero z potwierdzeniem
    korekty DRA za 2026-12. Bez potwierdzenia okres zostaje otwarty. Z potwierdzeniem grudzień bez następnego okresu
    odmawia: program nie zgaduje tytułu na resztę miesiąca."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("1000.00"),
    )
    assert podatki_ubezpieczenie.miesiace_do_korekty_zamkniecia(
        conn, okres_id=okres, obowiazuje_do=date(2026, 12, 15)
    ) == ("2026-12",)

    with pytest.raises(NieprawidloweDaneError, match="2026-12") as blad:
        podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 12, 15))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    otwarty = conn.execute("SELECT obowiazuje_do FROM okres_ubezpieczenia WHERE id = ?", (okres,)).fetchone()[0]
    assert otwarty is None

    _, po = podatki_ubezpieczenie.zamknij_okres(
        conn, okres_id=okres, obowiazuje_do=date(2026, 12, 15), potwierdzam_korekte_dra=True
    )
    assert po.obowiazuje_do == date(2026, 12, 15)
    with pytest.raises(PodatkiError, match="nie obejmują całego miesiąca"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()


def test_zamkniecie_przed_pierwszym_dniem_rozliczonego_miesiaca_wymaga_potwierdzenia_korekty(tmp_path: Path):
    """F04-1: wpłata za grudzień 2026 przy okresie od 1.01.2025. Zamknięcie na 30.11.2026 zostawia grudzień w całości
    poza okresem: zmiana przechodzi tylko z potwierdzeniem korekty DRA za grudzień, bez niego okres zostaje otwarty."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="2026-12") as blad:
        podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 11, 30))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert podatki_ubezpieczenie.okres_o_id(conn, okres).obowiazuje_do is None

    _, po = podatki_ubezpieczenie.zamknij_okres(
        conn, okres_id=okres, obowiazuje_do=date(2026, 11, 30), potwierdzam_korekte_dra=True
    )
    conn.close()
    assert po.obowiazuje_do == date(2026, 11, 30)


def test_poprawa_blednej_daty_konca_bez_wplat_zmienia_koniec(tmp_path: Path):
    """E068: okres zamknięty na 31.03.2026 zamiast 30.06.2026. Bez rozliczonych miesięcy poprawa działa: koniec
    zmienia się na 30.06.2026. Ponowne ustawienie tej samej daty odmawia, bo nie ma czego zmieniać."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 3, 31))

    przed, po = podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 6, 30))
    with pytest.raises(NieprawidloweDaneError, match="nie ma czego zmieniać"):
        podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 6, 30))
    conn.close()
    assert (przed.obowiazuje_do, po.obowiazuje_do) == (date(2026, 3, 31), date(2026, 6, 30))


def test_poprawa_konca_zamknietego_okresu_wymaga_potwierdzenia_dla_rozliczonego_miesiaca(tmp_path: Path):
    """E068: okres zamknięty na 31.03.2026, a wpłata za kwiecień 2026 już jest. Poprawa końca na 30.06.2026
    przelicza kwiecień, bo leży w poprawianym zakresie: bez potwierdzenia korekty DRA odmawia i okres zostaje
    na 31.03.2026, z potwierdzeniem koniec wynosi 30.06.2026."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 3, 31))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 5, 10),
        okres="2026-04",
        kwota=Decimal("1103.27"),
    )

    with pytest.raises(NieprawidloweDaneError, match="2026-04") as blad:
        podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 6, 30))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert podatki_ubezpieczenie.okres_o_id(conn, okres).obowiazuje_do == date(2026, 3, 31)

    _, po = podatki_ubezpieczenie.zamknij_okres(
        conn, okres_id=okres, obowiazuje_do=date(2026, 6, 30), potwierdzam_korekte_dra=True
    )
    conn.close()
    assert po.obowiazuje_do == date(2026, 6, 30)


def test_okres_osoby_innej_roli_nie_ma_rozliczonych_miesiecy_wlasciciela(tmp_path: Path):
    """F04-1 niska 4 (osoba i rola): wpłata zdrowotnej właściciela za kwiecień 2026 nie blokuje zamknięcia okresu
    osoby współpracującej na 31.03.2026. Wpłaty w programie nie mają osoby, więc należą do właściciela."""
    conn, _ = _baza(tmp_path)
    wspolpracujaca = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Anna", nazwisko="Testowa", pesel=PESEL_KOBIETA_56, rola="osoba_wspolpracujaca"
    )
    okres = _okres(conn, wspolpracujaca, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 5, 10),
        okres="2026-04",
        kwota=Decimal("300.00"),
    )
    assert podatki_ubezpieczenie.miesiace_do_korekty_zamkniecia(
        conn, okres_id=okres, obowiazuje_do=date(2026, 3, 31)
    ) == ()

    _, po = podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres, obowiazuje_do=date(2026, 3, 31))
    conn.close()
    assert po.obowiazuje_do == date(2026, 3, 31)


def test_zmiana_mzp_z_rozliczonym_miesiacem_wymaga_potwierdzenia_i_przelicza_z_nowej_kwoty(tmp_path: Path):
    """F04-1 (zmiana kwoty MZP z korektą DRA): okres MZP od 1.01.2025, podstawa 2026 wpisana 2 465,76 zł, za grudzień
    2026 opłacona składka. Zmiana na 2 000,00 zł bez potwierdzenia odmawia i zostawia kwotę oraz grudzień:
    2 465,76 x 19,52 % = 481,32 zł. Z potwierdzeniem przechodzi, a grudzień liczy się z nowej kwoty:
    2 000,00 x 19,52 % = 390,40 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 90 00", od=date(2025, 1, 1))
    _ulga(conn, okres, "maly_zus_plus", od=date(2025, 1, 1), do=None)
    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("1000.00"),
    )
    assert podatki_ubezpieczenie.miesiace_do_korekty_mzp(
        conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2000.00")
    ) == ("2026-12",)

    with pytest.raises(NieprawidloweDaneError, match="2026-12") as blad:
        podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2000.00"))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert podatki_ubezpieczenie.podstawa_mzp_roku(conn, ubezpieczony_id=uid, rok=2026) == Decimal("2465.76")
    assert skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12").emerytalne == Decimal("481.32")

    podatki_ubezpieczenie.zapisz_podstawe_mzp(
        conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2000.00"), potwierdzam_korekte_dra=True
    )
    po_zmianie = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert po_zmianie.emerytalne == Decimal("390.40")


def test_zmiana_mzp_nie_przelicza_rozliczonych_miesiecy_spoza_okresu_mzp(tmp_path: Path):
    """F04-1 (werdykt, MZP od lipca): właściciel do 30.06.2026 na 05 70 opłacił styczeń. Literówka w podstawie 2026
    (4 265,76 zł zamiast 2 465,76 zł) poprawia się bez potwierdzenia: rozliczony styczeń nie leży w okresie MZP,
    więc kwota go nie dotyczy."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 70 00", od=date(2026, 1, 1), do=date(2026, 6, 30), podstawa="1441.80")
    _okres(conn, uid, "05 90 00", od=date(2026, 7, 1))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )
    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("4265.76"))
    assert podatki_ubezpieczenie.miesiace_do_korekty_mzp(
        conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76")
    ) == ()

    podatki_ubezpieczenie.zapisz_podstawe_mzp(conn, ubezpieczony_id=uid, rok=2026, kwota=Decimal("2465.76"))
    zapisana = podatki_ubezpieczenie.podstawa_mzp_roku(conn, ubezpieczony_id=uid, rok=2026)
    conn.close()
    assert zapisana == Decimal("2465.76")


def test_poprawa_podstawy_z_potwierdzeniem_przelicza_oplacony_miesiac(tmp_path: Path):
    """F04-1 (poprawa podstawy z korektą DRA): okres od 1.01.2026 z podstawą 5 652,00 zł, za styczeń wpłacona składka.
    Bez potwierdzenia poprawa odmawia i styczeń zostaje 1 103,27 zł. Z potwierdzeniem przechodzi i styczeń liczy się
    z 6 019,80 zł: 6 019,80 x 19,52 % = 1 175,06 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )
    assert podatki_ubezpieczenie.miesiace_do_korekty_poprawy(conn, okres_id=okres) == ("2026-01",)

    with pytest.raises(NieprawidloweDaneError, match="2026-01") as blad:
        podatki_ubezpieczenie.popraw_podstawe_okresu(conn, okres_id=okres, podstawa_deklarowana="6019.80")
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-01").emerytalne == Decimal("1103.27")

    przed, po = podatki_ubezpieczenie.popraw_podstawe_okresu(
        conn, okres_id=okres, podstawa_deklarowana="6019.80", potwierdzam_korekte_dra=True
    )
    assert (przed.podstawa_deklarowana, po.podstawa_deklarowana) == ("5652.00", "6019.80")
    styczen = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-01")
    conn.close()
    assert styczen.emerytalne == Decimal("1175.06")


def test_dni_dzialalnosci_odejmuja_zawieszenie(tmp_path: Path):
    """C064#6: okres otwarty od 1.01.2025, zawieszenie 1.07-31.12.2025. Działalność prowadzona
    1.01-30.06: 31 + 28 + 31 + 30 + 31 + 30 = 181 dni. Mianownik art. 18c ust. 4 to 181, a nie 365
    dni kartoteki."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1))
    _zawieszenie(conn, date(2025, 7, 1), date(2025, 12, 31))

    dni = skladki_spoleczne.dni_dzialalnosci_w_roku(conn, 2025)
    conn.close()
    assert dni == 181


def test_zawieszenie_poza_okresem_nie_odejmuje_dni(tmp_path: Path):
    """Strażnik C064#6: okres zamknięty 1.01-30.06.2025, zawieszenie od 1.07.2025 leży poza okresem,
    więc nic nie odejmuje: 181 dni. Odejmowanie całego zawieszenia roku (184 dni) dałoby -3."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 6, 30))
    _zawieszenie(conn, date(2025, 7, 1), date(2025, 12, 31))

    dni = skladki_spoleczne.dni_dzialalnosci_w_roku(conn, 2025)
    conn.close()
    assert dni == 181


def test_zawieszenie_zjada_60_dni_warunku_mzp(tmp_path: Path):
    """C064#6: w 2025 okres 1.01 otwarty, zawieszenie 1.02-31.12.2025. Działalność trwa tylko
    1-31.01, czyli 31 dni z 365 kalendarzowych. Warunek art. 18c ust. 11 pkt 3 (60 dni) odmawia.
    Przed poprawką 365 dni przechodziło i odmowy nie było."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1))
    _zawieszenie(conn, date(2025, 2, 1), date(2025, 12, 31))

    with pytest.raises(PodatkiError, match="co najmniej 60 dni"):
        skladki_spoleczne._warunki_mzp_ust11(conn, uid, 2025, date(2026, 1, 1))
    conn.close()


def test_wakacje_przy_skladkach_preferencyjnych_z_budzetu(tmp_path: Path):
    """Wakacje 12.2026 przy składkach preferencyjnych (art. 18d w zw. z art. 18a): podstawa 30% z 4806 zł
    = 1441,80 zł, choć zadeklarowano 2000 zł. Emerytalna 1441,80 × 19,52% = 281,44 zł, rentowa × 8% = 115,34 zł.
    Całość z budżetu, ubezpieczony płaci 0,00 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2026, 1, 1), podstawa="2000.00")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2026, 1, 1), do=date(2027, 12, 31))
    _ulga(conn, okres, "wakacje_skladkowe", od=date(2026, 12, 1), do=date(2026, 12, 31))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert wynik.podstawa == Decimal("1441.80")
    assert (wynik.budzet_emerytalne, wynik.budzet_rentowe) == (Decimal("281.44"), Decimal("115.34"))
    assert (wynik.suma, wynik.fp_fs) == (Decimal("0.00"), Decimal("0.00"))


def test_wyliczenie_dwoch_miesiecy_wakacji_w_roku_odmawia(tmp_path: Path):
    """C064#9: wpisy wakacji za marzec i listopad 2026 sprzed kontroli zapisu (wstawione wprost do bazy)
    za pełny ZUS 05 10 00, podstawa 5 652 zł. Marzec i listopad odmawiają, zanim zwolnienie trafi na budżet.
    Luty 2026 bez wakacji liczy się normalnie: E 5 652,00 x 19,52% = 1 103,27 zł."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    for od, do in ((date(2026, 3, 1), date(2026, 3, 31)), (date(2026, 11, 1), date(2026, 11, 30))):
        conn.execute(
            "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
            "podstawa_prawna, byly_pracodawca) VALUES (?, 'wakacje_skladkowe', ?, ?, 'test', NULL)",
            (okres, od.isoformat(), do.isoformat()),
        )

    with pytest.raises(PodatkiError, match="2026-03, 2026-11") as marzec:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    with pytest.raises(PodatkiError, match="2026-03, 2026-11"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    luty = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-02")
    conn.close()
    assert marzec.value.kod == "podatki.ulga_wakacje_drugi_miesiac"
    assert (luty.podstawa, luty.emerytalne) == (Decimal("5652.00"), Decimal("1103.27"))


def test_dwie_ulgi_preferencyjne_na_jednym_okresie_licza_od_pierwszej(tmp_path: Path):
    """C064#8: jeden okres z dwiema ulgami preferencyjnymi, od 1.01.2025 i od 1.01.2026. Licznik idzie od
    1.01.2025 (art. 18a ust. 1 u.s.u.s.): grudzień 2026 to miesiąc nr 24 i przechodzi, styczeń 2027 to nr 25
    i odmawia. Podstawa 1 441,80 zł = 30% minimalnego 2026 (4 806 zł x 30%). Zerowanie licznika przez późniejszą
    ulgę przepuściłoby styczeń 2027 jako miesiąc nr 13."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2025, 1, 1), do=None)
    # Zapis odmawia dziś drugiej ulgi ponad limit 24 miesięcy, ale wpis sprzed tej kontroli może leżeć w bazie.
    conn.execute(
        "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
        "podstawa_prawna, byly_pracodawca) VALUES (?, 'preferencyjne_skladki', '2026-01-01', NULL, 'test', 0)",
        (okres,),
    )

    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    with pytest.raises(PodatkiError, match="miesiąc nr 25") as styczen:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
    conn.close()
    assert grudzien.podstawa == Decimal("1441.80")
    assert styczen.value.kod == "podatki.preferencja_24_miesiace"


def test_roczna_podstawa_ponad_limit_przycina_emerytalne_i_rentowe(tmp_path: Path):
    """C064#10: podstawa 30 000 zł przez cały 2026 rok (05 10). Kwota ograniczenia rocznej podstawy 2026 to
    282 600 zł (30 x 9 420 zł, rejestr reguł). Wrzesień: 9 x 30 000 = 270 000 zł, wszystko w limicie: E 5 856,00,
    R 2 400,00. Październik: zostało 282 600 - 270 000 = 12 600 zł, więc E 12 600 x 19,52% = 2 459,52 i
    R 12 600 x 8% = 1 008,00. Listopad i grudzień: limit wyczerpany, E i R zero. Wypadkowa idzie od pełnej
    podstawy w każdym miesiącu (art. 19 ust. 1 i 3 u.s.u.s. obejmują tylko emerytalne i rentowe), więc jest taka sama w listopadzie i we wrześniu."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="30000.00")

    wrzesien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    pazdziernik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-10")
    listopad = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert (wrzesien.emerytalne, wrzesien.rentowe) == (Decimal("5856.00"), Decimal("2400.00"))
    assert (pazdziernik.emerytalne, pazdziernik.rentowe) == (Decimal("2459.52"), Decimal("1008.00"))
    assert (listopad.emerytalne, listopad.rentowe) == (Decimal("0.00"), Decimal("0.00"))
    assert (grudzien.emerytalne, grudzien.rentowe) == (Decimal("0.00"), Decimal("0.00"))
    assert listopad.wypadkowe == wrzesien.wypadkowe > Decimal("0.00")


def test_roczna_podstawa_ponad_limit_zostawia_pelna_podstawe_i_przycina_podstawe_er(tmp_path: Path):
    """Limit rocznej podstawy (art. 19 ust. 1 i 3 u.s.u.s.) dotyczy tylko emerytalnych i rentowych. Ta sama
    konfiguracja co test wyżej: 30 000 zł przez 2026 rok, limit 282 600 zł. Podstawa E/R (`podstawa_er`) jest
    przycięta do tego, co zostaje w roku: wrzesień 30 000 zł (9 × 30 000 = 270 000 zł, w limicie), październik
    12 600 zł (282 600 − 270 000), listopad 0 zł. Podstawa wspólna (`podstawa`) zostaje 30 000 zł w każdym miesiącu,
    a wypadkowa liczy się od niej: 30 000 × 1,67 % = 501,00 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="30000.00")

    wrzesien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    pazdziernik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-10")
    listopad = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    conn.close()
    assert [w.podstawa for w in (wrzesien, pazdziernik, listopad)] == [Decimal("30000.00")] * 3
    assert [w.podstawa_er for w in (wrzesien, pazdziernik, listopad)] == [
        Decimal("30000.00"),
        Decimal("12600.00"),
        Decimal("0.00"),
    ]
    assert listopad.wypadkowe == Decimal("501.00")


def test_pewne_miesiace_wyczerpuja_limit_bez_odmowy_przez_nieznany_marzec(tmp_path: Path):
    """E067: marzec zaczyna się 15.03 z podstawą 30 000 zł ponad najniższą, więc to pierwszy niepełny miesiąc, którego
    program nie liczy. Jego podstawa jest nieznana, a górna granica to 30 000 zł. Pewne miesiące to styczeń, luty i
    kwiecień–listopad, po 30 000 zł: 10 × 30 000 = 300 000 zł > limit 282 600 zł. Grudzień ma więc zero do limitu bez
    względu na marzec: E i R zero, bez odmowy. Wypadkowa idzie od pełnej podstawy: 30 000 × 1,67 % = 501,00 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 2, 28), podstawa="30000.00")
    _okres(conn, uid, "05 10 00", od=date(2026, 3, 15), podstawa="30000.00")

    grudzien = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    conn.close()
    assert (grudzien.podstawa, grudzien.podstawa_er) == (Decimal("30000.00"), Decimal("0.00"))
    assert (grudzien.emerytalne, grudzien.rentowe) == (Decimal("0.00"), Decimal("0.00"))
    assert grudzien.wypadkowe == Decimal("501.00")


def test_nieznany_marzec_wiazacy_limit_nadal_odmawia(tmp_path: Path):
    """Ten sam marzec, ale pewne miesiące to 270 000 zł (styczeń, luty, kwiecień–październik), więc listopad zależy od
    podstawy marca: 282 600 − 270 000 − marzec = 12 600 zł − marzec. Od 0 zł (marzec 12 600 zł albo więcej) do
    12 600 zł (marzec 0 zł). Program nie zgaduje i odmawia, nazywając marzec."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 2, 28), podstawa="30000.00")
    _okres(conn, uid, "05 10 00", od=date(2026, 3, 15), podstawa="30000.00")

    with pytest.raises(PodatkiError, match="nie zna podstawy emerytalnej i rentowej za 2026-03"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    conn.close()


def test_reczna_suma_za_miesiac_zwiazany_limitem_zastepuje_odliczenie(tmp_path: Path):
    """Ten sam marzec z nieznaną podstawą co wyżej: listopad zależy od marca, więc program odmawia listopada
    i nie zgaduje podstawy. Suma składek wpisana za listopad (3 000,00 zł, kwota fikcyjna) zastępuje odliczenie:
    zaliczka PIT liczy się z tej sumy. Przed poprawą wpis był odrzucany, a odliczenie rzucało zwykłym PodatkiError."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 2, 28), podstawa="30000.00")
    _okres(conn, uid, "05 10 00", od=date(2026, 3, 15), podstawa="30000.00")

    with pytest.raises(skladki_spoleczne.OdmowaMiesiacaRecznego):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-11", kwota=Decimal("3000.00"))
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-11")
    conn.close()
    assert odliczenie.reczna is True
    assert odliczenie.odliczenie_pit == Decimal("3000.00")


def test_etat_z_kartoteki_wlicza_sie_do_rocznej_podstawy(tmp_path: Path):
    """C064#10: w rocznej podstawie liczy się też etat z kartoteki podstaw z etatu (art. 19 ust. 1 u.s.u.s.,
    osoba, nie płatnik). Jan-wrzesień po 30 000 zł = 270 000 zł. Październik to zbieg z etatem 12 600 zł: z
    działalności zdrowotna, a etat wchodzi do sumy. Listopad 30 000 zł ma wtedy 282 600 - 282 600 = 0 zł
    do limitu, więc emerytalne i rentowe zero. Bez etatu w sumie zostałoby 12 600 zł: E 2 459,52."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 9, 30), podstawa="30000.00")
    _okres(
        conn, uid, "05 10 00", od=date(2026, 10, 1), do=date(2026, 10, 31),
        zakres=("zdrowotne",), podstawa_er_z_etatu="12600.00",
    )
    _okres(conn, uid, "05 10 00", od=date(2026, 11, 1), podstawa="30000.00")

    zbieg = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-10")
    listopad = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    conn.close()
    assert zbieg.emerytalne == Decimal("0.00")
    assert (listopad.emerytalne, listopad.rentowe) == (Decimal("0.00"), Decimal("0.00"))


def test_usuniecie_blednej_ulgi_wakacji_odblokowuje_miesiac(tmp_path: Path):
    """C064#9 i C065#9: wpisy wakacji za marzec i listopad 2026 odmawiają obu miesięcy. Usunięcie wpisu
    listopadowego (`usun_ulge`, bez rozliczonego miesiąca, więc bez potwierdzenia) przywraca liczenie. Marzec
    idzie na budżet z podstawą 60% prognozy 5 652 zł: E 5 652 x 19,52% = 1 103,27 zł, suma 0,00 zł. Listopad
    bez wakacji liczy się zwykle: E 1 103,27 zł, z budżetu 0,00 zł. Usunięcie ulgi, której nie ma, to odmowa."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    ids: dict[str, int] = {}
    for miesiac, (od, do) in (
        ("marzec", (date(2026, 3, 1), date(2026, 3, 31))),
        ("listopad", (date(2026, 11, 1), date(2026, 11, 30))),
    ):
        kursor = conn.execute(
            "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
            "podstawa_prawna, byly_pracodawca) VALUES (?, 'wakacje_skladkowe', ?, ?, 'test', NULL)",
            (okres, od.isoformat(), do.isoformat()),
        )
        ids[miesiac] = kursor.lastrowid
    with pytest.raises(PodatkiError, match="2026-03, 2026-11"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")

    usunieta = podatki_ubezpieczenie.usun_ulge(conn, ulga_id=ids["listopad"])
    marzec = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    listopad = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11")
    with pytest.raises(NieprawidloweDaneError, match="nie istnieje"):
        podatki_ubezpieczenie.usun_ulge(conn, ulga_id=ids["listopad"])
    conn.close()
    assert usunieta.obowiazuje_od == date(2026, 11, 1)
    assert (marzec.budzet_emerytalne, marzec.suma) == (Decimal("1103.27"), Decimal("0.00"))
    assert (listopad.emerytalne, listopad.budzet_emerytalne) == (Decimal("1103.27"), Decimal("0.00"))


def test_roczna_chorobowa_dobrowolna_ucieta_do_250_procent_prognozy(tmp_path: Path):
    """C294#4 (art. 20 ust. 3 u.s.u.s.): dobrowolna chorobowa liczy się od podstawy ucietej do 250% prognozy 2026,
    czyli 9 420 zł × 2,5 = 23 550,00 zł. Ręcznie: 23 550 × 2,45% = 576,975, w górę do grosza 576,98 zł
    (bez ucięcia 30 000 × 2,45% = 735,00 zł). Emerytalna idzie od pełnej podstawy: 30 000 × 19,52% = 5 856,00 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 8, 1), do=date(2026, 8, 31), podstawa="30000.00")
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-08")
    conn.close()
    assert wynik.podstawa == Decimal("30000.00")
    assert wynik.podstawa_chorobowej == Decimal("23550.00")
    assert wynik.chorobowe == Decimal("576.98")
    assert wynik.emerytalne == Decimal("5856.00")


def test_mzp_odmawia_przy_59_dniach_dzialalnosci_w_poprzednim_roku(tmp_path: Path):
    """C294#2 (art. 18c ust. 11 pkt 3 u.s.u.s.), przez tryb składek: w 2025 działalność trwała 1.01–28.02,
    czyli 31 + 28 = 59 dni. Mały ZUS Plus na 2026 odmawia, bo brakuje jednego dnia do 60."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 2, 28))
    mzp = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    with pytest.raises(PodatkiError, match="pkt 3") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()
    assert "59 dni" in str(blad.value)


def test_mzp_przy_60_dniach_w_poprzednim_roku_przysluguje(tmp_path: Path):
    """Granica art. 18c ust. 11 pkt 3, przez tryb składek: 1.01–1.03.2025 to 31 + 28 + 1 = 60 dni, warunek spełniony.
    Podstawa 5 652,00 zł (60% prognozy 2026), emerytalne 5 652 × 19,52% = 1 103,27 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 3, 1))
    mzp = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()
    assert wynik.podstawa == Decimal("5652.00")
    assert wynik.emerytalne == Decimal("1103.27")


def test_mzp_37_miesiac_w_oknie_60_miesiecy_odmawia_przez_tryb(tmp_path: Path):
    """C294#2 (art. 18c ust. 11a–11c), przez tryb składek: 11.2021–10.2024 to 36 miesięcy z podstawą. Przerwa
    na zwykłe 05 10 do 12.2025, potem 01.2026 z podstawą to 37. miesiąc w tym samym bloku 60 miesięcy: odmowa."""
    conn, uid = _baza(tmp_path)
    mzp_a = _okres(conn, uid, "05 90 00", od=date(2021, 11, 1), do=date(2024, 10, 31), podstawa="4000.00")
    _ulga(conn, mzp_a, "maly_zus_plus", od=date(2021, 11, 1), do=date(2024, 10, 31))
    _okres(conn, uid, "05 10 00", od=date(2024, 11, 1), do=date(2025, 12, 31))
    mzp_b = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="4000.00")
    _ulga(conn, mzp_b, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    with pytest.raises(PodatkiError, match="przepełnia limit Małego ZUS Plus"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-01")
    conn.close()


def test_mzp_rownolegla_ulga_na_start_odmawia_przez_tryb(tmp_path: Path):
    """C294#2 (art. 18c ust. 11 pkt 2), przez tryb składek: ulga na start na tym samym okresie co Mały ZUS Plus
    obejmuje 03.2026, więc odmowa. Okres JDG z 2025 (1.01–31.12, 365 dni) zapisany dopiero po ulgach,
    żeby przerwa 60 miesięcy przy uldze na start nie zgłosiła okresu sprzed roku."""
    conn, uid = _baza(tmp_path)
    mzp = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    _ulga(conn, mzp, "ulga_na_start", od=date(2026, 1, 1), do=date(2026, 6, 30))
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 12, 31))
    with pytest.raises(PodatkiError, match="pkt 2"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()


def test_mzp_odmawia_gdy_w_poprzednim_roku_byl_wspolnik_spolki(tmp_path: Path):
    """C064#13 (art. 18c ust. 11 pkt 4 u.s.u.s. w zw. z art. 8 ust. 6 pkt 4): JDG 1.01–30.06.2025 (181 dni),
    wspólnik jednoosobowej spółki z o.o. 1.07–31.12.2025. Działalność z art. 8 ust. 6 pkt 4 w 2025 wyłącza Mały ZUS Plus
    na 2026, więc tryb odmawia mimo 60 dni JDG."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 6, 30))
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2025, 7, 1), obowiazuje_do=date(2025, 12, 31))
    mzp = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    with pytest.raises(PodatkiError, match="pkt 4"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()


def test_licznik_preferencji_idzie_od_ciaglej_dzialalnosci_nie_od_okresu(tmp_path: Path):
    """Okres 05 70 od 1.01.2025 do 31.12.2026 z ulgą 2025, potem 05 70 od 1.01.2027 z ulgą od 1.01.2027. To jedna
    działalność (okresy przylegają i obie są ulgowe), więc 24 miesiące liczy się od 1.01.2025 (art. 18a ust. 1
    u.s.u.s.). Marzec 2027 to miesiąc nr 27 i odmowa. Licznik z samego okresu obejmującego marzec dałby nr 3.
    Ulgę drugiego okresu wpisano wprost do tabeli: zapis przez `zapisz_ulge` odmówiłby już przy wpisie (okno od
    pierwszej ulgi), więc test pilnuje danych zapisanych przed tą regułą. Ręcznie: sty 2025 - mar 2027 to 27 miesięcy."""
    conn, uid = _baza(tmp_path)
    pierwszy = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), do=date(2026, 12, 31), podstawa="1441.80")
    _ulga(conn, pierwszy, "preferencyjne_skladki", od=date(2025, 1, 1), do=date(2025, 12, 31))
    drugi = _okres(conn, uid, "05 70 00", od=date(2027, 1, 1), podstawa="1485.00")
    conn.execute(
        "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
        "podstawa_prawna, byly_pracodawca) VALUES (?, 'preferencyjne_skladki', '2027-01-01', '2027-12-31', 'test', 0)",
        (drugi,),
    )

    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-03")
    conn.close()
    assert blad.value.kod == "podatki.preferencja_24_miesiace"


def test_mzp_ulga_preferencyjna_bez_konca_nie_obejmuje_25_miesiaca(tmp_path: Path):
    """N4 (art. 18c ust. 11 pkt 2 u.s.u.s.): 05 70 od 1.01.2025 bez końca okresu i bez końca ulgi. Licznik preferencji
    kończy się grudniem 2026 (miesiąc nr 24), więc styczeń 2027 nie ma już ulgi preferencyjnej i Mały ZUS Plus przechodzi.
    Grudzień 2026 nadal odmawia tym przepisem. Przed poprawką ulga bez końca obejmowała każdy późniejszy miesiąc,
    więc styczeń odmawiał."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 70 00", od=date(2025, 1, 1), podstawa="1441.80")
    _ulga(conn, okres, "preferencyjne_skladki", od=date(2025, 1, 1), do=None)

    with pytest.raises(PodatkiError, match="pkt 2"):
        skladki_spoleczne._warunki_mzp_ust11(conn, uid, 2025, date(2026, 12, 1))
    skladki_spoleczne._warunki_mzp_ust11(conn, uid, 2026, date(2027, 1, 1))
    conn.close()


def test_mzp_wspolnik_dwa_lata_wczesniej_nie_odmawia(tmp_path: Path):
    """C064#13, granica: pkt 4 patrzy tylko na rok poprzedni. Wspólnik w 2024 nie wyłącza Małego ZUS Plus na 2026,
    gdy 2025 to sam JDG (365 dni). Podstawa 5 652,00 zł, emerytalne 1 103,27 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2025, 1, 1), do=date(2025, 12, 31))
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2024, 1, 1), obowiazuje_do=date(2024, 12, 31))
    mzp = _okres(conn, uid, "05 90 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    _ulga(conn, mzp, "maly_zus_plus", od=date(2026, 1, 1), do=date(2026, 12, 31))
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03")
    conn.close()
    assert wynik.podstawa == Decimal("5652.00")
    assert wynik.emerytalne == Decimal("1103.27")


def test_koniec_w_marcu_przy_otwartym_okresie_skraca_podstawe_do_dni_podlegania(tmp_path: Path):
    """Okres 05 10 00 bez daty końca, a koniec działalności 15.03.2026: tytuł trwa 15 z 31 dni marca (art. 18 ust. 9 i 10
    u.s.u.s.). Najniższa podstawa 5 652,00 zł × 15 / 31 = 2 734,84 zł, a nie pełny miesiąc jak przy otwartym okresie."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-03", data_zakonczenia=date(2026, 3, 15))
    conn.close()
    assert wynik.podstawa == Decimal("2734.84")


def test_okres_do_konca_roku_przy_koncu_w_listopadzie_odmawia_rozjazdu(tmp_path: Path):
    """Okres ubezpieczenia do 31.12.2026, a koniec działalności 15.11.2026 w configu. Program nie wybiera między dwiema
    datami końca tytułu, więc listopad odmawia z kodem rozjazdu."""
    conn, uid = _baza(tmp_path)
    okres = _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 12, 31), podstawa="5652.00")
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11", data_zakonczenia=date(2026, 11, 15))
    conn.close()
    assert blad.value.kod == "podatki.koniec_tytulu_rozjazd"
    komunikat = str(blad.value)
    assert f"okres nr {okres} " in komunikat
    assert "31.12.2026" in komunikat
    assert "15.11.2026" in komunikat
    assert f"`podatki okres-zamknij --okres {okres} --do 2026-11-15`" in komunikat
    assert "config.toml" in komunikat


def test_okres_zamkniety_w_dniu_konca_liczy_listopad_za_15_z_30_dni(tmp_path: Path):
    """Okres 05 10 00 zamknięty 15.11.2026 w dniu zakończenia działalności. Podstawa 5 652,00 zł × 15 / 30 = 2 826,00 zł.
    Ręcznie składki: emerytalne 19,52 % = 551,64, rentowe 8 % = 226,08, wypadkowe 1,67 % = 47,19, chorobowe 2,45 % = 69,24,
    FP i FS 2,45 % = 69,24, razem 963,39 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), do=date(2026, 11, 15), podstawa="5652.00")
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11", data_zakonczenia=date(2026, 11, 15))
    conn.close()
    assert wynik.podstawa == Decimal("2826.00")
    assert wynik.emerytalne == Decimal("551.64")


def test_okres_otwarty_koniec_15_11_liczy_listopad_za_15_z_30_dni(tmp_path: Path):
    """Ten sam listopad co wyżej, ale okres 05 10 00 bez daty końca: program liczy go z dni podlegania tak samo.
    Suma składek z podstawy 2 826,00 zł: 551,64 + 226,08 + 47,19 + 69,24 + 69,24 = 963,39 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 1, 1), podstawa="5652.00")
    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11", data_zakonczenia=date(2026, 11, 15))
    conn.close()
    assert wynik.podstawa == Decimal("2826.00")
    assert wynik.emerytalne + wynik.rentowe + wynik.wypadkowe + wynik.chorobowe + wynik.fp_fs == Decimal("963.39")


def test_zmiana_recznej_kwoty_za_rozliczony_miesiac_wymaga_potwierdzenia(tmp_path: Path):
    """Okres 05 10 00 od 13.07.2026 z podstawą 6000,00 zł: lipiec 2026 to pierwszy niepełny miesiąc, więc kwota ręczna
    1234,56 zł jest dopuszczona. Wpłata składek za lipiec z 10.08.2026 rozlicza miesiąc. Zmiana na 1300,00 zł bez
    potwierdzenia odmawia i kwota zostaje 1234,56 zł. Z potwierdzeniem zapis przechodzi. Kwoty to wpisy właściciela,
    więc nie ma tu rachunku składek."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="6000.00")
    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1234.56"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("1234.56"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1300.00"))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert podatki_ubezpieczenie.skladka_reczna(conn, ubezpieczony_id=uid, miesiac="2026-07") == Decimal("1234.56")

    skladki_spoleczne.zapisz_skladke_reczna(
        conn, miesiac="2026-07", kwota=Decimal("1300.00"), potwierdzam_korekte_dra=True
    )
    assert podatki_ubezpieczenie.skladka_reczna(conn, ubezpieczony_id=uid, miesiac="2026-07") == Decimal("1300.00")
    conn.close()


def test_zmiana_recznej_kwoty_bez_rozliczenia_nie_wymaga_potwierdzenia(tmp_path: Path):
    """Ta sama kwota ręczna za lipiec 2026, ale bez wpłaty i bez DRA: miesiąc nie jest rozliczony, więc zmiana na
    1300,00 zł przechodzi bez potwierdzenia."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", od=date(2026, 7, 13), podstawa="6000.00")
    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1234.56"))

    skladki_spoleczne.zapisz_skladke_reczna(conn, miesiac="2026-07", kwota=Decimal("1300.00"))
    assert podatki_ubezpieczenie.skladka_reczna(conn, ubezpieczony_id=uid, miesiac="2026-07") == Decimal("1300.00")
    conn.close()
