"""Księgowanie listy płac w dwóch torach (`uslugi.place.zaksieguj_liste_plac`).

Liczby policzone ręcznie (przepis w komentarzu każdej stałej):

- stopa wypadkowa 1,67% (art. 28 ust. 1 ustawy wypadkowej, płatnik do 9 osób);
- składki i zaliczki z `place/obliczenia.py`, których jednostkowe wyliczenia
  trzyma `test_place_obliczenia.py`; tu sprawdzamy skutki: wiersze i dekret.

Pracownik 6000,00 (umowa o pracę, PIT-2, KUP 250):
  społeczne ubezpieczonego 585,60 + 90,00 + 147,00 = 822,60;
  zdrowotna 9% z (6000 − 822,60) = 5177,40 → 465,97;
  podstawa PIT (5177,40 − 250) = 4927 zł; zaliczka 12% z 4927 = 591,24 − 300 (PIT-2) = 291,24 → 291;
  netto 6000 − 822,60 − 465,97 − 291 = 4420,43;
  płatnik: E 585,60, R 390,00 (6,5%), W 100,20, FP+FS 147,00, FGŚP 6,00 = 1228,80.

Zlecenie 3000,00 (bez chorobowego, bez PIT-2, KUP 20%):
  społeczne 292,80 + 45,00 = 337,80; zdrowotna 9% z 2662,20 → 239,60;
  KUP 20% z 2662,20 = 532,44; podstawa PIT 2129,76 → 2130; zaliczka 12% = 255,60 → 256;
  netto 3000 − 337,80 − 239,60 − 256 = 2166,60;
  płatnik: E 292,80, R 195,00, W 50,10, FP+FS 0 (poniżej minimalnego), FGŚP 3,00 = 540,90.

Dekret spółki (Wn = Ma):
  Wn 404 = 9000,00; Wn 405 = 1228,80 + 540,90 = 1769,70;
  Ma 230 = 4420,43 + 2166,60 = 6587,03;
  Ma 225 = (822,60 + 337,80) + (465,97 + 239,60) + 1769,70 = 3635,67;
  Ma 224 = 291 + 256 = 547,00.
  Suma Wn = 10769,70 = suma Ma (6587,03 + 3635,67 + 547,00).

Lista mieszana (pracownik 6000,00 za 2026-11, wypłata 2026-12-10; zleceniobiorca 3000,00
z datą rachunku 2026-12-03, a zatwierdzenie listy 2026-12-09):
  wpis pracowniczy: data 2026-11-30 (art. 22 ust. 6ba), kol. 14 = 6000,00;
  wpis zleceniowy: data 2026-12-03 (art. 22 ust. 6b, dowód = rachunek), kol. 14 = 3000,00.

Dane fikcyjne: PESEL-e z poprawną cyfrą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KpirError, KsiegiError, NieprawidloweDaneError
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.place import lista as place_lista
from eliczydlo.place import obliczenia
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, potwierdz_stawke_cit_testowo

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna
PESEL_DRUGI_ZLECENIUSZ = "01231500345"  # 2001-03-15, fikcyjny, druga osoba na zleceniu

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_MIESIAC = "2026-11"
#: Dzień zatwierdzenia listy w testach: dowód dla zlecenia i zarządu (art. 22 ust. 6b).
_DZIS = date(2026, 12, 9)


def _godziny_zlecenia(conn, umowa_id: int, brutto_tekst: str) -> str | None:
    """Godziny pozycji zlecenia w teście: brutto // 40, czyli stawka 40 zł za godzinę (powyżej
    minimum 31,40 zł z 2026 r. i 32,30 zł z 2027 r.). Dla umowy innej niż zlecenie None."""
    rodzaj = conn.execute("SELECT rodzaj FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    if rodzaj != "umowa_zlecenia":
        return None
    return str(int(Decimal(brutto_tekst.replace(",", ".")) // 40))


def _cfg_jdg(tmp_path: Path) -> Konfiguracja:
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
    cfg = _cfg_jdg(tmp_path)
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=_START, wartosc=Decimal("0")
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont, założona procedurą
    startu (jak w `test_uslugi_zamkniecie_okresu`, bo zamknięcie okresu tego wymaga)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    # Bez polityki rachunkowości `zamknij_okres` odmawia (program nie zgaduje wariantu).
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    yield cfg, conn
    conn.close()


def _umowa(cfg, conn, *, pesel, rodzaj, kod, kup, pit2, wynagradzany=True,
           ppk="nie_uczestniczy", naleznosc_umowy_tekst: str | None = None) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=wynagradzany,
        kod_tytulu=kod,
        kup=kup,
        pit2=pit2,
        ppk=ppk,
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1" if rodzaj == "umowa_o_prace" else None,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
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


def _lista_zatwierdzona(
    cfg,
    conn,
    pozycje: list[tuple[int, str]],
    *,
    data_wyplaty: str,
    rachunki: dict[int, str] | None = None,
    miesiac: str = _MIESIAC,
) -> int:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst="11/2026",
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst_testowy("pozycja"),
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=brutto,
            godziny_tekst=_godziny_zlecenia(conn, umowa_id, brutto),
            data_rachunku_tekst=(rachunki or {}).get(umowa_id),
        )
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=_DZIS
    )
    return lista_id


def _zaksieguj(cfg, conn, lista_id: int) -> None:
    uslugi_place.zaksieguj_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("księgowanie"), lista_id=lista_id
    )


def _wpisy_kpir(conn) -> list[sqlite3.Row]:
    """Wpisy listy płac w KPiR. Remanent początkowy też jest wpisem `kpir_wpis`
    (zrodlo_typ 'remanent_poczatkowy'), więc filtr zostaje przy `dowod_wewnetrzny`."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT id, rok, miesiac, data_zdarzenia, kol14_wynagrodzenia, kol15_pozostale_wydatki, "
        "kol16_razem_wydatki, zrodlo_typ, zrodlo_id FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchall()


def _liczba_dekretow(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]


