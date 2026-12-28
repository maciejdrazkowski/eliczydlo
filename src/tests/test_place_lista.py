"""Lista płac: obliczenie i zapis (migracja 0074, usługa `uslugi.place`).

Liczby oczekiwane policzone ręcznie z przepisu (patrz komentarze testów);
dokładne wyliczenia jednostkowe trzyma `test_place_obliczenia.py`. Tu liczą
się SKUTKI usługi: wiersze w bazie, dziennik, odmowy i wydruk.

Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import calendar
import dataclasses
import sqlite3
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import lista as place_lista
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import NIP_TESTOWY, czas_pracy_tak, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna
PESEL_ZARZAD = "78030500007"  # 1978-03-05, kobieta
PESEL_STUDENTKA = "05261500209"  # 2005-06-15 (student do 26 lat)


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


# `kontekst` przychodzi z conftest (NIP_TESTOWY zgodny z oznacz_podmiot).


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
           od="2026-01-01", do=None, **kw):
    domyslne = {
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
        "powolanie": {"kod_tytulu": "225000", "kup": "podstawowe", "wymiar_etatu": None},
        "umowa_o_dzielo": {"kod_tytulu": None, "kup": "procent20", "wymiar_etatu": None},
    }[rodzaj]
    argumenty = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": pesel,
        "rodzaj": rodzaj,
        "obowiazuje_od_tekst": od,
        "obowiazuje_do_tekst": do,
        "wynagradzany": True,
        "kod_tytulu": domyslne["kod_tytulu"],
        "kup": domyslne["kup"],
        "zarzad_inny_platnik": None if rodzaj != "powolanie" else False,
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "wymiar_etatu": domyslne["wymiar_etatu"],
        # Dzieło wymaga odpowiedzi, czy jest na rzecz własnego pracodawcy; pozostałe rodzaje jej nie mają.
        "dzielo_na_rzecz_pracodawcy": False if rodzaj == "umowa_o_dzielo" else None,
    }
    argumenty.update(kw)
    return uslugi_place.zapisz_umowe_placowa(cfg, conn, kontekst=kontekst, **argumenty)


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


def _lista(cfg, conn, kontekst, *, miesiac="2026-11", data_wyplaty="2026-12-10",
           numer="11/2026") -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _kwoty(conn, pozycja_id: int) -> dict[str, str]:
    wiersz = conn.execute(
        "SELECT brutto, podstawa_spoeczna, emerytalne_ubezpieczonego, "
        "rentowe_ubezpieczonego, chorobowe_ubezpieczonego, podstawa_zdrowotnej, "
        "zdrowotna, kup, podstawa_pit, zaliczka, netto, emerytalne_platnika, "
        "rentowe_platnika, wypadkowe_platnika, fp_fs, fgsp, koszt_pracodawcy, kod_tytulu "
        "FROM pozycja_listy_plac WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    kolumny = (
        "brutto",
        "podstawa_spoeczna",
        "emerytalne_ubezpieczonego",
        "rentowe_ubezpieczonego",
        "chorobowe_ubezpieczonego",
        "podstawa_zdrowotnej",
        "zdrowotna",
        "kup",
        "podstawa_pit",
        "zaliczka",
        "netto",
        "emerytalne_platnika",
        "rentowe_platnika",
        "wypadkowe_platnika",
        "fp_fs",
        "fgsp",
        "koszt_pracodawcy",
        "kod_tytulu",
    )
    return dict(zip(kolumny, wiersz))


# --- migracja ----------------------------------------------------------------

def test_migracja_0074_tworzy_tabele_z_entity_id(conn):
    for tabela in ("lista_plac", "pozycja_listy_plac"):
        kolumny = [k[1] for k in conn.execute(f"PRAGMA table_info({tabela})")]
        assert "entity_id" in kolumny, tabela


def test_lista_nie_wiaze_kpir_i_dekretu_naraz(conn):
    """Lista trafia do jednego toru ksiąg (0074), także gdy wiązanie KPiR jest
    wpisem pracowniczym albo wpisem zleceń i zarządu (0083). CHECK, a nie kod
    usługi, zabrania tego, więc błąd musi być z CHECK, nie z kluczem obcym."""
    for kolumna in ("kpir_wpis_pracownikow_id", "kpir_wpis_zlecenia_id"):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
            conn.execute(
                "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, status, "
                f"nieobecnosci, {kolumna}, dekret_id) VALUES "
                "('2026-11', '2026-12-10', 'roboczy', 'brak', 1, 1)"
            )


def test_zakonczenie_odmawia_gdy_zatwierdzona_lista_ma_pozycje_w_wycietym_miesiacu(tmp_path, conn, kontekst):
    # Lista za listopad 2026 (wypłata 10.12.2026) zatwierdzona z pozycją tej umowy. Koniec 31.10 wycina listopad
    # i grudzień: DRA za te miesiące przestałaby wymagać tej osoby, więc składki z listy przepadłyby. Odmowa bez
    # zmiany końca. Koniec 31.12 zostawia oba miesiące, więc przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))

    with pytest.raises(NieprawidloweDaneError, match="jest zatwierdzona") as blad:
        uslugi_place.zakoncz_umowe_placowa(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-10-31",
        )
    assert blad.value.kod == "place.dra"
    assert conn.execute("SELECT obowiazuje_do FROM umowa_placowa").fetchone() == (None,)

    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-12-31",
    )
    assert conn.execute("SELECT obowiazuje_do FROM umowa_placowa").fetchone() == ("2026-12-31",)


def test_koniec_30_11_przy_wyplacie_10_12_przechodzi_i_dra_za_grudzien_wymagana(tmp_path, conn, kontekst):
    # Lista za listopad 2026 (wypłata 10.12.2026) zatwierdzona z pozycją tej umowy o pracę (kod 011000). Koniec 30.11
    # zostawia listopad, czyli miesiąc należności ze składkami, więc odmowy nie ma. Miesiąc wypłaty, grudzień, nie jest
    # już objęty umową, ale jego DRA nadal wymaga tej osoby: lista wypłacona w grudniu niesie składki. Styczeń nie.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))

    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-11-30",
    )

    assert conn.execute("SELECT obowiazuje_do FROM umowa_placowa").fetchone() == ("2026-11-30",)
    assert uslugi_zus.wymog_dra_rca(conn, "2026-12").wymagana is True
    assert uslugi_zus.wymog_dra_rca(conn, "2027-01").wymagana is False


def test_korekta_od_odmawia_gdy_zatwierdzona_lista_ma_pozycje_przed_nowym_poczatkiem(tmp_path, conn, kontekst):
    # Lista za listopad 2026 zatwierdzona z pozycją tej umowy. Początek 1.12.2026 wycina listopad: odmowa,
    # a umowa zostaje z początkiem 1.01.2026.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))

    with pytest.raises(NieprawidloweDaneError, match="jest zatwierdzona"):
        uslugi_place.skoryguj_umowe_placowa(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-12-01", obowiazuje_do_tekst=None, wynagradzany=True,
            kod_tytulu="011000", kup="podstawowe", pit2=False, ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False, wymiar_etatu="1/1",
        )
    assert conn.execute("SELECT obowiazuje_od FROM umowa_placowa").fetchone() == ("2026-01-01",)


# --- pełny przypływ pracownika (liczby z przepisu) ---------------------------

def test_pracownik_6000_od_utworzenia_do_zatwierdzenia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    ).id
    # E2a.1: E 585,60; R 90,00; C 147,00; zdrowotna 465,97; KUP 250;
    # podstawa PIT 4927 (6000 − 822,60 − 250 = 4927,40); zaliczka 291
    # (12% × 4927 = 591,24 − 300 PIT-2); netto 4420,43; płatnik: E 585,60,
    # R 390,00, W 100,20, FP+FS 147,00, FGŚP 6,00; koszt 7228,80.
    kwoty = _kwoty(conn, pozycja_id)
    assert kwoty == {
        "brutto": "6000.00",
        "podstawa_spoeczna": "6000.00",
        "emerytalne_ubezpieczonego": "585.60",
        "rentowe_ubezpieczonego": "90.00",
        "chorobowe_ubezpieczonego": "147.00",
        "podstawa_zdrowotnej": "5177.40",
        "zdrowotna": "465.97",
        "kup": "250.00",
        "podstawa_pit": "4927",
        "zaliczka": "291",
        "netto": "4420.43",
        "emerytalne_platnika": "585.60",
        "rentowe_platnika": "390.00",
        "wypadkowe_platnika": "100.20",
        "fp_fs": "147.00",
        "fgsp": "6.00",
        "koszt_pracodawcy": "7228.80",
        "kod_tytulu": None,  # kod przybija dopiero zatwierdzenie
    }

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    status, kod = conn.execute(
        "SELECT l.status, p.kod_tytulu FROM lista_plac l JOIN pozycja_listy_plac p "
        "ON p.lista_plac_id = l.id WHERE l.id = ?",
        (lista_id,),
    ).fetchone()
    assert status == "zatwierdzona"
    assert kod == "011000"  # kod tytułu w chwili zatwierdzenia
    # Wpis dziennika: jeden na operację.
    for operacja in ("lista_plac_utworzona", "pozycja_listy_plac_dodana", "lista_plac_zatwierdzona"):
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
        ).fetchone()[0] == 1

    # Druga zatwierdzka i edycja zatwierdzonej listy to odmowa.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.lista"
    with pytest.raises(NieprawidloweDaneError):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="1000",
        )
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 1


def test_zlecenie_3000_fp_zero_i_koszt_3540_90(tmp_path, conn, kontekst):
    # E2a.2: zlecenie 3000,00 bez chorobowego, KUP 20%, bez PIT-2.
    # FP+FS 0,00 (podstawa 3000 < 4806 — art. 259 ust. 2, Dz.U. 2026
    # poz. 1575), FGŚP 3,00 (0,10% × 3000; zleceniobiorca
    # z obowiązkowym E/R jest „pracownikiem" ustawy o ochronie roszczeń
    # pracowniczych, art. 10, t.j. Dz.U. 2026 poz. 186), koszt pracodawcy
    # 3000 + 292,80 + 195,00 + 50,10 + 3,00 = 3540,90.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="3000,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000.00", godziny_tekst="90",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert kwoty["fp_fs"] == "0.00"
    assert kwoty["fgsp"] == "3.00"
    assert kwoty["koszt_pracodawcy"] == "3540.90"
    assert kwoty["zaliczka"] == "256"
    assert kwoty["netto"] == "2166.60"


def test_zarzad_2000_zaliczka_zero_koszt_same_brutto(tmp_path, conn, kontekst):
    # E2a.3: powołanie (kod 22 50) 2000,00, KUP podstawowe (250 zł — art. 22
    # ust. 9 pkt 5 ustawy o PIT, t.j. Dz.U. 2026 poz. 592: „z tytułów
    # określonych w art. 13 pkt 7 i 9 w wysokości określonej w ust. 2 pkt 1”),
    # PIT-2. Podstawa PIT
    # 1750 → podatek 210 − 300 (1/12 × 3600) → zaliczka 0 (nie ujemna).
    # Zdrowotna 9% × 2000 = 180,00; netto 1820,00; podstawa społeczna 0,00,
    # więc FP/FS/FGŚP 0,00 (art. 259 ust. 1, Dz.U. 2026 poz. 1575;
    # art. 29 ust. 1 ustawy o ochronie roszczeń pracowniczych, Dz.U. 2026
    # poz. 186).
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie",
        kod_tytulu="225000", kup="podstawowe", pit2=True, naleznosc_nieokreslona=True,
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="2000",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert kwoty["podstawa_spoeczna"] == "0.00"
    assert kwoty["zdrowotna"] == "180.00"
    assert kwoty["podstawa_pit"] == "1750"
    assert kwoty["zaliczka"] == "0"  # zaliczka zawsze w pełnych złotych, także zero (art. 63 § 1 OP)
    assert kwoty["netto"] == "1820.00"
    assert (kwoty["fp_fs"], kwoty["fgsp"]) == ("0.00", "0.00")
    assert kwoty["koszt_pracodawcy"] == "2000.00"


@pytest.mark.parametrize("pit2, zaliczka, netto", [(False, "570", "3980"), (True, "270", "4280")])
def test_zarzad_5000_kup_250_zaliczka_12_procent(tmp_path, conn, kontekst, pit2, zaliczka, netto):
    # Członek zarządu, powołanie z wynagrodzeniem 5000,00 (kod 22 50). Art. 13 pkt 7 ustawy o PIT,
    # KUP 250 zł: art. 22 ust. 9 pkt 5 („z tytułów określonych w art. 13 pkt 7 i 9 w wysokości
    # określonej w ust. 2 pkt 1”), t.j. Dz.U. 2026 poz. 592. Art. 41 ust. 1: zaliczka w najniższej
    # stawce ze skali (art. 27 ust. 1, 12%) od przychodu pomniejszonego o KUP i o składki społeczne.
    # Ręcznie: podstawa PIT 5000 − 250 = 4750; 12% = 570,00. Z PIT-2 (art. 31b ust. 1) − 300 = 270.
    # Zdrowotna 9% z 5000 = 450,00 nie wchodzi do podstawy PIT (art. 41 ust. 1 odlicza tylko składki
    # z art. 26 ust. 1 pkt 2 lit. b). Netto 5000 − 450 − zaliczka. Koszt płatnika = brutto, bo składek E/R i FP nie ma.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", pit2=pit2, naleznosc_nieokreslona=True,
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="5000,00",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert Decimal(kwoty["kup"]) == Decimal("250")
    assert Decimal(kwoty["podstawa_pit"]) == Decimal("4750")
    assert Decimal(kwoty["zaliczka"]) == Decimal(zaliczka)
    assert Decimal(kwoty["zdrowotna"]) == Decimal("450")
    assert Decimal(kwoty["netto"]) == Decimal(netto)
    assert Decimal(kwoty["koszt_pracodawcy"]) == Decimal("5000")


def test_zarzad_u_innego_platnika_odmawia_pozycji_bez_zapisu(tmp_path, conn, kontekst):
    # Art. 22 ust. 9 pkt 5 w zw. z art. 13 pkt 7 ustawy o PIT i ust. 2 pkt 2 (Dz.U. 2026 poz. 592):
    # gdy członek zarządu uzyskuje takie przychody od więcej niż jednego podmiotu, koszty „nie mogą
    # przekroczyć łącznie 4500 zł za rok podatkowy”. Program nie zna przychodu u innego płatnika,
    # więc nie liczy 250 zł miesięcznie i nie zgaduje limitu: pozycja nie powstaje.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=True,
        naleznosc_nieokreslona=True,
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="4500 zł za rok podatkowy"):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="5000,00",
        )
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_zatwierdzenie_odmawia_gdy_zarzad_zmieniony_na_tak_po_pozycji(tmp_path, conn, kontekst):
    # Korekta umowy na „tak” po dopisaniu pozycji: korekta przechodzi, ale zatwierdzenie listy
    # odmawia, bo pozycja liczona przy „nie” nie może wejść do PIT-4R ani do DRA.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=False,
        naleznosc_nieokreslona=True,
    )
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="5000,00",
    )
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="powolanie",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="225000", kup="podstawowe", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, zarzad_inny_platnik=True,
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    with pytest.raises(NieprawidloweDaneError, match="4500 zł za rok podatkowy"):
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_zarzad_bez_wpisanego_pola_odmawia_liste(tmp_path, conn, kontekst):
    # Wiersz powołania bez odpowiedzi (po migracji 0086 wiersze sprzed niej) ma NULL: lista
    # odmawia i nie zakłada „nie”.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=False,
        naleznosc_nieokreslona=True,
    )
    conn.execute("UPDATE umowa_placowa SET zarzad_inny_platnik = NULL WHERE id = ?", (umowa_id,))
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="nie ma wpisane, czy"):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="5000,00",
        )


def test_zarzad_pole_wymagane_dla_powolania_i_zakazane_dla_pracy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="Podaj, czy członek zarządu"):
        _umowa(cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=None)
    with pytest.raises(NieprawidloweDaneError, match="dotyczy wyłącznie powołania"):
        _umowa(cfg, conn, kontekst, rodzaj="umowa_o_prace", zarzad_inny_platnik=False)
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()[0] == 0


def test_kup_dla_powolania_listuje_usluga():
    # Art. 22 ust. 9 pkt 5 ustawy o PIT: zarząd z wynagrodzeniem ma 250 zł (ust. 2 pkt 1), bez
    # wynagrodzenia tylko „brak”. Lista KUP idzie z usługi, nie z okna.
    assert uslugi_place.opcje_kup("powolanie", wynagradzany=True) == ("podstawowe",)
    assert uslugi_place.opcje_kup("powolanie", wynagradzany=False) == ("brak",)


def test_zarzad_u_innego_platnika_nie_blokuje_powolania_z_ryczaltem_200(tmp_path, conn, kontekst):
    # K2: powołanie z należnością 200 zł i brutto 200 zł idzie ryczałtem 12 % (art. 30 ust. 1 pkt 5a PIT). Ryczałt nie ma
    # KUP, więc limit 4500 zł z art. 22 ust. 2 pkt 2 go nie dotyczy, nawet gdy członek zarządu jest u innego płatnika.
    # Ręcznie: 200 × 12 % = 24 zł. Zatwierdzenie przechodzi, bo pozycja i umowa się zgadzają.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=True,
        naleznosc_umowy_tekst="200,00",
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="200",
    ).id
    assert Decimal(_kwoty(conn, pozycja_id)["zaliczka"]) == Decimal("24")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_zarzad_u_innego_platnika_nadal_odmawia_powolania_powyzej_progu(tmp_path, conn, kontekst):
    # Powołanie 1200 zł nie idzie ryczałtem (próg 200 zł), więc skala i limit 4500 zł obowiązują: odmowa bez zapisu.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=True,
        naleznosc_umowy_tekst="1200,00",
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="4500 zł za rok podatkowy"):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="1200",
        )
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_wynagrodzenie_ponad_naleznosc_z_umowy_odmawia_z_droga_wyjscia(tmp_path, conn, kontekst):
    # K5: gotówka 250 zł przy należności z umowy 200 zł (w progu, więc ryczałt) to odmowa. Komunikat podaje obie drogi:
    # poprawkę umowy i usunięcie błędnej pozycji (`place lista pozycja-usun`). Pozycji w bazie nie ma.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=False,
        naleznosc_umowy_tekst="200,00",
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="place lista pozycja-usun") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="250",
        )
    assert "przekracza kwotę należności z umowy" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_student_zlecenie_bez_er_fgsp_zero(tmp_path, conn, kontekst):
    # Zlecenie studentki do 26 lat (art. 6 ust. 4 u.s.u.s., t.j. Dz.U. 2026 poz. 1474) nie podlega ubezpieczeniom,
    # więc nie ma kodu tytułu, zdrowotnej (zakres pusty) ani podstawy E/R: FGŚP = 0,00 mimo dodatniego brutto. Podstawa FGŚP są wypłaty
    # będące podstawą E/R — art. 29 ust. 1 ustawy o ochronie roszczeń
    # pracowniczych (t.j. Dz.U. 2026 poz. 186), a
    # „pracownikiem" tej ustawy jest osoba z zlecenia tylko jeżeli podlega
    # obowiązkowi E/R (art. 10).
    # Umowa studentki musi mieć datę końca przed 26. urodzinami
    # (PESEL 052615... → ur. 2005-06-15, granica 2031-06-15).
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_STUDENTKA, rodzaj="umowa_zlecenia",
        od="2026-10-01", do="2031-06-14", kup="procent20", kod_tytulu=None,
        oswiadczenie="student_do_26", oswiadczenie_data_tekst="2026-10-01", naleznosc_umowy_tekst="1500,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="1500", godziny_tekst="40",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert kwoty["podstawa_spoeczna"] == "0.00"
    assert (kwoty["fp_fs"], kwoty["fgsp"]) == ("0.00", "0.00")
    assert kwoty["zdrowotna"] == "0.00"
    assert kwoty["kod_tytulu"] is None


def test_druga_lista_tego_samego_miesiaca_nie_powtarza_kup(tmp_path, conn, kontekst):
    # Ta sama umowa o pracę w dwóch listach jednego miesiąca wypłaty (pensja, potem premia). Ręcznie:
    # pensja 6000: składki 585,60 + 90,00 + 147,00 = 822,60; KUP 250; podstawa PIT 6000 − 822,60 − 250 = 4927,40 → 4927.
    # premia 2000 w drugiej liście: KUP 0 (miesięczny KUP wziął już pensja), składki 195,20 + 30,00 + 49,00 = 274,20,
    # podstawa PIT 2000 − 274,20 = 1725,80 → 1726, zaliczka 12 % = 207,12 → 207.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    # Pensja zatwierdzona przed premią: sumy miesiąca liczą listy zatwierdzone i listę, która się właśnie liczy.
    lista_pensji = _lista(cfg, conn, kontekst, numer="11a/2026")
    pensja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_pensji,
        umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_pensji)
    premia = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="2000",
    ).id
    kwoty_pensji = _kwoty(conn, pensja)
    kwoty_premii = _kwoty(conn, premia)
    assert Decimal(kwoty_pensji["kup"]) == Decimal("250")
    assert Decimal(kwoty_premii["kup"]) == Decimal("0")
    assert Decimal(kwoty_premii["zaliczka"]) == Decimal("207")
    kup_staly = dict(conn.execute(
        "SELECT id, kup_staly FROM pozycja_listy_plac WHERE id IN (?, ?)", (pensja, premia)
    ).fetchall())
    assert Decimal(kup_staly[pensja]) == Decimal("250")
    assert Decimal(kup_staly[premia]) == Decimal("0")


def test_pomniejszenie_art_31b_raz_w_miesiacu_przy_dwoch_listach(tmp_path, conn, kontekst):
    # PIT-2 jednego płatnika: pomniejszenie 3600 / 12 = 300 zł miesięcznie (art. 31b ust. 1 ustawy o PIT). Pensja 6000
    # ma zaliczkę 591 zł (12 % z 4927) i zużywa 300 zł: zaliczka 291. Premia 2000 w drugiej liście nie dostaje
    # już pomniejszenia (300 − 300 = 0): zaliczka 207. Razem za miesiąc 498 zł = 591 + 207 − 300, nie 498 + 300.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    # Pensja zatwierdzona przed premią: sumy miesiąca liczą listy zatwierdzone i listę, która się właśnie liczy.
    lista_pensji = _lista(cfg, conn, kontekst, numer="11a/2026")
    pensja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_pensji,
        umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_pensji)
    premia = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="2000",
    ).id
    pom = dict(conn.execute(
        "SELECT id, pomniejszenie_pit2 FROM pozycja_listy_plac WHERE id IN (?, ?)", (pensja, premia)
    ).fetchall())
    assert Decimal(pom[pensja]) == Decimal("300")
    assert Decimal(pom[premia]) == Decimal("0")
    assert Decimal(_kwoty(conn, pensja)["zaliczka"]) == Decimal("291")
    assert Decimal(_kwoty(conn, premia)["zaliczka"]) == Decimal("207")


def test_fp_od_sumy_miesiaca_dolicza_tylko_przyrost(tmp_path, conn, kontekst):
    # Minimalne wynagrodzenie 2026: 4806 zł; FP 1,00 % + FS 1,45 % = 2,45 %. Pensja 4806: 4806 × 2,45 % = 117,747 → 117,75.
    # Premia 1000 osobno jest poniżej progu i nie dawałaby FP wcale. W tym miesiącu suma 5806 × 2,45 % = 142,247 → 142,25,
    # minus 117,75 już naliczone: 24,50 zł (1000 × 2,45 %).
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    # Pensja zatwierdzona przed premią, jak w teście KUP: sumy miesiąca liczą listy zatwierdzone.
    lista_pensji = _lista(cfg, conn, kontekst, numer="11a/2026")
    pensja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_pensji,
        umowa_id=umowa_id, brutto_tekst="4806",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_pensji)
    premia = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="1000",
    ).id
    assert _kwoty(conn, pensja)["fp_fs"] == "117.75"
    assert _kwoty(conn, premia)["fp_fs"] == "24.50"


def test_inny_miesiac_wyplaty_nie_dostaje_sum_poprzedniego(tmp_path, conn, kontekst):
    # Ta sama umowa, ale druga lista ma wypłatę w styczniu następnego roku: to inny miesiąc wypłaty, więc KUP
    # idzie w całości (250 zł), jak w pierwszej liście. Sumy liczą się tylko w obrębie miesiąca wypłaty.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11a/2026"),
        umowa_id=umowa_id, brutto_tekst="6000",
    )
    pozniej = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst,
        lista_id=_lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2027-01-10", numer="11c/2026"),
        umowa_id=umowa_id, brutto_tekst="2000",
    ).id
    assert Decimal(_kwoty(conn, pozniej)["kup"]) == Decimal("250")


def test_pozycja_sprzed_0268_z_pit2_blokuje_kolejna_liste_tego_miesiaca(tmp_path, conn, kontekst):
    # Zatwierdzona pozycja z PIT-2 sprzed migracji 0268 bez zapisanego pomniejszenia: nie wiadomo, ile z 300 zł
    # zużyto, więc nowa pozycja z PIT-2 za ten miesiąc jest odmową (program nie zgaduje).
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_pensji = _lista(cfg, conn, kontekst, numer="11a/2026")
    pensja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_pensji, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_pensji)
    conn.execute(
        "UPDATE pozycja_listy_plac SET kup_staly = NULL, pomniejszenie_pit2 = NULL WHERE id = ?", (pensja,)
    )
    lista_premia = _lista(cfg, conn, kontekst, numer="11b/2026")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_premia, umowa_id=umowa_id, brutto_tekst="2000",
        )
    assert blad.value.kod == "place.miesiac"
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_premia,)
    ).fetchone()[0] == 0


def test_pozycja_sprzed_0268_bez_pit2_nie_blokuje_a_kup_wyprowadza_z_kolumn(tmp_path, conn, kontekst):
    # Bez PIT-2 pomniejszenia nie ma, więc brak zapisanego pomniejszenia nie blokuje. Stały KUP starej pozycji
    # wynika z kolumn: `kup` 250,00 minus `kup_autorski` 0,00 = 250. Ręcznie: premia 2000 dostaje KUP 0 (miesięczny
    # wziął już pensja), składki 195,20 + 30,00 + 49,00 = 274,20, podstawa PIT 2000 − 274,20 = 1725,80 → 1726,
    # zaliczka 12 % = 207,12 → 207.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_pensji = _lista(cfg, conn, kontekst, numer="11a/2026")
    pensja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_pensji, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_pensji)
    conn.execute(
        "UPDATE pozycja_listy_plac SET kup_staly = NULL, pomniejszenie_pit2 = NULL WHERE id = ?", (pensja,)
    )
    premia = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="2000",
    ).id
    assert Decimal(_kwoty(conn, premia)["kup"]) == Decimal("0")
    assert Decimal(_kwoty(conn, premia)["zaliczka"]) == Decimal("207")


@pytest.mark.parametrize("kolejnosc", ["etat_pierwszy", "powolanie_pierwsze"])
def test_etat_i_powolanie_maja_kazdy_swoj_kup_250(tmp_path, conn, kontekst, kolejnosc):
    # KUP z umowy o pracę i z powołania to osobne tytuły: każdy ma miesięczne 250 zł (art. 22 ust. 2 pkt 1
    # i ust. 9 pkt 5 ustawy o PIT). Anna ma etat 6000 i powołanie 2000 w jednej liście, bez PIT-2.
    # Etat ręcznie: składki 585,60 + 90,00 + 147,00 = 822,60; zdrowotna 9 % z 5177,40 = 465,97; podstawa PIT
    # 6000 − 822,60 − 250 = 4927,40 → 4927; zaliczka 12 % = 591,24 → 591; netto 6000 − 822,60 − 465,97 − 591 = 4120,43.
    # Powołanie: sam zakres zdrowotny, zdrowotna 9 % × 2000 = 180,00; podstawa PIT 2000 − 250 = 1750;
    # zaliczka 12 % = 210,00; netto 2000 − 180 − 210 = 1610,00.
    # Kolejność dodania pozycji nie zmienia kwot: sprawdzamy obie (parametr).
    cfg = _cfg(tmp_path)
    etat = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK)
    powolanie = _umowa(
        cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="powolanie", kod_tytulu="225000", kup="podstawowe",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    kolejnosc_dodania = [(etat, "6000"), (powolanie, "2000")]
    if kolejnosc == "powolanie_pierwsze":
        kolejnosc_dodania.reverse()
    pozycje = {}
    for umowa_id, brutto in kolejnosc_dodania:
        pozycje[umowa_id] = uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst=brutto,
        ).id
    ke = _kwoty(conn, pozycje[etat])
    kp = _kwoty(conn, pozycje[powolanie])
    assert Decimal(ke["kup"]) == Decimal("250")
    assert Decimal(kp["kup"]) == Decimal("250")
    assert Decimal(ke["zaliczka"]) == Decimal("591")
    assert Decimal(kp["zaliczka"]) == Decimal("210")
    assert Decimal(ke["netto"]) == Decimal("4120.43")
    assert Decimal(kp["netto"]) == Decimal("1610.00")


def test_porzucona_robocza_lista_nie_zabiera_kup_ani_pomniejszenia(tmp_path, conn, kontekst):
    # Anna z PIT-2 ma na roboczej liście A pomyłkę 6000 zł. Listę porzuca i zakłada listę B z 6000 zł w tym samym
    # miesiącu. Robocza A nie wchodzi do sum B: KUP 250, pomniejszenie 300. Ręcznie: 12 % × 4927 = 591,24 → 591,
    # − 300 = 291. Gdyby A się liczyła, B dostałaby KUP 0 i zaliczkę 591.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11a/2026"),
        umowa_id=umowa_id, brutto_tekst="6000",
    )
    pozycja_b = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    kwoty = _kwoty(conn, pozycja_b)
    assert Decimal(kwoty["kup"]) == Decimal("250")
    assert Decimal(kwoty["zaliczka"]) == Decimal("291")
    assert Decimal(conn.execute(
        "SELECT pomniejszenie_pit2 FROM pozycja_listy_plac WHERE id = ?", (pozycja_b,)
    ).fetchone()[0]) == Decimal("300")


def test_zatwierdzenie_odmawia_gdy_druga_robocza_lista_tej_osoby_istnieje(tmp_path, conn, kontekst):
    # Dwie robocze listy tej samej osoby w miesiącu liczyły KUP bez siebie: żadnej nie wolno zatwierdzić, dopóki
    # druga istnieje. Po usunięciu porzuconej listy A zatwierdza się B, a jej kwoty są takie, jakby A nie było.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_a = _lista(cfg, conn, kontekst, numer="11a/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_a, umowa_id=umowa_id, brutto_tekst="6000",
    )
    lista_b = _lista(cfg, conn, kontekst, numer="11b/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_b, umowa_id=umowa_id, brutto_tekst="6000",
    )
    for lista_id in (lista_a, lista_b):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
        assert blad.value.kod == "place.lista"
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_b,)).fetchone()[0] == "zatwierdzona"


def test_usuniecie_pozycji_i_listy_zdejmuje_je_z_sum(tmp_path, conn, kontekst):
    # Usunięta robocza pozycja i lista nie liczą się w następnej liście: KUP 250, pomniejszenie 300, zaliczka 291.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_a = _lista(cfg, conn, kontekst, numer="11a/2026")
    pozycja_a = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_a, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_a)
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", (pozycja_a,)).fetchone()[0] == 0
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    assert conn.execute("SELECT COUNT(*) FROM lista_plac WHERE id = ?", (lista_a,)).fetchone()[0] == 0
    pozycja_b = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=_lista(cfg, conn, kontekst, numer="11b/2026"),
        umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    kwoty = _kwoty(conn, pozycja_b)
    assert Decimal(kwoty["kup"]) == Decimal("250")
    assert Decimal(kwoty["zaliczka"]) == Decimal("291")


def test_delete_nie_rusza_zatwierdzonej_listy_nawet_bez_sprawdzenia_statusu(tmp_path, conn, kontekst):
    # Warunek na status jest w samym DELETE: wołający, który nie sprawdził statusu, nie skasuje pozycji ani listy
    # zatwierdzonej, a wynik 0 mówi mu o odmowie.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    assert place_lista.usun_pozycje(conn, pozycja_id) == 0
    assert place_lista.usun_liste(conn, lista_id) == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)
    ).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == 1


def test_usuniecie_po_zatwierdzeniu_z_innego_polaczenia_odmawia_bez_zmiany(tmp_path, conn, kontekst, monkeypatch):
    # Odczyt statusu sprzed zatwierdzenia (inne połączenie) zwraca roboczą listę. Usługa ma odmówić, bo DELETE
    # z warunkiem na status nic nie usunął, a wyjątek wycofuje transakcję: pozycja i lista zostają.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    robocza = place_lista.odczytaj_liste(conn, lista_id)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    monkeypatch.setattr(place_lista, "odczytaj_liste", lambda _conn, _id: robocza)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id)
    assert blad.value.kod == "place.lista"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.lista"
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == 1


def test_usuniecie_odmawia_pozycji_z_pozniejsza_pozycja_osoby_i_zatwierdzonej_listy(tmp_path, conn, kontekst):
    # Późniejsza pozycja tej osoby (powołanie po etacie) liczyła KUP z etatu: etat nie znika przed nią. Zatwierdzona
    # lista nie znika wcale.
    cfg = _cfg(tmp_path)
    etat = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK)
    powolanie = _umowa(
        cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="powolanie", kod_tytulu="225000", kup="podstawowe",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    p_etat = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=etat, brutto_tekst="6000",
    ).id
    p_pow = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=powolanie, brutto_tekst="2000",
    ).id
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=p_etat)
    assert blad.value.kod == "place.lista"
    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=p_pow)
    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=p_etat)
    p_etat = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=etat, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=p_etat)
    assert blad.value.kod == "place.lista"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.lista"


def test_zatwierdzenie_odmawia_pozycji_studenta_policzonej_przed_0268(tmp_path, conn, kontekst):
    # Pozycja studenta do 26 lat sprzed migracji 0268 ma zdrowotną 9 % z 1500 = 135,00 (stary zakres). Zatwierdzenie
    # odmawia, bo pozycja nie może pójść do DRA i PIT ze składką, której student nie płaci. Przeliczenie: usunięcie
    # i ponowne dodanie daje zdrowotną 0,00 i wtedy zatwierdzenie przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_STUDENTKA, rodzaj="umowa_zlecenia",
        od="2026-10-01", do="2031-06-14", kup="procent20", kod_tytulu=None,
        oswiadczenie="student_do_26", oswiadczenie_data_tekst="2026-10-01", naleznosc_umowy_tekst="1500,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="1500", godziny_tekst="40",
    ).id
    conn.execute("UPDATE pozycja_listy_plac SET zdrowotna = '135.00' WHERE id = ?", (pozycja_id,))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.student"
    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="1500", godziny_tekst="40",
    ).id
    assert _kwoty(conn, pozycja_id)["zdrowotna"] == "0.00"
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "zatwierdzona"


def test_student_zatwierdzona_lista_bez_kodu_i_poza_dra_i_rca(tmp_path, conn, kontekst):
    # Zatwierdzenie listy studenta nie wpisuje kodu tytułu (kod ma tylko umowa z tytułem ubezpieczenia), a
    # `_zbierz_osoby` z DRA i RCA nie bierze tej pozycji. Zbiór osób jest pusty.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_STUDENTKA, rodzaj="umowa_zlecenia",
        od="2026-10-01", do="2031-06-14", kup="procent20", kod_tytulu=None,
        oswiadczenie="student_do_26", oswiadczenie_data_tekst="2026-10-01", naleznosc_umowy_tekst="1500,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="1500", godziny_tekst="40",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert conn.execute("SELECT kod_tytulu FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0] is None
    zbiory, _fp, _fgsp = uslugi_zus._zbierz_osoby(conn, [place_lista.odczytaj_liste(conn, lista_id)])
    assert zbiory == {}


def test_zatwierdzona_pozycja_studenta_ze_starym_kodem_odmawia_dra_i_rca(tmp_path, conn, kontekst):
    # Stan po migracji 0268 dla listy zatwierdzonej przed nią: pozycja studenta ma kod 041100 i zdrowotną 135,00,
    # a umowa już kodu nie ma. Ręcznie: 9 % z 1500 zł = 135 zł. Zatwierdzonej listy nie przelicza się, więc DRA
    # i RCA nie wpisują tej pozycji po cichu: odmowa wymienia osobę, listę i pozycję.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_STUDENTKA, rodzaj="umowa_zlecenia",
        od="2026-10-01", do="2031-06-14", kup="procent20", kod_tytulu=None,
        oswiadczenie="student_do_26", oswiadczenie_data_tekst="2026-10-01", naleznosc_umowy_tekst="1500,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="1500", godziny_tekst="40",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    conn.execute(
        "UPDATE pozycja_listy_plac SET kod_tytulu = '041100', zdrowotna = '135.00' WHERE id = ?", (pozycja_id,)
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus._zbierz_osoby(conn, [place_lista.odczytaj_liste(conn, lista_id)])
    assert blad.value.kod == "zus.dra_rca_student"
    tekst = str(blad.value)
    assert f"pozycja nr {pozycja_id} (zdrowotna 135.00 zł)" in tekst
    assert "lista nr 11/2026" in tekst
    # Odmowa nie zmienia zatwierdzonej pozycji: kod i składka zostają tak, jak były.
    assert conn.execute(
        "SELECT kod_tytulu, zdrowotna FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone() == ("041100", "135.00")


def test_wydruk_ma_kwoty_identyczne_z_baza(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    wydruk = uslugi_place.wydruk_listy_plac(cfg, conn, lista_id)
    for kwota in _kwoty(conn, conn.execute(
        "SELECT id FROM pozycja_listy_plac"
    ).fetchone()[0]).values():
        if kwota is None:
            continue
        # Kwota z bazy (np. 4420.43) występuje na wydruku w formacie
        # dziesiętnym z przecinkiem (4420,43) — baza i wydruk identyczne.
        assert kwota.replace(".", ",") in wydruk, kwota
    assert "zatwierdzona" in wydruk


def test_wydruk_podaje_kazda_kwote_przy_jej_etykiecie(tmp_path, conn, kontekst):
    # Ręcznie (pracownik 6000, PIT-2, jak w test_pracownik_6000): społeczne ubezpieczonego E 585,60, R 90,00, C 147,00;
    # zdrowotna 465,97 od podstawy 5177,40; KUP 250; podstawa PIT 4927; zaliczka 291; netto 4420,43; płatnik E 585,60,
    # R 390,00, W 100,20, FP+FS 147,00, FGŚP 6,00; koszt pracodawcy 7228,80.
    # Sprawdzana jest cała linia z etykietami. Samo „90,00” nie wystarcza, bo siedzi w „390,00”, a „147,00” w FP+FS:
    # brak rentowej ubezpieczonego albo zamiana wartości między liniami zmienia linię i test czerwieni.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pit2=True)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    linie = uslugi_place.wydruk_listy_plac(cfg, conn, lista_id).splitlines()
    assert (
        "  brutto 6000,00 | społeczne ubezpieczonego: emerytalne 585,60, rentowe 90,00, chorobowe 147,00"
        in linie
    )
    assert (
        "  zdrowotna 465,97 (podstawa 5177,40) | KUP 250,00 | podstawa PIT 4927,00 | zaliczka 291,00"
        in linie
    )
    assert (
        "  netto 4420,43 | składki płatnika: emerytalne 585,60, rentowe 390,00, wypadkowe 100,20, "
        "FP+FS 147,00, FGŚP 6,00 | koszt pracodawcy 7228,80"
        in linie
    )


# --- odmowy ------------------------------------------------------------------

def test_odmowa_umowa_nie_zakrywa_calego_miesiaca(tmp_path, conn, kontekst):
    # Umowa od 16.11 nie obejmuje całego miesiąca należności 2026-11 —
    # program liczy za pełny miesiąc, nie oblicza proporcji.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-16")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="3000",
        )
    assert blad.value.kod == "place.okres"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_odmowa_nieobecnosci_inne_niz_brak(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.utworz_liste_plac(
            cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11",
            data_wyplaty_tekst="2026-12-10", nieobecnosci="chorobowe",
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM lista_plac").fetchone()[0] == 0


def test_zlecenie_do_200_zl_idzie_ryczaltem_12_procent(tmp_path, conn, kontekst):
    # Należność zlecenia do 200 zł od osoby niebędącej pracownikiem płatnika: zaliczka
    # 12% przychodu (art. 30 ust. 1 pkt 5a ustawy o PIT), bez KUP i bez pomniejszenia.
    # Ręcznie: 200 zł × 12% = 24 zł; 150 zł × 12% = 18 zł; podstawa PIT to całe 200 zł.
    # Umowa na 200,01 zł jest powyżej progu: zwykłe liczenie z KUP 20%, więc KUP jest wyższy od zera.
    # Zlecenie wymaga godzin (art. 8a ust. 1): 4 godziny daje 50 zł za godzinę przy 200 zł i 37,50 zł
    # przy 150 zł, czyli powyżej minimalnej stawki godzinowej 31,40 zł.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    # Należność jest na umowę (art. 30 ust. 1 pkt 5a), a jeden miesiąc ma jedną umowę zlecenia do ryczałtu,
    # więc każdy przypadek to osobna umowa z własną należnością w swoim miesiącu i na osobnej liście.
    przypadki = (
        ("200", "200,00", "2026-10-01", "2026-10-31", "2026-11-10"),
        ("150", "150,00", "2026-11-01", "2026-11-30", "2026-12-10"),
        ("200,01", "200,01", "2026-12-01", "2026-12-31", "2027-01-10"),
    )
    wyniki = {}
    # Kwota należności z umowy decyduje o ryczałcie (art. 30 ust. 1 pkt 5a), nie brutto pozycji, więc każdy przypadek
    # ma własną umowę w osobnym miesiącu: zlecenia tej osoby się nie nakładają. Pozycja 150 zł z umowy na 200 zł
    # to rata poniżej kwoty z umowy.
    przypadki = (
        ("200", "200,00", "2026-01", "2026-02-10"),
        ("150", "200,00", "2026-02", "2026-03-10"),
        ("200,01", "200,01", "2026-03", "2026-04-10"),
    )
    for numer, (brutto, naleznosc, miesiac, wyplata) in enumerate(przypadki, start=1):
        umowa_id = _umowa(
            cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
            od=f"{miesiac}-01", do=f"{miesiac}-{calendar.monthrange(int(miesiac[:4]), int(miesiac[5:]))[1]:02d}",
            naleznosc_umowy_tekst=naleznosc,
        )
        # Jedna umowa ma jedną pozycję na liście, więc każdy przypadek ma własną listę.
        lista_id = _lista(cfg, conn, kontekst, miesiac=miesiac, data_wyplaty=wyplata, numer=f"{numer}/2026")
        pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto, godziny_tekst="4",
        ).id
        wyniki[brutto] = _kwoty(conn, pozycja_id)
    assert Decimal(wyniki["200"]["zaliczka"]) == Decimal("24")
    assert Decimal(wyniki["200"]["kup"]) == Decimal("0")
    assert Decimal(wyniki["200"]["podstawa_pit"]) == Decimal("200")
    assert Decimal(wyniki["150"]["zaliczka"]) == Decimal("18")
    assert Decimal(wyniki["200,01"]["kup"]) > Decimal("0")


def test_zlecenie_200_zl_w_progu_ryczalt_24_zl(tmp_path, conn, kontekst):
    # Umowa na 200 zł (kwota na progu) i pozycja 200 zł: ryczałt 12 % to 24 zł, bez KUP, a flaga idzie na pozycję.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      naleznosc_umowy_tekst="200,00")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="200", godziny_tekst="4",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert Decimal(kwoty["zaliczka"]) == Decimal("24")
    assert Decimal(kwoty["kup"]) == Decimal("0")
    assert conn.execute("SELECT ryczalt_zlecenia FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0] == 1


def test_zlecenie_1200_w_ratach_po_200_nie_idzie_ryczaltem(tmp_path, conn, kontekst):
    # Art. 30 ust. 1 pkt 5a PIT: o ryczałcie decyduje kwota należności z umowy, a nie kwota raty. Umowa na 1200 zł
    # płatna w sześciu ratach po 200 zł przekracza próg, więc każda rata idzie zasadami ogólnymi. KUP 20 % liczy się
    # po składkach: 200 − 19,52 (emerytalne) − 3,00 (rentowe) = 177,48, a 20 % z tego to 35,50 zł. Ryczałt (KUP 0) się nie wlicza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      od="2026-01-01", do="2026-06-30", naleznosc_umowy_tekst="1200,00")
    _stopa(cfg, conn, kontekst)
    for miesiac in range(1, 7):
        lista_id = _lista(cfg, conn, kontekst, miesiac=f"2026-{miesiac:02d}",
                          data_wyplaty=f"2026-{miesiac + 1:02d}-10", numer=f"{miesiac}/2026")
        pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="200", godziny_tekst="4",
        ).id
        assert _kwoty(conn, pozycja_id)["kup"] == "35.50"
        assert conn.execute("SELECT ryczalt_zlecenia FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0] == 0


def test_zlecenie_z_naleznoscia_nieokreslona_150_zl_zasady_ogolne(tmp_path, conn, kontekst):
    # „Umowa nie określa kwoty” (np. stawka godzinowa): zasady ogólne także przy pozycji w progu. KUP 20 % liczy się
    # po składkach: 150 − 14,64 (emerytalne) − 2,25 (rentowe) = 133,11, a 20 % z tego to 26,62 zł. Ryczałtu nie ma.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      naleznosc_nieokreslona=True)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="150", godziny_tekst="4",
    ).id
    assert _kwoty(conn, pozycja_id)["kup"] == "26.62"
    assert conn.execute("SELECT ryczalt_zlecenia FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0] == 0


def test_zlecenie_bez_kwoty_w_progu_odmawia_przed_zapisem_listy(tmp_path, conn, kontekst):
    # Brak odpowiedzi o kwotę należności przy pozycji w progu: program nie zgaduje ryczałtu, więc odmawia
    # z komunikatem, co uzupełnić, i pozycja nie powstaje.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="kwoty należności") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="150", godziny_tekst="4",
        )
    assert blad.value.kod == "place.naleznosc"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "roboczy"


def test_do_9_ubezpieczonych_stopa_z_rozporzadzenia_bez_wpisu(tmp_path, conn, kontekst):
    # Płatnik z jedną osobą (do 9 ubezpieczonych) nie wpisuje stopy. 50 % najwyższej stopy 3,33 %
    # daje 1,665 %, a zasada matematyczna z § 6 ust. 2 rozporządzenia zaokrągla do 1,67 %.
    # Składka wypadkowa: 6000 zł x 1,67 % = 100,20 zł.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000",
    ).id
    assert _kwoty(conn, pozycja_id)["wypadkowe_platnika"] == "100.20"


def test_odmowa_brak_reguly_na_rok_2027(tmp_path, conn, kontekst):
    # Na 2027 r. nie ma ustawy budżetowej (FP/FS/FGŚP) — pozycja za miesiąc
    # 2027-01 odmawia `podatki.brak_reguly` zamiast liczyć starą stawką.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2027-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10",
                      numer="01/2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="6000",
        )
    assert blad.value.kod == "podatki.brak_reguly"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_zaliczka_nad_progiem_skali_liczy_32_proc_od_nadwyzki(tmp_path, conn, kontekst):
    # Pierwsza lista wypłacona w roku przy dochodzie PIT pod progiem. Druga lista w tym samym
    # roku wypłaty przekracza 120 000 zł narastająco w swoim miesiącu: art. 32 ust. 2 pkt 2
    # ustawy o PIT daje 12 % od części do progu i 32 % od nadwyżki. Oczekiwaną zaliczkę liczy
    # test z zapisanej podstawy PIT obu list, a nie z funkcji, którą sprawdza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_1 = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026")
    pozycja_1 = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_1, umowa_id=umowa_id, brutto_tekst="119000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_1)
    lista_2 = _lista(cfg, conn, kontekst)
    pozycja_2 = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_2, umowa_id=umowa_id, brutto_tekst="30000",
    ).id
    dochod_przed = Decimal(_kwoty(conn, pozycja_1)["podstawa_pit"])
    podstawa = Decimal(_kwoty(conn, pozycja_2)["podstawa_pit"])
    zaliczka = Decimal(_kwoty(conn, pozycja_2)["zaliczka"])
    w_progu = Decimal("120000") - dochod_przed
    assert dochod_przed < Decimal("120000") < dochod_przed + podstawa
    oczekiwana = (w_progu * Decimal("0.12") + (podstawa - w_progu) * Decimal("0.32")).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    assert zaliczka == oczekiwana
    assert zaliczka > (podstawa * Decimal("0.12")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def test_limit_30_krotnosci_2026_zatrzymuje_er_w_11_a_grudzien_wyplacony_w_2027_ma_nowy_limit(tmp_path, conn, kontekst):
    # Pracownik 28 000 zł brutto co miesiąc, należności 01–12.2026, każda wypłacona w następnym miesiącu.
    # Limit E i R 2026 to 282 600 zł (art. 19 ust. 1 u.s.u.s.), a podstawa narasta według roku WYPŁATY (C054#1).
    # Wypłaty 2026 (należności 01–10) dają 280 000 zł. Należność 11. (wypłata 10.12.2026): 308 000 zł przekracza
    # limit, zostaje 2 600 zł: emerytalne 2 600 × 9,76 % = 253,76, rentowe 2 600 × 1,5 % = 39,00.
    # Należność 12. wypłacona 10.01.2027 wchodzi w limit 2027 (300 990 zł), więc idzie cała: emerytalne
    # 28 000 × 9,76 % = 2 732,80, rentowe 28 000 × 1,5 % = 420,00; płatnika: emerytalne 2 732,80, rentowe
    # 28 000 × 6,5 % = 1 820,00. Chorobowe, wypadkowe i FGŚP liczą się od całej podstawy co miesiąc.
    # Stawki 2026: emerytalne 9,76 %, rentowe 1,5 %, chorobowe 2,45 %, wypadkowe 1,67 %, FGŚP 0,10 %.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    pozycje = []
    for miesiac in range(1, 13):
        rok_wyplaty, miesiac_wyplaty = (2026, miesiac + 1) if miesiac < 12 else (2027, 1)
        lista_id = _lista(
            cfg, conn, kontekst, miesiac=f"2026-{miesiac:02d}",
            data_wyplaty=f"{rok_wyplaty}-{miesiac_wyplaty:02d}-10", numer=f"{miesiac}/2026",
        )
        pozycje.append(uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="28000",
        ).id)
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    jedenasta = _kwoty(conn, pozycje[10])
    dwunasta = _kwoty(conn, pozycje[11])
    assert Decimal(jedenasta["emerytalne_ubezpieczonego"]) == Decimal("253.76")  # 2600 x 9,76 %
    assert Decimal(jedenasta["rentowe_ubezpieczonego"]) == Decimal("39.00")  # 2600 x 1,5 %
    assert Decimal(dwunasta["emerytalne_ubezpieczonego"]) == Decimal("2732.80")
    assert Decimal(dwunasta["rentowe_ubezpieczonego"]) == Decimal("420.00")
    assert Decimal(dwunasta["emerytalne_platnika"]) == Decimal("2732.80")
    assert Decimal(dwunasta["rentowe_platnika"]) == Decimal("1820.00")
    assert Decimal(dwunasta["chorobowe_ubezpieczonego"]) == Decimal("686.00")  # 28000 x 2,45 %
    assert Decimal(dwunasta["wypadkowe_platnika"]) == Decimal("467.60")  # 28000 x 1,67 %
    assert Decimal(dwunasta["fgsp"]) == Decimal("28.00")  # 28000 x 0,10 %


def test_podstawa_er_i_limit_wedlug_roku_wyplaty_nie_naleznosci(tmp_path, conn, kontekst):
    # Przychód w SUS (art. 4 pkt 9) to przychód wg PIT, czyli kasowo, a limit z art. 19 ust. 1 działa „w danym roku
    # kalendarzowym”. Dziesięć list 2026 po 28 000 zł wypłaconych w 2026 r. zużywa 280 000 zł z limitu 2026 (282 600 zł).
    # Grudniowa należność 30 000 zł wypłacona 10.01.2027 ma podstawę E i R od zera w 2027 r. (limit 300 990 zł):
    # emerytalne 30 000 × 9,76 % = 2928,00, rentowe 30 000 × 1,5 % = 450,00. Liczone wg roku należności dostałoby
    # tylko 2 600 zł z limitu 2026: 253,76 i 39,00.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    for miesiac in range(1, 11):
        lista_id = _lista(
            cfg, conn, kontekst, miesiac=f"2026-{miesiac:02d}",
            data_wyplaty=f"2026-{miesiac + 1:02d}-10", numer=f"{miesiac}/2026",
        )
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="28000",
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-12", data_wyplaty="2027-01-10", numer="12/2026")
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="30000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    kwoty = _kwoty(conn, pozycja_id)
    assert Decimal(kwoty["emerytalne_ubezpieczonego"]) == Decimal("2928.00")
    assert Decimal(kwoty["rentowe_ubezpieczonego"]) == Decimal("450.00")


def _rejestr_2027_z_stawek_2026(monkeypatch) -> None:
    # Ustawy budżetowe na 2027 nie są jeszcze ogłoszone, więc stawki FP, FS i FGŚP za 2027 są kopią z 2026.
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def test_limit_30_krotnosci_2027_300990_zatrzymuje_er_a_reszta_biegnie(tmp_path, conn, kontekst, monkeypatch):
    # 2027: 30 × 10 033 zł = 300 990 zł (art. 19 ust. 1 u.s.u.s.). Pracownik 28 000 zł brutto co miesiąc: po 10
    # miesiącach podstawa E i R to 280 000 zł, w 11. zostaje 20 990 zł, w 12. zero.
    # Ręcznie za 11. miesiąc: emerytalne 20 990 × 9,76 % = 2048,624 → 2048,62; rentowe 20 990 × 1,5 % = 314,85.
    # Wypłaty w tych samych miesiącach co należności: cały limit zużywa się w 2027 r. Wypłata w 2028 r. wymagałaby
    # limitu 2028, którego rejestr nie zna, a program wtedy odmawia zamiast zgadywać.
    # Chorobowe 28 000 × 2,45 % = 686,00 i wypadkowe 28 000 × 1,67 % = 467,60 idą od całej podstawy w obu miesiącach.
    # FP i FS (art. 259 ust. 1 ustawy o promocji zatrudnienia) też idą od całej podstawy: 28 000 × 2,45 % = 686,00.
    # FGŚP od całej podstawy (art. 29 ust. 1 ustawy o ochronie roszczeń pracowniczych): 28 000 × 0,10 % = 28,00.
    _rejestr_2027_z_stawek_2026(monkeypatch)
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    pozycje = []
    for miesiac in range(1, 13):
        lista_id = _lista(
            cfg, conn, kontekst, miesiac=f"2027-{miesiac:02d}",
            data_wyplaty=f"2027-{miesiac:02d}-10", numer=f"{miesiac}/2027",
        )
        pozycje.append(uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="28000",
        ).id)
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    jedenasta = _kwoty(conn, pozycje[10])
    dwunasta = _kwoty(conn, pozycje[11])
    assert Decimal(jedenasta["emerytalne_ubezpieczonego"]) == Decimal("2048.62")
    assert Decimal(jedenasta["rentowe_ubezpieczonego"]) == Decimal("314.85")
    assert Decimal(jedenasta["chorobowe_ubezpieczonego"]) == Decimal("686.00")
    assert Decimal(dwunasta["emerytalne_ubezpieczonego"]) == 0
    assert Decimal(dwunasta["rentowe_ubezpieczonego"]) == 0
    assert Decimal(dwunasta["emerytalne_platnika"]) == 0
    assert Decimal(dwunasta["rentowe_platnika"]) == 0
    assert Decimal(dwunasta["chorobowe_ubezpieczonego"]) == Decimal("686.00")
    assert Decimal(dwunasta["wypadkowe_platnika"]) == Decimal("467.60")
    assert Decimal(dwunasta["fp_fs"]) == Decimal("686.00")
    assert Decimal(dwunasta["fgsp"]) == Decimal("28.00")


def test_odmowa_zatwierdzenia_gdy_dra_zlozona_za_miesiac_wyplaty(tmp_path, conn, kontekst):
    # Zatwierdzenie listy, której miesiąc wypłaty ma złożoną DRA (rejestr
    # `zlozenie`, kanał zus_dra): pozycje zmieniłyby sumy złożonej
    # deklaracji — odmowa, lista zostaje robocza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000",
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('zus_dra', 'ZUS DRA', '2026-12', '2026-12-15', 'przyjete', 'program')"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.dra"
    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    assert status == "roboczy"
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE kod_tytulu IS NOT NULL"
    ).fetchone()[0] == 0


def test_druga_pozycja_tej_samej_umowy_na_liscie_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="6000",
        )
    assert blad.value.kod == "place.baza"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 1


def test_zla_kwota_bez_zapisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    for zla in ("abc", "0", "-5", "6000 zł"):
        with pytest.raises(NieprawidloweDaneError):
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
                brutto_tekst=zla,
            )
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


# --- nieobecności na liście: choroba, kod 331, kwota liczona przez usługę -------------------------------

MIESIACE_HISTORII = [
    "2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04",
    "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10",
]
#: Brutto, z którego po składkach (art. 3 pkt 3) wychodzi 6000,00 zł: 6953,30 − 9,76 % − 1,5 % − 2,45 %.
BRUTTO_PODSTAWA_6000 = "6953.30"


def _historia_12(cfg, conn, kontekst, umowa_id: int) -> None:
    """Dwanaście zatwierdzonych list za miesiące przed listopadem 2026 (art. 36 ust. 1): podstawa 6000 zł."""
    for miesiac in MIESIACE_HISTORII:
        lista_id = uslugi_place.utworz_liste_plac(
            cfg,
            conn,
            kontekst=kontekst,
            miesiac_tekst=miesiac,
            data_wyplaty_tekst=uslugi_place.termin_wyplaty_wynagrodzenia(miesiac).isoformat(),
            numer_tekst=f"hist {miesiac}",
        )
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst=BRUTTO_PODSTAWA_6000,
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _ewidencja(cfg, conn, kontekst, lista_id: int, umowa_id: int) -> None:
    uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        godziny_przepracowane_tekst="160,00",
        godziny_wymiaru_tekst="160,00",
    )


def _lista_z_nieobecnosciami(cfg, conn, kontekst) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
        nieobecnosci="wystepuja",
    )


def _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, *, od="2026-11-01", do="2026-11-03",
               przyczyna="brak", rodzaj="choroba"):
    return uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        okres_od_tekst=od,
        okres_do_tekst=do,
        przyczyna=przyczyna,
        czas_pracy_tekst=czas_pracy_tak("2026-11"),
        dni_u_innych_platnikow_tekst="0",
    )


def _liczba_nieobecnosci(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0]


def _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id, **kw):
    """Historia 12 miesięcy i ewidencja tej umowy, potem wpis choroby: najkrótsza droga do wpisu z kwotą."""
    _historia_12(cfg, conn, kontekst, umowa_id)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    return _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, **kw)


def test_nieobecnosc_chorobowa_zmniejsza_podstawe_w_pozycji(tmp_path, conn, kontekst):
    # Podstawa 6000 z historii; choroba 3 dni przy „brak”: 6000 / 30 × 3 × 0,80 = 480,00.
    # Podstawa składek pozycji = 6000 − 480 = 5520. Emerytalne 9,76 % = 538,752 → 538,75;
    # rentowe 1,5 % = 82,80; chorobowe 2,45 % = 135,24.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert Decimal(kwoty["podstawa_spoeczna"]) == Decimal("5520.00")
    assert Decimal(kwoty["emerytalne_ubezpieczonego"]) == Decimal("538.75")
    assert Decimal(kwoty["rentowe_ubezpieczonego"]) == Decimal("82.80")
    assert Decimal(kwoty["chorobowe_ubezpieczonego"]) == Decimal("135.24")


def test_prog_fp_obnizony_o_dni_choroby_przez_usluge_wchodzi_fp(tmp_path, conn, kontekst):
    # Minimalne wynagrodzenie 4806 zł (2026). Pięć dni choroby (1–5.11) obniża próg FP o 5/30 z 4806 = 801,00 zł,
    # więc próg to 4005,00 zł. Zasiłek płatnika: 6000 / 30 × 5 × 0,80 = 800,00 zł (podstawa z historii 6000 zł).
    # Brutto 4806,00 zł: podstawa składek 4806 − 800 = 4006,00 zł ≥ 4005,00 zł, więc FP i FS wchodzą:
    # 2,45 % × 4006 = 98,147 → 98,15 zł. Bez obniżenia progu (4806 zł) FP wyniósłby 0,00 zł.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-01", do="2026-11-05")
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="4806,00",
    ).id
    kwoty = _kwoty(conn, pozycja_id)
    assert Decimal(kwoty["podstawa_spoeczna"]) == Decimal("4006.00")
    assert kwoty["fp_fs"] == "98.15"


def test_nieobecnosc_zapisana_z_kwota_policzona_przez_usluge(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    wynik = _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id)
    wiersz = conn.execute(
        "SELECT kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota "
        "FROM nieobecnosc_listy_plac WHERE id = ?",
        (wynik.id,),
    ).fetchone()
    assert tuple(wiersz) == ("331", "2026-11-01", "2026-11-03", 3, "480.00")


def test_nieobecnosc_odmowa_na_liscie_z_brak(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id)
    assert blad.value.kod == "place.nieobecnosci"
    assert _liczba_nieobecnosci(conn) == 0


def test_limit_chorobowego_liczy_sie_na_osobe_nie_na_umowe(tmp_path, conn, kontekst):
    # Limit 33 dni w roku na pracownika (art. 92 § 1 pkt 1 KP); osoba z 1990 r. ma 33. Umowa A do 30.11.2026:
    # 30 dni choroby w listopadzie. Umowa B tej samej osoby od 1.12.2026: zostaje 33 − 30 = 3 dni płatnika,
    # a 10 − 3 = 7 dni idzie na zasiłek. Przed poprawką licznik był na umowę, więc B dostawała 10 dni.
    cfg = _cfg(tmp_path)
    umowa_a = _umowa(cfg, conn, kontekst, od="2025-01-01", do="2026-11-30")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_a)
    lista_nov = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_nov, umowa_a)
    _chorobowe(cfg, conn, kontekst, lista_nov, umowa_a, od="2026-11-01", do="2026-11-30")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_nov, umowa_id=umowa_a, brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_nov)

    umowa_b = _umowa(cfg, conn, kontekst, od="2026-12-01")
    lista_dec = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-12", data_wyplaty_tekst="2027-01-10",
        numer_tekst="12/2026", nieobecnosci="wystepuja",
    )
    _ewidencja(cfg, conn, kontekst, lista_dec, umowa_b)
    wynik = uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_dec, umowa_id=umowa_b, rodzaj="choroba",
        okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-10", przyczyna="brak",
        czas_pracy_tekst=czas_pracy_tak("2026-12"), dni_u_innych_platnikow_tekst="0",
    )
    assert (wynik.dni_platnika, wynik.dni_zasilku) == (3, 7)


def test_usuniecie_nieobecnosci_z_roboczej_listy_przed_pozycja(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    nieobecnosc_id = _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id).id

    uslugi_place.usun_nieobecnosc_listy_plac(cfg, conn, kontekst=kontekst, nieobecnosc_id=nieobecnosc_id)

    assert _liczba_nieobecnosci(conn) == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'nieobecnosc_listy_plac_usunieta'"
    ).fetchone()[0] == 1


def test_usuniecie_nieobecnosci_po_pozycji_tej_umowy_odmawia(tmp_path, conn, kontekst):
    # Pozycja policzona z tą nieobecnością: usunięcie rozjechałoby kwoty, więc odmowa bez zmiany.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    nieobecnosc_id = _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id).id
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_nieobecnosc_listy_plac(cfg, conn, kontekst=kontekst, nieobecnosc_id=nieobecnosc_id)
    assert blad.value.kod == "place.lista"
    # Pozycję usuwa się teraz poleceniem `pozycja-usun`, więc komunikat ma je wskazać, a nie twierdzić, że się nie da.
    assert "place lista pozycja-usun" in str(blad.value)
    assert "program nie usuwa" not in str(blad.value)
    assert _liczba_nieobecnosci(conn) == 1


def test_odczyt_nieobecnosci_dra_za_miesiac_wyplaty_z_listy(tmp_path, conn, kontekst):
    # Lista z wypłatą 10.12.2026 niesie 331 na DRA za grudzień. Za listopad (inny miesiąc wypłaty) nic nie ma.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    nieobecnosc_id = _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id).id

    wpisy = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert [(w.zrodlo, w.id, w.kod, w.usuwalny, w.powod) for w in wpisy] == [
        ("lista", nieobecnosc_id, "331", True, "")
    ]
    assert uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11") == ()


def test_nieobecnosc_tylko_dla_umowy_o_prace(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    zlecenie_id = _umowa(
        cfg, conn, kontekst, rodzaj="umowa_zlecenia", pesel=PESEL_ZLECENIUSZ,
    )
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, zlecenie_id)
    assert blad.value.kod == "place.nieobecnosci"
    assert _liczba_nieobecnosci(conn) == 0


def test_nieobecnosc_odmowa_zlego_okresu_i_rodzaju(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    # Okres zaczyna się przed miesiącem należności.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-10-30", do="2026-11-01")
    assert blad.value.kod == "place.okres"
    # Koniec przed początkiem.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-05", do="2026-11-01")
    assert blad.value.kod == "place.okres"
    # Rodzaj spoza wykazu (zasiłki ZUS są poza wpisem na listę).
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, rodzaj="zasilek_chorobowy")
    assert blad.value.kod == "place.nieobecnosci"
    assert _liczba_nieobecnosci(conn) == 0


def test_nieobecnosc_wieksza_niz_brutto_odmawia_pozycji(tmp_path, conn, kontekst):
    # 30 dni chorobowego przy „brak”: 6000 / 30 × 30 × 0,80 = 4800. Pozycja z brutto 4000 nie zmieści kwoty.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-01", do="2026-11-30")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="4000,00",
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)
    ).fetchone()[0] == 0


def test_nieobecnosc_po_pozycji_odmawia(tmp_path, conn, kontekst):
    # Pozycja liczona bez choroby nie może wejść do listy z nieobecnością: kwota
    # chorobowego zmieniłaby podstawę, więc wpis przychodzi PRZED pozycją.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id)
    assert blad.value.kod == "place.nieobecnosci"
    assert _liczba_nieobecnosci(conn) == 0


def test_zatwierdzenie_wystepuja_bez_nieobecnosci_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000,00",
    )
    with pytest.raises(NieprawidloweDaneError, match="żadnej nie wpisano") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.nieobecnosci"
    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    assert status == "roboczy"


def test_zatwierdzenie_odmawia_nieobecnosci_bez_pozycji(tmp_path, conn, kontekst):
    # Jan ma chorobę na liście, ale nie ma pozycji: taka nieobecność nie trafiłaby ani do
    # wypłaty, ani do RSA, więc lista się nie zamyka.
    cfg = _cfg(tmp_path)
    anna_id = _umowa(cfg, conn, kontekst)
    jan_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, imie="Jan", nazwisko="Drugi", od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _gotowa_choroba(cfg, conn, kontekst, lista_id, jan_id)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=anna_id,
        brutto_tekst="6000,00",
    )
    with pytest.raises(NieprawidloweDaneError, match="nie ma pozycji") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert blad.value.kod == "place.nieobecnosci"
    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    assert status == "roboczy"


def wpis_choroby_na_liscie(cfg, conn, kontekst, umowa_id: int, *, od: str = "2026-11-01", do: str = "2026-11-03",
                           przyczyna: str = "brak") -> int:
    """Gotowa droga do wpisu choroby na liście 2026-11: stopa (jeśli brak), historia 12 miesięcy, ewidencja,
    nieobecność. Zwraca id wpisu. Umowa musi istnieć od 2025-11-01, bo podstawa wymiaru bierze 12 miesięcy."""
    pokrywa = conn.execute(
        "SELECT COUNT(*) FROM stopa_wypadkowa_platnika WHERE obowiazuje_od <= '2025-11-01' "
        "AND (obowiazuje_do IS NULL OR obowiazuje_do >= '2026-10-31')"
    ).fetchone()[0]
    if pokrywa == 0:
        # Stopa z 2026 r. już jest? Wtedy dokładamy tylko 2025 r., bez nakładania się na nią.
        jest_wpis = conn.execute("SELECT COUNT(*) FROM stopa_wypadkowa_platnika").fetchone()[0] > 0
        uslugi_place.zapisz_stope_wypadkowa(
            cfg,
            conn,
            kontekst=kontekst,
            obowiazuje_od_tekst="2025-01-01",
            obowiazuje_do_tekst="2025-12-31" if jest_wpis else None,
            stopa_tekst="1,67",
            podstawa="art. 28 ust. 1 ustawy wypadkowej",
        )
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    return _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od=od, do=do, przyczyna=przyczyna).id


def test_zatwierdzenie_odmawia_pozycji_liczonej_przed_zatwierdzeniem_innej_listy_osoby(tmp_path, conn, kontekst):
    """Ta sama osoba ma listę za styczeń (wypłata 10.02) i za luty (wypłata 10.03). Pozycję lutego dopisano,
    zanim zatwierdzono styczeń, więc jej narastanie liczyło się bez zatwierdzonego brutto 6000 zł ze stycznia.
    Zatwierdzenie nie przelicza pozycji, więc lista lutego się nie zatwierdzi, dopóki pozycji nie usunie się
    i nie doda ponownie. Bez tej odmowy lista lutego przeszłaby z kwotami policzonymi bez stycznia."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst)
    _stopa(cfg, conn, kontekst)
    lista_sty = _lista(cfg, conn, kontekst, miesiac="2026-01", data_wyplaty="2026-02-10", numer="1/2026")
    lista_lut = _lista(cfg, conn, kontekst, miesiac="2026-02", data_wyplaty="2026-03-10", numer="2/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_sty, umowa_id=umowa_id, brutto_tekst="6000",
    )
    pozycja_lut = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_lut, umowa_id=umowa_id, brutto_tekst="6000",
    ).id
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_sty, dzisiaj=date(2026, 3, 10))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_lut, dzisiaj=date(2026, 3, 10))
    assert blad.value.kod == "place.stan_listy"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_lut,)).fetchone()[0] != "zatwierdzona"

    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_lut)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_lut, umowa_id=umowa_id, brutto_tekst="6000",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_lut, dzisiaj=date(2026, 3, 10))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_lut,)).fetchone()[0] == "zatwierdzona"


