"""Przychód z wpłaty PPK pracodawcy w miesiącu przekazania (art. 11 ust. 1 i art. 12 ust. 1 ustawy o PIT,
art. 28 ust. 4 ustawy o PPK). Wpłata z listy grudniowej, przekazana 10.01, wchodzi do listy stycznia:
zaliczka, limit zwolnienia z pkt 148 i 152–154 oraz PIT-11 roku wypłaty listy stycznia.

Dane fikcyjne: PESEL-e z poprawną cyfrą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import lista as lista_plac
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_UCZESTNIK = "90010100009"  # 1990-01-01, pracownik powyżej 26 lat
PESEL_BEZ_PPK = "85020212343"  # 1985-02-02, pracownik powyżej 26 lat
_START = date(2026, 1, 1)


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": {"platnik_pobiera_wynagrodzenie": False},
        },
    )


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=_START, wartosc=Decimal("0"))
    yield cfg, conn
    conn.close()


@pytest.fixture
def rejestr_2027(monkeypatch):
    """Stawki FP, FS i FGŚP od 1.01.2027 (wartości z 2026, tylko na potrzeby testu)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _umowa(cfg, conn, *, pesel: str, ppk: str) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk=ppk,
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def _stopa(cfg, conn) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("stopa wypadkowa"),
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, *, miesiac: str, data_wyplaty: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _pozycja(
    cfg, conn, *, lista_id: int, umowa_id: int, brutto: str, potwierdz_naleznosc_ppk: bool = False
) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
        potwierdz_naleznosc_ppk=potwierdz_naleznosc_ppk,
    ).id


def _zatwierdz(cfg, conn, lista_id: int, dnia: date) -> None:
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=dnia
    )


def _przekaz(cfg, conn, lista_id: int, data: str) -> None:
    uslugi_place.ustaw_przekazanie_ppk_listy(
        cfg, conn, kontekst=kontekst_testowy("przekazanie"), lista_id=lista_id, data_tekst=data
    )


def _umowy(cfg, conn) -> tuple[int, int]:
    return (
        _umowa(cfg, conn, pesel=PESEL_UCZESTNIK, ppk="uczestniczy"),
        _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy"),
    )


def _lista_grudnia(cfg, conn, uczestnik: int, bez_ppk: int, brutto_uczestnika: str = "10000") -> int:
    """Lista za grudzień, wypłata 31.12.2026: uczestnik z `brutto_uczestnika` (10 000 zł daje wpłatę PPK 1,5 % = 150 zł,
    20 000 zł daje 300 zł; art. 26 ust. 1 ustawy o PPK), pracownik bez PPK z 10 000 zł."""
    lista = _lista(cfg, conn, miesiac="2026-12", data_wyplaty="2026-12-31", numer="12/2026")
    _pozycja(cfg, conn, lista_id=lista, umowa_id=uczestnik, brutto=brutto_uczestnika)
    _pozycja(cfg, conn, lista_id=lista, umowa_id=bez_ppk, brutto="10000")
    return lista


def _lista_stycznia(cfg, conn, uczestnik: int, bez_ppk: int) -> int:
    lista = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=lista, umowa_id=uczestnik, brutto="10000")
    _pozycja(cfg, conn, lista_id=lista, umowa_id=bez_ppk, brutto="10000")
    return lista


def _pozycje(conn, lista_id: int) -> dict[int, tuple[Decimal, ...]]:
    """Umowa -> (wpłata PPK pracodawcy, przychód PPK, podstawa zaliczki, zaliczka)."""
    wiersze = conn.execute(
        "SELECT umowa_placowa_id, ppk_pracodawcy, ppk_przychod, podstawa_pit, zaliczka "
        "FROM pozycja_listy_plac WHERE lista_plac_id = ?",
        (lista_id,),
    ).fetchall()
    return {int(w[0]): tuple(Decimal(str(x)) for x in w[1:]) for w in wiersze}


