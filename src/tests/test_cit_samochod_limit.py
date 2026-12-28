"""Limit kosztu samochodu osobowego w CIT: odpis (art. 16 ust. 1 pkt 4), leasing (pkt 49a)
i używanie w użytku mieszanym (pkt 51).

Każda wartość oczekiwana jest policzona ręcznie z przepisu, w komentarzu przy asercji:
* odpis podatkowy ponad limit NIE jest kosztem, więc nadwyżka wchodzi do ewidencji różnic
  jako nkup (rodzaj `nkup`, podstawa z art. 16 ust. 1 pkt 4);
* test sprawdza skutek w bazie (wiersz różnicy, wiersz odpisu, odmowę bez zapisu), a nie
  to, że funkcja istnieje.
"""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import srodki_trwale
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi.amortyzacja import RataAmortyzacji
from eliczydlo.ksiegi.model import PODSTAWA_NKUP_LIMIT_ODPISU, TEKST_POTWIERDZENIA_INNEGO_KOSZTU
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_ksiegi_zamkniecie import spolka as spolka_zamkniecia  # noqa: F401  (fixture)

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_PRZYJECIE = date(2027, 1, 15)
#: Odpis luty 2027 (druga rata po przyjęciu w styczniu).
_MIESIAC = "2027-02"
_DZIEN_ODPISU = date(2027, 2, 28)
_KST_SAMOCHOD_OSOBOWY = "741"
_KST_SERWER = "491"
_DZIEN = date(2027, 6, 10)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym i planem kont (wzór z `test_ksiegi_amortyzacja`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    yield conn, okres_id
    conn.close()


def _przyjmij(
    conn: sqlite3.Connection,
    *,
    kst: str,
    wartosc: str,
    stawka: str,
    data_przyjecia: date = _PRZYJECIE,
    umorzenie: str = "0",
) -> int:
    """Składnik wstawiony wprost (jak w `test_ksiegi_amortyzacja`), ze stawką bilansową równą
    podatkowej: ta równość jest tu danymi testu, nie założeniem programu. `umorzenie` to kwota sprzed ksiąg;
    domyślne zero oznacza składnik bez odpisów przed księgami (ręczny wpis użytkownika)."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES (?, ?, ?, ?, ?, 'srodek_trwaly')
        """,
        ("Składnik testowy", kst, data_przyjecia.isoformat(), wartosc, stawka),
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst_testowy("stawka bilansowa"), srodek_trwaly_id=srodek_id,
        stawka=Decimal(stawka), umorzenie_poczatkowe=Decimal(umorzenie),
    )
    return srodek_id


def _samochod(
    conn: sqlite3.Connection,
    *,
    wartosc: str,
    stawka: str,
    naped: str,
    co2: int | None,
    data_przyjecia: date = _PRZYJECIE,
) -> int:
    srodek_id = _przyjmij(
        conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc=wartosc, stawka=stawka, data_przyjecia=data_przyjecia
    )
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=co2, naped=naped,
    )
    return srodek_id


def _nkupy(conn: sqlite3.Connection, okres_id: int) -> list:
    return [r for r in uslugi_cit.roznice(conn, okres_id=okres_id) if r.rodzaj == "nkup"]


# ---------------------------------------------------------------------
# Limit odpisu: wartości z przepisu liczone ręcznie
# ---------------------------------------------------------------------


def test_auto_200k_120gkm_odpis_40k_koszt_20k_nkup_20k() -> None:
    # Kategoria c (120 g/km ≥ 50 g): limit 100 000 zł. Udział 100 000 / 200 000 = 0,5.
    # Koszt 40 000 × 0,5 = 20 000 zł; nkup 40 000 − 20 000 = 20 000 zł.
    kategoria = podatki_cit.kategoria_limitu_samochodu("spalinowy", 120)
    assert kategoria == "c"
    klucz = podatki_cit.KLUCZE_LIMITU_CIT[kategoria]
    koszt = srodki_trwale.koszt_samochodu(
        Decimal("40000"), Decimal("200000"), klucz, _DZIEN_ODPISU
    )
    assert koszt == Decimal("20000.00")
    assert Decimal("40000") - koszt == Decimal("20000.00")


def test_elektryczny_300k_odpis_60k_koszt_45k() -> None:
    # Kategoria a (elektryczny): limit 225 000 zł. Udział 225 000 / 300 000 = 0,75.
    # Koszt 60 000 × 0,75 = 45 000 zł.
    kategoria = podatki_cit.kategoria_limitu_samochodu("elektryczny", None)
    assert kategoria == "a"
    koszt = srodki_trwale.koszt_samochodu(
        Decimal("60000"), Decimal("300000"),
        podatki_cit.KLUCZE_LIMITU_CIT[kategoria], _DZIEN_ODPISU,
    )
    assert koszt == Decimal("45000.00")


def test_limity_cit_z_wlasnymi_podstawami_w_rejestrze() -> None:
    # Limity CIT są osobnymi kluczami z własną podstawą, nie kopią kluczy PIT.
    assert rejestr_regul.wartosc(rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_A, _DZIEN) == Decimal("225000")
    assert rejestr_regul.wartosc(rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_B, _DZIEN) == Decimal("150000")
    assert rejestr_regul.wartosc(rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C, _DZIEN) == Decimal("100000")
    assert rejestr_regul.wartosc(rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51, _DZIEN) == Decimal("0.25")
    regula = next(r for r in rejestr_regul.REGULY if r.klucz == rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_A)
    assert regula.zakres == rejestr_regul.ZAKRES_CIT
    assert "art. 16 ust. 1 pkt 4 lit. a ustawy o CIT" in regula.zrodlo


def test_kategoria_spalinowy_54gkm_to_b_i_50gkm_to_c() -> None:
    # Granica z przepisu: poniżej 50 g/km to lit. b, równo 50 g/km i wyżej to lit. c.
    assert podatki_cit.kategoria_limitu_samochodu("spalinowy", 49) == "b"
    assert podatki_cit.kategoria_limitu_samochodu("spalinowy", 50) == "c"


def test_spalinowy_bez_emisji_odmowa() -> None:
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit.kategoria_limitu_samochodu("spalinowy", None)
    assert blad.value.kod == "cit.samochod_bez_emisji"


def test_brak_napedu_odmowa() -> None:
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit.kategoria_limitu_samochodu(None, None)
    assert blad.value.kod == "cit.samochod_bez_napedu"


# ---------------------------------------------------------------------
# Odpis w księgach spółki: nkup w ewidencji różnic, w tej samej transakcji co dekret
# ---------------------------------------------------------------------


def test_odpis_spalinowy_wpisuje_nkup_z_podstawa(spolka) -> None:
    conn, okres_id = spolka
    # Stawka roczna 20 %, wartość 200 000 zł: rata luty 200 000 × 0,20 / 12 = 3 333,33 zł.
    # Koszt 3 333,33 × 0,5 = 1 666,665, zaokrąglone do grosza w górę: 1 666,67 zł.
    # Nkup 3 333,33 − 1 666,67 = 1 666,66 zł.
    srodek_id = _samochod(conn, wartosc="200000", stawka="0.20", naped="spalinowy", co2=120)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    nkupy = _nkupy(conn, okres_id)
    assert len(nkupy) == 1
    assert nkupy[0].kwota == Decimal("1666.66")
    assert nkupy[0].data_ujecia == _DZIEN_ODPISU
    assert "pkt 4" in nkupy[0].podstawa_prawna
    assert nkupy[0].dekret_id is not None


@pytest.mark.parametrize(
    ("data_przyjecia", "nkup"),
    [
        # Przed 1.01.2026 lit. c ma 150 000 zł: 140 000 zł mieści się w limicie, nkup zero.
        (date(2025, 12, 31), None),
        # Od 1.01.2026 lit. c ma 100 000 zł. Rata 140 000 × 0,20 / 12 = 2 333,33 zł,
        # udział 100 000 / 140 000, koszt 2 333,33 × 100 000 / 140 000 = 1 666,66 zł,
        # nkup 2 333,33 − 1 666,66 = 666,67 zł.
        (date(2026, 1, 1), Decimal("666.67")),
    ],
)
def test_limit_odpisu_lit_c_zalezy_od_daty_wprowadzenia(spolka, data_przyjecia: date, nkup: Decimal | None) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(
        conn, wartosc="140000", stawka="0.20", naped="spalinowy", co2=120, data_przyjecia=data_przyjecia
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    nkupy = _nkupy(conn, okres_id)
    if nkup is None:
        assert nkupy == []
    else:
        assert [n.kwota for n in nkupy] == [nkup]


def test_odpis_elektryczny_300k_nkup_z_limitu_225k(spolka) -> None:
    conn, okres_id = spolka
    # Wartość 300 000, stawka 20 %: rata 5 000,00 zł. Udział 225 000 / 300 000 = 0,75,
    # koszt 3 750,00 zł, nkup 1 250,00 zł.
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    nkupy = _nkupy(conn, okres_id)
    assert [n.kwota for n in nkupy] == [Decimal("1250.00")]


def test_samochod_ponizej_limitu_bez_nkup(spolka) -> None:
    conn, okres_id = spolka
    # Wartość 90 000 zł nie przekracza limitu 100 000 zł: udział 1, nkup zero, brak wiersza.
    srodek_id = _samochod(conn, wartosc="90000", stawka="0.20", naped="spalinowy", co2=120)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    assert _nkupy(conn, okres_id) == []


def test_odpis_bez_emisji_odmawia_i_nic_nie_zapisuje(spolka) -> None:
    conn, okres_id = spolka
    # Usługa wpisu nie przyjmie spalinowego bez emisji, więc stan „napęd bez emisji” powstaje
    # tylko w bazie sprzed zmiany: wpisujemy go wprost, żeby sprawdzić odmowę odpisu.
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    conn.execute("UPDATE srodek_trwaly SET naped_samochodu = 'spalinowy' WHERE id = ?", (srodek_id,))
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
        )
    assert blad.value.kod == "cit.samochod_bez_emisji"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0
    assert _nkupy(conn, okres_id) == []


def test_odpis_samochodu_bez_napedu_odmawia(spolka) -> None:
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
        )
    assert blad.value.kod == "cit.samochod_bez_napedu"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


def test_skladnik_nie_bedacy_samochodem_bez_nkup(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SERWER, wartosc="200000", stawka="0.20")
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    assert _nkupy(conn, okres_id) == []


# ---------------------------------------------------------------------
# Dane samochodu wpisywane przez człowieka
# ---------------------------------------------------------------------


def test_ustaw_dane_zapisuje_napedz_co2(spolka) -> None:
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane"), srodek_trwaly_id=srodek_id, emisja_co2=120, naped="spalinowy"
    )
    wiersz = conn.execute(
        "SELECT emisja_co2, naped_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert (wiersz[0], wiersz[1]) == (120, "spalinowy")


@pytest.mark.parametrize(
    ("kst", "naped", "co2", "kod"),
    [
        (_KST_SERWER, "spalinowy", 120, "ksiegi.nie_samochod"),
        (_KST_SAMOCHOD_OSOBOWY, "diesel", 120, "ksiegi.naped_samochodu"),
        (_KST_SAMOCHOD_OSOBOWY, "elektryczny", 0, "ksiegi.emisja_co2"),
        (_KST_SAMOCHOD_OSOBOWY, "spalinowy", -1, "ksiegi.emisja_co2"),
        (_KST_SAMOCHOD_OSOBOWY, "spalinowy", None, "cit.samochod_bez_emisji"),
    ],
)
def test_ustaw_dane_odmawia_bez_zapisu(spolka, kst: str, naped: str, co2: int | None, kod: str) -> None:
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=kst, wartosc="200000", stawka="0.20")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.ustaw_dane_samochodu(
            conn, kontekst=kontekst_testowy("dane"), srodek_trwaly_id=srodek_id,
            emisja_co2=co2, naped=naped,
        )
    assert blad.value.kod == kod
    wiersz = conn.execute(
        "SELECT emisja_co2, naped_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert (wiersz[0], wiersz[1]) == (None, None)


# ---------------------------------------------------------------------
# Leasing (pkt 49a) i używanie w użytku mieszanym (pkt 51)
# ---------------------------------------------------------------------


def test_leasing_kat_c_nkup_1500(spolka) -> None:
    # Wartość 200 000 zł, kategoria c (100 000 zł), spłata 3 000 zł. Udział 0,5.
    # Poza kosztem 3 000 × (1 − 0,5) = 1 500 zł. Ta sama liczba, co test kpir_srodki_metody_limity
    # dla kategorii c (2 500 zł kosztu z 4 000 zł opłaty).
    conn, okres_id = spolka
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("leasing"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="leasing", kwota=Decimal("4000"), opis="Leasing samochodu",
        naped="spalinowy", emisja_co2=120, wartosc_samochodu=Decimal("200000"),
        czesc_objeta_limitem=Decimal("3000"),
    )
    nkupy = _nkupy(conn, okres_id)
    assert [n.kwota for n in nkupy] == [Decimal("1500.00")]
    assert "pkt 49a" in nkupy[0].podstawa_prawna


def test_najem_cala_oplata_pod_limitem_elektryczny(spolka) -> None:
    # Najem elektrycznego za 250 000 zł, cała opłata 4 000 zł objęta limitem.
    # Kategoria a: udział 225 000 / 250 000 = 0,9. Poza kosztem 4 000 × 0,1 = 400 zł.
    conn, okres_id = spolka
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("najem"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="leasing", kwota=Decimal("4000"), opis="Najem samochodu elektrycznego",
        naped="elektryczny", wartosc_samochodu=Decimal("250000"),
        czesc_objeta_limitem=Decimal("4000"),
    )
    assert [n.kwota for n in _nkupy(conn, okres_id)] == [Decimal("400.00")]


def test_uzywanie_mieszane_25_procent(spolka) -> None:
    # Pkt 51: 25 % z 1 000 zł kosztów używania nie jest kosztem, nkup 250 zł.
    conn, okres_id = spolka
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("paliwo"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="uzywanie", kwota=Decimal("1000"), opis="Paliwo samochodu służbowego i prywatnego",
    )
    nkupy = _nkupy(conn, okres_id)
    assert [n.kwota for n in nkupy] == [Decimal("250.00")]
    assert "pkt 51" in nkupy[0].podstawa_prawna


def test_leasing_bez_danych_odmawia(spolka) -> None:
    conn, okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_nkup_samochodu(
            conn, kontekst=kontekst_testowy("leasing"), okres_id=okres_id, data_ujecia=_DZIEN,
            rodzaj="leasing", kwota=Decimal("4000"), opis="Leasing",
            naped="spalinowy", emisja_co2=120,
        )
    assert blad.value.kod == "cit.leasing_dane_niepelne"
    assert _nkupy(conn, okres_id) == []


def test_uzywanie_z_danymi_leasingu_odmawia(spolka) -> None:
    conn, okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_nkup_samochodu(
            conn, kontekst=kontekst_testowy("paliwo"), okres_id=okres_id, data_ujecia=_DZIEN,
            rodzaj="uzywanie", kwota=Decimal("1000"), opis="Paliwo", naped="spalinowy",
        )
    assert blad.value.kod == "cit.samochod_dane_zbedne"


def test_leasing_w_limicie_bez_nkup(spolka) -> None:
    # Wartość 90 000 zł poniżej limitu kat. c: udział 1, poza kosztem zero, nic do ujęcia.
    conn, okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_nkup_samochodu(
            conn, kontekst=kontekst_testowy("leasing"), okres_id=okres_id, data_ujecia=_DZIEN,
            rodzaj="leasing", kwota=Decimal("4000"), opis="Leasing",
            naped="spalinowy", emisja_co2=120, wartosc_samochodu=Decimal("90000"),
            czesc_objeta_limitem=Decimal("3000"),
        )
    assert blad.value.kod == "cit.samochod_bez_nkup"
    assert _nkupy(conn, okres_id) == []


def test_dochod_po_odpisie_ponad_limit_przy_roznych_stawkach(spolka) -> None:
    """Samochod 200 000 zł, 120 g/km (kat. c, limit 100 000 zł, udział 0,5), stawka podatkowa 20 %,
    bilansowa 10 %, odpis za luty 2027 zaksięgowany. Ręcznie:
    * rata bilansowa 200 000 × 0,10 / 12 = 1 666,67 zł, to koszt w księgach;
    * rata podatkowa 200 000 × 0,20 / 12 = 3 333,33 zł; po limicie koszt 3 333,33 × 0,5 = 1 666,665, zaokrąglone
      do grosza w górę: 1 666,67 zł; nkup 3 333,33 − 1 666,67 = 1 666,66 zł;
    * korekta amortyzacji (bilansowa − podatkowa) = 1 666,67 − 3 333,33 = −1 666,66 zł; nkup +1 666,66 zł
      i ta korekta znoszą się, więc w dochodzie zostaje koszt bilansowy;
    * przychód 10 000,00 zł, dochód = 10 000,00 − 1 666,67 = 8 333,33 zł (koszt podatkowy to odpis po limicie).
    Gdyby korekta brała koszt po limicie zamiast raty podatkowej, korekta wynosiłaby 0 i dochód wyszedłby 9 999,99 zł
    (+1 666,66 zł): tego test pilnuje, bo samo `_przyjmij` z równymi stawkami tego nie pokazuje."""
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="200000", stawka="0.20", naped="spalinowy", co2=120)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst_testowy("stawka bilansowa"), srodek_trwaly_id=srodek_id, stawka=Decimal("0.10")
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaz"),
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Sprzedaż testowa",
        pozycje=[
            uslugi_ksiegi.PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("10000.00")),
            uslugi_ksiegi.PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("10000.00")),
        ],
    )
    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=_KONIEC)
    assert dochod.dochod == Decimal("8333.33")