def test_dwie_umowy_jednej_osoby_na_liscie_przekraczaja_prog_odmawia(tmp_path, conn, kontekst):
    """Ta sama osoba ma dwie umowy o pracę jedna po drugiej w listopadzie (A do 15.11, B od 16.11; nakładać się nie
    mogą), każda z 15 dni i brutto 72000 zł. Podstawa PIT każdej pozycji: 72000 − 13,71 % składek (9871,20) − 250 zł KUP
    = 61878,80 zł, razem 123757,60 zł. Zatwierdzony dochód 0 zł, a próg skali 120000 zł (art. 27 ust. 1 ustawy o PIT)
    jest przekroczony dopiero przez sumę. Każda pozycja liczyła zaliczkę bez drugiej, więc zatwierdzenie odmawia.
    Bez tej odmowy lista przechodzi z zaliczkami policzonymi poniżej progu."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_a = _umowa(cfg, conn, kontekst, do="2026-11-15")
    umowa_b = _umowa(cfg, conn, kontekst, od="2026-11-16")
    lista_id = _lista(cfg, conn, kontekst)
    for umowa_id in (umowa_a, umowa_b):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="72000",
            dni_przepracowane_tekst="15",
        )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert blad.value.kod == "place.prog"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] != "zatwierdzona"


def test_zlecenie_obok_etatu_nie_wchodzi_do_progu_umow_o_prace(tmp_path, conn, kontekst):
    """Osoba A ma umowę o pracę (cały listopad, brutto 72000 zł), osoba B zlecenie (cały listopad, brutto 100000 zł,
    należność 100000 zł). Ta sama osoba z etatem i zleceniem to odmowa (art. 8 ust. 2a, `test_place_fep_uslugi.py`),
    więc zlecenie idzie na inną osobę. Podstawa PIT etatu ręcznie: 72000 − 13,71 % składek (9871,20) − 250 zł KUP =
    61878,80 zł, czyli sam etat jest pod progiem 120000 zł. Próg skali liczy się per osoba i tylko z umów o pracę.
    Zlecenie idzie 12 % bez progu (art. 41 ust. 1), a jego podstawa to około 70 000 zł (100000 − 11,26 % składek
    emerytalnej i rentowej − 20 % KUP). Kontrola, która liczyłaby wszystkie umowy na liście, zsumowałaby obie podstawy
    (około 132 000 zł) i odmówiła; poprawna zatwierdza, bo etat sam tego progu nie przekracza."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    etat = _umowa(cfg, conn, kontekst)
    zlecenie = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="100000,00",
    )
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=etat, brutto_tekst="72000",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie, brutto_tekst="100000",
        godziny_tekst="160",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "zatwierdzona"