def test_przychod_ppk_z_grudnia_wchodzi_do_listy_stycznia(jdg, rejestr_2027):
    """Przekazanie 10.01.2027 wpłaty 150 zł: przychód w styczniu 2027. Ręcznie: 1,5 % × 10 000 = 150 zł.
    Pracownik bez PPK z tym samym brutto różni się od uczestnika podstawą zaliczki o dokładnie 150 zł,
    a zaliczką o 12 % × 150 = 18 zł (pierwszy przedział skali, bez pomniejszenia PIT-2)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, styczen, date(2027, 1, 29))

    grudniowe = _pozycje(conn, grudzien)
    stycznia = _pozycje(conn, styczen)
    assert grudniowe[uczestnik][0] == Decimal("150")  # wpłata pracodawcy jest kosztem grudnia
    assert grudniowe[uczestnik][1] == Decimal("0")  # przychód PPK nie wchodzi do listy grudnia
    assert stycznia[uczestnik][1] == Decimal("150")  # przychód PPK wchodzi do listy stycznia
    assert stycznia[bez_ppk][1] == Decimal("0")
    assert stycznia[uczestnik][2] - stycznia[bez_ppk][2] == Decimal("150")
    assert stycznia[uczestnik][3] - stycznia[bez_ppk][3] == Decimal("18")


def test_robocza_lista_nie_zeruje_przychodu_ppk_drugiej_listy(jdg, rejestr_2027):
    """Dwie robocze listy stycznia tej samej osoby. Przychód 150 zł z grudniowej wpłaty stoi na pierwszej z nich, ale
    ta lista jest robocza i może zniknąć, więc druga nie dostaje przychodu 0: zachowuje 150 zł i zatwierdza się z nim,
    gdy pierwsza zostanie usunięta. Ręcznie: 1,5 % × 10 000 = 150 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    stycznia_a = _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    assert _pozycje(conn, stycznia_a)[uczestnik][1] == Decimal("150")
    stycznia_b = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1b/2027")
    _pozycja(cfg, conn, lista_id=stycznia_b, umowa_id=uczestnik, brutto="10000")
    _pozycja(cfg, conn, lista_id=stycznia_b, umowa_id=bez_ppk, brutto="10000")
    assert _pozycje(conn, stycznia_b)[uczestnik][1] == Decimal("150")

    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst_testowy("usuniecie"), lista_id=stycznia_a)
    _zatwierdz(cfg, conn, stycznia_b, date(2027, 1, 29))
    assert _pozycje(conn, stycznia_b)[uczestnik][1] == Decimal("150")


def test_bez_daty_przekazania_przychod_idzie_do_miesiaca_po_wyplacie(jdg, rejestr_2027):
    """Bez wpisu daty program przyjmuje termin z ustawy o PPK (art. 28 ust. 4: do 15. dnia następnego
    miesiąca), czyli miesiąc po wypłacie: przychód 150 zł w styczniu."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    styczen = _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, styczen, date(2027, 1, 29))

    assert _pozycje(conn, styczen)[uczestnik][1] == Decimal("150")
    assert _pozycje(conn, grudzien)[uczestnik][1] == Decimal("0")


def test_przekazanie_w_miesiacu_wyplaty_albo_wczesniej_odmowa(jdg, rejestr_2027):
    """Przychód z przekazania w miesiącu wypłaty wpadłby do zatwierdzonej listy grudnia, która już jest
    policzona bez niego. Program odmawia i wskazuje miesiąc następny."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    for data in ("2026-12-20", "2026-11-30"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            _przekaz(cfg, conn, grudzien, data)
        assert blad.value.kod == "place.ppk"


def test_przekazanie_tylko_dla_zatwierdzonej_listy(jdg, rejestr_2027):
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przekaz(cfg, conn, grudzien, "2027-01-10")
    assert blad.value.kod == "place.lista"


def test_zatwierdzenie_grudnia_odmowa_gdy_lista_stycznia_juz_jest(jdg, rejestr_2027):
    """Lista stycznia już liczona bez przychodu grudnia: zatwierdzenie grudnia musi odmówić, a lista
    grudnia zostaje robocza."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    assert blad.value.kod == "place.ppk"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (grudzien,)).fetchone()[0] == "roboczy"


def test_zatwierdzenie_grudnia_nie_blokuje_pustej_roboczej_listy_stycznia(jdg, rejestr_2027):
    """Pusta robocza lista stycznia nie ma pozycji uczestnika, więc nie liczyła jego przychodu PPK z grudnia.
    Odmowa zatwierdzenia grudnia (przychód 150 zł w styczniu) była błędem: lista grudnia się zatwierdza,
    a pozycja stycznia dostanie przychód, gdy ją policzy. Ręcznie: 1,5 % × 10 000 = 150 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (grudzien,)).fetchone()[0] == "zatwierdzona"


