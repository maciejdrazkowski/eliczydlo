"""Natura na liście płac, samochód służbowy (art. 12 ust. 2a–2b), umowa o dzieło (art. 13 pkt 8),
KUP 50% twórcy (art. 22 ust. 9 pkt 3), oświadczenie PIT-2 u wielu płatników (art. 31b) i wniosek
o niepobieranie zaliczek (art. 31c) na listach płac.

Wartości ręczne (zł):
- samochód do 60 kW: 250 miesięcznie; 10 dni prywatnego użytku: 250 × 10 / 30 = 83,33 (ust. 2b);
- umowa o dzieło 1000 zł: KUP 20% bez składek = 200; zaliczka 12% z 800 = 96; netto 904;
- umowa o dzieło 150 zł: ryczałt 12% = 18; netto 132;
- pracownik 8000 zł, twórca z 2000 zł: składki E/R/C na 8000 zł to 13,71% = 1096,80; na część
  autorską 2000/8000 z nich 274,20; KUP twórcy = 50% × (2000 − 274,20) = 862,90;
- PIT-2 u jednego płatnika pomniejsza zaliczkę o 300 zł, u dwóch o 150 zł (1/12 i 1/24 z 3600 zł);
- wniosek art. 31c: przy 8000 zł miesięcznie podstawa PIT wynosi 6653 zł (8000 − 1096,80 − 250),
  więc do 30 000 zł dochodu (narastająco) zaliczki nie ma; czwarta lista (26 612 zł) jeszcze bez zaliczki,
  piąta (33 265 zł) już z zaliczką.

Dane fikcyjne: PESEL-e z poprawną cyfrą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import lista as lista_plac
from eliczydlo.place import obliczenia
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_MLODY = "05261500209"  # 2005-06-15, do 26. roku życia w 2027 r.
KATALOG_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd"
PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, z poprawną sumą kontrolną
PESEL_DZIELO = "85010100029"  # 1985-01-01, kobieta, z poprawną sumą kontrolną
PESEL_PRACOWNIK_2 = "80010100017"  # 1980-01-01, mężczyzna, z poprawną sumą kontrolną

_START = date(2027, 1, 1)


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=_START, wartosc=Decimal("0"))
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("stopa wypadkowa"),
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def rejestr_2027(monkeypatch):
    """Stawki FP, FS i FGŚP od 1.01.2027 z wartości 2026 (ustawa budżetowa 2027 nieogłoszona)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _umowa(cfg, conn, *, pesel: str, rodzaj: str = "umowa_o_prace", kup: str = "podstawowe",
           pit2: bool = False, pit2_platnikow: int = 1, wniosek_31c: bool = False,
           od: str = "2027-01-01", kod: str | None = "011000", nazwisko: str = "Testowa",
           naleznosc_umowy_tekst: str | None = None) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko=nazwisko,
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=kod,
        kup=kup,
        pit2=pit2,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1" if rodzaj == "umowa_o_prace" else None,
        dzielo_na_rzecz_pracodawcy=False if rodzaj == "umowa_o_dzielo" else None,
        pit2_platnikow=pit2_platnikow,
        wniosek_31c=wniosek_31c,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
    )


def _lista(cfg, conn, *, miesiac: str, data_wyplaty: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst="",
    )


def _pozycja(cfg, conn, *, lista_id: int, umowa_id: int, brutto: str, **kwargs) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
        **kwargs,
    ).id


def _zatwierdz(cfg, conn, lista_id: int, dnia: date) -> None:
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=dnia
    )