def test_ryczalt_prog_mierzy_wynagrodzenie_a_podstawa_obejmuje_nature(tmp_path, conn, kontekst):
    # Art. 30 ust. 1 pkt 5a PIT: próg 200 zł to kwota należności z umowy, a 12 % liczy się od przychodu pozycji.
    # Umowa 200 zł, wynagrodzenie 200 zł i natura 30 zł: przychód 230 zł, 12 % to 27,60 zł, czyli 28 zł do pełnych złotych.
    # Zatwierdzenie mierzy tak samo jak dodanie: 200 zł gotówki nie przekracza kwoty z umowy, więc lista przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      naleznosc_umowy_tekst="200,00")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="200", godziny_tekst="4", natura_tekst="30",
    ).id
    ryczalt, zaliczka = conn.execute(
        "SELECT ryczalt_zlecenia, zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert ryczalt == 1
    assert Decimal(str(zaliczka)) == Decimal("28")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "zatwierdzona"


def test_zlecenie_wynagrodzenie_powyzej_kwoty_z_umowy_w_progu_odmawia(tmp_path, conn, kontekst):
    # Umowa na 200 zł mieści się w progu, a wynagrodzenie 200,01 zł przekracza jej kwotę: kwota z umowy jest nieaktualna.
    # Program nie wybiera między kwotą a pozycją, więc odmawia przed zapisem i pozycja nie powstaje.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      naleznosc_umowy_tekst="200,00")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="nieaktualna") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="200,01", godziny_tekst="4",
        )
    assert blad.value.kod == "place.naleznosc"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_zatwierdzenie_zgadza_sie_z_liczeniem_gdy_natura_przesuwa_przychod_nad_prog(tmp_path, conn, kontekst):
    # Umowa 200 zł, wynagrodzenie 180 zł i natura 30 zł: próg mierzy wynagrodzenie (180 zł mieści się w progu), a 12 %
    # od przychodu 210 zł to 25,20 zł, czyli 25 zł. Liczenie i zatwierdzenie mierzą to samo, więc lista przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      naleznosc_umowy_tekst="200,00")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="180", godziny_tekst="4", natura_tekst="30",
    ).id
    ryczalt, zaliczka = conn.execute(
        "SELECT ryczalt_zlecenia, zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert ryczalt == 1
    assert Decimal(str(zaliczka)) == Decimal("25")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "zatwierdzona"


def test_powolanie_z_kwota_w_progu_idzie_ryczaltem_24_zl(tmp_path, conn, kontekst):
    # Art. 13 pkt 7 i art. 30 ust. 1 pkt 5a PIT: powołanie członka zarządu z kwotą 200 zł idzie ryczałtem 12 %.
    # Ręcznie: 200 zł × 12 % = 24 zł, KUP 0.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZARZAD, rodzaj="powolanie", naleznosc_umowy_tekst="200,00")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="200",
    ).id
    ryczalt, zaliczka = conn.execute(
        "SELECT ryczalt_zlecenia, zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert ryczalt == 1
    assert Decimal(str(zaliczka)) == Decimal("24")


def test_naleznosc_dla_umowy_o_prace_odmawia_bez_slowa_wylacznie(tmp_path, conn, kontekst):
    # Kwota należności dotyczy zlecenia, dzieła i powołania. Odmowa dla umowy o pracę wymienia te rodzaje, bez „wyłącznie”.
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="powołania") as blad:
        _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", naleznosc_umowy_tekst="200,00")
    assert "wyłącznie" not in str(blad.value)
    assert blad.value.kod == "place.naleznosc"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()[0] == 0