def test_przekazanie_w_miesiacu_z_istniejaca_lista_odmowa_chyba_ze_to_miesiac_domyslny(jdg, rejestr_2027):
    """Lista stycznia istnieje i ma przychód z domyślnego terminu: przekazanie w styczniu zostaje, ale
    przeniesienie na luty przenosiłoby przychód do listy, która go nie ma."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    _przekaz(cfg, conn, grudzien, "2027-01-14")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przekaz(cfg, conn, grudzien, "2027-02-05")
    assert blad.value.kod == "place.ppk"


def test_druga_lista_tego_samego_miesiaca_nie_dostaje_przychodu_ppk(jdg, rejestr_2027):
    """Przychód z jednej wpłaty wchodzi do jednej, zatwierdzonej listy: gdy pierwsza lista z wypłatą w styczniu
    jest zatwierdzona, druga pozycja tej umowy liczy się z przychodem PPK 0 (przychód 150 zł zostaje na pierwszej
    liście). Druga wpłata pracodawcy: 1,5 % × 1 000 zł = 15 zł. Przy roboczej pierwszej liście przychód zostaje przy
    drugiej, patrz test_robocza_lista_nie_zeruje_przychodu_ppk_drugiej_listy."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    styczen = _lista_stycznia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, styczen, date(2027, 1, 29))
    druga = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-30", numer="1b/2027")
    _pozycja(cfg, conn, lista_id=druga, umowa_id=uczestnik, brutto="1000")

    assert _pozycje(conn, styczen)[uczestnik][1] == Decimal("150")
    assert _pozycje(conn, druga)[uczestnik][1] == Decimal("0")
    assert _pozycje(conn, druga)[uczestnik][0] == Decimal("15")


def test_zatwierdzenie_stycznia_odmowa_gdy_uczestnik_nie_ma_pozycji(jdg, rejestr_2027):
    """Przychód PPK uczestnika musi mieć pozycję na liście stycznia; bez niej nie zostanie zaliczony,
    więc lista się nie zatwierdza."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz(cfg, conn, styczen, date(2027, 1, 29))
    assert blad.value.kod == "place.ppk"


def test_przychod_ppk_bez_wynagrodzenia_odmowa_bez_gotowki(jdg, rejestr_2027):
    """Pozycja z samym przychodem PPK i brutto 0, umowa trwa: stały KUP 250 zł, podstawa 300 − 250 = 50 zł, zaliczka
    12 % × 50 = 6 zł nie ma z czego być potrącona, więc odmowa z komunikatem o wynagrodzeniu w gotówce."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=styczen, umowa_id=uczestnik, brutto="0")
    assert blad.value.kod == "place.ppk"


def test_lista_sprzed_migracji_wlicza_wplate_w_miesiacu_wyplaty(jdg, rejestr_2027):
    """Lista sprzed migracji 0217 (`ppk_od_nastepnego` = 0) liczy wpłatę w miesiącu wypłaty, jak dotąd:
    przychód 150 zł w pozycji grudnia, a przekazania nie da się na niej wpisać."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista(cfg, conn, miesiac="2026-12", data_wyplaty="2026-12-31", numer="12/2026")
    conn.execute("UPDATE lista_plac SET ppk_od_nastepnego = 0 WHERE id = ?", (grudzien,))
    _pozycja(cfg, conn, lista_id=grudzien, umowa_id=uczestnik, brutto="10000")
    _pozycja(cfg, conn, lista_id=grudzien, umowa_id=bez_ppk, brutto="10000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))

    grudniowe = _pozycje(conn, grudzien)
    assert grudniowe[uczestnik][1] == Decimal("150")
    assert grudniowe[uczestnik][2] - grudniowe[bez_ppk][2] == Decimal("150")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przekaz(cfg, conn, grudzien, "2027-01-10")
    assert blad.value.kod == "place.ppk"


def test_uczestnik_odchodzacy_z_przychodem_ppk_bez_wynagrodzenia(jdg, rejestr_2027):
    """Umowa uczestnika skończyła się 31.12.2026. Grudniowa wypłata 20 000 zł, wpłata PPK 300 zł (1,5 %),
    przekazana 10.01.2027 wchodzi do listy stycznia 2027 jako przychód PPK pozycji z brutto 0. Ręcznie: 1,5 % ×
    20 000 = 300 zł; stały KUP 250 zł, podstawa 300 − 250 = 50 zł, zaliczka 12 % × 50 = 6 zł. Zaliczka nie ma z czego
    być pobrana, więc pozycja zostaje odrzucona z komunikatem, a nie zgadywaną kwotą."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31")
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")

    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0")
    assert blad.value.kod == "place.ppk"
    assert "2026-12-31" in str(blad.value)
    assert "(300" in str(blad.value)  # przychód PPK z przekazania: 1,5 % × 20 000 zł = 300 zł
    assert "(6 zł)" in str(blad.value)  # zaliczka po KUP 250 zł
    assert "--potwierdz-naleznosc-ppk" in str(blad.value)  # komunikat podaje drogę potwierdzenia


