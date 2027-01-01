"""Obniżenie składki zdrowotnej do zaliczki z art. 83 ust. 1, 2a i 2b ustawy o świadczeniach.

Zaliczka hipotetyczna to zaliczka PIT z 31.12.2021 (art. 27 ust. 1 i 1b, art. 32 ust. 1 i 3, art. 41 ust. 1
ustawy o PIT, Dz.U. 2021 poz. 1128). Kwota z art. 83 ust. 2b zostaje w groszach; podstawa zaliczki
w pełnych złotych. Wszystkie oczekiwane kwoty policzone ręcznie; dane fikcyjne, PESEL-e z poprawną cyfrą
kontrolną.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import kartoteka, obliczenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)
PESEL_MEZCZYZNA = "90010100009"  # 1990-01-01: powyżej 26 lat, bez zwolnienia z pkt 148
PESEL_MLODY = "05261500209"  # 2005-06-15: w 2027 r. 22 lata, zwolnienie z art. 21 ust. 1 pkt 148
PESEL_ZARZAD = "78030500007"  # 1978-03-05, powołanie bez umowy o pracę
ZAKRES_ETAT = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
ZAKRES_ZLECENIE = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
STOPA = Decimal("0.0167")


def _wylicz(**zmiany):
    argumenty = {
        "brutto": Decimal("700.00"),
        "zakres": ZAKRES_ETAT,
        "kup": "podstawowe",
        "pit2": True,
        "stopa_wypadkowa": STOPA,
        "plec": obliczenia.plec_z_pesel(PESEL_MEZCZYZNA),
        "urodzenie": kartoteka.data_urodzenia_z_pesel(PESEL_MEZCZYZNA),
        "pierwszy_dzien": MIESIAC,
        "stawki": STAWKI,
        "wynagrodzenie_chorobowe": Decimal("0"),
        "zasilek_platnika": Decimal("0"),
        "ppk_uczestniczy": False,
        "ppk_przychod": Decimal("0"),
        "obnizenie_art_83": True,
    }
    argumenty.update(zmiany)
    return obliczenia.wylicz(**argumenty)


# Etat 700 zł, PIT-2, KUP 250 zł, 1990 r. Składki społeczne 9,76 % + 1,5 % + 2,45 % z 700 = 95,97.
# Podstawa zdrowotnej 700 − 95,97 = 604,03; 9 % = 54,36.
# Zaliczka z art. 83 ust. 2b: podstawa 700 − 95,97 − 250 = 354,03 → 354 zł; 17 % × 354 = 60,18;
# 1/12 z 525,12 = 43,76 (art. 27 ust. 1b pkt 1, art. 32 ust. 3); 60,18 − 43,76 = 16,42 zł, bez zaokrąglania.
# Składka = min(54,36; 16,42) = 16,42.


def test_etat_700_z_pit2_skladka_obnizona_do_zaliczki_16_42():
    w = _wylicz()
    assert w.podstawa_zdrowotnej == Decimal("604.03")
    assert w.podstawa_pit == Decimal("354")
    assert w.zdrowotna == Decimal("16.42")


def test_etat_700_bez_pit2_zaliczka_60_18_nie_obniza_skladki():
    # Bez PIT-2 nie ma 1/12: 17 % × 354 = 60,18 > 54,36, więc składka zostaje 54,36.
    w = _wylicz(pit2=False)
    assert w.zdrowotna == Decimal("54.36")


def test_etat_700_bez_obnizenia_zostaje_dziewiec_procent():
    # Wyłączona reguła (ryczałt, powołanie, dzieło) zostawia pełne 9 % z art. 81 ust. 1.
    w = _wylicz(obnizenie_art_83=False)
    assert w.zdrowotna == Decimal("54.36")


def test_dochod_ponad_prog_skali_nie_pomniejsza_zaliczki_i_nie_obniza_skladki():
    # Dochód narastająco przed miesiącem 90 000 zł przekracza próg 85 528 zł: cała podstawa 354 zł idzie 32 %
    # (art. 32 ust. 1 pkt 3), bez 1/12. 354 × 32 % = 113,28 > 54,36, więc składka zostaje 54,36.
    w = _wylicz(dochod_narastajaco_przed=Decimal("90000"))
    assert w.zdrowotna == Decimal("54.36")


def test_zasilek_platnika_nie_podnosi_limitu_z_art_83():
    # Zasiłek chorobowy 1000 zł od płatnika nie jest w podstawie składki zdrowotnej (zdrowotna 54,36) i nie jest
    # w podstawie zaliczki z art. 83 ust. 2b. Podstawa zaliczki zostaje 354 zł, więc składka 16,42 zł.
    # Przed poprawką podstawa wynosiła 1354 zł, zaliczka 186 zł i składka zostawała 54,36 zł.
    w = _wylicz(zasilek_platnika=Decimal("1000"))
    assert w.zdrowotna == Decimal("16.42")


def test_przychod_ppk_nie_podnosi_limitu_z_art_83():
    # Przychód PPK 15 zł od pracodawcy nie jest w podstawie składki zdrowotnej ani w zaliczce z art. 83 ust. 2b:
    # podstawa 354 zł, składka 16,42 zł. Przed poprawką podstawa wynosiła 369 zł, zaliczka 18,97 zł.
    w = _wylicz(ppk_przychod=Decimal("15"))
    assert w.zdrowotna == Decimal("16.42")


def test_zaliczka_art_83_w_miesiacu_przekroczenia_progu_nadal_ma_1_12():
    # Miesiąc przekroczenia (art. 32 ust. 1 pkt 2): przed miesiącem 85 000 zł, w miesiącu 1000 zł.
    # Próg 85 528: 528 zł po 17 % = 89,76; 472 zł po 32 % = 151,04; razem 240,80; minus 1/12 (43,76) = 197,04.
    wynik = obliczenia.zaliczka_art_83(
        Decimal("1000"), art_41=False, pit2=True, dochod_narastajaco_przed=Decimal("85000")
    )
    assert wynik == Decimal("197.04")


def test_zaliczka_art_83_bez_pit2_17_procent_bez_pomniejszenia():
    # Bez PIT-2: 17 % × 1000 = 170 zł, bez odejmowania 1/12.
    wynik = obliczenia.zaliczka_art_83(
        Decimal("1000"), art_41=False, pit2=False, dochod_narastajaco_przed=Decimal("0")
    )
    assert wynik == Decimal("170.00")


def test_zlecenie_art_41_17_procent_bez_progu_i_bez_1_12():
    # Art. 41 ust. 1 (zlecenie) i ust. 1b (tylko art. 32 ust. 1f): 17 % od całej podstawy, bez 1/12.
    # Podstawa 250: 17 % = 42,50 zł, w groszach (bez zaokrąglenia do złotych).
    wynik = obliczenia.zaliczka_art_83(
        Decimal("250"), art_41=True, pit2=True, dochod_narastajaco_przed=Decimal("0")
    )
    assert wynik == Decimal("42.50")


def test_zlecenie_z_kup_20_procent_nie_zmienia_skladki_9_procent():
    # Zlecenie 700 z E/R: składki 9,76 % + 1,5 % = 78,82. Podstawa zdrowotnej 621,18, 9 % = 55,91.
    # KUP 20 % z (700 − 78,82) = 124,24. Podstawa PIT 700 − 78,82 − 124,24 = 496,94 → 497.
    # Zaliczka 17 % × 497 = 84,49 > 55,91, więc składka zostaje 55,91.
    w = _wylicz(zakres=ZAKRES_ZLECENIE, kup="procent20", pit2=False, obnizenie_art_83=True, art_41=True)
    assert w.podstawa_zdrowotnej == Decimal("621.18")
    assert w.zdrowotna == Decimal("55.91")


def test_ryczalt_nie_podlega_obnizeniu_z_art_83():
    # Art. 83 ust. 3 pkt 6: zlecenie z ryczałtem 12 % liczy składkę z art. 79 i 81, bez zaliczki.
    with pytest.raises(ValueError, match="art. 83"):
        _wylicz(ryczalt=True, zakres=ZAKRES_ZLECENIE, kup="brak", pit2=False)


def test_ust_2a_pelne_zwolnienie_obniza_do_zaliczki_bez_zwolnienia():
    # Zwolnienie z art. 21 ust. 1 pkt 148 całego etatu 700 zł. Składka od części wolnej: 9 % × (700 − 95,97)
    # = 54,36 > 16,42, więc składka obliczona za miesiąc obniża się do 16,42 zł (art. 83 ust. 2a).
    # Ust. 1 z zaliczką od części opodatkowanej (zero) tu nie działa, bo dałby składkę zero.
    w = _wylicz(zwolniony=Decimal("700"))
    assert w.zdrowotna == Decimal("16.42")


def test_ust_2a_czesciowe_zwolnienie_powyzej_limitu_obniza_skladke():
    # Zwolnienie 300 zł z 700 zł. Składki społeczne przypadające na część wolną: 95,97 × 300/700 = 41,13.
    # Składka od części wolnej: (300 − 41,13) × 9 % = 23,30 > 16,42, więc składka obniża się do 16,42 zł.
    w = _wylicz(zwolniony=Decimal("300"))
    assert w.zdrowotna == Decimal("16.42")


def test_ust_2a_czesciowe_zwolnienie_ponizej_limitu_obniza_do_sumy_z_czesci_opodatkowanej():
    # Zwolnienie 50 zł z 700 zł. Składka od części wolnej: (50 − 6,85) × 9 % = 3,88 (nie więcej niż 16,42).
    # Składka od części opodatkowanej: 9 % × (650 − 89,12) = 50,48. Zaliczka od części opodatkowanej:
    # 650 − 89,12 − 250,00 (KUP miesięczne w pełnej kwocie, art. 22 ust. 2 PIT) = 310,88 → 311;
    # 17 % × 311 = 52,87 − 43,76 = 9,11. Limit: 3,88 + min(50,48; 9,11) = 12,99.
    w = _wylicz(zwolniony=Decimal("50"))
    assert w.zdrowotna == Decimal("12.99")


def test_ust_2a_zwolnienie_211_daje_zaliczke_z_czesci_wolnej_i_zero_z_opodatkowanej():
    # 211 zł: (211 − 28,93) × 9 % = 16,39 (< 16,42). Część opodatkowana 489 − 67,04 − 174,64 = 247,32 → 247,
    # 17 % × 247 = 41,99 − 43,76 < 0, czyli zero. Limit: 16,39 + 0 = 16,39.
    w = _wylicz(zwolniony=Decimal("211"))
    assert w.zdrowotna == Decimal("16.39")


def test_ust_2a_zwolnienie_212_daje_zaliczke_bez_zwolnienia():
    # 212 zł: (212 − 29,07) × 9 % = 16,46 > 16,42, więc część wolna daje 16,42. Część opodatkowana: zero jak wyżej.
    w = _wylicz(zwolniony=Decimal("212"))
    assert w.zdrowotna == Decimal("16.42")


def test_art_83_ma_wlasny_pit2_gdy_wniosek_31c_wylacza_pomniejszenie_w_pit():
    # Wniosek z art. 31c wyłącza 1/12 w zaliczce PIT tej pozycji, ale zaliczka z art. 83 ust. 2b ma PIT-2 z
    # oświadczenia: 17 % × 354 = 60,18 − 43,76 = 16,42, więc składka 16,42. Bez 1/12 byłoby 60,18 i składka 54,36.
    assert _wylicz(pit2=False, pit2_art_83=True).zdrowotna == Decimal("16.42")
    assert _wylicz(pit2=False).zdrowotna == Decimal("54.36")


def test_regula_2021_kwota_zmniejszajaca_i_brak_jej_w_2026():
    assert rejestr_regul.wartosc(rejestr_regul.PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA, date(2021, 12, 31)) == Decimal(
        "525.12"
    )
    assert rejestr_regul.wartosc(rejestr_regul.PIT2021_PROG, date(2021, 12, 31)) == Decimal("85528")
    assert not rejestr_regul.obowiazuje_klucz(rejestr_regul.PIT2021_PROG, date(2026, 1, 1))


# --- Podłączenie w usłudze (listy płac 2027): rodzaj umowy, zwolnienie. ---

MIESIAC_LISTY = "2027-11"
DATA_WYPLATY = "2027-12-10"


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": {"platnik_pobiera_wynagrodzenie": False},
        },
    )
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": {"platnik_pobiera_wynagrodzenie": False},
        },
    )
    conn = db.polacz(tmp_path / "spolka.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def rejestr_2027(monkeypatch):
    """Dokłada do rejestru stawki FP, FS i FGŚP od 1.01.2027 (wartości z 2026, tylko na potrzeby testu)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _umowa(cfg, conn, *, pesel: str, rodzaj: str, kod_tytulu: str, kup: str, wymiar_etatu, pit2: bool,
           zarzad_inny_platnik=None, naleznosc_nieokreslona: bool = False) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=kod_tytulu,
        kup=kup,
        pit2=pit2,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=wymiar_etatu,
        zarzad_inny_platnik=zarzad_inny_platnik,
        naleznosc_nieokreslona=naleznosc_nieokreslona,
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