def _zasilek_313_listopad(conn, umowa_id: int) -> None:
    """Zasiłek płatnika 3000,00 zł za 11.2026, wpisany jak w test_place_zasilek_dwie_listy."""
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


def _umowa_o_prace_z_zasilkiem(cfg, conn, kontekst) -> int:
    """Umowa o pracę z zasiłkiem płatnika za 11.2026. Program nie wpisuje zasiłku umowie innej niż o pracę
    (`place zasilek-zus dodaj` odmawia), więc zasiłek przy zleceniu powstaje tylko przez zmianę rodzaju umowy, na której
    już jest."""
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    _zasilek_313_listopad(conn, umowa)
    return umowa


def _skoryguj_na_zlecenie_z_kwota_200(cfg, conn, kontekst, umowa_id: int) -> None:
    """Umowa zmienia rodzaj na zlecenie z kwotą należności 200,00 zł (w progu z rejestru)."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_umowy_tekst="200,00",
    )


def test_zasilek_z_ryczaltem_zatwierdzenie_odmawia_bez_rady_ponownego_dodania(tmp_path, conn, kontekst):
    """Pozycja dodana, gdy umowa jest o pracę: gotówka 0, natura 100,00 zł, zasiłek 3000,00 zł, skala. Potem umowa
    staje się zleceniem z kwotą 200,00 zł. Ręcznie: przychód pozycji to 100,00 zł (sama natura), próg 200,00 zł
    (art. 30 ust. 1 pkt 5a), kwota mieści się w progu, więc predykat daje ryczałt 12 %. Zapis na skali się nie zgadza,
    ale ponowne dodanie z zasiłkiem i ryczałtem odmawia, więc zatwierdzenie nie radzi „dodaj ponownie”. Lista zostaje
    robocza, a pozycja bez zmian."""
    cfg = _cfg(tmp_path)
    umowa = _umowa_o_prace_z_zasilkiem(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="0", natura_tekst="100"
    )
    _skoryguj_na_zlecenie_z_kwota_200(cfg, conn, kontekst, umowa)

    with pytest.raises(NieprawidloweDaneError, match="poza programem") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.ryczalt"
    komunikat = str(blad.value)
    assert "nie rozlicza w jednej pozycji zasiłku płatnika" in komunikat
    assert "dodaj ponownie" not in komunikat
    assert "pozycja-usun" not in komunikat
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "roboczy"
    assert conn.execute(
        "SELECT ryczalt_zlecenia FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista,)
    ).fetchone()[0] == 0


def test_zasilek_z_ryczaltem_przy_dodaniu_mowi_o_rozliczeniu_poza_programem(tmp_path, conn, kontekst):
    """Umowa o pracę z zasiłkiem 3000,00 zł zmienia się w zlecenie z kwotą 200,00 zł, a potem dodaje się pozycja
    z gotówką 0 i naturą 100,00 zł. Ręcznie: przychód 100,00 zł w progu 200,00 zł to ryczałt 12 %, a zasiłek nie
    łączy się z nim w jednej pozycji. Odmowa mówi, że program tego nie rozlicza i że osobę trzeba rozliczyć poza
    programem; lista nie dostaje pozycji."""
    cfg = _cfg(tmp_path)
    umowa = _umowa_o_prace_z_zasilkiem(cfg, conn, kontekst)
    _skoryguj_na_zlecenie_z_kwota_200(cfg, conn, kontekst, umowa)
    lista = _lista(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="poza programem") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="0", natura_tekst="100"
        )
    assert blad.value.kod == "place.ryczalt"
    assert "dodaj ponownie" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista,)).fetchone()[0] == 0


def test_dwie_umowy_jednej_osoby_ponizej_progu_zatwierdzaja_sie(tmp_path, conn, kontekst):
    """Kontrola dla tej samej osoby i dwóch umów (A do 15.11, B od 16.11), 15 dni każda, brutto 60000 zł: podstawa PIT
    każdej pozycji 60000 − 8226 (13,71 %) − 250 KUP = 51524 zł, razem 103048 zł, poniżej progu 120000 zł. Odmowa tu byłaby błędem."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_a = _umowa(cfg, conn, kontekst, do="2026-11-15")
    umowa_b = _umowa(cfg, conn, kontekst, od="2026-11-16")
    lista_id = _lista(cfg, conn, kontekst)
    for umowa_id in (umowa_a, umowa_b):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="60000",
            dni_przepracowane_tekst="15",
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == "zatwierdzona"