def _pozycja_wiersz(conn, pozycja_id: int) -> dict[str, Decimal]:
    kolumny = ("brutto", "natura", "kup", "kup_autorski", "zaliczka", "netto", "zdrowotna", "zwolniony_art21")
    wiersz = conn.execute(
        f"SELECT {', '.join(kolumny)} FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return {nazwa: Decimal(str(wartosc)) for nazwa, wartosc in zip(kolumny, wiersz)}


def test_natura_samochodu_stawka_z_rejestru_i_dni(rejestr_2027):
    """Stawki z rejestru reguł: 250 zł do 60 kW i elektryczny, 400 zł pozostałe; część miesiąca 1/30 za dzień."""
    stawki = obliczenia.Stawki.z_rejestru(date(2027, 3, 1))
    assert obliczenia.natura_samochodu(stawki, "do_60kw", None) == Decimal("250.00")
    assert obliczenia.natura_samochodu(stawki, "powyzej_60kw", None) == Decimal("400.00")
    assert obliczenia.natura_samochodu(stawki, "elektryczny", None) == Decimal("250.00")
    assert obliczenia.natura_samochodu(stawki, "do_60kw", 10) == Decimal("83.33")
    with pytest.raises(ValueError):
        obliczenia.natura_samochodu(stawki, "do_60kw", 0)
    with pytest.raises(ValueError):
        obliczenia.natura_samochodu(stawki, "nieznany", None)


def test_natura_wchodzi_do_przychodu_nie_do_gotowki(jdg, rejestr_2027):
    """Pracownik 8000 zł w gotówce i samochód do 60 kW (250 zł): przychód 8250, natura 250 w pozycji,
    netto (gotówka) niższe niż bez natury o składki i zaliczkę od natury, a nie o samą natury."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    bez = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000"))
    lista2 = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-05-10")
    z_natura = _pozycja_wiersz(
        conn, _pozycja(cfg, conn, lista_id=lista2, umowa_id=umowa, brutto="8000", samochod="do_60kw")
    )
    assert z_natura["brutto"] == Decimal("8250")
    assert z_natura["natura"] == Decimal("250")
    # Ręcznie: bez natury składki E/R/C 1096,80, zdrowotna 621,29, zaliczka 798 (podstawa 6653),
    # netto 8000 − 1096,80 − 621,29 − 798 = 5483,91. Z naturą 250 zł: składki 1131,08, zdrowotna
    # 640,70, zaliczka 824 (podstawa 6869), netto 8250 − 250 − 1131,08 − 640,70 − 824 = 5404,22.
    assert bez["netto"] == Decimal("5483.91")
    assert z_natura["netto"] == Decimal("5404.22")


def test_natura_bez_gotowki_na_skladki_odmowa(jdg, rejestr_2027):
    """Gotówka 100 zł i natura 5000 zł: składki i zaliczka od natury nie mają skąd pójść. Odmowa."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="100", natura_tekst="5000")
    assert blad.value.kod == "place.natura"


def test_samochod_tylko_dla_pracownika(jdg, rejestr_2027):
    cfg, conn = jdg
    umowa = _umowa(
        cfg, conn, pesel=PESEL_DZIELO, rodzaj="umowa_o_dzielo", kup="procent20", kod=None,
        naleznosc_umowy_tekst="1000,00",
    )
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="1000", samochod="do_60kw")
    assert blad.value.kod == "place.natura"


def test_umowa_o_dzielo_kup_20_bez_skladek(jdg, rejestr_2027):
    """Dzieło 1000 zł: bez składek ZUS i zdrowotnej, KUP 20% = 200, zaliczka 12% z 800 = 96, netto 904."""
    cfg, conn = jdg
    umowa = _umowa(
        cfg, conn, pesel=PESEL_DZIELO, rodzaj="umowa_o_dzielo", kup="procent20", kod=None,
        naleznosc_umowy_tekst="1000,00",
    )
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    wiersz = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="1000"))
    assert wiersz["zdrowotna"] == Decimal("0")
    assert wiersz["kup"] == Decimal("200.00")
    assert wiersz["zaliczka"] == Decimal("96")
    assert wiersz["netto"] == Decimal("904")