def _umowa_zakonczona(
    cfg, conn, *, pesel: str, obowiazuje_do: str, wniosek_31c: bool = False, pit2: bool = False,
    kup: str = "podstawowe",
) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=obowiazuje_do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup=kup,
        pit2=pit2,
        ppk="uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        wniosek_31c=wniosek_31c,
    )


@pytest.mark.parametrize("wniosek_31c, pit2", [(True, False), (False, True)])
def test_uczestnik_odchodzacy_z_wnioskiem_31c_albo_pit2_nie_zmienia_zaliczki(jdg, rejestr_2027, wniosek_31c, pit2):
    """Ten sam uczestnik z wnioskiem z art. 31c albo z PIT-2. Po ustaniu stosunku prawnego płatnik pomija wnioski
    i oświadczenia złożone wcześniej (art. 31a ust. 7 ustawy o PIT), więc ani wniosek 31c, ani pomniejszenie
    z art. 31b nie zmniejsza zaliczki. Ręcznie: 1,5 % × 20 000 zł = 300 zł przychodu, stały KUP 250 zł,
    podstawa 50 zł, zaliczka 12 % × 50 = 6 zł. Bez potwierdzenia pozycja odpada z komunikatem i nic nie zapisuje;
    z potwierdzeniem zaliczka wynosi 6 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(
        cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31", wniosek_31c=wniosek_31c, pit2=pit2
    )
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")

    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0")
    assert blad.value.kod == "place.ppk"
    assert "(6 zł)" in str(blad.value)
    assert "31a ust. 7" in str(blad.value)

    _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0", potwierdz_naleznosc_ppk=True)
    stycznia = _pozycje(conn, styczen)
    assert stycznia[odchodzacy][1] == Decimal("300")  # przychód PPK z przekazania
    assert stycznia[odchodzacy][3] == Decimal("6")  # zaliczka: 12 % × (300 − 250) zł, bez pomniejszenia i bez wniosku




# Rezygnacja z 30.06.2026 wraca do wpłat od 1.04.2027 (art. 23 ust. 6 ustawy o PPK). Okno od rezygnacji do 1.04.2027:
# PESEL 71101012342 (10.10.1971) kończy 55 lat w oknie, 56081512349 (15.08.1956) kończy 70 lat w oknie.
PESEL_55_W_OKNIE = "71101012342"
PESEL_70_W_OKNIE = "56081512349"


def _umowa_z_rezygnacja(cfg, conn, *, pesel: str) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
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
        ppk_rezygnacja_tekst="2026-06-30",
    )


def _wplaty_ppk(conn, lista_id: int, umowa_id: int) -> tuple[Decimal, Decimal]:
    pracodawca, uczestnik = conn.execute(
        "SELECT ppk_pracodawcy, ppk_uczestnika FROM pozycja_listy_plac WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (lista_id, umowa_id),
    ).fetchone()
    return Decimal(str(pracodawca)), Decimal(str(uczestnik))


def test_rezygnacja_wraca_do_wplat_od_1_kwietnia_roku_cyklu(jdg, rejestr_2027):
    """Lista za kwiecień 2027 niesie wpłaty po rezygnacji z 30.06.2026. Ręcznie: 1,5 % × 6000 = 90 zł
    wpłaty pracodawcy, 2 % × 6000 = 120 zł wpłaty uczestnika."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa_z_rezygnacja(cfg, conn, pesel=PESEL_BEZ_PPK)
    kwiecien = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-04-29", numer="4/2027")
    _pozycja(cfg, conn, lista_id=kwiecien, umowa_id=umowa, brutto="6000")
    assert _wplaty_ppk(conn, kwiecien, umowa) == (Decimal("90"), Decimal("120"))