def test_usuniecie_nieobecnosci_nie_przepusci_pozycji_dopisanej_rownolegle(tmp_path, monkeypatch, conn, kontekst):
    """Powód odmowy czytany jest przed blokadą zapisu, więc drugie połączenie może dopisać pozycję tej umowy między
    odczytem a usunięciem nieobecności. Po poprawce usunięcie trzyma blokadę pisarza od odczytu i drugi zapis dostaje
    `database is locked`: pozycji nie ma, więc lista nie zostaje z pozycją bez nieobecności.
    Ręcznie: lista robocza bez pozycji tej umowy, odczyt daje pusty powód, usunięcie idzie; pozycja z drugiego połączenia
    (6000,00) nie wchodzi."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_z_nieobecnosciami(cfg, conn, kontekst)
    nieobecnosc_id = _gotowa_choroba(cfg, conn, kontekst, lista_id, umowa_id).id
    drugie = db.polacz(tmp_path / "test.db", busy_timeout_ms=100)
    bledy: list[str] = []
    oryginal = uslugi_place._powod_usuniecia_nieobecnosci_listy

    def z_rownoleglym_zapisem(polaczenie, nieobecnosc):
        powod = oryginal(polaczenie, nieobecnosc)
        try:
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, drugie, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
            )
        except Exception as blad:  # noqa: BLE001 — błąd drugiego zapisu jest wynikiem tego testu
            bledy.append(str(blad))
        return powod

    monkeypatch.setattr(uslugi_place, "_powod_usuniecia_nieobecnosci_listy", z_rownoleglym_zapisem)
    try:
        uslugi_place.usun_nieobecnosc_listy_plac(cfg, conn, kontekst=kontekst, nieobecnosc_id=nieobecnosc_id)
    finally:
        drugie.close()
    assert any("database is locked" in blad for blad in bledy)
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)).fetchone()[0] == 0


def test_zatwierdzenie_nie_przepusci_pozycji_dopisanej_rownolegle(tmp_path, monkeypatch, conn, kontekst):
    """Pozycje i sprawdzenia zatwierdzenia czytane są przed zapisem statusu, więc drugie połączenie może dopisać pozycję
    między sprawdzeniem a zmianą statusu. Taka pozycja weszłaby do zatwierdzonej listy bez kontroli i bez kodu tytułu.
    Po poprawce zatwierdzenie trzyma blokadę pisarza od pierwszego odczytu, więc zapis drugiego połączenia dostaje
    `database is locked` i na zatwierdzonej liście zostaje tylko pozycja sprawdzona.
    Ręcznie: dwie umowy tej samej osoby, A do 15.11 i B od 16.11, każda z 15 dniami i 6000,00 zł; suma 12000 zł, poniżej progu."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_a = _umowa(cfg, conn, kontekst, do="2026-11-15")
    umowa_b = _umowa(cfg, conn, kontekst, od="2026-11-16")
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_a, brutto_tekst="6000,00",
        dni_przepracowane_tekst="15",
    )
    drugie = db.polacz(tmp_path / "test.db", busy_timeout_ms=100)
    bledy: list[str] = []
    oryginal = uslugi_place._sprawdz_inna_robocza_tej_osoby

    def z_rownoleglym_zapisem(polaczenie, lista):
        oryginal(polaczenie, lista)
        try:
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, drugie, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_b, brutto_tekst="6000,00",
                dni_przepracowane_tekst="15",
            )
        except Exception as blad:  # noqa: BLE001 — błąd drugiego zapisu jest wynikiem tego testu
            bledy.append(str(blad))

    monkeypatch.setattr(uslugi_place, "_sprawdz_inna_robocza_tej_osoby", z_rownoleglym_zapisem)
    try:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    finally:
        drugie.close()
    assert any("database is locked" in blad for blad in bledy)
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)).fetchone()[0] == 1