def test_umowa_o_dzielo_ryczalt_do_200(jdg, rejestr_2027):
    """Dzieło 150 zł: ryczałt 12% bez KUP, zaliczka 18, netto 132. Należność umowy 150 zł (art. 30 ust. 1 pkt 5a)."""
    cfg, conn = jdg
    umowa = _umowa(
        cfg, conn, pesel=PESEL_DZIELO, rodzaj="umowa_o_dzielo", kup="procent20", kod=None,
        naleznosc_umowy_tekst="150,00",
    )
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    wiersz = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="150"))
    assert wiersz["zaliczka"] == Decimal("18")
    assert wiersz["netto"] == Decimal("132")


def test_umowa_o_dzielo_z_wlasnym_pracodawca_odmowa(jdg, rejestr_2027):
    """Ta sama osoba ma umowę o pracę u tego płatnika w tym okresie: dzieło jest odmową z komunikatem."""
    cfg, conn = jdg
    _umowa(cfg, conn, pesel=PESEL_PRACOWNIK_2)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _umowa(
            cfg, conn, pesel=PESEL_PRACOWNIK_2, rodzaj="umowa_o_dzielo", kup="procent20",
            kod=None, od="2027-06-01", nazwisko="Testowa",
        )
    assert blad.value.kod == "place.dzielo"


def test_kup_tworcy_50_proc_od_czesci_bez_skladek(jdg, rejestr_2027):
    """Pracownik 8000 zł, z tego 2000 zł z praw autorskich: KUP twórcy 50% × (2000 − 274,20) = 862,90."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, kup="tworca")
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    wiersz = _pozycja_wiersz(
        conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000", autorskie_tekst="2000")
    )
    assert wiersz["kup_autorski"] == Decimal("862.90")
    assert wiersz["kup"] == Decimal("862.90") + Decimal("250.00")


def test_udzial_autorski_bez_kup_tworcy_odmowa(jdg, rejestr_2027):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000", autorskie_tekst="2000")
    assert blad.value.kod == "place.kup"


def _ubezpieczony_umowy(conn, umowa_id: int) -> int:
    return int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0])


def test_limit_kup_roku_nie_liczy_stalego_kup_pracownika(jdg, rejestr_2027):
    """Pracownik 8000 zł bez praw autorskich, zatwierdzona lista za marzec: stały KUP 250 zł (art. 22 ust. 2)
    nie jest KUP z ust. 9 pkt 1–3, więc nie zajmuje rocznego limitu z ust. 9a. Obciążenie roku: 0,00 zł."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    wiersz = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000"))
    assert wiersz["kup"] == Decimal("250.00")
    _zatwierdz(cfg, conn, lista, date(2027, 4, 10))
    assert lista_plac.obciazenie_limitu_kup_roku(conn, _ubezpieczony_umowy(conn, umowa), rok=2027) == Decimal("0")