def test_55_lat_w_oknie_bez_wniosku_lista_bez_wplat_bez_odmowy(jdg, rejestr_2027):
    """Uczestnik, który kończy 55 lat w oknie, dostaje wpłaty tylko na wniosek (ust. 9). Bez wniosku, czyli bez
    zmiany na uczestnictwo, kwietniowa pozycja nie niesie wpłat i nie jest odrzucana. Marzec jest przed wznowieniem."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa_z_rezygnacja(cfg, conn, pesel=PESEL_55_W_OKNIE)
    marzec = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-03-29", numer="3/2027")
    _pozycja(cfg, conn, lista_id=marzec, umowa_id=umowa, brutto="6000")
    assert _wplaty_ppk(conn, marzec, umowa) == (Decimal("0"), Decimal("0"))
    kwiecien = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-04-29", numer="4/2027")
    wynik = uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=kwiecien,
        umowa_id=umowa,
        brutto_tekst="6000",
    )
    assert _wplaty_ppk(conn, kwiecien, umowa) == (Decimal("0"), Decimal("0"))
    # Zero bez wniosku ma być widoczne: uwaga w wyniku podaje art. 23 ust. 9 i to, że wniosek wpisuje się zmianą umowy.
    assert len(wynik.uwagi) == 1
    assert "art. 23 ust. 9" in wynik.uwagi[0] and "ppk uczestniczy" in wynik.uwagi[0]


def _zlozenie_dra(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', ?, '2027-04-10T10:00:00Z', 'wyslane', 'program')",
        (okres,),
    )


def test_uczestnik_55_po_wniosku_wraca_do_wplat_mimo_zlozonej_dra(jdg, rejestr_2027):
    """Wniosek z art. 23 ust. 9 wpisany zmianą umowy na uczestnictwo przechodzi mimo złożonej DRA za marzec,
    bo wpłaty PPK nie wchodzą do DRA. Zatwierdzony marzec zostaje z zerem wpłat, bo wpłaty są zapisane
    na jego pozycji. Kwiecień ręcznie: 1,5 % × 6000 = 90 zł wpłaty pracodawcy, 2 % × 6000 = 120 zł uczestnika."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa_z_rezygnacja(cfg, conn, pesel=PESEL_55_W_OKNIE)
    marzec = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-03-29", numer="3/2027")
    _pozycja(cfg, conn, lista_id=marzec, umowa_id=umowa, brutto="6000")
    _zatwierdz(cfg, conn, marzec, date(2027, 3, 29))
    _zlozenie_dra(conn, "2027-03")
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta"),
        umowa_id=umowa,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    kwiecien = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-04-29", numer="4/2027")
    _pozycja(cfg, conn, lista_id=kwiecien, umowa_id=umowa, brutto="6000")
    assert _wplaty_ppk(conn, kwiecien, umowa) == (Decimal("90"), Decimal("120"))
    assert _wplaty_ppk(conn, marzec, umowa) == (Decimal("0"), Decimal("0"))


def test_uczestnik_70_lat_w_oknie_bez_wplat_w_kwietniu(jdg, rejestr_2027):
    """Ukończenie 70 lat po rezygnacji i przed 1.04.2027 wyłącza wpłaty (art. 23 ust. 8): 0 zł i 0 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa_z_rezygnacja(cfg, conn, pesel=PESEL_70_W_OKNIE)
    kwiecien = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-04-29", numer="4/2027")
    _pozycja(cfg, conn, lista_id=kwiecien, umowa_id=umowa, brutto="6000")
    assert _wplaty_ppk(conn, kwiecien, umowa) == (Decimal("0"), Decimal("0"))


def test_przekazanie_z_literowka_w_roku_odmowa(jdg, rejestr_2027):
    """Literówka 2036 zamiast 2027 przy wypłacie 31.12.2026: przekazanie wypada ponad rok po roku wypłaty, więc
    odmowa, a data zostaje pusta. Przed poprawką przychód PPK (1,5 % × 10 000 zł = 150 zł) przeniósłby się na 2036."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przekaz(cfg, conn, grudzien, "2036-01-15")
    assert blad.value.kod == "place.ppk"
    wiersz = conn.execute("SELECT data_przekazania_ppk FROM lista_plac WHERE id = ?", (grudzien,)).fetchone()
    assert tuple(wiersz) == (None,)


