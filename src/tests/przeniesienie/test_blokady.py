"""Blokady cofnięcia: zapis przy przełączeniu i odczyt przy cofnięciu idą przez ten sam moduł, więc zgadzają się."""

import sqlite3

import pytest

from eliczydlo.przeniesienie import blokady, gotowosc
from eliczydlo.przeniesienie.opis import BlokadaCofniecia, OpisModulu
from eliczydlo.silnik.wybor import Gdy

FAKTURA = BlokadaCofniecia(tabela="faktura_sprzedazy", warunek="zatwierdzono IS NOT NULL", opis="wystawiona faktura")
OPIS = OpisModulu(tabele=(), kontrole=(), blokady_cofniecia=(FAKTURA,))


def _baza() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE faktura_sprzedazy (id INTEGER PRIMARY KEY, zatwierdzono TEXT)")
    conn.executemany("INSERT INTO faktura_sprzedazy VALUES (?, ?)", [(1, "ZATW"), (2, None), (3, "ZATW")])
    return conn


def test_spelnione_zwraca_id_rosnaco_w_kolejnosci_opisow() -> None:
    conn = _baza()

    assert blokady.spelnione(conn, (OPIS,)) == ((FAKTURA, (1, 3)),)
    conn.close()


def test_zapis_i_odczyt_daja_te_same_zbiory() -> None:
    conn = _baza()

    tekst = blokady.zapis(conn, (OPIS,))

    assert blokady.odczyt(tekst) == {("faktura_sprzedazy", "wystawiona faktura"): {1, 3}}
    conn.close()


def test_bez_blokad_zapis_jest_pusta_lista() -> None:
    conn = _baza()

    assert blokady.zapis(conn, ()) == "[]"
    assert blokady.odczyt("[]") == {}
    conn.close()


def test_niedozwolona_nazwa_tabeli_to_blad() -> None:
    zla = BlokadaCofniecia(tabela="faktura; DROP TABLE x", warunek="1", opis="zla")
    conn = _baza()

    with pytest.raises(ValueError, match="Niedozwolona nazwa tabeli"):
        blokady.spelnione(conn, (OpisModulu(tabele=(), kontrole=(), blokady_cofniecia=(zla,)),))
    conn.close()


@pytest.mark.parametrize(
    "tekst",
    [
        '{"tabela": "x"}',
        '[{"tabela": "x", "opis": "y", "id": ["1"]}]',
        '[{"tabela": "x", "opis": "y", "id": [true]}]',
        '["nie obiekt"]',
    ],
)
def test_zly_zapis_blokad_to_blad(tekst: str) -> None:
    with pytest.raises(ValueError):
        blokady.odczyt(tekst)


def test_moduly_gotowe_sa_posortowane_bez_powtorek(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gotowosc,
        "GOTOWE",
        (
            gotowosc.Gotowosc(modul="rdzen", gdy=Gdy()),
            gotowosc.Gotowosc(modul="pcc", gdy=Gdy()),
            gotowosc.Gotowosc(modul="rdzen", gdy=Gdy()),
        ),
    )

    assert gotowosc.moduly_gotowe() == ("pcc", "rdzen")