def test_limit_kup_roku_liczy_tylko_kup_tworcy_pracownika(jdg, rejestr_2027):
    """Pracownik 8000 zł, z tego 2000 zł z praw autorskich, zatwierdzona lista za marzec: w limicie jest KUP twórcy
    862,90 (ręcznie, jak w teście KUP twórcy), a nie kolumna `kup` 1112,90 (862,90 + stały 250 zł)."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, kup="tworca")
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000", autorskie_tekst="2000")
    _zatwierdz(cfg, conn, lista, date(2027, 4, 10))
    assert lista_plac.obciazenie_limitu_kup_roku(conn, _ubezpieczony_umowy(conn, umowa), rok=2027) == Decimal("862.90")


def test_limit_kup_tworcy_roku_przycina_kup_autorski_do_120000(jdg, rejestr_2027):
    """Art. 22 ust. 9a: KUP z ust. 9 pkt 1–3 w roku nie przekraczają pierwszego przedziału skali (120 000 zł,
    `PIT_SKALA_PROG`). Dzieło bez składek, więc KUP twórcy = 50 % części autorskiej.
    Lista 1 (marzec, wypłata 10.04): autorskie 200 000 zł, KUP 100 000 zł; zatwierdzona. Zostaje 120 000 − 100 000 = 20 000 zł.
    Lista 2 (kwiecień, wypłata 10.05): autorskie 100 000 zł, KUP 50 000 zł, przycięty do 20 000 zł.
    Obciążenie roku po obu listach: 100 000 + 20 000 = 120 000 zł (dokładnie do progu)."""
    cfg, conn = jdg
    umowa = _umowa(
        cfg, conn, pesel=PESEL_DZIELO, rodzaj="umowa_o_dzielo", kup="tworca", kod=None,
        naleznosc_umowy_tekst="200000,00",
    )
    lista1 = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    pozycja1 = _pozycja(cfg, conn, lista_id=lista1, umowa_id=umowa, brutto="200000", autorskie_tekst="200000")
    assert _pozycja_wiersz(conn, pozycja1)["kup_autorski"] == Decimal("100000.00")
    _zatwierdz(cfg, conn, lista1, date(2027, 4, 10))

    lista2 = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-05-10")
    pozycja2 = _pozycja(cfg, conn, lista_id=lista2, umowa_id=umowa, brutto="100000", autorskie_tekst="100000")
    assert _pozycja_wiersz(conn, pozycja2)["kup_autorski"] == Decimal("20000.00")
    _zatwierdz(cfg, conn, lista2, date(2027, 5, 10))
    assert lista_plac.obciazenie_limitu_kup_roku(
        conn, _ubezpieczony_umowy(conn, umowa), rok=2027
    ) == Decimal("120000")


def test_limit_kup_tworcy_liczy_zwolnienie_mlodych_z_art_22_ust_9aa(jdg, rejestr_2027):
    """Art. 22 ust. 9aa: w limicie 120 000 zł jest też przychód zwolniony z art. 21 ust. 1 pkt 148 lit. a (umowa o pracę,
    osoba przed 26. rokiem życia, limit 85 528 zł). Lista 1 (marzec, wypłata 10.04): 85 528 zł wynagrodzenia bez praw
    autorskich, cały limit zwolnienia, zatwierdzona. Lista 2 (kwiecień, wypłata 10.05): autorskie 200 000 zł. Składki E/R/C
    13,71 % × 200 000 = 27 420 zł, KUP twórcy 50 % × (200 000 − 27 420) = 86 290 zł, ale w roku zostaje
    120 000 − 85 528 = 34 472 zł. Obciążenie roku: 85 528 + 34 472 = 120 000 zł. Bez zwolnienia w limicie byłoby 86 290 zł."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODY, kup="tworca")
    lista1 = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    _pozycja(cfg, conn, lista_id=lista1, umowa_id=umowa, brutto="85528")
    _zatwierdz(cfg, conn, lista1, date(2027, 4, 10))

    lista2 = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-05-10")
    pozycja2 = _pozycja(cfg, conn, lista_id=lista2, umowa_id=umowa, brutto="200000", autorskie_tekst="200000")
    assert _pozycja_wiersz(conn, pozycja2)["kup_autorski"] == Decimal("34472.00")
    _zatwierdz(cfg, conn, lista2, date(2027, 5, 10))
    assert lista_plac.obciazenie_limitu_kup_roku(
        conn, _ubezpieczony_umowy(conn, umowa), rok=2027
    ) == Decimal("120000")


def test_pit2_u_dwoch_platnikow_pomniejsza_o_polowe(jdg, rejestr_2027):
    """Zaliczka u jednego płatnika (1/12 = 300 zł) jest o 150 zł wyższa niż u dwóch (1/24 = 150 zł)."""
    cfg, conn = jdg
    jeden = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, pit2=True, pit2_platnikow=1)
    lista = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    zaliczka_1 = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista, umowa_id=jeden, brutto="8000"))["zaliczka"]
    dwa = _umowa(cfg, conn, pesel=PESEL_DZIELO, pit2=True, pit2_platnikow=2, nazwisko="Druga")
    lista2 = _lista(cfg, conn, miesiac="2027-03", data_wyplaty="2027-04-10")
    zaliczka_2 = _pozycja_wiersz(conn, _pozycja(cfg, conn, lista_id=lista2, umowa_id=dwa, brutto="8000"))["zaliczka"]
    assert zaliczka_2 - zaliczka_1 == Decimal("150")


