"""Plan kont: seed startowy, analityka, wycofanie konta z użycia,
znacznik JPK_KR_PD.

Testy trzymają cztery rozstrzygnięcia, z których każde
kosztowałoby później migrację danych:

* seed jest PLIKIEM, więc daje się podmienić bez nowej
  wersji programu — i test podstawia własny plik, żeby to udowodnić;
* zespół 5 jest pominięty w seedzie, ale schemat go NIE zabrania;
* konto z zapisami nie znika — wychodzi z użycia datą;
* `znacznik_jpk_kr` jest NULL-owalny i puste NIE blokuje zakładania
  konta — odmowa ma paść dopiero przy generowaniu JPK_KR.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik, model, plan_kont, osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu

_START = date(2027, 1, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def zasiany(conn: sqlite3.Connection) -> sqlite3.Connection:
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=_START)
    return conn


# --- seed ---


def test_seed_zaklada_plan_w_zakresie_z_decyzji_D1(conn: sqlite3.Connection):
    """40–60 kont syntetycznych, zespoły 0–8, BEZ zespołu 5."""
    ile = plan_kont.zasiej_plan_kont(conn, obowiazuje_od=_START)
    konta = plan_kont.konta(conn)
    assert ile == len(konta)
    assert 40 <= ile <= 60, f"seed ma {ile} kont, poza zakresem 40–60 z"

    zespoly = {k.zespol for k in konta}
    assert zespoly <= set(range(0, 9))
    assert 5 not in zespoly, (
        "zespół 5 (koszty według typów działalności) jest w pominięty "
        "świadomie — spółka, która nie kalkuluje kosztu wytworzenia, prowadziłaby "
        "go jako drugą ewidencję tych samych kwot bez odbiorcy"
    )
    assert {4, 7} <= zespoly, "bez zespołu 4 i 7 nie da się zaksięgować ani kosztu, ani przychodu"


def test_seed_nie_dosiewa(zasiany: sqlite3.Connection):
    """Dosiewanie odebrałoby odpowiedź na pytanie „skąd wzięło się to
    konto" — część planu z wzorca sprzed roku, część z dzisiejszego."""
    with pytest.raises(KsiegiError) as exc:
        plan_kont.zasiej_plan_kont(zasiany, obowiazuje_od=_START)
    assert exc.value.kod == "ksiegi.plan_kont_juz_zasiany"


def test_seed_da_sie_podmienic_wlasnym_plikiem(conn: sqlite3.Connection, tmp_path: Path):
    """Decyzja seed jest plikiem, nie stałą w kodzie — właściciel
    poprawia go przed zasianiem, a nie prosi o nową wersję programu."""
    wlasny = tmp_path / "moj_plan.csv"
    wlasny.write_text(
        "numer,nazwa,rodzaj,typ_salda,numer_nadrzedny,znacznik_jpk_kr\n"
        "100,Kasa,bilansowe,Wn,,\n"
        "500,Koszty działalności podstawowej,wynikowe,Wn,,\n",
        encoding="utf-8",
    )
    ile = plan_kont.zasiej_plan_kont(conn, obowiazuje_od=_START, sciezka_seed=wlasny)
    assert ile == 2
    assert {k.numer for k in plan_kont.konta(conn)} == {"100", "500"}
    assert plan_kont.konta(conn)[1].zespol == 5, (
        "schemat NIE zabrania zespołu 5 — pomija go w seedzie, "
        "a nie w modelu danych"
    )


