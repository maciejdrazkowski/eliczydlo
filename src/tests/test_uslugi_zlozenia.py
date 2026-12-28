"""Warstwa usług rejestru złożeń — koperta, transakcja, dziennik.

Model umie tylko wstawić wiersz. Odpowiedź na pytanie „kto i kiedy
odhaczył to złożenie" mieszka w `dziennik_zdarzen`, a nie w samym
rejestrze — i musi powstawać w TEJ SAMEJ transakcji co wpis. Wpis
w dzienniku bez wiersza w rejestrze opisywałby zdarzenie, do którego
nie doszło.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_odnotowanie_zostawia_wpis_w_dzienniku(conn: sqlite3.Connection) -> None:
    id_wpisu = uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-08",
        identyfikator="01 08-2026",
        kwota="432.54",
        zlozono="2026-09-01 11:03",
        status="przyjete",
    )

    wiersz = conn.execute(
        "SELECT operacja, encja, encja_id FROM dziennik_zdarzen "
        "WHERE operacja = 'zlozenie_odnotowane'"
    ).fetchone()
    assert wiersz == ("zlozenie_odnotowane", "zlozenie", id_wpisu)


def test_odmowa_nie_zostawia_ani_wpisu_ani_sladu(conn: sqlite3.Connection) -> None:
    """Zła data ma zatrzymać operację w całości.

    Gdyby wpis dziennika powstawał przed walidacją, rejestr byłby pusty,
    a dziennik twierdziłby, że złożenie odnotowano."""
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test złożeń"),
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            zlozono="01.09.2026",
        )

    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen "
            "WHERE operacja = 'zlozenie_odnotowane'"
        ).fetchone()[0]
        == 0
    )


def test_odczyt_widzi_wpis_zapisany_przez_usluge(conn: sqlite3.Connection) -> None:
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-07",
        zlozono="2026-08-31 13:14",
        status="przyjete",
    )
    assert uslugi_zlozenia.czy_zlozono(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-07"
    )
    assert len(uslugi_zlozenia.zestawienie(conn, okres="2026-07")) == 1


def _zamroz_dzisiaj(monkeypatch: pytest.MonkeyPatch, dzien: date) -> None:
    monkeypatch.setattr(uslugi_zlozenia, "dzisiaj", lambda: dzien)


def test_odmawia_zlozenia_z_data_z_przyszlosci(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Złożenie z datą po dniu dzisiejszym nie zamyka obowiązku, więc odmowa przed zapisem.

    Dzisiaj zamrożone na 2027-04-20. PIT-36L z datą 2028-04-20 daje odmowę zlozenia.zle_dane
    i zero wierszy w rejestrze oraz w dzienniku.
    """
    _zamroz_dzisiaj(monkeypatch, date(2027, 4, 20))
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości") as blad:
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test złożeń"),
            kanal="inny",
            rodzaj="PIT-36L",
            okres="2027",
            zlozono="2028-04-20",
            status="przyjete",
        )
    assert blad.value.kod == "zlozenia.zle_dane"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zlozenie_odnotowane'"
        ).fetchone()[0]
        == 0
    )


def test_przyjmuje_zlozenie_z_dzisiejsza_data(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dzień dzisiejszy nie jest przyszłością: złożenie z dzisiejszą datą wchodzi do rejestru."""
    _zamroz_dzisiaj(monkeypatch, date(2027, 4, 20))
    id_wpisu = uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="inny",
        rodzaj="PIT-36L",
        okres="2026",
        zlozono="2027-04-20 09:00",
        status="przyjete",
    )
    assert id_wpisu > 0
    assert conn.execute("SELECT zlozono FROM zlozenie WHERE id = ?", (id_wpisu,)).fetchone() == (
        "2027-04-20 09:00",
    )


def test_lista_miesiaca_pokazuje_zlozenia_roczne_i_bez_okresu(tmp_path, conn: sqlite3.Connection) -> None:
    """Trzy złożenia: DRA za 2027-01, PIT-36L za rok 2026 i CEIDG-1 bez okresu. Lista sierpnia 2026 pokazuje PIT-36L
    (rok 2026 obejmuje sierpień) i CEIDG-1 (bez okresu), a DRA za styczeń 2027 nie. Lista stycznia 2027 pokazuje DRA
    i CEIDG-1, a PIT-36L za 2026 nie. Dziś lista sierpnia 2026 jest pusta, bo filtr to dokładne RRRR-MM."""
    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import polecenia
    from tests.conftest import NIP_TESTOWY

    cfg = core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sciezki": {"eksport": "dane/eksport"},
        },
    )
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2027-01",
        zlozono="2027-02-10",
        status="przyjete",
    )
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="edeklaracje",
        rodzaj="PIT-36L",
        okres="2026",
        zlozono="2027-04-28",
        status="przyjete",
    )
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test złożeń"),
        kanal="ceidg",
        rodzaj="CEIDG-1",
        okres=None,
        zlozono="2026-08-31",
        status="przyjete",
    )

    w_sierpniu = polecenia.pobierz_zlozenia_miesiaca(cfg, conn, "2026-08", kontekst=kontekst_testowy("test"))
    assert sorted(z.rodzaj for z in w_sierpniu) == ["CEIDG-1", "PIT-36L"]
    w_styczniu = polecenia.pobierz_zlozenia_miesiaca(cfg, conn, "2027-01", kontekst=kontekst_testowy("test"))
    assert sorted(z.rodzaj for z in w_styczniu) == ["CEIDG-1", "ZUS DRA"]