def test_wydruk_pokazuje_nature_i_wlacza_ja_do_sumy(jdg, rejestr_2027):
    """Natura 300 zł na pozycji pracownika: wydruk ma wiersz „natura 300,00”, a ta kwota jest w SUMIE. Przed
    poprawką wydruk tych składników nie pokazywał, więc suma nie zgadzała się z listą (netto i koszt je mają)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, _bez_ppk = _umowy(cfg, conn)
    lista = _lista(cfg, conn, miesiac="2026-12", data_wyplaty="2026-12-31", numer="12/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista,
        umowa_id=uczestnik,
        brutto_tekst="6000",
        natura_tekst="300",
    )
    wydruk = uslugi_place.wydruk_listy_plac(cfg, conn, lista)
    assert "\n  natura 300,00\n" in wydruk
    assert ", natura 300,00" in wydruk.split("SUMA")[1]


def test_pit11_odmawia_gdy_przychod_ppk_nie_ma_listy_w_miesiacu_przekazania(tmp_path, jdg, rejestr_2027):
    """Grudniowa wpłata 150 zł (1,5 % × 10 000 zł) przekazana 10.01.2027, a lista stycznia nie powstała. Przychód
    wchodzi tylko do pozycji listy z wypłatą w styczniu, więc PIT-11 za 2027 odmawia, zamiast go pominąć. Przed
    poprawką PIT-11 nie sprawdzał tego i szedł dalej, a odmowa z kodem place.ppk nie padała."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, _bez_ppk = _umowy(cfg, conn)
    grudzien = _lista(cfg, conn, miesiac="2026-12", data_wyplaty="2026-12-31", numer="12/2026")
    _pozycja(cfg, conn, lista_id=grudzien, umowa_id=uczestnik, brutto="10000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    luty = _lista(cfg, conn, miesiac="2027-02", data_wyplaty="2027-02-26", numer="2/2027")
    _pozycja(cfg, conn, lista_id=luty, umowa_id=uczestnik, brutto="10000")
    _zatwierdz(cfg, conn, luty, date(2027, 2, 26))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.wystaw_pit11(
            cfg, conn, kontekst=kontekst_testowy("pit11"), rok=2027, katalog=tmp_path, dzis=date(2028, 2, 1)
        )
    assert blad.value.kod == "place.ppk"
    assert "2027-01" in str(blad.value)
    assert "Anna Testowa (PESEL 900101" in str(blad.value)
    assert "dla tej osoby nie powstaje" in str(blad.value)


def _liczba_wierszy(conn, lista_id: int, umowa_id: int | None = None) -> int:
    if umowa_id is None:
        zapytanie, parametry = "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)
    else:
        zapytanie = "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ? AND umowa_placowa_id = ?"
        parametry = (lista_id, umowa_id)
    return int(conn.execute(zapytanie, parametry).fetchone()[0])


@pytest.mark.parametrize("wniosek_31c, pit2", [(False, False), (True, False), (False, True)])
def test_odejscie_ppk_bez_potwierdzenia_odmowa_i_baza_bez_zmian(jdg, rejestr_2027, wniosek_31c, pit2):
    """Uczestnik po ustaniu umowy, przychód PPK 300 zł, bez potwierdzenia: pozycja odpada z komunikatem i nic
    nie zapisuje. Ręcznie: stały KUP 250 zł, podstawa 50 zł, zaliczka 12 % × 50 = 6 zł, netto 0 − 6 = −6 zł. Wniosek 31c i PIT-2 tej odmowy nie
    zmieniają, bo po ustaniu umowy płatnik pomija wnioski i oświadczenia (art. 31a ust. 7 ustawy o PIT)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(
        cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31", wniosek_31c=wniosek_31c, pit2=pit2
    )
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")

    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    przed = _liczba_wierszy(conn, styczen)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0")
    assert blad.value.kod == "place.ppk"
    assert "(6 zł)" in str(blad.value)
    assert "--potwierdz-naleznosc-ppk" in str(blad.value)
    assert _liczba_wierszy(conn, styczen) == przed
    assert _liczba_wierszy(conn, styczen, odchodzacy) == 0


@pytest.mark.parametrize("wniosek_31c, pit2", [(False, False), (True, False), (False, True)])
def test_odejscie_ppk_z_potwierdzeniem_lista_sie_zatwierdza_bez_wyplaty(jdg, rejestr_2027, wniosek_31c, pit2):
    """Lista stycznia: uczestnik po ustaniu umowy (przychód PPK 300 zł, potwierdzony) i zwykły pracownik 10 000 zł.
    Ręcznie: stały KUP 250 zł, podstawa 50 zł, zaliczka 12 % × 50 = 6 zł, netto −6 zł. Wypłata (netto) tej
    pozycji to 0 zł, więc przelewu nie ma, a należność od uczestnika to 6 zł. Dekret tej pozycji: Wn 230 należność 6 zł,
    Ma 224 zaliczka 6 zł, Wn 6 = Ma 6. Wpłata PPK 300 zł to koszt listy grudnia, nie tej pozycji."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(
        cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31", wniosek_31c=wniosek_31c, pit2=pit2
    )
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")

    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0", potwierdz_naleznosc_ppk=True)
    _zatwierdz(cfg, conn, styczen, date(2027, 1, 29))

    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (styczen,)).fetchone()[0]
    assert status == "zatwierdzona"
    netto, naleznosc, zaliczka, przychod = conn.execute(
        "SELECT netto, naleznosc_od_uczestnika, zaliczka, ppk_przychod FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (styczen, odchodzacy),
    ).fetchone()
    assert Decimal(netto) == Decimal("0")  # wypłata 0 zł: nic nie idzie na przelew
    assert Decimal(naleznosc) == Decimal("6")  # należność od uczestnika
    assert Decimal(zaliczka) == Decimal("6")  # zaliczka: 12 % × (300 − 250) zł, bez pomniejszenia i bez wniosku
    assert Decimal(przychod) == Decimal("300")

    pozycje = [p for p in lista_plac.pozycje_listy(conn, styczen) if p.umowa_id == odchodzacy]
    dekret = uslugi_place._pozycje_dekretu(pozycje)
    wn = sum((d.kwota for d in dekret if d.strona == "Wn"), Decimal(0))
    ma = sum((d.kwota for d in dekret if d.strona == "Ma"), Decimal(0))
    assert wn == ma == Decimal("6")
    assert any(
        d.konto_numer == uslugi_place.KONTO_ROZRACHUNKI_Z_PRACOWNIKAMI and d.strona == "Wn" and d.kwota == Decimal("6")
        for d in dekret
    )
    assert not any(d.strona == "Ma" and d.kwota < 0 for d in dekret)


