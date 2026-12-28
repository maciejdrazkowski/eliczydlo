"""Składka FEP w usłudze: znacznik w kartotece, pozycja listy i kwota do przepisania do DRA.

Wartości z przepisu (art. 36 ust. 1 i 4 ustawy o emeryturach pomostowych, t.j. Dz.U. 2024 poz. 1696):
8000 zł × 1,5 % = 120,00 zł, koszt płatnika. Schemat DRA nie ma pola na FEP, więc kwota idzie
do DRA: VIII.03 to suma FEP, VIII.01 to liczba pracowników, a suma wchodzi do IX.02.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.zus.kedu import PRZESTRZEN_NAZW

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.place import fep as place_fep
from eliczydlo.place import kartoteka
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_zus_kedu_platnika import DZIS, PESEL_ZLECENIUSZ, _cfg, _lista, _lista_zatwierdzona, _stopa, _umowa, conn  # noqa: F401  (fixture)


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
    ).id
    assert _fep_pozycji(conn, pozycja_id) == "120.00"

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS, stanowiska_fep_tekst="1")
    xml = etree.fromstring(wynik.xml)
    assert wynik.fep == Decimal("120.00")
    assert wynik.liczba_pracownikow_fep == 1
    assert _tekst(xml, "k:ZUSDRA/k:VIII/k:p1") == "1"
    assert _tekst(xml, "k:ZUSDRA/k:VIII/k:p3") == "120.00"
    assert _tekst(xml, "k:ZUSDRA/k:VIII/k:p2") == "1"  # VIII.02 podane przy budowie pliku, nie wyliczone
    assert wynik.liczba_stanowisk_fep == 1
    # IX.02 = IV.37 + VI.07 + VII.03 + VIII.03 - V.05 z zapisanego pliku: to samo, co kwota do zapłaty z DRA.
    ix_02 = Decimal(_tekst(xml, "k:ZUSDRA/k:IX/k:p2"))
    skladki = (
        Decimal(_tekst(xml, "k:ZUSDRA/k:IV/k:p37"))
        + Decimal(_tekst(xml, "k:ZUSDRA/k:VI/k:p7"))
        + Decimal(_tekst(xml, "k:ZUSDRA/k:VII/k:p3"))
        + Decimal(_tekst(xml, "k:ZUSDRA/k:VIII/k:p3"))
        - Decimal(_tekst(xml, "k:ZUSDRA/k:V/k:p5"))
    )
    assert ix_02 == skladki
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == ix_02
    assert "FEP (VIII.01" in uslugi_zus.opis_wyniku_platnika(wynik)
    assert "120.00 zł" in uslugi_zus.opis_wyniku_platnika(wynik)
    assert "VIII.02, liczba stanowisk: 1" in uslugi_zus.opis_wyniku_platnika(wynik)


def test_fep_bez_stanowisk_odmawia_pliku_z_miejscem_wpisu(tmp_path, conn, kontekst):
    # VIII.02 (art. 46 ust. 4 pkt 6c u.s.u.s.): przy pracowniku z FEP program nie zgaduje liczby stanowisk. Bez niej
    # odmowa bez pliku, z podaniem, gdzie ją wpisać. Pusty tekst to brak wartości, a 0, ułamek i tekst to odmowa formatu.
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
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_stanowiska_fep"
    assert "VIII.02" in str(blad.value)
    assert "--stanowiska-fep" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()

    for zly in ("0", "1,5", "-1", "abc"):
        with pytest.raises(NieprawidloweDaneError) as zly_blad:
            uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS, stanowiska_fep_tekst=zly)
        assert zly_blad.value.kod == "zus.dra_rca_stanowiska_format"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()

    # Pieniądze nie zależą od VIII.02: zaległość liczy tę samą kwotę, co plik z liczbą stanowisk.
    kwota = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS)
    assert kwota == uslugi_zus.dra_rca_kedu_platnika(
        cfg, conn, "2026-12", dzis=DZIS, stanowiska_fep_tekst="1"
    ).do_zaplaty


NS = {"k": PRZESTRZEN_NAZW}


def _tekst(xml, sciezka: str) -> str:
    """Tekst jedynego elementu `sciezka` (względem KEDU) w zapisanym pliku."""
    znalezione = xml.xpath(f"/k:KEDU/{sciezka}", namespaces=NS)
    assert len(znalezione) == 1, sciezka
    return znalezione[0].text


def test_pracownik_bez_znacznika_nie_ma_fep_ani_na_liscie_ani_w_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    ).id
    assert _fep_pozycji(conn, pozycja_id) == "0.00"

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert wynik.fep == Decimal("0")
    assert wynik.liczba_pracownikow_fep == 0
    assert _tekst(etree.fromstring(wynik.xml), "k:ZUSDRA/k:VIII/k:p1") == "0"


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
    ).id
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


def test_znacznik_fep_nie_liczy_sie_zleceniobiorcy_innej_osoby(tmp_path, conn, kontekst):
    # Znacznik pracownika nie obejmuje zlecenia innej osoby (inny PESEL). Zlecenie tej samej osoby jest odmową,
    # patrz test_zlecenie_tej_samej_osoby_co_pracownik_odmawia_bez_zapisu. Art. 36 ust. 1: FEP ma tylko pracownik.
    # Ręcznie: 8000 zł × 1,5 % = 120,00 zł, i to tylko dla umowy o pracę.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_o_prace = _umowa(cfg, conn, kontekst)
    umowa_zlecenia = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20"
    )
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_o_prace, od_dnia_tekst="2026-11-01", podstawa="pod ziemią"
    )
    znacznik = place_fep.odczytaj(conn, kartoteka.pobierz_umowe(conn, umowa_o_prace).ubezpieczony_id)
    listopad = (date(2026, 11, 1), date(2026, 11, 30))

    assert uslugi_place._fep_za_miesiac(
        znacznik, kartoteka.pobierz_umowe(conn, umowa_o_prace), *listopad, Decimal("8000")
    ) is True
    assert uslugi_place._fep_za_miesiac(
        znacznik, kartoteka.pobierz_umowe(conn, umowa_zlecenia), *listopad, Decimal("8000")
    ) is False


def test_wpis_fep_wstecz_przez_zatwierdzona_liste_odmawia(tmp_path, conn, kontekst):
    # Lista za listopad 2026 zatwierdzona bez znacznika. Znacznik od 1.11.2026 wpisany teraz nie wejdzie do tej listy
    # ani do DRA, a program listy nie koryguje: odmowa z kodem `place.fep`, bez zapisu.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, "8000.00")])

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.ustaw_znacznik_fep(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-01", podstawa="pod ziemią"
        )
    assert blad.value.kod == "place.fep"
    assert _znacznik(conn, umowa_id) is None


def test_wpis_fep_od_miesiaca_po_zatwierdzonej_liscie_przechodzi(tmp_path, conn, kontekst):
    # Ta sama lista za listopad zatwierdzona. Znacznik od 1.12.2026 nie zmienia tej listy: zapis przechodzi.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, "8000.00")])

    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-12-01", podstawa="pod ziemią"
    )
    assert _znacznik(conn, umowa_id) == ("2026-12-01", "pod ziemią")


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
    ).id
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


def test_zlecenie_tej_samej_osoby_co_pracownik_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    # Art. 8 ust. 2a u.s.u.s.: zlecenie zawarte z własnym pracownikiem nie jest w tym programie obsługiwane.
    # Ta sama osoba (ten sam PESEL) z umową zlecenia nachodzącą na umowę o pracę to odmowa z kodem `place.nakladanie`
    # i bez wiersza umowy zlecenia.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20")
    assert blad.value.kod == "place.nakladanie"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa WHERE rodzaj = 'umowa_zlecenia'").fetchone() == (0,)


def test_znacznik_wpisany_po_pozycji_roboczej_odmawia_zatwierdzenia_i_przelicza_sie_po_ponownym_dodaniu(tmp_path, conn, kontekst):
    # Pozycja za listopad dodana bez znacznika: składka FEP 0. Znacznik od 1.11.2026 wpisany potem. Zatwierdzenie
    # odmawia, bo składka 120,00 zł (8000 × 1,5 %) nie stoi w pozycji. Po usunięciu i ponownym dodaniu pozycja liczy się
    # z FEP i lista się zatwierdza.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    ).id
    assert _fep_pozycji(conn, pozycja_id) == "0.00"
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-01", podstawa="pod ziemią"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.fep"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "roboczy"

    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id)
    nowa_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    ).id
    assert _fep_pozycji(conn, nowa_id) == "120.00"
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_zakonczenie_znacznika_po_pozycji_roboczej_odmawia_zatwierdzenia(tmp_path, conn, kontekst):
    # Znacznik od 1.10.2026 bez końca: pozycja za listopad ma FEP 120,00 zł. Potem znacznik zakończony 31.10.2026, więc
    # listopad już nie ma obowiązku. Pozycja niesie starą składkę, zatwierdzenie odmawia.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="8000,00"
    ).id
    assert _fep_pozycji(conn, pozycja_id) == "120.00"
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-10-31"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.fep"
    assert "pozycja-usun" in str(blad.value)


def test_zakonczenie_wymienia_zatwierdzona_liste_po_zakonczeniu_z_wyplata(tmp_path, conn, kontekst):
    # Znacznik od 1.10.2026 bez końca. Lista za listopad 2026 zatwierdzona ze składką FEP: 8000 zł × 1,5 % = 120,00 zł.
    # Znacznik kończy się 31.10.2026, więc listopad nie ma obowiązku: składka nadpłacona. Uwaga wymienia 2026-11 i
    # wypłatę 2026-12, bo za nią koryguje się DRA. Oczekiwane: jedna uwaga z obu miesiącami.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, "8000.00")])

    wynik = uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-10-31"
    )

    assert len(wynik.uwagi) == 1
    assert "2026-11" in wynik.uwagi[0]
    assert "2026-12" in wynik.uwagi[0]
    assert "nadpłacona" in wynik.uwagi[0]


def test_zakonczenie_w_miesiacu_listy_wymienia_ja_do_sprawdzenia(tmp_path, conn, kontekst):
    # Znacznik od 1.09.2026. Lista za październik zatwierdzona ze składką 8000 zł × 1,5 % = 120,00 zł. Znacznik kończy
    # się 15.10.2026, w połowie miesiąca, więc składkę za październik trzeba sprawdzić. Oczekiwane: uwaga z 2026-10.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-09-01", podstawa="pod ziemią"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-10", [(umowa_id, "8000.00")])

    wynik = uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-10-15"
    )

    assert len(wynik.uwagi) == 1
    assert "2026-10" in wynik.uwagi[0]
    assert "trzeba sprawdzić" in wynik.uwagi[0]


def test_dwie_umowy_o_prace_jednej_osoby_wymieniaja_miesiac_zakonczenia(tmp_path, conn, kontekst):
    # Dwie umowy o pracę tej samej osoby: A do 15.06.2026, B od 16.06.2026. Znacznik FEP od 1.06.2026, zakończony
    # 15.06.2026. Lista za czerwiec ze składką 120,00 zł (8000 × 1,5 %) na umowie A (15 dni przepracowanych). Umowa B trwa w czerwcu po 15.06,
    # więc składka za czerwiec nie jest objęta FEP w całości: uwaga za 2026-06. Oczekiwane: jedna uwaga z 2026-06.
    # Stary kod patrzył tylko na umowę z argumentu, której koniec (15.06) wypadał równo z dniem zakończenia, i zwracał pustą listę.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_a = _umowa(cfg, conn, kontekst, obowiazuje_do_tekst="2026-06-15")
    _umowa(cfg, conn, kontekst, obowiazuje_od_tekst="2026-06-16")
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_a, od_dnia_tekst="2026-06-01", podstawa="pod ziemią"
    )
    # Umowa A obowiązuje 1–15.06, więc pozycja za czerwiec idzie za 15 dni przepracowanych (program odmawia pozycji
    # za niepełny miesiąc bez liczby dni). Lista zatwierdzona z tą pozycją.
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-06",
        data_wyplaty_tekst=uslugi_place.termin_wyplaty_wynagrodzenia("2026-06").isoformat(),
        numer_tekst="06/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_a,
        brutto_tekst="8000.00",
        dni_przepracowane_tekst="15",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    wynik = uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_a, do_dnia_tekst="2026-06-15"
    )

    assert len(wynik.uwagi) == 1
    assert "2026-06" in wynik.uwagi[0]
    assert "trzeba sprawdzić" in wynik.uwagi[0]


def test_zakonczenie_z_ostatnim_dniem_miesiaca_bez_uwagi_za_ten_miesiac(tmp_path, conn, kontekst):
    # Znacznik od 1.09.2026, lista za wrzesień zatwierdzona ze składką 120,00 zł. Znacznik kończy się 30.09.2026,
    # czyli ostatnim dniem umowy w tym miesiącu: wrzesień zostaje w całości objęty FEP i nie ma czego korygować.
    # Oczekiwane: brak uwag.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-09-01", podstawa="pod ziemią"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-09", [(umowa_id, "8000.00")])

    wynik = uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-09-30"
    )

    assert wynik.uwagi == ()
