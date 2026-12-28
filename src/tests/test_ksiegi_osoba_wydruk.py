"""Osoba odpowiedzialna za zapisy (UoR art. 14 ust. 4) i wydruk dziennika
(art. 13 ust. 4 do 5, art. 14 ust. 2).

Wartości oczekiwane liczone ręcznie: 45 dekretów po 100,00 zł (Wn 200, Ma 700)
to 4 500,00 zł po każdej stronie; storno jednego z nich zdejmuje 100,00 zł,
więc obroty kończą się na 4 400,00 zł. Bilans otwarcia (Wn 200, Ma 800, po
100,00 zł) nie wchodzi do obrotów, tak jak nie wchodzi do zestawienia.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik, eksport, model, obroty_salda, osoba, plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def okres(conn: sqlite3.Connection) -> model.OkresObrotowy:
    okres_id = model.otworz_okres(conn, nazwa="2027", data_od=_START, data_do=_KONIEC)
    return model.okres_po_id(conn, okres_id)


def _ustal_osobe(conn: sqlite3.Connection) -> None:
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)


def _sprzedaz(kwota: Decimal = Decimal("100.00")) -> list[PozycjaDekretu]:
    return [
        PozycjaDekretu("200", "Wn", kwota),
        PozycjaDekretu("700", "Ma", kwota),
    ]


def test_zapis_bez_osoby_jest_odmowa(conn: sqlite3.Connection, okres: model.OkresObrotowy):
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="FV 1/2027",
            pozycje=_sprzedaz(),
        )
    assert blad.value.kod == "ksiegi.osoba_brak"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0, (
        "odmowa bez osoby nie może zostawić nawet dekretu roboczego"
    )


def test_dekret_dostaje_osobe_obowiazujaca_na_dzien_zaksiegowania(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    osoba.ustal(conn, nazwa="Jan Próbny", od=date(2027, 7, 1))

    przed = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="a", pozycje=_sprzedaz()
    )
    po = dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 8, 1),
        data_zaksiegowania=date(2027, 8, 1),
        opis="b",
        pozycje=_sprzedaz(),
    )

    assert dziennik.dekret(conn, przed)["osoba_odpowiedzialna"] == "Anna Testowa"
    assert dziennik.dekret(conn, po)["osoba_odpowiedzialna"] == "Jan Próbny"


def test_osoba_nie_zmienia_dekretow_wczesniejszych(conn: sqlite3.Connection, okres: model.OkresObrotowy):
    """Zmiana osoby od lipca nie przepisuje dekretów z marca."""
    _ustal_osobe(conn)
    dekret_marcowy = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="marzec", pozycje=_sprzedaz()
    )
    osoba.ustal(conn, nazwa="Jan Próbny", od=date(2027, 7, 1))
    assert dziennik.dekret(conn, dekret_marcowy)["osoba_odpowiedzialna"] == "Anna Testowa"


def test_wpis_osoby_bez_nazwy_jest_odmowa(conn: sqlite3.Connection):
    with pytest.raises(KsiegiError) as pusta:
        osoba.ustal(conn, nazwa="   ", od=_START)
    assert pusta.value.kod == "ksiegi.osoba_pusta"


def test_drugi_wpis_tego_samego_dnia_poprawia_nazwe_przed_dekretem_a_po_nim_odmawia(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Literówka w nazwisku (Kowlaski) poprawiona zaraz po wpisaniu: drugi wpis na 1 stycznia nadpisuje nazwę i
    w historii zostaje jeden wpis. Po dekrecie z 1 marca 2027 ta sama poprawka odmawia kodem
    `ksiegi.osoba_juz_wskazana`, bo dekret nosi nazwę na stałe, a historia zostaje bez zmian."""
    osoba.ustal(conn, nazwa="Jan Kowlaski", od=_START)
    osoba.ustal(conn, nazwa="Jan Kowalski", od=_START)
    assert [o.nazwa for o in osoba.historia(conn)] == ["Jan Kowalski"]

    dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="marzec", pozycje=_sprzedaz()
    )
    with pytest.raises(KsiegiError) as odmowa:
        osoba.ustal(conn, nazwa="Jan Nowak", od=_START)
    assert odmowa.value.kod == "ksiegi.osoba_juz_wskazana"
    assert [o.nazwa for o in osoba.historia(conn)] == ["Jan Kowalski"]