def test_ppk_bez_zakonczonej_umowy_nie_przyjmuje_potwierdzenia(jdg, rejestr_2027):
    """Potwierdzenie dotyczy tylko uczestnika po ustaniu umowy. Umowa trwa, więc pozycja z brutto 0 i przychodem PPK
    ma zaliczkę 6 zł po KUP 250 zł (netto −6 zł) i jest odmawiana jak dotąd, nawet z potwierdzeniem: zaliczka idzie z wynagrodzenia."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik = _umowa(cfg, conn, pesel=PESEL_UCZESTNIK, ppk="uczestniczy")
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")

    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=styczen, umowa_id=uczestnik, brutto="0", potwierdz_naleznosc_ppk=True)
    assert blad.value.kod == "place.ppk"
    assert "Gotówka z pozycji" in str(blad.value)
    assert _liczba_wierszy(conn, styczen) == 0


def test_przychod_ppk_150_bez_wynagrodzenia_zaliczki_nie_ma(jdg, rejestr_2027):
    """Umowa trwa, pozycja z brutto 0 i przychodem PPK 150 zł. Ręcznie: 1,5 % × 10 000 zł = 150 zł. Stały KUP
    250 zł ogranicza się do przychodu opodatkowanego 150 zł, więc KUP 150 zł, podstawa 150 − 150 = 0 zł, zaliczka
    0 zł, netto 0 zł. Pozycja zapisuje się bez potwierdzenia i bez należności od uczestnika."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    uczestnik, bez_ppk = _umowy(cfg, conn)
    grudzien = _lista_grudnia(cfg, conn, uczestnik, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=uczestnik, brutto="0")

    assert _pozycje(conn, styczen)[uczestnik] == (Decimal("0"), Decimal("150"), Decimal("0"), Decimal("0"))
    kup, kup_staly, netto, naleznosc = conn.execute(
        "SELECT kup, kup_staly, netto, naleznosc_od_uczestnika FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (styczen, uczestnik),
    ).fetchone()
    assert Decimal(kup) == Decimal("150")
    assert Decimal(kup_staly) == Decimal("150")
    assert Decimal(netto) == Decimal("0")
    assert Decimal(naleznosc or 0) == Decimal("0")