def _zdrowotna_pozycji(cfg, conn, *, umowa_id: int, brutto: str) -> Decimal:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=MIESIAC_LISTY,
        data_wyplaty_tekst=DATA_WYPLATY,
        numer_tekst="11/2027",
    )
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
    ).id
    (zdrowotna,) = conn.execute("SELECT zdrowotna FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()
    return Decimal(zdrowotna)


def test_usluga_umowa_o_prace_etat_700_pit2_obniza_do_16_42(jdg, rejestr_2027):
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_MEZCZYZNA, rodzaj="umowa_o_prace", kod_tytulu="011000", kup="podstawowe",
        wymiar_etatu="1/1", pit2=True,
    )
    assert _zdrowotna_pozycji(cfg, conn, umowa_id=umowa_id, brutto="700") == Decimal("16.42")


def test_usluga_umowa_o_prace_zwolniona_do_26_lat_obniza_do_16_42(jdg, rejestr_2027):
    # Zwolnienie z pkt 148 całego etatu: przed ust. 2a składka zostawała 54,36 zł przy zwolnieniu.
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_MLODY, rodzaj="umowa_o_prace", kod_tytulu="011000", kup="podstawowe",
        wymiar_etatu="1/1", pit2=True,
    )
    assert _zdrowotna_pozycji(cfg, conn, umowa_id=umowa_id, brutto="700") == Decimal("16.42")


