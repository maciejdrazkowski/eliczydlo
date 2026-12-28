"""Kontrakt `core.transakcja`: co ma zostać w bazie po awarii, a co nie.

Testy są napisane wokół pomiarów, które wymusiły kształt tego modułu
(patrz jego docstring): zagnieżdżony `BEGIN` jest niemożliwy, a `commit`
w środku bloku kasuje savepoint.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db
from eliczydlo.core.plik_wyniku import PlikWynikuError
from eliczydlo.core.transakcja import (

    aktywna,
    glebokosc,
    po_wycofaniu,
    po_zatwierdzeniu,
    sprzataj_po_wycofaniu,
    transakcja,
    wymagaj_aktywnej,
)


@pytest.fixture()
def conn(tmp_path) -> sqlite3.Connection:
    c = db.polacz(tmp_path / "t.db")
    c.execute("CREATE TABLE t (x INTEGER)")
    return c


def _ile(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM t").fetchone()[0])


def test_zatwierdza_gdy_blok_konczy_sie_bez_wyjatku(conn):
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert _ile(conn) == 1


def test_wycofuje_calosc_gdy_wyjatek(conn):
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            conn.execute("INSERT INTO t VALUES (2)")
            raise RuntimeError("awaria w połowie")
    assert _ile(conn) == 0


def test_zapis_poza_blokiem_zatwierdza_sie_sam(conn):
    """`isolation_level=None`: pojedynczy zapis bez bloku jest trwały od razu."""
    conn.execute("INSERT INTO t VALUES (1)")
    assert _ile(conn) == 1


def test_blok_zagniezdzony_nie_zatwierdza_przedwczesnie(conn):
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (2)")
        # Wewnętrzny blok się zamknął, ale zewnętrzny jeszcze trwa —
        # Licznik wciąż 1: zatwierdzenie dopiero na wyjściu z bloku zewnętrznego (test nie otwiera drugiego połączenia).
        assert glebokosc(conn) == 1
    assert _ile(conn) == 2


def test_udany_blok_wewnetrzny_znika_gdy_zewnetrzny_padnie(conn):
    """Zapis z udanego bloku wewnętrznego ma wycofać się razem z blokiem zewnętrznym. Mutacja `conn.commit()`
    zamiast `RELEASE` na wyjściu z bloku wewnętrznego zatwierdziłaby ten zapis od razu, a `rollback` zewnętrznego
    by go nie cofnął. Ręcznie: jeden wiersz w bloku wewnętrznym, awaria po nim, w tabeli zero wierszy."""
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (1)")
            raise RuntimeError("awaria po bloku wewnętrznym")
    assert _ile(conn) == 0


def test_wyjatek_w_bloku_wewnetrznym_wycofuje_tylko_jego_czesc(conn):
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        with pytest.raises(ValueError):
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (2)")
                raise ValueError("tylko wewnętrzny")
        conn.execute("INSERT INTO t VALUES (3)")
    # Zostaje 1 i 3; 2 zostało wycofane do savepointu.
    assert sorted(r[0] for r in conn.execute("SELECT x FROM t")) == [1, 3]


def test_wyjatek_z_bloku_wewnetrznego_wycofuje_wszystko_gdy_nie_zlapany(conn):
    with pytest.raises(ValueError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (2)")
                raise ValueError("leci na zewnątrz")
    assert _ile(conn) == 0


def test_glebokosc_wraca_do_zera_takze_po_wyjatku(conn):
    assert glebokosc(conn) == 0
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            with transakcja(conn):
                raise RuntimeError("boom")
    assert glebokosc(conn) == 0
    assert not aktywna(conn)
    # Po wyjątku połączenie musi nadal nadawać się do pracy.
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (5)")
    assert _ile(conn) == 1


def test_po_zatwierdzeniu_odpala_sie_dopiero_po_commicie(conn):
    slad: list[str] = []
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        po_zatwierdzeniu(conn, lambda: slad.append("zapis-pliku"))
        assert slad == [], "akcja nie może wykonać się wewnątrz bloku"
    assert slad == ["zapis-pliku"]


def test_po_zatwierdzeniu_nie_odpala_sie_po_wycofaniu(conn):
    """Sedno zasada programu: rollback nie zostawia sierot na dysku."""
    slad: list[str] = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            po_zatwierdzeniu(conn, lambda: slad.append("zapis-pliku"))
            raise RuntimeError("awaria po zarejestrowaniu akcji")
    assert slad == []
    assert _ile(conn) == 0


def test_po_zatwierdzeniu_z_bloku_wewnetrznego_czeka_na_zewnetrzny(conn):
    slad: list[str] = []
    with transakcja(conn):
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: slad.append("wewnetrzny"))
        assert slad == []
    assert slad == ["wewnetrzny"]


def test_wycofany_blok_wewnetrzny_nie_zostawia_akcji_po_zatwierdzeniu(conn):
    """Zapis zarejestrowany w wewnętrznym bloku, który się wycofał, nie może wykonać się po commicie całej operacji:
    plik z odrzuconej części zostałby na dysku bez wiersza w bazie."""
    slad: list[str] = []
    with transakcja(conn):
        try:
            with transakcja(conn):
                po_zatwierdzeniu(conn, lambda: slad.append("A"))
                raise ValueError("odmowa pozycji")
        except ValueError:
            pass
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: slad.append("B"))
    assert slad == ["B"]


def test_po_zatwierdzeniu_poza_blokiem_wykonuje_sie_natychmiast(conn):
    slad: list[str] = []
    po_zatwierdzeniu(conn, lambda: slad.append("od-razu"))
    assert slad == ["od-razu"]


def test_kolejka_nie_wykonuje_sie_dwa_razy(conn):
    slad: list[str] = []
    with transakcja(conn):
        po_zatwierdzeniu(conn, lambda: slad.append("raz"))
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert slad == ["raz"]


def test_po_wycofaniu_odpala_sie_po_wycofaniu(conn):
    """Ślad po nieudanej próbie ma przeżyć wycofanie operacji."""
    slad: list[str] = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            po_wycofaniu(conn, lambda _: slad.append("proba-nieudana"))
            assert slad == [], "akcja nie może wykonać się wewnątrz bloku"
            raise RuntimeError("awaria")
    assert slad == ["proba-nieudana"]
    assert _ile(conn) == 0


def test_po_wycofaniu_nie_odpala_sie_po_udanym_commicie(conn):
    slad: list[str] = []
    with transakcja(conn):
        po_wycofaniu(conn, lambda _: slad.append("nie-powinno"))
    assert slad == []


def test_po_wycofaniu_moze_pisac_do_bazy_bo_blokada_juz_zwolniona(conn):
    """Sedno mechanizmu: dopiero po `rollback` zapis przechodzi.

    Z innego połączenia, w trakcie `BEGIN IMMEDIATE`, taki zapis kończy się
    `database is locked` — zmierzone. Kolejka odpala się po zwolnieniu
    blokady, więc ślad ląduje w bazie i tam zostaje.
    """
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            po_wycofaniu(conn, lambda _: conn.execute("INSERT INTO t VALUES (99)"))
            raise RuntimeError("awaria")
    assert [r[0] for r in conn.execute("SELECT x FROM t")] == [99]


def test_wyjatek_w_sladzie_nie_przeslania_pierwotnej_awarii(conn):
    def slad_pada(awaria: BaseException) -> None:
        raise OSError("dysk pełny")

    with pytest.raises(RuntimeError, match="pierwotna przyczyna"):
        with transakcja(conn):
            po_wycofaniu(conn, slad_pada)
            raise RuntimeError("pierwotna przyczyna")


def test_po_wycofaniu_z_bloku_wewnetrznego_czeka_na_zewnetrzny(conn):
    """Wycofanie samego bloku wewnętrznego nie jest jeszcze porażką
    operacji — zewnętrzny może ją dokończyć inną drogą."""
    slad: list[str] = []
    with transakcja(conn):
        with pytest.raises(ValueError):
            with transakcja(conn):
                po_wycofaniu(conn, lambda _: slad.append("wewnetrzny"))
                raise ValueError("tylko wewnętrzny")
        assert slad == []
        conn.execute("INSERT INTO t VALUES (1)")
    assert slad == [], "operacja jako całość się powiodła — nie ma porażki"
    assert _ile(conn) == 1


def test_sprzatanie_z_udanego_bloku_wewnetrznego_zostaje_dla_zewnetrznego(conn):
    """Plik z udanego bloku wewnętrznego zostaje na dysku, dopóki zewnętrzny blok się zatwierdza. Sprzątanie
    przepada wtedy bez wykonania."""
    slad: list[str] = []
    with transakcja(conn):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            sprzataj_po_wycofaniu(conn, lambda: slad.append("A"))
        assert slad == []
    assert slad == []
    assert _ile(conn) == 1


def test_sprzatanie_z_wycofanego_bloku_wewnetrznego_rusza_od_razu(conn):
    slad: list[str] = []
    with transakcja(conn):
        with pytest.raises(ValueError):
            with transakcja(conn):
                sprzataj_po_wycofaniu(conn, lambda: slad.append("B"))
                raise ValueError("odmowa")
        assert slad == ["B"]
        conn.execute("INSERT INTO t VALUES (1)")
    assert slad == ["B"]


def test_sprzatanie_z_udanego_bloku_wewnetrznego_rusza_gdy_zewnetrzny_padnie(conn):
    slad: list[str] = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            with transakcja(conn):
                sprzataj_po_wycofaniu(conn, lambda: slad.append("C"))
            raise RuntimeError("awaria")
    assert slad == ["C"]


def test_po_wycofaniu_poza_blokiem_nic_nie_robi(conn):
    slad: list[str] = []
    po_wycofaniu(conn, lambda _: slad.append("nie-powinno"))
    assert slad == []


def test_obie_kolejki_czyszcza_sie_miedzy_transakcjami(conn):
    slad: list[str] = []
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: slad.append("Z1"))
            po_wycofaniu(conn, lambda _: slad.append("W1"))
            raise RuntimeError("awaria")
    assert slad == ["W1"]
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert slad == ["W1"], "kolejki poprzedniej transakcji nie mogą wrócić"


class _PolaczenieZPadajacymCommitem(sqlite3.Connection):
    def commit(self) -> None:
        raise sqlite3.OperationalError("symulowana awaria zatwierdzenia")


def test_awaria_samego_commitu_wycofuje_i_zostawia_slad(tmp_path):
    """Blok skończył się bez wyjątku, ale `commit` padł — na przykład na
    pełnym dysku. Zapisy muszą zniknąć, kolejka „po zatwierdzeniu" ma się
    NIE odpalić, a ślad porażki ma powstać."""
    c = sqlite3.connect(
        tmp_path / "t.db",
        factory=_PolaczenieZPadajacymCommitem,
        isolation_level=None,
    )
    c.execute("CREATE TABLE t (x INTEGER)")
    slad: list[str] = []

    with pytest.raises(sqlite3.OperationalError):
        with transakcja(c):
            c.execute("INSERT INTO t VALUES (1)")
            po_zatwierdzeniu(c, lambda: slad.append("plik"))
            po_wycofaniu(c, lambda _: slad.append("porazka"))

    assert slad == ["porazka"]
    assert int(c.execute("SELECT count(*) FROM t").fetchone()[0]) == 0
    assert glebokosc(c) == 0
    c.close()


def test_wymagaj_aktywnej_blokuje_poza_transakcja(conn):
    with pytest.raises(BazaError) as e:
        wymagaj_aktywnej(conn, "Rezerwacja numeru faktury")
    assert "Rezerwacja numeru faktury" in str(e.value)
    assert "transakcja(conn)" in str(e.value)


def test_wymagaj_aktywnej_przepuszcza_w_transakcji(conn):
    with transakcja(conn):
        wymagaj_aktywnej(conn, "Rezerwacja numeru faktury")


def test_commit_w_srodku_bloku_zglasza_sie_glosno(conn):
    """Dowód negatywny — to jest pułapka, przez którą `conn.commit`
    w warstwie domenowej musiał zniknąć.

    `commit` kasuje savepoint, więc wycofanie nie ma do czego wrócić.
    Moduł zamienia to w jawny `BazaError` zamiast pozwolić,
    żeby część zapisów po cichu przetrwała wyjątek. Pierwotna przyczyna
    zostaje w `__cause__`, żeby nie zginęła.
    """
    with pytest.raises(BazaError) as e:
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (2)")
                conn.commit()  # zabronione — kasuje savepoint
                raise RuntimeError("awaria po cudzym commicie")
    assert "conn.commit()" in str(e.value)
    assert isinstance(e.value.__cause__, sqlite3.OperationalError)


def test_dwa_polaczenia_maja_niezalezne_liczniki(tmp_path):
    """GUI pracuje na własnym połączeniu w osobnym wątku — licznik
    głębokości nie może być współdzielony."""
    a = db.polacz(tmp_path / "t.db")
    a.execute("CREATE TABLE t (x INTEGER)")
    b = db.polacz(tmp_path / "t.db")
    with transakcja(a):
        assert glebokosc(a) == 1
        assert glebokosc(b) == 0


def test_blad_akcji_po_commicie_nie_gubi_pozostalych(conn):
    """Akcja po commicie, która padnie (np. zapis pliku), nie zabiera następnych.

    Na starej pętli pierwszy wyjątek przerywał ją: kolejka była już zdjęta, więc drugi plik nie wychodził na dysk."""
    zapisane: list[int] = []

    def pada() -> None:
        raise OSError("dysk pełny")

    with pytest.raises(OSError):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            po_zatwierdzeniu(conn, pada)
            po_zatwierdzeniu(conn, lambda: zapisane.append(2))
    assert _ile(conn) == 1
    assert zapisane == [2]


def test_po_commicie_pierwszenstwo_ma_blad_inny_niz_zaleglego_zapisu(conn):
    """Wyjątek inny niż `PlikWynikuError` idzie na wierzch, bo zaległy zapis ma swoją drogę (`plik ponow`).
    Pozostałe błędy trafiają do notatek wyjątku, a następne akcje dalej się wykonują."""
    zapisane: list[int] = []

    def zalegly() -> None:
        raise PlikWynikuError(wpis_id=7, sciezka=Path("UPO.xml"), przyczyna="zablokowany")

    def inny() -> None:
        raise OSError("dysk pełny")

    with pytest.raises(OSError) as blad:
        with transakcja(conn):
            po_zatwierdzeniu(conn, zalegly)
            po_zatwierdzeniu(conn, inny)
            po_zatwierdzeniu(conn, lambda: zapisane.append(3))
    assert zapisane == [3]
    assert len(blad.value.__notes__) == 1
    assert "PlikWynikuError" in blad.value.__notes__[0]


def test_po_commicie_sam_zalegly_zapis_podnosi_pierwszy_blad(conn):
    def zalegly(numer: int) -> None:
        raise PlikWynikuError(wpis_id=numer, sciezka=Path(f"{numer}.xml"), przyczyna="zablokowany")

    with pytest.raises(PlikWynikuError) as blad:
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: zalegly(1))
            po_zatwierdzeniu(conn, lambda: zalegly(2))
    assert blad.value.wpis_id == 1