def test_korekta_cit_745_bez_odpowiedzi_odmawia_zamiast_kosztu_pelnego(spolka) -> None:
    """KŚT 745 bez kategorii i bez odpowiedzi o samochód osobowy: korekta CIT nie zgaduje kosztu podatkowego.

    Ręcznie: składnik 300 000 zł przyjęty 15.01.2026, stawka podatkowa 14 %, bilansowa 90 %. Rata bilansowa
    300 000 × 90 % / 12 = 22 500 zł, więc 13 pełnych rat i reszta 7 500 zł kończą plan w marcu 2027. Od kwietnia zostaje
    sama rata podatkowa 300 000 × 14 % / 12 = 3 500 zł i to jej koszt liczy korekta. NULL w odpowiedzi nie jest „nieosobowy”, więc koszt
    podatkowy nie może być pełny (3 500 zł) ani limitowany bez podstawy: korekta odmawia z kodem
    `podatki.cit_samochod_bez_odpowiedzi`. Przed poprawką korekta po prostu zwracała pełny koszt.
    """
    conn, okres_id = spolka
    # Wstawiony wprost, więc kategoria i odpowiedź są NULL, jak po migracji 0485.
    srodek_id = _przyjmij(
        conn, kst="745", wartosc="300000", stawka="0.14", data_przyjecia=date(2026, 1, 15),
        # 11 rat po 22 500 zł (0,90 × 300 000 / 12) za luty–grudzień 2026, zanim księgi się zaczynają.
        umorzenie="247500",
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst_testowy("stawka bilansowa"), srodek_trwaly_id=srodek_id, stawka=Decimal("0.90")
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit.korekty_amortyzacji(
            conn, okres=uslugi_cit.okres_po_id(conn, okres_id), na_dzien=_KONIEC
        )
    assert blad.value.kod == "podatki.cit_samochod_bez_odpowiedzi"
    # Spółka nie podaje lit. a–c, więc odmowa wskazuje napęd albo „nie_osobowy”, z wymaganym rokiem eksportu.
    assert f"ksiegi amortyzacja samochod --srodek {srodek_id} --naped" in str(blad.value)
    assert "--kategoria-samochodu nie_osobowy --rok-eksportu 2027`" in str(blad.value)


def test_odpis_745_bez_odpowiedzi_podaje_wykonalne_polecenia(spolka) -> None:
    """Odpis spółki od KŚT 745 bez odpowiedzi odmawia przed zapisem i podaje oba polecenia z wymaganymi opcjami."""
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.14")

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
        )
    assert blad.value.kod == "ksiegi.samochod_bez_odpowiedzi"
    assert f"ksiegi amortyzacja samochod --srodek {srodek_id} --naped" in str(blad.value)
    assert "--kategoria-samochodu nie_osobowy --rok-eksportu RRRR`" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_745_bez_odpowiedzi_ponizej_najnizszego_limitu_ksieguje_bez_nkup(spolka) -> None:
    # Wartość 60 000 zł nie przekracza najniższego limitu (lit. c, 100 000 zł): każda odpowiedź daje pełny koszt.
    # Rata 60 000 × 0,20 / 12 = 1 000 zł idzie w koszt w całości, nkup zero, odpis w księgach.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="60000", stawka="0.20")
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 1
    assert _nkupy(conn, okres_id) == []


def test_745_bez_odpowiedzi_powyzej_najnizszego_limitu_odmawia_bez_zapisu(spolka) -> None:
    # Wartość 300 000 zł przekracza 100 000 zł: bez odpowiedzi odpis odmawia i nic nie zapisuje.
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
        )
    assert blad.value.kod == "ksiegi.samochod_bez_odpowiedzi"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


def test_korekta_cit_745_bez_odpowiedzi_ponizej_limitu_daje_pelny_koszt(spolka) -> None:
    # Rata podatkowa 1 000 zł: przy wartości 60 000 zł (poniżej 100 000 zł) koszt pełny, bez odmowy.
    # Ta sama rata przy wartości 300 000 zł odmawia, bo limit obowiązuje, a odpowiedzi nie ma.
    conn, _ = spolka
    mala = _przyjmij(conn, kst="745", wartosc="60000", stawka="0.20")
    duza = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    conn.row_factory = sqlite3.Row
    rata = RataAmortyzacji(
        miesiac=_MIESIAC,
        kwota_bilansowa=Decimal("0"),
        kwota_podatkowa=Decimal("1000.00"),
        zaksiegowany=False,
        dekret_id=None,
    )
    skladnik_maly = conn.execute("SELECT * FROM srodek_trwaly WHERE id = ?", (mala,)).fetchone()
    skladnik_duzy = conn.execute("SELECT * FROM srodek_trwaly WHERE id = ?", (duza,)).fetchone()
    assert podatki_cit._koszt_podatkowy_raty(skladnik_maly, rata) == Decimal("1000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit._koszt_podatkowy_raty(skladnik_duzy, rata)
    assert blad.value.kod == "podatki.cit_samochod_bez_odpowiedzi"


# ---------------------------------------------------------------------
# Napęd podany po odpisach sprzed limitu (stan 0.1.0): zdanie, dziennik, ewidencja bez nowych wierszy
# ---------------------------------------------------------------------


def _ustaw_naped(conn: sqlite3.Connection, srodek_id: int, *, naped: str, co2: int | None = None) -> str | None:
    return uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=co2, naped=naped,
    )


def _zdejmij_naped_i_odpowiedz(conn: sqlite3.Connection, srodek_id: int) -> None:
    """Stan 0.1.0: napęd, emisja i odpowiedź o osobowy wracają do NULL, a odpisy zostają. 0.1.0 nie wpisywał napędu
    przed odpisem, więc taki stan robi się wprost w bazie."""
    conn.execute(
        "UPDATE srodek_trwaly SET naped_samochodu = NULL, emisja_co2 = NULL, samochod_osobowy = NULL WHERE id = ?",
        (srodek_id,),
    )
    conn.commit()


def _dane_po_ostatniego_ustawienia(conn: sqlite3.Connection) -> dict[str, object]:
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return json.loads(wiersz[0])


def test_naped_po_odpisach_sprzed_limitu_wymienia_miesiace_i_kwoty(spolka) -> None:
    # Stan 0.1.0: KŚT 745, 300 000 zł, stawka 20 %. Trzy odpisy (luty–kwiecień 2027) bez nkup, bo napędu nie było.
    # Ręcznie: rata 300 000 × 0,20 / 12 = 5 000 zł; udział 225 000 / 300 000 = 0,75; koszt 5 000 × 0,75 = 3 750 zł;
    # nkup 5 000 − 3 750 = 1 250 zł za miesiąc, 3 750 zł razem.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    assert _ustaw_naped(conn, srodek_id, naped="elektryczny") is None
    for miesiac in ("2027-02", "2027-03", "2027-04"):
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy(f"odpis {miesiac}"), srodek_trwaly_id=srodek_id, miesiac=miesiac
        )
    _zdejmij_naped_i_odpowiedz(conn, srodek_id)
    conn.execute("DELETE FROM roznica_podatkowa WHERE rodzaj = 'nkup'")
    conn.commit()
    wierszy_przed = conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0]

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    for miesiac in ("2027-02", "2027-03", "2027-04"):
        assert f"{miesiac} (1250,00 zł)" in zdanie
    assert "łącznie 3750,00 zł" in zdanie
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`" in zdanie
    dane_po = _dane_po_ostatniego_ustawienia(conn)
    assert [o["miesiac"] for o in dane_po["odpisy_ponad_limit"]] == ["2027-02", "2027-03", "2027-04"]
    assert [o["kwota"] for o in dane_po["odpisy_ponad_limit"]] == ["1250.00"] * 3
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == wierszy_przed
    assert _nkupy(conn, okres_id) == []


def test_miesiac_z_nkup_i_wystornowany_odpis_nie_trafiaja_na_liste(spolka) -> None:
    # Odpisy luty, marzec i kwiecień bez napędu nie istnieją; tu wszystkie trzy księgujemy z napędem, potem kwiecień
    # stornujemy (storno zdejmuje jego odpis i nkup). Stan 0.1.0 zostawia luty z nkup, a marzec bez nkup.
    # Na listę wchodzi tylko marzec: luty ma już nkup, kwiecień nie ma odpisu. Marzec: 1 250 zł (jak wyżej).
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    odpisy = {
        miesiac: uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy(f"odpis {miesiac}"), srodek_trwaly_id=srodek_id, miesiac=miesiac
        )
        for miesiac in ("2027-02", "2027-03", "2027-04")
    }
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu kwietnia"),
        dekret_id=odpisy["2027-04"].dekret_id,
        data_zaksiegowania=date(2027, 4, 30),
        opis="storno odpisu kwietnia",
    )
    _zdejmij_naped_i_odpowiedz(conn, srodek_id)
    conn.execute("DELETE FROM roznica_podatkowa WHERE dekret_id = ?", (odpisy["2027-03"].dekret_id,))
    conn.commit()

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert "2027-03 (1250,00 zł)" in zdanie
    assert "2027-02" not in zdanie
    assert "2027-04" not in zdanie
    assert "łącznie 1250,00 zł" in zdanie


def test_samochod_bez_odpisow_daje_none_i_pusta_liste_w_dzienniku(spolka) -> None:
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    assert _ustaw_naped(conn, srodek_id, naped="elektryczny") is None
    assert _dane_po_ostatniego_ustawienia(conn)["odpisy_ponad_limit"] == []


def test_nieosobowy_745_bez_odpisow_przechodzi_na_osobowy_z_dziennikiem(spolka) -> None:
    # Pomyłka „nie_osobowy” (0) przy KŚT 745 bez żadnego odpisu: napęd zmienia odpowiedź na 1, dziennik ma stan przed i po.
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    conn.execute("UPDATE srodek_trwaly SET samochod_osobowy = 0 WHERE id = ?", (srodek_id,))
    conn.commit()

    assert _ustaw_naped(conn, srodek_id, naped="elektryczny") is None

    assert tuple(
        conn.execute("SELECT samochod_osobowy, naped_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    ) == (1, "elektryczny")
    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert json.loads(przed)["samochod_osobowy"] == 0
    assert json.loads(po)["samochod_osobowy"] == 1


def test_nieosobowy_745_z_odpisem_odmawia_i_nic_nie_zmienia(spolka) -> None:
    # Odpis zaksięgowany przy odpowiedzi „nieosobowy” (bez limitu) zostaje w księgach: zmiana odpowiedzi odmawia.
    conn, _ = spolka
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20")
    conn.execute("UPDATE srodek_trwaly SET samochod_osobowy = 0 WHERE id = ?", (srodek_id,))
    conn.commit()
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    wpisow_przed = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu'"
    ).fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert blad.value.kod == "ksiegi.nieosobowy_z_odpisami"
    assert "Napęd dotyczy samochodu osobowego (KŚT 741 albo 745 z odpowiedzią osobowy). Składnik" in str(blad.value)
    assert tuple(
        conn.execute("SELECT samochod_osobowy, naped_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    ) == (0, None)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu'"
    ).fetchone()[0] == wpisow_przed


# ---------------------------------------------------------------------
# Odpisy z 2025 r. (bez reguł limitu w programie), okres zamknięty, polecenie z zdania przez CLI
# ---------------------------------------------------------------------

_START_2025 = date(2025, 1, 1)
#: Zakup 10.06.2025: rok przed 2026 r., więc klucz lit. c to dotychczasowe 150 000 zł (od 1.01.2026 w rejestrze).
_ZAKUP_2025 = date(2025, 6, 10)


@pytest.fixture
def spolka_2025(tmp_path: Path):
    """Spółka z okresami 2025 i 2026. Reguły limitu samochodu w programie zaczynają się 1.01.2026, więc 2025 to rok
    bez reguły. Zwraca (conn, plik konfiguracji, id okresu 2025, id okresu 2026)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START_2025,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_2025 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2025", data_od=_START_2025, data_do=date(2025, 12, 31)
    )
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START_2025)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START_2025)
    yield conn, wynik.plik_config, okres_2025, okres_2026
    conn.close()


def _odpis_przed_napedem(conn: sqlite3.Connection, srodek_id: int, miesiac: str) -> None:
    """Odpis w stanie sprzed napędu (wersja 0.1.0 nie znała limitu): rata bilansowa z dekretem, bez nkup.
    Te same funkcje i ta sama koperta co `zaksieguj_odpis_amortyzacyjny`, bez sprawdzania samochodu, bo
    ten stan jest wprost tym, co zostawia wersja bez napędu."""
    with operacja(conn, kontekst_testowy(f"odpis {miesiac} przed napędem")), transakcja(conn):
        ksiegi_amortyzacja.zaksieguj_odpis(conn, srodek_trwaly_id=srodek_id, miesiac=miesiac)


def _zamknij_okres_jako_pieczec(conn: sqlite3.Connection, okres_id: int, *, obowiazuje_od: date = _START_2025) -> None:
    """Pieczęć zamknięcia okresu, czyli wiersz `zamkniecie_okresu`, który zapisuje `zamknij_okres`. Pełne zamknięcie
    wymaga kompletnych ksiąg całego okresu, a te testy sprawdzają tylko skutek pieczęci dla ewidencji różnic."""
    polityka_id = uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka"),
        obowiazuje_od=obowiazuje_od,
        uchwala_data=date(2024, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    conn.execute(
        "INSERT INTO zamkniecie_okresu (okres_id, suma_kontrolna, wersja_regul, polityka_id, wynik_finansowy) "
        "VALUES (?, 'test', 'test', ?, '0')",
        (okres_id, polityka_id),
    )
    conn.commit()


def test_napęd_po_odpisach_z_2025_zapisuje_sie_i_wymienia_miesiace_bez_reguly(spolka_2025, monkeypatch) -> None:
    # KŚT 741 za 200 000 zł, stawka 20 %. Odpisy listopad i grudzień 2025 oraz styczeń 2026 księgowane bez napędu.
    # Styczeń 2026 (rata 200 000 × 0,20 / 12 = 3 333,33 zł): limit lit. c dla samochodu przyjętego przed 2026 r.
    # to 150 000 zł, udział 150 000 / 200 000 = 0,75, koszt 3 333,33 × 0,75 = 2 499,9975 zł, zaokrąglone do grosza:
    # 2 500,00 zł, nkup 3 333,33 − 2 500,00 = 833,33 zł. Za 2025 r. reguły w programie nie ma: bez kwoty, tylko wymienione.
    conn, _, _, okres_2026 = spolka_2025
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2026, 6, 1))
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    for miesiac in ("2025-11", "2025-12", "2026-01"):
        _odpis_przed_napedem(conn, srodek_id, miesiac)

    zdanie = _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)

    assert tuple(
        conn.execute("SELECT naped_samochodu, emisja_co2 FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    ) == ("spalinowy", 120)
    assert zdanie is not None
    assert "Za 2025-11, 2025-12 program nie ma limitu samochodu osobowego" in zdanie
    assert "Jeżeli wartość samochodu przekracza limit z tamtego okresu" in zdanie
    assert "2026-01 (833,33 zł)" in zdanie
    assert "2025-11 (" not in zdanie and "2025-12 (" not in zdanie
    dane_po = _dane_po_ostatniego_ustawienia(conn)
    assert dane_po["miesiace_bez_reguly"] == ["2025-11", "2025-12"]
    assert [(o["miesiac"], o["kwota"]) for o in dane_po["odpisy_ponad_limit"]] == [("2026-01", "833.33")]
    assert _nkupy(conn, okres_2026) == []


def test_zamkniety_okres_przyjmuje_nkup_do_zlozenia_cit8(spolka_2025) -> None:
    # Ten sam samochód, odpis styczeń 2026 (833,33 zł, jak wyżej), okres 2026 zamknięty pieczięcią, CIT-8 za 2026
    # jeszcze nie złożony: pieczięć nie blokuje nkup z limitu, więc naprawa go zapisuje. Po złożeniu CIT-8 ten sam
    # nkup odmawia kodem `cit_roznica_po_cit8`, a naprawa nie ma już czego zatwierdzić.
    conn, _, _, okres_2026 = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2026-01")
    _zamknij_okres_jako_pieczec(conn, okres_2026)

    _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)
    podglad = _podglad_naprawy(conn, srodek_id)
    assert [o.miesiac for o in podglad.naprawy] == ["2026-01"]
    _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    # Naprawa zapisuje nkup 833,33 zł, czyli tyle, ile wynosi różnica z limitu za styczeń (ta sama kwota w zdaniu).
    assert [n.kwota for n in _nkupy(conn, okres_2026)] == [Decimal("833.33")]

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    # Po złożeniu CIT-8 nkup zgadza się już z limitem, więc odpisu nie ma na liście naprawy ani na liście
    # „zamknięte przez CIT-8”: podgląd jest pusty, a zatwierdzenie nie ma czego zapisać.
    po_zlozeniu = _podglad_naprawy(conn, srodek_id)
    assert po_zlozeniu.naprawy == ()
    assert po_zlozeniu.zlozony_cit8 == ()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta po złożeniu CIT-8"),
            okres_id=okres_2026,
            data_ujecia=date(2026, 1, 31),
            rodzaj="nkup",
            kwota=Decimal("833.33"),
            opis="Odpis 2026-01 powyżej limitu samochodu osobowego",
            podstawa_prawna=PODSTAWA_NKUP_LIMIT_ODPISU,
        )
    assert blad.value.kod == "podatki.cit_roznica_po_cit8"
    assert [n.kwota for n in _nkupy(conn, okres_2026)] == [Decimal("833.33")]


def test_zdanie_po_koncu_okresu_dopisuje_wskazowke_o_korekcie_cit8(spolka_2025, monkeypatch) -> None:
    conn, _, _, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2026-01")
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2026, 6, 1))
    przed_koncem = _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    po_koncu = _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)

    polecenie = f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`"
    assert przed_koncem is not None and polecenie in przed_koncem
    assert "jeżeli CIT-8" not in przed_koncem
    assert po_koncu is not None and polecenie in po_koncu
    assert "Okres obrotowy „2026” (do 31.12.2026) już się skończył: jeżeli CIT-8 za ten rok jest już złożony, złóż jego korektę." in po_koncu


