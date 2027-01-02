"""Przeniesienie złożeń i kopii zapasowych z modułu rdzen: słowniki, kwoty w groszach i odtworzenie.

Każdy test działa na małej starej bazie i nowej bazie w katalogu tymczasowym. Dane są fikcyjne.
Wartości oczekiwane są wpisane ręcznie, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
import tomllib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo.przeniesienie.moduly.rdzen as rdzen_modul
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.moduly import rdzen_dokumenty
from eliczydlo.przeniesienie.opis import zarejestruj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
OPIS_RDZEN = Path(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml"

NOWE_TABELE = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE zlozenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kanal TEXT NOT NULL, rodzaj TEXT NOT NULL, okres TEXT, identyfikator TEXT,
  numer_dokumentu INTEGER, kwota_gr INTEGER, zlozono TEXT NOT NULL, status TEXT NOT NULL, zrodlo TEXT NOT NULL,
  sciezka_potwierdzenia TEXT, sha256_pliku TEXT, uwagi TEXT, utworzono TEXT NOT NULL);
CREATE TABLE kopia_zapasowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, udane INTEGER NOT NULL, nazwa_pliku TEXT, sha256 TEXT,
  rozmiar INTEGER, lokalizacja TEXT, szczegoly TEXT, wykonano TEXT NOT NULL, utworzono TEXT NOT NULL);
"""


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.execute(
        "CREATE TABLE zlozenie (id INTEGER PRIMARY KEY, kanal TEXT, rodzaj TEXT, okres TEXT, identyfikator TEXT, "
        "numer_dokumentu INTEGER, kwota TEXT, zlozono TEXT, status TEXT, zrodlo TEXT, sciezka_potwierdzenia TEXT, "
        "sha256_pliku TEXT, uwagi TEXT, utworzono TEXT)"
    )
    conn.execute(
        "CREATE TABLE kopia_zapasowa (id INTEGER PRIMARY KEY, rodzaj TEXT, udane INTEGER, nazwa_pliku TEXT, "
        "sha256 TEXT, rozmiar_bajtow INTEGER, lokalizacja TEXT, szczegoly TEXT, wykonano_ts TEXT)"
    )
    yield conn
    conn.close()


@pytest.fixture
def nowa_baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    zarejestruj(conn)
    conn.executescript(NOWE_TABELE)
    yield conn
    conn.close()


def _zlozenie(
    stara: sqlite3.Connection,
    id_: int,
    *,
    kanal: str = "ceidg",
    status: str = "przyjete",
    zrodlo: str = "recznie",
    kwota: str | None = "1230.00",
) -> None:
    stara.execute(
        "INSERT INTO zlozenie (id, kanal, rodzaj, okres, identyfikator, numer_dokumentu, kwota, zlozono, status, "
        "zrodlo, sciezka_potwierdzenia, sha256_pliku, uwagi, utworzono) "
        "VALUES (?, ?, 'CIT-8', '2026', 'UPO-7', 3, ?, '2027-01-02 09:00:00', ?, ?, NULL, NULL, NULL, "
        "'2027-01-02 09:00:00')",
        (id_, kanal, kwota, status, zrodlo),
    )


def _kopia(stara: sqlite3.Connection, id_: int, rodzaj: str, udane: int = 1, rozmiar: int = 2048) -> None:
    stara.execute(
        "INSERT INTO kopia_zapasowa (id, rodzaj, udane, nazwa_pliku, sha256, rozmiar_bajtow, lokalizacja, szczegoly, "
        "wykonano_ts) VALUES (?, ?, ?, 'kopia.sqlite', 'ab12', ?, 'dysk-testowy', NULL, '2027-01-02 10:00:00')",
        (id_, rodzaj, udane, rozmiar),
    )