def _obroty_dekretu(conn, dekret_id: int) -> dict[tuple[str, str], int]:
    """Suma grosze po (konto, strona) dla dekretu."""
    wiersze = conn.execute(
        "SELECT konto_numer, strona, SUM(kwota_grosze) FROM zapis WHERE dekret_id = ? "
        "GROUP BY konto_numer, strona",
        (dekret_id,),
    ).fetchall()
    return {(konto, strona): int(suma) for konto, strona, suma in wiersze}


# --- JDG: tor KPiR -----------------------------------------------------------


def test_jdg_pracownik_w_terminie_wpis_kpir_w_miesiacu_naleznosci(jdg):
    """Art. 22 ust. 6ba u.p.d.o.f. (t.j. Dz.U. 2026 poz. 592): koszt wynagrodzenia
    powstaje w miesiącu, za który należność jest, pod warunkiem wypłaty w terminie
    z prawa pracy. KP art. 85 § 2 (t.j. Dz.U. 2026 poz. 1245): wypłata „nie później
    jednak niż w ciągu pierwszych 10 dni następnego miesiąca kalendarzowego”.
    Wypłata 2026-12-10 mieści się w terminie, więc wpis idzie do 2026-11 (nie do 2026-12).
    Kol. 14 = 6000,00; kol. 15 = 0; kol. 16 = 6000,00 (kol. 16 = 14 + 15)."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert (wpis["rok"], wpis["miesiac"]) == (2026, _MIESIAC)
    assert wpis["data_zdarzenia"] == "2026-11-30"
    assert Decimal(wpis["kol14_wynagrodzenia"]) == Decimal("6000")
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("0")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("6000")
    assert (wpis["zrodlo_typ"], wpis["zrodlo_id"]) == ("dowod_wewnetrzny", lista_id)
    powiazanie = conn.execute(
        "SELECT kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id "
        "FROM lista_plac WHERE id = ?",
        (lista_id,),
    ).fetchone()
    assert tuple(powiazanie) == (wpis["id"], None, None)


def test_jdg_wyplata_po_terminie_idzie_na_miesiac_wyplaty(jdg):
    """Wypłata 2026-12-11 jest po 10. dniu: art. 22 ust. 6ba u.p.d.o.f. nie daje kosztu
    w miesiącu należności. Koszt powstaje w miesiącu wypłaty (art. 23 ust. 1 pkt 55),
    więc wpis kol. 14 idzie na 2026-12 z datą wypłaty, a nie na 2026-11."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-11")

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert (wpis["rok"], wpis["miesiac"]) == (2026, "2026-12")
    assert wpis["data_zdarzenia"] == "2026-12-11"
    assert Decimal(wpis["kol14_wynagrodzenia"]) == Decimal("6000")
    assert (wpis["zrodlo_typ"], wpis["zrodlo_id"]) == ("dowod_wewnetrzny", lista_id)


