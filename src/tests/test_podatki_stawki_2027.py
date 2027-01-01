"""Stawki i progi na rok 2027 z aktów ogłoszonych na ten rok.

Trzy grupy liczb, każda z innego aktu i każda sprawdzona u źródła
(ISAP, Dziennik Ustaw, Monitor Polski, ZUS):

* minimalne wynagrodzenie 4 950,00 zł od 01.01.2027: § 1 rozporządzenia
  Rady Ministrów w sprawie minimalnego wynagrodzenia w 2027 r.
  (Dz.U. 2026 poz. 1213), stąd minimalna
  składka zdrowotna 9% × 4 950,00 zł = 445,50 zł na rok składkowy
  01.02.2027 – 31.01.2028 (art. 79a ust. 1 pkt 1 i art. 81 ust. 2 ustawy o
  świadczeniach opieki zdrowotnej finansowanych ze środków publicznych,
  t.j. Dz.U. 2025 poz. 1461);
* limit odliczenia składki zdrowotnej 15 100 zł na 2027 r.: obwieszczenie
  Ministra Finansów i Gospodarki (M.P. 2026 poz. 1163),
  wydane na podstawie art. 30c ust. 2c ustawy o PIT;
* stawki ustawowe bezterminowe: 19% (art. 30c ust. 1 ustawy o PIT), 4,9%
  (art. 79a ust. 1 u.ś.o.z.), 9% (art. 79 ust. 1 u.ś.o.z.), t.j. Dz.U.
  2026 poz. 592 i Dz.U. 2025 poz. 1461.

Wszystkie dane księgowe w teście są fikcyjne. Oczekiwane kwoty policzone
RĘCZNIE w komentarzach, niezależnie od funkcji testowanej. Rok 2027 ma
moduł `podatki/stawki_2027.py`, więc „rok bez modułu" w innych plikach
od dziś to 2028."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import deklaracja, rejestr_regul, skladki_spoleczne, stawki, stawki_2027, wplaty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_uslugi_podatki_skladka_i_platnosci import _cfg, conn  # noqa: F401 — fikstura `conn`
from tests.test_zaliczka_od_stycznia import _profil, _przychod, _remanenty
from tests.stare_fikstury import zasiej_koszt_kpir
from tests.test_zus_kedu import _baza

#: Rok, na który program dziś nie ma modułu stawek ani reguł rejestru.
ROK_BEZ_STAWEK = 2028


# --- stałe modułu 2027 -------------------------------------------------------


def test_stawki_2027_sa_widokiem_rejestru_na_srodek_roku():
    """Każda stała modułu to odczyt rejestru na dzień `_DZIEN_ODCZYTU`."""
    dzien = stawki_2027._DZIEN_ODCZYTU
    assert dzien == date(2027, 7, 1)

    assert stawki_2027.PIT_LINIOWY_STAWKA == rejestr_regul.wartosc(
        rejestr_regul.PIT_LINIOWY_STAWKA, dzien
    )
    assert stawki_2027.SKLADKA_ZDROWOTNA_STAWKA == rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA, dzien
    )
    assert stawki_2027.SKLADKA_ZDROWOTNA_MINIMUM == rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, dzien
    )
    assert stawki_2027.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ == rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, dzien
    )
    assert stawki_2027.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY == rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, dzien
    )


def test_stawki_2027_wartosci_z_aktow():
    """Liczby z aktów, nie z 2026: minimum 445,50 zł (9% z 4 950,00 zł),
    podstawa 4 950,00 zł, limit 15 100 zł; stawki ustawowe bez zmian."""
    assert stawki_2027.PIT_LINIOWY_STAWKA == Decimal("0.19")
    assert stawki_2027.SKLADKA_ZDROWOTNA_STAWKA == Decimal("0.049")
    assert stawki_2027._STAWKA_OGOLNA_UZYTA_DO_WYLICZENIA_MINIMUM == Decimal("0.09")
    assert stawki_2027.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ == Decimal("4950.00")
    assert stawki_2027.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY == Decimal("15100.00")
    assert stawki_2027.SKLADKI_SPOLECZNE_Z_DZIALALNOSCI == Decimal("0.00")

    # Ręcznie: 9% × 4 950,00 zł = 445,50 zł (art. 79a ust. 1 pkt 1).
    assert stawki_2027.SKLADKA_ZDROWOTNA_MINIMUM == Decimal("445.50")
    oczekiwane_minimum = (Decimal("4950.00") * Decimal("0.09")).quantize(
        Decimal("0.01")
    )
    assert oczekiwane_minimum == stawki_2027.SKLADKA_ZDROWOTNA_MINIMUM

    # To NIE są kwoty z 2026 r. (432,54 / 4 806,00 / 14 100,00).
    assert stawki_2027.SKLADKA_ZDROWOTNA_MINIMUM != Decimal("432.54")
    assert stawki_2027.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ != Decimal("4806.00")
    assert stawki_2027.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY != Decimal("14100.00")


def test_minimalna_skladka_obowiazuje_w_roku_skladkowym_nie_kalendarzowym():
    """1 lutego 2027 zaczyna się rok składkowy 2027/2028; styczeń 2027
    liczy się jeszcze kwotą 2026/2027, a 31 stycznia 2028 to jego
    ostatni dzień."""
    minimum = rejestr_regul.wartosc
    assert minimum(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2027, 1, 31)) == Decimal(
        "432.54"
    )
    assert minimum(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2027, 2, 1)) == Decimal(
        "445.50"
    )
    assert minimum(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2028, 1, 31)) == Decimal(
        "445.50"
    )
    with pytest.raises(PodatkiError):
        minimum(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2028, 2, 1))

    podstawa = rejestr_regul.wartosc
    assert podstawa(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, date(2027, 2, 1)
    ) == Decimal("4950.00")
    assert podstawa(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, date(2028, 1, 31)
    ) == Decimal("4950.00")
    assert podstawa(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, date(2027, 1, 31)
    ) == Decimal("4806.00")


def test_limit_odliczenia_obowiazuje_w_roku_kalendarzowym():
    limit = rejestr_regul.wartosc
    assert limit(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, date(2026, 12, 31)
    ) == Decimal("14100.00")
    assert limit(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, date(2027, 1, 1)
    ) == Decimal("15100.00")
    assert limit(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, date(2027, 12, 31)
    ) == Decimal("15100.00")
    with pytest.raises(PodatkiError):
        limit(
            rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, date(2028, 1, 1)
        )


# --- zaliczka PIT za 01/2027 i kolejne miesiące -----------------------------


def _ksiega_2027(conn: sqlite3.Connection) -> None:
    """Fikcyjne miesiące 2027: styczeń 60 000 przychodu, luty 5 000
    przychodu i 5 000 kosztu (dochód 0), marzec 10 000 przychodu."""
    _remanenty(conn, 2027)
    _profil(conn, "liniowy", date(2026, 1, 1))
    _przychod(conn, "2027-01", "60000")
    _przychod(conn, "2027-02", "5000")
    zasiej_koszt_kpir(conn, "2027-02", "5000")
    _przychod(conn, "2027-03", "10000")


def test_zaliczka_za_styczen_2027_liczy_sie_z_limitem_2027_i_minimum_roku_2026_2027(
    tmp_path, conn: sqlite3.Connection  # noqa: F811
):
    """Zaliczka za 01/2027 ma dwa „nowe" składniki i jeden „stary" z mocy
    prawa:

    * limit odliczenia 15 100 zł (M.P. 2026 poz. 1163) — wpłata składki
      zdrowotnej 16 000 zł z 10.01.2027 odlicza się tylko do limitu;
    * stawka 19% (bez zmian);
    * składka ZA styczeń 2027 liczy się od dochodu grudnia 2026 (0 zł),
      a styczeń 2027 to ostatni miesiąc roku składkowego 2026/2027, więc
      minimum to 432,54 zł, nie 445,50 zł.

    Ręcznie: dochód narastająco 60 000; odliczenie min(16 000; 15 100) =
    15 100; podstawa 44 900; zaliczka round(44 900 × 19%) = 8 531 zł.
    Z limitem 2026 (14 100) wyszłoby round(45 900 × 19%) = 8 721 zł,
    bez limitu 8 360 zł, z minimum 445,50 za styczeń składka narastająco
    byłaby o 12,96 zł wyższa."""
    cfg = _cfg(tmp_path)
    _ksiega_2027(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("16000.00"),
    )

    wynik = uslugi_podatki.dane_zaliczki(cfg, conn, "2027-01").wynik

    assert wynik.miesiac == "2027-01"
    assert wynik.dochod_narastajaco == Decimal("60000")
    assert wynik.skladka_zdrowotna == Decimal("432.54")
    assert wynik.skladka_zdrowotna_narastajaco == Decimal("432.54")
    assert wynik.skladka_zdrowotna_zaplacona_narastajaco == Decimal("16000.00")
    assert wynik.zaliczka_narastajaco == Decimal("8531")
    assert wynik.zaliczka_biezaca == Decimal("8531")


def test_zaliczka_za_marzec_2027_liczy_skladke_lutego_minimum_445_50(
    tmp_path, conn: sqlite3.Connection  # noqa: F811
):
    """Od lutego 2027 działa nowe minimum: luty ma dochód 0 zł, więc składka
    za marzec to minimum roku składkowego 2027/2028 = 445,50 zł (stare
    432,54 zł dałoby narastająco 3 805,08 zł).

    Ręcznie: składki za 2027-01..03 = 432,54 + 4,9% × 60 000 = 2 940,00
    + 445,50 = 3 818,04 zł; dochód narastająco 60 000 + 0 + 10 000 =
    70 000; odliczenie min(16 000; 15 100) = 15 100; podstawa 54 900;
    zaliczka narastająco round(54 900 × 19%) = 10 431 zł; bieżąca
    10 431 − 8 531 = 1 900 zł."""
    cfg = _cfg(tmp_path)
    _ksiega_2027(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("16000.00"),
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2027-03")

    assert wynik.miesiac == "2027-03"
    assert wynik.dochod_narastajaco == Decimal("70000")
    assert wynik.skladka_zdrowotna == Decimal("445.50")
    assert wynik.skladka_zdrowotna_narastajaco == Decimal("3818.04")
    assert wynik.zaliczka_narastajaco == Decimal("10431")
    assert wynik.zaliczka_biezaca == Decimal("1900")


# --- DRA za 01/2027 i kolejne miesiące --------------------------------------


def test_dra_za_styczen_2027_minimalna_skladka_roku_skladkowego_2026_2027(tmp_path):
    """DRA za 01/2027: grudzień 2026 bez dochodu, podstawa 4 806,00 zł i
    składka 432,54 zł (9% × 4 806,00 = 432,54) — styczeń 2027 należy
    jeszcze do roku składkowego 2026/2027: moduł stawek rozstrzyga się
    po roku składkowym (`stawki_2026`), a reguły 2027/2028 zaczynają
    obowiązywać dopiero 1 lutego 2027."""

    _plik, cfg, conn = _baza(tmp_path)
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-01", dzis=date(2027, 2, 10))
    finally:
        conn.close()

    assert (wynik.forma, wynik.dochod_podstawy, wynik.podstawa, wynik.skladka) == (
        "liniowy",
        Decimal("0.00"),
        Decimal("4806.00"),
        Decimal("432.54"),
    )
    # Ręcznie: 4 806,00 × 9% = 432,54; 4 950,00 × 9% = 445,50 nie dotyczy.
    assert (Decimal("4806.00") * Decimal("0.09")).quantize(Decimal("0.01")) == Decimal(
        "432.54"
    )


def test_dra_za_marzec_2027_minimalna_skladka_nowego_roku_skladkowego(tmp_path):
    """DRA za 03/2027: luty 2027 z dochodem 0 zł, więc podstawa minimalna
    i składka minimalna nowego roku składkowego 2027/2028: 4 950,00 zł i
    445,50 zł (moduł `stawki_2027`, składki społeczne z niego zerowe).
    DRA za 02/2027 liczy się od stycznia (60 000 zł): 4,9% × 60 000 =
    2 940,00 zł, powyżej minimum."""

    _plik, cfg, conn = _baza(tmp_path)
    try:
        _remanenty(conn, 2027)
        _przychod(conn, "2027-01", "60000")
        _przychod(conn, "2027-02", "5000")
        zasiej_koszt_kpir(conn, "2027-02", "5000")
        luty = uslugi_zus.dra_kedu(cfg, conn, "2027-02", dzis=date(2027, 3, 10))
        marzec = uslugi_zus.dra_kedu(cfg, conn, "2027-03", dzis=date(2027, 4, 10))
    finally:
        conn.close()

    assert (luty.dochod_podstawy, luty.podstawa, luty.skladka) == (
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("2940.00"),
    )
    assert (marzec.dochod_podstawy, marzec.podstawa, marzec.skladka) == (
        Decimal("0.00"),
        Decimal("4950.00"),
        Decimal("445.50"),
    )


#: Zakres składek z działalności pełnego ZUS: emerytalne, rentowe, chorobowa i wypadkowa.
ZAKRES_PELNY_2027 = ("emerytalne", "rentowe", "chorobowe", "wypadkowe")


def test_dra_styczen_2027_z_nalezna_fp_bez_stawki_odmawia_o_stawce(tmp_path):
    """Właściciel ur. 1990 z podstawą 6 019,80 zł (dolna granica 2027) ma FP i FS należne, a rejestr nie zna
    stawki na 2027 r. DRA odmawia przed zapisem pliku, z nazwą reguły i jej źródłem. Ta sama odmowa
    przychodzi przy kwocie do zapłaty z DRA (`skladki_zus_wlasciciela_do_zaplaty`). Odliczenie do PIT za ten
    miesiąc nie odmawia (test w test_skladki_spoleczne)."""
    _plik, cfg, conn = _baza(
        tmp_path,
        pesel="90010100016",
        data_urodzenia="1990-01-01",
        zakres=ZAKRES_PELNY_2027,
        podstawa_deklarowana="6019.80",
        podstawa_er_z_etatu=None,
        od=date(2027, 1, 1),
    )
    try:
        with pytest.raises(PodatkiError) as wyjatek:
            uslugi_zus.dra_kedu(cfg, conn, "2027-01", dzis=date(2027, 2, 10))
        with pytest.raises(PodatkiError, match="fp_stawka"):
            uslugi_zus.skladki_zus_wlasciciela_do_zaplaty(cfg, conn, "2027-01", date(2027, 2, 10))
        sciezka = uslugi_zus.sciezka_pliku(cfg, "2027-01")
    finally:
        conn.close()

    assert wyjatek.value.kod == "podatki.brak_reguly"
    assert "fp_stawka" in str(wyjatek.value)
    assert "ustawy budżetowej" in str(wyjatek.value)
    assert not sciezka.exists()


def test_dra_styczen_2027_preferencja_ponizej_minimum_niesie_fp_zero(tmp_path):
    """Preferencja 05 70 od stycznia 2027 z podstawą 1 485,00 zł (30 % minimalnego 4 950,00 zł) jest na dolnej
    granicy i poniżej minimum wynagrodzenia, więc FP i FS są zerem i stawka nie jest potrzebna: DRA powstaje.
    Ręcznie: emerytalna 1 485 × 19,52 % = 289,87 zł; rentowa 1 485 × 8 % = 118,80 zł; chorobowa 1 485 × 2,45 % =
    36,38 zł; wypadkowa 1 485 × 1,67 % = 24,80 zł; suma 469,85 zł. Zdrowotna za styczeń przy dochodzie 0 zł:
    minimum 4 806,00 zł × 9 % = 432,54 zł. Do zapłaty 469,85 + 432,54 = 902,39 zł."""
    _plik, cfg, conn = _baza(
        tmp_path,
        kod_tytulu="05 70 00",
        zakres=ZAKRES_PELNY_2027,
        podstawa_deklarowana="1485.00",
        podstawa_er_z_etatu=None,
        od=date(2027, 1, 1),
    )
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    (okres,) = podatki_ubezpieczenie.okresy_osoby(conn, uid)
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres.id,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        podstawa_prawna="test",
        byly_pracodawca=False,
    )
    conn.commit()
    try:
        tryb = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-01", dzis=date(2027, 2, 10))
    finally:
        conn.close()

    assert tryb.fp_fs == Decimal("0.00")
    assert wynik.kod_tytulu == "057000"
    assert wynik.skladka == Decimal("432.54")
    assert wynik.do_zaplaty == Decimal("902.39")


def test_dra_styczen_2027_wiek_60_lat_nie_ma_fp_wiec_powstaje(tmp_path):
    """Mężczyzna ur. 14.07.1966 ma w styczniu 2027 dokładnie 60 lat, czyli próg art. 261 ustawy o rynku pracy:
    FP i FS zero, więc brak stawki nie blokuje DRA. Ręcznie: 1 175,06 + 481,58 + 147,49 + 100,53 = 1 904,66 zł;
    zdrowotna 432,54 zł; do zapłaty 1 904,66 + 432,54 = 2 337,20 zł."""
    _plik, cfg, conn = _baza(
        tmp_path,
        pesel="66071400017",
        data_urodzenia="1966-07-14",
        zakres=ZAKRES_PELNY_2027,
        podstawa_deklarowana="6019.80",
        podstawa_er_z_etatu=None,
        od=date(2027, 1, 1),
    )
    try:
        tryb = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2027-01")
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-01", dzis=date(2027, 2, 10))
    finally:
        conn.close()

    assert tryb.fp_fs == Decimal("0.00")
    assert wynik.do_zaplaty == Decimal("2337.20")


# --- pole nieogłoszone daje odmowę z komunikatem ----------------------------


def test_zaliczka_za_rok_bez_modulu_odmawia_nazywajac_braki_i_zrodla(
    tmp_path, conn: sqlite3.Connection  # noqa: F811
):
    """01/2028 i później: brak modułu stawek na 2028 r. to odmowa przed
    jakimkolwiek liczeniem, z listą brakujących pól rejestru i aktów, z
    których wartość wziąć."""
    cfg = _cfg(tmp_path)

    with pytest.raises(PodatkiError) as wyjatek:
        uslugi_podatki.dane_zaliczki(cfg, conn, f"{ROK_BEZ_STAWEK}-02")

    komunikat = str(wyjatek.value)
    assert str(ROK_BEZ_STAWEK) in komunikat
    assert "skladka_zdrowotna_minimum" in komunikat
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in komunikat
    assert "komunikat ZUS" in komunikat
    assert "Monitor Polski" in komunikat


def test_dra_za_rok_bez_przepisow_odmawia_przed_zapisem_pliku(tmp_path):
    """DRA za 02/2028: rejestr nie zna podstawy minimalnej na 2028-02-01,
    więc odmowa pada PRZED odczytem płatnika i zapisem pliku, z nazwą
    reguły i jej źródłem."""

    _plik, cfg, conn = _baza(tmp_path)
    try:
        with pytest.raises(PodatkiError) as wyjatek:
            uslugi_zus.dra_kedu(cfg, conn, f"{ROK_BEZ_STAWEK}-02", dzis=date(2028, 3, 10))
        sciezka = uslugi_zus.sciezka_pliku(cfg, f"{ROK_BEZ_STAWEK}-02")
    finally:
        conn.close()

    komunikat = str(wyjatek.value)
    assert "podstawa_minimalna_skladki_zdrowotnej" in komunikat
    assert f"{ROK_BEZ_STAWEK}-02-01" in komunikat
    assert "Skąd wziąć wartość" in komunikat
    assert "art. 79a ust. 1 pkt 1" in komunikat
    assert not sciezka.exists()


def test_dra_za_styczen_2028_odmawia_zbiegu_bez_minimum_miesiaca(tmp_path):
    """Zbieg w 01/2028 wymaga minimalnego wynagrodzenia tego miesiąca (art. 9
    ust. 1a). Rejestr zna minimum dopiero od przepisów na 2028 r., więc program
    nie potwierdza zbiegu i odmawia z nazwą brakującej reguly, zamiast liczyć
    z minimum roku składkowego 2027/2028."""

    _plik, cfg, conn = _baza(tmp_path)
    try:
        with pytest.raises(PodatkiError) as wyjatek:
            uslugi_zus.dra_kedu(cfg, conn, f"{ROK_BEZ_STAWEK}-01", dzis=date(2028, 2, 10))
    finally:
        conn.close()

    assert "minimalne_wynagrodzenie" in str(wyjatek.value)
    assert "2028-01-01" in str(wyjatek.value)
    assert wyjatek.value.kod == "podatki.brak_reguly"
