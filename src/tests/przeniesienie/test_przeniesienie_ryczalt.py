"""Przeniesienie ewidencji ryczałtu: wpis, storno, poprawka, najem i dowód sum.

Stara baza jest fikcyjna i leży w katalogu tymczasowym. Wartości oczekiwane są przepisane z opisu przykładów
reguly, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, dowod
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.opis import sprawdz_kompletnosc, wczytaj, zarejestruj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
OPIS = KORZEN / "przeniesienie" / "opisy" / "ryczalt.toml"
STARY_SCHEMAT = KORZEN / "przeniesienie" / "stary_schemat.tsv"
LOS_TABEL = KORZEN / "silnik" / "baza" / "los_tabel.tsv"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))

STARA_BAZA = """
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL);
INSERT INTO podmiot (id, entity_id) VALUES (1, 'ENT-FIK-1');
CREATE TABLE ryczalt_przychod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_wpisu TEXT NOT NULL,
  data_uzyskania TEXT NOT NULL,
  numer_dowodu TEXT NOT NULL,
  kwota TEXT NOT NULL,
  punkt TEXT NOT NULL,
  stawka_procent TEXT NOT NULL,
  korygowany_id INTEGER REFERENCES ryczalt_przychod (id),
  entity_id TEXT NOT NULL DEFAULT '',
  podmiot_powiazany INTEGER,
  najem_prywatny INTEGER,
  nr_ksef TEXT,
  kontrahent_kraj TEXT,
  kontrahent_id TEXT,
  bez_kontrahenta INTEGER,
  zdjeto_z_id INTEGER
);
"""


def _stara(plik: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(plik)
    conn.executescript(STARA_BAZA)
    return conn


def _dodaj(
    stara: sqlite3.Connection,
    *,
    data: str,
    kwota: str,
    punkt: str = "5",
    najem: int | None = None,
    stawka: str = "8.5",
    korygowany: int | None = None,
    zdjeto: int | None = None,
) -> int:
    kursor = stara.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, "
        "korygowany_id, entity_id, podmiot_powiazany, najem_prywatny, nr_ksef, kontrahent_kraj, kontrahent_id, "
        "bez_kontrahenta, zdjeto_z_id) "
        "VALUES (?, ?, 'FIKC/01', ?, ?, ?, ?, 'ENT-FIK-1', 0, ?, NULL, 'PL', 'KONTR-1', 0, ?)",
        (data, data, kwota, punkt, stawka, korygowany, najem, zdjeto),
    )
    stara.commit()
    return int(kursor.lastrowid or 0)


def _przenies(
    tmp_path: Path,
    stara: Path,
    nazwa: str,
    wybory: tuple[WyborSprawy, ...] = (),
) -> tuple[WynikLadowania, Path]:
    nowa = tmp_path / f"{nazwa}.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    # Tak jak budowa przed ładowaniem: klucze obce wyłączone, a naruszenia zgłasza `zaladuj` jako odmowy.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    zrodlo = Zrodlo(
        polaczenie=sqlite3.connect(f"{stara.resolve().as_uri()}?mode=ro", uri=True),
        konfiguracja={},
    )
    try:
        wynik = zaladuj(zrodlo, conn, ("ryczalt",), wybory, ZEGAR)
        conn.execute("COMMIT")
    finally:
        zrodlo.zamknij()
        conn.close()
    return wynik, nowa


def _dowod(stara: Path, nowa: Path, wynik: WynikLadowania) -> tuple[DowodTabeli, ...]:
    return dowod(stara, nowa, (wczytaj(OPIS),), przyjete=wynik.przyjete)


def _odtworzone(nowa: Path) -> dict[int, dict[str, object]]:
    """Wiersze zwrócone przez odtworzenie z opisu, po numerze wiersza."""
    opis = wczytaj(OPIS).tabele[0]
    conn = sqlite3.connect(nowa)
    try:
        zarejestruj(conn)
        kursor = conn.execute(opis.odtworzenie)
        nazwy = [kolumna[0] for kolumna in kursor.description]
        return {int(wiersz[0]): dict(zip(nazwy, wiersz, strict=True)) for wiersz in kursor.fetchall()}
    finally:
        conn.close()


def _wiersze(nowa: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(nowa)
    try:
        return [tuple(wiersz) for wiersz in conn.execute(zapytanie).fetchall()]
    finally:
        conn.close()


def test_opis_pokrywa_kazda_kolumne_starej_tabeli() -> None:
    schemat: dict[str, dict[str, str]] = {"ryczalt_przychod": {}}
    for wiersz in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, kolumna, typ = wiersz.split("|")
        if tabela == "ryczalt_przychod":
            schemat[tabela][kolumna] = typ
    los: dict[str, tuple[str, ...]] = {}
    for wiersz in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        stara, _, nowe, *_ = wiersz.split("|")
        los[stara] = (nowe,)
    assert sprawdz_kompletnosc((wczytaj(OPIS),), schemat, los) == ()


def test_przyklad_x1_wpis_i_korekta_czesciowa_jest_poprawka(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis = _dodaj(stara, data="2026-03-10", kwota="1000.00")
    _dodaj(stara, data="2026-03-10", kwota="-400.00", korygowany=wpis)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "x1")

    assert wynik.odmowy == ()
    assert wynik.sprawy == ()
    assert _wiersze(
        nowa, "SELECT id, rodzaj_zapisu, rodzaj_wpisu, kwota_gr, koryguje_id, dotyczy_id FROM ryczalt_przychod ORDER BY id"
    ) == [(1, "pierwotny", "przychod", 100000, None, None), (2, "poprawka", "zmniejszenie", -40000, 1, 1)]
    assert _wiersze(nowa, "SELECT SUM(kwota_gr) FROM ryczalt_przychod") == [(60000,)]
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


def test_przyklad_x2_korekta_cala_tej_samej_daty_jest_stornem(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis = _dodaj(stara, data="2026-03-10", kwota="1000.00")
    _dodaj(stara, data="2026-03-10", kwota="-1000.00", korygowany=wpis)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "x2")

    assert wynik.odmowy == ()
    assert _wiersze(
        nowa, "SELECT id, rodzaj_zapisu, rodzaj_wpisu, kwota_gr, koryguje_id, dotyczy_id FROM ryczalt_przychod ORDER BY id"
    ) == [(1, "pierwotny", "przychod", 100000, None, None), (2, "storno", "przychod", -100000, 1, None)]
    assert _wiersze(nowa, "SELECT SUM(kwota_gr) FROM ryczalt_przychod") == [(0,)]
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


def test_przyklad_x3_cala_korekta_z_inna_data_jest_poprawka(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis = _dodaj(stara, data="2026-05-12", kwota="1000.00")
    _dodaj(stara, data="2026-06-03", kwota="-1000.00", korygowany=wpis)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "x3")

    assert wynik.odmowy == ()
    assert _wiersze(
        nowa, "SELECT rodzaj_zapisu, kwota_gr, koryguje_id FROM ryczalt_przychod ORDER BY id"
    ) == [("pierwotny", 100000, None), ("poprawka", -100000, 1)]
    assert _wiersze(
        nowa,
        "SELECT substr(data_uzyskania, 1, 7), SUM(kwota_gr) FROM ryczalt_przychod GROUP BY 1 ORDER BY 1",
    ) == [("2026-05", 100000), ("2026-06", -100000)]
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


@pytest.mark.parametrize("wybor", ["dzialalnosc", "najem_prywatny"])
def test_przyklad_x4_punkt_4_bez_najmu_pyta_i_po_wyborze_daje_zrodlo(tmp_path: Path, wybor: str) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj(stara, data="2026-06-01", kwota="500.00", punkt="4")
    stara.close()

    bez_wyboru, _ = _przenies(tmp_path, stara_plik, f"x4-bez-{wybor}")

    assert [s.kod for s in bez_wyboru.sprawy] == ["ryczalt.najem_nieustalony"]
    assert bez_wyboru.sprawy[0].wybory == ("dzialalnosc", "najem_prywatny")
    assert bez_wyboru.odmowy == ()

    odpowiedz = WyborSprawy(sprawa=bez_wyboru.sprawy[0].sprawa, wybor=wybor, powod="Potwierdzone w starym programie.")
    wynik, nowa = _przenies(tmp_path, stara_plik, f"x4-{wybor}", (odpowiedz,))

    assert wynik.sprawy == ()
    assert _wiersze(nowa, "SELECT zrodlo FROM ryczalt_przychod") == [(wybor,)]
    # Różnicę najmu przyjęto za wyborem użytkownika, więc dowód ma ją za zgodną.
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


def test_przyklad_x5_stawka_jako_ulamek_i_odtworzenie(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis = _dodaj(stara, data="2026-03-10", kwota="1000.00", punkt="5", stawka="8.5")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "x5")

    assert wynik.sprawy == ()
    assert _wiersze(nowa, "SELECT zrodlo, stawka_przeniesiona FROM ryczalt_przychod") == [("dzialalnosc", "0.085")]
    odtworzony = _odtworzone(nowa)[wpis]
    assert odtworzony["najem_prywatny"] is None
    assert Decimal(str(odtworzony["stawka_procent"])) == Decimal("8.5")
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


def test_przyklad_x6_dwa_wskazania_korekty_zostaja_zachowane(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    korygowany = _dodaj(stara, data="2026-07-01", kwota="500.00", punkt="4", najem=1)
    zdjeto = _dodaj(stara, data="2026-07-01", kwota="300.00", punkt="4", najem=1)
    korekta = _dodaj(
        stara, data="2026-07-01", kwota="-100.00", punkt="4", najem=1, korygowany=korygowany, zdjeto=zdjeto
    )
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "x6")

    assert wynik.odmowy == ()
    assert _wiersze(
        nowa,
        f"SELECT rodzaj_zapisu, rodzaj_wpisu, koryguje_id, dotyczy_id, uwagi FROM ryczalt_przychod WHERE id = {korekta}",
    ) == [("poprawka", "zmniejszenie", korygowany, zdjeto, None)]
    odtworzony = _odtworzone(nowa)[korekta]
    assert odtworzony["korygowany_id"] == korygowany
    assert odtworzony["zdjeto_z_id"] == zdjeto
    assert all(t.zgodna for t in _dowod(stara_plik, nowa, wynik))


def test_sumy_przed_i_po_przeniesieniu_sa_rowne(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis_a = _dodaj(stara, data="2026-03-10", kwota="1000.00")
    _dodaj(stara, data="2026-03-10", kwota="-400.00", korygowany=wpis_a)
    _dodaj(stara, data="2026-04-02", kwota="200.00", punkt="4", najem=1)
    wpis_c = _dodaj(stara, data="2027-01-05", kwota="50.00")
    _dodaj(stara, data="2027-01-05", kwota="-50.00", korygowany=wpis_c)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "sumy")

    assert wynik.odmowy == ()
    dowody = _dowod(stara_plik, nowa, wynik)
    assert all(t.zgodna for t in dowody)
    # Grosze sumuje się po roku i punkcie, a dopiero potem zamienia na złote.
    oczekiwana = "2026 4 200.00; 2026 5 600.00; 2027 5 0.00"
    assert [(s.przed, s.po) for t in dowody for s in t.sumy] == [(oczekiwana, oczekiwana)]


def test_celowo_zmieniona_kwota_zaburza_sumy(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    wpis = _dodaj(stara, data="2026-03-10", kwota="1000.00")
    _dodaj(stara, data="2026-03-10", kwota="-400.00", korygowany=wpis)
    stara.close()
    wynik, nowa = _przenies(tmp_path, stara_plik, "zmieniona")

    # Kwota zmieniona po przeniesieniu: sumy przed i po muszą się rozjechać i dowód to pokazać.
    stara = sqlite3.connect(stara_plik)
    stara.execute("UPDATE ryczalt_przychod SET kwota = '1000.01' WHERE id = ?", (wpis,))
    stara.commit()
    stara.close()

    dowody = _dowod(stara_plik, nowa, wynik)
    assert not all(t.zgodna for t in dowody)
    assert any(not s.zgodna for t in dowody for s in t.sumy)
    assert any(r.kolumna == "kwota" and r.klucz == str(wpis) for t in dowody for r in t.roznice)