def test_jdg_zlecenie_wpis_kpir_w_dniu_dowodu_niezaleznie_od_wyplaty(jdg):
    """Zlecenie nie jest przychodem ze stosunku pracy (art. 12 ust. 1) ani członkostwem
    w spółdzielni (art. 12 ust. 6), więc nie wchodzi do art. 22 ust. 6ba. Działa ust. 6b:
    koszt w dniu „wystawienia faktury (rachunku) lub innego dowodu stanowiącego
    podstawę do zaksięgowania (ujęcia) kosztu”. Lista nie ma daty rachunku, więc
    dowodem jest zatwierdzenie listy (2026-12-09). Wypłata 2026-12-11 nie ma tu
    znaczenia, bo termin z ust. 6ba dotyczy pracownika.
    Wpis: miesiąc i data dowodu 2026-12-09, kol. 14 = 3000,00, kol. 16 = 3000,00."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "3000,00")], data_wyplaty="2026-12-11")

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert (wpis["rok"], wpis["miesiac"]) == (2026, "2026-12")
    assert wpis["data_zdarzenia"] == "2026-12-09"
    assert Decimal(wpis["kol14_wynagrodzenia"]) == Decimal("3000")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("3000")
    assert conn.execute(
        "SELECT zatwierdzono_dnia FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0] == "2026-12-09"


def test_jdg_zlecenie_w_zamknietym_miesiacu_dowodu_to_odmowa(jdg):
    """Dzień dowodu wyznacza miesiąc wpisu, więc to on musi być otwarty."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "3000,00")], data_wyplaty="2026-12-11")
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
        "VALUES (?, ?, ?)",
        ("2026-12", "przychod=0;koszty=0", None),
    )

    with pytest.raises(NieprawidloweDaneError, match="zamknięty"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


def test_jdg_zlecenie_z_rachunkiem_dowodem_jest_rachunek(jdg):
    """Art. 22 ust. 6b u.p.d.o.f.: koszt w dniu „wystawienia faktury (rachunku) lub innego
    dowodu”. Rachunek 2026-12-03 jest dowodem, więc wpis idzie na 2026-12-03, a nie na
    dzień zatwierdzenia (2026-12-09). Kol. 14 = 3000,00; wiązanie w kolumnie zleceń."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(umowa, "3000,00")], data_wyplaty="2026-12-11",
        rachunki={umowa: "2026-12-03"},
    )

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert (wpis["rok"], wpis["miesiac"]) == (2026, "2026-12")
    assert wpis["data_zdarzenia"] == "2026-12-03"
    assert Decimal(wpis["kol14_wynagrodzenia"]) == Decimal("3000")
    assert tuple(conn.execute(
        "SELECT kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id "
        "FROM lista_plac WHERE id = ?", (lista_id,),
    ).fetchone()) == (None, wpis["id"], None)


def test_jdg_zlecenie_wyplacone_w_nastepnym_miesiacu_idzie_na_miesiac_wyplaty(jdg):
    """Zlecenie za grudzień 2026 z rachunkiem 2026-12-29 i wypłatą 2027-01-10. Dowód wypada w
    grudniu, ale koszt zlecenia nie wchodzi do KPiR przed wypłatą: art. 23 ust. 1 pkt 55 PIT
    (wypłata po miesiącu dowodu przesuwa koszt na miesiąc wypłaty). Wpis: 2027-01, data
    2027-01-10, kol. 14 = 3000,00; w 2026-12 nie ma nic. Remanent 2027 ustawiony w teście,
    bo wpis w roku 2027 go wymaga."""
    cfg, conn = jdg
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    umowa = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(umowa, "3000,00")], data_wyplaty="2027-01-10", miesiac="2026-12",
        rachunki={umowa: "2026-12-29"},
    )

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert (wpis["rok"], wpis["miesiac"]) == (2027, "2027-01")
    assert wpis["data_zdarzenia"] == "2027-01-10"
    assert Decimal(wpis["kol14_wynagrodzenia"]) == Decimal("3000")
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE miesiac = '2026-12' AND zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchone()[0] == 0


def test_jdg_lista_mieszana_dwa_wpisy_kpir(jdg):
    """Art. 22 ust. 6ba (pracownik, miesiąc należności, wypłata 2026-12-10 w terminie) i ust. 6b
    (zleceniobiorca, dowód = rachunek 2026-12-03). Dwa wpisy KPiR, każdy z własnym wiązaniem:
    pracowniczy 2026-11-30 kol. 14 = 6000,00; zleceniowy 2026-12-03 kol. 14 = 3000,00."""
    cfg, conn = jdg
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10", rachunki={zleceniobiorca: "2026-12-03"},
    )

    _zaksieguj(cfg, conn, lista_id)

    wpisy = {wpis["miesiac"]: wpis for wpis in _wpisy_kpir(conn)}
    assert sorted(wpisy) == ["2026-11", "2026-12"]
    praca, zlecenie = wpisy["2026-11"], wpisy["2026-12"]
    assert praca["data_zdarzenia"] == "2026-11-30"
    assert Decimal(praca["kol14_wynagrodzenia"]) == Decimal("6000")
    assert zlecenie["data_zdarzenia"] == "2026-12-03"
    assert Decimal(zlecenie["kol14_wynagrodzenia"]) == Decimal("3000")
    for wpis in (praca, zlecenie):
        assert (wpis["zrodlo_typ"], wpis["zrodlo_id"]) == ("dowod_wewnetrzny", lista_id)
    assert tuple(conn.execute(
        "SELECT kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id "
        "FROM lista_plac WHERE id = ?", (lista_id,),
    ).fetchone()) == (praca["id"], zlecenie["id"], None)


def test_jdg_lista_mieszana_bez_rachunku_dowodem_zatwierdzenie(jdg):
    """Bez daty rachunku dowód zleceń to dzień zatwierdzenia (2026-12-09, art. 22 ust. 6b),
    tak jak w liście bez rachunku. Wpis pracowniczy zostaje w 2026-11."""
    cfg, conn = jdg
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10",
    )

    _zaksieguj(cfg, conn, lista_id)

    wpisy = {wpis["miesiac"]: wpis for wpis in _wpisy_kpir(conn)}
    assert wpisy["2026-11"]["data_zdarzenia"] == "2026-11-30"
    assert wpisy["2026-12"]["data_zdarzenia"] == "2026-12-09"


def test_jdg_lista_mieszana_pracownik_po_terminie_dwa_wpisy_w_miesiacach_kosztu(jdg):
    """Wypłata pracownika 2026-12-11 jest po terminie: jego kol. 14 idzie na 2026-12 z datą
    wypłaty. Zlecenie ma swój dowód (rachunek 2026-12-03) i też wypada w grudniu."""
    cfg, conn = jdg
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-11", rachunki={zleceniobiorca: "2026-12-03"},
    )

    _zaksieguj(cfg, conn, lista_id)

    wpisy = {wpis["data_zdarzenia"]: wpis for wpis in _wpisy_kpir(conn)}
    assert set(wpisy) == {"2026-12-11", "2026-12-03"}
    assert (wpisy["2026-12-11"]["rok"], wpisy["2026-12-11"]["miesiac"]) == (2026, "2026-12")
    assert Decimal(wpisy["2026-12-11"]["kol14_wynagrodzenia"]) == Decimal("6000")
    assert Decimal(wpisy["2026-12-03"]["kol14_wynagrodzenia"]) == Decimal("3000")


def test_jdg_lista_mieszana_zamkniety_miesiac_zlecenia_odmawia_obu_wpisow(jdg):
    """Miesiąc 2026-12 (dowód zlecenia) jest zamknięty, 2026-11 (pracownik) otwarty.
    Odmowa przed zapisem: żaden z dwóch wpisów nie powstaje."""
    cfg, conn = jdg
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10", rachunki={zleceniobiorca: "2026-12-03"},
    )
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
        "VALUES (?, ?, ?)",
        ("2026-12", "przychod=0;koszty=0", None),
    )

    with pytest.raises(NieprawidloweDaneError, match="zamknięty"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


def test_jdg_rachunki_zlecen_rozne_to_odmowa(jdg):
    """Jeden wpis KPiR wiąże jedną datę dowódu: dwa rachunki z różnych dni to odmowa."""
    cfg, conn = jdg
    pierwszy = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    drugi = _umowa(cfg, conn, pesel=PESEL_DRUGI_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False, naleznosc_umowy_tekst="1500,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pierwszy, "3000,00"), (drugi, "1500,00")],
        data_wyplaty="2026-12-11",
        rachunki={pierwszy: "2026-12-03", drugi: "2026-12-04"},
    )

    with pytest.raises(NieprawidloweDaneError, match="różne daty rachunku"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


def test_jdg_rachunek_tylko_na_czesci_zlecen_to_odmowa(jdg):
    """Rachunek na jednej z dwóch pozycji zleceń to odmowa: drugi wpis nie ma dowodu."""
    cfg, conn = jdg
    pierwszy = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                      kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    drugi = _umowa(cfg, conn, pesel=PESEL_DRUGI_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False, naleznosc_umowy_tekst="1500,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pierwszy, "3000,00"), (drugi, "1500,00")],
        data_wyplaty="2026-12-11", rachunki={pierwszy: "2026-12-03"},
    )

    with pytest.raises(NieprawidloweDaneError, match="a część nie"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


def test_rachunek_przy_wynagrodzeniu_pracownika_to_odmowa_przy_dodawaniu(jdg):
    """Pracownik nie ma rachunku: odmowa przy dopisywaniu pozycji, lista pozostaje pusta."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("lista"), miesiac_tekst=_MIESIAC,
        data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026",
    )

    with pytest.raises(NieprawidloweDaneError, match="nie ma rachunku"):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista_id,
            umowa_id=umowa, brutto_tekst="6000,00", godziny_tekst=_godziny_zlecenia(conn, umowa, "6000,00"), data_rachunku_tekst="2026-12-03",
        )
    assert uslugi_place.pozycje_listy_plac(conn, lista_id) == []