def test_odpis_i_korekta_cit_za_2025_z_napedem_odmawiaja_przed_zapisem(spolka_2025) -> None:
    # Samochód z napędem, ale za 2025 r. bez reguły: program nie liczy limitu, więc odpis i korekta CIT odmawiają.
    conn, _, _, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis 2025"), srodek_trwaly_id=srodek_id, miesiac="2025-11"
        )
    assert blad.value.kod == "ksiegi.limit_bez_reguly"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0

    conn.row_factory = sqlite3.Row
    skladnik = conn.execute("SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    rata = RataAmortyzacji(
        miesiac="2025-11", kwota_bilansowa=Decimal("0"), kwota_podatkowa=Decimal("3333.33"),
        zaksiegowany=False, dekret_id=None,
    )
    with pytest.raises(NieprawidloweDaneError) as blad_cit:
        podatki_cit._koszt_podatkowy_raty(skladnik, rata)
    assert blad_cit.value.kod == "podatki.cit_limit_bez_reguly"


def test_745_bez_odpowiedzi_w_2025_odmawia_jak_przed_regula(spolka_2025) -> None:
    # KŚT 745 bez odpowiedzi w 2025 r.: nie wiadomo, czy limit obowiązuje, a reguły na ten rok nie ma, więc odmowa
    # z podpowiedzią (odpis i korekta CIT), a nie `podatki.brak_reguly`.
    conn, _, _, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst="745", wartosc="300000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis 2025"), srodek_trwaly_id=srodek_id, miesiac="2025-11"
        )
    assert blad.value.kod == "ksiegi.samochod_bez_odpowiedzi"
    assert f"ksiegi amortyzacja samochod --srodek {srodek_id} --naped" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0

    conn.row_factory = sqlite3.Row
    skladnik = conn.execute("SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    rata = RataAmortyzacji(
        miesiac="2025-11", kwota_bilansowa=Decimal("0"), kwota_podatkowa=Decimal("5000.00"),
        zaksiegowany=False, dekret_id=None,
    )
    with pytest.raises(NieprawidloweDaneError) as blad_cit:
        podatki_cit._koszt_podatkowy_raty(skladnik, rata)
    assert blad_cit.value.kod == "podatki.cit_samochod_bez_odpowiedzi"


@pytest.mark.parametrize(
    ("data_przyjecia", "wartosc", "miesiac"),
    [
        # Najniższy limit od 1.01.2026 to 100 000 zł (lit. c): wartość równa limitowi nie przekracza go.
        (date(2026, 1, 15), "100000", "2026-02"),
        # Samochód przyjęty w 2025 r. ma 150 000 zł do odpisu w 2026 r.: wartość równa limitowi też przechodzi.
        (_ZAKUP_2025, "150000", "2026-01"),
    ],
)
def test_745_bez_odpowiedzi_rowna_limitowi_ksieguje_bez_nkup(spolka_2025, data_przyjecia: date, wartosc: str, miesiac: str) -> None:
    conn, _, _, okres_2026 = spolka_2025
    srodek_id = _przyjmij(conn, kst="745", wartosc=wartosc, stawka="0.20", data_przyjecia=data_przyjecia)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek_id, miesiac=miesiac
    )
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 1
    assert _nkupy(conn, okres_2026) == []


def test_polecenie_z_zdania_dopisuje_nkup_i_ponowny_zapis_napedu_nie_ma_co_wymienic(spolka_2025, capsys) -> None:
    # KŚT 741 za 200 000 zł przyjęty 15.01.2026, stawka 20 %, odpis luty 2026 (rata 3 333,33 zł) bez napędu.
    # Limit lit. c od 2026 r. to 100 000 zł, udział 100 000 / 200 000 = 0,5, koszt 3 333,33 × 0,5 = 1 666,665 zł,
    # zaokrąglone do grosza: 1 666,67 zł, nkup 3 333,33 − 1 666,67 = 1 666,66 zł.
    conn, plik_config, _, okres_2026 = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=date(2026, 1, 15))
    _odpis_przed_napedem(conn, srodek_id, "2026-02")

    zdanie = _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)

    assert zdanie is not None and "2026-02 (1666,66 zł)" in zdanie
    komendy = [k for k in re.findall(r"`([^`]+)`", zdanie) if k.startswith("ksiegi amortyzacja limit-samochodu")]
    assert len(komendy) == 1
    # Polecenie ze zdania pokazuje tylko podgląd z kodem i niczego nie zapisuje.
    assert main(["--config", str(plik_config), *shlex.split(komendy[0])]) == 0
    assert _nkupy(conn, okres_2026) == []
    kod_podgladu = re.search(r"--zatwierdz ([0-9a-f]{12})", capsys.readouterr().out)
    assert kod_podgladu is not None
    assert main(["--config", str(plik_config), *shlex.split(komendy[0]), "--zatwierdz", kod_podgladu.group(1)]) == 0

    nkupy = _nkupy(conn, okres_2026)
    dekret_odpisu = conn.execute(
        "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0]
    assert [(n.kwota, n.dekret_id, n.podstawa_prawna) for n in nkupy] == [
        (Decimal("1666.66"), dekret_odpisu, PODSTAWA_NKUP_LIMIT_ODPISU)
    ]
    assert _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120) is None


def test_odpis_juz_zaksiegowany_za_miesiac_bez_reguly_dostaje_odmowe_o_ksiegach(spolka_2025) -> None:
    # Odpis listopada 2025 zaksięgowany przed napędem (stan 0.1.0). Ponowne zaksięgowanie tego miesiąca ma dostać
    # odmowę o odpisie już w księgach, a nie `ksiegi.limit_bez_reguly`: reguła w programie zaczyna się od 2026 r.,
    # więc nie to jest tu przyczyną, a odpis jest już w ewidencji.
    conn, _, _, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2025-11")
    _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst_testowy("odpis 2025-11 ponownie"), srodek_trwaly_id=srodek_id, miesiac="2025-11"
        )
    assert blad.value.kod == "ksiegi.odpis_juz_zaksiegowany"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 1


# ---------------------------------------------------------------------
# Numer dekretu wpisany ręcznie: każda odmowa zostawia zero nowych wierszy, a dekret odpisu jest prawidłowy tylko,
# gdy istnieje, nie jest stornem ani stornowany, leży w wybranym okresie i nie ma już takiego nkup.
# ---------------------------------------------------------------------


def _liczba_roznic(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0]


def _dekret_odpisu(conn: sqlite3.Connection, srodek_id: int) -> int:
    return conn.execute("SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)).fetchone()[0]


def _reczna_korekta(
    tmp_path: Path,
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    dekret_id: int | None,
    rodzaj: str = "nkup",
    data: str = "2027-02-28",
    podstawa: str = PODSTAWA_NKUP_LIMIT_ODPISU,
    kwota: str = "833,33",
    inny_koszt: bool = False,
    dra: str = "",
    opis: str = "Ręczna korekta odpisu",
) -> int:
    """Wywołanie ręcznej korekty tą samą funkcją, którą wołają CLI, okno i strona (`polecenia.dodaj_roznice_cit`)."""
    cfg = core_config.wczytaj(sciezka_config=tmp_path / "spolka" / "config.toml")
    return polecenia.dodaj_roznice_cit(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ręczna"),
        okres_obrotowy_id=okres_id,
        data_tekst=data,
        rodzaj=rodzaj,
        kwota_tekst=kwota,
        opis=opis,
        podstawa_prawna=podstawa,
        dra=dra,
        dzisiaj=date(2027, 6, 10),
        dekret_id=dekret_id,
        inny_koszt_niz_limit_samochodu=inny_koszt,
    )


def test_reczna_korekta_z_nieistniejacym_dekretem_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=999999)
    assert blad.value.kod == "cit.roznica"
    assert "Nie ma dekretu o numerze 999999" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_reczna_korekta_na_stornowanym_dekrecie_i_na_stornie_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    # Odpis lutego, potem storno odpisu: dekret odpisu staje się stornowany, a dekret storna jest stornem.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    storno_id = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    for zly in (dekret_id, storno_id):
        with pytest.raises(NieprawidloweDaneError) as blad:
            _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=zly)
        assert blad.value.kod == "cit.roznica"
    assert "stornowany albo sam jest stornem" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_reczna_korekta_z_dekretem_z_innego_okresu_odmawia_bez_wiersza(spolka_2025, tmp_path) -> None:
    # Odpis listopada 2025 należy do okresu „2025”, a korekta jest wybrana w okresie „2026”.
    conn, _, _, okres_2026 = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2025-11")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_2026, dekret_id=_dekret_odpisu(conn, srodek_id), data="2026-01-31"
        )
    assert blad.value.kod == "cit.roznica"
    assert "innego okresu obrotowego" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_reczna_korekta_innego_rodzaju_z_numerem_dekretu_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id),
            rodzaj="koszt_podatkowy_spoza_ksiag", podstawa="podstawa testowa",
        )
    assert blad.value.kod == "cit.roznica"
    assert "wyłącznie rodzaju nkup" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_reczna_korekta_drugi_nkup_z_limitu_na_tym_samym_dekrecie_odmawia(spolka, tmp_path) -> None:
    # Pierwszy ręczny nkup z podstawą limitu odpisu wchodzi (833,33 zł, jeden wiersz). Drugi na ten sam dekret i z tą
    # samą podstawą odmawia: dodałby tę samą kwotę do dochodu drugi raz, więc licznik zostaje na jednym wierszu.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    assert _liczba_roznic(conn) == 1
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    assert blad.value.kod == "cit.roznica"
    assert "już nkup z limitu odpisu" in str(blad.value)
    assert _liczba_roznic(conn) == 1


#: Podstawa wpisana innymi słowami, ale na ten sam odpis samochodu: program jej nie zna jako limitu odpisu.
_PODSTAWA_INNA = "podstawa testowa: nkup od odpisu samochodu, zapisany innymi słowami"
#: Inny tytuł kosztu, który nie ma nic wspólnego z samochodem: mandat wpisany bez numeru dekretu.
_PODSTAWA_MANDAT = "art. 16 ust. 1 pkt 18 ustawy o CIT"
_OPIS_MANDATU = "Mandat zapłacony z firmowego konta"


def test_drugi_nkup_z_inna_podstawa_na_dekrecie_odpisu_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    # Pierwszy nkup z podstawą limitu wchodzi. Drugi na ten sam dekret odpisu, z inną podstawą, odmawia: dekret
    # odpisu samochodu przyjmuje jeden nkup, więc nowy wiersz podwoiłby koszt ponad limit. Liczba wierszy zostaje.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    assert _liczba_roznic(conn) == 1
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA)
    assert blad.value.kod == "cit.roznica"
    assert "ma już nkup z limitu odpisu" in str(blad.value)
    assert _liczba_roznic(conn) == 1
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("833.33")]


def test_pierwszy_nkup_z_inna_podstawa_na_dekrecie_odpisu_przechodzi(spolka, tmp_path) -> None:
    # Uprawniony wpis: dekret odpisu bez żadnego nkup przyjmuje nkup z inną podstawą. Drugi, z podstawą limitu,
    # odmawia, bo dekret już ma nkup, i liczba wierszy zostaje na jednym.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA)
    assert _liczba_roznic(conn) == 1
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    assert blad.value.kod == "cit.roznica"
    assert "ma już nkup z innym tytułem" in str(blad.value)
    assert _liczba_roznic(conn) == 1


def test_nkup_z_inna_podstawa_bez_numeru_dekretu_nie_jest_blokowany(spolka, tmp_path) -> None:
    # Prawdziwy, inny koszt nie wiąże się z odpisem: wpisany bez numeru dekretu wchodzi obok nkup z limitu.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        kwota="200,00", inny_koszt=True,
    )
    assert _liczba_roznic(conn) == 2