def test_usluga_powolanie_bez_umowy_o_prace_zostaje_przy_9_procent(spolka, rejestr_2027):
    # Art. 83 ust. 1 obejmuje płatnika z art. 85 ust. 1–13; powołanie bez umowy o pracę do niego nie należy.
    # Brak obniżenia: 9 % × 500 = 45,00 zł. Powołanie dotyczy spółki, więc test idzie na fixturze spółki.
    cfg, conn = spolka
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_ZARZAD, rodzaj="powolanie", kod_tytulu="225000", kup="podstawowe",
        wymiar_etatu=None, pit2=True, zarzad_inny_platnik=False, naleznosc_nieokreslona=True,
    )
    assert _zdrowotna_pozycji(cfg, conn, umowa_id=umowa_id, brutto="500") == Decimal("45.00")


def _lista(cfg, conn, *, numer: str, data_wyplaty: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=MIESIAC_LISTY,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _zdrowotna_w_liscie(cfg, conn, *, lista_id: int, umowa_id: int, brutto: str) -> Decimal:
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
    ).id
    (zdrowotna,) = conn.execute("SELECT zdrowotna FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()
    return Decimal(zdrowotna)


def test_druga_wyplata_w_miesiacu_liczy_limit_narastajaco_z_zatwierdzonej_listy(jdg, rejestr_2027):
    # Osoba do 26 lat, PIT-2, etat: 6000 zł na zatwierdzonej liście i premia 1000 zł na drugiej, obie zwolnione
    # z pkt 148. Pierwsza pozycja: 9 % × (6000 − 822,60) = 465,97. Miesiąc: 7000 − 959,70 = 6040,30, 9 % = 543,63;
    # zaliczka z art. 83 za miesiąc (KUP 250 i 1/12 raz): 17 % × 5790 − 43,76 = 940,54, nie wiąże.
    # Premia: 543,63 − 465,97 = 77,66 = 9 % × 862,90, bez drugiego KUP i drugiego 1/12 (przed poprawką 60,45).
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_MLODY, rodzaj="umowa_o_prace", kod_tytulu="011000", kup="podstawowe",
        wymiar_etatu="1/1", pit2=True,
    )
    lista_1 = _lista(cfg, conn, numer="11/2027", data_wyplaty="2027-12-10")
    assert _zdrowotna_w_liscie(cfg, conn, lista_id=lista_1, umowa_id=umowa_id, brutto="6000") == Decimal("465.97")
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_1, dzisiaj=date(2027, 12, 15)
    )

    lista_2 = _lista(cfg, conn, numer="12/2027", data_wyplaty="2027-12-20")
    assert _zdrowotna_w_liscie(cfg, conn, lista_id=lista_2, umowa_id=umowa_id, brutto="1000") == Decimal("77.66")