def test_jdg_zamkniety_miesiac_to_odmowa_bez_wpisu(jdg):
    """Zamknięcie miesiąca JDG to wiersz `zamkniecie_miesiaca` (ten sam predykat,
    który czyta `uslugi.zamkniecie_okresu`). Lista za zamknięty miesiąc nie trafia do KPiR."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
        "VALUES (?, ?, ?)",
        (_MIESIAC, "przychod=0;koszty=0", None),
    )

    with pytest.raises(NieprawidloweDaneError, match="zamknięty"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


def test_jdg_ponowne_zaksieguj_to_odmowa_bez_duplikatu(jdg):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    _zaksieguj(cfg, conn, lista_id)

    with pytest.raises(NieprawidloweDaneError, match="już zaksięgowana"):
        _zaksieguj(cfg, conn, lista_id)
    assert len(_wpisy_kpir(conn)) == 1


def test_robocza_lista_nie_jest_ksiegowana(jdg):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=_MIESIAC,
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista_id,
        umowa_id=umowa, brutto_tekst="6000,00", godziny_tekst=_godziny_zlecenia(conn, umowa, "6000,00"),
    )

    with pytest.raises(NieprawidloweDaneError, match="robocza"):
        _zaksieguj(cfg, conn, lista_id)
    assert _wpisy_kpir(conn) == []


# --- spółka: tor ksiąg -------------------------------------------------------


def test_spolka_dekret_wn_rowne_ma_i_kwoty_z_przepisu(spolka):
    """Pracownik (6000,00) i zleceniobiorca (3000,00), liczby w nagłówku modułu.
    Dekret z datą końca miesiąca należności (2026-11-30), konta z planu kont
    (404, 405, 230, 225, 224). Każdy skład przeliczony ręcznie."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10",
    )

    _zaksieguj(cfg, conn, lista_id)

    dekret_id = conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0]
    assert dekret_id is not None
    dekret = conn.execute(
        "SELECT data_operacji, status FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone()
    assert tuple(dekret) == ("2026-11-30", "zatwierdzony")
    obroty = _obroty_dekretu(conn, dekret_id)
    assert obroty == {
        ("404", "Wn"): 900000,   # 9000,00 brutto
        ("405", "Wn"): 176970,   # 1769,70 składki płatnika
        ("230", "Ma"): 658703,   # 6587,03 netto
        ("225", "Ma"): 363567,   # 3635,67 ZUS i zdrowotna
        ("224", "Ma"): 54700,    # 547,00 zaliczki
    }
    wn = sum(v for (_, s), v in obroty.items() if s == "Wn")
    ma = sum(v for (_, s), v in obroty.items() if s == "Ma")
    assert wn == ma == 1076970
    assert tuple(conn.execute(
        "SELECT kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id FROM lista_plac WHERE id = ?",
        (lista_id,),
    ).fetchone()) == (None, None)
    assert _wpisy_kpir(conn) == []


def test_fep_wchodzi_do_dekretu_i_do_skladek_platnika_w_spolce(spolka):
    """Pracownik 6000,00 ze znacznikiem FEP od 1.11.2026: składka FEP 1,5 % × 6000 = 90,00 zł (art. 36 ust. 1
    ustawy o emeryturach pomostowych), koszt płatnika i zobowiązanie wobec ZUS. Dekret ma ją w Wn 405 i w Ma 225,
    netto i brutto zostają, a suma składek płatnika (kol. 15 i nkup) ją zawiera. Przed poprawką FEP nie wchodził
    do żadnej z tych sum, więc różnica w dekrecie wynosiła 0,00."""
    cfg, conn = spolka
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst_testowy("fep"), umowa_id=umowa,
        od_dnia_tekst="2026-11-01", podstawa="praca w szczególnych warunkach",
    )
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    pozycja = uslugi_place.pozycje_listy_plac(conn, lista_id)[0]
    assert pozycja.fep == Decimal("90.00")

    bez_fep = replace(pozycja, fep=Decimal("0"))

    def obroty(pozycje):
        suma: dict[tuple[str, str], Decimal] = {}
        for d in uslugi_place._pozycje_dekretu(pozycje):
            suma[(d.konto_numer, d.strona)] = suma.get((d.konto_numer, d.strona), Decimal("0")) + d.kwota
        return suma

    z_fep = obroty([pozycja])
    bez = obroty([bez_fep])
    assert z_fep[("405", "Wn")] - bez[("405", "Wn")] == Decimal("90.00")
    assert z_fep[("225", "Ma")] - bez[("225", "Ma")] == Decimal("90.00")
    assert z_fep[("404", "Wn")] == bez[("404", "Wn")]
    assert z_fep[("230", "Ma")] == bez[("230", "Ma")]

    skladki_bez_fep = (
        pozycja.emerytalne_platnika + pozycja.rentowe_platnika + pozycja.wypadkowe_platnika
        + pozycja.fp_fs + pozycja.fgsp
    )
    assert uslugi_place._skladki_platnika_listy(conn, [uslugi_place.odczytaj_liste_plac(conn, lista_id)]) == (
        skladki_bez_fep + Decimal("90.00")
    )