def test_seed_ze_sciezki_ktorej_nie_ma_odmawia(conn: sqlite3.Connection, tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        plan_kont.zasiej_plan_kont(
            conn, obowiazuje_od=_START, sciezka_seed=tmp_path / "nie_ma.csv"
        )
    assert plan_kont.konta(conn) == []


# --- analityka ---


def test_analityka_wskazuje_konto_syntetyczne_z_numeru(zasiany: sqlite3.Connection):
    plan_kont.dodaj_konto(
        zasiany,
        numer="200.1122003017",
        nazwa="Kowalski sp. z o.o.",
        rodzaj="bilansowe",
        typ_salda="dwustronne",
        obowiazuje_od=_START,
    )
    konto = plan_kont.konto(zasiany, "200.1122003017")
    assert konto is not None
    assert konto.analityczne
    assert konto.numer_nadrzedny == "200"
    assert konto.zespol == 2


def test_analityka_bez_konta_syntetycznego_odmawia(zasiany: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        plan_kont.dodaj_konto(
            zasiany,
            numer="299.1122003017",
            nazwa="Wiszące",
            rodzaj="bilansowe",
            typ_salda="dwustronne",
            obowiazuje_od=_START,
        )
    assert exc.value.kod == "ksiegi.konto_nieznane"
    assert plan_kont.konto(zasiany, "299.1122003017") is None


def test_konto_juz_w_planie_odmawia_zrozumiale(zasiany: sqlite3.Connection):
    """Konto 130 jest w planie wzorcowym. Drugie dodanie ma odmówić kodem
    `ksiegi.konto_istnieje`, a nie wypuścić surowy błąd UNIQUE z bazy."""
    with pytest.raises(KsiegiError) as exc:
        plan_kont.dodaj_konto(
            zasiany,
            numer="130",
            nazwa="Drugie 130",
            rodzaj="bilansowe",
            typ_salda="Wn",
            obowiazuje_od=_START,
        )
    assert exc.value.kod == "ksiegi.konto_istnieje"
    assert plan_kont.konto(zasiany, "130").nazwa == "Rachunek bieżący"


def test_numer_bez_cyfry_zespolu_odmawia(zasiany: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError) as exc:
        plan_kont.dodaj_konto(
            zasiany,
            numer="XX1",
            nazwa="Nie konto",
            rodzaj="bilansowe",
            typ_salda="Wn",
            obowiazuje_od=_START,
        )
    assert exc.value.kod == "niepoprawny_numer_konta"


def test_zespol_nie_da_sie_rozjechac_z_numerem(zasiany: sqlite3.Connection):
    """`CHECK` z migracji 0033 wiąże kolumnę `zespol` z pierwszą cyfrą
    numeru — ręczny SQL też się o to odbije."""
    with pytest.raises(sqlite3.IntegrityError):
        zasiany.execute(
            "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, obowiazuje_od)"
            " VALUES ('600', 'Rozjazd', 1, 'bilansowe', 'Wn', '2027-01-01')"
        )


# --- wycofanie z użycia i znacznik JPK_KR ---


def test_konto_z_zapisami_nie_znika(zasiany: sqlite3.Connection):
    model.otworz_okres(
        zasiany, nazwa="2027", data_od=_START, data_do=date(2027, 12, 31)
    )
    osoba.ustal(zasiany, nazwa="Anna Testowa", od=_START)
    dziennik.zaksieguj(
        zasiany,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="wpłata do kasy",
        pozycje=[
            dziennik.PozycjaDekretu("100", "Wn", Decimal("500.00")),
            dziennik.PozycjaDekretu("245", "Ma", Decimal("500.00")),
        ],
    )
    with pytest.raises(sqlite3.IntegrityError, match="zapisy"):
        zasiany.execute("DELETE FROM konto WHERE numer = '100'")

    plan_kont.zamknij_konto(zasiany, numer="100", obowiazuje_do=date(2027, 6, 30))
    assert plan_kont.konto(zasiany, "100") is not None
    czynne = {k.numer for k in plan_kont.konta(zasiany, na_dzien=date(2027, 7, 1))}
    assert "100" not in czynne
    assert "100" in {k.numer for k in plan_kont.konta(zasiany, na_dzien=date(2027, 5, 1))}


@pytest.mark.parametrize("pusty", ["", "   "])
def test_pusty_znacznik_jpk_kr_nie_kasuje_starego(zasiany: sqlite3.Connection, pusty: str):
    """Pusty napis z CLI nie może po cichu wyzerować znacznika: odmowa zostawia
    stary znacznik na koncie 100."""
    plan_kont.ustaw_znacznik_jpk_kr(zasiany, numer="100", znacznik="Kasa")
    with pytest.raises(NieprawidloweDaneError) as exc:
        plan_kont.ustaw_znacznik_jpk_kr(zasiany, numer="100", znacznik=pusty)
    assert exc.value.kod == "ksiegi.znacznik_pusty"
    assert plan_kont.konto(zasiany, "100").znacznik_jpk_kr == "Kasa"


def test_zamkniete_konto_nie_przyjmuje_nowego_zapisu(zasiany: sqlite3.Connection):
    plan_kont.zamknij_konto(zasiany, numer="100", obowiazuje_do=date(2027, 6, 30))
    with pytest.raises(KsiegiError) as exc:
        plan_kont.wymagaj_konto_czynne(zasiany, "100", date(2027, 7, 1))
    assert exc.value.kod == "ksiegi.konto_zamkniete"
    assert plan_kont.wymagaj_konto_czynne(zasiany, "100", date(2027, 5, 1)).numer == "100"


def test_konto_bez_znacznika_jpk_kr_zaklada_sie_bez_oporu(zasiany: sqlite3.Connection):
    """Decyzja kolumna od pierwszej migracji, wypełniana leniwie.
    Odmowa ma paść przy generowaniu JPK_KR, nie tutaj — inaczej
    blokowałaby pracę na rzecz obowiązku, który jeszcze nie nadszedł."""
    assert all(k.znacznik_jpk_kr is None for k in plan_kont.konta(zasiany))
    plan_kont.ustaw_znacznik_jpk_kr(zasiany, numer="100", znacznik="Kasa")
    konto = plan_kont.konto(zasiany, "100")
    assert konto is not None and konto.znacznik_jpk_kr == "Kasa"


def test_znacznik_nieznanego_konta_odmawia(zasiany: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        plan_kont.ustaw_znacznik_jpk_kr(zasiany, numer="999", znacznik="Cokolwiek")
    assert exc.value.kod == "ksiegi.konto_nieznane"


def test_zapis_na_koncie_zamknietym_odmawia_w_ksiegowaniu(zasiany: sqlite3.Connection):
    """R108#4: konto 100 zamknięte 30.06.2027. Zapis z 1.07.2027 odmawia w `dziennik.zaksieguj` (droga
    księgowania, nie sama czynność planu) i nie zostawia ani dekretu, ani zapisu."""
    model.otworz_okres(zasiany, nazwa="2027", data_od=_START, data_do=date(2027, 12, 31))
    osoba.ustal(zasiany, nazwa="Anna Testowa", od=_START)
    plan_kont.zamknij_konto(zasiany, numer="100", obowiazuje_do=date(2027, 6, 30))
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            zasiany,
            data_operacji=date(2027, 7, 1),
            data_zaksiegowania=date(2027, 7, 1),
            opis="wpłata po zamknięciu konta",
            pozycje=[
                dziennik.PozycjaDekretu("100", "Wn", Decimal("100.00")),
                dziennik.PozycjaDekretu("700", "Ma", Decimal("100.00")),
            ],
        )
    assert exc.value.kod == "ksiegi.konto_zamkniete"
    assert zasiany.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert zasiany.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0


def test_analityka_innego_rodzaju_niz_nadrzedne_odmawia(zasiany: sqlite3.Connection):
    """Konto 405 (ubezpieczenia, rodzaj wynikowe) nie dostaje analityki 405.X o rodzaju bilansowym. Zamknięcie roku
    zeruje tylko konta rodzaju wynikowe, więc analityka innego rodzaju zostałaby z saldem poza wynikiem. Odmowa
    kodem `ksiegi.rodzaj_analityki` przed zapisem: konta 405.X nie ma w planie."""
    conn = zasiany
    nadrzedne = plan_kont.konto(conn, "405")
    assert nadrzedne is not None and nadrzedne.rodzaj == "wynikowe"

    with pytest.raises(KsiegiError) as exc:
        plan_kont.dodaj_konto(
            conn,
            numer="405.X",
            nazwa="Analityka bilansowa",
            rodzaj="bilansowe",
            typ_salda="dwustronne",
            obowiazuje_od=_START,
        )
    assert exc.value.kod == "ksiegi.rodzaj_analityki"
    assert "wynikowe" in str(exc.value)
    assert plan_kont.konto(conn, "405.X") is None


def test_zamkniecie_konta_przed_jego_poczatkiem_odmawia_po_polsku(zasiany: sqlite3.Connection):
    """Komunikat o dacie zamknięcia trafia do człowieka, więc ma poprawną polszczyznę: „obowiązuje”, z ogonkiem.
    Przed poprawką komunikat miał „obowiazuje” bez ogonka, więc asercja na tę formę pada."""
    with pytest.raises(NieprawidloweDaneError) as exc:
        plan_kont.zamknij_konto(zasiany, numer="100", obowiazuje_do=date(2026, 12, 31))
    assert exc.value.kod == "ksiegi.daty_konta"
    assert "obowiązuje" in str(exc.value)
    assert "obowiazuje" not in str(exc.value)