def test_napęd_po_zmianie_pokazuje_roznice_nkup_zamiast_zgadzac_sie_z_dawna_kwota(spolka) -> None:
    # Elektryczny 300 000 zł: odpis lutego 5 000 zł, koszt 3 750 zł, nkup z limitu 1 250 zł (ksiegowany automatycznie).
    # Zmiana na spalinowy 120 g/km: limit lit. c 100 000 zł, koszt 1 666,67 zł, nkup 3 333,33 zł. Stary nkup nie
    # zgadza się z nowym napędem, więc zdanie ma go wymienić. Wcześniej miesiąc z nkup był pomijany po cichu.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis lutego"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00")]
    zdanie = uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=120, naped="spalinowy",
    )
    assert zdanie is not None
    assert "1250,00" in zdanie
    assert "2027-02 (3333,33 zł)" in zdanie
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`" in zdanie
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00")]


def test_wpis_z_inna_podstawa_na_dekrecie_odpisu_trzeba_usunac_zanim_dopisze_sie_limit(spolka, tmp_path) -> None:
    # Odpis lutego bez napędu, potem ręczny wpis z inną podstawą na tym dekrecie (833,33 zł). Po podaniu napędu
    # elektrycznego 300 000 zł limit daje nkup 1 250 zł. Dekret przyjmuje jeden nkup, więc zdanie każe usunąć wpis
    # z innym tytułem i dopisać limit z numerem dekretu, a dopiero potem inny tytuł wpisać bez numeru.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA)
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]
    zdanie = uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    assert zdanie is not None
    assert f"`cit roznica usun --id {wpis_id}`" in zdanie
    assert "--kwota 1250,00 --dekret " in zdanie
    assert "ponownie bez numeru dekretu" in zdanie
    assert _liczba_roznic(conn) == 1
    # Po usunięciu polecenie z zdania przechodzi, a inny tytuł bez numeru dekretu też wchodzi.
    uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usuniecie"), roznica_id=wpis_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, kwota="1250,00")
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00")]
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        kwota="200,00", inny_koszt=True,
    )
    assert _liczba_roznic(conn) == 2


def test_w_ryczalcie_odpis_z_nadwyzka_nie_wymienia_nkup_do_dopisania(spolka) -> None:
    # Spółka na ryczałcie od 1.01.2027: nkup z limitu nie zmienia podatku, więc przegląd nie wypisuje poleceń dla odpisu
    # z nadwyżką ponad limit. Ryczałt liczy podatek inaczej, a program nie dopisuje tu ewidencji różnic.
    conn, _okres_id = spolka
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT ryczalt"),
        obowiazuje_od=_START,
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała ZW nr 4/2027 — wybór ryczałtu od dochodów spółek",
    )
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    zdanie = uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    assert zdanie is None
    assert _liczba_roznic(conn) == 0


def test_zamkniety_okres_z_limitem_rownym_naleznej_nie_kaze_korygowac(spolka, tmp_path) -> None:
    # Odpis lutego bez napędu, ręczny nkup z limitu 1 250 zł przed zamknięciem. Napęd elektryczny 300 000 zł daje
    # należne 1 250 zł, a wpis już tyle ma: zamkniętego okresu nie ma czego korygować, więc zdania nie ma.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="1250,00")
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    assert _ustaw_naped(conn, srodek_id, naped="elektryczny") is None
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00")]


def test_zamkniety_okres_z_innym_tytulem_200_przy_naleznym_1250_brakuje_limitu_i_wymienia_wpis(spolka, tmp_path) -> None:
    # Ręczny nkup 200 zł z innym tytułem na dekrecie odpisu, potem zamknięcie. Należne 1 250 zł. Jeżeli 200 zł to ten sam
    # limit, brakuje 1 050 zł; jeśli to inny koszt, z limitu brakuje 1 250 zł. Bez poleceń, bo okres jest zamknięty.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), podstawa=_PODSTAWA_INNA, kwota="200,00"
    )
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert "Według napędu z limitu powinno być 1250,00 zł." in zdanie
    assert f"z innego tytułu 200,00 zł (wiersz nr {wpis_id})" in zdanie
    assert "Jeżeli to ten sam limit zapisany innymi słowami, z limitu jest 200,00 zł: brakuje 1050,00 zł." in zdanie
    assert "Jeżeli to inny koszt, z limitu jest 0,00 zł: brakuje 1250,00 zł." in zdanie
    assert "Różnicę poprawia się poza programem" in zdanie
    assert "`cit roznica" not in zdanie
    assert _liczba_roznic(conn) == 1


def test_zamkniety_okres_z_innym_tytulem_rownym_naleznej_pokazuje_obie_drogi(spolka, tmp_path) -> None:
    # Inny tytuł 1 250 zł równa się należnej. Jeśli to ten sam limit, ewidencja jest dobra; jeśli inny koszt, z limitu brakuje 1 250 zł.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), podstawa=_PODSTAWA_INNA, kwota="1250,00"
    )
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert "z limitu jest 1250,00 zł: zgadza się." in zdanie
    assert "Jeżeli to inny koszt, z limitu jest 0,00 zł: brakuje 1250,00 zł." in zdanie
    assert "CIT-8" in zdanie


def test_zamkniety_okres_naleznie_zero_przy_wpisie_z_limitu_pokazuje_nadwyzke(spolka, tmp_path) -> None:
    # Odpis lutego na samochodzie 200 000 zł: elektryczny z limitem 225 000 zł daje należne 0 zł. Ręczny limit 1 250 zł
    # na dekrecie jest więc za dużo: zdanie mówi o nadwyżce, a nie o brakującej kwocie.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="1250,00")
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert "Według napędu z limitu powinno być 0,00 zł, a w ewidencji z limitu jest 1250,00 zł: jest o 1250,00 zł za dużo." in zdanie
    assert "brakuje" not in zdanie
    assert "Różnicę poprawia się poza programem" in zdanie


def test_otwarty_okres_inny_tytul_rowny_naleznej_pokazuje_obie_drogi(spolka, tmp_path) -> None:
    # Inny tytuł 1 250 zł równa się należnej. Ten sam limit: nic nie zmieniaj. Inny koszt: usuń wpis, wpisz go bez numeru
    # dekretu, a limit dopisz z numerem.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), podstawa=_PODSTAWA_INNA, kwota="1250,00"
    )
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert f"z innego tytułu 1250,00 zł (wiersz nr {wpis_id})" in zdanie
    assert "Jeżeli to ten sam limit zapisany innymi słowami w kwocie 1250,00 zł, nic nie zmieniaj." in zdanie
    assert (
        f"Jeżeli to inny koszt, usuń je poleceniami `cit roznica usun --id {wpis_id}`, wpisz inny koszt 1250,00 zł "
        f"ponownie bez numeru dekretu, {TEKST_POTWIERDZENIA_INNEGO_KOSZTU}, potem dopisz 1250,00 zł z limitu:"
    ) in zdanie
    assert "--kwota 1250,00 --dekret " in zdanie
    assert _liczba_roznic(conn) == 1


def test_otwarty_okres_naleznie_zero_przy_wpisie_z_limitu_tylko_usuwa(spolka, tmp_path) -> None:
    # Limit 1 250 zł na dekrecie odpisu samochodu 200 000 zł, który wg elektrycznego z limitem 225 000 zł należy się w zerze.
    # Program tylko każe usunąć wpis, bez dopisywania.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="1250,00")

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`" in zdanie
    assert "2027-02 (0,00 zł)" in zdanie
    assert "W oknie i na stronie: usuń wiersz nr " in zdanie
    assert "`cit roznica" not in zdanie
    assert _liczba_roznic(conn) == 1


def test_ponowny_zapis_napedu_po_poprawce_usun_dodaj_nic_nie_zglasza(spolka, tmp_path) -> None:
    # Inny tytuł 200 zł na dekrecie, należne 1 250 zł. Zdanie każe usunąć wpis i dopisać limit. Po usunięciu i dopisaniu
    # limitu ponowny zapis tego samego napędu nie ma nic do zgłoszenia, bo na dekrecie jest dokładnie 1 250 zł z limitu.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA, kwota="200,00")
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]
    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert f"`cit roznica usun --id {wpis_id}`" in zdanie
    assert "--kwota 1250,00 --dekret " in zdanie

    uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usuniecie wpisu z innym tytulem"), roznica_id=wpis_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, kwota="1250,00")

    assert _ustaw_naped(conn, srodek_id, naped="elektryczny") is None
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00")]
    assert _liczba_roznic(conn) == 1


def test_drugi_nkup_inny_tytul_przy_limicie_mowi_limitu_nie_wpisuj_drugi_raz(spolka, tmp_path) -> None:
    # Limit z napędu już jest na dekrecie. Inny tytuł z numerem dekretu odmawia i mówi, że limitu nie wpisuje się drugi raz.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis lutego"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    dekret_id = _dekret_odpisu(conn, srodek_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA, kwota="200,00")
    assert blad.value.kod == "cit.roznica"
    assert "Limitu nie wpisuj drugi raz" in str(blad.value)
    assert "usuń wiersz" not in str(blad.value)
    assert _liczba_roznic(conn) == 1


def test_limit_przy_innym_tytule_na_dekrecie_mowi_usun_wpisz_bez_numeru_i_dopisz_limit(spolka, tmp_path) -> None:
    # Inny tytuł 200 zł już na dekrecie. Limit z numerem dekretu odmawia i podaje kolejność: usuń wiersz, wpisz go
    # ponownie bez numeru dekretu, potem dopisz limit z numerem.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id, podstawa=_PODSTAWA_INNA, kwota="200,00")
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekret_id)
    assert blad.value.kod == "cit.roznica"
    assert f"Jeżeli wiersz nr {wpis_id} to ten sam limit zapisany innymi słowami, usuń go (`cit roznica usun --id {wpis_id}`) i wpisz limit tylko raz, z numerem dekretu." in str(blad.value)
    assert "Jeżeli to inny koszt, po usunięciu" in str(blad.value)
    assert "ponownie bez numeru dekretu" in str(blad.value)
    assert _liczba_roznic(conn) == 1


def _wpis_bez_kontroli_dekretu(
    conn: sqlite3.Connection, *, okres_id: int, dekret_id: int, kwota: str, podstawa: str, data: str = "2027-02-28"
) -> int:
    """Nkup na dekrecie odpisu zapisany wprost. `uslugi.cit.zapisz_roznice` nie sprawdza dekretu, więc test odtwarza stan
    sprzed blokady drugiego nkup, który zostawiała wcześniejsza wersja programu."""
    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("nkup na dekrecie bez kontroli"),
        okres_id=okres_id,
        data_ujecia=date.fromisoformat(data),
        rodzaj="nkup",
        kwota=Decimal(kwota),
        opis="Nkup na dekrecie odpisu",
        podstawa_prawna=podstawa,
        dekret_id=dekret_id,
    )
    return conn.execute("SELECT MAX(id) FROM roznica_podatkowa").fetchone()[0]


@pytest.mark.parametrize(
    ("kwota_limitu", "kwota_innego", "tekst_limitu", "tekst_innego"),
    [("500", "1250", "500,00", "1250,00"), ("1000", "250", "1000,00", "250,00")],
)
def test_otwarty_okres_limit_i_inny_tytul_podaje_osobno_obie_kwoty(
    spolka, kwota_limitu: str, kwota_innego: str, tekst_limitu: str, tekst_innego: str
) -> None:
    # Ręcznie: 300 000 zł, 20 %: rata 5 000,00 zł. Elektryczny, limit 225 000 zł: udział 0,75, koszt 3 750,00 zł, nkup 1 250,00 zł.
    # Na dekrecie są dwa wpisy: z limitu i z innego tytułu. Żadna suma nie daje należnej, więc zdanie rozdziela oba.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    limit_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota=kwota_limitu, podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    inne_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota=kwota_innego, podstawa=_PODSTAWA_INNA
    )

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert f"z limitu {tekst_limitu} zł (wiersz nr {limit_id}), z innego tytułu {tekst_innego} zł (wiersz nr {inne_id})" in zdanie
    assert "Według napędu z limitu powinno być 1250,00 zł." in zdanie
    assert (
        f"Jeżeli to ten sam limit zapisany innymi słowami, usuń je poleceniami `cit roznica usun --id {limit_id}`, "
        f"`cit roznica usun --id {inne_id}`, potem dopisz 1250,00 zł z limitu:"
    ) in zdanie
    assert (
        f"Jeżeli to inny koszt, usuń je poleceniami `cit roznica usun --id {limit_id}`, "
        f"`cit roznica usun --id {inne_id}`, wpisz inny koszt {tekst_innego} zł ponownie bez numeru dekretu, "
        f"{TEKST_POTWIERDZENIA_INNEGO_KOSZTU}, potem dopisz 1250,00 zł z limitu:"
    ) in zdanie
    assert "--kwota 1250,00 --dekret " in zdanie
    assert _liczba_roznic(conn) == 2


@pytest.mark.parametrize(
    ("kwota_limitu", "kwota_innego", "tekst_limitu", "tekst_innego", "suma", "zdanie_sumy", "zdanie_limitu"),
    [
        # 500 + 1 250 = 1 750 przy należnej 1 250: za dużo o 500. Sam limit 500: brakuje 750.
        ("500", "1250", "500,00", "1250,00", "1750,00", "jest o 500,00 zł za dużo", "brakuje 750,00 zł"),
        # 1 000 + 250 = 1 250 przy należnej 1 250: zgadza się. Sam limit 1 000: brakuje 250.
        ("1000", "250", "1000,00", "250,00", "1250,00", "zgadza się", "brakuje 250,00 zł"),
        # 1 250 + 200 = 1 450 przy należnej 1 250: za dużo o 200. Sam limit 1 250: zgadza się.
        ("1250", "200", "1250,00", "200,00", "1450,00", "jest o 200,00 zł za dużo", "zgadza się"),
    ],
)
def test_zamkniety_okres_limit_i_inny_tytul_pokazuje_obie_drogi(
    spolka,
    kwota_limitu: str,
    kwota_innego: str,
    tekst_limitu: str,
    tekst_innego: str,
    suma: str,
    zdanie_sumy: str,
    zdanie_limitu: str,
) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota=kwota_limitu, podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    inne_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota=kwota_innego, podstawa=_PODSTAWA_INNA
    )
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert f"Sprawdź wiersz nr {inne_id}." in zdanie
    assert f"Jeżeli to ten sam limit zapisany innymi słowami, z limitu jest {suma} zł: {zdanie_sumy}." in zdanie
    assert f"Jeżeli to inny koszt, z limitu jest {tekst_limitu} zł: {zdanie_limitu}." in zdanie
    assert "Różnicę poprawia się poza programem" in zdanie
    assert "CIT-8" in zdanie
    assert _liczba_roznic(conn) == 2


def test_otwarty_okres_limit_rowny_naleznej_inny_tytul_tylko_do_sprawdzenia(spolka) -> None:
    # Limit 1 250 zł już jest w kwocie należnej, obok wpis z innym tytułem 200 zł. Jeżeli 200 zł to ten sam limit zapisany
    # innymi słowami, trzeba go usunąć. Jeżeli to inny koszt, zostaje: dochód 1 250 + 200 jest poprawny.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    limit_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="1250", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    inne_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="200", podstawa=_PODSTAWA_INNA
    )

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert f"z limitu 1250,00 zł (wiersz nr {limit_id}), z innego tytułu 200,00 zł (wiersz nr {inne_id})" in zdanie
    assert f"Sprawdź wiersz nr {inne_id}." in zdanie
    assert (
        f"Jeżeli to ten sam limit zapisany innymi słowami, usuń je poleceniami `cit roznica usun --id {inne_id}`. "
        "Jeżeli to inny koszt, nic nie zmieniaj."
    ) in zdanie
    assert "`cit roznica dodaj" not in zdanie
    assert _liczba_roznic(conn) == 2


def test_naleznie_zero_z_innym_tytulem_w_okresie_otwartym_pyta_czy_to_limit(spolka) -> None:
    # Odpis 200 000 zł: rata 3 333,33 zł, elektryczny z limitem 225 000 zł, więc należne 0,00 zł. Wpis z innym tytułem 200 zł.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    inne_id = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="200", podstawa=_PODSTAWA_INNA
    )

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert "Według napędu z limitu powinno być 0,00 zł." in zdanie
    assert f"z limitu 0,00 zł, z innego tytułu 200,00 zł (wiersz nr {inne_id})" in zdanie
    assert (
        f"Jeżeli to ten sam limit zapisany innymi słowami, usuń je poleceniami `cit roznica usun --id {inne_id}`. "
        "Jeżeli to inny koszt, nic nie zmieniaj."
    ) in zdanie
    assert "`cit roznica dodaj" not in zdanie
    assert _liczba_roznic(conn) == 1