def test_jdg_wplata_ppk_pracodawcy_idzie_do_kol14_razem_z_brutto(jdg):
    """Wpłata pracodawcy PPK 1,5% × 6000 = 90,00 zł (art. 26 ust. 1 ustawy o PPK) to świadczenie na rzecz
    pracownika: kol. 14 w miesiącu należności 2026-11 wynosi 6000,00 + 90,00 = 6090,00. Wpłata uczestnika
    (120,00 zł) potrącana z wynagrodzenia nie jest kosztem i w kol. 14 się nie pojawia."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                   kod="011000", kup="podstawowe", pit2=True, ppk="uczestniczy")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")

    _zaksieguj(cfg, conn, lista_id)

    wpisy = _wpisy_kpir(conn)
    assert len(wpisy) == 1
    assert Decimal(wpisy[0]["kol14_wynagrodzenia"]) == Decimal("6090")


def test_spolka_dekret_ppk_wplata_pracodawcy_w_405_i_rozrachunek_w_240(spolka):
    """Ten sam przykład co w dekrecie bez PPK, pracownik uczestniczy w PPK. Różnice policzone ręcznie:
    wpłata pracodawcy 1,5% × 6000 = 90,00 zł (art. 26 ust. 1) idzie w Wn 405 i w Ma 240;
    wpłata uczestnika 2% × 6000 = 120,00 zł (art. 27 ust. 1) idzie w Ma 240, a netto spada o tę kwotę;
    wpłata pracodawcy jest przychodem pracownika, więc podstawa zaliczki to 5017 zł zamiast 4927:
    zaliczka 12% × 5017 = 602,04 − 300 = 302,04 → 302 zł zamiast 291 zł (+11,00 zł), netto spada
    o 131,00 zł (120,00 + 11,00). Składki ZUS się nie zmieniają (art. 26 ust. 5)."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True, ppk="uczestniczy")
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10",
    )

    _zaksieguj(cfg, conn, lista_id)

    dekret_id = conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0]
    obroty = _obroty_dekretu(conn, dekret_id)
    # Wpłata PPK pracodawcy idzie na 405 i 240 w miesiącu listy, a jej przychód PPK wejdzie do zaliczki
    # w miesiącu przekazania. Dlatego zaliczka tej listy jest bez 1100 zł, a netto (230) o tyle wyższe.
    assert obroty == {
        ("404", "Wn"): 900000,
        ("405", "Wn"): 176970 + 9000,
        ("240", "Ma"): 21000,
        ("230", "Ma"): 658703 - 13100 + 1100,
        ("225", "Ma"): 363567,
        ("224", "Ma"): 54700,
    }
    wn = sum(v for (_, s), v in obroty.items() if s == "Wn")
    ma = sum(v for (_, s), v in obroty.items() if s == "Ma")
    assert wn == ma == 1085970


def test_spolka_termin_wplat_ppk_za_wyplate_w_terminarzu(spolka):
    """Wypłata 10.12.2026 (należność listopad): wpłaty PPK do 15.01.2027, piątek, bez przesunięcia."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True, ppk="uczestniczy")
    _stopa(cfg, conn)
    _lista_zatwierdzona(cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2026-12-10")

    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 9))
    wplaty = [t for t in terminy if t.opis.startswith("Wpłaty PPK")]
    assert [(t.data, t.data_ustawowa) for t in wplaty] == [(date(2027, 1, 15), date(2027, 1, 15))]


def test_spolka_wyplata_w_nastepnym_roku_koszt_idzie_do_k6_z_rokiem_ujecia(spolka):
    """Wynagrodzenie pracownika za listopad 2026 (6000,00 zł) wypłacone 15.01.2027, czyli po terminie z art. 85 § 2 KP.
    Dekret i nkup są z 30.11.2026, czyli w okresie 2026. Koszt wypłacony w 2027 jest ujęty w księgach roku 2026, więc to
    koszt lat ubiegłych: rok ujęcia 2026 (K_6). Nkup nie jest kosztem i roku ujęcia nie ma. Kwoty to brutto pozycji."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2027-01-15")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2027"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    _zaksieguj(cfg, conn, lista_id)

    wiersze = conn.execute(
        "SELECT rodzaj, kwota_grosze, data_ujecia, rok_ujecia_w_ksiegach FROM roznica_podatkowa "
        "WHERE rodzaj IN ('nkup', 'koszt_podatkowy_spoza_ksiag') ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [
        ("nkup", 600000, "2026-11-30", None),
        ("koszt_podatkowy_spoza_ksiag", 600000, "2027-01-15", 2026),
    ]


def test_spolka_ponowne_zaksieguj_to_odmowa_bez_duplikatu(spolka):
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2026-12-10")
    _zaksieguj(cfg, conn, lista_id)
    liczba = _liczba_dekretow(conn)

    with pytest.raises(NieprawidloweDaneError, match="już zaksięgowana"):
        _zaksieguj(cfg, conn, lista_id)
    assert _liczba_dekretow(conn) == liczba


