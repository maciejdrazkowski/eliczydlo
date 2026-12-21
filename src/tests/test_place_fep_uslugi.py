"""Składka FEP w usłudze: znacznik w kartotece, pozycja listy i kwota do przepisania do DRA.

Wartości z przepisu (art. 36 ust. 1 i 4 ustawy o emeryturach pomostowych, t.j. Dz.U. 2024 poz. 1696):
8000 zł × 1,5 % = 120,00 zł, koszt płatnika. Schemat DRA nie ma pola na FEP, więc kwota idzie
do przepisania osobno (`PlikDraRcaKedu.fep_do_przepisania`), a nie do IX.02.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_zus_kedu_platnika import DZIS, _cfg, _lista, _stopa, _umowa, conn  # noqa: F401  (fixture)


def _fep_pozycji(conn, pozycja_id: int) -> str:
    return conn.execute("SELECT fep FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0]


def _znacznik(conn, umowa_id: int) -> tuple | None:
    return conn.execute(
        "SELECT u.od_dnia, u.podstawa FROM ubezpieczony_fep u "
        "JOIN umowa_placowa up ON up.ubezpieczony_id = u.ubezpieczony_id WHERE up.id = ?",
        (umowa_id,),
    ).fetchone()


def test_fep_od_8000_zl_jest_120_zl_na_liscie_i_do_przepisania_do_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        od_dnia_tekst="2026-11-01",
        podstawa="praca w warunkach szczególnych, wpis kadrowy z 1.11.2026",
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    )
    assert _fep_pozycji(conn, pozycja_id) == "120.00"

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert wynik.fep_do_przepisania == Decimal("120.00")
    assert "FEP do przepisania do DRA" in uslugi_zus.opis_wyniku_platnika(wynik)
    assert "120.00 zł" in uslugi_zus.opis_wyniku_platnika(wynik)


def test_pracownik_bez_znacznika_nie_ma_fep_ani_na_liscie_ani_w_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    )
    assert _fep_pozycji(conn, pozycja_id) == "0.00"

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS).fep_do_przepisania == Decimal("0")


def test_znacznik_od_dnia_po_liscie_nie_liczy_fep_w_tym_miesiacu(tmp_path, conn, kontekst):
    # Znacznik od 1.12.2026 nie obejmuje listopada: składka liczy się od miesiąca, w którym dzień przypada.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-12-01", podstawa="od grudnia"
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    )
    assert _fep_pozycji(conn, pozycja_id) == "0.00"


def test_znacznik_zapisuje_dzien_podstawe_i_wpis_w_dzienniku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="  kadry  "
    )
    assert _znacznik(conn, umowa_id) == ("2026-11-15", "kadry")
    dziennik = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'znacznik_fep_ustawiony'"
    ).fetchall()
    assert len(dziennik) == 1


def test_znacznik_bez_podstawy_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.ustaw_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="   "
        )
    assert blad.value.kod == "place.fep"
    assert _znacznik(conn, umowa_id) is None


def test_znacznik_bez_daty_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_place.ustaw_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="", podstawa="kadry"
        )
    assert _znacznik(conn, umowa_id) is None


def test_znacznik_zleceniobiorcy_odmawia(tmp_path, conn, kontekst):
    # Składka FEP dotyczy pracownika z umową o pracę (art. 36 ust. 1 i 37 tej ustawy), nie zleceniobiorcy.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.ustaw_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="kadry"
        )
    assert blad.value.kod == "place.fep"
    assert _znacznik(conn, umowa_id) is None


def test_znacznik_drugi_raz_zastepuje_poprzedni(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="pierwszy"
    )
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-12-01", podstawa="drugi"
    )
    assert _znacznik(conn, umowa_id) == ("2026-12-01", "drugi")


def _do_dnia(conn, umowa_id: int) -> tuple | None:
    return conn.execute(
        "SELECT u.do_dnia FROM ubezpieczony_fep u "
        "JOIN umowa_placowa up ON up.ubezpieczony_id = u.ubezpieczony_id WHERE up.id = ?",
        (umowa_id,),
    ).fetchone()


def _fep_listopad(cfg, conn, kontekst, umowa_id: int) -> str:
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    )
    return _fep_pozycji(conn, pozycja_id)


def test_znacznik_zakonczony_na_koncu_listopada_liczy_caly_listopad(tmp_path, conn, kontekst):
    # Od 1.10 do 30.11.2026 obowiązek przypada na cały listopad: 8000 × 1,5 % = 120,00 zł.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-11-30"
    )
    assert _fep_listopad(cfg, conn, kontekst, umowa_id) == "120.00"


def test_znacznik_konczacy_sie_w_polowie_listopada_odmawia_pozycji(tmp_path, conn, kontekst):
    # Art. 35 ust. 2 liczy obowiązek do dnia zaprzestania, ale podstawy za część miesiąca przepis nie podaje.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-11-15"
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
        )
    assert blad.value.kod == "place.fep_czesc_miesiaca"


def test_znacznik_zaczynajacy_sie_w_polowie_listopada_odmawia_pozycji(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="pod ziemią"
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
        )
    assert blad.value.kod == "place.fep_czesc_miesiaca"


def test_zakonczenie_przed_poczatkiem_znacznika_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-01", podstawa="pod ziemią"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zakoncz_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-10-31"
        )
    assert blad.value.kod == "place.fep"
    assert _do_dnia(conn, umowa_id) == (None,)


def test_zakonczenie_bez_znacznika_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zakoncz_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-11-30"
        )
    assert blad.value.kod == "place.fep"
    assert _znacznik(conn, umowa_id) is None


def test_zakonczenie_zapisuje_dzien_i_wpis_w_dzienniku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-11-30"
    )
    assert _do_dnia(conn, umowa_id) == ("2026-11-30",)
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_fep_zakonczony'"
    ).fetchone()
    assert wpisy[0] == 1


def test_ponowny_wpis_znacznika_zeruje_dzien_konca(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pierwszy"
    )
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-10-31"
    )
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-01", podstawa="drugi"
    )
    assert _do_dnia(conn, umowa_id) == (None,)
    assert _znacznik(conn, umowa_id) == ("2026-11-01", "drugi")