def test_naleznie_zero_z_innym_tytulem_w_okresie_zamknietym_pokazuje_obie_drogi(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="200", podstawa=_PODSTAWA_INNA
    )
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")

    assert zdanie is not None
    assert "Jeżeli to ten sam limit zapisany innymi słowami, z limitu jest 200,00 zł: jest o 200,00 zł za dużo." in zdanie
    assert "Jeżeli to inny koszt, z limitu jest 0,00 zł: zgadza się." in zdanie
    assert "Różnicę poprawia się poza programem" in zdanie


def test_miesiac_bez_reguly_z_samym_innym_tytulem_zostaje_na_liscie(spolka_2025) -> None:
    # Odpis listopada 2025 bez napędu, na dekrecie tylko nkup z innym tytułem 200 zł. Za 2025 program nie ma limitu, więc
    # miesiąc ma trafić na listę. Odpis grudnia 2025 ma wpis z limitem 100 zł: ten miesiąc na listę nie trafia.
    conn, _, okres_2025, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2025-11")
    _odpis_przed_napedem(conn, srodek_id, "2025-12")
    dekret_listopad = conn.execute(
        "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ?", (srodek_id, "2025-11")
    ).fetchone()[0]
    dekret_grudzien = conn.execute(
        "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ?", (srodek_id, "2025-12")
    ).fetchone()[0]
    _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_2025, dekret_id=dekret_listopad, kwota="200", podstawa=_PODSTAWA_INNA, data="2025-11-30"
    )
    _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_2025, dekret_id=dekret_grudzien, kwota="100", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU,
        data="2025-12-31",
    )

    zdanie = _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)

    assert zdanie is not None
    assert "Za 2025-11 program nie ma limitu samochodu osobowego" in zdanie
    assert "2025-12" not in zdanie
    assert _dane_po_ostatniego_ustawienia(conn)["miesiace_bez_reguly"] == ["2025-11"]


# ---------------------------------------------------------------------
# Naprawa nkup z limitu: podgląd nic nie zapisuje, zatwierdzenie zapisuje cały plan albo nic.
# Ręcznie: wartość 300 000 zł, stawka 20 %: rata 5 000,00 zł. Elektryczny, limit 225 000 zł: udział 0,75,
# koszt 3 750,00 zł, nkup 1 250,00 zł za każdy miesiąc z odpisem bez nkup.
# ---------------------------------------------------------------------


def _podglad_naprawy(conn: sqlite3.Connection, srodek_id: int) -> uslugi_ksiegi.PlanNaprawyLimitu:
    return uslugi_ksiegi.plan_naprawy_limitu_samochodu(conn, srodek_trwaly_id=srodek_id)


def _zatwierdz_naprawe(conn: sqlite3.Connection, srodek_id: int, kod: str) -> uslugi_ksiegi.WynikNaprawyLimitu:
    return uslugi_ksiegi.zatwierdz_naprawe_limitu_samochodu(
        conn, kontekst=kontekst_testowy("naprawa nkup z limitu"), srodek_trwaly_id=srodek_id, kod=kod
    )


def _liczba_zdarzen(conn: sqlite3.Connection, operacja: str | None = None) -> int:
    if operacja is None:
        return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def _dekrety_odpisow(conn: sqlite3.Connection, srodek_id: int) -> dict[str, int]:
    return {
        miesiac: dekret
        for miesiac, dekret in conn.execute(
            "SELECT miesiac, dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
        ).fetchall()
    }


def test_naprawa_dwa_miesiace_bez_nkup_podglad_nic_nie_zapisuje_a_zatwierdzenie_dopisuje_dwa_wiersze(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    for miesiac in ("2027-02", "2027-03"):
        _odpis_przed_napedem(conn, srodek_id, miesiac)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    dekrety = _dekrety_odpisow(conn, srodek_id)
    wierszy_przed = _liczba_roznic(conn)
    zdarzen_przed = _liczba_zdarzen(conn)

    podglad = _podglad_naprawy(conn, srodek_id)

    assert _liczba_roznic(conn) == wierszy_przed
    assert _liczba_zdarzen(conn) == zdarzen_przed
    assert [(o.miesiac, o.nkup) for o in podglad.naprawy] == [
        ("2027-02", Decimal("1250.00")),
        ("2027-03", Decimal("1250.00")),
    ]
    assert f"2027-02, dekret nr {dekrety['2027-02']}: teraz brak nkup na dekrecie, po naprawie 1250,00 zł." in podglad.tekst
    assert podglad.kod == _podglad_naprawy(conn, srodek_id).kod

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert wynik.usuniete == ()
    assert [m for _, m, _ in wynik.dopisane] == ["2027-02", "2027-03"]
    nkupy = _nkupy(conn, okres_id)
    assert sorted((n.dekret_id, n.kwota) for n in nkupy) == sorted(
        [(dekrety["2027-02"], Decimal("1250.00")), (dekrety["2027-03"], Decimal("1250.00"))]
    )
    assert {n.podstawa_prawna for n in nkupy} == {PODSTAWA_NKUP_LIMIT_ODPISU}
    assert _liczba_roznic(conn) == 2
    assert _liczba_zdarzen(conn, "naprawa_limitu_odpisu_samochodu") == 1
    kolejny = _podglad_naprawy(conn, srodek_id)
    assert kolejny.naprawy == ()
    assert "--zatwierdz" not in kolejny.tekst


def test_naprawa_wiersz_z_limitem_o_zlej_kwocie_zostaje_jednym_wierszem_z_wlasciwa_kwota(spolka) -> None:
    # Na dekrecie lutego jest limit 1 000 zł, a należne 1 250 zł: jeden wiersz z limitem zastępuje się jednym właściwym.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    stary = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="1000", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)
    assert [o.wpisane for o in podglad.naprawy] == [((stary, Decimal("1000")),)]

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert wynik.usuniete == (stary,)
    assert [(n.kwota, n.dekret_id) for n in _nkupy(conn, okres_id)] == [(Decimal("1250.00"), dekret_id)]
    assert _liczba_roznic(conn) == 1


def test_naprawa_naleznie_zero_zdejmuje_wiersz_i_nic_nie_dopisuje(spolka) -> None:
    # Elektryczny 200 000 zł: limit 225 000 zł nie jest przekroczony, więc cała rata 3 333,33 zł jest kosztem i nkup
    # należy się w zerze. Wiersz z limitem 1 250 zł znika, a nic w jego miejsce nie wchodzi.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    stary = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="1250", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)
    assert [(o.miesiac, o.nkup) for o in podglad.naprawy] == [(_MIESIAC, Decimal("0"))]

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert wynik.usuniete == (stary,)
    assert wynik.dopisane == ()
    assert _nkupy(conn, okres_id) == []


def test_inny_tytul_zostaje_decyzja_czlowieka_a_naprawa_zapisuje_tylko_reszte(spolka, tmp_path) -> None:
    # Luty: na dekrecie wpis z innym tytułem 200 zł, bo program nie wie, czy to ten sam limit innymi słowami.
    # Marzec: sam odpis, więc nkup 1 250 zł do dopisania. Podgląd wymienia luty z powodem, zatwierdzenie zapisuje marzec.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _odpis_przed_napedem(conn, srodek_id, "2027-03")
    dekrety = _dekrety_odpisow(conn, srodek_id)
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=dekrety[_MIESIAC], podstawa=_PODSTAWA_INNA, kwota="200,00")
    wpis_id = conn.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)

    assert [o.miesiac for o in podglad.decyzje] == [_MIESIAC]
    assert [(o.miesiac, o.nkup) for o in podglad.naprawy] == [("2027-03", Decimal("1250.00"))]
    assert f"z innego tytułu 200,00 zł (wiersz nr {wpis_id})" in podglad.tekst
    assert "Do decyzji człowieka, program ich nie rusza:" in podglad.tekst

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert wynik.usuniete == ()
    assert [m for _, m, _ in wynik.dopisane] == ["2027-03"]
    assert tuple(conn.execute("SELECT kwota_grosze, podstawa_prawna FROM roznica_podatkowa WHERE id = ?", (wpis_id,)).fetchone()) == (
        20000,
        _PODSTAWA_INNA,
    )
    assert _liczba_roznic(conn) == 2


def test_okres_zamkniety_nie_jest_naprawiany_a_podglad_podaje_powod(spolka) -> None:
    # Luty w zamkniętym okresie z limitem 1 000 zł przy należnych 1 250 zł: program nie zmienia ewidencji, podgląd
    # mówi, że różnicę poprawia się poza programem. Zatwierdzenie bez niczego do naprawy odmawia i nic nie zapisuje.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    stary = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="1000", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)

    assert podglad.naprawy == ()
    assert [o.miesiac for o in podglad.zlozony_cit8] == [_MIESIAC]
    assert "Za 2027-02 złożono CIT-8 za okres obrotowy „2027”" in podglad.tekst
    assert "--zatwierdz" not in podglad.tekst
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert blad.value.kod == "ksiegi.naprawa_pusta"
    assert _liczba_roznic(conn) == 1
    assert tuple(conn.execute("SELECT kwota_grosze FROM roznica_podatkowa WHERE id = ?", (stary,)).fetchone()) == (100000,)


def test_stary_kod_po_zmianie_w_ewidencji_odmawia_bez_zapisu(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    for miesiac in ("2027-02", "2027-03"):
        _odpis_przed_napedem(conn, srodek_id, miesiac)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    podglad = _podglad_naprawy(conn, srodek_id)
    # Ktoś dopisuje ręcznie wpis z innym tytułem na marcu, więc kod z podglądu nie pasuje do stanu.
    _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=_dekrety_odpisow(conn, srodek_id)["2027-03"],
        data="2027-03-31", podstawa=_PODSTAWA_INNA, kwota="200,00",
    )
    wierszy = _liczba_roznic(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert blad.value.kod == "ksiegi.naprawa_kod"
    assert "pokaż podgląd jeszcze raz" in str(blad.value)
    assert _liczba_roznic(conn) == wierszy
    assert [n.podstawa_prawna for n in _nkupy(conn, okres_id)] == [_PODSTAWA_INNA]


def test_blad_w_drugim_kroku_wycofuje_tez_usuniecie_pierwszego(spolka, monkeypatch) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    stary = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id), kwota="1000", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    podglad = _podglad_naprawy(conn, srodek_id)

    def awaria(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("awaria w drugim kroku")

    monkeypatch.setattr(uslugi_cit, "zapisz_nkup_bez_dra", awaria)
    with pytest.raises(RuntimeError, match="awaria w drugim kroku"):
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert [(n.id, n.kwota) for n in _nkupy(conn, okres_id)] == [(stary, Decimal("1000.00"))]
    assert _liczba_zdarzen(conn, "naprawa_limitu_odpisu_samochodu") == 0


def test_podglad_bez_napedu_odmawia_ze_wskazaniem_polecenia_napedu(spolka) -> None:
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _podglad_naprawy(conn, srodek_id)
    assert blad.value.kod == "ksiegi.naped_brak"
    assert f"ksiegi amortyzacja samochod --srodek {srodek_id} --naped" in str(blad.value)


def test_podglad_po_koncu_okresu_pokazuje_wskazowke_cit8(spolka_2025, monkeypatch) -> None:
    conn, _, _, _ = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=_ZAKUP_2025)
    _odpis_przed_napedem(conn, srodek_id, "2026-01")
    _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))

    podglad = _podglad_naprawy(conn, srodek_id)

    assert "Okres obrotowy „2026” (do 31.12.2026) już się skończył" in podglad.tekst


def test_cli_podglad_i_zatwierdzenie_kodem_z_wydruku(spolka_2025, capsys) -> None:
    # Luty 2026 bez nkup, rata 200 000 × 0,20 / 12 = 3 333,33 zł, spalinowy 120 g/km: limit lit. c 100 000 zł,
    # udział 0,5, koszt 1 666,67 zł, nkup 1 666,66 zł (jak w teście zdania z poleceniem).
    conn, plik_config, _, okres_2026 = spolka_2025
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20", data_przyjecia=date(2026, 1, 15))
    _odpis_przed_napedem(conn, srodek_id, "2026-02")
    _ustaw_naped(conn, srodek_id, naped="spalinowy", co2=120)
    capsys.readouterr()
    polecenie = ["--config", str(plik_config), "ksiegi", "amortyzacja", "limit-samochodu", "--srodek", str(srodek_id)]

    assert main(polecenie) == 0
    podglad_wydruk = capsys.readouterr().out
    assert "2026-02, dekret nr" in podglad_wydruk
    kod = re.search(r"--zatwierdz ([0-9a-f]{12})`", podglad_wydruk)
    assert kod is not None

    assert main([*polecenie, "--zatwierdz", kod.group(1)]) == 0
    assert "Dopisano nkup 1666,66 zł za 2026-02" in capsys.readouterr().out
    assert [(n.kwota, n.podstawa_prawna) for n in _nkupy(conn, okres_2026)] == [
        (Decimal("1666.66"), PODSTAWA_NKUP_LIMIT_ODPISU)
    ]

    assert main(polecenie) == 0
    assert "--zatwierdz" not in capsys.readouterr().out


def test_dwa_wiersze_z_limitem_na_jednym_dekrecie_zastepuje_je_jeden_nkup(spolka) -> None:
    # Elektryczny 300 000 zł, rata luty 5 000 zł, udział 225 000 / 300 000 = 0,75, koszt 3 750 zł, nkup 1 250 zł.
    # Na dekrecie są dwa wpisy z limitem, 600 zł i 300 zł, razem 900 zł: za mało. Naprawa zdejmuje oba i dopisuje jeden.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    stary_1 = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="600", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    stary_2 = _wpis_bez_kontroli_dekretu(
        conn, okres_id=okres_id, dekret_id=dekret_id, kwota="300", podstawa=PODSTAWA_NKUP_LIMIT_ODPISU
    )
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)
    assert [(o.miesiac, o.nkup) for o in podglad.naprawy] == [(_MIESIAC, Decimal("1250.00"))]
    assert f"z limitu 900,00 zł (wiersze nr {stary_1}, {stary_2})" in podglad.tekst

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert sorted(wynik.usuniete) == sorted([stary_1, stary_2])
    assert [(n.dekret_id, n.kwota) for n in _nkupy(conn, okres_id)] == [(dekret_id, Decimal("1250.00"))]
    assert _liczba_roznic(conn) == 1


def test_okres_zamkniety_miedzy_podgladem_a_zatwierdzeniem_odmawia_bez_zapisu(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    podglad = _podglad_naprawy(conn, srodek_id)
    assert [o.miesiac for o in podglad.naprawy] == [_MIESIAC]
    wierszy_przed = _liczba_roznic(conn)

    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)
    _zloz_cit8(conn, okres_id)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert blad.value.kod == "ksiegi.naprawa_pusta"
    assert "Nic nie zapisano." in str(blad.value)
    assert _liczba_roznic(conn) == wierszy_przed