def test_spolka_storno_dekretu_listy_odpina_liste_i_pozwala_zaksiegowac_ponownie(spolka):
    """Storno dekretu listy z klienta (`uslugi.ksiegi.stornuj_dekret`) zdejmuje koszt z ksiąg i
    odpina dekret od listy. Obroty storna to ręcznie odwrócone obroty dekretu z
    `test_spolka_dekret_wn_rowne_ma_i_kwoty_z_przepisu`: 404 Wn 9000,00 daje −9000,00, a 405 Wn
    1769,70 daje −1769,70 i tak dalej. Lista wraca do niezaksięgowanej, więc da się ją zaksięgować
    ponownie. Przed poprawką dekret zostawał na liście i ponowne księgowanie było odmową."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    zleceniobiorca = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                            kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00"), (zleceniobiorca, "3000,00")],
        data_wyplaty="2026-12-10",
    )
    _zaksieguj(cfg, conn, lista_id)
    dekret_id = conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0]

    storno_id = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno listy"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 15),
        opis="Storno listy płac",
    )

    assert _obroty_dekretu(conn, storno_id) == {
        ("404", "Wn"): -900000,
        ("405", "Wn"): -176970,
        ("230", "Ma"): -658703,
        ("225", "Ma"): -363567,
        ("224", "Ma"): -54700,
    }
    assert conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0] is None

    _zaksieguj(cfg, conn, lista_id)
    assert conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0] is not None


def _roznice_wyplaty_po_terminie(conn) -> list[tuple]:
    """Wiersze `roznica_podatkowa` z podstawą wypłaty po terminie, po dacie ujęcia."""
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT rodzaj, kwota_grosze, data_ujecia, rok_ujecia_w_ksiegach FROM roznica_podatkowa "
            "WHERE podstawa_prawna = ? ORDER BY data_ujecia, rodzaj",
            (ksiegi_model.PODSTAWA_POZNEJ_WYPLATY,),
        ).fetchall()
    ]


def test_spolka_storno_listy_po_terminie_zdejmuje_roznice_i_ponowne_ksiegowanie_daje_je_raz(spolka):
    """Lista za grudzień 2026 wypłacona 15.01.2027, czyli po terminie. Liczby: nkup 6000,00 zł w okresie 2026
    (dzień 30.12.2026) i koszt spoza ksiąg 6000,00 zł w okresie 2027 (dzień 15.01.2027) z rokiem ujęcia 2026,
    bo koszt lat ubiegłych. Storno zdejmuje obie różnice, a ponowne zaksięgowanie daje je raz. Bez poprawki
    storno zostawia je w `roznica_podatkowa`, więc po ponownym zaksięgowaniu są dwa nkup i dwa koszty: test czerwony."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2027-01-15", miesiac="2026-12"
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2027"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    _zaksieguj(cfg, conn, lista_id)
    oczekiwane = [
        ("nkup", 600000, "2026-12-31", None),
        ("koszt_podatkowy_spoza_ksiag", 600000, "2027-01-15", 2026),
    ]
    assert _roznice_wyplaty_po_terminie(conn) == oczekiwane
    dekret_id = conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno listy"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 31),
        opis="Storno listy za grudzień",
    )
    assert _roznice_wyplaty_po_terminie(conn) == []

    _zaksieguj(cfg, conn, lista_id)
    assert _roznice_wyplaty_po_terminie(conn) == oczekiwane


