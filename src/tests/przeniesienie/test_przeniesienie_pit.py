"""Przeniesienie informacji PIT-11, PIT-11A i PIT-40A z modułu pit.

Stara baza powstaje z prawdziwych migracji 0046 i 0344, w katalogu tymczasowym, z danymi fikcyjnymi.
Wartości oczekiwane są przepisane z opisu kroku, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie import opis
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, WyborSprawy, id_sprawy
from eliczydlo.przeniesienie.moduly.pit import SPRAWA_WSPOLNIKA, TABELA, informacje
from eliczydlo.przeniesienie.opis import sprawdz_kompletnosc, wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
MIGRACJE = KORZEN / "core" / "migrations"
OPIS = KORZEN / "przeniesienie" / "opisy" / "pit.toml"
STARY_SCHEMAT = KORZEN / "przeniesienie" / "stary_schemat.tsv"
LOS_TABEL = KORZEN / "silnik" / "baza" / "los_tabel.tsv"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
# Fikcyjne NIP-y: pierwszy ma poprawną cyfrę kontrolną, drugi tylko ma dziesięć cyfr.
NIP = "1234563218"
NIP_ZLA_CYFRA = "1234563219"
UTWORZONO_STARE = "2027-01-01 08:00:00"
UTWORZONO_NOWE = "2027-01-01T08:00:00.000Z"


@pytest.fixture
def stara(tmp_path: Path) -> Path:
    kopia = tmp_path / "stara.sqlite"
    conn = sqlite3.connect(kopia)
    # Kartoteka osób starego programu, z której przenosi się osoby przed informacjami.
    conn.execute("CREATE TABLE ubezpieczony (id INTEGER PRIMARY KEY, imie TEXT, nazwisko TEXT, rola TEXT)")
    # Wyzwalacz z migracji czyta podmiot, więc stary program ma tę tabelę; test podaje entity_id w każdym wierszu.
    conn.execute("CREATE TABLE podmiot (entity_id TEXT NOT NULL)")
    for plik in (MIGRACJE / "0046_informacje_pit.sql", MIGRACJE / "0344_pit36_stan_cywilny_malzonek_osobno.sql"):
        conn.executescript(plik.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return kopia


def _wstaw_stara(
    kopia: Path,
    *,
    id_: int,
    przychod: str = "10000.00",
    koszty: str = "1000.00",
    dochod: str = "9000.00",
    nip: str = NIP,
    zaliczka: str = "120.50",
    skladki: str = "1000.10",
    uwagi: str | None = None,
) -> None:
    conn = sqlite3.connect(kopia)
    conn.execute(
        "INSERT INTO informacja_pit (id, rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, przychod, "
        "koszty_uzyskania, dochod, zaliczka, skladki_spoleczne, uwagi, utworzono, entity_id) "
        "VALUES (?, 2026, 'PIT-11', 'Płatnik fikcyjny', ?, 'stosunek_pracy', ?, ?, ?, ?, ?, ?, ?, 'ENT-FIK-1')",
        (id_, nip, przychod, koszty, dochod, zaliczka, skladki, uwagi, UTWORZONO_STARE),
    )
    conn.commit()
    conn.close()


def _wstaw_kartoteke(kopia: Path, osoby: tuple[tuple[int, str, str, str], ...]) -> None:
    conn = sqlite3.connect(kopia)
    conn.executemany("INSERT INTO ubezpieczony (id, imie, nazwisko, rola) VALUES (?, ?, ?, ?)", osoby)
    conn.commit()
    conn.close()


def _stary_zrodlo(kopia: Path, konfiguracja: dict[str, object]) -> Zrodlo:
    polaczenie = sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True)
    return Zrodlo(polaczenie=polaczenie, konfiguracja=konfiguracja)


def _przenies(
    tmp_path: Path,
    kopia: Path,
    *,
    konfiguracja: dict[str, object],
    osoby: tuple[int, ...] = (),
    wybory: tuple[WyborSprawy, ...] = (),
) -> tuple[Cel, sqlite3.Connection]:
    # Każdy przebieg ma własną nową bazę, bo test porównuje wynik jednego ładowania z pustą bazą.
    nowa = tmp_path / f"nowa-{len(list(tmp_path.glob('nowa-*.sqlite')))}.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    conn.execute("BEGIN IMMEDIATE")
    c = Cel(conn, wybory, ZEGAR)
    # Osoby kartoteki wchodzą do `Cel` tak, jak robi to moduł rdzen, bo przeniesienie pyta o ich nowe numery.
    for osoba in osoby:
        c.wstaw(
            "osoba",
            {"imie": "Anna", "nazwisko": "Fikcyjna", "rola": "wlasciciel"},
            zrodla=(Pochodzenie("ubezpieczony", str(osoba)),),
            id=osoba,
        )
    z = _stary_zrodlo(kopia, konfiguracja)
    informacje(z, c)
    z.polaczenie.close()
    conn.execute("COMMIT")
    return c, conn


def _jdg() -> dict[str, object]:
    return {"firma": {"forma_prawna": "jdg"}}


def _spolka_cywilna() -> dict[str, object]:
    return {"firma": {"forma_prawna": "sp_cywilna"}}


def test_opis_pokrywa_kazda_kolumne_starej_tabeli() -> None:
    schemat: dict[str, dict[str, str]] = {TABELA: {}}
    for wiersz in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, kolumna, typ = wiersz.split("|")
        if tabela == TABELA:
            schemat[tabela][kolumna] = typ
    los: dict[str, tuple[str, ...]] = {}
    for wiersz in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        stara_nazwa, _, nowe, *_ = wiersz.split("|")
        los[stara_nazwa] = (nowe,)
    assert sprawdz_kompletnosc((wczytaj(OPIS),), schemat, los) == ()


def test_jdg_informacja_przenosi_kwoty_w_groszach_i_strefe_czasu(stara: Path, tmp_path: Path) -> None:
    _wstaw_stara(stara, id_=1)
    c, conn = _przenies(tmp_path, stara, konfiguracja=_jdg())
    assert c.sprawy == ()
    wiersz = conn.execute(
        "SELECT id, rok, osoba_id, rodzaj, platnik_nip, zrodlo, przychod_gr, koszty_gr, zaliczka_gr, "
        "skladki_spoleczne_gr, zwolnione_gr, utworzono FROM informacja_pit"
    ).fetchone()
    # JDG nie ma osoby w starym wierszu, więc osoba zostaje pusta, a przychód przechodzi z 10000.00 na 1000000 gr.
    assert wiersz == (1, 2026, None, "PIT-11", NIP, "stosunek_pracy", 1000000, 100000, 12050, 100010, None, UTWORZONO_NOWE)
    conn.close()


def test_nip_ze_zla_cyfra_kontrolna_przechodzi_bez_zmian(stara: Path, tmp_path: Path) -> None:
    _wstaw_stara(stara, id_=1, nip=NIP_ZLA_CYFRA)
    c, conn = _przenies(tmp_path, stara, konfiguracja=_jdg())
    assert conn.execute("SELECT platnik_nip FROM informacja_pit WHERE id = 1").fetchone() == (NIP_ZLA_CYFRA,)
    assert c.odmowy == ()
    conn.close()


def test_roznica_dochodu_odmawia_bez_przyjecia_roznicy(stara: Path, tmp_path: Path) -> None:
    # Stary dochód 8500.00 przy przychodzie 10000.00 i kosztach 1000.00 różni się od wyliczonych 9000.00.
    # Kwoty nie przyjmuje się jako różnicy, więc informacja zostaje odmowa, a nie przyjęta różnica.
    _wstaw_stara(stara, id_=1, dochod="8500.00")
    c, conn = _przenies(tmp_path, stara, konfiguracja=_jdg())
    assert c.sprawy == ()
    assert c.przyjete == ()
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone() == (0,)
    (odmowa,) = c.odmowy
    assert odmowa.kod == "przeniesienie.zapis_odrzucony"
    assert "8500.00" in odmowa.opis
    assert "9000.00" in odmowa.opis
    assert "Płatnik fikcyjny" in odmowa.opis
    assert "2026" in odmowa.opis
    conn.close()


def test_spolka_cywilna_pyta_o_osobe_i_rozdziela_dwoch_wspolnikow(stara: Path, tmp_path: Path) -> None:
    _wstaw_stara(stara, id_=1, przychod="5000.00", koszty="0.00", dochod="5000.00")
    _wstaw_stara(stara, id_=2, przychod="7000.00", koszty="200.00", dochod="6800.00")
    osoby = (11, 12)
    _wstaw_kartoteke(stara, ((11, "Anna", "Fikcyjna", "wlasciciel"), (12, "Bartek", "Fikcyjny", "wlasciciel")))
    zrodlo_1 = (Pochodzenie(TABELA, "1"),)
    zrodlo_2 = (Pochodzenie(TABELA, "2"),)

    # Bez odpowiedzi nie ma żadnego wiersza: każda informacja dostaje własną sprawę o osobę.
    c, conn = _przenies(tmp_path, stara, konfiguracja=_spolka_cywilna(), osoby=osoby)
    assert {s.sprawa for s in c.sprawy} == {
        id_sprawy(SPRAWA_WSPOLNIKA, zrodlo_1),
        id_sprawy(SPRAWA_WSPOLNIKA, zrodlo_2),
    }
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone() == (0,)
    conn.close()

    # Pierwsza informacja należy do pierwszej osoby, druga do drugiej, więc żadna nie trafia do cudzego zeznania.
    wybory = (
        WyborSprawy(id_sprawy(SPRAWA_WSPOLNIKA, zrodlo_1), str(osoby[0]), "Wspólnik A."),
        WyborSprawy(id_sprawy(SPRAWA_WSPOLNIKA, zrodlo_2), str(osoby[1]), "Wspólnik B."),
    )
    c, conn = _przenies(tmp_path, stara, konfiguracja=_spolka_cywilna(), osoby=osoby, wybory=wybory)
    assert c.sprawy == ()
    wiersze = dict(conn.execute("SELECT id, osoba_id FROM informacja_pit").fetchall())
    assert wiersze == {1: osoby[0], 2: osoby[1]}
    conn.close()


def test_kontrole_zgadzaja_sie_co_do_grosza(stara: Path, tmp_path: Path) -> None:
    _wstaw_stara(stara, id_=1, przychod="10000.00", koszty="1000.00", dochod="9000.00", zaliczka="120.50")
    _wstaw_stara(stara, id_=2, przychod="250.75", koszty="0.25", dochod="250.50", skladki="1000.10", uwagi="Fikcyjne")
    _c, conn = _przenies(tmp_path, stara, konfiguracja=_jdg())
    stary = sqlite3.connect(stara)
    opis.zarejestruj(stary)
    try:
        for kontrola in wczytaj(OPIS).kontrole:
            (po_starym,) = stary.execute(kontrola.stary).fetchone()
            (po_nowym,) = conn.execute(kontrola.nowy).fetchone()
            assert po_starym == po_nowym, kontrola.nazwa
    finally:
        stary.close()
        conn.close()


def test_spolka_cywilna_lista_ma_tylko_wlascicieli_z_legenda(stara: Path, tmp_path: Path) -> None:
    # Kartoteka ma dwóch właścicieli, pracownika i osobę współpracującą. Na liście do PIT-11 zostają tylko właściciele.
    _wstaw_stara(stara, id_=1, przychod="5000.00", koszty="0.00", dochod="5000.00")
    _wstaw_kartoteke(
        stara,
        (
            (11, "Anna", "Fikcyjna", "wlasciciel"),
            (12, "Bartek", "Fikcyjny", "wlasciciel"),
            (13, "Celina", "Fikcyjna", "pracownik"),
            (14, "Dorota", "Fikcyjna", "osoba_wspolpracujaca"),
        ),
    )
    c, conn = _przenies(tmp_path, stara, konfiguracja=_spolka_cywilna(), osoby=(11, 12, 13, 14))
    (sprawa,) = c.sprawy
    assert sprawa.wybory == ("11", "12")
    assert "Płatnik fikcyjny" in sprawa.opis
    assert "2026" in sprawa.opis
    assert "5000.00" in sprawa.opis
    assert "11 = Anna Fikcyjna" in sprawa.opis
    assert "12 = Bartek Fikcyjny" in sprawa.opis
    assert "Celina" not in sprawa.opis
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone() == (0,)
    conn.close()


def test_spolka_cywilna_bez_wlasciciela_odmawia_z_poleceniem(stara: Path, tmp_path: Path) -> None:
    # Kartoteka ma tylko pracownika, więc nie ma kogo wskazać. Przeniesienie nie zgaduje i odmawia.
    _wstaw_stara(stara, id_=1, przychod="5000.00", koszty="0.00", dochod="5000.00")
    _wstaw_kartoteke(stara, ((21, "Celina", "Fikcyjna", "pracownik"),))
    c, conn = _przenies(tmp_path, stara, konfiguracja=_spolka_cywilna(), osoby=(21,))
    assert c.sprawy == ()
    (odmowa,) = c.odmowy
    assert odmowa.kod == "przeniesienie.zapis_odrzucony"
    assert "Lista osób z rolą właściciela jest pusta" in odmowa.opis
    assert "Uzupełnij" in odmowa.co_dalej
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone() == (0,)
    conn.close()