def test_odpis_stornowany_po_podgladzie_odmawia_zatwierdzenia_bez_zapisu(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    podglad = _podglad_naprawy(conn, srodek_id)
    assert [o.miesiac for o in podglad.naprawy] == [_MIESIAC]
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=_dekret_odpisu(conn, srodek_id),
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    wierszy_przed = _liczba_roznic(conn)

    assert _podglad_naprawy(conn, srodek_id).naprawy == ()
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert blad.value.kod == "ksiegi.naprawa_pusta"
    assert _liczba_roznic(conn) == wierszy_przed
    assert _nkupy(conn, okres_id) == []


def test_naprawa_pomija_miesiac_z_odpisem_na_stornowanym_dekrecie(spolka) -> None:
    # Odpisy lutego i marca bez nkup. Storno lutego zdejmuje jego wiersz odpisu, a wersja 0.1.0 tego wiersza nie zdejmowała,
    # więc wiersz wstawiamy z powrotem wprost. Plan nie wymienia lutego w żadnej grupie, a marzec jest naprawiany.
    # Marzec: rata 300 000 × 0,20 / 12 = 5 000 zł; elektryczny, limit 225 000 zł: udział 225 000 / 300 000 = 0,75,
    # koszt 5 000 × 0,75 = 3 750 zł, nkup 5 000 − 3 750 = 1 250 zł.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    for miesiac in (_MIESIAC, "2027-03"):
        _odpis_przed_napedem(conn, srodek_id, miesiac)
    dekrety = _dekrety_odpisow(conn, srodek_id)
    wiersz_0_1_0 = conn.execute(
        "SELECT srodek_trwaly_id, miesiac, kwota, dekret_id FROM odpis_amortyzacyjny WHERE dekret_id = ?",
        (dekrety[_MIESIAC],),
    ).fetchone()
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=dekrety[_MIESIAC],
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    assert _dekrety_odpisow(conn, srodek_id) == {"2027-03": dekrety["2027-03"]}
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, dekret_id) VALUES (?, ?, ?, ?)",
        tuple(wiersz_0_1_0),
    )
    conn.commit()
    _ustaw_naped(conn, srodek_id, naped="elektryczny")

    podglad = _podglad_naprawy(conn, srodek_id)

    assert [o.miesiac for o in podglad.naprawy] == ["2027-03"]
    assert podglad.decyzje == ()
    assert podglad.zlozony_cit8 == ()
    assert podglad.bez_reguly == ()
    assert podglad.reczne == ()
    assert "2027-02" not in podglad.tekst
    assert [(o.miesiac, o.nkup) for o in podglad.naprawy] == [("2027-03", Decimal("1250.00"))]

    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)

    assert wynik.usuniete == ()
    assert [(miesiac, kwota) for _, miesiac, kwota in wynik.dopisane] == [("2027-03", Decimal("1250.00"))]
    assert [(n.dekret_id, n.kwota) for n in _nkupy(conn, okres_id)] == [(dekrety["2027-03"], Decimal("1250.00"))]
    assert _liczba_roznic(conn) == 1


@pytest.mark.parametrize(("kst", "osobowy"), [(_KST_SERWER, None), ("745", 0)])
def test_naprawa_odmawia_wprost_dla_skladnika_nieosobowego_bez_rady_o_napedzie(spolka, kst: str, osobowy: int | None) -> None:
    # Komputer (KŚT 491) i samochód KŚT 745 z odpowiedzią „nieosobowy” nie są samochodem osobowym. Podgląd odmawia
    # wprost i nie radzi wpisać napędu, bo napęd nie ma tu znaczenia.
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=kst, wartosc="200000", stawka="0.20")
    if osobowy is not None:
        conn.execute("UPDATE srodek_trwaly SET samochod_osobowy = ? WHERE id = ?", (osobowy, srodek_id))
        conn.commit()
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _podglad_naprawy(conn, srodek_id)
    assert blad.value.kod == "ksiegi.nie_samochod_osobowy"
    assert "nie jest samochodem osobowym" in str(blad.value)
    assert "--naped" not in str(blad.value)


# ---------------------------------------------------------------------
# Ręczny nkup bez numeru dekretu: w okresie z odpisem samochodu program wymaga jawnej odpowiedzi
# ---------------------------------------------------------------------


def _dane_po_roznicy(conn: sqlite3.Connection, roznica_id: int) -> dict[str, object]:
    """Dane wpisu dziennika zdarzeń dla jednej korekty. Brak klucza znaczy, że nikt nie potwierdzał innego kosztu."""
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'zapis_roznicy_podatkowej' AND encja_id = ?",
        (roznica_id,),
    ).fetchone()
    return json.loads(wiersz[0])


def test_nkup_z_limitu_bez_dekretu_odmawia_bez_odpisu_w_okresie(spolka, tmp_path) -> None:
    # Podstawa limitu bez numeru dekretu odmawia: program nie wie, którego odpisu dotyczy limit. Stan okresu tu nie gra roli.
    conn, okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=None)
    assert blad.value.kod == "cit.roznica"
    assert "podaj jego numer (`--dekret`)" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_nkup_z_limitu_bez_dekretu_odmawia_takze_z_potwierdzeniem_i_przy_odpisie(spolka, tmp_path) -> None:
    # Potwierdzenie innego kosztu nie omija odmowy o numer dekretu: podstawa limitu zostaje bez dekretu niezapisana.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    for inny in (False, True):
        with pytest.raises(NieprawidloweDaneError) as blad:
            _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=None, inny_koszt=inny)
        assert "podaj jego numer (`--dekret`)" in str(blad.value)
        assert _liczba_roznic(conn) == 0


def test_inny_nkup_bez_dekretu_w_okresie_z_odpisem_pyta_i_nic_nie_zapisuje(spolka, tmp_path) -> None:
    # Odpis lutego 2027 jest w okresie. Nkup bez numeru dekretu z innym tytułem nie jest rozstrzygany po opisie:
    # odmowa podaje numer dekretu odpisu z miesiącem, a liczba wierszy zostaje na zero.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    assert _liczba_roznic(conn) == 0
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_INNA)
    assert blad.value.kod == "cit.roznica"
    komunikat = str(blad.value)
    assert f"nr {dekret_id} ({_MIESIAC}, Składnik testowy)" in komunikat
    assert "podaj numer dekretu odpisu" in komunikat
    assert TEKST_POTWIERDZENIA_INNEGO_KOSZTU in komunikat
    assert _liczba_roznic(conn) == 0


@pytest.mark.parametrize(
    ("data", "kolejnosc"),
    [
        # Ujęcie w czerwcu: najpierw odpis czerwca, potem najnowsze. Pięć pokazanych, zostają marzec i luty.
        ("2027-06-30", ["2027-06", "2027-08", "2027-07", "2027-05", "2027-04"]),
        # Ujęcie w lutym: najpierw odpis lutego, potem najnowsze. Pięć pokazanych, zostają kwiecień i marzec.
        ("2027-02-28", ["2027-02", "2027-08", "2027-07", "2027-06", "2027-05"]),
    ],
)
def test_pytanie_o_odpisy_wymienia_najpierw_miesiac_ujecia_potem_najnowsze(
    spolka, tmp_path, data: str, kolejnosc: list[str]
) -> None:
    # Siedem odpisów (luty–sierpień 2027). Odmowa wymienia najwyżej pięć dekretów z miesiącem i nazwą składnika,
    # a resztę liczbą z podaniem miejsca w programie.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    for miesiac in ("2027-02", "2027-03", "2027-04", "2027-05", "2027-06", "2027-07", "2027-08"):
        _odpis_przed_napedem(conn, srodek_id, miesiac)
    dekrety = {
        str(r[0]): int(r[1])
        for r in conn.execute(
            "SELECT miesiac, dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
        ).fetchall()
    }
    assert len(dekrety) == 7
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
            data=data,
        )
    pokazane = "; ".join(f"nr {dekrety[m]} ({m}, Składnik testowy)" for m in kolejnosc)
    assert f"{pokazane} i jeszcze 2. " in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_bez_odpisu_w_okresie_nkup_bez_dekretu_zapisuje_sie_bez_pytania(spolka, tmp_path) -> None:
    # Okres bez odpisu samochodu: wpis z innym tytułem zapisuje się bez pytania i bez śladu potwierdzenia w dzienniku.
    conn, okres_id = spolka
    wpis_id = _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU)
    assert _liczba_roznic(conn) == 1
    assert "potwierdzenie_innego_kosztu" not in _dane_po_roznicy(conn, wpis_id)
    # Potwierdzenie też przechodzi: w okresie bez odpisu nie ma pytania, a wola człowieka zostaje w dzienniku.
    potwierdzony_id = _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        kwota="200,00", inny_koszt=True,
    )
    assert _liczba_roznic(conn) == 2
    assert _dane_po_roznicy(conn, potwierdzony_id)["potwierdzenie_innego_kosztu"] is True


def test_potwierdzenie_innego_kosztu_zapisuje_dokladnie_jeden_wiersz_bez_dekretu(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    assert _liczba_roznic(conn) == 0
    wpis_id = _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        kwota="200,00", inny_koszt=True
    )
    assert _liczba_roznic(conn) == 1
    wiersz = tuple(conn.execute("SELECT id, dekret_id, rodzaj, kwota_grosze FROM roznica_podatkowa").fetchone())
    assert wiersz == (wpis_id, None, "nkup", 20000)
    assert _dane_po_roznicy(conn, wpis_id)["potwierdzenie_innego_kosztu"] is True


def test_limit_z_numerem_dekretu_wchodzi_obok_potwierdzonego_innego_kosztu(spolka, tmp_path) -> None:
    # Po potwierdzeniu inny koszt zostaje, a limit z numerem dekretu wchodzi obok: dwa wiersze, każdy z własnym skutkiem.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    inne_id = _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        kwota="200,00", inny_koszt=True
    )
    limit_id = _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id))
    assert _liczba_roznic(conn) == 2
    assert "potwierdzenie_innego_kosztu" in _dane_po_roznicy(conn, inne_id)
    assert "potwierdzenie_innego_kosztu" not in _dane_po_roznicy(conn, limit_id)


def test_numer_dekretu_razem_z_potwierdzeniem_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=_dekret_odpisu(conn, srodek_id),
            podstawa=_PODSTAWA_INNA, inny_koszt=True,
        )
    assert blad.value.kod == "cit.roznica"
    assert "wykluczaj" in str(blad.value)
    assert "odznacz pole „To inny koszt niż limit odpisu samochodu”" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_potwierdzenie_przy_innym_rodzaju_i_przy_dra_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=None, rodzaj="koszt_podatkowy_spoza_ksiag",
            podstawa="podstawa testowa", inny_koszt=True,
        )
    assert "wyłącznie ręcznego nkup bez DRA" in str(blad.value)
    assert "odznacz pole „To inny koszt niż limit odpisu samochodu”" in str(blad.value)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_INNA,
            inny_koszt=True, dra="2027-01",
        )
    assert "wyłącznie ręcznego nkup bez DRA" in str(blad.value)
    assert "odznacz pole „To inny koszt niż limit odpisu samochodu”" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_nkup_z_numerem_zwyklego_dekretu_odmawia_bez_wiersza(spolka, tmp_path) -> None:
    # Dekret zwykłego zakupu w tym samym okresie, w którym jest odpis: numer nkup ma wskazywać odpis samochodu osobowego,
    # więc zwykły dekret odmawia. Dzięki temu literówka w numerze nie omija kontroli dubla.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    zwykly_id = uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("zwykły zakup"),
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Dekret zwykłego zakupu",
        pozycje=[
            uslugi_ksiegi.PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("1000")),
            uslugi_ksiegi.PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000")),
        ],
    )
    assert zwykly_id != _dekret_odpisu(conn, srodek_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _reczna_korekta(
            tmp_path, conn, okres_id=okres_id, dekret_id=zwykly_id, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU,
        )
    assert blad.value.kod == "cit.roznica"
    assert f"Dekret nr {zwykly_id} nie jest odpisem samochodu osobowego" in str(blad.value)
    assert _liczba_roznic(conn) == 0


def test_stornowany_odpis_nie_wymusza_pytania(spolka, tmp_path) -> None:
    # Odpis lutego, potem jego storno: dekret stornowany i storno nie są odpisem w okresie, więc nkup bez dekretu wchodzi.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=_dekret_odpisu(conn, srodek_id),
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    _reczna_korekta(tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=_PODSTAWA_INNA)
    assert _liczba_roznic(conn) == 1


def test_automatyczny_odpis_i_leasing_w_okresie_z_odpisem_zapisuja_bez_pytania(spolka, tmp_path) -> None:
    # Napęd znany przed odpisem: nkup z limitu ujmuje się sam przy księgowaniu, a leasing z danymi idzie bez pytania.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis lutego"), srodek_trwaly_id=srodek_id, miesiac=_MIESIAC
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis marca"), srodek_trwaly_id=srodek_id, miesiac="2027-03"
    )
    assert [r.kwota for r in _nkupy(conn, okres_id)] == [Decimal("1250.00"), Decimal("1250.00")]
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("leasing"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="leasing", kwota=Decimal("4000"), opis="Leasing samochodu",
        naped="elektryczny", emisja_co2=None, wartosc_samochodu=Decimal("300000"),
        czesc_objeta_limitem=Decimal("3000"),
    )
    # Leasing: udział 225 000 / 300 000 = 0,75, opłata 4 000 zł minus koszt (3 000 × 0,75 + 1 000) = 750 zł nkup.
    assert sorted(r.kwota for r in _nkupy(conn, okres_id)) == [Decimal("750.00"), Decimal("1250.00"), Decimal("1250.00")]


def test_cli_potwierdzenie_innego_kosztu_zapisuje_wiersz_a_bez_flagi_odmawia(spolka, tmp_path, capsys) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    conn.commit()
    polecenie = [
        "--config", str(tmp_path / "spolka" / "config.toml"), "cit", "roznica", "dodaj",
        "--okres", str(okres_id), "--data", "2027-02-28", "--rodzaj", "nkup", "--kwota", "200,00",
        "--opis", "Mandat zaksięgowany w kosztach", "--podstawa-prawna", _PODSTAWA_INNA,
    ]
    assert main(polecenie) == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _liczba_roznic(conn) == 0
    assert main([*polecenie, "--inny-koszt-niz-limit-samochodu"]) == 0
    assert _liczba_roznic(conn) == 1


# ---------------------------------------------------------------------
# Ręczny nkup bez dekretu obok nkup z limitu odpisu
# ---------------------------------------------------------------------

_OPIS_RECZNY = "Nadwyżka ponad limit wpisana ręcznie"


def _reczny_nkup_bez_dekretu(
    conn: sqlite3.Connection,
    tmp_path: Path,
    okres_id: int,
    *,
    data: str = "2027-02-28",
    kwota: str = "1250,00",
    inny_koszt: bool = False,
    podstawa: str = _PODSTAWA_INNA,
    opis: str = _OPIS_RECZNY,
) -> int:
    """Ręczny nkup bez numeru dekretu tą samą drogą, którą wołają CLI, okno i strona."""
    return _reczna_korekta(
        tmp_path, conn, okres_id=okres_id, dekret_id=None, podstawa=podstawa, data=data,
        kwota=kwota, inny_koszt=inny_koszt, opis=opis,
    )


def _wpisz_reczny_nkup_bez_kontroli(conn: sqlite3.Connection, okres_id: int, *, data: date = _DZIEN_ODPISU) -> int:
    """Ręczny nkup 1 250 zł zapisany wprost przez usługę, z pominięciem `sprawdz_dekret_reczny`. Taki wiersz bez dekretu
    istnieje w bazie obok odpisu i naprawa ma go wskazać, więc test wpisuje go tą drogą."""
    return uslugi_cit.zapisz_roznice(
        conn, kontekst=kontekst_testowy("ręczny nkup bez kontroli"), okres_id=okres_id, data_ujecia=data,
        rodzaj="nkup", kwota=Decimal("1250.00"), opis=_OPIS_RECZNY, podstawa_prawna=_PODSTAWA_INNA,
    )


def _odpis_miesiaca(conn: sqlite3.Connection, srodek_id: int, miesiac: str = _MIESIAC) -> uslugi_ksiegi.WynikOdpisu:
    return uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy(f"odpis {miesiac}"), srodek_trwaly_id=srodek_id, miesiac=miesiac
    )


def test_odpis_po_recznym_nkupie_bez_dekretu_ostrzega_wierszem(spolka, tmp_path) -> None:
    # Nadwyżka 1 250 zł wpisana ręcznie bez dekretu, zanim odpis przyszedł. Odpis dopisuje tę samą kwotę z dekretem,
    # więc wynik wskazuje wiersz ręczny, żeby człowiek zdecydował, czy to ta sama nadwyżka.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id)
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert [r.kwota for r in _nkupy(conn, okres_id) if r.dekret_id is not None] == [Decimal("1250.00")]
    assert wynik.ostrzezenie == (
        "W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: "
        f"wiersz nr {wpis_id} (28.02.2027, 1250,00 zł, {_OPIS_RECZNY}). "
        "Jeżeli to ta sama nadwyżka ponad limit samochodu, usuń go "
        f"(`cit roznica usun --id {wpis_id}`); w oknie i na stronie to samo w ewidencji różnic. "
        "Jeżeli to inny koszt, usuń ten wiersz i wpisz go ponownie bez numeru dekretu: "
        "potwierdź to flagą `--inny-koszt-niz-limit-samochodu` (w oknie i na stronie pole „To inny koszt niż limit "
        "odpisu samochodu”); wtedy program przestanie go wymieniać."
    )


