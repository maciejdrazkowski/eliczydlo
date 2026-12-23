"""Przeliczenie roboczej listy płac: podgląd bez zapisu i jedno zatwierdzenie z kodem (`uslugi.place`).

Liczby oczekiwane policzone ręcznie w komentarzach. Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace") -> int:
    domyslne = {
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
    }[rodzaj]
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=domyslne["kod_tytulu"],
        kup=domyslne["kup"],
        zarzad_inny_platnik=None,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=domyslne["wymiar_etatu"],
        dzielo_na_rzecz_pracodawcy=None,
    )


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, kontekst) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )


def _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_id: int) -> None:
    """Zwolnienie z FP i FGŚP od powrotu z urlopu w czerwcu 2026: działa w listopadzie 2026."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
        zwolnienie_fp="powrot_z_urlopu",
        zwolnienie_fp_data=date(2026, 6, 1),
    )


def _liczba(conn, sql: str, *parametry) -> int:
    return conn.execute(sql, parametry).fetchone()[0]


def test_zmiana_zwolnienia_fp_odmawia_podglad_pokazuje_kwoty_bez_zapisu_i_zatwierdzenie_przelicza(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.zwolnienie_fp"

    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 1

    assert [z.pozycja_id for z in plan.zmiany] == [pozycja]
    zmiana = plan.zmiany[0]
    # FGŚP 0,10 % z 5000 zł brutto = 5,00 zł przed zwolnieniem; po zwolnieniu 0. Zapisany znacznik 0 na 1.
    assert Decimal(zmiana.przed["fgsp"]) == Decimal("5.00")
    assert Decimal(zmiana.po["fgsp"]) == Decimal("0")
    assert zmiana.przed["zwolniona_fp"] == "0"
    assert zmiana.po["zwolniona_fp"] == "1"
    assert plan.nie_wchodza == ()

    wynik = uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod
    )
    assert [stara for stara, _nowa in wynik.przeliczone] == [pozycja]
    nowa = wynik.przeliczone[0][1]
    assert nowa != pozycja
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 0

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "zatwierdzona"


def test_stary_kod_odmawia_i_nic_nie_zmienia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa)
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, kod="000000000000"
        )
    assert blad.value.kod == "place.przeliczenie"
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 1
    assert plan.zmiany


def test_bez_zmiany_danych_pozycja_z_natura_daje_pusty_plan(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000", natura_tekst="300"
    ).id

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert plan.bez_zmian == (pozycja,)
    assert plan.nie_wchodza == ()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod)
    assert blad.value.kod == "place.przeliczenie"


def test_dwie_pozycje_jednej_osoby_przeliczaja_sie_od_pierwszej(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_zlecenia = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="umowa_zlecenia")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_zlecenia, brutto_tekst="300"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_pracy)

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    # Pierwsza się zmienia, a druga tej samej osoby idzie za nią: obie w planie, w kolejności zapisu.
    assert [z.pozycja_id for z in plan.zmiany] == [pierwsza, druga]

    wynik = uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod
    )
    nowe = [nowa for _stara, nowa in wynik.przeliczone]
    assert [stara for stara, _nowa in wynik.przeliczone] == [pierwsza, druga]
    assert nowe == sorted(nowe)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)


def test_pozycja_nie_do_odtworzenia_jest_wymieniona_z_powodem_i_nietknieta(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Pozycja sprzed migracji 0343: rodzaju umowy nie ma w zapisie, więc przeliczenie go nie odtworzy.
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pozycja]
    assert "rodzaj umowy" in plan.nie_wchodza[0].powod
    assert "pozycja-usun" in plan.nie_wchodza[0].powod
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ? AND rodzaj_umowy IS NULL", pozycja) == 1


def test_blad_w_drugim_kroku_wycofuje_cala_zmiane(tmp_path, conn, kontekst, monkeypatch):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_zlecenia = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="umowa_zlecenia")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_zlecenia, brutto_tekst="300"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_pracy)
    ids_przed = [w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista,))]
    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")

    kod = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista).kod

    # Od tej chwili liczy się tylko zatwierdzenie: plan dodaje każdą pozycję raz (2 wywołania), a zapis dodaje je
    # ponownie (kolejne 2). Czwarte wywołanie to drugi krok zapisu: wtedy wszystko ma się wycofać, także pierwsze
    # usunięcie i dodanie.
    oryginalne_dodanie = uslugi_place._dodaj_pozycje_bez_plikow
    wywolania = {"n": 0}

    def dodanie_z_awaria(*args, **kwargs):
        wywolania["n"] += 1
        if wywolania["n"] == 4:
            raise NieprawidloweDaneError("awaria w drugim kroku", kod="test.awaria")
        return oryginalne_dodanie(*args, **kwargs)

    monkeypatch.setattr(uslugi_place, "_dodaj_pozycje_bez_plikow", dodanie_z_awaria)
    with pytest.raises(NieprawidloweDaneError, match="awaria w drugim kroku"):
        uslugi_place.zatwierdz_przeliczenie_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, kod=kod
        )
    monkeypatch.undo()

    ids_po = [w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista,))]
    assert ids_po == ids_przed == [pierwsza, druga]
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "roboczy"


def test_zatwierdzona_lista_odmawia_podgladu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.lista"