def test_dekret_po_nastepnym_wpisie_nie_blokuje_poprawki_wczesniejszej_osoby(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Okres zakresu wpisu z 1 stycznia kończy się przed 1 lipca, bo od tego dnia obowiązuje następna osoba. Dekret
    z 1 sierpnia należy do następnej osoby, więc nie blokuje poprawki pierwszego wpisu."""
    osoba.ustal(conn, nazwa="Jan Kowlaski", od=_START)
    osoba.ustal(conn, nazwa="Jan Próbny", od=date(2027, 7, 1))
    dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 8, 1),
        data_zaksiegowania=date(2027, 8, 1),
        opis="sierpień",
        pozycje=_sprzedaz(),
    )

    osoba.ustal(conn, nazwa="Jan Kowalski", od=_START)
    assert [(o.nazwa, o.od) for o in osoba.historia(conn)] == [
        ("Jan Kowalski", _START),
        ("Jan Próbny", date(2027, 7, 1)),
    ]


def test_baza_odmawia_dekretu_bez_osoby_nawet_poza_kodem(conn: sqlite3.Connection, okres: model.OkresObrotowy):
    """Wyzwalacz odbija ręczny INSERT, który ominąłby kod programu."""
    with pytest.raises(sqlite3.IntegrityError, match="osoby odpowiedzialnej"):
        conn.execute(
            """
            INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, status)
            VALUES (?, 1, ?, ?, 'ręczny', 'roboczy')
            """,
            (okres.id, _OPERACJA.isoformat(), _OPERACJA.isoformat()),
        )


def _zaksiegowane_dekrety(conn: sqlite3.Connection) -> None:
    """45 dekretów po 100,00 zł, storno pierwszego, bilans otwarcia zapisany na końcu z datą 1 stycznia."""
    _ustal_osobe(conn)
    for n in range(45):
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis=f"dekret {n + 1}",
            pozycje=_sprzedaz(),
        )
    dziennik.stornuj_czerwonym(
        conn, dekret_id=1, data_zaksiegowania=_OPERACJA, opis="korekta dekretu 1"
    )
    dziennik.zaksieguj(
        conn,
        data_operacji=_START,
        data_zaksiegowania=_START,
        opis="Bilans otwarcia",
        pozycje=[PozycjaDekretu("200", "Wn", Decimal("100.00")), PozycjaDekretu("800", "Ma", Decimal("100.00"))],
        rodzaj="bilans_otwarcia",
    )


def test_wydruk_dziennika_ma_numerowane_strony_i_sumy_ciagle(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    _zaksiegowane_dekrety(conn)
    wiersze = eksport.wiersze_dziennika(conn, okres)
    wydruk = eksport.przygotuj_wydruk_dziennika(
        wiersze,
        okres=okres,
        nazwa_jednostki="Przykład spółka z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )

    # 94 zapisy (45 dekretów po 2, storno 2, bilans otwarcia 2) po 40 na stronę.
    assert len(wydruk.strony) == 3
    assert [len(s.wiersze) for s in wydruk.strony] == [40, 40, 14]
    assert [s.numer for s in wydruk.strony] == [1, 2, 3]
    assert wydruk.strony[0].pierwsza and not wydruk.strony[1].pierwsza

    # Każda strona przenosi sumę poprzedniej. Dziennik idzie według daty zaksięgowania, więc bilans otwarcia z 1 stycznia
    # zajmuje dwa pierwsze zapisy, a do obrotów nie wchodzi. Strona 1 to bilans i 19 dekretów po 100,00 zł (1 900,00 zł),
    # strona 2 to następne 20 dekretów (razem 3 900,00 zł).
    assert [w.bilans_otwarcia for w in wydruk.strony[0].wiersze[:3]] == [True, True, False]
    assert wydruk.strony[1].przeniesiona_wn == Decimal("1900.00")
    assert wydruk.strony[2].przeniesiona_wn == Decimal("3900.00")
    assert wydruk.strony[2].przeniesiona_ma == Decimal("3900.00")


def test_suma_ciagla_na_ostatniej_stronie_rowna_zestawieniu(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    _zaksiegowane_dekrety(conn)
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    wydruk = eksport.przygotuj_wydruk_dziennika(
        eksport.wiersze_dziennika(conn, okres),
        okres=okres,
        nazwa_jednostki="Przykład spółka z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )

    # 4 500,00 zł minus storno 100,00 zł; bilans otwarcia nie wchodzi do obrotów.
    assert wydruk.suma_wn == Decimal("4400.00")
    assert wydruk.suma_ma == Decimal("4400.00")
    assert wydruk.suma_wn == zestawienie.suma_obrotow_wn
    assert wydruk.suma_ma == zestawienie.suma_obrotow_ma


def test_tekst_wydruku_oznacza_pierwsza_i_ostatnia_strone(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    _zaksiegowane_dekrety(conn)
    wydruk = eksport.przygotuj_wydruk_dziennika(
        eksport.wiersze_dziennika(conn, okres),
        okres=okres,
        nazwa_jednostki="Przykład spółka z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )
    tekst = eksport.tekst_wydruku_dziennika(wydruk)
    strony = tekst.split("\f")

    assert len(strony) == 3
    assert all(s.startswith("Przykład spółka z o.o.\n") for s in strony)
    assert "Strona 1 z 3, pierwsza strona" in strony[0]
    assert "Strona 2 z 3\n" in strony[1] + "\n"
    assert "Strona 3 z 3, ostatnia strona" in strony[2]
    assert "Suma ciągła za rok obrotowy: obroty Wn 4400.00, Ma 4400.00" in strony[2]
    assert "Data sporządzenia: 2028-01-10" in strony[0]

    # Strona 2 niesie sumę przeniesioną z poprzedniej (19 dekretów, bo bilans otwarcia nie wchodzi do obrotów)
    # i przenoszoną dalej (39 dekretów). Jej drugi dekret to dekret 21, Wn 200: obroty Wn 2000 + 100 = 2100, Ma 2000.
    linie_strony_2 = strony[1].splitlines()
    assert "Suma przeniesiona z poprzedniej strony: Wn 1900.00, Ma 1900.00" in linie_strony_2
    assert "Suma przenoszona na następną stronę: Wn 3900.00, Ma 3900.00" in linie_strony_2
    assert (
        "21 | 2027-03-01 | 2027-03-01 | 200 | Wn | 100.00 | dekret 21 | Anna Testowa |  |  |  |  | 2100.00 | 2000.00"
        in linie_strony_2
    )


def test_pusty_okres_daje_jedna_strone(conn: sqlite3.Connection, okres: model.OkresObrotowy):
    wydruk = eksport.przygotuj_wydruk_dziennika(
        eksport.wiersze_dziennika(conn, okres),
        okres=okres,
        nazwa_jednostki="Przykład spółka z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )
    assert len(wydruk.strony) == 1
    assert wydruk.suma_wn == Decimal("0")
    tekst = eksport.tekst_wydruku_dziennika(wydruk)
    assert "Strona 1 z 1, pierwsza strona, ostatnia strona" in tekst


def test_osoba_wybiera_dzien_zaksiegowania_a_nie_dzien_operacji(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """R108#2: operacja z 20.06.2027 zaksięgowana 5.07.2027 dostaje osobę obowiązującą od 1.07.2027 (dzień
    zaksięgowania). Gdyby kod brał datę operacji, dostałby Annę Testową, której zmiana dotyczy dopiero lipca."""
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    osoba.ustal(conn, nazwa="Jan Próbny", od=date(2027, 7, 1))
    dekret = dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 6, 20),
        data_zaksiegowania=date(2027, 7, 5),
        opis="czerwcowa operacja zaksięgowana w lipcu",
        pozycje=_sprzedaz(),
    )
    assert dziennik.dekret(conn, dekret)["osoba_odpowiedzialna"] == "Jan Próbny"