def test_druga_wyplata_z_limitem_miesiaca_bierze_reszte_miesiaca_nie_wlasne_9_procent(jdg, rejestr_2027):
    # Osoba po 26 roku życia, PIT-2, etat: 500 zł na zatwierdzonej liście (zaliczka z art. 83 zero, więc zdrowotna 0),
    # potem 5000 zł. Miesiąc 5500: składki społeczne 13,71 % = 754,05 zł, KUP 250 zł raz. Pełna składka miesiąca
    # 9 % × (5500 − 754,05) = 427,14 zł; limit z art. 83 (H = 720,56 zł, a Zo = H) też 427,14 zł. Druga pozycja dostaje
    # resztę miesiąca: 427,14 − 0 = 427,14 zł. Własne 9 % tej pozycji (9 % × (5000 − 685,50) = 388,31 zł) to błąd.
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_MEZCZYZNA, rodzaj="umowa_o_prace", kod_tytulu="011000", kup="podstawowe",
        wymiar_etatu="1/1", pit2=True,
    )
    lista_1 = _lista(cfg, conn, numer="21/2027", data_wyplaty="2027-12-10")
    assert _zdrowotna_w_liscie(cfg, conn, lista_id=lista_1, umowa_id=umowa_id, brutto="500") == Decimal("0")
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_1, dzisiaj=date(2027, 12, 15)
    )

    lista_2 = _lista(cfg, conn, numer="22/2027", data_wyplaty="2027-12-20")
    assert _zdrowotna_w_liscie(cfg, conn, lista_id=lista_2, umowa_id=umowa_id, brutto="5000") == Decimal("427.14")


def test_lista_robocza_nie_wchodzi_do_sumy_miesiaca_art_83(jdg, rejestr_2027):
    # Ta sama premia 1000 zł, ale pierwsza lista za miesiąc jest robocza, więc nie ma zatwierdzonej sumy. Pozycja
    # liczy się sama: 17 % × (1000 − 137,10 − 250) − 43,76 = 17 % × 613 − 43,76 = 60,45 < 77,66.
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_id = _umowa(
        cfg, conn, pesel=PESEL_MLODY, rodzaj="umowa_o_prace", kod_tytulu="011000", kup="podstawowe",
        wymiar_etatu="1/1", pit2=True,
    )
    lista_1 = _lista(cfg, conn, numer="11/2027", data_wyplaty="2027-12-10")
    _zdrowotna_w_liscie(cfg, conn, lista_id=lista_1, umowa_id=umowa_id, brutto="6000")
    lista_2 = _lista(cfg, conn, numer="12/2027", data_wyplaty="2027-12-20")
    assert _zdrowotna_w_liscie(cfg, conn, lista_id=lista_2, umowa_id=umowa_id, brutto="1000") == Decimal("60.45")