def test_wniosek_31c_zaliczka_zero_do_30000_potem_pobierana(jdg, rejestr_2027):
    """Wniosek z art. 31c przy PIT-2 (1 płatnik, 300 zł miesięcznie): zaliczka 0, dopóki dochód narastająco nie
    przekroczy 30 000 zł. Piąta lista (podstawa 6653 zł, 12 %) płaci 798 zł bez pomniejszenia z art. 31b, bo 31c
    wyłącza je w zaliczce. Gdyby pomniejszenie weszło, byłoby 798 − 300 = 498 zł."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, pit2=True, wniosek_31c=True)
    zaliczki = []
    for miesiac in range(1, 6):
        lista = _lista(cfg, conn, miesiac=f"2027-{miesiac:02d}", data_wyplaty=f"2027-{miesiac + 1:02d}-10")
        pozycja = _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="8000")
        zaliczki.append(_pozycja_wiersz(conn, pozycja)["zaliczka"])
        _zatwierdz(cfg, conn, lista, date(2027, miesiac + 1, 10))
    assert zaliczki[:4] == [Decimal("0")] * 4
    assert zaliczki[4] == Decimal("798")


def _pit11(zwolnione: podatki_pit11.ZwolnieniePit11 | None) -> bytes:
    """Informacja PIT-11 za listopad 2027 z pozycji: przychód opodatkowany 2472, zwolniony 5528."""
    return podatki_pit11.buduj_xml(
        podatki_pit11.InformacjaPit11(
            rok=2027,
            kod_urzedu="0202",
            platnik=podatki_pit11.PlatnikNiefizyczny(nip=NIP_TESTOWY, pelna_nazwa="Testowa Spółka"),
            podatnik=podatki_pit11.OsobaFizyczna(
                imie="Anna",
                nazwisko="Testowa",
                data_urodzenia=date(2005, 6, 15),
                identyfikator=PESEL_MLODY,
            ),
            adres=podatki_pit11.Adres(
                miejscowosc="Warszawa",
                kod_pocztowy="00-950",
                wojewodztwo=None,
                powiat=None,
                gmina=None,
                ulica="Testowa",
                nr_domu="1",
                nr_lokalu=None,
            ),
            wiersze={1: podatki_pit11.Wiersz(Decimal("2472"), Decimal("0"), 247)},
            skladki_spoleczne=Decimal("0"),
            zdrowotna=Decimal("0"),
            zwolnione=zwolnione,
        ),
        katalog_xsd=KATALOG_XSD,
    )


def _wartosc_pit11(xml: bytes, pole: str) -> str | None:
    element = etree.fromstring(xml).find(f".//{{{podatki_pit11.NS}}}{pole}")
    return None if element is None else element.text


def test_pit11_zwolniony_przychod_w_p_109_nie_w_przychodzie():
    """Listopad 2027, zwolnione 5528 zł z art. 21 ust. 1 pkt 148: P_109 (P_110 praca), P_29 tylko 2472 zł."""
    xml = _pit11(podatki_pit11.ZwolnieniePit11(razem=Decimal("5528"), stosunek_pracy=Decimal("5528"), zlecenie=Decimal("0")))
    assert _wartosc_pit11(xml, "P_29") == "2472.00"
    assert _wartosc_pit11(xml, "P_109") == "5528.00"
    assert _wartosc_pit11(xml, "P_110") == "5528.00"
    assert _wartosc_pit11(xml, "P_111") is None


def test_pit11_bez_zwolnienia_bez_p_109():
    xml = _pit11(None)
    assert _wartosc_pit11(xml, "P_109") is None
    assert _wartosc_pit11(xml, "P_29") == "2472.00"
