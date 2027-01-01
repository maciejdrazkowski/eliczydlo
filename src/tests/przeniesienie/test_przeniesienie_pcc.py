"""Przeniesienie czynności PCC z modułu pcc.

Stara baza powstaje z prawdziwych migracji 0181 i 0282, w katalogu tymczasowym, z danymi fikcyjnymi.
Wartości oczekiwane są przepisane z opisu, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.moduly.pcc.operacje import OPERACJE, Czynnosci
from eliczydlo.moduly.pcc import baza, usluga
from eliczydlo.przeniesienie.dowod import dowod
from eliczydlo.przeniesienie.ladowanie import zaladuj
from eliczydlo.przeniesienie.opis import sprawdz_kompletnosc, wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
MIGRACJE = KORZEN / "core" / "migrations"
OPIS = KORZEN / "przeniesienie" / "opisy" / "pcc.toml"
STARY_SCHEMAT = KORZEN / "przeniesienie" / "stary_schemat.tsv"
LOS_TABEL = KORZEN / "silnik" / "baza" / "los_tabel.tsv"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
TS_ZAPIS = "2026-11-05T09:00:00.000Z"
TS_COFNIECIE = "2026-11-06T10:00:00.000Z"


@pytest.fixture
def pary(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    kopia = tmp_path / "stara.sqlite"
    conn = sqlite3.connect(kopia)
    conn.executescript(
        """
        CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
        INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) VALUES (1, 'ENT-FIK-1', 'Firma fikcyjna', '');
        CREATE TABLE dziennik_zdarzen (
          id INTEGER PRIMARY KEY, ts TEXT, operacja TEXT, encja TEXT, dane_przed TEXT, dane_po TEXT,
          command_id TEXT, source TEXT, reason TEXT, entity_id TEXT, encja_id INTEGER);
        """
    )
    for plik in (MIGRACJE / "0181_czynnosc_cywilnoprawna.sql", MIGRACJE / "0282_czynnosc_pozyczka_wspolnika.sql"):
        conn.executescript(plik.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    yield kopia, tmp_path / "nowa.sqlite"


def _zapisz_stara(kopia: Path, rodzaj: str, dzien: str, grosze: int, pozyczkodawca: str | None) -> int:
    conn = sqlite3.connect(kopia)
    conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) VALUES (?, ?, ?, ?)",
        (rodzaj, dzien, grosze, pozyczkodawca),
    )
    nr = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_po, source, encja_id, entity_id) "
        "VALUES (?, 'czynnosc_cywilnoprawna.zapisz', 'czynnosc_cywilnoprawna', ?, 'cli', ?, 'ENT-FIK-1')",
        (TS_ZAPIS, json.dumps({"rodzaj": rodzaj, "data": dzien, "wartosc_grosze": grosze,
                               "pozyczkodawca": pozyczkodawca}), nr),
    )
    conn.commit()
    conn.close()
    return nr


def _wycofaj_stara(kopia: Path, nr: int, rodzaj: str, dzien: str, grosze: int, pozyczkodawca: str) -> None:
    conn = sqlite3.connect(kopia)
    conn.execute("DELETE FROM czynnosc_cywilnoprawna WHERE id = ?", (nr,))
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_przed, source, encja_id, entity_id, reason) "
        "VALUES (?, 'czynnosc_cywilnoprawna.wycofaj', 'czynnosc_cywilnoprawna', ?, 'cli', ?, 'ENT-FIK-1', 'pomyłka')",
        (TS_COFNIECIE, json.dumps({"rodzaj": rodzaj, "data": dzien, "wartosc_grosze": grosze,
                                   "pozyczkodawca": pozyczkodawca, "podatek_zl": 0}), nr),
    )
    conn.commit()
    conn.close()


def _przenies(kopia: Path, nowa: Path):  # type: ignore[no-untyped-def]
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    conn.execute("BEGIN IMMEDIATE")
    z = Zrodlo(polaczenie=sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True), konfiguracja={})
    wynik = zaladuj(z, conn, ("pcc", "rdzen_dziennik"), (), ZEGAR)
    conn.execute("COMMIT")
    conn.close()
    return wynik


def _zestaw(kopia: Path) -> None:
    _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-03-10", 300000, None)
    _zapisz_stara(kopia, "pozyczka_zaciagnieta", "2026-04-02", 250000, "inny")
    _zapisz_stara(kopia, "pozyczka_zaciagnieta", "2026-05-20", 800000, "wspolnik")
    _zapisz_stara(kopia, "pozyczka_udzielona", "2026-06-15", 120000, None)
    nr = _zapisz_stara(kopia, "pozyczka_zaciagnieta", "2026-07-01", 90000, "inny")
    _wycofaj_stara(kopia, nr, "pozyczka_zaciagnieta", "2026-07-01", 90000, "inny")


def test_opis_pokrywa_kazda_kolumne_starej_tabeli() -> None:
    schemat: dict[str, dict[str, str]] = {"czynnosc_cywilnoprawna": {}}
    for wiersz in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, kolumna, typ = wiersz.split("|")
        if tabela == "czynnosc_cywilnoprawna":
            schemat[tabela][kolumna] = typ
    los = {}
    for wiersz in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        stara, _, nowe, *_ = wiersz.split("|")
        los[stara] = (nowe,)
    assert sprawdz_kompletnosc((wczytaj(OPIS),), schemat, los) == ()


def test_przenosi_kazdy_rodzaj_i_wycofana_czynnosc(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    _zestaw(kopia)
    wynik = _przenies(kopia, nowa)
    assert wynik.odmowy == ()
    conn = sqlite3.connect(nowa)
    aktywne = conn.execute(
        "SELECT rodzaj, dzien, wartosc_gr, pozyczkodawca, obliczenie_id FROM czynnosc_cywilnoprawna "
        "WHERE cofa_id IS NULL AND id NOT IN (SELECT cofa_id FROM czynnosc_cywilnoprawna WHERE cofa_id IS NOT NULL) "
        "ORDER BY id"
    ).fetchall()
    # Rodzaje przechodzą na nazwy Enum, pożyczkodawca też, a przeniesienie nie ma obliczenia.
    assert aktywne == [
        ("ZAKUP_OD_OSOBY_PRYWATNEJ", "2026-03-10", 300000, None, None),
        ("POZYCZKA_ZACIAGNIETA", "2026-04-02", 250000, "INNY", None),
        ("POZYCZKA_ZACIAGNIETA", "2026-05-20", 800000, "WSPOLNIK", None),
        ("POZYCZKA_UDZIELONA", "2026-06-15", 120000, None, None),
    ]
    # Stary program o przewidziane podwyższenie nie pytał, więc kolumna zostaje pusta w każdym przeniesionym wierszu.
    assert conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna WHERE przewidziane_w_umowie IS NOT NULL").fetchone() == (0,)
    cofniecie = conn.execute(
        "SELECT c.cofa_id, c.powod_cofniecia, c.utworzono, k.id, k.utworzono, k.wartosc_gr "
        "FROM czynnosc_cywilnoprawna c JOIN czynnosc_cywilnoprawna k ON k.id = c.cofa_id "
        "WHERE c.cofa_id IS NOT NULL"
    ).fetchall()
    assert cofniecie == [(5, "Wycofane w starym programie", TS_COFNIECIE, 5, TS_ZAPIS, 90000)]
    conn.close()


def test_dowod_zgodny_i_wykrywa_zmiane_wartosci(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    _zestaw(kopia)
    _przenies(kopia, nowa)
    assert all(not t.roznice for t in dowod(kopia, nowa, (wczytaj(OPIS),)))
    conn = sqlite3.connect(nowa)
    conn.execute("DROP TRIGGER trg_czynnosc_cywilnoprawna_zmiana")
    conn.execute("UPDATE czynnosc_cywilnoprawna SET wartosc_gr = wartosc_gr + 1 WHERE id = 1")
    conn.commit()
    conn.close()
    wyniki = dowod(kopia, nowa, (wczytaj(OPIS),))
    assert any(r.kolumna == "wartosc_grosze" for t in wyniki for r in t.roznice)


def test_ostrzezenie_w_raporcie_i_zdanie_w_liscie(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    _zestaw(kopia)
    wynik = _przenies(kopia, nowa)
    ostrzezenia = [o for o in wynik.ostrzezenia if o.kod == "przeniesienie.pcc_bez_podatku"]
    # Liczy tylko czynności aktywne: cztery. Wycofana nie jest już do opłacenia.
    assert len(ostrzezenia) == 1 and ostrzezenia[0].liczba == 4
    assert usluga.ZDANIE_PRZENIESIONEJ in ostrzezenia[0].opis
    conn = sqlite3.connect(nowa)
    try:
        czynnosci = [usluga._czynnosc(_Kontekst(conn), w) for w in baza.lista(conn)]  # type: ignore[arg-type]
    finally:
        conn.close()
    assert len(czynnosci) == 4
    for czynnosc in czynnosci:
        assert czynnosc.podatek is None and czynnosc.termin is None
        assert czynnosc.zdanie_o_podatku == usluga.ZDANIE_PRZENIESIONEJ


def test_brak_danych_to_odmowa_z_numerem_wiersza(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    nr = _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-13-45", 100000, None)
    wynik = _przenies(kopia, nowa)
    odmowy = [o for o in wynik.odmowy if o.kod == "przeniesienie.zapis_odrzucony"]
    assert len(odmowy) == 1
    assert [z.stare_id for z in odmowy[0].zrodla] == [str(nr)]


def _dopisz_surowo(kopia: Path, rodzaj: str, dzien: str, grosze: int, pozyczkodawca: str | None, entity: str) -> int:
    """Wpis starej bazy, którego CHECK-i starego programu by nie przepuściły. Odmowa ma go złapać w przenoszeniu."""
    conn = sqlite3.connect(kopia)
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca, entity_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (rodzaj, dzien, grosze, pozyczkodawca, entity),
    )
    nr = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.commit()
    conn.close()
    return nr


@pytest.mark.parametrize(
    ("rodzaj", "dzien", "grosze", "pozyczkodawca", "entity"),
    [
        ("pozyczka_ujawniona", "2026-03-10", 100000, None, "ENT-FIK-1"),  # nieznany rodzaj
        ("zakup_od_osoby_prywatnej", "2026-03-10", 100000, "inny", "ENT-FIK-1"),  # pożyczkodawca przy zakupie
        ("pozyczka_zaciagnieta", "2026-03-10", 100000, None, "ENT-FIK-1"),  # pożyczka bez pożyczkodawcy
        ("zakup_od_osoby_prywatnej", "2026-13-45", 100000, None, "ENT-FIK-1"),  # data, której nie ma
        ("zakup_od_osoby_prywatnej", "2026-03-10", 0, None, "ENT-FIK-1"),  # wartość zero
        ("zakup_od_osoby_prywatnej", "2026-03-10", 100000, None, "ENT-OBCY-9"),  # cudzy podmiot
    ],
    ids=["rodzaj", "pozyczkodawca_nie_dotyczy", "brak_pozyczkodawcy", "data", "wartosc", "obcy_podmiot"],
)
def test_odmowa_czynnosci_wskazuje_jej_wiersz(
    pary: tuple[Path, Path], rodzaj: str, dzien: str, grosze: int, pozyczkodawca: str | None, entity: str
) -> None:
    kopia, nowa = pary
    nr = _dopisz_surowo(kopia, rodzaj, dzien, grosze, pozyczkodawca, entity)
    wynik = _przenies(kopia, nowa)
    kod = "przeniesienie.obcy_podmiot" if entity != "ENT-FIK-1" else "przeniesienie.zapis_odrzucony"
    odmowy = [o for o in wynik.odmowy if o.kod == kod]
    assert len(odmowy) == 1, [o.kod for o in wynik.odmowy]
    assert [(z.stara_tabela, z.stare_id) for z in odmowy[0].zrodla] == [("czynnosc_cywilnoprawna", str(nr))]
    conn = sqlite3.connect(nowa)
    assert conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize(
    ("dane_przed", "encja_id", "kod"),
    [
        (None, 999, "przeniesienie.zapis_odrzucony"),  # wycofanie bez treści z chwili cofnięcia
        ('{"rodzaj": "zakup_od_osoby_prywatnej"}', None, "przeniesienie.zapis_odrzucony"),  # bez numeru czynności
        ('{"rodzaj": "zakup_od_osoby_prywatnej"}', 999, "przeniesienie.zapis_odrzucony"),  # czynności nie było
    ],
    ids=["bez_treści", "bez_numeru", "bez_zapisu"],
)
def test_wycofanie_bez_zapisu_wskazuje_wiersz_dziennika(
    pary: tuple[Path, Path], dane_przed: str | None, encja_id: int | None, kod: str
) -> None:
    kopia, nowa = pary
    conn = sqlite3.connect(kopia)
    conn.execute(
        "INSERT INTO dziennik_zdarzen (id, ts, operacja, encja, dane_przed, source, encja_id, entity_id, reason) "
        "VALUES (77, ?, 'czynnosc_cywilnoprawna.wycofaj', 'czynnosc_cywilnoprawna', ?, 'cli', ?, 'ENT-FIK-1', 'pomyłka')",
        (TS_COFNIECIE, dane_przed, encja_id),
    )
    conn.commit()
    conn.close()
    wynik = _przenies(kopia, nowa)
    odmowy = [o for o in wynik.odmowy if o.kod == kod]
    assert len(odmowy) == 1, [o.kod for o in wynik.odmowy]
    assert [(z.stara_tabela, z.stare_id) for z in odmowy[0].zrodla] == [("dziennik_zdarzen", "77")]


def test_lista_operacji_pokazuje_uwage_przy_czynnosci_przeniesionej(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    _zestaw(kopia)
    _przenies(kopia, nowa)
    conn = sqlite3.connect(nowa)
    try:
        kontekst = SimpleNamespace(conn=conn)
        op = next(o for o in OPERACJE if o.klucz == "pcc.czynnosci")
        # Kolumna istnieje w opisie wyniku operacji, z nagłówkiem „Uwaga”, a pusta wartość nie pokazuje „brak”.
        kolumny = {k.nazwa: k for k in op.wynik.kolumny}
        assert kolumny["zdanie_o_podatku"].naglowek == "Uwaga"
        assert kolumny["zdanie_o_podatku"].brak == ""
        wynik = op.wykonaj(kontekst, Czynnosci())
    finally:
        conn.close()
    assert len(wynik.czynnosci) == 4
    for czynnosc in wynik.czynnosci:
        # Wiersz wyniku operacji niesie to samo zdanie, które zobaczy strona i CLI.
        assert getattr(czynnosc, kolumny["zdanie_o_podatku"].nazwa) == usluga.ZDANIE_PRZENIESIONEJ
        assert czynnosc.podatek is None


class _Kontekst:
    """Usługa czyta z kontekstu tylko połączenie, gdy czynność ma obliczenie. Przeniesiona go nie ma."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
