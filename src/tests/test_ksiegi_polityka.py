"""Polityka rachunkowości — decyzja dosypka do.

Macierz przypisuje do („Zakres stosowanych
uproszczeń `→ P1`"), która jest już scalona; dosypka wchodzi więc razem
z bo to zamknięcie roku jest pierwszą czynnością, która bez
polityki nie ma jak się odbyć. Cytat z 

    Rekomendacja: pakiet uproszczeń jednostki małej, zapisany JAWNIE w
    jednym miejscu jako wersjonowana „polityka rachunkowości" z datą
    obowiązywania — nie rozsiany po kodzie jako domyślne zachowania.
    […] Struktura do powtórzenia istnieje w repo i jest dobra —
    `profil_podatkowy` (`M/0026:392-426`) […]. Polityka rachunkowości ma
    być drugą taką tabelą.

Trzy rzeczy, których pilnują testy tego pliku:

* **Brak wartości domyślnych.** To jest cała treść uproszczenie
  wpisane przez program byłby rezygnacją z informacji, której nikt nie
  podjął. Test wchodzi ręcznym SQL-em, bo w Pythonie nie da się
  „zapomnieć" argumentu wymaganego przez sygnaturę.
* **Wersjonowanie datą, z domknięciem poprzedniej.** Nadpisanie wiersza
  odebrałoby zamkniętym okresom reguły, którymi je policzono — i
  zrobiłoby to bez śladu.
* **Odmowa zamiast wariantu domyślnego.** Dzień bez polityki jest
  odpowiedzią „nie ma", a nie „przyjmij typową".
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)


@pytest.fixture
def spolka(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    yield conn
    conn.close()


def _ustal(conn, *, od: date, uchwala: date, zalacznik: str = "5") -> int:
    return uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=od,
        uchwala_data=uchwala,
        uchwala_oznaczenie=f"Uchwała z {uchwala.isoformat()}",
        zalacznik_sprawozdania=zalacznik,  # type: ignore[arg-type]
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="rowna_podatkowej",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )


def test_polityka_zapisuje_pakiet_uproszczen_z_uchwala(spolka) -> None:
    """Zapisane jest to, z czego jednostka zrezygnowała — i na podstawie
    czyjej uchwały. Bez uchwały nie ma polityki."""
    conn = spolka
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))

    polityka = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2027, 6, 1))
    assert polityka is not None
    assert polityka.zalacznik_sprawozdania == "5"
    assert polityka.wariant_rzis == "porownawczy"
    assert polityka.obowiazuje_do is None
    assert polityka.uchwala_data == date(2026, 12, 15)
    assert polityka.prog_istotnosci_rmk == Decimal("500.00")

    zdania = polityka.uproszczenia
    assert any("odroczonego podatku" in z for z in zdania)
    assert any("przepływów pieniężnych" in z for z in zdania)


def test_brak_polityki_jest_odmowa_a_nie_wariantem_domyslnym(spolka) -> None:
    """Dzień bez polityki nie dostaje „typowego" zestawu uproszczeń."""
    conn = spolka
    assert uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_START) is None
    with pytest.raises(KsiegiError) as blad:
        ksiegi_polityka.obowiazujaca(conn, _START)
    assert blad.value.kod == "ksiegi.polityka_nieustalona"
    assert "uchwał" in str(blad.value)


def test_nowa_polityka_domyka_poprzednia_zamiast_ja_nadpisac(spolka) -> None:
    """SEDNO WERSJONOWANIA. Okres już zamknięty ma zostać policzony
    regułami, które wtedy obowiązywały — więc poprzednia polityka
    zostaje w tabeli, domknięta dniem poprzedzającym."""
    conn = spolka
    pierwsza = _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    druga = _ustal(conn, od=date(2028, 1, 1), uchwala=date(2027, 12, 10), zalacznik="1")

    historia = uslugi_ksiegi.historia_polityki(conn)
    assert [p.id for p in historia] == [pierwsza, druga]
    assert historia[0].obowiazuje_do == date(2027, 12, 31)
    assert historia[1].obowiazuje_do is None

    # Dzień z roku 2027 nadal odpowiada polityką z 2027, mimo że w bazie
    # leży już nowsza.
    stara = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2027, 12, 31))
    nowa = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2028, 1, 1))
    assert stara is not None and nowa is not None
    assert stara.zalacznik_sprawozdania == "5"
    assert nowa.zalacznik_sprawozdania == "1"


def test_polityka_nie_obowiazuje_przed_swoja_uchwala(spolka) -> None:
    """Polityka obowiązująca przed uchwałą znaczyłaby, że część roku
    policzono zasadami, których jeszcze nie przyjęto."""
    conn = spolka
    with pytest.raises(ValueError) as blad:
        _ustal(conn, od=_START, uchwala=date(2027, 3, 1))
    assert "uchwał" in str(blad.value).lower()


def test_schemat_nie_ma_wartosci_domyslnych(spolka) -> None:
    """SEDNO mierzone na schemacie. Wiersz bez wskazania, co z
    odroczonym podatkiem, nie ma jak powstać — także ręcznym SQL-em.

    Gdyby kolumna miała `DEFAULT`, ten `INSERT` przeszedłby i zapisał
    jednostce rezygnację z informacji, której nikt nie podjął."""
    conn = spolka
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO polityka_rachunkowosci (
                obowiazuje_od, uchwala_data, uchwala_oznaczenie,
                zalacznik_sprawozdania, wariant_rzis
            ) VALUES ('2027-01-01', '2026-12-15', 'Uchwała', '5', 'porownawczy')
            """
        )


def test_dwie_polityki_otwarte_odbijaja_sie_o_schemat(spolka) -> None:
    """Dwie polityki obowiązujące tego samego dnia znaczą dwa różne
    sprawozdania za ten sam rok — pilnują tego indeks unikalności i
    wyzwalacz nakładania, nie warstwa usług."""
    conn = spolka
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO polityka_rachunkowosci (
                obowiazuje_od, uchwala_data, uchwala_oznaczenie,
                zalacznik_sprawozdania, wariant_rzis, odroczony_podatek,
                amortyzacja_bilansowa, prog_istotnosci_rmk, leasing,
                rachunek_przeplywow
            ) VALUES ('2027-06-01', '2027-05-01', 'Uchwała 2', '5',
                      'porownawczy', 'pominiety', 'rowna_podatkowej',
                      '500.00', 'podatkowy', 'pominiety')
            """
        )