def test_spolka_storno_listy_z_roznica_w_zamknietym_okresie_odmawia_bez_zapisu(spolka):
    """Ta sama lista. Okresy 2026 i 2027 są zamknięte (2027 można zamknąć dopiero po 2026). Storno odmawia
    kodem `ksiegi.roznica_zamknietego_okresu` przed każdym zapisem: dekret zostaje zatwierdzony, lista zostaje zaksięgowana,
    a różnice nie znikają. Bez odmowy przed zapisem storno trafiałoby w wyzwalacz w środku transakcji."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(
        cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2027-01-15", miesiac="2026-12"
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2027"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    _zaksieguj(cfg, conn, lista_id)
    dekret_id = conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    okres_2026, okres_2027 = (
        conn.execute("SELECT id FROM okres_obrotowy WHERE data_od = ?", (data,)).fetchone()[0]
        for data in ("2026-01-01", "2027-01-01")
    )
    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_2026)
    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_2027)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno listy"),
            dekret_id=dekret_id,
            data_zaksiegowania=date(2026, 12, 31),
            opis="Storno listy za grudzień",
        )
    assert blad.value.kod == "ksiegi.roznica_zamknietego_okresu"
    assert _roznice_wyplaty_po_terminie(conn) == [
        ("nkup", 600000, "2026-12-31", None),
        ("koszt_podatkowy_spoza_ksiag", 600000, "2027-01-15", 2026),
    ]
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0] == "zatwierdzony"
    assert conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] == dekret_id


def test_spolka_zamkniety_okres_to_odmowa_bez_dekretu(spolka):
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(pracownik, "6000,00")], data_wyplaty="2026-12-10")
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie"), okres_id=okres.id)

    with pytest.raises(NieprawidloweDaneError, match="zamknięty"):
        _zaksieguj(cfg, conn, lista_id)
    assert _liczba_dekretow(conn) == 0
    assert conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()[0] is None


def test_spolka_lista_bez_kwot_do_dekretu_nie_ma_czego_ksiegowac(spolka):
    """Zatwierdzona lista spółki z samym brutto 0: wynagrodzenie, składki, zaliczka i netto wynoszą zero, więc
    dekret nie ma zapisów. Usługa odmawia księgowania przed numerem w dzienniku, lista nie zostaje na stałe
    „nie zaksięgowana”, a okno, strona i CLI pokazują ten sam stan."""
    cfg, conn = spolka
    pracownik = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace",
                       kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    # Lista sprzed reguły z 50460d01f: zerowa pozycja zapisana wprost, bo usługa dziś odmawia zera w pozycji.
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=_MIESIAC,
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    place_lista.wstaw_pozycje(
        conn,
        lista_plac_id=lista_id,
        umowa_id=pracownik,
        kwoty={nazwa: Decimal("0") for nazwa in (*place_lista.KWOTY_POZYCJI, *place_lista.KWOTY_MIESIECZNE)},
        data_rachunku=None,
        godziny=None,
        dni_przepracowane=None,
        podstawa_zaliczki=place_lista.PODSTAWA_REZYDENT,
        stan_zatwierdzonych="",
        rodzaj_umowy="umowa_o_prace",
        # Brutto 0 daje podstawę chorobową 0, tak jak liczy `place.obliczenia` dla tej listy.
        podstawa_chorobowa=Decimal("0"),
        rodzaj_152_154=None,
        ryczalt_zlecenia=False,
    )
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=_DZIS
    )

    stany = {lista.id: stan for lista, stan in uslugi_place.listy_ze_stanem_ksiegowania(cfg, conn)}
    assert stany == {lista_id: "nie ma czego księgować"}
    with pytest.raises(NieprawidloweDaneError, match="nie ma czego księgować"):
        _zaksieguj(cfg, conn, lista_id)
    assert _liczba_dekretow(conn) == 0
    assert conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] is None


def test_jdg_lista_z_dowodem_po_zakonczeniu_dzialalnosci_to_odmowa_bez_wpisu(jdg):
    """Po dniu zakończenia działalności wpis KPiR nie powstaje (kod `kpir.po_zakonczeniu`).
    Dowód zlecenia wypada 2026-12-09, więc zakończenie 2026-11-30 go odcina; przed zapisem."""
    cfg, conn = jdg
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 11, 30)
    umowa = _umowa(cfg, conn, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                   kod="041100", kup="procent20", pit2=False,
                   naleznosc_umowy_tekst="3000,00")
    _stopa(cfg, conn)
    lista_id = _lista_zatwierdzona(cfg, conn, [(umowa, "3000,00")], data_wyplaty="2026-12-11")

    with pytest.raises(KpirError) as blad:
        _zaksieguj(cfg, conn, lista_id)
    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert _wpisy_kpir(conn) == []


def _bez_stawek_fp_fgsp(monkeypatch) -> None:
    """Rok bez ustawy budżetowej: rejestr zwraca FP, FS i FGŚP jako nieznane (`None`), reszta bez zmian."""
    prawdziwe = obliczenia.Stawki.z_rejestru
    monkeypatch.setattr(
        obliczenia.Stawki,
        "z_rejestru",
        staticmethod(lambda na_dzien: replace(prawdziwe(na_dzien), stawka_fp_fs=None, stawka_fgsp=None)),
    )


def _flagi_pozycji(conn, lista_id: int) -> list[tuple]:
    return conn.execute(
        "SELECT skladki_fp_fgsp_nieznane, fp_fs, fgsp, koszt_pracodawcy, netto FROM pozycja_listy_plac "
        "WHERE lista_plac_id = ? ORDER BY id",
        (lista_id,),
    ).fetchall()


def test_brak_stawki_fp_oznacza_pozycje_i_zaksieguj_odmawia_do_przeliczenia(jdg, monkeypatch):
    # Pracownik 6000,00 w 2026-11 przekracza minimum, więc FP, FS i FGŚP są potrzebne. Bez stawek pozycja i tak się
    # zatwierdza z zerem w FP i FGŚP oraz flagą. Po ustawieniu stawek przeliczenie uzupełnia FP i FGŚP: netto zostaje,
    # koszt pracodawcy rośnie o dokładnie te składki, a lista się księguje. Przed przeliczeniem księgowanie odmawia.
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    _bez_stawek_fp_fgsp(monkeypatch)
    lista = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    ((flaga, fp, fgsp, koszt_przed, netto_przed),) = _flagi_pozycji(conn, lista)
    assert flaga == 1
    assert Decimal(fp) == 0 and Decimal(fgsp) == 0

    monkeypatch.undo()
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaksieguj(cfg, conn, lista)
    assert blad.value.kod == "place.brak_stawki_budzetowej"
    assert "przelicz-fp-fgsp" in str(blad.value)
    assert "11/2026" in str(blad.value)

    assert uslugi_place.przelicz_fp_fgsp_listy(
        cfg, conn, kontekst=kontekst_testowy("przeliczenie FP"), lista_id=lista
    ) == 1
    ((flaga, fp, fgsp, koszt, netto),) = _flagi_pozycji(conn, lista)
    assert flaga == 0
    assert Decimal(fp) > 0 and Decimal(fgsp) > 0
    assert Decimal(netto) == Decimal(netto_przed)
    assert Decimal(koszt) == Decimal(koszt_przed) + Decimal(fp) + Decimal(fgsp)
    _zaksieguj(cfg, conn, lista)


def test_druga_pozycja_tej_osoby_w_miesiacu_odmawia_gdy_pierwsza_ma_flage(jdg, monkeypatch):
    # Druga lista tego samego miesiąca dla tej osoby nie liczy FP od sumy z zerem: odmowa podaje numer listy z flagą.
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    _bez_stawek_fp_fgsp(monkeypatch)
    _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    druga = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=_MIESIAC,
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="12/2026",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=druga,
            umowa_id=umowa, brutto_tekst="6000,00",
        )
    assert blad.value.kod == "place.brak_stawki_budzetowej"
    assert "11/2026" in str(blad.value)


def test_przelicz_odmawia_gdy_stawki_nadal_nie_ma_i_nic_nie_zapisuje(jdg, monkeypatch):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    _bez_stawek_fp_fgsp(monkeypatch)
    lista = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    przed = _flagi_pozycji(conn, lista)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.przelicz_fp_fgsp_listy(
            cfg, conn, kontekst=kontekst_testowy("przeliczenie FP"), lista_id=lista
        )
    assert blad.value.kod == "place.brak_stawki_budzetowej"
    assert _flagi_pozycji(conn, lista) == przed


def test_przelicz_fp_fgsp_odmawia_dla_zaksiegowanej_listy(jdg, monkeypatch):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2026-12-10")
    _zaksieguj(cfg, conn, lista)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.przelicz_fp_fgsp_listy(
            cfg, conn, kontekst=kontekst_testowy("przeliczenie FP"), lista_id=lista
        )
    assert blad.value.kod == "place.ksiegowanie"
    assert "11/2026" in str(blad.value)


def _stawki_2026(monkeypatch) -> None:
    """Rejestr zwraca stawki FP+FS 2,45 % i FGŚP 0,10 % na każdy dzień. Dla ścieżki, w której stawki już są znane."""
    prawdziwe = obliczenia.Stawki.z_rejestru
    monkeypatch.setattr(
        obliczenia.Stawki,
        "z_rejestru",
        staticmethod(
            lambda na_dzien: replace(prawdziwe(na_dzien), stawka_fp_fs=Decimal("0.0245"), stawka_fgsp=Decimal("0.001"))
        ),
    )


def _lista_2027_etat_i_zlecenie(cfg, conn, *, numer: str = "01/2027") -> tuple[int, int, int]:
    """Jedna osoba z etatem i zleceniem na jednej roboczej liście za 2027-01, bez stawek na 2027 r."""
    etat = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    zlecenie = _umowa(
        cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_zlecenia", kod="041100", kup="procent20", pit2=False,
        naleznosc_umowy_tekst="2000,00",
    )
    _stopa(cfg, conn)
    lista = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("lista"), miesiac_tekst="2027-01",
        data_wyplaty_tekst="2027-02-10", numer_tekst=numer,
    )
    return lista, etat, zlecenie


def test_druga_pozycja_tej_osoby_z_flaga_z_tej_listy_przechodzi_bez_stawek(jdg):
    # Osoba z etatem 6000,00 i zleceniem 2000,00 na jednej liście za 2027-01, bez stawek FP, FS i FGŚP na ten rok.
    # Pierwsza pozycja dostaje flagę. Druga przechodzi z zerem i flagą, bo flaga pochodzi z tej samej listy, a stawek
    # nadal nie ma; przelicz dopisze składki. Stary kod odmawiał i tu, bo nie rozróżniał listy z flagą.
    cfg, conn = jdg
    lista, etat, zlecenie = _lista_2027_etat_i_zlecenie(cfg, conn)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=etat, brutto_tekst="6000,00",
    )
    assert any("przelicz-fp-fgsp" in uwaga for uwaga in pierwsza.uwagi)

    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=zlecenie, brutto_tekst="2000,00",
        godziny_tekst=_godziny_zlecenia(conn, zlecenie, "2000,00"),
    )

    assert [flaga for flaga, *_ in _flagi_pozycji(conn, lista)] == [1, 1]


def test_druga_pozycja_z_flaga_odmawia_gdy_stawki_na_rok_sa_juz_znane(jdg, monkeypatch):
    # Ta sama lista, ale stawki na 2027 r. są już ustanowione. Dopisanie drugiej pozycji liczyłoby FP od sumy z zerem,
    # więc odmowa zostaje i wskazuje przeliczenie tej listy.
    cfg, conn = jdg
    lista, etat, zlecenie = _lista_2027_etat_i_zlecenie(cfg, conn)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=etat, brutto_tekst="6000,00",
    )
    _stawki_2026(monkeypatch)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=zlecenie,
            brutto_tekst="2000,00", godziny_tekst=_godziny_zlecenia(conn, zlecenie, "2000,00"),
        )
    assert blad.value.kod == "place.brak_stawki_budzetowej"
    assert "przelicz-fp-fgsp" in str(blad.value)
    assert len(_flagi_pozycji(conn, lista)) == 1


def test_przelicz_dwoch_pozycji_tej_osoby_daje_skladki_z_narastajaca_podstawa(jdg, monkeypatch):
    # Ręcznie, stawki 2026 (FP+FS 2,45 %, FGŚP 0,10 %) podstawione na czas przeliczenia.
    # Etat 6000,00: FP 6000 × 0,0245 = 147,00, FGŚP 6000 × 0,001 = 6,00.
    # Zlecenie 2000,00 (drugie na liście): FP (6000 + 2000) × 0,0245 − 147,00 = 49,00, FGŚP 2000 × 0,001 = 2,00.
    # Netto zostaje, koszt pracodawcy rośnie o składki.
    cfg, conn = jdg
    lista, etat, zlecenie = _lista_2027_etat_i_zlecenie(cfg, conn)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=etat, brutto_tekst="6000,00",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista, umowa_id=zlecenie, brutto_tekst="2000,00",
        godziny_tekst=_godziny_zlecenia(conn, zlecenie, "2000,00"),
    )
    netto_przed = [Decimal(n) for (n,) in conn.execute("SELECT netto FROM pozycja_listy_plac ORDER BY id")]
    _stawki_2026(monkeypatch)

    assert uslugi_place.przelicz_fp_fgsp_listy(
        cfg, conn, kontekst=kontekst_testowy("przeliczenie FP"), lista_id=lista
    ) == 2

    wiersze = conn.execute(
        "SELECT fp_fs, fgsp, skladki_fp_fgsp_nieznane, netto FROM pozycja_listy_plac ORDER BY id"
    ).fetchall()
    assert [(Decimal(fp), Decimal(fgsp), flaga) for fp, fgsp, flaga, _ in wiersze] == [
        (Decimal("147.00"), Decimal("6.00"), 0),
        (Decimal("49.00"), Decimal("2.00"), 0),
    ]
    assert [Decimal(netto) for *_, netto in wiersze] == netto_przed


def test_komunikat_wplaty_przy_kol15_nie_odmawia_po_zapisie(jdg, monkeypatch):
    # Wpłata jest już zapisana, kiedy komunikat porównuje ją z kol. 15. Brak składek na liście ma wtedy dać zdanie
    # o zapisie i o przeliczeniu, a nie odmowę, po której użytkownik uzna, że nic się nie zapisało.
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2027-02-10", miesiac="2027-01")
    monkeypatch.setattr(uslugi_place, "_zaksiegowana_kol15_dra", lambda _conn, _okres: Decimal("0"))

    tekst = uslugi_place._komunikat_wplaty_przy_zaksiegowanej_kol15(
        conn, [place_lista.odczytaj_liste(conn, lista)], "2027-01", Decimal("100")
    )

    assert "zapisana" in tekst
    assert "przelicz-fp-fgsp" in tekst


def test_wydruk_listy_z_pozycja_bez_skladek_mowi_o_tym(jdg):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", kod="011000", kup="podstawowe", pit2=True)
    _stopa(cfg, conn)
    lista = _lista_zatwierdzona(cfg, conn, [(umowa, "6000,00")], data_wyplaty="2027-02-10", miesiac="2027-01")

    tekst = uslugi_place.wydruk_listy_plac(cfg, conn, lista)

    assert "nie są policzone" in tekst
    assert "przelicz-fp-fgsp" in tekst