def _przenies_zlozenia(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> Cel:
    cel = Cel(nowa, (), ZEGAR)
    rdzen_dokumenty.zlozenia(Zrodlo(polaczenie=stara, konfiguracja={}), cel)
    return cel


def _przenies_kopie(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> Cel:
    cel = Cel(nowa, (), ZEGAR)
    rdzen_dokumenty.kopie(Zrodlo(polaczenie=stara, konfiguracja={}), cel)
    return cel


def _wiersze(baza: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(wiersz) for wiersz in baza.execute(sql).fetchall()]


def _odtworzenie(tabela: str) -> str:
    opis = tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))
    return next(t["odtworzenie"] for t in opis["tabela"] if t["stara"] == tabela)


def test_zlozenie_przenosi_slowniki_i_kwote_w_groszach(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, kanal="ceidg", status="przyjete", zrodlo="recznie", kwota="1230.00")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT kanal, rodzaj, status, zrodlo, kwota_gr FROM zlozenie") == [
        ("ceidg", "CIT-8", "przyjete", "recznie", 123000)
    ]


def test_zlozenie_nieznany_status_to_odmowa_bez_wiersza(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, status="w_toku")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM zlozenie") == [(0,)]


def test_zlozenie_czas_przenosi_sie_jako_chwila_utc_z_warszawy(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    # Stary program zapisał 9:00 bez strefy, czyli czas warszawski. Nowa baza trzyma to samo co zapis programu: UTC z `Z`.
    _zlozenie(stara, 1)

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT zlozono FROM zlozenie") == [("2027-01-02T08:00:00.000Z",)]


def test_zlozenie_przeniesione_i_nowe_tego_samego_dnia_stoja_w_kolejnosci_czasu(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    # Przeniesione o 9:00 PL (8:00 UTC) ma być po nowym o 7:30 PL (6:30 UTC). Przy tekście bez strefy wygrywa to złe.
    _zlozenie(stara, 1)
    _przenies_zlozenia(stara, nowa_baza)
    nowa_baza.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono) "
        "VALUES ('ceidg', 'CIT-8', '2026', 'UPO-8', '2027-01-02T06:30:00.000Z', 'przyjete', 'recznie', "
        "'2027-01-02T06:30:00.000Z')"
    )

    # Ta sama kolejność co odczyt złożeń: ORDER BY zlozono, id.
    assert _wiersze(nowa_baza, "SELECT identyfikator FROM zlozenie ORDER BY zlozono, id") == [("UPO-8",), ("UPO-7",)]


def test_zlozenie_z_nieczytelnym_czasem_to_odmowa_bez_wiersza(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1)
    stara.execute("UPDATE zlozenie SET zlozono = 'nie-data' WHERE id = 1")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM zlozenie") == [(0,)]


def test_zlozenie_kanal_z_widoku_nie_jest_wartoscia_tabeli(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    # `jpk_v7m` i `ksef` są w widoku v_zlozenie, a w starej tabeli zlozenie nie występują, więc to odmowa.
    _zlozenie(stara, 1, kanal="jpk_v7m")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM zlozenie") == [(0,)]


def test_zlozenie_nieznane_zrodlo_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, zrodlo="wysylka")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]


def test_zlozenie_kwota_z_ulamkiem_grosza_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, kwota="10.005")

    cel = _przenies_zlozenia(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.kwota_nieczytelna"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM zlozenie") == [(0,)]


def test_zlozenie_odtworzenie_zwraca_stare_wartosci(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, kanal="ceidg", status="przyjete", zrodlo="recznie", kwota="-20.00")
    _przenies_zlozenia(stara, nowa_baza)

    assert _wiersze(nowa_baza, _odtworzenie("zlozenie")) == [
        (
            1,
            "ceidg",
            "CIT-8",
            "2026",
            "UPO-7",
            3,
            "-20.00",
            "2027-01-02 09:00:00",
            "przyjete",
            "recznie",
            None,
            None,
            "2027-01-02 09:00:00",
            None,
        )
    ]


