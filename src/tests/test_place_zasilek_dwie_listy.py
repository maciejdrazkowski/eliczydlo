"""Zasiłek płatnika na dwóch listach jednej osoby za ten sam miesiąc należności.

Zasiłek za miesiąc wypłaca się raz. Druga pozycja liczy się bez zasiłku tylko wtedy, gdy ZATWIERDZONA lista tej umowy
już go niesie, bo zatwierdzona lista jest ostateczna. Robocza lista takiej gwarancji nie daje: jej pozycja zachowuje
zasiłek, a gdy ta lista zniknie, druga dostaje go w całości (wcześniej zostawała z zerem i zasiłek ginął bez śladu).

Dane fikcyjne. Ręcznie: zasiłek 313 za 11.2026 to 3000,00 zł, brutto na każdej liście 1000,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import oznacz_podmiot
from tests.test_place_lista import _cfg, _lista, _stopa, _umowa


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zasilek_313_z_kartoteki(conn, umowa_id: int) -> None:
    """Zasiłek wpisany jak z kartoteki ZUS: 3000,00 zł za 11.2026 (tak jak `_wyplata_60000_z_zasilkiem` w test_place_pit11)."""
    place_zasilek_zus.wstaw(
        conn,
        umowa_id=umowa_id,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia="313",
        okres_od=date(2026, 11, 1),
        okres_do=date(2026, 11, 30),
        liczba_dni=30,
        kwota=Decimal("3000"),
        pobiera_wynagrodzenie=False,
        rodzaj_opieki=None,
        wariant_wniosku=None,
        dziecko_do_2_lat=None,
        wniosek_30a_data=None,
        data_porodu=None,
        pobiera_zasilek_dla_bezrobotnych=None,
        kwota_zasilku_bezrobotnego=None,
        przyczyna_100="brak",
        dni_czesci_drugiego_rodzica=None,
        wymiar_pracy=None,
        nie_wykorzystano_urlopu_rodzicielskiego=None,
        wyrownanie_do_100=None,
        wyrownanie_macierzynskiego=None,
        podstawa_wymiaru=None,
    )


def _pozycja(cfg, conn, kontekst, *, lista_id: int, umowa_id: int, brutto: str) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst=brutto
    )


def _zasilek_pozycji(conn, lista_id: int) -> Decimal:
    return Decimal(
        conn.execute("SELECT zasilek_platnika FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)).fetchone()[0]
    )


def test_robocza_lista_nie_zeruje_zasilku_drugiej_i_zostaje_z_nim_po_usunieciu_pierwszej(tmp_path, conn, kontekst):
    # A i B: ta sama osoba, miesiąc należności 11.2026, ten sam miesiąc wypłaty 12.2026, więc dopóki obie są
    # robocze, żadna się nie zatwierdzi. Obie liczą zasiłek 3000,00 zł, bo żadna nie jest zatwierdzona.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    _zasilek_313_z_kartoteki(conn, umowa)
    lista_a = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="A/2026")
    lista_b = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-18", numer="B/2026")
    _pozycja(cfg, conn, kontekst, lista_id=lista_a, umowa_id=umowa, brutto="1000,00")
    _pozycja(cfg, conn, kontekst, lista_id=lista_b, umowa_id=umowa, brutto="1000,00")
    assert _zasilek_pozycji(conn, lista_a) == Decimal("3000")
    assert _zasilek_pozycji(conn, lista_b) == Decimal("3000")

    with pytest.raises(NieprawidloweDaneError, match="ma pozycję tej samej osoby"):
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)

    assert _zasilek_pozycji(conn, lista_b) == Decimal("3000")
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_b,)).fetchone()[0] == "zatwierdzona"


def test_zatwierdzona_lista_z_innym_miesiacem_wyplaty_nie_wyplaca_zasilku_drugi_raz(tmp_path, conn, kontekst):
    # A (wypłata 12.2026) i B (wypłata 01.2027) są robocze i obie niosą zasiłek. Różny miesiąc wypłaty, więc
    # blokady zatwierdzenia nie ma: B zatwierdza się pierwsza i niesie zasiłek. A ma ten sam zasiłek za ten
    # sam miesiąc należności, więc jej zatwierdzenie odmawia, a A zostaje robocza.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    _zasilek_313_z_kartoteki(conn, umowa)
    lista_a = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="A/2026")
    lista_b = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2027-01-08", numer="B/2027")
    _pozycja(cfg, conn, kontekst, lista_id=lista_a, umowa_id=umowa, brutto="1000,00")
    _pozycja(cfg, conn, kontekst, lista_id=lista_b, umowa_id=umowa, brutto="1000,00")
    assert _zasilek_pozycji(conn, lista_b) == Decimal("3000")

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    with pytest.raises(NieprawidloweDaneError, match="zatwierdzona lista") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    assert blad.value.kod == "place.zasilek"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_a,)).fetchone()[0] == "roboczy"