def test_kazdy_odpis_z_nkupem_w_okresie_niesie_ostrzezenie(spolka, tmp_path) -> None:
    # Przy księgowaniu kilku miesięcy każdy odpis z nkup z limitu dostaje ostrzeżenie, bo ręczny wiersz stoi w tym samym okresie.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id)
    for miesiac in (_MIESIAC, "2027-03"):
        wynik = _odpis_miesiaca(conn, srodek_id, miesiac)
        assert wynik.ostrzezenie is not None
        assert f"wiersz nr {wpis_id} (28.02.2027, " in wynik.ostrzezenie


def test_cli_ksieguj_odpis_wypisuje_ostrzezenie(spolka, tmp_path, capsys) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id)
    conn.commit()
    polecenie = [
        "--config", str(tmp_path / "spolka" / "config.toml"), "ksiegi", "amortyzacja", "ksieguj",
        "--srodek", str(srodek_id), "--miesiac", _MIESIAC,
    ]
    assert main(polecenie) == 0
    wyjscie = capsys.readouterr().out
    assert f"OSTRZEŻENIE: W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: wiersz nr {wpis_id} " in wyjscie


def test_nkup_z_potwierdzeniem_innego_kosztu_nie_ostrzega(spolka, tmp_path) -> None:
    # Po odpisie lutego w okresie jest odpis, więc ręczny nkup wymaga potwierdzenia innego kosztu. Potwierdzony wiersz
    # to decyzja człowieka, nie nadwyżka odpisu, więc odpis marca go nie wymienia.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    _odpis_miesiaca(conn, srodek_id)
    _reczny_nkup_bez_dekretu(
        conn, tmp_path, okres_id, data="2027-03-15", inny_koszt=True, podstawa=_PODSTAWA_MANDAT, opis=_OPIS_MANDATU
    )
    wynik = _odpis_miesiaca(conn, srodek_id, "2027-03")
    assert wynik.ostrzezenie is None
    assert len(_nkupy(conn, okres_id)) == 3


def test_nkup_z_leasingu_i_uzywania_nie_ostrzega(spolka) -> None:
    # Leasing i używanie to automat programu z danych człowieka: ich podstawa jest stała, więc nie są ręczne.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("leasing"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="leasing", kwota=Decimal("4000"), opis="Leasing samochodu",
        naped="elektryczny", emisja_co2=None, wartosc_samochodu=Decimal("300000"),
        czesc_objeta_limitem=Decimal("3000"),
    )
    uslugi_cit.ujmij_nkup_samochodu(
        conn, kontekst=kontekst_testowy("używanie"), okres_id=okres_id, data_ujecia=_DZIEN,
        rodzaj="uzywanie", kwota=Decimal("1000"), opis="Paliwo samochodu służbowego i prywatnego",
    )
    assert len(_nkupy(conn, okres_id)) == 2
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert wynik.ostrzezenie is None


def test_nkup_powiazany_z_dra_nie_ostrzega(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = uslugi_cit.zapisz_roznice(
        conn, kontekst=kontekst_testowy("składki płatnika"), okres_id=okres_id, data_ujecia=_DZIEN_ODPISU,
        rodzaj="nkup", kwota=Decimal("1250.00"), opis="Składki płatnika za styczeń", podstawa_prawna=_PODSTAWA_INNA,
    )
    # Wiązanie z DRA zapisuje się w `nkup_dra` razem z wierszem; tu odtwarzamy sam wynik tego wiązania.
    conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, ?)", (wpis_id, "2027-01"))
    conn.commit()
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert wynik.ostrzezenie is None


def test_nkup_z_innego_okresu_nie_ostrzega_odpisu_w_biezacym(spolka_2025, tmp_path) -> None:
    conn, _plik, okres_2025, okres_2026 = spolka_2025
    srodek_id = _samochod(
        conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None, data_przyjecia=date(2026, 1, 15)
    )
    _wpisz_reczny_nkup_bez_kontroli(conn, okres_2025, data=date(2025, 6, 30))
    assert len(uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_2025)) == 1
    assert uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_2026) == ()
    wynik = _odpis_miesiaca(conn, srodek_id, "2026-02")
    assert wynik.ostrzezenie is None


def test_odpis_bez_nadwyzki_nie_ostrzega(spolka, tmp_path) -> None:
    # Wartość 90 000 zł mieści się w limicie, więc nkup z limitu nie powstaje i ostrzeżenia nie ma.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="90000", stawka="0.20", naped="elektryczny", co2=None)
    _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id)
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert wynik.ostrzezenie is None
    assert [r.dekret_id is not None for r in _nkupy(conn, okres_id)] == [False]


def test_ostrzezenie_wymienia_najwyzej_piec_wierszy_a_reszte_liczba(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpisy = [
        _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id, data=f"2027-02-{dzien:02d}", kwota="10,00")
        for dzien in range(1, 8)
    ]
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert wynik.ostrzezenie is not None
    assert wynik.ostrzezenie.startswith("W tym okresie są ręczne koszty niepodatkowe bez numeru dekretu: ")
    # Od najnowszego: dni 7..3 w zdaniu, dni 1 i 2 zostają liczbą z miejscem w `cit roznica lista`.
    for wpis_id in wpisy[2:]:
        assert f"wiersz nr {wpis_id} (" in wynik.ostrzezenie
    for wpis_id in wpisy[:2]:
        assert f"wiersz nr {wpis_id} (" not in wynik.ostrzezenie
    assert f"pozostałe starsze, których jest 2, zobaczysz w `cit roznica lista --okres {okres_id}`" in wynik.ostrzezenie
    assert "`cit roznica usun --id" in wynik.ostrzezenie


def test_naprawa_po_napedzie_wskazuje_reczny_wiersz_przed_zatwierdzeniem(spolka) -> None:
    # Odpis lutego przed napędem nie ma nkup. Ręczna nadwyżka bez dekretu w tym samym okresie ma być wskazana przy
    # zdaniu po napędzie i w podglądzie naprawy, ale program jej nie rusza.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    zdanie = uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    wiersz = f"wiersz nr {wpis_id} (28.02.2027, 1250,00 zł, {_OPIS_RECZNY})"
    assert zdanie is not None
    assert wiersz in zdanie
    assert "sprawdź przed zatwierdzeniem" in zdanie
    podglad = _podglad_naprawy(conn, srodek_id)
    assert podglad.naprawy
    assert wiersz in podglad.tekst
    assert "sprawdź przed zatwierdzeniem" in podglad.tekst


def test_zdanie_po_napedzie_bez_recznego_wiersza_nie_pyta_o_sprawdzenie(spolka) -> None:
    conn, _okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    zdanie = uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    assert zdanie is not None and "sprawdź przed zatwierdzeniem" not in zdanie


def test_reczny_wiersz_dopisany_po_podgladzie_uniewaznia_kod(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    podglad = _podglad_naprawy(conn, srodek_id)
    assert podglad.naprawy and podglad.reczne == ()
    _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    assert _podglad_naprawy(conn, srodek_id).kod != podglad.kod
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert blad.value.kod == "ksiegi.naprawa_kod"
    # Odmowa nic nie zapisuje: w ewidencji zostaje tylko ręczny wiersz, bez nkup z dekretem odpisu.
    assert _liczba_roznic(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE dekret_id IS NOT NULL").fetchone()[0] == 0


def test_reczny_wiersz_nie_blokuje_zatwierdzenia_podgladu_bez_zmian(spolka) -> None:
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek_id,
        emisja_co2=None, naped="elektryczny",
    )
    podglad = _podglad_naprawy(conn, srodek_id)
    assert podglad.reczne and podglad.reczne[0].roznica_id == wpis_id
    wynik = _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert [kwota for _, _, kwota in wynik.dopisane] == [Decimal("1250.00")]
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE id = ?", (wpis_id,)).fetchone()[0] == 1


def test_reczny_wiersz_na_stornowanym_dekrecie_liczy_sie_jak_bez_dekretu(spolka) -> None:
    # Ręczny nkup z innym tytułem wpisany na dekret odpisu: dopóki dekret jest zatwierdzony, wiersz ma dekret i nie jest
    # wymieniany. Storno dekretu zdejmuje tylko nkup z limitu, więc ręczny wiersz zostaje i wraca jako ręczny.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    dekret_id = _dekret_odpisu(conn, srodek_id)
    wpis_id = uslugi_cit.zapisz_roznice(
        conn, kontekst=kontekst_testowy("nkup na dekrecie odpisu"), okres_id=okres_id, data_ujecia=_DZIEN_ODPISU,
        rodzaj="nkup", kwota=Decimal("1250.00"), opis=_OPIS_RECZNY, podstawa_prawna=_PODSTAWA_INNA, dekret_id=dekret_id,
    )
    assert uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_id) == ()
    uslugi_ksiegi.stornuj_dekret(
        conn, kontekst=kontekst_testowy("storno odpisu lutego"), dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 1), opis="storno odpisu lutego",
    )
    assert [r.roznica_id for r in uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_id)] == [wpis_id]


def test_reczny_wiersz_powiazany_z_ulga_na_zle_dlugi_nie_wchodzi_do_ostrzezenia(spolka) -> None:
    # Wiersz z ulgi na złe długi ma swój tytuł w `zly_dlug_cit`, więc nie jest ręcznym nkup, choć nie ma dekretu.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO zly_dlug_cit (rozrachunek_id, etap, roznica_id, data_ujecia, podstawa_grosze, granica_rozliczenia_id)"
        " VALUES (1, 'dzien_90', ?, '2027-02-28', 150000, 0)",
        (wpis_id,),
    )
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    assert uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_id) == ()
    assert _odpis_miesiaca(conn, srodek_id).ostrzezenie is None


def test_szesc_wierszy_pokazuje_najnowszy_a_najstarszy_zostaje_liczba(spolka, tmp_path) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpisy = [
        _reczny_nkup_bez_dekretu(conn, tmp_path, okres_id, data=f"2027-02-{dzien:02d}", kwota="10,00")
        for dzien in range(1, 7)
    ]
    wynik = _odpis_miesiaca(conn, srodek_id)
    assert wynik.ostrzezenie is not None
    assert f"wiersz nr {wpisy[-1]} (" in wynik.ostrzezenie
    assert f"wiersz nr {wpisy[0]} (" not in wynik.ostrzezenie
    assert "pozostałe starsze, których jest 1, zobaczysz w `cit roznica lista --okres" in wynik.ostrzezenie


def test_okres_tylko_z_decyzja_wymienia_reczny_wiersz_bez_slowa_o_naprawie(spolka) -> None:
    # Odpis z nkup i innym tytułem na dekrecie czeka na decyzję człowieka, więc nie ma naprawy. Ręczny wiersz w tym
    # okresie idzie do podglądu i do kodu, a zdanie nie mówi o dopisywaniu przez naprawę.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    _odpis_miesiaca(conn, srodek_id)
    uslugi_cit.zapisz_roznice(
        conn, kontekst=kontekst_testowy("inny tytul na dekrecie odpisu"), okres_id=okres_id, data_ujecia=_DZIEN_ODPISU,
        rodzaj="nkup", kwota=Decimal("833.33"), opis="Inny koszt na dekrecie", podstawa_prawna=_PODSTAWA_INNA,
        dekret_id=_dekret_odpisu(conn, srodek_id),
    )
    przed = _podglad_naprawy(conn, srodek_id)
    assert przed.decyzje and not przed.naprawy and przed.reczne == ()
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    po = _podglad_naprawy(conn, srodek_id)
    assert [r.roznica_id for r in po.reczne] == [wpis_id]
    assert po.kod != przed.kod
    assert "W okresie z decyzją człowieka jest ręczny koszt bez numeru dekretu" in po.tekst
    assert "dopisuje" not in po.tekst


def test_naprawa_do_zera_wskazuje_reczny_wiersz_do_usuniecia(spolka) -> None:
    # Składnik 120 000 zł, spalinowy 120 g/km: limit 100 000 zł daje nkup na odpisie lutego. Zmiana na elektryczny
    # (limit 225 000 zł) zeruje nkup, więc naprawa nic nie dopisuje, a ręczny wiersz z tą nadwyżką trzeba usunąć.
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="120000", stawka="0.20", naped="spalinowy", co2=120)
    _odpis_miesiaca(conn, srodek_id)
    assert len(_nkupy(conn, okres_id)) == 1 and _nkupy(conn, okres_id)[0].kwota > 0
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    zdanie = _ustaw_naped(conn, srodek_id, naped="elektryczny")
    assert zdanie is not None
    assert "Po naprawie nadwyżki nie ma" in zdanie
    assert f"`cit roznica usun --id {wpis_id}`" in zdanie
    assert "pokaż podgląd jeszcze raz" in zdanie
    podglad = _podglad_naprawy(conn, srodek_id)
    assert podglad.naprawy and sum(o.nkup for o in podglad.naprawy) == 0


# ---------------------------------------------------------------------
# Nkup z limitu nieaktualny po zmianie stawki: dochód, ewidencja i zmiana stawki
# ---------------------------------------------------------------------


def _cfg_spolki_samochodu(tmp_path: Path) -> core_config.Konfiguracja:
    """Konfiguracja spółki z o.o. dla `uslugi.kpir.zmien_stawke_roku`, która czyta z configu formę prawną."""
    return core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa sp. z o.o.", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _samochod_po_podwyzszeniu_na_28(conn: sqlite3.Connection, cfg: core_config.Konfiguracja) -> int:
    """Samochód spalinowy 200 000 zł, 120 g/km (limit 100 000 zł), odpisy lutego i marca 2027 przy stawce 20 %.
    Potem stawka podatkowa rośnie do 28 % (przypadek „intensywne”, współczynnik 1,4). Nkup na dekretach odpisów
    został policzony od 20 %, więc jest nieaktualny i do naprawy."""
    srodek_id = _samochod(conn, wartosc="200000", stawka="0.20", naped="spalinowy", co2=120)
    _odpis_miesiaca(conn, srodek_id, "2027-02")
    _odpis_miesiaca(conn, srodek_id, "2027-03")
    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst_testowy("podwyższenie stawki"),
        srodek_trwaly_id=srodek_id,
        rok=2027,
        stawka=Decimal("0.28"),
        podstawa="intensywne",
        dzis=_DZIEN,
    )
    return srodek_id


def test_ewidencja_odmawia_przy_nieaktualnym_nkup_i_po_naprawie_liczy(tmp_path, spolka) -> None:
    # Samochód 240 000 zł, 120 g/km: limit 100 000 zł, rata 4 000 zł, udział 5/12, nkup z limitu 2 333,33 zł za luty.
    # Obniżka stawki do 10 % zostawia ten nkup, a poprawny po obniżce to 2 000 zł × 7/12 = 1 166,67 zł.
    # Koszt podatkowy miesiąca po naprawie: 4 000,00 − 2 000,00 − 1 166,67 = 833,33 zł.
    conn, okres_id = spolka
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod(conn, wartosc="240000", stawka="0.20", naped="spalinowy", co2=120)
    _odpis_miesiaca(conn, srodek_id)
    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst_testowy("obniżka stawki"),
        srodek_trwaly_id=srodek_id,
        rok=2027,
        stawka=Decimal("0.10"),
        dzis=_DZIEN,
    )
    assert [n.kwota for n in _nkupy(conn, okres_id)] == [Decimal("2333.33")]

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert blad.value.kod == "podatki.cit_nkup_limitu_nieaktualny"
    assert "2027-02" in str(blad.value)
    assert f"ksiegi amortyzacja limit-samochodu --srodek {srodek_id}" in str(blad.value)
    assert "Nkup z limitu na dekretach odpisów nie zgadza się z wyliczeniem" in str(blad.value)
    assert "cit roznica lista --okres" in str(blad.value)
    assert "Napraw limit samochodu" in str(blad.value)
    assert "--zatwierdz" in str(blad.value)

    podglad = _podglad_naprawy(conn, srodek_id)
    _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert [n.kwota for n in _nkupy(conn, okres_id)] == [Decimal("1166.67")]
    # Kośt miesiąca po naprawie: rata podatkowa 2 000,00 − koszt 833,33 = nkup 1 166,67, a bilansowa 4 000,00 z odpisu
    # daje dochod −4 000,00 + (4 000,00 − 833,33) = −833,33 zł.
    assert uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=_KONIEC).dochod == Decimal("-833.33")


