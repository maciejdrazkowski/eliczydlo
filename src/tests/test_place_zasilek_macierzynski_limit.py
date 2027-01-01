"""Roczny limit KUP twórcy (art. 22 ust. 9a) nie liczy zasiłku macierzyńskiego zwolnionego z umowy o pracę.

Ustawa wlicza do limitu pkt 148 lit. a i pkt 152–154 tylko ze stosunku pracy. Zasiłek macierzyński zwolniony z tych
punktów (pkt 148 lit. e, pkt 152–153 lit. d) do limitu nie wchodzi, więc odejmuje się jego część z kolumn
`zwolniony_zasilek_*`.

Dane fikcyjne. Ręcznie: pracownica do 26 lat, zasiłek 311 za 11.2026 to 3000,00 zł, wynagrodzenie 1000,00 zł.
Zwolnienie z pkt 148: wynagrodzenie 1000,00 zł i zasiłek 3000,00 zł, razem 4000,00 zł. Do limitu idzie 4000 − 3000 = 1000,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import lista as lista_plac
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import oznacz_podmiot
from tests.test_place_lista import PESEL_STUDENTKA, _cfg, _lista, _stopa, _umowa


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zatwierdzona_lista_z_zasilkiem_311(cfg, conn, kontekst) -> int:
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pesel=PESEL_STUDENTKA)
    place_zasilek_zus.wstaw(
        conn,
        umowa_id=umowa,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia="311",
        okres_od=date(2026, 11, 1),
        okres_do=date(2026, 11, 30),
        liczba_dni=30,
        kwota=Decimal("3000"),
        pobiera_wynagrodzenie=False,
        rodzaj_opieki=None,
        wariant_wniosku="standard",
        dziecko_do_2_lat=None,
        wniosek_30a_data=None,
        data_porodu=None,
        pobiera_zasilek_dla_bezrobotnych=None,
        kwota_zasilku_bezrobotnego=None,
        przyczyna_100=None,
        dni_czesci_drugiego_rodzica=None,
        wymiar_pracy=None,
        nie_wykorzystano_urlopu_rodzicielskiego=None,
        wyrownanie_do_100=None,
        wyrownanie_macierzynskiego=None,
        podstawa_wymiaru=None,
    )
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="1000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    return int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa,)).fetchone()[0])


def test_zasilek_macierzynski_zwolniony_nie_zajmuje_limitu_kup_tworcy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    ubezpieczony = _zatwierdzona_lista_z_zasilkiem_311(cfg, conn, kontekst)
    zwolnienie = conn.execute(
        "SELECT zwolniony_art21, zwolniony_zasilek_148 FROM pozycja_listy_plac"
    ).fetchone()
    assert (Decimal(zwolnienie[0]), Decimal(zwolnienie[1])) == (Decimal("4000"), Decimal("3000"))

    assert lista_plac.obciazenie_limitu_kup_roku(conn, ubezpieczony, rok=2026) == Decimal("1000")


def test_wpis_bez_podzialu_zasilku_odmawia_zamiast_liczyc_zerem(tmp_path, conn, kontekst):
    # Wpis sprzed migracji 0267 ma zwolnienie bez podziału (NULL). Program nie zgaduje, jaka część to zasiłek.
    cfg = _cfg(tmp_path)
    ubezpieczony = _zatwierdzona_lista_z_zasilkiem_311(cfg, conn, kontekst)
    conn.execute("UPDATE pozycja_listy_plac SET zwolniony_zasilek_148 = NULL")
    with pytest.raises(NieprawidloweDaneError, match="nie ma podziału") as blad:
        lista_plac.obciazenie_limitu_kup_roku(conn, ubezpieczony, rok=2026)
    assert blad.value.kod == "place.limit"
