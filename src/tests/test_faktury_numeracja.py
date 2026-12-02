"""Testy `faktury.numeracja` — dowód na wymóg:
"numer nie może się zmarnować ani powtórzyć", nawet gdy
wystawianie zostanie przerwane w połowie.

Trzy scenariusze:
1. Przerwanie PRZED commitem (awaria pomiędzy INSERT a COMMIT) — numer
   NIE został trwale zużyty, kolejna próba liczy dokładnie ten sam numer.
2. Przerwanie PO commicie (proces padł zanim faktura została dokończona)
   — wiersz 'robocza' zostaje trwale z przydzielonym numerem;
   `zarezerwuj_numer` odmawia założyć nowy szkic, dopóki ten nie zostanie
   wznowiony/zamknięty — numer nie ginie ani nie zostaje ominięty.
3. Pętla wielu kolejnych, poprawnie dokończonych faktur — numeracja
   ciągła 1..N bez dziur i bez duplikatów (wariant testu ze 100
   fakturami, tu w mniejszej skali dla szybkości)."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.faktury import numeracja


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _oznacz_zakonczona(conn: sqlite3.Connection, szkic_id: int) -> None:
    """Symuluje dokończenie wystawiania (poza zakresem tego modułu —
    robi to `faktury.wystaw`), żeby zwolnić miejsce na kolejny szkic."""
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (szkic_id,)
    )
    conn.commit()


def test_pierwsza_faktura_dostaje_numer_1(conn):
    szkic = numeracja.zarezerwuj_numer(conn, rok=2026)
    assert szkic.numer == "FV/2026/1"
    assert szkic.nr_w_roku == 1


class _PolaczenieZSymulowanaAwaria(sqlite3.Connection):
    """Podklasa `sqlite3.Connection`, żeby symulować awarię MIĘDZY
    INSERT a COMMIT — sam `sqlite3.Connection` jest typem C
    (`immutable type`), więc monkeypatch metody na klasie/instancji nie
    działa; podklasa zdefiniowana w Pythonie owszem, i to jest jedyny
    sposób podmiany `commit` bez modyfikowania kodu produkcyjnego."""

    pada_przy_nastepnym_commit = False

    def commit(self) -> None:
        if self.pada_przy_nastepnym_commit:
            self.pada_przy_nastepnym_commit = False
            raise sqlite3.OperationalError("symulowana awaria przed zatwierdzeniem")
        super().commit()


def test_przerwanie_przed_commitem_nie_marnuje_numeru(tmp_path):
    """Symuluje proces, który pada dokładnie między INSERT a COMMIT w
    `zarezerwuj_numer` — funkcja musi zrobić rollback (jej własny
    `except BaseException`) i podnieść wyjątek dalej. Druga, tym razem
    prawdziwa próba musi dostać TEN SAM numer, bo nic się nie
    zatwierdziło."""
    polaczenie = sqlite3.connect(tmp_path / "test.db", factory=_PolaczenieZSymulowanaAwaria)
    polaczenie.execute("PRAGMA foreign_keys = ON")
    db.migruj(polaczenie)

    polaczenie.pada_przy_nastepnym_commit = True
    with pytest.raises(sqlite3.OperationalError):
        numeracja.zarezerwuj_numer(polaczenie, rok=2026)

    # Baza nie ma żadnego trwałego wiersza — awaria była przed commitem.
    polaczenie.row_factory = sqlite3.Row
    wiersze = polaczenie.execute(
        "SELECT * FROM faktura_sprzedazy WHERE rok = 2026"
    ).fetchall()
    assert wiersze == []

    # Druga, tym razem prawdziwa próba dostaje numer 1 — nie 2. Numer
    # z nieudanej próby NIE został zużyty.
    szkic = numeracja.zarezerwuj_numer(polaczenie, rok=2026)
    assert szkic.numer == "FV/2026/1"
    assert szkic.nr_w_roku == 1
    polaczenie.close()


def test_przerwanie_po_commicie_zostawia_szkic_do_wznowienia_nie_dziure(conn):
    """Symulacja awarii PO commicie (proces padł zanim faktura została
    dokończona — treść/wysyłka to już `faktury.wystaw`, poza zakresem
    tego testu). Kolejna próba wystawienia NIE dostaje numeru 2 — dostaje
    odmowę z jasnym wskazaniem na niedokończony szkic numer 1, więc numer
    2 nigdy nie "przeskakuje" nad nieukończonym numerem 1."""
    szkic1 = numeracja.zarezerwuj_numer(conn, rok=2026)
    assert szkic1.numer == "FV/2026/1"

    with pytest.raises(numeracja.NiedokonczonaFakturaError, match="FV/2026/1"):
        numeracja.zarezerwuj_numer(conn, rok=2026)

    niedokonczony = numeracja.niedokonczony_szkic(conn, rok=2026)
    assert niedokonczony is not None
    assert niedokonczony.numer == "FV/2026/1"

    # Dopiero po jawnym dokończeniu (status inny niż 'robocza') numer 2
    # staje się osiągalny — bez dziury, bez pominięcia numeru 1.
    _oznacz_zakonczona(conn, szkic1.id)
    szkic2 = numeracja.zarezerwuj_numer(conn, rok=2026)
    assert szkic2.numer == "FV/2026/2"
    assert szkic2.nr_w_roku == 2


def test_petla_wielu_faktur_daje_ciaglosc_bez_dziur_i_duplikatow(conn):
    """Wariant testu warsztatowego z założeń ("100 faktur w pętli") w
    mniejszej skali (30) — każda faktura jest w pełni dokończona przed
    zarezerwowaniem kolejnej (typowa ścieżka `faktury.wystaw`), więc
    oczekiwana sekwencja to dokładnie 1..30 bez przerw i bez powtórzeń."""
    ILE = 30
    numery: list[int] = []
    for _ in range(ILE):
        szkic = numeracja.zarezerwuj_numer(conn, rok=2026)
        numery.append(szkic.nr_w_roku)
        _oznacz_zakonczona(conn, szkic.id)

    assert numery == list(range(1, ILE + 1))

    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT numer, nr_w_roku FROM faktura_sprzedazy WHERE rok = 2026 ORDER BY nr_w_roku"
    ).fetchall()
    assert [w["nr_w_roku"] for w in wiersze] == list(range(1, ILE + 1))
    assert [w["numer"] for w in wiersze] == [f"FV/2026/{n}" for n in range(1, ILE + 1)]
    # Unikalność numerów jako druga, niezależna linia dowodu (nie tylko
    # "lista równa się zakresowi", ale też "brak duplikatów" wprost).
    assert len({w["numer"] for w in wiersze}) == ILE


def test_lata_maja_niezalezna_numeracje(conn):
    szkic_2026 = numeracja.zarezerwuj_numer(conn, rok=2026)
    _oznacz_zakonczona(conn, szkic_2026.id)
    szkic_2027 = numeracja.zarezerwuj_numer(conn, rok=2027)

    assert szkic_2026.numer == "FV/2026/1"
    assert szkic_2027.numer == "FV/2027/1"