def test_dochod_i_zaliczka_odmawiaja_przy_nieaktualnym_nkup_i_po_naprawie_licza(tmp_path, spolka) -> None:
    # Po podwyższeniu do 28 % każdy z dwóch odpisów ma nkup 2 333,33 zł (4 666,67 × 1/2), a dochód narastająco do
    # 31.03.2027 to −4 666,68 zł po naprawie.
    conn, okres_id = spolka
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod_po_podwyzszeniu_na_28(conn, cfg)

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=date(2027, 3, 31))
    assert blad.value.kod == "podatki.cit_nkup_limitu_nieaktualny"
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_nkup_limitu_nieaktualny"

    podglad = _podglad_naprawy(conn, srodek_id)
    _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert [n.kwota for n in _nkupy(conn, okres_id)] == [Decimal("2333.33"), Decimal("2333.33")]
    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=date(2027, 3, 31))
    assert dochod.dochod == Decimal("-4666.68")


def test_zmiana_stawki_po_zamknieciu_przechodzi_do_zlozenia_cit8(tmp_path, spolka) -> None:
    # Dane jak w teście naprawy limitu: samochód spalinowy 240 000 zł, limit 100 000 zł, stawka 20%, odpis lutego 2027.
    # Samochód 240 000 zł przy 10% daje odpis 2 000,00 zł miesięcznie; limit 100 000 / 240 000 = 5/12 zalicza 833,33 zł,
    # więc nkup z limitu za luty to 2 000,00 − 833,33 = 1 166,67 zł.
    # Okres 2027 jest zamknięty pieczęcią, a CIT-8 za 2027 jeszcze nie złożony: obniżka przechodzi i naprawa zapisuje nkup.
    # Po złożeniu CIT-8 zmiana stawki odmawia kodem `zmiana_stawki_zlozone_zeznanie`, a wiersz stawki zostaje bez zmian.
    conn, okres_id = spolka
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod(conn, wartosc="240000", stawka="0.20", naped="spalinowy", co2=120)
    _odpis_miesiaca(conn, srodek_id)
    _zamknij_okres_jako_pieczec(conn, okres_id, obowiazuje_od=_START)

    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst_testowy("obniżka po zamknięciu, przed CIT-8"),
        srodek_trwaly_id=srodek_id,
        rok=2027,
        stawka=Decimal("0.10"),
        dzis=_DZIEN,
    )
    podglad = _podglad_naprawy(conn, srodek_id)
    _zatwierdz_naprawe(conn, srodek_id, podglad.kod)
    assert [n.kwota for n in _nkupy(conn, okres_id)] == [Decimal("1166.67")]

    wiersz_przed = conn.execute(
        "SELECT * FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = 2027", (srodek_id,)
    ).fetchall()
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-03-02", okres="2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_kpir.zmien_stawke_roku(
            cfg,
            conn,
            kontekst=kontekst_testowy("obniżka po złożeniu CIT-8"),
            srodek_trwaly_id=srodek_id,
            rok=2027,
            stawka=Decimal("0.15"),
            dzis=_DZIEN,
        )
    assert blad.value.kod == "podatki.zmiana_stawki_zlozone_zeznanie"
    wiersz_po = conn.execute(
        "SELECT * FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = 2027", (srodek_id,)
    ).fetchall()
    assert [tuple(w) for w in wiersz_po] == [tuple(w) for w in wiersz_przed]


def _zloz_cit8(conn: sqlite3.Connection, okres_id: int) -> None:
    """Odnotowuje złożenie CIT-8 za rok początku okresu. Od tej chwili ewidencja różnic i odpisy tego roku są poza programem."""
    rok = conn.execute("SELECT substr(data_od, 1, 4) FROM okres_obrotowy WHERE id = ?", (okres_id,)).fetchone()[0]
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono=f"{int(rok) + 1}-03-02", okres=str(rok))


_KOD_NKUP_NIEAKTUALNY = "podatki.cit_nkup_limitu_nieaktualny"


def _odpisy_calego_roku(conn: sqlite3.Connection, srodek_id: int) -> None:
    # Każdy niezaksięgowany odpis planu 2027, żeby okres nie miał dziur: zamknięcie odmawia przy brakującej racie.
    for rata in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_id):
        if rata.miesiac.startswith("2027-") and not rata.zaksiegowany:
            _odpis_miesiaca(conn, srodek_id, rata.miesiac)


def _samochod_nieaktualny_przed_zamknieciem(conn: sqlite3.Connection, cfg: core_config.Konfiguracja) -> int:
    # Samochód 240 000 zł z odpisami całego 2027 roku, potem obniżka stawki do 10 % bez naprawy nkup.
    srodek_id = _samochod(conn, wartosc="240000", stawka="0.20", naped="spalinowy", co2=120)
    _odpisy_calego_roku(conn, srodek_id)
    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst_testowy("obniżka stawki przed zamknięciem"),
        srodek_trwaly_id=srodek_id,
        rok=2027,
        stawka=Decimal("0.10"),
        dzis=_DZIEN,
    )
    return srodek_id


def test_storno_odpisu_z_nkup_odmawia_po_zlozeniu_cit8_przed_zapisem(spolka) -> None:
    # Odpis lutego z nkup z limitu na jego dekrecie, okres 2027 otwarty, CIT-8 za 2027 złożony. Storno zdjęłoby nkup
    # z zeznania, a wyzwalacz ewidencji różnic odmówiłby DELETE surowym błędem bazy. Odmowa idzie przed pierwszym
    # zapisem: dekret zostaje zatwierdzony, nkup stoi.
    conn, okres_id = spolka
    srodek_id = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="300000", stawka="0.20")
    _odpis_przed_napedem(conn, srodek_id, _MIESIAC)
    _ustaw_naped(conn, srodek_id, naped="elektryczny")
    _zatwierdz_naprawe(conn, srodek_id, _podglad_naprawy(conn, srodek_id).kod)
    assert len(_nkupy(conn, okres_id)) == 1
    dekret_id = _dekret_odpisu(conn, srodek_id)
    _zloz_cit8(conn, okres_id)

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dziennik.stornuj_czerwonym(conn, dekret_id=dekret_id, data_zaksiegowania=_DZIEN, opis="storno odpisu")
    assert blad.value.kod == "ksiegi.roznica_po_cit8"
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0] == "zatwierdzony"
    assert len(_nkupy(conn, okres_id)) == 1


def test_zamkniecie_z_nieaktualnym_nkup_odmawia_i_okres_zostaje_otwarty(tmp_path, spolka_zamkniecia) -> None:
    conn, okres_id, _ = spolka_zamkniecia
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod_nieaktualny_przed_zamknieciem(conn, cfg)

    with pytest.raises(PodatkiError) as blad:
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id)
    assert blad.value.kod == _KOD_NKUP_NIEAKTUALNY
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`" in str(blad.value)
    assert uslugi_ksiegi.pieczec_okresu(conn, okres_id) is None


def test_zamkniecie_po_naprawie_nkup_zamyka_okres(tmp_path, spolka_zamkniecia) -> None:
    conn, okres_id, _ = spolka_zamkniecia
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod_nieaktualny_przed_zamknieciem(conn, cfg)
    _zatwierdz_naprawe(conn, srodek_id, _podglad_naprawy(conn, srodek_id).kod)

    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id)
    assert uslugi_ksiegi.pieczec_okresu(conn, okres_id) is not None


def test_okres_bez_samochodu_zamyka_sie_jak_dotad(spolka_zamkniecia) -> None:
    conn, okres_id, _ = spolka_zamkniecia
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id)
    assert uslugi_ksiegi.pieczec_okresu(conn, okres_id) is not None


def test_zamkniecie_przez_klienta_i_cli_odmawia_przy_nieaktualnym_nkup(
    tmp_path, spolka_zamkniecia, capsys, monkeypatch
) -> None:
    # Okno i strona zamykają okres przez `klienci.polecenia.zamknij_okres`, CLI przez `ksiegi zamknij`. Obie drogi
    # odmawiają tą samą odmową i nie zostawiają pieczęci. Bramka gotowości miesięcy ma własne testy w
    # `uslugi.rozliczenie`. Fixtura zamknięcia księguje sprzedaż bez rozrachunków, więc bramka odmawia
    # z przyczyn danych testowych. Ten test ma pokazać tylko, że droga klienta dochodzi do odmowy nkup w usłudze.
    monkeypatch.setattr(uslugi_rozliczenie, "waliduj_gotowosc_okresu_obrotowego", lambda *_a, **_k: None)
    # Okres 2027 kończy się 31.12.2027, a zegar testu stoi na 2026 r., więc „dziś” w bramce zatwierdzenia jest podmienione.
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2028, 4, 30))
    conn, okres_id, _ = spolka_zamkniecia
    cfg = _cfg_spolki_samochodu(tmp_path)
    srodek_id = _samochod_nieaktualny_przed_zamknieciem(conn, cfg)
    conn.commit()

    with pytest.raises(PodatkiError) as blad:
        polecenia.zamknij_okres(
            cfg,
            conn,
            okres_id,
            data_zatwierdzenia=date(2028, 3, 31),
            kontekst=kontekst_testowy("okno: zamknięcie okresu"),
        )
    assert blad.value.kod == _KOD_NKUP_NIEAKTUALNY
    assert uslugi_ksiegi.pieczec_okresu(conn, okres_id) is None

    capsys.readouterr()
    polecenie = [
        "--config", str(tmp_path / "spolka" / "config.toml"), "ksiegi", "zamknij", "--okres", str(okres_id),
        "--zatwierdzono", "2028-03-31",
    ]
    assert main(polecenie) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {srodek_id}`" in wyjscie


def test_dwa_samochody_wymagaja_naprawy_obu_i_polecenia_sa_polaczone_oraz(tmp_path, spolka) -> None:
    # Dwa samochody z odpisem lutego sprzed napędu: po wpisaniu napędu oba mają nkup do naprawy. Naprawa jednego
    # zostawia drugi, więc odmowa wymienia tylko go. Dopiero po obu ewidencja przechodzi.
    conn, okres_id = spolka
    cfg = _cfg_spolki_samochodu(tmp_path)
    pierwszy = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="240000", stawka="0.20")
    drugi = _przyjmij(conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="200000", stawka="0.20")
    _odpis_przed_napedem(conn, pierwszy, _MIESIAC)
    _odpis_przed_napedem(conn, drugi, _MIESIAC)
    _ustaw_naped(conn, pierwszy, naped="spalinowy", co2=120)
    _ustaw_naped(conn, drugi, naped="spalinowy", co2=120)

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert blad.value.kod == _KOD_NKUP_NIEAKTUALNY
    komunikat = str(blad.value)
    assert f"składnik {pierwszy} za {_MIESIAC}" in komunikat
    assert f"składnik {drugi} za {_MIESIAC}" in komunikat
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {pierwszy}`" in komunikat
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {drugi}`" in komunikat
    assert " oraz " in komunikat
    assert " albo " not in komunikat

    _zatwierdz_naprawe(conn, pierwszy, _podglad_naprawy(conn, pierwszy).kod)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres_id, do_miesiaca=None)
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {drugi}`" in str(blad.value)
    assert f"`ksiegi amortyzacja limit-samochodu --srodek {pierwszy}`" not in str(blad.value)

    _zatwierdz_naprawe(conn, drugi, _podglad_naprawy(conn, drugi).kod)
    uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres_id, do_miesiaca=None)


def test_jpk_kr_pd_i_stan_zer_odmawiaja_bez_pliku_przy_nieaktualnym_nkup(tmp_path, spolka) -> None:
    conn, okres_id = spolka
    cfg = _cfg_spolki_samochodu(tmp_path)
    _samochod_po_podwyzszeniu_na_28(conn, cfg)

    with pytest.raises(PodatkiError) as blad:
        uslugi_jpk_kr_pd.stan_zer(cfg, conn, okres_id)
    assert blad.value.kod == _KOD_NKUP_NIEAKTUALNY
    with pytest.raises(PodatkiError) as blad:
        uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst_testowy("JPK_KR_PD"))
    assert blad.value.kod == _KOD_NKUP_NIEAKTUALNY
    assert not list(tmp_path.rglob("*.xml"))


def test_cli_srodki_trwale_odpis_wypisuje_ostrzezenie_dla_spolki(spolka, tmp_path, capsys) -> None:
    conn, okres_id = spolka
    srodek_id = _samochod(conn, wartosc="300000", stawka="0.20", naped="elektryczny", co2=None)
    wpis_id = _wpisz_reczny_nkup_bez_kontroli(conn, okres_id)
    conn.commit()
    polecenie = [
        "--config", str(tmp_path / "spolka" / "config.toml"), "srodki-trwale", "odpis",
        "--id", str(srodek_id), "--miesiac", _MIESIAC,
    ]
    assert main(polecenie) == 0
    wyjscie = capsys.readouterr().out
    assert "Zaksięgowano odpis amortyzacyjny" in wyjscie
    assert f"OSTRZEŻENIE: W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: wiersz nr {wpis_id} " in wyjscie


def test_zmiana_stawki_za_okres_konczacy_sie_w_roku_zmiany_odmawia_po_cit8_zapisanym_pod_rokiem_poczatku(tmp_path: Path) -> None:
    """Okres 1.07.2026–30.06.2027 kończy się w 2027, a jego CIT-8 jest zapisany pod rokiem początku, „2026”.

    Złożenie z 5.08.2027 przypisuje się do tego okresu, bo przypada po jego końcu. Zmiana stawki za 2027 zmieniłaby
    złożone liczby, więc odmawia kodem `podatki.zmiana_stawki_zlozone_zeznanie`. Przed poprawką warunek szukał złożenia
    po `str(2027)`, nie znalazł go i zmiana przechodziła. Rok zmiany to 2027, bo reguła `amort_zmiana_stawki_od_roku`
    obowiązuje od 2027 (art. 22i ust. 9), więc za 2026 zmiana i tak odmawia wcześniej kodem `zmiana_stawki_przed_przepisem`.

    Liczby pomocnicze: samochód spalinowy 240 000 zł, stawka 20%, odpis miesięczny 4 000 zł, limit 100 000 zł.
    Po obniżce do 10% odpis to 2 000 zł, więc zmiana wymagałaby naprawy nkup w złożonym zeznaniu.
    """
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 7, 1),
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        kontekst = kontekst_testowy("przygotowanie ksiąg")
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30)
        )
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 7, 1))
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
        cfg = _cfg_spolki_samochodu(tmp_path)
        srodek_id = _przyjmij(
            conn, kst=_KST_SAMOCHOD_OSOBOWY, wartosc="240000", stawka="0.20", data_przyjecia=date(2026, 7, 1)
        )
        zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-08-05", okres="2026")

        with pytest.raises(PodatkiError) as blad:
            uslugi_kpir.zmien_stawke_roku(
                cfg,
                conn,
                kontekst=kontekst_testowy("obniżka za 2027 po CIT-8 okresu od lipca"),
                srodek_trwaly_id=srodek_id,
                rok=2027,
                stawka=Decimal("0.10"),
                dzis=date(2027, 8, 10),
            )
        assert blad.value.kod == "podatki.zmiana_stawki_zlozone_zeznanie"
    finally:
        conn.close()
