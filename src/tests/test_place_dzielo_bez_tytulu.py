"""Umowa o dzieło bez tytułu ubezpieczenia na zatwierdzonej liście płac (art. 6 ust. 1 i art. 8 ust. 2a
ustawy o systemie ubezpieczeń społecznych, art. 13 pkt 8, art. 22 ust. 9 pkt 4 ustawy o PIT).

Pozycja takiej umowy nie ma kodu tytułu, więc nie idzie do DRA ani RCA. Idzie do PIT-4R (zaliczka)
i PIT-11 (przychód, KUP, zaliczka).

Rachunek ręczny, dzieło 5000 zł, KUP 20%, bez zwolnienia, wypłata 2027-04-10:
- KUP 20% z 5000 zł = 1000 zł, podstawa 4000 zł, zaliczka 12% × 4000 = 480 zł;
- netto 5000 − 480 = 4520 zł; brak składek ZUS i zdrowotnej.

Dane fikcyjne: PESEL z poprawną sumą kontrolną, nazwiska wymyślone.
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
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_DZIELO = "85010100029"  # 1985-01-01, z poprawną sumą kontrolną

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


def _dzielo(cfg, conn, dzielo_na_rzecz_pracodawcy: bool | None = False) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Ewa",
        nazwisko="Testowa",
        pesel=PESEL_DZIELO,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        naleznosc_umowy_tekst="5000,00",
    )


def _lista(cfg, conn) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst="2027-03",
        data_wyplaty_tekst="2027-04-10",
        numer_tekst="",
    )


def _zatwierdz(cfg, conn, lista_id: int) -> None:
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=date(2027, 4, 1)
    )


def test_dzielo_bez_tytulu_przechodzi_zatwierdzenie_i_nie_trafia_do_dra(jdg, rejestr_2027):
    cfg, conn = jdg
    umowa = _dzielo(cfg, conn)
    lista = _lista(cfg, conn)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zatwierdz(cfg, conn, lista)

    assert uslugi_place.odczytaj_liste_plac(conn, lista).status == "zatwierdzona"
    kod, kup, podstawa_pit, zaliczka = conn.execute(
        "SELECT kod_tytulu, kup, podstawa_pit, zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja,)
    ).fetchone()
    assert kod is None
    # Ręcznie: KUP 20% z 5000 = 1000, podstawa 4000, zaliczka 12% × 4000 = 480.
    assert (Decimal(kup), Decimal(podstawa_pit), Decimal(zaliczka)) == (
        Decimal("1000.00"), Decimal("4000"), Decimal("480"),
    )

    # DRA i RCA: pozycja dzieła nie wchodzi do żadnego zbioru osób ani do sum składek.
    zbiory, fp_fs, fgsp = uslugi_zus._zbierz_osoby(conn, [uslugi_place.odczytaj_liste_plac(conn, lista)])
    assert zbiory == {}
    assert (fp_fs, fgsp) == (Decimal("0"), Decimal("0"))

    # PIT-11: przychód 5000, KUP 1000, zaliczka 480.
    (wiersz,) = place_pit11.pozycje_zatwierdzone_roku(conn, 2027)
    assert wiersz.rodzaj == "umowa_o_dzielo"
    assert (wiersz.brutto, wiersz.kup, wiersz.zaliczka) == (Decimal("5000"), Decimal("1000"), 480)


def test_dzielo_bez_tytulu_koniec_umowy_po_wyplacie_przechodzi(jdg, rejestr_2027):
    """Dzieło bez kodu tytułu nie ma składek do DRA, więc koniec umowy, który wycina miesiąc wypłaty (kwiecień 2027),
    nie jest blokowany. Przy umowie z kodem ta sama zmiana odmawia (`test_place_lista`)."""
    cfg, conn = jdg
    umowa = _dzielo(cfg, conn)
    lista = _lista(cfg, conn)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    )
    _zatwierdz(cfg, conn, lista)

    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst_testowy("koniec"), umowa_id=umowa, obowiazuje_do_tekst="2027-03-31"
    )
    # Usługi ustawiają `row_factory = sqlite3.Row` na wspólnym połączeniu, więc wiersz porównujemy jako krotkę.
    assert tuple(conn.execute("SELECT obowiazuje_do FROM umowa_placowa").fetchone()) == ("2027-03-31",)


def test_dzielo_z_wlasnym_pracodawca_odmawia_przy_zapisie(jdg, rejestr_2027):
    """Osoba z umową o pracę u tego płatnika w tym okresie: dzieło to zatrudnienie (art. 8 ust. 2a),
    więc program go nie zapisuje i nie zgaduje, że jest bez tytułu."""
    cfg, conn = jdg
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Ewa",
        nazwisko="Testowa",
        pesel=PESEL_DZIELO,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dzielo(cfg, conn)
    assert blad.value.kod == "place.dzielo"


def test_dzielo_bez_odpowiedzi_o_pracodawce_nie_zapisuje_umowy(jdg, rejestr_2027):
    """Bez odpowiedzi wykonawcy program nie wie, czy dzieło jest zatrudnieniem dla jego pracodawcy
    (art. 8 ust. 2a), więc umowy nie zapisuje i nie zgaduje."""
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dzielo(cfg, conn, dzielo_na_rzecz_pracodawcy=None)
    assert blad.value.kod == "place.dzielo"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()[0] == 0


def test_odpowiedz_o_dziele_przy_innym_rodzaju_odmawia(jdg, rejestr_2027):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst_testowy("umowa"),
            imie="Ewa",
            nazwisko="Testowa",
            pesel=PESEL_DZIELO,
            rodzaj="umowa_zlecenia",
            obowiazuje_od_tekst="2027-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="041100",
            kup="brak",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            dzielo_na_rzecz_pracodawcy=False,
        )
    assert blad.value.kod == "place.dzielo"


def test_dzielo_na_rzecz_pracodawcy_zapisuje_fakt_i_odmawia_pozycji(jdg, rejestr_2027):
    """„Tak”: program zapisuje odpowiedź, ale dzieło rozlicza pracodawca jako stosunek pracy, więc
    pozycja listy nie powstaje."""
    cfg, conn = jdg
    umowa = _dzielo(cfg, conn, dzielo_na_rzecz_pracodawcy=True)
    lista = _lista(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="stosunek pracy") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
        )
    assert blad.value.kod == "place.dzielo"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_zatwierdzenie_odmawia_gdy_wykonawca_wskaze_pracodawce_po_pozycji(jdg, rejestr_2027):
    """Korekta na „tak” po dopisaniu pozycji przechodzi, ale zatwierdzenie listy odmawia."""
    cfg, conn = jdg
    umowa = _dzielo(cfg, conn, dzielo_na_rzecz_pracodawcy=False)
    lista = _lista(cfg, conn)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    )
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta"),
        umowa_id=umowa,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=True,
        naleznosc_umowy_tekst="5000,00",
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    with pytest.raises(NieprawidloweDaneError, match="stosunek pracy") as blad:
        _zatwierdz(cfg, conn, lista)
    assert blad.value.kod == "place.dzielo"


def test_dzielo_sprzed_migracji_bez_odpowiedzi_odmawia_liste_z_poleceniem(jdg, rejestr_2027):
    """Wiersz sprzed migracji 0219 ma NULL. Lista odmawia i podaje polecenie uzupełnienia; po wpisaniu
    odpowiedzi przez korektę lista zatwierdza się."""
    cfg, conn = jdg
    umowa = _dzielo(cfg, conn, dzielo_na_rzecz_pracodawcy=False)
    lista = _lista(cfg, conn)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    )
    conn.execute("UPDATE umowa_placowa SET dzielo_na_rzecz_pracodawcy = NULL WHERE id = ?", (umowa,))
    with pytest.raises(NieprawidloweDaneError, match="place umowa skoryguj") as blad:
        _zatwierdz(cfg, conn, lista)
    assert blad.value.kod == "place.dzielo"

    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta"),
        umowa_id=umowa,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="5000,00",
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    _zatwierdz(cfg, conn, lista)
    assert uslugi_place.odczytaj_liste_plac(conn, lista).status == "zatwierdzona"