def test_zlozenie_z_wysylki_nie_wchodzi_do_odtworzenia_starego_zlozenia(nowa_baza: sqlite3.Connection) -> None:
    # Złożenie z wysyłki wiąże stare wiersze wysyłki, więc odtworzenie starej tabeli `zlozenie` go pomija.
    nowa_baza.execute(
        "INSERT INTO zlozenie (id, kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono) "
        "VALUES (1, 'urzad', 'JPK_V7M', '2026-09', 'UPO-1', '2027-01-02 09:00:00', 'przyjete', 'program', "
        "'2027-01-02 09:00:00')"
    )
    nowa_baza.execute(
        "INSERT INTO przeniesienie_id (stara_tabela, stare_id, nowa_tabela, nowe_id) "
        "VALUES ('jpk_v7m_wysylka', '1', 'zlozenie', 1)"
    )

    assert _wiersze(nowa_baza, _odtworzenie("zlozenie")) == []


def _kontrola(nazwa: str) -> dict[str, object]:
    dane = tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))
    return next(k for k in dane["kontrola"] if k["nazwa"] == nazwa)


def test_kontrola_zlozen_nie_liczy_zlozen_z_wysylek(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zlozenie(stara, 1, kwota="1230.00")
    _przenies_zlozenia(stara, nowa_baza)
    # Złożenie z wysyłki leży w tej samej tabeli, ale wskazuje wysyłkę, więc kontrola go pomija.
    nowa_baza.execute(
        "INSERT INTO zlozenie (id, kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono, kwota_gr) "
        "VALUES (2, 'urzad', 'JPK_V7M', '2026-09', 'UPO-2', '2027-01-02 09:00:00', 'przyjete', 'program', "
        "'2027-01-02 09:00:00', 5000)"
    )
    nowa_baza.execute(
        "INSERT INTO przeniesienie_id (stara_tabela, stare_id, nowa_tabela, nowe_id) "
        "VALUES ('jpk_v7m_wysylka', '1', 'zlozenie', 2)"
    )

    for nazwa in ("złożenia, liczba", "złożenia, suma kwot w groszach"):
        kontrola = _kontrola(nazwa)
        przed = stara.execute(str(kontrola["stary"])).fetchone()[0]
        po = nowa_baza.execute(str(kontrola["nowy"])).fetchone()[0]
        assert przed == po


def test_kopia_przenosi_rodzaj_i_udane(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _kopia(stara, 1, "wysylka", udane=1, rozmiar=2048)

    cel = _przenies_kopie(stara, nowa_baza)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT rodzaj, udane, rozmiar FROM kopia_zapasowa") == [("wysylka", 1, 2048)]


def test_kopia_nieznany_rodzaj_to_odmowa_bez_wiersza(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _kopia(stara, 1, "zdalna")

    cel = _przenies_kopie(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM kopia_zapasowa") == [(0,)]


def test_kopia_udane_spoza_zera_i_jedynki_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _kopia(stara, 1, "zrzut", udane=2)

    cel = _przenies_kopie(stara, nowa_baza)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM kopia_zapasowa") == [(0,)]


def test_kopia_odtworzenie_zwraca_stare_wartosci(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _kopia(stara, 1, "odtworzenie", udane=0, rozmiar=512)
    _przenies_kopie(stara, nowa_baza)

    assert _wiersze(nowa_baza, _odtworzenie("kopia_zapasowa")) == [
        (1, "odtworzenie", 0, "kopia.sqlite", "ab12", 512, "dysk-testowy", None, "2027-01-02 10:00:00")
    ]


def test_rdzen_laduje_rejestr_w_fazie_zapisow() -> None:
    funkcje = {(f.faza.value, f.funkcja.__name__) for f in rdzen_modul.LADOWANIE}

    assert ("ZAPISY", "zlozenia") in funkcje
    assert ("ZAPISY", "kopie") in funkcje