def test_odejscie_ppk_150_zapisuje_sie_bez_potwierdzenia(jdg, rejestr_2027):
    """Uczestnik po ustaniu umowy, przychód PPK 150 zł: stały KUP 150 zł pokrywa go w całości, zaliczka 0 zł, netto 0 zł.
    Nic nie wymaga potwierdzenia ani należności od uczestnika."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31")
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk)
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0")

    assert _pozycje(conn, styczen)[odchodzacy] == (Decimal("0"), Decimal("150"), Decimal("0"), Decimal("0"))
    netto, naleznosc = conn.execute(
        "SELECT netto, naleznosc_od_uczestnika FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (styczen, odchodzacy),
    ).fetchone()
    assert Decimal(netto) == Decimal("0")
    assert Decimal(naleznosc or 0) == Decimal("0")


def test_odejscie_ppk_z_kup_podwyzszonym_liczy_kup_podstawowy(jdg, rejestr_2027):
    """Umowa z KUP podwyższonym (300 zł) kończy się 31.12.2026. Po ustaniu płatnik pomija oświadczenie z art. 32 ust. 7
    (art. 31a ust. 7 ustawy o PIT), więc zostaje KUP 250 zł. Ręcznie: PPK 300 zł − 250 zł = podstawa 50 zł, zaliczka
    12 % × 50 = 6 zł, należność od uczestnika 6 zł. Bez tej poprawki KUP 300 zł zjada cały przychód i zaliczka wynosi 0 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(
        cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31", kup="podwyzszone"
    )
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0", potwierdz_naleznosc_ppk=True)

    netto, naleznosc, zaliczka, kup_staly = conn.execute(
        "SELECT netto, naleznosc_od_uczestnika, zaliczka, kup_staly FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (styczen, odchodzacy),
    ).fetchone()
    assert Decimal(kup_staly) == Decimal("250")
    assert Decimal(zaliczka) == Decimal("6")
    assert Decimal(naleznosc) == Decimal("6")
    assert Decimal(netto) == Decimal("0")


def test_odejscie_ppk_pomija_zwolnienie_152_154_z_oswiadczenia(jdg, rejestr_2027):
    """Oświadczenie o czworgu dzieciach (art. 21 ust. 1 pkt 153) z 5.01.2026. Po ustaniu umowy płatnik pomija je
    (art. 31a ust. 7 i 8 ustawy o PIT), tak jak PIT-2. Ręcznie: PPK 300 zł nie jest zwolnione, KUP 250 zł, podstawa
    50 zł, zaliczka 6 zł, należność 6 zł. Gdyby zwolnienie działało, całe 300 zł byłoby zwolnione i zaliczka 0 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    odchodzacy = _umowa_zakonczona(cfg, conn, pesel=PESEL_UCZESTNIK, obowiazuje_do="2026-12-31")
    uslugi_place.ustaw_zwolnienie_art21(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwolnienie art. 21"),
        umowa_id=odchodzacy,
        rodzaj="rodzina_153",
        data_tekst="2026-01-05",
        dzieci_tekst="4",
    )
    bez_ppk = _umowa(cfg, conn, pesel=PESEL_BEZ_PPK, ppk="nie_uczestniczy")
    grudzien = _lista_grudnia(cfg, conn, odchodzacy, bez_ppk, brutto_uczestnika="20000")
    _zatwierdz(cfg, conn, grudzien, date(2026, 12, 31))
    _przekaz(cfg, conn, grudzien, "2027-01-10")
    styczen = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-01-29", numer="1/2027")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=bez_ppk, brutto="10000")
    _pozycja(cfg, conn, lista_id=styczen, umowa_id=odchodzacy, brutto="0", potwierdz_naleznosc_ppk=True)

    zaliczka, naleznosc, zwolniony_152 = conn.execute(
        "SELECT zaliczka, naleznosc_od_uczestnika, zwolniony_152_154 FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (styczen, odchodzacy),
    ).fetchone()
    assert Decimal(zwolniony_152) == Decimal("0")
    assert Decimal(zaliczka) == Decimal("6")
    assert Decimal(naleznosc) == Decimal("6")
