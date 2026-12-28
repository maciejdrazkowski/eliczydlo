"""Wpłaty składek płatnika (`uslugi.place.zaplac_skladki_platnika`), zaległość DRA,
nkup spółki i kod QR składek płatnika (płace E3c, część 2).

Liczby oczekiwane liczone ręcznie (nagłówek `test_zus_kedu_platnika.py`), nie odczytane
z programu:
- spółka, trzy osoby, lista za 2026-11 wypłacona 2026-12-10, DRA 2026-12:
  IX.02 = 3815,67; składki płatnika (E_p, R_p, W, FP+FS, FGŚP) 1228,80 (pracownica)
  + 540,90 (zlecenie i zarząd) = 1769,70.
- JDG z pracownicą (lista jak wyżej, właściciel 05 10): IX.02 = 4876,67
  (2359,30 właściciel + 2517,37 pracownica); kol. 15 = 1228,80 (składki płatnika
  pracownicy: E 585,60 + R 390,00 + W 100,20 + FP+FS 147,00 + FGŚP 6,00).
- termin DRA 2026-12: spółka 15.01.2027 (art. 47 ust. 1 pkt 3 u.s.u.s.), JDG 20.01.2027
  (pkt 4).

Przepisy (źródło: t.j. Dz.U. 2026 poz. 592 ustawa o PIT, PDF w `/var/tmp/eli-cache`;
t.j. Dz.U. 2026 poz. 554 ustawa o CIT):
- art. 22 ust. 6bb PIT, zdanie pierwsze: „…stanowią koszty uzyskania przychodów w miesiącu,
  za który należności te są należne, pod warunkiem że składki zostaną opłacone w terminie
  wynikającym z odrębnych przepisów”; zdanie drugie: „W przypadku uchybienia temu terminowi
  do składek tych stosuje się art. 23 ust. 1 pkt 55a i ust. 3d.”
- art. 23 ust. 3d PIT: „Przepis ust. 1 pkt 55a stosuje się odpowiednio, z zastrzeżeniem
  ust. 1 pkt 37 oraz art. 22 ust. 6bb, do składek na Fundusz Pracy, Fundusz
  Solidarnościowy oraz Fundusz Gwarantowanych Świadczeń Pracowniczych.” Pkt 55a
  wyłącza z kosztów wyłącznie składki „nieopłacone” do ZUS, więc składka zapłacona po
  terminie przestaje być nieopłacona. Dzień zapłaty jako dzień poniesienia (art. 22 ust. 5c
  w zw. z ust. 6) to wykładnia przyjęta decyzją właściciela z 09.12.2026, nie dosłowna norma.
- art. 15 ust. 4h i art. 16 ust. 1 pkt 57a oraz ust. 7d CIT (t.j. Dz.U. 2026 poz. 554):
  te same zasady dla spółki; nkup z końca miesiąca należności odwraca się w dniu zapłaty,
  która domyka należne po terminie.

Dane fikcyjne: NIP testowy z `tests.conftest`, rachunek składkowy z `test_przelew_qr.py`.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.__main__ import main
from eliczydlo.bank import reguly as bank_reguly
from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.place import lista as place_lista
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import wynagrodzenie_platnika as uslugi_wynagrodzenie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    potwierdz_stawke_cit_testowo,
)
from tests.test_zus_kedu_platnika import (
    PESEL_ZARZAD,
    PESEL_ZLECENIUSZ,
    _anna_zatwierdzona,
    _lista,
    _stopa,
    _trzy_osoby_zatwierdzone,
    _umowa,
    _wlasciciel_jdg,
)
from tests.test_zus_kedu_platnika import _cfg as _cfg_dra
from tests.test_zus_kedu_platnika import _budzet_wakacje_wlasciciela, _ustaw_tryb_wakacji
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_SKLADKI_IX_02 = "3815,67"
_NAZWA_SKROCONA = "PRZYKLAD SP Z O O"
#: Fikcyjny rachunek składkowy (kontrolna poprawna), jak w `test_przelew_qr.py`.
_RACHUNEK_ZUS = "74101000712222111111111100"
_DZIS_PO_TERMINIE_SPOLKI = date(2027, 1, 16)
#: Fikcyjny rachunek własny z poprawną sumą kontrolną, jak w `test_cli_bank_propozycje.py`.
_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026, planem kont i rachunkiem składkowym ZUS."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    with open(wynik.plik_config, "a", encoding="utf-8") as plik:
        plik.write(
            f'\n[zus]\nnazwa_skrocona_platnika = "{_NAZWA_SKROCONA}"\n'
            f'rachunek_skladkowy = "{_RACHUNEK_ZUS}"\n'
        )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    # Wpłaty za DRA 2026-12 wpadają w styczniu 2027 (termin 15.01 / 20.01): dekret
    # takiej wpłaty potrzebuje okresu obrotowego, który ją obejmuje.
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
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


@pytest.fixture
def spolka_z_lista(spolka):
    """Spółka z trzema osobami i zatwierdzoną listą za 2026-11 (wypłata 2026-12-10)."""
    cfg, conn = spolka
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst_testowy("lista płac"))
    return cfg, conn


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg_z_pracownica(tmp_path: Path):
    """JDG z pracownicą (zatwierdzona lista) i właścicielem na pełnym ZUS: DRA 2026-12."""
    cfg = _cfg_dra(tmp_path, forma="jdg")
    # Kod QR składek wymaga numeru rachunku składkowego; `_cfg` go nie zapisuje.
    cfg.dane_surowe["zus"]["rachunek_skladkowy"] = _RACHUNEK_ZUS
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=_START, wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst_testowy("lista płac"))
    yield cfg, conn
    conn.close()


def _godziny_zlecenia(conn, umowa_id: int, brutto_tekst: str) -> str | None:
    """Godziny pozycji zlecenia w teście: brutto // 40, czyli stawka 40 zł za godzinę (powyżej
    minimum 31,40 zł z 2026 r. i 32,30 zł z 2027 r.). Dla umowy innej niż zlecenie None."""
    rodzaj = conn.execute("SELECT rodzaj FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    if rodzaj != "umowa_zlecenia":
        return None
    return str(int(Decimal(brutto_tekst.replace(",", ".")) // 40))


def _zaplac(cfg, conn, *, data_tekst: str, kwota_tekst: str) -> uslugi_place.WynikWplatyPlatnika:
    return uslugi_place.zaplac_skladki_platnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("wpłata składek"),
        okres="2026-12",
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
    )


def _liczba(conn, zapytanie: str) -> int:
    return conn.execute(zapytanie).fetchone()[0]


def test_wplata_skladek_spolki_zamyka_wn_225_i_ma_130(spolka):
    """Skutek: wiersz wpłaty z rodzajem i dekretem, a dekret zbilansowany: Wn 225 = Ma 130 = 3815,67."""
    cfg, conn = spolka
    wynik = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    assert wynik.kpir_wpis_id is None

    rodzaj, data_wplaty, okres, kwota, dekret_id = conn.execute(
        "SELECT rodzaj, data_wplaty, okres, kwota, dekret_id FROM wplata WHERE id = ?",
        (wynik.wplata_id,),
    ).fetchone()
    assert rodzaj == podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA
    assert data_wplaty == "2026-12-15"
    assert okres == "2026-12"
    assert Decimal(kwota) == Decimal("3815.67")
    assert dekret_id is not None

    pozycje = ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)
    wn = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Wn"}
    ma = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Ma"}
    assert wn == {"225": Decimal("3815.67")}
    assert ma == {"130": Decimal("3815.67")}


def test_wplata_skladek_jdg_bez_listy_jest_ewidencja_bez_dekretu_i_bez_wpisu_kpir(jdg):
    """JDG bez zatwierdzonej listy: wiersz wpłaty bez dekretu, KPiR się nie zmienia."""
    cfg, conn = jdg
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)

    dekret_id = conn.execute(
        "SELECT dekret_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0]
    assert dekret_id is None
    assert wynik.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed


@pytest.mark.parametrize(
    ("data_tekst", "kwota_tekst"),
    [
        ("2027-01-15", "0,00"),
        ("2027-13-45", _SKLADKI_IX_02),
    ],
)
def test_odmowa_wplaty_skladek_nie_zostawia_wiersza_ani_dekretu(spolka, data_tekst, kwota_tekst):
    """Odmowa przed zapisem: brak wiersza wpłaty i brak dekretu, także w spółce."""
    cfg, conn = spolka
    dekrety_przed = _liczba(conn, "SELECT COUNT(*) FROM dekret")
    with pytest.raises(NieprawidloweDaneError):
        _zaplac(cfg, conn, data_tekst=data_tekst, kwota_tekst=kwota_tekst)
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety_przed


# --- Zaległość zapłaty DRA (plan E3c, kryterium 2) -------------------------------------


@pytest.mark.parametrize(
    ("kwota_tekst", "brakuje"),
    [
        ("3815,67", None),
        ("3800,00", Decimal("15.67")),
    ],
)
def test_zaleglosc_zaplaty_dra_zamyka_pelna_kwota_a_czesciowa_zostawia_reszte(
    spolka_z_lista, kwota_tekst, brakuje
):
    """Termin DRA 2026-12 to 15.01.2027 (art. 47 ust. 1 pkt 3 u.s.u.s.). Wpłata 3815,67
    z datą 15.01.2027 zamyka zaległość; 3800,00 zostawia 15,67 (3815,67 − 3800,00)."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=kwota_tekst)
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=_DZIS_PO_TERMINIE_SPOLKI)
    zaplaty = [p for p in wynik.pozycje if p.obowiazek == "ZUS DRA" and p.czego_brak == "wpłata"]
    if brakuje is None:
        assert zaplaty == []
    else:
        assert [(p.okres, p.brakuje) for p in zaplaty] == [("2026-12", brakuje)]


def test_zaleglosc_zaplaty_dra_bez_wplaty_to_cala_kwota_z_list(spolka_z_lista):
    """Bez wpłaty zaległość to IX.02 z list (3815,67), nie zero i nie „nie sprawdzono”."""
    cfg, conn = spolka_z_lista
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=_DZIS_PO_TERMINIE_SPOLKI)
    zaplaty = [p for p in wynik.pozycje if p.obowiazek == "ZUS DRA" and p.czego_brak == "wpłata"]
    assert [(p.okres, p.brakuje) for p in zaplaty] == [("2026-12", Decimal("3815.67"))]
    assert not [n for n in wynik.nie_sprawdzono if "ZUS DRA" in n.obowiazek]


# --- Nkup spółki (CIT, plan E3c, kryterium 4) ------------------------------------------


def _roznice_nkup(conn) -> int:
    return _liczba(conn, "SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'")


def test_nkup_skladek_spolki_1769_70_ujety_w_dniu_konca_miesiaca_naleznosci(spolka_z_lista):
    """Składki płatnika (1228,80 + 540,90 = 1769,70) nieopłacone w terminie 15.01.2027 są
    nkup. Art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT. Ujęcie: 30.11.2026, okres 2026."""
    cfg, conn = spolka_z_lista
    (roznica_id,) = uslugi_place.ujmij_nkup_skladek_spolki(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup"),
        okres="2026-12",
        dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
    )
    rodzaj, kwota_grosze, data_ujecia, podstawa = conn.execute(
        "SELECT rodzaj, kwota_grosze, data_ujecia, podstawa_prawna FROM roznica_podatkowa WHERE id = ?",
        (roznica_id,),
    ).fetchone()
    assert rodzaj == "nkup"
    assert kwota_grosze == 176970
    assert data_ujecia == "2026-11-30"
    assert "art. 16 ust. 1 pkt 57a" in podstawa


def test_nkup_przed_terminem_odmowa_bez_zapisu(spolka_z_lista):
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError, match="jeszcze nie minął"):
        uslugi_place.ujmij_nkup_skladek_spolki(
            cfg,
            conn,
            kontekst=kontekst_testowy("nkup"),
            okres="2026-12",
            dzisiaj=date(2027, 1, 15),
        )
    assert _roznice_nkup(conn) == 0


def test_nkup_przy_pelnej_zaplacie_w_terminie_odmowa_bez_zapisu(spolka_z_lista):
    """Składki zapłacone w terminie nie są nkup: art. 15 ust. 4h CIT, zdanie pierwsze."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    with pytest.raises(NieprawidloweDaneError, match="nic do ujęcia"):
        uslugi_place.ujmij_nkup_skladek_spolki(
            cfg,
            conn,
            kontekst=kontekst_testowy("nkup"),
            okres="2026-12",
            dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
        )
    assert _roznice_nkup(conn) == 0


def test_nkup_przy_czesciowej_zaplacie_do_terminu_odmowa_bez_zapisu(spolka_z_lista):
    """Częściowa zapłata: program nie wie, która część składek nie została opłacona."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="3800,00")
    with pytest.raises(NieprawidloweDaneError, match="Decyzja właściciela"):
        uslugi_place.ujmij_nkup_skladek_spolki(
            cfg,
            conn,
            kontekst=kontekst_testowy("nkup"),
            okres="2026-12",
            dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
        )
    assert _roznice_nkup(conn) == 0


def test_nkup_drugi_raz_odmowa_bez_duplikatu(spolka_z_lista):
    cfg, conn = spolka_z_lista
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup"),
        okres="2026-12",
        dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
    )
    with pytest.raises(NieprawidloweDaneError, match="już ujęty"):
        uslugi_place.ujmij_nkup_skladek_spolki(
            cfg,
            conn,
            kontekst=kontekst_testowy("nkup"),
            okres="2026-12",
            dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
        )
    assert _roznice_nkup(conn) == 1


def _odwrocenia_nkup(conn) -> list[tuple]:
    return [
        tuple(wiersz)
        for wiersz in conn.execute(
            "SELECT okres_id, data_ujecia, kwota_grosze FROM roznica_podatkowa "
            "WHERE rodzaj = 'koszt_podatkowy_spoza_ksiag'"
        ).fetchall()
    ]


def _ujmij_nkup_2026_12(cfg, conn):
    """Jedna lista za 2026-12, więc jeden nkup: zwraca jego id różnicy."""
    (roznica_id,) = uslugi_place.ujmij_nkup_skladek_spolki(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup"),
        okres="2026-12",
        dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
    )
    return roznica_id


def test_wplata_po_terminie_domykajaca_odwraca_nkup_w_dniu_wplaty(spolka_z_lista):
    """Nkup 1769,70 ujęty 30.11.2026. Wpłata 3815,67 w dniu 20.01.2027 (termin 15.01.2027)
    domyka należne: odwrócenie nkup w okresie 2027, z datą wpłaty, kwota 1769,70
    (1228,80 + 540,90). Art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT (t.j. Dz.U. 2026 poz. 554)."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 20.01.2027" in wynik.komunikat
    okres_2027 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0]
    assert _odwrocenia_nkup(conn) == [(okres_2027, "2027-01-20", 176970)]


def test_wplata_po_terminie_bez_nkup_nie_odwraca_niczego(spolka_z_lista):
    cfg, conn = spolka_z_lista
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony" not in wynik.komunikat
    assert _odwrocenia_nkup(conn) == []


def test_odwrocenie_nkup_dopiero_przy_domknieciu_wplat_po_terminie(spolka_z_lista):
    """3000,00 (20.01) nie domyka należnych 3815,67: nkup zostaje. Reszta 815,67 (25.01)
    domyka: odwrócenie w dniu 25.01.2027, nie wcześniej."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="3000,00")
    assert "odwrócony" not in pierwsza.komunikat
    assert _odwrocenia_nkup(conn) == []
    druga = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="815,67")
    assert "odwrócony w dniu wpłaty 25.01.2027" in druga.komunikat
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]


def test_nkup_po_pelnej_wplacie_po_terminie_odwrocony_w_dniu_domkniecia(spolka_z_lista):
    """Składki za 2026-12 zapłacone po terminie 15.01.2027 w całości (20.01) są w księgach kosztem miesiąca
    należności (Wn 404 i 405), więc nkup 1769,70 zł (176970 gr) ujmuje się w 2026 i odwraca w dniu domknięcia
    20.01.2027 (art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT). Kwota ręcznie: 1228,80 + 540,90 = 1769,70 zł.
    Przed poprawką ujmowanie odmawiało, a koszt został w 2026 bez odwrócenia."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    _ujmij_nkup_2026_12(cfg, conn)
    assert _roznice_nkup(conn) == 1
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]


_PODSTAWA_NKUP_RECZNY = "art. 15 ust. 4h i art. 16 ust. 1 pkt 57a ustawy o CIT"


def _dodaj_nkup_reczny(
    cfg,
    conn,
    *,
    dra,
    kwota=Decimal("1769.70"),
    data_ujecia=date(2026, 11, 30),
    dzisiaj=_DZIS_PO_TERMINIE_SPOLKI,
):
    okres_2026 = _liczba(conn, "SELECT id FROM okres_obrotowy WHERE nazwa = '2026'")
    return uslugi_place.dodaj_nkup_reczny(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup ręczny"),
        okres_obrotowy_id=okres_2026,
        data_ujecia=data_ujecia,
        kwota=kwota,
        opis="nkup ręczny: składki płatnika za 2026-11",
        podstawa_prawna=_PODSTAWA_NKUP_RECZNY,
        dra=dra,
        dzisiaj=dzisiaj,
    )


def test_nkup_reczny_z_dra_wiaze_sie_i_odwraca_sie_po_wplacie(spolka_z_lista):
    """Ręczny nkup 1769,70 (1228,80 + 540,90, składki z listy za 2026-11) wiązany z DRA 2026-12
    przez `nkup_dra`. Wpłata 3815,67 w dniu 20.01.2027 (termin 15.01.2027) domyka należne,
    więc odwraca ten nkup. Bez wiązania odwrócenie by nie zaszło. Art. 15 ust. 4h i art. 16
    ust. 1 pkt 57a CIT (t.j. Dz.U. 2026 poz. 554)."""
    cfg, conn = spolka_z_lista
    roznica_id = _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    assert tuple(
        conn.execute("SELECT rodzaj, kwota_grosze FROM roznica_podatkowa WHERE id = ?", (roznica_id,)).fetchone()
    ) == ("nkup", 176970)
    assert conn.execute(
        "SELECT dra_okres FROM nkup_dra WHERE roznica_id = ?", (roznica_id,)
    ).fetchone()[0] == "2026-12"

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 20.01.2027" in wynik.komunikat
    okres_2027 = _liczba(conn, "SELECT id FROM okres_obrotowy WHERE nazwa = '2027'")
    assert _odwrocenia_nkup(conn) == [(okres_2027, "2027-01-20", 176970)]


def test_nkup_reczny_po_nkup_automatycznym_tej_samej_dra_odmowa_bez_duplikatu(spolka_z_lista):
    """Wiązanie jest po identyfikatorze DRA, więc ręczny nkup za 2026-12 blokuje późniejszy
    automatyczny (i odwrotnie): jedna DRA, jeden nkup."""
    cfg, conn = spolka_z_lista
    _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    with pytest.raises(NieprawidloweDaneError, match="już ujęty"):
        _ujmij_nkup_2026_12(cfg, conn)
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1


def test_nkup_reczny_drugi_za_ta_sama_dra_odmowa_bez_wiersza(spolka_z_lista):
    cfg, conn = spolka_z_lista
    _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    with pytest.raises(NieprawidloweDaneError, match="już ujęty"):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12", kwota=Decimal("100.00"))
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1


def test_nkup_reczny_bez_dra_odmowa_bez_wiersza(spolka_z_lista):
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError, match="Nkup wymaga okresu DRA"):
        _dodaj_nkup_reczny(cfg, conn, dra=None)
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_dra_bez_listy_platnika_odmowa_bez_wiersza(spolka_z_lista):
    """DRA 2027-01 nie ma zatwierdzonej listy w tej spółce (jest tylko lista za 2026-11 z
    wypłatą w 2026-12): nie ma składek płatnika, z którymi nkup mógłby się związać."""
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError, match="Brak zatwierdzonej listy z wypłatą w 2027-01"):
        _dodaj_nkup_reczny(cfg, conn, dra="2027-01")
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_zla_kwota_nie_zostawia_wiazania(spolka_z_lista):
    """Kwota zerowa odmawia w ewidencji (przed zapisem), więc nie zostaje ani wiersz różnicy,
    ani wiersz wiązania `nkup_dra`."""
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12", kwota=Decimal("0"))
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_przed_terminem_odmowa_bez_wiersza(spolka_z_lista):
    """Warunek z automatu: termin DRA 2026-12 to 15.01.2027 (art. 47 ust. 1 pkt 3 u.s.u.s.).
    W dniu terminu nkup jeszcze nie powstaje, bo termin musi minąć."""
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError, match="jeszcze nie minął"):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12", dzisiaj=date(2027, 1, 15))
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_przy_pelnej_zaplacie_w_terminie_odmowa_bez_wiersza(spolka_z_lista):
    """Składki zapłacone w terminie nie są nkup (art. 15 ust. 4h CIT). Ręczny nkup odmawia tak
    samo jak automat."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    with pytest.raises(NieprawidloweDaneError, match="nic do ujęcia"):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_przy_czesciowej_zaplacie_do_terminu_odmowa_bez_wiersza(spolka_z_lista):
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="3800,00")
    with pytest.raises(NieprawidloweDaneError, match="Decyzja właściciela"):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_nkup_reczny_po_pelnej_zaplacie_po_terminie_odwrocony_w_dniu_domkniecia(spolka_z_lista):
    """Ten sam skutek co ujmowanie automatyczne: ręczny nkup 1769,70 zł po już domkniętej wpłacie (20.01.2027)
    zapisuje się razem z odwróceniem w tym dniu, w jednej transakcji, i wiąże się z DRA 2026-12."""
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    _dodaj_nkup_reczny(cfg, conn, dra="2026-12")
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]


def test_nkup_reczny_data_poza_okresem_odmowa_bez_wiersza(spolka_z_lista):
    """Data ujęcia 01.02.2027 nie leży w okresie 2026. `zapisz_roznice` tego nie sprawdza,
    więc sprawdza ją usługa przed zapisem."""
    cfg, conn = spolka_z_lista
    with pytest.raises(NieprawidloweDaneError, match="nie leży w okresie obrotowym"):
        _dodaj_nkup_reczny(cfg, conn, dra="2026-12", data_ujecia=date(2027, 2, 1))
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_automat_bez_wiazania_nie_zostawia_roznicy(spolka_z_lista):
    """Automat zapisuje różnicę i wiązanie `nkup_dra` w jednej transakcji, jak ręczny. Błąd przy
    zapisie wiązania (wymuszony triggerem w bazie testowej) cofa też wiersz różnicy: inaczej
    odwrócenie po wpłacie nie znalazłoby tego nkup po DRA."""
    cfg, conn = spolka_z_lista
    conn.execute(
        "CREATE TRIGGER odrzuc_wiazanie BEFORE INSERT ON nkup_dra "
        "BEGIN SELECT RAISE(ABORT, 'wiazanie odrzucone w tescie'); END"
    )
    with pytest.raises(sqlite3.DatabaseError, match="wiazanie odrzucone"):
        _ujmij_nkup_2026_12(cfg, conn)
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def _zaplac_dra(cfg, conn, *, okres: str, data_tekst: str, kwota_tekst: str):
    return uslugi_place.zaplac_skladki_platnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("wpłata składek"),
        okres=okres,
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
    )


def _druga_lista_trzy_osoby(cfg, conn) -> None:
    """Druga DRA (lista za 2026-12, wypłata 10.01.2027, DRA 2027-01): te same trzy osoby i
    brutto co lista za 2026-11 (6000, 3000, 2000). Umowy są już w kartotece, więc bierzemy ich
    id. Program odmawia DRA, gdy umowa obejmująca miesiąc nie jest na liście, więc lista musi
    mieć wszystkich. Składki płatnika 1769,70 i IX.02 3815,67 jak w nagłówku testu (ręcznie)."""
    umowy = {u.imie: u.id for u in uslugi_place.lista_umow_placowych(conn)}
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista płac"),
        miesiac_tekst="2026-12",
        data_wyplaty_tekst="2027-01-10",
        numer_tekst="12/2026",
    )
    for imie, brutto in (("Anna", "6000.00"), ("Jan", "3000.00"), ("Piotr", "2000.00")):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst_testowy("lista płac"),
            lista_id=lista_id,
            umowa_id=umowy[imie],
            brutto_tekst=brutto,
            godziny_tekst=_godziny_zlecenia(conn, umowy[imie], brutto),
        )
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("lista płac"), lista_id=lista_id
    )


def test_dwa_nkup_w_roznych_miesiacach_wplata_odwraca_tylko_swoj(spolka_z_lista):
    """Dwie DRA, dwa nkup, każdy wiązany przez `nkup_dra`. Nkup DRA 2026-12 = 1769,70 (ujęty
    30.11.2026). Nkup DRA 2027-01 = 1769,70 (ujęty 31.12.2026, termin 15.02.2027, art. 47 ust. 1
    pkt 3 u.s.u.s.). Wpłata 3815,67 w dniu 20.02.2027 domyka DRA 2027-01 i odwraca tylko jej nkup.
    Art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT (t.j. Dz.U. 2026 poz. 554)."""
    cfg, conn = spolka_z_lista
    nkup_2026 = _ujmij_nkup_2026_12(cfg, conn)
    _druga_lista_trzy_osoby(cfg, conn)
    (nkup_2027,) = uslugi_place.ujmij_nkup_skladek_spolki(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup"),
        okres="2027-01",
        dzisiaj=date(2027, 2, 16),
    )
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 2
    assert tuple(
        conn.execute(
            "SELECT kwota_grosze, data_ujecia FROM roznica_podatkowa WHERE id = ?", (nkup_2027,)
        ).fetchone()
    ) == (176970, "2026-12-31")

    wynik = _zaplac_dra(cfg, conn, okres="2027-01", data_tekst="2027-02-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 20.02.2027" in wynik.komunikat
    okres_2027 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0]
    assert _odwrocenia_nkup(conn) == [(okres_2027, "2027-02-20", 176970)]
    wiazanie = conn.execute("SELECT nkup_roznica_id FROM odwrocenie_nkup").fetchall()
    assert [tuple(w) for w in wiazanie] == [(nkup_2027,)]
    assert nkup_2026 != nkup_2027
    assert _roznice_nkup(conn) == 2


def test_reczna_zmiana_opisu_nkup_nie_psuje_odwrocenia(spolka_z_lista):
    """Opis nkup poprawiony ręcznie w bazie nie odbiera odwrócenia: wiązanie idzie przez
    `nkup_dra` (identyfikator DRA), a nie przez tekst opisu."""
    cfg, conn = spolka_z_lista
    roznica_id = _ujmij_nkup_2026_12(cfg, conn)
    conn.execute(
        "UPDATE roznica_podatkowa SET opis = 'nkup poprawiony ręcznie' WHERE id = ?",
        (roznica_id,),
    )
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 20.01.2027" in wynik.komunikat
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 1


def test_cofniecie_wplaty_wywolujacej_zdejmuje_odwrocenie_a_nkup_zostaje(spolka_z_lista):
    """G-F11E-1/1: nkup 1769,70 ujęty 30.11.2026. Wpłata 3815,67 (20.01.2027) domyka należne i odwraca
    nkup. Jej cofnięcie zdejmuje odwrócenie (korektę i wiersz odwrócenia), a nkup zostaje w kosztach,
    bo składek nie ma. Ponowna wpłata domykająca tworzy odwrócenie od nowa, z jej datą.
    Art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT (t.j. Dz.U. 2026 poz. 554)."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert len(_odwrocenia_nkup(conn)) == 1

    uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
    )

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _odwrocenia_nkup(conn) == []
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 0
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1

    ponowna = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 25.01.2027" in ponowna.komunikat
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]


def test_cofniecie_wplaty_niedomykajacej_zostawia_odwrocenie(spolka_z_lista):
    """Odwrócenie wywołała wpłata 3815,67 (20.01). Późniejsza wpłata 100,00 (25.01) go nie wywołała,
    więc jej cofnięcie zostawia odwrócenie i jego wiersz."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    dodatkowa = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="100,00")
    assert "odwrócony" not in dodatkowa.komunikat

    uslugi_podatki.usun_wplate(
        cfg, conn, dodatkowa.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
    )

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]


def test_cofniecie_wplaty_gdy_domyka_pozniejsza_odmawia_bez_zmian(spolka_z_lista):
    """Wpłata 3815,67 (20.01) wywołała odwrócenie. Druga pełna wpłata 3815,67 (25.01) też domyka
    należne, więc bez pierwszej odwrócenie nie znika, ale program nie przenosi go na 25.01 sam:
    odmawia przed zapisem."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst=_SKLADKI_IX_02)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, pierwsza.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_odwrocenie_nkup_pozniejsze"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 2
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 1


def test_cofniecie_wplaty_wywolujacej_w_zamknietym_okresie_odmawia(spolka_z_lista, monkeypatch):
    """Okres obrotowy odwrócenia zamknięty: korekta weszła do zeznania, więc wpłata zostaje."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    monkeypatch.setattr(
        "eliczydlo.ksiegi.zamkniecie.pieczec", lambda *_a, **_k: {"wynik_finansowy": 0}
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_odwrocenie_zamkniety_okres"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert len(_odwrocenia_nkup(conn)) == 1


def test_cofniecie_wplaty_gdy_cit8_za_rok_korekty_zlozony_odmawia(spolka_z_lista):
    """R007#6: korekta z 20.01.2027 weszła do CIT-8 za 2027, a okres 2027 nie jest zamknięty. Cofnięcie wpłaty
    DRA 12/2026 zdjęłoby korektę, której zeznanie nadal ją zawiera. Program odmawia przed zapisem tym samym
    kodem co dla zamkniętego okresu."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-03-20", okres="2027")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_odwrocenie_zamkniety_okres"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert len(_odwrocenia_nkup(conn)) == 1


def test_procedura_z_komunikatu_przenosi_odwrocenie_na_wplate_domykajaca(spolka_z_lista):
    """R007#7: pierwsza wpłata 3815,67 (20.01) odwraca nkup 1769,70, druga pełna 3815,67 (25.01) domyka
    należne. Odmowa usunięcia pierwszej mówi, co zrobić: usunąć wpłatę późniejszą, potem pierwszą, i wpisać
    późniejszą ponownie. Ta procedura daje odwrócenie z dnia 25.01.2027 (art. 15 ust. 4h i art. 16 ust. 1 pkt 57a
    CIT), zamiast zostawiać nkup bez odwrócenia, jak robiło usunięcie korekty przed wpłatą."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    druga = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst=_SKLADKI_IX_02)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, pierwsza.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert f"usuń wpłaty #{druga.wplata_id}, potem wpłatę {pierwsza.wplata_id}" in str(blad.value)

    uslugi_podatki.usun_wplate(cfg, conn, druga.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"))
    uslugi_podatki.usun_wplate(cfg, conn, pierwsza.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"))
    assert _odwrocenia_nkup(conn) == []
    assert _roznice_nkup(conn) == 1

    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst=_SKLADKI_IX_02)
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]


def test_cofniecie_wplaty_jednej_dra_nie_rusza_odwrocenia_innej(spolka_z_lista):
    """Dwie DRA, każda z odwróceniem: 2026-12 (wpłata 20.01.2027) i 2027-01 (wpłata 20.02.2027).
    Cofnięcie wpłaty DRA 2027-01 zdejmuje tylko jej odwrócenie, odwrócenie DRA 2026-12 zostaje."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _druga_lista_trzy_osoby(cfg, conn)
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg,
        conn,
        kontekst=kontekst_testowy("nkup"),
        okres="2027-01",
        dzisiaj=date(2027, 2, 16),
    )
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    wynik_2027 = _zaplac_dra(
        cfg, conn, okres="2027-01", data_tekst="2027-02-20", kwota_tekst=_SKLADKI_IX_02
    )
    assert len(_odwrocenia_nkup(conn)) == 2

    uslugi_podatki.usun_wplate(
        cfg, conn, wynik_2027.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
    )

    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 2


# --- Kod QR składek płatnika (plan E3c, kryterium 3) ------------------------------------


def test_qr_skladek_platnika_niesie_rachunek_skladkowy_i_kwote_ix02(spolka_z_lista):
    cfg, conn = spolka_z_lista
    wynik = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        kontekst=kontekst_testowy("qr"),
        dzisiaj=date(2027, 1, 10),
    )
    assert wynik.rachunek == _RACHUNEK_ZUS
    assert wynik.kwota == Decimal("3815.67")
    assert "|381567|" in wynik.lancuch
    assert f"DRA 26M12 / NIP {NIP_TESTOWY}" in wynik.lancuch


def test_qr_skladek_platnika_odmowa_gdy_wyrownane(spolka_z_lista):
    cfg, conn = spolka_z_lista
    _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst=_SKLADKI_IX_02)
    with pytest.raises(PodatkiError, match="wyrównane"):
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-12",
            podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
            kontekst=kontekst_testowy("qr"),
            dzisiaj=date(2027, 1, 11),
        )


# --- JDG: kol. 15 tylko przy wpłacie w terminie (art. 22 ust. 6bb PIT) -----------------

_IX_02_JDG = "4876,67"


def test_jdg_wplata_w_terminie_daje_kol15_w_miesiacu_naleznosci(jdg_z_pracownica):
    """Termin JDG 20.01.2027. Składki płatnika pracownicy 1228,80 w kol. 15 za 2026-11."""
    cfg, conn = jdg_z_pracownica
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_IX_02_JDG)
    assert wynik.kpir_wpis_id is not None
    miesiac, kol15 = conn.execute(
        "SELECT miesiac, kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
        (wynik.kpir_wpis_id,),
    ).fetchone()
    assert miesiac == "2026-11"
    assert Decimal(kol15) == Decimal("1228.80")
    assert conn.execute(
        "SELECT kpir_wpis_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0] == wynik.kpir_wpis_id


def test_jdg_kol15_dzieli_sie_na_miesiace_naleznosci_i_zlecenie_w_miesiacu_wplaty(jdg_z_pracownica):
    """DRA 2026-12 niesie listę pracownicy za 2026-11. Gdy umowa jest zleceniem, jej składki są kosztem miesiąca
    wpłaty (styczeń 2027), a nie listopada: art. 22 ust. 6bb dotyczy tylko należności pracowników."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    listy = uslugi_place._listy_dra(conn, "2026-12")
    pracownica = uslugi_place._skladki_do_kpir(conn, listy, "2027-01", w_terminie=True)
    assert pracownica == {"2026-11": Decimal("1228.80")}
    assert uslugi_place._skladki_do_kpir(conn, listy, "2027-01", w_terminie=False) == {"2027-01": Decimal("1228.80")}

    # Zlecenie niesie kod tytułu 041100 (CHECK w migracji umowy), więc zmiana rodzaju zmienia go razem z nim.
    # Kwota należności z umowy zlecenia to ta sama co pozycja (6000 zł): skala, a nie ryczałt 12 %.
    conn.execute(
        "UPDATE umowa_placowa SET rodzaj = 'umowa_zlecenia', wymiar_etatu = NULL, kod_tytulu = '041100', "
        "naleznosc_umowy = '6000.00'"
    )
    conn.commit()
    assert uslugi_place._skladki_do_kpir(conn, listy, "2027-01", w_terminie=True) == {"2027-01": Decimal("1228.80")}


def _remanent_2027(conn) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )


def test_jdg_wplata_po_terminie_daje_kol15_w_miesiacu_wplaty(jdg_z_pracownica):
    """Termin JDG 20.01.2027 (art. 47 u.s.u.s.). Wpłata 4876,67 w dniu 21.01.2027 domyka
    należne po terminie, więc składki płatnika (pracownica 1228,80) są kosztem w miesiącu
    wpłaty, czyli w 2027-01. Art. 22 ust. 6bb zdanie drugie w zw. z art. 23 ust. 1 pkt 55a
    PIT (t.j. Dz.U. 2026 poz. 592): składka zapłacona po terminie nie jest już nieopłacona."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-21", kwota_tekst=_IX_02_JDG)
    assert wynik.kpir_wpis_id is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed + 1
    rok, miesiac, data_zdarzenia, kol15 = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
        (wynik.kpir_wpis_id,),
    ).fetchone()
    assert (rok, miesiac, data_zdarzenia) == (2027, "2027-01", "2027-01-21")
    assert Decimal(kol15) == Decimal("1228.80")
    assert conn.execute(
        "SELECT kpir_wpis_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0] == wynik.kpir_wpis_id
    assert "po terminie" in wynik.komunikat


def test_jdg_wplata_po_terminie_czesciowa_bez_wpisu_z_komunikatem(jdg_z_pracownica):
    """Wpłata 3000,00 po terminie nie domyka należnych 4876,67: wpisu nie ma, bo program nie
    wie, która część składek jest opłacona (art. 22 ust. 6bb zdanie drugie PIT)."""
    cfg, conn = jdg_z_pracownica
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-21", kwota_tekst="3000,00")
    assert wynik.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert "nie powstaje" in wynik.komunikat
    assert "art. 22 ust. 6bb" in wynik.komunikat


def test_jdg_wplaty_po_terminie_domykajaca_daje_kol15_w_miesiacu_domkniecia(jdg_z_pracownica):
    """3000,00 (21.01) nie domyka, 1876,67 (25.01) domyka 4876,67: kol. 15 wchodzi w miesiącu
    domknięcia, 2027-01, z kwotą składek płatnika z listy (1228,80)."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-21", kwota_tekst="3000,00")
    assert pierwsza.kpir_wpis_id is None
    druga = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="1876,67")
    assert druga.kpir_wpis_id is not None
    miesiac, kol15 = conn.execute(
        "SELECT miesiac, kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
        (druga.kpir_wpis_id,),
    ).fetchone()
    assert miesiac == "2027-01"
    assert Decimal(kol15) == Decimal("1228.80")


def test_jdg_wplata_po_terminie_czesc_do_terminu_odmowa_wpisu(jdg_z_pracownica):
    """Do terminu wpłacono 1000,00, resztę po terminie: program nie wie, która część jest
    opłacona, więc kol. 15 nie powstaje (art. 22 ust. 6bb zdanie drugie PIT)."""
    cfg, conn = jdg_z_pracownica
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="1000,00")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-21", kwota_tekst="3876,67")
    assert wynik.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert "nie powstaje" in wynik.komunikat
    assert "art. 22 ust. 6bb" in wynik.komunikat


def test_jdg_czesc_do_terminu_nie_daje_kol15_a_dopelnienie_w_terminie_tak(jdg_z_pracownica):
    """Do terminu muszą być opłacone CAŁE składki (art. 22 ust. 6bb, zdanie pierwsze)."""
    cfg, conn = jdg_z_pracownica
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="4000,00")
    assert pierwsza.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    druga = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="876,67")
    assert druga.kpir_wpis_id is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed + 1


def test_jdg_kolejna_wplata_po_ujeciu_nie_dubluje_kol15(jdg_z_pracownica):
    cfg, conn = jdg_z_pracownica
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_IX_02_JDG)
    kpir_po_pierwszej = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    dodatkowa = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="1,00")
    assert dodatkowa.kpir_wpis_id is None
    assert "już jest w KPiR" in dodatkowa.komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_po_pierwszej


@pytest.fixture
def jdg_z_pracownica_5000(tmp_path: Path):
    """JDG z pracownicą za 5000 zł brutto, stopa wypadkowa 1,67 % (C189#1). Narzuty płatnika
    ręcznie: E 9,76 % = 488,00, R 6,5 % = 325,00, W 1,67 % = 83,50, FP+FS 2,45 % = 122,50,
    FGŚ 0,1 % = 5,00; razem 1024,00 zł."""
    cfg = _cfg_dra(tmp_path, forma="jdg")
    conn = db.polacz(tmp_path / "jdg5000.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=_START, wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst="5000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_id, "5000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    yield cfg, conn
    conn.close()


def test_jdg_zaksiegowana_wplata_nie_idzie_do_kosza_i_zapis_nie_dubluje_kol15(
    jdg_z_pracownica_5000,
):
    """C189#1: usunięcie wpłaty z kol. 15 odmawia i zostawia wiersz, a ponowny zapis nie
    księguje kosztu drugi raz. Kol. 15 = 488,00 + 325,00 + 83,50 + 122,50 + 5,00 = 1024,00 zł."""
    cfg, conn = jdg_z_pracownica_5000
    kwota = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 20)).do_zaplaty
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=str(kwota))
    assert wynik.kpir_wpis_id is not None
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("1024.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_wpis_kpir"
    assert _liczba(conn, f"SELECT COUNT(*) FROM wplata WHERE id = {wynik.wplata_id}") == 1
    assert _liczba(conn, f"SELECT COUNT(*) FROM kpir_wpis WHERE id = {wynik.kpir_wpis_id}") == 1

    ponowny = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=str(kwota))
    assert ponowny.kpir_wpis_id is None
    # Kolumna jest NOT NULL z domyślnym '0', więc filtr po kwocie niezerowej, nie po NULL.
    # Wiersz remanentu początkowego (0 zł) nie jest kosztem zapisanym przez wpłatę.
    kol15_razem = [
        Decimal(r[0])
        for r in conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE CAST(kol15_pozostale_wydatki AS REAL) <> 0"
        ).fetchall()
    ]
    assert kol15_razem == [Decimal("1024.00")]


def test_jdg_rata_okresu_nie_idzie_do_kosza_gdy_inna_rata_ma_wpis_kpir(jdg_z_pracownica_5000):
    """G-F11-1/3, JDG: pierwsza rata przed terminem (20.01.2027) nie ma wpisu KPiR (częściowa).
    Druga, w terminie, domyka należność i niesie kol. 15 za całość. Usunięcie pierwszej raty odmawia,
    bo zostawiłoby pełny koszt w KPiR przy niepełnej zapłacie.
    Należność (IX.02 z pliku DRA) jest od składek właściciela też, więc nie równa się kol. 15.
    Kol. 15 liczy się ręcznie z narzutów płatnika: 488,00 + 325,00 + 83,50 + 122,50 + 5,00 = 1024,00 zł.
    """
    cfg, conn = jdg_z_pracownica_5000
    nalezne = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 20)).do_zaplaty
    assert nalezne > Decimal("500")
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="500,00")
    assert pierwsza.kpir_wpis_id is None
    druga = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=str(nalezne - Decimal("500")))
    assert druga.kpir_wpis_id is not None
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (druga.kpir_wpis_id,)
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("1024.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, pierwsza.wplata_id, kontekst=kontekst_testowy("usunięcie raty")
        )
    assert blad.value.kod == "podatki.wplata_rata_okresu_z_wpisem"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 2
    assert _liczba(conn, f"SELECT COUNT(*) FROM kpir_wpis WHERE id = {druga.kpir_wpis_id}") == 1


def _saldo_konta_225(conn) -> Decimal:
    """Saldo konta 225 po wszystkich dekretach: Wn minus Ma, z pozycjami stornowanymi wliczonymi."""
    saldo = Decimal("0")
    for (dekret_id,) in conn.execute("SELECT id FROM dekret").fetchall():
        for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id):
            if p.konto_numer == "225":
                saldo += p.kwota if p.strona == "Wn" else -p.kwota
    return saldo


def test_spolka_cofniecie_zaksiegowanej_wplaty_stornuje_dekret_i_zdejmuje_powiazanie(spolka):
    """G-F11-1/4, spółka: cofnięcie wpłaty z dekretem zapłaty w jednej transakcji. Dekret zostaje
    stornowany czerwono, saldo konta 225 wraca do zera, wiersz wpłaty znika. Ręcznie: składki
    3815,67 Wn 225 (dekret zapłaty), storno 3815,67 Ma 225, saldo 225 = 0."""
    cfg, conn = spolka
    wynik = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = conn.execute(
        "SELECT dekret_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0]
    assert dekret_id is not None
    assert _saldo_konta_225(conn) == Decimal("3815.67")

    uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
    )

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0] == "stornowany"
    assert _saldo_konta_225(conn) == Decimal("0")


def test_spolka_cofniecie_wplaty_stornowanej_recznie_nie_robi_drugiego_storna(spolka):
    """G-F11-1/5, spółka: dekret zapłaty stornowany wcześniej ręcznie (`ksiegi dekret storno`). Cofnięcie
    wpłaty nie robi drugiego storna (zdjęłoby z konta 225 kwotę, której tam nie ma), usuwa tylko wiersz.
    Ręcznie: składki 3815,67 Wn 225, storno ręczne 3815,67 Ma 225, saldo 225 = 0 i to zostaje."""
    cfg, conn = spolka
    wynik = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = conn.execute(
        "SELECT dekret_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0]
    ksiegi_dziennik.stornuj_czerwonym(
        conn,
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 15),
        opis="storno ręczne",
    )
    assert _saldo_konta_225(conn) == Decimal("0")

    uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
    )

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _liczba(conn, f"SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id = {dekret_id}") == 1
    assert _saldo_konta_225(conn) == Decimal("0")


def test_spolka_cofniecie_w_zamknietym_okresie_odmawia_i_nic_nie_rusza(spolka, monkeypatch):
    """Miesiąc dekretu zamknięty: cofnięcie odmawia bez storna, wiersz wpłaty i dekret zostają."""
    cfg, conn = spolka
    wynik = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = conn.execute(
        "SELECT dekret_id FROM wplata WHERE id = ?", (wynik.wplata_id,)
    ).fetchone()[0]
    monkeypatch.setattr(uslugi_podatki.zamkniecie_okresu, "czy_miesiac_zamkniety", lambda *_a, **_k: True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_okres_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0] == "zatwierdzony"
    assert _saldo_konta_225(conn) == Decimal("3815.67")


# --- Wynagrodzenie płatnika od zasiłków (DRA V.02) w księgach --------------------------
#
# Liczby ręcznie: zasiłek 345,16 zł (test_zus_kedu_platnika), V.02 = 0,1 % × 345,16 = 0,34516
# → 0,35 zł. Przychód w dniu złożenia DRA 2026-12, czyli 15.01.2027 (art. 14 ust. 1i PIT,
# art. 12 ust. 3e CIT). Spółka: Wn 225 / Ma 760, 35 gr. JDG: kol. 10 KPiR (art. 14 ust. 2
# pkt 10 lit. c PIT), nie kol. 9. Plik DRA w teście to minimalny blok ZUSDRA/V z polem V.02.

_V02 = "0.35"
_ZLOZONO_DRA = "2027-01-15"


def _plik_dra_v02(v02: str | None) -> bytes:
    """Plik DRA z blokiem V (V.02 = `v02`). Bez `v02` plik nie ma pola V.02 w ogóle."""
    if v02 is None:
        return b'<?xml version="1.0"?><KEDU><ZUSDRA><IX><p2>3815.67</p2></IX></ZUSDRA></KEDU>'
    return (
        '<?xml version="1.0"?><KEDU><ZUSDRA><V><p1>345.16</p1>'
        f"<p2>{v02}</p2><p5>345.51</p5></V></ZUSDRA></KEDU>"
    ).encode("utf-8")


def _zapisz_plik_platnika(cfg, okres: str = "2026-12", v02: str = _V02) -> bytes:
    """Zapisuje plik DRA płatnika na dysk (bez złożenia) i zwraca jego bajty."""
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, okres)
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    plik = _plik_dra_v02(v02)
    sciezka.write_bytes(plik)
    return plik


def _zloz_dra_wynik(cfg, conn, *, v02: str | None = _V02, okres: str = "2026-12"):
    """Zapisuje plik DRA i odnotowuje złożenie z ujêciem V.02. Zwraca pełny wynik (id i zdanie)."""
    plik = _zapisz_plik_platnika(cfg, okres, v02)
    return uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
        cfg,
        conn,
        kontekst=kontekst_testowy("złożenie DRA"),
        okres=okres,
        zlozono=_ZLOZONO_DRA,
        identyfikator=f"ZUS-DRA-{okres}",
        oczekiwany_sha256=hashlib.sha256(plik).hexdigest(),
    )


def _zloz_dra(cfg, conn, *, v02: str | None = _V02, okres: str = "2026-12") -> int:
    """Jak `_zloz_dra_wynik`, zwraca id złożenia."""
    return _zloz_dra_wynik(cfg, conn, v02=v02, okres=okres).zlozenie_id


def test_jdg_v02_daje_kol10_w_miesiacu_zlozenia(jdg_z_pracownica):
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    wynik = _zloz_dra_wynik(cfg, conn)
    zlozenie_id = wynik.zlozenie_id
    assert "ujęte w KPiR, kolumna 10" in wynik.zdanie
    kpir_wpis_id, dekret_id, przyczyna, kwota, data = conn.execute(
        "SELECT kpir_wpis_id, dekret_id, przyczyna_braku, kwota, data_zdarzenia "
        "FROM wynagrodzenie_platnika_dra"
    ).fetchone()
    assert (dekret_id, przyczyna, kwota, data) == (None, None, "0.35", "2027-01-15")
    assert conn.execute("SELECT zlozenie_id FROM wynagrodzenie_platnika_dra").fetchone()[0] == zlozenie_id
    rok, miesiac, kol9, kol10, kol15 = conn.execute(
        "SELECT rok, miesiac, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, "
        "kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
        (kpir_wpis_id,),
    ).fetchone()
    assert (rok, miesiac) == (2027, "2027-01")
    assert Decimal(kol10) == Decimal("0.35")
    assert Decimal(kol9) == Decimal("0")
    assert Decimal(kol15) == Decimal("0")
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == 0


def test_ujecie_v02_w_kpir_od_razu_trafia_do_eksportu(jdg_z_pracownica):
    """Wpis KPiR z V.02 od razu jest w pliku eksportu `kpir-2027.csv` pod numerem dowodu `DRA 2026-12`, bez
    ręcznego eksportu. Ręcznie: V.02 0,35 zł, wiersz kol. 10 w miesiącu 2027-01. Przed poprawką odnotowanie
    nie woła eksportu, więc plik nie powstaje."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)

    _zloz_dra(cfg, conn)

    assert b"DRA 2026-12" in (cfg.sciezka("eksport") / "kpir-2027.csv").read_bytes()


def test_zlozenie_z_godzina_ujmuje_v02_w_dniu_z_daty(jdg_z_pracownica):
    """Rejestr przyjmuje `zlozono` z godziną. Ujęcie bierze z niego dzień (RRRR-MM-DD): 2027-01-10 11:03
    to 10.01.2027, więc V.02 0,35 zł trafia do KPiR 2027-01 z datą 2027-01-10 i zdaniem o kol. 10.
    Przed poprawką `date.fromisoformat` dostawał cały tekst z godziną, rzucał ValueError i cofał złożenie."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    plik = _zapisz_plik_platnika(cfg, "2026-12", _V02)

    wynik = uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
        cfg,
        conn,
        kontekst=kontekst_testowy("złożenie DRA z godziną"),
        okres="2026-12",
        zlozono="2027-01-10 11:03",
        identyfikator="ZUS-DRA-2026-12",
        oczekiwany_sha256=hashlib.sha256(plik).hexdigest(),
    )

    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE id = ?", (wynik.zlozenie_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT data_zdarzenia FROM wynagrodzenie_platnika_dra").fetchone()[0] == "2027-01-10"
    assert "ujęte w KPiR, kolumna 10" in wynik.zdanie


def test_eksport_nie_powstal_po_zapisanym_ujeciu_zdanie_mowi_o_wpisie(jdg_z_pracownica, monkeypatch):
    """Złożenie i ujęcie V.02 są zapisane, a eksport KPiR pada na `PermissionError`. Odnotowanie nie rzuca wyjątku,
    w rejestrze złożeń jest jeden wiersz, a zdanie podaje numer wpisu i mówi, że plik eksportu nie powstał, wraz z
    poleceniem eksportu. Zdanie nie odsyła do ponownego odnotowania. Przed poprawką eksport leciał jako wyjątek
    już po zapisanym złożeniu."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)

    def zablokowany(*args, **kwargs):
        raise PermissionError("plik otwarty w innym programie")

    monkeypatch.setattr(uslugi_eksport, "eksportuj_po_zmianie", zablokowany)
    wynik = _zloz_dra_wynik(cfg, conn)

    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM wynagrodzenie_platnika_dra WHERE kpir_wpis_id IS NOT NULL") == 1
    assert f"wpis #{wynik.zlozenie_id}" in wynik.zdanie
    assert "NIE powstał" in wynik.zdanie
    assert "plik otwarty w innym programie" in wynik.zdanie
    assert "kpir eksportuj ksiega" in wynik.zdanie
    assert "odnotuj" not in wynik.zdanie.lower()


def test_jdg_zamkniety_miesiac_bez_wpisu_z_przyczyna(jdg_z_pracownica):
    """Złożenie w zamkniętym 2027-01: wpisu KPiR nie ma, a przyczyna zostaje w wierszu, a nie znika."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    kpir_zamkniecie.zamknij_miesiac(conn, "2027-01")
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    wynik = _zloz_dra_wynik(cfg, conn)
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert "NIE jest ujęte w księgach" in wynik.zdanie and "2027-01 jest zamknięty" in wynik.zdanie
    kpir_wpis_id, przyczyna = conn.execute(
        "SELECT kpir_wpis_id, przyczyna_braku FROM wynagrodzenie_platnika_dra"
    ).fetchone()
    assert kpir_wpis_id is None
    assert "2027-01 jest zamknięty" in przyczyna
    assert "DRA 2026-12" in przyczyna


def test_jdg_zlozenie_po_zakonczeniu_dzialalnosci_zapisuje_przyczyne_zamiast_odmowy(jdg_z_pracownica):
    """Działalność zakończona 31.12.2026, DRA za 2026-12 złożona 15.01.2027: KPiR nie przyjmuje wpisu z tej daty.
    Złożenie i wiersz z przyczyną zostają, a odmowa nie cofa złożenia. Kwota 0,35 zł jak w testach wyżej."""
    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 12, 31)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")

    wynik = _zloz_dra_wynik(cfg, conn)

    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE id = ?", (wynik.zlozenie_id,)).fetchone()[0] == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert "NIE jest ujęte w księgach" in wynik.zdanie
    kpir_wpis_id, dekret_id, przyczyna, kwota = conn.execute(
        "SELECT kpir_wpis_id, dekret_id, przyczyna_braku, kwota FROM wynagrodzenie_platnika_dra"
    ).fetchone()
    assert (kpir_wpis_id, dekret_id, kwota) == (None, None, "0.35")
    assert "jest po zakończenia działalności (2026-12-31)" in przyczyna
    assert "DRA 2026-12" in przyczyna


def test_zamkniety_miesiac_pozycja_skrzynki_znika_po_oznaczeniu_recznym(jdg_z_pracownica):
    """Złożenie w zamkniętym 2027-01 bez wpisu: pozycja Skrzynki „Wynagrodzenie płatnika 0,35 zł” czeka.
    Po oznaczeniu ujecia ręcznie pozycja znika, a drugie oznaczenie odmawia (kwota 0,35 zł jak wyżej)."""
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    cfg, conn = jdg_z_pracownica
    _remanent_2027(conn)
    kpir_zamkniecie.zamknij_miesiac(conn, "2027-01")
    _zloz_dra(cfg, conn)
    pozycje = uslugi_skrzynka._pozycje_wynagrodzenia_platnika_nieujetego(conn)
    assert [p.identyfikator for p in pozycje] == ["kontrola:wynagrodzenie-platnika:2026-12"]
    assert pozycje[0].tytul == "Wynagrodzenie płatnika 0.35 zł nie jest w księgach"

    zdanie = uslugi_wynagrodzenie.oznacz_ujete_recznie(
        conn, kontekst=kontekst_testowy("oznaczenie ujecia"), okres="2026-12"
    )
    assert "0.35" in zdanie and "2026-12" in zdanie
    assert uslugi_skrzynka._pozycje_wynagrodzenia_platnika_nieujetego(conn) == ()
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wynagrodzenie_platnika_ujeto_recznie'") == 1

    with pytest.raises(NieprawidloweDaneError) as ponownie:
        uslugi_wynagrodzenie.oznacz_ujete_recznie(
            conn, kontekst=kontekst_testowy("drugie oznaczenie"), okres="2026-12"
        )
    assert ponownie.value.kod == "place.wynagrodzenie_juz_oznaczone"


def test_reczny_wpis_zus_dra_odmawia_przy_pliku_platnika(spolka):
    """Okno, strona i `zlozenia dodaj` mają jedną regułę: ręczne „ZUS DRA” za okres z plikiem płatnika
    to odmowa bez wpisu. Bez pliku ten sam wpis przechodzi, bo to DRA właściciela bez płatnika."""
    cfg, conn = spolka
    _zapisz_plik_platnika(cfg)
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")
    wpis = dict(
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        zlozono=_ZLOZONO_DRA,
        status="wyslane",
        okres="2026-12",
        identyfikator=None,
        kwota=None,
        sciezka_potwierdzenia=None,
        uwagi=None,
    )
    with pytest.raises(NieprawidloweDaneError, match="zus dra-rca-kedu-zlozenie"):
        polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst_testowy("ręczny wpis"), **wpis)
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 0

    sciezka.unlink()
    polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst_testowy("ręczny wpis"), **wpis)
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'") == 1


def test_cli_zlozenia_dodaj_odmawia_zus_dra_przy_pliku_platnika(spolka, capsys):
    cfg, conn = spolka
    _zapisz_plik_platnika(cfg)
    kod = main(
        [
            "--config",
            str(cfg.plik_config),
            "zlozenia",
            "dodaj",
            "--kanal",
            "zus_dra",
            "--rodzaj",
            "ZUS DRA",
            "--okres",
            "2026-12",
            "--zlozono",
            _ZLOZONO_DRA,
        ]
    )
    assert kod == 1
    assert "zus dra-rca-kedu-zlozenie" in capsys.readouterr().err
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 0


def test_zlozenie_dra_spolki_nie_zalezy_od_wakacji(spolka, monkeypatch):
    """Wakacje składkowe (art. 17a) dotyczą tylko właściciela JDG: spółka z budżetem w trybie składek nie dostaje
    odmowy, a ręczny wpis „ZUS DRA” za ten miesiąc zapisuje się jak dotąd."""
    cfg, conn = spolka
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    kod = main(
        [
            "--config", str(cfg.plik_config), "zlozenia", "dodaj", "--kanal", "zus_dra", "--rodzaj", "ZUS DRA",
            "--okres", "2026-12", "--zlozono", _ZLOZONO_DRA,
        ]
    )
    assert kod == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'") == 1


def test_odnotowanie_platnika_z_innym_skrotem_nie_zostawia_wpisu(spolka):
    """SHA-256 z wydruku musi zgadzać się z plikiem na dysku; odmowa nie zostawia ani złożenia, ani ujęcia."""
    cfg, conn = spolka
    _zapisz_plik_platnika(cfg)
    with pytest.raises(NieprawidloweDaneError, match="inny SHA-256"):
        uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca(
            cfg,
            conn,
            kontekst=kontekst_testowy("złożenie DRA"),
            okres="2026-12",
            zlozono=_ZLOZONO_DRA,
            identyfikator=None,
            oczekiwany_sha256="0" * 64,
        )
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM wynagrodzenie_platnika_dra") == 0


def test_cli_zlozenie_platnika_sprawdza_sha256_i_pokazuje_ujecie(spolka, capsys):
    """`zus dra-rca-kedu-zlozenie` ma ten sam warunek co okno: skrót z wydruku musi zgadzać się z plikiem.
    Skrót liczy `hashlib` w teście, nie program. Zdanie o V.02 idzie z usługi, jak w oknie i na stronie."""
    cfg, conn = spolka
    plik = _zapisz_plik_platnika(cfg)
    argumenty = [
        "--config",
        str(cfg.plik_config),
        "zus",
        "dra-rca-kedu-zlozenie",
        "--okres",
        "2026-12",
        "--zlozono",
        _ZLOZONO_DRA,
    ]
    assert main([*argumenty, "--sha256", "0" * 64]) == 1
    assert "inny SHA-256" in capsys.readouterr().err
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 0

    assert main([*argumenty, "--sha256", hashlib.sha256(plik).hexdigest()]) == 0
    wyjscie = capsys.readouterr().out
    assert "Odnotowano złożenie ZUS DRA płatnika za 2026-12" in wyjscie
    assert "ujęte w księgach (dekret #" in wyjscie
    assert _liczba(conn, "SELECT COUNT(*) FROM wynagrodzenie_platnika_dra") == 1


def test_spolka_v02_dekret_wn225_ma760_kwota_z_pliku(spolka):
    cfg, conn = spolka
    _zloz_dra(cfg, conn)
    dekret_id, data_operacji = conn.execute(
        "SELECT d.id, d.data_operacji FROM wynagrodzenie_platnika_dra AS w "
        "JOIN dekret AS d ON d.id = w.dekret_id"
    ).fetchone()
    assert data_operacji == "2027-01-15"
    zapisy = conn.execute(
        "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ? ORDER BY lp",
        (dekret_id,),
    ).fetchall()
    assert [tuple(z) for z in zapisy] == [("225", "Wn", 35), ("760", "Ma", 35)]
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == 0


def test_spolka_ponowne_ujecie_tej_samej_dra_nie_dubluje(spolka):
    cfg, conn = spolka
    zlozenie_id = _zloz_dra(cfg, conn)
    dekrety = _liczba(conn, "SELECT COUNT(*) FROM dekret")
    wiersz_id = uslugi_wynagrodzenie.ujmij_po_zlozeniu_dra(
        cfg,
        conn,
        kontekst=kontekst_testowy("ponowne ujęcie"),
        okres="2026-12",
        zlozenie_id=zlozenie_id,
        zlozono=date(2027, 1, 15),
        plik_dra=_plik_dra_v02(_V02),
    )
    assert wiersz_id == conn.execute("SELECT id FROM wynagrodzenie_platnika_dra").fetchone()[0]
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety


def test_spolka_inna_kwota_w_pliku_odmowa_bez_drugiego_dekretu(spolka):
    cfg, conn = spolka
    zlozenie_id = _zloz_dra(cfg, conn)
    dekrety = _liczba(conn, "SELECT COUNT(*) FROM dekret")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_wynagrodzenie.ujmij_po_zlozeniu_dra(
            cfg,
            conn,
            kontekst=kontekst_testowy("ponowne ujęcie"),
            okres="2026-12",
            zlozenie_id=zlozenie_id,
            zlozono=date(2027, 1, 15),
            plik_dra=_plik_dra_v02("0.36"),
        )
    assert blad.value.kod == "place.wynagrodzenie_ujete_inaczej"
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety


def test_zerowe_v02_zlozenie_bez_ujecia(spolka):
    cfg, conn = spolka
    _zloz_dra(cfg, conn, v02="0.00")
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM wynagrodzenie_platnika_dra") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == 0


def test_plik_bez_v02_odmowa_cofa_zlozenie(spolka):
    """Brak pola V.02 to odmowa, a nie zero: złożenie nie zostaje w rejestrze bez ujęcia."""
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zloz_dra(cfg, conn, v02=None)
    assert blad.value.kod == "place.wynagrodzenie_plik"
    assert _liczba(conn, "SELECT COUNT(*) FROM zlozenie") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM wynagrodzenie_platnika_dra") == 0


def test_usun_nkup_z_odwroceniem_odmawia_wskazujac_korekte_odwracajaca(spolka_z_lista):
    """Nkup, który ma odwrócenie, nie usuwa się. Odmowa wskazuje korektę odwracającą, którą
    trzeba usunąć pierwszą; bez tego DELETE rzucał surowym IntegrityError (klucz obcy)."""
    from eliczydlo.podatki import cit as podatki_cit

    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="3000,00")
    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="815,67")
    nkup_id, odwrocenie_id = conn.execute(
        "SELECT nkup_roznica_id, roznica_id FROM odwrocenie_nkup"
    ).fetchone()

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.usun_roznice(conn, nkup_id)

    assert blad.value.kod == "podatki.roznica_ma_odwrocenie"
    assert f"nr {odwrocenie_id}" in str(blad.value)
    assert _liczba(conn, f"SELECT COUNT(*) FROM nkup_dra WHERE roznica_id = {nkup_id}") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 1


def test_spolka_wynagrodzenie_wyplacone_po_terminie_daje_nkup_i_koszt_w_dniu_wyplaty(spolka):
    """Lista za 2026-11 wypłacona 18.12.2026, po terminie 10.12.2026: 6000 zł brutto nie jest kosztem CIT
    listopada, tylko dnia wypłaty (art. 15 ust. 4g i art. 16 ust. 1 pkt 57). Wypłata 10.12.2026 różnic nie daje."""
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista płac")
    _anna_zatwierdzona(cfg, conn, kontekst)
    lista_id = conn.execute("SELECT id FROM lista_plac").fetchone()[0]
    conn.execute("UPDATE lista_plac SET data_wyplaty = '2026-12-18'")
    conn.commit()

    uslugi_place.zaksieguj_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    roznice = conn.execute(
        "SELECT data_ujecia, rodzaj, kwota_grosze FROM roznica_podatkowa ORDER BY data_ujecia"
    ).fetchall()
    assert [tuple(r) for r in roznice] == [
        ("2026-11-30", "nkup", 600000),
        ("2026-12-18", "koszt_podatkowy_spoza_ksiag", 600000),
    ]


def test_jdg_druga_lista_zatwierdzona_po_wplacie_nazywa_roznice_kol15(jdg_z_pracownica_5000):
    """C178#12: kol. 15 za DRA 2026-12 stoi z pierwszej listy: 5000 zł brutto, składki płatnika 20,48 % = 1024,00 zł.
    Druga lista za ten sam miesiąc (inna osoba, 6000 zł brutto, 20,48 % = 1228,80 zł) zatwierdzona po wpłacie. Dopłata
    nie dopisuje wpisu (drugi wpis za ten sam DRA to już odrębna decyzja), ale komunikat nazywa obie sumy i różnicę:
    składki z list 1024,00 + 1228,80 = 2252,80 zł, w KPiR 1024,00 zł, różnica 1228,80 zł. Przed poprawką komunikat
    nie podawał kwot, więc koszt drugiej listy ginął bez śladu."""
    cfg, conn = jdg_z_pracownica_5000
    kontekst = kontekst_testowy("druga lista")
    kwota = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 20)).do_zaplaty
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=str(kwota))
    assert pierwsza.kpir_wpis_id is not None
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    druga = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026 (druga)",
    )
    umowa_druga = _umowa(cfg, conn, kontekst, imie="Piotr", nazwisko="Testowy", pesel="85020212343")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=druga,
        umowa_id=umowa_druga,
        brutto_tekst="6000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_druga, "6000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=druga)

    doplata = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="1,00")
    assert doplata.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert "w KPiR (1024,00 zł)" in doplata.komunikat
    assert "wynoszą 2252,80 zł" in doplata.komunikat
    assert "Różnica 1228,80 zł nie jest w KPiR" in doplata.komunikat


def _ekwiwalent_sprzed_podstawy(conn, lista_id: int, umowa_id: int) -> None:
    """Wiersz ekwiwalentu sprzed migracji 0267: kwota jest, miesięcznej podstawy nie ma."""
    place_lista.wstaw_ekwiwalent(
        conn,
        lista_plac_id=lista_id,
        umowa_id=umowa_id,
        dni=5,
        podstawa_miesieczna=Decimal("6000.00"),
        wspolczynnik=Decimal("20.92"),
        kwota=Decimal("1434.00"),
    )
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL WHERE lista_plac_id = ?", (lista_id,))


def test_wplata_przy_ekwiwalencie_sprzed_podstawy_zapisuje_sie_bez_kpir(jdg_z_pracownica_5000):
    """DRA nie da się zestawić, bo ekwiwalent sprzed 0267 nie ma podstawy. Wpłata z banku zapisuje się w rejestrze
    bez wpisu KPiR, a komunikat podaje przyczynę, czemu kol. 15 nie powstaje."""
    cfg, conn = jdg_z_pracownica_5000
    lista_id, umowa_id = conn.execute("SELECT lista_plac_id, umowa_placowa_id FROM pozycja_listy_plac").fetchone()
    _ekwiwalent_sprzed_podstawy(conn, lista_id, umowa_id)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="1024,00")

    assert wynik.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert "nie da się policzyć" in wynik.komunikat
    assert f"lista nr {lista_id}, umowa nr {umowa_id}" in wynik.komunikat


def test_inna_odmowa_przy_naleznosci_zatrzymuje_zapis_wplaty(jdg_z_pracownica_5000, monkeypatch):
    """Zapis bez wpisu KPiR dotyczy tylko odmowy o ekwiwalencie sprzed 0267. Każda inna odmowa przy liczeniu
    należności zatrzymuje zapis wpłaty, jak dotąd: nie ma wiersza w rejestrze i odmowa wychodzi do wołającego."""
    cfg, conn = jdg_z_pracownica_5000

    def odmowa(*_args, **_kwargs):
        raise NieprawidloweDaneError("Brak stopy wypadkowej za ten miesiąc.", kod="zus.brak_stopy")

    monkeypatch.setattr(uslugi_zus, "naleznosc_dra", odmowa)

    with pytest.raises(NieprawidloweDaneError, match="Brak stopy") as blad:
        _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="1024,00")
    assert blad.value.kod == "zus.brak_stopy"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0


def test_spolka_wplata_po_terminie_przy_ekwiwalencie_sprzed_podstawy_zapisuje_sie_z_dekretem(spolka_z_lista):
    """Spółka: DRA za 2026-12 (lista za 2026-11, wypłata 10.12.2026) z ekwiwalentem sprzed 0267 bez podstawy.
    Wpłata 20.01.2027 jest po terminie 15.01.2027, więc program szuka nkup do odwrócenia. Należności nie da się
    policzyć, więc wpłata zapisuje się z dekretem 225/130 (przed poprawką wyjątek wycofywał cały zapis), a komunikat
    nie mówi o odwracaniu nkup, bo nkup nie jest ujęty (PP1). Bez policzonej należności nie ma odwrócenia w bazie."""
    cfg, conn = spolka_z_lista
    lista_id, umowa_id = conn.execute("SELECT lista_plac_id, umowa_placowa_id FROM pozycja_listy_plac").fetchone()
    _ekwiwalent_sprzed_podstawy(conn, lista_id, umowa_id)
    dekrety_przed = _liczba(conn, "SELECT COUNT(*) FROM dekret")

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="1024,00")

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety_przed + 1
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 0
    assert "nie da się policzyć" in wynik.komunikat
    assert f"lista nr {lista_id}, umowa nr {umowa_id}" in wynik.komunikat
    assert "odwróć go ręcznie" not in wynik.komunikat


def test_jdg_doplata_po_zaksiegowanej_kol15_nie_mowi_ze_wpisu_nie_ma(jdg_z_pracownica_5000):
    """JDG: kol. 15 za DRA 2026-12 już stoi w KPiR (cała należność DRA zapłacona w terminie, kol. 15 to 1024,00 zł).
    Potem ekwiwalent sprzed 0267 bez podstawy odbiera liczenie należności. Dopłata 100 zł zapisuje się, a komunikat mówi, że kol. 15 już jest w KPiR,
    a nie, że należności nie da się policzyć i wpisu nie ma. Przed poprawką gałąź ekwiwalentu wygrywała."""
    cfg, conn = jdg_z_pracownica_5000
    # Należność to też składka właściciela (`naleznosc_dra` odlicza tylko zdrowotną), więc w terminie wpłaca się całość.
    naleznosc = uslugi_zus.naleznosc_dra(cfg, conn, "2026-12", date(2027, 1, 10)).kwota
    pierwsza = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst=str(naleznosc))
    assert pierwsza.kpir_wpis_id is not None
    lista_id, umowa_id = conn.execute("SELECT lista_plac_id, umowa_placowa_id FROM pozycja_listy_plac").fetchone()
    _ekwiwalent_sprzed_podstawy(conn, lista_id, umowa_id)

    druga = _zaplac(cfg, conn, data_tekst="2027-01-12", kwota_tekst="100,00")

    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 2
    assert "Kol. 15 za ten okres już jest w KPiR" in druga.komunikat
    assert "nie da się policzyć" not in druga.komunikat


def test_ekwiwalent_sprzed_podstawy_odmawia_dra_i_pit11(tmp_path, jdg_z_pracownica_5000):
    """R002#3: lista zatwierdzona przed migracją 0267 niesie ekwiwalent bez miesięcznej podstawy (liczony od sumy
    12 miesięcy, czyli 12 razy za wysoko). Zatwierdzenie takiego wpisu nie przepuszcza, ale lista już zatwierdzona
    wchodzi do DRA i PIT. Wpis zapisuje się zwykłym zapisem, a potem zeruje podstawę, jak po migracji. Kwota 1434,00
    nie wpływa na odmowę. Przed poprawką DRA i PIT-11 szyły dalej bez odmowy."""
    cfg, conn = jdg_z_pracownica_5000
    lista_id, umowa_id = conn.execute(
        "SELECT lista_plac_id, umowa_placowa_id FROM pozycja_listy_plac"
    ).fetchone()
    place_lista.wstaw_ekwiwalent(
        conn,
        lista_plac_id=lista_id,
        umowa_id=umowa_id,
        dni=5,
        podstawa_miesieczna=Decimal("6000.00"),
        wspolczynnik=Decimal("20.92"),
        kwota=Decimal("1434.00"),
    )
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL WHERE lista_plac_id = ?", (lista_id,))
    wskazanie = f"lista nr {lista_id}, umowa nr {umowa_id}"

    with pytest.raises(NieprawidloweDaneError) as blad_dra:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 20))
    assert blad_dra.value.kod == "zus.dra_rca_ekwiwalent_sprzed_poprawki"
    assert wskazanie in str(blad_dra.value)

    with pytest.raises(NieprawidloweDaneError) as blad_pit:
        uslugi_place.wystaw_pit11(
            cfg, conn, kontekst=kontekst_testowy("pit11"), rok=2026, katalog=tmp_path, dzis=date(2027, 2, 1)
        )
    assert blad_pit.value.kod == "place.ekwiwalent"
    assert wskazanie in str(blad_pit.value)


def test_nkup_ujety_przed_wplata_w_terminie_zdejmowany_przy_wplacie(spolka_z_lista):
    """Nkup 1769,70 ujęty 16.01.2027, zanim wpisano przelew 3815,67 z 15.01.2027 (termin). Składki zapłacone w terminie
    nie są nkup (art. 15 ust. 4h CIT, zdanie pierwsze), więc wpłata w terminie zdejmuje nkup z ewidencji: zostaje 0
    korekt nkup i 0 wiązań DRA, a komunikat mówi o usunięciu. Ręcznie: 1228,80 + 540,90 = 1769,70 zł."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 176970
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0
    assert _odwrocenia_nkup(conn) == []
    assert "usunięty" in wynik.komunikat and "art. 15 ust. 4h CIT" in wynik.komunikat


def test_nkup_ujety_przed_czesciowa_wplata_w_terminie_zostaje(spolka_z_lista):
    """3000,00 w terminie nie domyka 3815,67: program nie wie, która część składek jest nieopłacona, więc nkup zostaje."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="3000,00")
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1
    assert "usunięty" not in wynik.komunikat


def test_spolka_wplata_w_zamknietym_miesiacu_odmawia_bez_wiersza_i_dekretu(spolka_z_lista, monkeypatch):
    """Miesiąc wpłaty zamknięty (w spółce to okres obrotowy): odmowa przed zapisem, 0 wierszy `wplata`,
    0 nowych dekretów, więc Wn 225 / Ma 130 nie powstaje."""
    cfg, conn = spolka_z_lista
    monkeypatch.setattr(uslugi_podatki.zamkniecie_okresu, "czy_miesiac_zamkniety", lambda *_a, **_k: True)
    dekrety_przed = _liczba(conn, "SELECT COUNT(*) FROM dekret")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert blad.value.kod == "place.zamkniety_miesiac"
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety_przed


def test_jdg_wplata_w_terminie_przy_zamknietym_miesiacu_wpisu_zostaje_bez_kpir(jdg_z_pracownica):
    """JDG: kol. 15 za 2026-11 (składki płatnika z listy) idzie w miesiącu należności. Ten miesiąc zamknięty, więc
    wpłata w terminie 20.01.2027 (IX.02 = 4876,67) trafia do rejestru jako 1 wiersz `wplata`, bez wpisu KPiR,
    a komunikat mówi, czego brakuje."""
    cfg, conn = jdg_z_pracownica
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-11")
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="4876,67")
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert wynik.kpir_wpis_id is None
    assert "miesiąc 2026-11 jest zamknięty, wpis trzeba ująć ręcznie" in wynik.komunikat


def test_jdg_wplata_po_zakonczeniu_zostaje_bez_wpisu_zamiast_odmowy(jdg_z_pracownica):
    """JDG zakończona 31.12.2026. Lista za 2026-11 (wypłata 10.12.2026) daje składki DRA 4876,67 zł, a wpłata
    12.01.2027 to dokładnie ta kwota. Wpłata ma wejść do rejestru z `kpir_wpis_id` NULL i zdaniem o zakończeniu, bez
    wpisu kol. 15. Przed poprawką wpłatę wycofuje odmowa wpisu po zakończeniu."""
    cfg, conn = jdg_z_pracownica
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 12, 31)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis")

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-12", kwota_tekst="4876,67")

    assert [wiersz[0] for wiersz in conn.execute("SELECT kpir_wpis_id FROM wplata").fetchall()] == [None]
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis") == kpir_przed
    assert wynik.kpir_wpis_id is None
    assert "zakończenia działalności" in wynik.komunikat


def test_usuniecie_wplaty_domykajacej_wskazuje_tylko_pozniejsza_wplate(spolka_z_lista):
    """Należne 3815,67. Wpłata 2000,00 (20.01) nie domyka. Wpłata 1815,67 (25.01) domyka, więc odwrócenie
    jest z 25.01.2027 (2000,00 + 1815,67 = 3815,67). Wpłata 2000,00 (28.01) jest późniejsza.
    Odmowa usunięcia domykającej wskazuje tylko późniejszą, bo wpłata z 20.01 do dnia odwrócenia nie domyka
    należnych. Po usunięciu późniejszej i domykającej odwrócenie znika, a nkup 1769,70 (176970 gr) zostaje."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="2000,00")
    domykajaca = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="1815,67")
    pozniejsza = _zaplac(cfg, conn, data_tekst="2027-01-28", kwota_tekst="2000,00")
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.usun_wplate(
            cfg, conn, domykajaca.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty")
        )
    assert blad.value.kod == "podatki.wplata_odwrocenie_nkup_pozniejsze"
    assert f"usuń wpłaty #{pozniejsza.wplata_id}, potem wpłatę {domykajaca.wplata_id}" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 3

    uslugi_podatki.usun_wplate(cfg, conn, pozniejsza.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"))
    uslugi_podatki.usun_wplate(cfg, conn, domykajaca.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"))
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _odwrocenia_nkup(conn) == []
    assert _roznice_nkup(conn) == 1


def test_wplata_w_terminie_przy_roboczej_liscie_przechodzi_gdy_nkup_nie_ujety(spolka):
    """K1: spółka z roboczą listą za 2026-11 płaci składki w terminie. Należnych nie da się policzyć, bo
    lista nie jest zatwierdzona, ale nkup nie jest ujęty, więc nie ma czego zdejmować: wpłata przechodzi
    z wierszem i dekretem. Bez poprawki liczenie należnych przed sprawdzeniem nkup cofało całą wpłatę."""
    cfg, conn = spolka
    uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista płac"),
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    wynik = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    dekret_id = conn.execute("SELECT dekret_id FROM wplata WHERE id = ?", (wynik.wplata_id,)).fetchone()[0]
    assert dekret_id is not None
    assert _roznice_nkup(conn) == 0


def test_wplata_po_terminie_przy_roboczej_liscie_przechodzi_i_mowi_o_nkup(spolka_z_lista):
    """K1b: nkup 1769,70 ujęty po terminie. Potem powstaje robocza lista z wypłatą w grudniu 2026, więc
    należnych DRA 2026-12 nie da się policzyć. Wpłata 3815,67 (20.01.2027) przechodzi z wierszem, nie
    tworzy odwrócenia, a komunikat mówi, że nkup nie został sprawdzony. Bez poprawki wpłata się cofała."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista płac"),
        miesiac_tekst="2026-10",
        data_wyplaty_tekst="2026-12-20",
        numer_tekst="10/2026",
    )
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "nie został sprawdzony" in wynik.komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _odwrocenia_nkup(conn) == []
    assert _roznice_nkup(conn) == 1


def test_wplata_po_terminie_przy_ekwiwalencie_po_odwroceniu_nkup_nie_kaze_odwracac_drugi_raz(spolka_z_lista):
    """PP1: nkup 1769,70 ujęty, wpłata 3815,67 (20.01.2027) go odwraca. Potem ekwiwalent sprzed 0267 odbiera liczenie
    należnych, więc wpłata 100,00 (25.01.2027) przechodzi bez policzenia należnych. Komunikat wskazuje korektę
    odwrócenia i nie każe odwracać nkup drugi raz. Ręcznie: 1228,80 + 540,90 = 1769,70 zł."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    odwrocenie_id = _liczba(conn, "SELECT roznica_id FROM odwrocenie_nkup")
    lista_id, umowa_id = conn.execute("SELECT lista_plac_id, umowa_placowa_id FROM pozycja_listy_plac").fetchone()
    _ekwiwalent_sprzed_podstawy(conn, lista_id, umowa_id)

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="100,00")

    assert f"już odwrócony korektą nr {odwrocenie_id}" in wynik.komunikat
    assert "odwóć go ręcznie" not in wynik.komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM odwrocenie_nkup") == 1


def test_wplata_w_terminie_przy_zlozonym_cit8_zostawia_nkup_i_mowi_o_korekcie(spolka_z_lista):
    """K3: nkup 1769,70 za DRA 2026-12 ujęty w okresie 2026. Złożony CIT-8 za 2026 traktuje rok jak zamknięty:
    wpłata w terminie 15.01.2027 nie zdejmuje nkup, a komunikat mówi o korekcie CIT-8 i o poleceniu usunięcia wpisu.
    Ręcznie: 1228,80 + 540,90 = 1769,70 zł. Wpłata 3815,67 zł domyka należne w terminie."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-31", okres="2026")
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert "CIT-8" in wynik.komunikat
    assert "korekta" in wynik.komunikat
    assert "zostaje w CIT" in wynik.komunikat
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1


def test_usuniecie_wplaty_w_terminie_przywraca_nkup_z_ta_sama_kwota_i_okresem(spolka_z_lista):
    """K4: nkup 1769,70 ujęty 16.01.2027. Wpłata 3815,67 z 15.01.2027 (w terminie) go zdejmuje. Jej usunięcie
    przywraca nkup z tą samą kwotą i okresem obrotowym, z wpisem w dzienniku, w tej samej transakcji. Ponowna wpłata
    po terminie (20.01.2027) zapisuje odwrócenie z jej datą. Art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT."""
    cfg, conn = spolka_z_lista
    roznica_id = _ujmij_nkup_2026_12(cfg, conn)
    przed = tuple(
        conn.execute("SELECT kwota_grosze, okres_id FROM roznica_podatkowa WHERE id = ?", (roznica_id,)).fetchone()
    )
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0
    dziennik_przed = _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zapis_roznicy_podatkowej'"
    )

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=_DZIS_PO_TERMINIE_SPOLKI
    )

    assert zdanie is not None and "ujęty po usunięciu wpłaty" in zdanie
    assert _roznice_nkup(conn) == 1
    po = tuple(
        conn.execute(
            "SELECT r.kwota_grosze, r.okres_id FROM nkup_dra AS n "
            "JOIN roznica_podatkowa AS r ON r.id = n.roznica_id WHERE n.dra_okres = '2026-12'"
        ).fetchone()
    )
    assert po == przed
    assert po[0] == 176970
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zapis_roznicy_podatkowej'"
    ) == dziennik_przed + 1

    ponowna = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)
    assert "odwrócony w dniu wpłaty 20.01.2027" in ponowna.komunikat
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-20", 176970)]


class _DzienPoTerminie(date):
    """Dzisiejsza data po terminie DRA 2026-12 (15.01.2027): cofnięcie decyzji czyta `date.today()`."""

    @classmethod
    def today(cls) -> date:
        return date(2027, 1, 16)


def _zamknij_okres(conn, nazwa: str) -> None:
    okres = next(o for o in uslugi_ksiegi.okresy(conn) if o.nazwa == nazwa)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres.id)


def _brak_konfiguracji(*_argumenty, **_slowa):
    """Stawka lub inne ustawienie niedostępne: należnych DRA nie da się policzyć."""
    raise KonfiguracjaError("Brak ustawienia potrzebnego do DRA (test).", kod="konfiguracja.test")


def test_usuniecie_wplaty_w_terminie_przy_zamknietym_okresie_nie_wraca_nkup_i_mowi_o_korekcie(spolka_z_lista):
    """PP2: nkup 1769,70 ujęty w okresie 2026 i zdjęty wpłatą 3815,67 z 10.01.2027 (w terminie). Okres 2026 jest
    zamknięty. Po terminie usuwa się tę wpłatę: nkup nie wchodzi do zamkniętego okresu (trigger z 0037 cofnąłby całe
    usunięcie), wpłata znika, a zdanie mówi o korekcie poza programem. Ręcznie: 1228,80 + 540,90 = 1769,70 zł."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0
    _zamknij_okres(conn, "2026")

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=_DZIS_PO_TERMINIE_SPOLKI
    )

    assert zdanie is not None and "jest zamknięty" in zdanie and "poza programem" in zdanie
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0
    assert _roznice_nkup(conn) == 0


def test_nkup_w_zamknietym_okresie_odmawia_zdaniem_programu(spolka_z_lista):
    """Okres 2026 zamknięty przed ujęciem nkup za DRA 2026-12: odmowa programu z drogą poza programem, a nie surowy
    błąd wyzwalacza z 0037. Nic się nie zapisuje."""
    cfg, conn = spolka_z_lista
    _zamknij_okres(conn, "2026")

    with pytest.raises(NieprawidloweDaneError, match="jest zamknięty") as blad:
        _ujmij_nkup_2026_12(cfg, conn)

    assert blad.value.kod == "place.nkup"
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_usuniecie_wplaty_przy_zlozonym_cit8_i_otwartym_okresie_ujmuje_nkup_i_mowi_o_korekcie_cit8(spolka_z_lista):
    """PP2: nkup 1769,70 zdjęty wpłatą z 10.01.2027. Za 2026 złożono CIT-8, a okres 2026 jest otwarty. Usunięcie
    wpłaty po terminie ujmuje nkup z powrotem (ta sama kwota i okres), a zdanie mówi, że potrzebna jest korekta CIT-8."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst=_SKLADKI_IX_02)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-31", okres="2026")

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=_DZIS_PO_TERMINIE_SPOLKI
    )

    assert zdanie is not None and "korekta CIT-8 za 2026 poza programem" in zdanie
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1


def test_wplata_w_terminie_przy_zlozonym_cit8_bez_naleznych_mowi_o_korekcie_nie_o_recznym_usunieciu(
    spolka_z_lista, monkeypatch
):
    """PP3: nkup 1769,70 ujęty w okresie 2026, za który złożono CIT-8. Należnych nie da się policzyć, więc wpłata
    w terminie nie zdejmuje nkup. Komunikat może mówić o korekcie CIT-8 poza programem, a nie o ręcznym usunięciu,
    bo korekta jest już w zeznaniu. Bez poprawki gałąź wyjątku wracała przed odczytem CIT-8."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-31", okres="2026")
    monkeypatch.setattr(uslugi_zus, "kwota_dra_do_zaplaty", _brak_konfiguracji)

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)

    assert "korekta CIT-8" in wynik.komunikat
    assert "usuń go ręcznie" not in wynik.komunikat
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1


def test_wplata_w_terminie_bez_naleznych_przechodzi_zamiast_wycofac_wplaty(spolka_z_lista, monkeypatch):
    """PP4: brak ustawienia (KonfiguracjaError) nie wycofuje wpłaty w terminie: wiersz i dekret zostają, a komunikat
    mówi, że nkup nie został sprawdzony. Bez poprawki wyjątek cofał zapis."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    monkeypatch.setattr(uslugi_zus, "kwota_dra_do_zaplaty", _brak_konfiguracji)

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)

    assert "nie został sprawdzony" in wynik.komunikat
    assert "usuń go ręcznie" in wynik.komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _roznice_nkup(conn) == 1


def test_wplata_po_terminie_bez_naleznych_przechodzi_i_nie_odwraca_nkup(spolka_z_lista, monkeypatch):
    """PP4, wpłata po terminie: brak ustawienia nie wycofuje wpłaty ani nie odwraca nkup bez policzenia należnych."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    monkeypatch.setattr(uslugi_zus, "kwota_dra_do_zaplaty", _brak_konfiguracji)

    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)

    assert "nie został sprawdzony wobec tej wpłaty po terminie" in wynik.komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 1
    assert _odwrocenia_nkup(conn) == []
    assert _roznice_nkup(conn) == 1


def test_usuniecie_wplaty_bez_naleznych_nie_wycofuje_usuniecia_i_mowi_o_nkup(spolka_z_lista, monkeypatch):
    """PP4, przywrócenie: nkup 1769,70 zdjęty wpłatą w terminie. Usunięcie po terminie przy braku ustawienia nie
    rzuca wyjątkiem: wpłata znika, nkup nie wraca, a zdanie mówi, czego nie da się policzyć."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0
    monkeypatch.setattr(uslugi_zus, "kwota_dra_do_zaplaty", _brak_konfiguracji)

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=_DZIS_PO_TERMINIE_SPOLKI
    )

    assert zdanie is not None and "nie da się policzyć należnych" in zdanie
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_cofniecie_zatwierdzonej_wplaty_skladek_zwraca_zdanie_o_nkup(spolka_z_lista, monkeypatch):
    """BB1: nkup 1769,70 ujęty 30.11.2026, a wpłata składek 3815,67 z przelewu z wyciągu (15.01.2027, w terminie) go
    zdjęła. Przelew zatwierdzony przez bank jako wpłata utworzona. Cofnięcie decyzji po terminie usuwa wpłatę i
    przywraca nkup, więc zwraca zdanie z numerem nkup. Ręcznie: 1228,80 + 540,90 = 1769,70 zł."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _rachunek_wlasny(conn, _IBAN_WLASNY, "PLN")
    pozycja_id = _dodaj_pozycje(
        conn,
        rachunek_wlasny=_IBAN_WLASNY,
        kwota=Decimal("-3815.67"),
        opis="ZUS składki za 11.2026",
        kontrahent_rachunek=_RACHUNEK_ZUS,
        data_waluty="2027-01-15",
    )
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0
    # Rodzaj decyzji to rodzaj propozycji (podatek, zus, prowizja), jak w `uslugi.bank`; składka płatnika
    # to rodzaj wpłaty z podziału przelewu i nie trafia do decyzji.
    bank_reguly.zapisz_decyzje(
        conn,
        pozycja_id,
        decyzja="zatwierdzona",
        rodzaj="zus",
        okres="2026-12",
        data_wplaty="2027-01-15",
    )
    bank_reguly.zapisz_wplate_decyzji(conn, pozycja_id, wplata_id=wynik.wplata_id, utworzona=True)
    monkeypatch.setattr(uslugi_podatki, "date", _DzienPoTerminie)

    zdanie = uslugi_bank.cofnij_decyzje_propozycji(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("cofnięcie decyzji")
    )

    assert zdanie is not None and "Nkup nr" in zdanie
    assert _roznice_nkup(conn) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0


def test_usuniecie_wplaty_przed_terminem_nie_ujmuje_nkup_i_nic_o_nim_nie_mowi(spolka_z_lista):
    """K4, warunek nie spełniony: wpłata 15.01.2027 zdjęła nkup, a usunięcie 10.01.2027 (przed terminem) go nie
    ujmuje, bo nkup powstaje dopiero po terminie. Zdania nie ma: do terminu składki można jeszcze opłacić."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst=_SKLADKI_IX_02)
    assert _roznice_nkup(conn) == 0

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=date(2027, 1, 10)
    )

    assert zdanie is None
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM wplata") == 0


# --- kolejność wpłat, zapis równoległy i wpis przy zatwierdzeniu -----------------------


def test_odwrocenie_nkup_datowane_dniem_domkniecia_nie_dniem_wpisu(spolka_z_lista):
    """Nkup 1769,70 za DRA 2026-12 (termin spółki 15.01.2027), należne 3815,67. Wpłata 3000,00 z 25.01.2027, potem
    815,67 z 20.01.2027. Po posortowaniu wpłat 815,67 (20.01) daje 815,67, a dopiero 3000,00 (25.01) daje 3815,67,
    więc dniem domknięcia jest 25.01.2027. Odwrócenie nkup ma tę datę, a nie dzień wpisania drugiej wpłaty (20.01).
    Ręcznie: 815,67 + 3000,00 = 3815,67, czyli należne z testów wyżej (nkup 1769,70 to 1228,80 + 540,90)."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="3000,00")
    druga = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="815,67")
    assert "odwrócony w dniu wpłaty 25.01.2027" in druga.komunikat
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]


def test_odwrocenie_nkup_przy_wplacie_w_terminie_dniem_domkniecia_po_terminie(spolka_z_lista):
    """Ta sama należność 3815,67. Wpłata 3000,00 z 25.01.2027, potem 815,67 z 10.01.2027, czyli w terminie. Sama wpłata
    w terminie nie domyka należnych (815,67 < 3815,67), domykają je obie. Dniem domknięcia jest 25.01.2027, nie 10.01.2027,
    a nkup 1769,70 zł (176970 gr) odwraca się wtedy jeden raz."""
    cfg, conn = spolka_z_lista
    _ujmij_nkup_2026_12(cfg, conn)
    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="3000,00")
    _zaplac(cfg, conn, data_tekst="2027-01-10", kwota_tekst="815,67")
    assert [(data, kwota) for _, data, kwota in _odwrocenia_nkup(conn)] == [("2027-01-25", 176970)]


@pytest.fixture
def jdg_bez_zatwierdzonej_listy(tmp_path: Path):
    """JDG z właścicielem na pełnym ZUS, bez zatwierdzonej listy (lista za 2026-11 zostaje robocza)."""
    cfg = _cfg_dra(tmp_path, forma="jdg")
    cfg.dane_surowe["zus"]["rachunek_skladkowy"] = _RACHUNEK_ZUS
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=_START, wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    yield cfg, conn
    conn.close()


def test_dwie_wplaty_dra_rownolegle_nie_podwajaja_kol15(tmp_path, monkeypatch, jdg_z_pracownica_5000):
    """JDG, pracownica 5000 zł, lista zatwierdzona. Składki płatnika 20,48 % = 1024,00 zł, kol. 15 za DRA 2026-12 jeden raz.
    W chwili, gdy pierwsza wpłata czyta należność, druga wpłata tej samej kwoty idzie drugim połączeniem z małym
    busy_timeout. Po poprawce pierwsza wpłata trzyma blokadę zapisu od odczytu listy, więc druga dostaje
    `database is locked`, a KPiR ma jeden wpis z dowodem `DRA 2026-12`. Przed poprawką obie wpłaty odczytują listy
    przed zapisem i powstają dwa wpisy kol. 15."""
    cfg, conn = jdg_z_pracownica_5000
    kwota = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 20)).do_zaplaty
    drugie = db.polacz(tmp_path / "jdg5000.db", busy_timeout_ms=100)
    bledy: list[str] = []
    wstrzyknieto: list[bool] = []
    oryginal = uslugi_zus.naleznosc_dra

    def z_rownoleglym_zapisem(cfg_, polaczenie, okres, data):
        wynik = oryginal(cfg_, polaczenie, okres, data)
        if not wstrzyknieto:
            wstrzyknieto.append(True)
            try:
                _zaplac(cfg, drugie, data_tekst="2027-01-20", kwota_tekst=str(kwota))
            except Exception as blad:  # noqa: BLE001 — błąd drugiego zapisu jest wynikiem tego testu
                bledy.append(str(blad))
        return wynik

    monkeypatch.setattr(uslugi_zus, "naleznosc_dra", z_rownoleglym_zapisem)
    try:
        _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=str(kwota))
    finally:
        drugie.close()
    assert any("database is locked" in blad for blad in bledy)
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'") == 1


def test_wplata_przed_zatwierdzeniem_listy_dostaje_kol15_przy_zatwierdzeniu(jdg_bez_zatwierdzonej_listy):
    """JDG, pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), lista jeszcze robocza. Wpłata DRA 2026-12 wpisana przed
    zatwierdzeniem zapisuje się bez wpisu KPiR, bo program nie ma jeszcze z czego liczyć kol. 15. Wpłata 5000,00 zł jest
    większa niż należne, bo należne obejmują też składki właściciela na pełnym ZUS, których test nie liczy ręcznie.
    Kol. 15 to składki z listy: 585,60 + 390,00 + 100,20 + 147,00 + 6,00 = 1228,80 zł (ręcznie: 9,76 %, 6,50 %, 1,67 %,
    2,45 %, 0,10 % z 6000). Zatwierdzenie listy dopisuje wpis `DRA 2026-12` w miesiącu 2026-11 i wiąże wpłatę z tym
    wpisem. Przed poprawką zatwierdzenie nie czyta wpłat i wpisu nie ma."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000.00", godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
    )
    wplata = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="5000,00")
    assert wplata.kpir_wpis_id is None

    wynik = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'") == 1, wynik.uwagi
    # Ręcznie: kol. 15 pracownicy za 2026-11, bo wpłata 15.01.2027 jest w terminie (art. 22 ust. 6bb), 1228,80 zł.
    wpis = conn.execute(
        "SELECT id, rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE kol4_nr_dowodu = 'DRA 2026-12'"
    ).fetchone()
    assert (wpis[1], wpis[2], wpis[3]) == (2026, "2026-11", "2027-01-15")
    assert Decimal(wpis[4]) == Decimal("1228.80")
    assert conn.execute("SELECT kpir_wpis_id FROM wplata WHERE id = ?", (wplata.wplata_id,)).fetchone()[0] == wpis[0]


def _lista_jednej_osoby(
    cfg, conn, umowa_id: int, *, miesiac: str, wyplata: str, numer: str, brutto: str = "6000.00"
) -> None:
    """Zatwierdzona lista jednej osoby, bez godzin (tylko zlecenie ma godziny). Domyślnie 6000,00 zł brutto."""
    kontekst = kontekst_testowy("lista płac")
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst=miesiac, data_wyplaty_tekst=wyplata, numer_tekst=numer
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
        godziny_tekst=None,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_nkup_dwoch_list_dra_ujmuje_kazdy_miesiac_osobno(spolka):
    """Spółka, jedna pracownica (umowa o pracę od 1.01.2026, 6000,00 zł brutto), listy za 2026-11 (wypłata 5.01.2027)
    i za 2026-12 (wypłata 8.01.2027). Obie idą do DRA 2027-01, termin 15.02.2027. Miesiące 2026 celowo: program nie
    ma wartości reguł na 2027-01, więc lista za 2027-01 nie da się policzyć; wypłaty w styczniu 2027 wystarczają,
    żeby obie listy weszły do jednej DRA.
    Składki płatnika na listę, ręcznie: E 9,76 % = 585,60, R 6,5 % = 390,00, W 1,67 % = 100,20, FP+FS 2,45 % = 147,00,
    FGŚ 0,1 % = 6,00; razem 1228,80 zł. Składki pracownicy: E 9,76 % = 585,60, R 1,5 % = 90,00, chorobowe 2,45 % = 147,00;
    razem 822,60 zł. Składka zdrowotna pracownicy 9 % z (6000,00 − 822,60) = 5177,40 × 9 % = 465,966 → 465,97 zł,
    w DRA. Należne DRA na listę: 822,60 + 1228,80 + 465,97 = 2517,37 zł, za dwie listy 5034,74 zł.
    Nkup ujmuje się dzisiaj (16.02.2027, po terminie) jako dwie różnice po 1228,80 zł: z datą 30.11.2026 (koniec
    miesiąca 2026-11) i z datą 31.12.2026 (koniec 2026-12). Pełna wpłata 5034,74 zł tego dnia domyka należne, więc
    odwracają się oba nkup: dwa odwrócenia po 122880 gr w okresie 2027, z datą 16.02.2027.
    Przed poprawką jedna różnica 2457,60 zł z datą 31.12.2026 i jedno odwrócenie."""
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-11", wyplata="2027-01-05", numer="11/2026")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-12", wyplata="2027-01-08", numer="12/2026")
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2027-01", date(2027, 2, 16)) == Decimal("5034.74")

    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2027-01", dzisiaj=date(2027, 2, 16)
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT data_ujecia, kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup' ORDER BY data_ujecia"
    ).fetchall()] == [("2026-11-30", 122880), ("2026-12-31", 122880)]

    _zaplac_dra(cfg, conn, okres="2027-01", data_tekst="2027-02-16", kwota_tekst="5034,74")
    okres_2027 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0]
    assert _odwrocenia_nkup(conn) == [(okres_2027, "2027-02-16", 122880), (okres_2027, "2027-02-16", 122880)]


def _naleznosc_stala(monkeypatch, kwota: str) -> None:
    """Przypina należne DRA do `kwota`, zostawiając resztę wyniku `naleznosc_dra` (dataclass `Naleznosc`).
    Należne właściciela JDG na pełnym ZUS nie są tu liczone ręcznie, więc test podaje je wprost z rachunkiem w docstringu."""
    oryginal = uslugi_zus.naleznosc_dra

    def z_przypieta_kwota(cfg_, conn_, okres, dzis):
        return replace(oryginal(cfg_, conn_, okres, dzis), kwota=Decimal(kwota))

    monkeypatch.setattr(uslugi_zus, "naleznosc_dra", z_przypieta_kwota)


def test_wplata_jdg_dzien_domkniecia_datuje_kol15_nie_dniem_wpisu(jdg_bez_zatwierdzonej_listy, monkeypatch):
    """JDG, pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), lista zatwierdzona przed wpłatami. Należne DRA 2026-12
    przypięte na 2517,37 zł. Rachunek: składki pracownicy E 9,76 % = 585,60, R 1,5 % = 90,00, chorobowe 2,45 % = 147,00,
    razem 822,60; składki płatnika 1228,80; zdrowotna pracownicy 9 % z (6000,00 − 822,60) = 465,97; razem 2517,37.
    Wpłata 3000,00 z 01.02.2027 wpisana pierwsza, potem 1876,67 z 25.01.2027. Obie po terminie (15.01.2027).
    Po dacie: 1876,67 < 2517,37, a 1876,67 + 3000,00 = 4876,67 ≥ 2517,37, więc dzień domknięcia to 01.02.2027.
    Kol. 15 to składki płatnika listy, 1228,80 zł, w miesiącu wpłaty 2027-02 z datą 01.02.2027. Przed poprawką
    datą był dzień ostatnio wpisanej wpłaty (25.01.2027), czyli miesiąc 2027-01."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    _remanent_2027(conn)
    _naleznosc_stala(monkeypatch, "2517.37")
    umowa_id = _umowa(cfg, conn, kontekst_testowy("lista płac"), imie="Anna", nazwisko="Testowa")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-11", wyplata="2026-12-10", numer="11/2026")

    _zaplac(cfg, conn, data_tekst="2027-02-01", kwota_tekst="3000,00")
    _zaplac(cfg, conn, data_tekst="2027-01-25", kwota_tekst="1876,67")

    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'"
    ).fetchall()
    assert [(w[0], w[1], w[2]) for w in wpisy] == [(2027, "2027-02", "2027-02-01")]
    assert Decimal(wpisy[0][3]) == Decimal("1228.80")


def test_zatwierdzenie_nie_odmawia_gdy_naleznosc_rzuca_podatki(jdg_bez_zatwierdzonej_listy, monkeypatch):
    """JDG, pracownica 6000,00 za 2026-11, lista robocza. Wpłata 5000,00 z 15.01.2027 zapisana przed zatwierdzeniem,
    więc bez wpisu KPiR. Przy zatwierdzeniu należności DRA rzucają PodatkiError (brak reguły). Zatwierdzenie przechodzi,
    lista jest zatwierdzona, a zdanie o niepoliczonych należnych jest w uwagach wyniku. Kol. 15 nie powstaje."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    kontekst = kontekst_testowy("lista płac")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000.00", godziny_tekst=None
    )
    wplata = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="5000,00")
    assert wplata.kpir_wpis_id is None

    def bez_reguly(cfg_, conn_, okres, dzis):
        raise PodatkiError("brak reguły DRA na ten okres")

    monkeypatch.setattr(uslugi_zus, "naleznosc_dra", bez_reguly)
    wynik = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    assert any("nie da się policzyć" in uwaga for uwaga in wynik.uwagi), wynik.uwagi
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'") == 0
    assert conn.execute("SELECT kpir_wpis_id FROM wplata WHERE id = ?", (wplata.wplata_id,)).fetchone()[0] is None


def test_usuniecie_roboczej_listy_odblokowuje_kol15_i_mowi_o_tym(jdg_bez_zatwierdzonej_listy):
    """JDG. Lista A: pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), zatwierdzana. Lista B: zlecenie innej osoby
    (brutto 3000,00 zł, za 2026-12, wypłata 28.12.2026), robocza. Wpłata 5000,00 zł z 15.01.2027, w terminie (termin DRA
    JDG za 2026-12 to 20.01.2027), zapisana przed zatwierdzeniem A.

    Rachunek kwot dla listy A (ręcznie, składki płatnika jak w `test_wplata_jdg_dzien_domkniecia_datuje_kol15_nie_dniem_wpisu`):
    E 9,76 % × 6000 = 585,60; R 6,5 % × 6000 = 390,00; W 1,67 % × 6000 = 100,20; FP+FS 2,45 % × 6000 = 147,00;
    FGŚ 0,1 % × 6000 = 6,00; suma 1228,80 zł = kol. 15 za 2026-11.
    Należne DRA 2026-12 bez listy B: 2517,37 zł przewidziane z tej samej fixtury (tam przypięte `_naleznosc_stala`,
    tu NIEprzypięte, więc to przewidywanie, nie pomiar). Wpłata 5000,00 zł pokrywa je w całości.
    Przy zatwierdzeniu A lista B jest robocza, więc kol. 15 się nie ujmuje (zdanie mówi o roboczej liście).
    Składki listy B (zlecenie, KUP 20 %) nie są liczone ręcznie: nie wchodzą do kol. 15 za 2026-11 i znikają po usunięciu B.

    Po usunięciu B wpłata zamyka należne na samej liście A, więc kol. 15 za 2026-11 = 1228,80 zł z datą 15.01.2027
    (dzień domknięcia, w terminie, pracownica idzie do miesiąca należności). Uwaga o usunięciu roboczej listy mówi
    o ujęciu w KPiR. Rachunek ujęcia po zmianie osoby na B: składki B nie zmieniają kol. 15 za A ani jej daty.
    Rachunek kwot kol. 15 i wpłaty nie zależy od tego, kto jest na B, o ile B zostaje roboczą listą do chwili zatwierdzenia A."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    kontekst = kontekst_testowy("lista płac")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    lista_a = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_a, umowa_id=umowa_id, brutto_tekst="6000.00", godziny_tekst=None
    )
    # Lista B to inna osoba (zlecenie) z tą samą wypłatą w 2026-12: reguła odmawia zatwierdzenia dwóch roboczych
    # list tej samej osoby (test_place_zasilek_dwie_listy), więc tu sprawdza się tylko odblokowanie kol. 15.
    umowa_zlecenia = _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
        kod_tytulu="041100", kup="procent20", naleznosc_umowy_tekst="3000,00",
    )
    lista_b = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-12", data_wyplaty_tekst="2026-12-28", numer_tekst="12/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_b, umowa_id=umowa_zlecenia, brutto_tekst="3000.00", godziny_tekst="95"
    )
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="5000,00")

    wynik_a = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    assert any("robocza" in uwaga for uwaga in wynik_a.uwagi), wynik_a.uwagi
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'") == 0

    wynik_b = uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)

    assert any("ujmowana w KPiR" in uwaga for uwaga in wynik_b.uwagi), wynik_b.uwagi
    wpis = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'"
    ).fetchall()
    assert [(w[0], w[1], w[2]) for w in wpis] == [(2026, "2026-11", "2027-01-15")]
    assert Decimal(wpis[0][3]) == Decimal("1228.80")


def test_usuniecie_domykajacej_wplaty_zdejmuje_oba_odwrocenia_nkup(spolka):
    """Spółka, pracownica 6000,00 za 2026-11 (wypłata 05.01.2027) i 2026-12 (wypłata 08.01.2027), jak w
    `test_nkup_dwoch_list_dra_ujmuje_kazdy_miesiac_osobno`. Nkup 16.02.2027: dwie różnice po 1228,80 zł (122880 gr),
    z datami 30.11.2026 i 31.12.2026. Pełna wpłata 5034,74 zł tego dnia odwraca oba: dwa odwrócenia po 122880 gr.
    Usunięcie tej wpłaty zdejmuje oba odwrócenia (żadna inna wpłata nie domyka należnych), a dwie różnice nkup zostają:
    0 odwróceń, 2 różnice nkup, 2 wiersze `nkup_dra`. Nic nie przywraca, bo wszystkie miesiące są już ujęte."""
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-11", wyplata="2027-01-05", numer="11/2026")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-12", wyplata="2027-01-08", numer="12/2026")
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2027-01", dzisiaj=date(2027, 2, 16)
    )
    wynik = _zaplac_dra(cfg, conn, okres="2027-01", data_tekst="2027-02-16", kwota_tekst="5034,74")
    assert len(_odwrocenia_nkup(conn)) == 2

    uslugi_podatki.usun_wplate(cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"))

    assert _odwrocenia_nkup(conn) == []
    assert _roznice_nkup(conn) == 2
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 2


def test_nkup_miesiac_bez_skladek_platnika_nie_blokuje_reszty_dra(spolka, monkeypatch):
    """Spółka, DRA 2027-01 z dwiema listami, każda osoba na jednej liście w miesiącu. Pracownica 6000,00 za 2026-11
    (wypłata 05.01.2027). Członek zarządu z powołania 2000,00 za 2026-12 (wypłata 08.01.2027); umowa zarządu zaczyna się
    01.12.2026, więc nie obejmuje 2026-11. Składki płatnika pracownicy 1228,80 zł (ręcznie: E 9,76 % × 6000 = 585,60,
    R 6,5 % × 6000 = 390,00, W 1,67 % × 6000 = 100,20, FP+FS 2,45 % × 6000 = 147,00, FGŚ 0,1 % × 6000 = 6,00; suma
    585,60 + 390,00 + 100,20 + 147,00 + 6,00 = 1228,80). Członek zarządu bez zlecenia płaci tylko zdrowotną, więc składki
    płatnika jego listy wynoszą 0 zł (ta sama reguła, co 1769,70 w `spolka_z_lista`). Miesiąc 2026-12 ma więc składki
    płatnika 0 zł, a nkup go nie obejmuje.
    Nkup ujmuje się 16.02.2027 wyłącznie za 2026-11: jedna różnica 122880 gr (1228,80 zł) z datą 30.11.2026. Przed
    poprawką grupa 2026-12 z kwotą 0 trafiała do zapisu, a zapis odmawiał kwoty 0 i cofał całą transakcję."""
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    _naleznosc_stala(monkeypatch, "2517.37")
    pracownica = _umowa(
        cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_do_tekst="2026-11-30"
    )
    zarzad = _umowa(
        cfg, conn, kontekst, imie="Piotr", nazwisko="Zarzad", pesel=PESEL_ZARZAD, rodzaj="powolanie",
        zarzad_inny_platnik=False, kod_tytulu="225000", naleznosc_nieokreslona=True,
        obowiazuje_od_tekst="2026-12-01",
    )
    _lista_jednej_osoby(cfg, conn, pracownica, miesiac="2026-11", wyplata="2027-01-05", numer="11/2026")
    _lista_jednej_osoby(
        cfg, conn, zarzad, miesiac="2026-12", wyplata="2027-01-08", numer="12/2026", brutto="2000.00"
    )

    roznice = uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2027-01", dzisiaj=date(2027, 2, 16)
    )

    assert len(roznice) == 1
    assert conn.execute(
        "SELECT data_ujecia, kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
    ).fetchall() == [("2026-11-30", 122880)]
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 1


def test_nkup_jedna_wplata_w_terminie_zdejmuje_oba_nkup_dra(spolka, monkeypatch):
    """Wariant z recenzji: nkup dwóch miesięcy (2026-11 i 2026-12, jak w `test_nkup_dwoch_list_dra_ujmuje_kazdy_miesiac_osobno`)
    ujęty 16.02.2027. Wpłata 5034,74 zł z 15.01.2027 (w terminie) wpisana później domyka należne, więc zdejmuje oba nkup:
    po 122880 gr każdy, razem 245760 gr. Składki w terminie wyłączają nkup (art. 15 ust. 4h CIT)."""
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-11", wyplata="2027-01-05", numer="11/2026")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-12", wyplata="2027-01-08", numer="12/2026")
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2027-01", dzisiaj=date(2027, 2, 16)
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT data_ujecia, kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup' ORDER BY data_ujecia"
    ).fetchall()] == [("2026-11-30", 122880), ("2026-12-31", 122880)]

    _zaplac_dra(cfg, conn, okres="2027-01", data_tekst="2027-01-15", kwota_tekst="5034,74")

    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0


def test_zatwierdzenie_czesciowej_wplaty_do_terminu_zostawia_uwage_bez_wpisu(jdg_bez_zatwierdzonej_listy, monkeypatch):
    """JDG, pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), lista robocza. Wpłata 900,00 zł z 15.01.2027 zapisana
    przed zatwierdzeniem. Należne DRA przypięte na 2517,37 zł, więc 900 zł nie domyka ich nawet w terminie. Zatwierdzenie
    przechodzi, a uwaga mówi, że KPiR nie dostaje wpisu, z kwotą wpłaty. Przed poprawką zatwierdzenie tej gałęzi nie
    miało zdania o odmowie w ogóle: wynik nie miał tej uwagi."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    _naleznosc_stala(monkeypatch, "2517.37")
    kontekst = kontekst_testowy("lista płac")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000.00", godziny_tekst=None
    )
    _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="900,00")

    wynik = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    assert any("nie są ujmowane w KPiR przy zatwierdzeniu" in uwaga and "900" in uwaga for uwaga in wynik.uwagi), wynik.uwagi
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'") == 0


def test_wplata_przed_zatwierdzeniem_spolki_cywilnej_dostaje_kol15(spolka_cywilna_bez_zatwierdzonej_listy, monkeypatch):
    """Spółka cywilna (tor KPiR, bez ksiąg handlowych), pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), lista robocza.
    Wpłata 5000,00 zł z 15.01.2027 (w terminie) zapisana przed zatwierdzeniem, więc bez wpisu. Należne DRA przypięte na
    2517,37 zł (rachunek w `test_wplata_jdg_dzien_domkniecia_datuje_kol15_nie_dniem_wpisu`), 5000 pokrywa je w terminie.
    Kol. 15 to składki płatnika listy, 1228,80 zł, w miesiącu należności 2026-11 z datą 15.01.2027. Przed poprawką
    predykat zatwierdzenia wyłączał każdą formę inną niż JDG, więc wpis nie powstawał."""
    cfg, conn = spolka_cywilna_bez_zatwierdzonej_listy
    _naleznosc_stala(monkeypatch, "2517.37")
    kontekst = kontekst_testowy("lista płac")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000.00", godziny_tekst=None
    )
    wplata = _zaplac(cfg, conn, data_tekst="2027-01-15", kwota_tekst="5000,00")
    assert wplata.kpir_wpis_id is None

    wynik = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    assert any("ujmowana w KPiR przy zatwierdzeniu" in uwaga for uwaga in wynik.uwagi), wynik.uwagi
    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'"
    ).fetchall()
    assert [(w[0], w[1], w[2]) for w in wpisy] == [(2026, "2026-11", "2027-01-15")]
    assert Decimal(wpisy[0][3]) == Decimal("1228.80")


@pytest.fixture
def spolka_cywilna_bez_zatwierdzonej_listy(tmp_path: Path):
    """Spółka cywilna: forma `sp_cywilna`, tor KPiR, bez zatwierdzonej listy. Te same ustawienia co JDG."""
    cfg = _cfg_dra(tmp_path, forma="sp_cywilna")
    cfg.dane_surowe["zus"]["rachunek_skladkowy"] = _RACHUNEK_ZUS
    conn = db.polacz(tmp_path / "sc.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=_START, wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_od_2025(tmp_path: Path):
    """Spółka z o.o. działająca od 1.01.2025, z okresami obrotowymi 2025, 2026 i 2027 oraz planem kont i rachunkiem ZUS.
    Kopia `spolka` z innym początkiem: lista za grudzień 2025 wymaga działalności i okresu 2025."""
    start = date(2025, 1, 1)
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka25",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    with open(wynik.plik_config, "a", encoding="utf-8") as plik:
        plik.write(
            f'\n[zus]\nnazwa_skrocona_platnika = "{_NAZWA_SKROCONA}"\n'
            f'rachunek_skladkowy = "{_RACHUNEK_ZUS}"\n'
        )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2025", data_od=start, data_do=date(2025, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        uchwala_data=date(2024, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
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
        obowiazuje_od=start,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2025",
    )
    potwierdz_stawke_cit_testowo(conn)
    yield cfg, conn
    conn.close()


def test_nkup_dwoch_lat_kazda_lista_do_swojego_okresu(spolka_od_2025, monkeypatch):
    """Spółka od 1.01.2025, pracownica 6000,00 (umowa o pracę od 1.01.2025). Lista za 2025-12 (wypłata 08.01.2026) idzie
    do DRA 2026-01 (termin 15.02.2026), lista za 2026-01 (wypłata 09.02.2026) do DRA 2026-02 (termin 15.03.2026).
    Składki płatnika każdej listy 1228,80 zł (ręcznie, jak w `test_nkup_dwoch_list_dra_ujmuje_kazdy_miesiac_osobno`).
    Termin 15.02.2026 wypada w niedzielę, przesuwa się na 16.02.2026; nkup ujmuje się 17.02.2026 i 17.03.2026, po terminie. Różnica za 2025-12 ma datę 31.12.2025 i okres
    obrotowy „2025”, za 2026-01 datę 31.01.2026 i okres „2026”. Przed poprawką każdy nkup dostawał okres wybrany dla
    całej DRA, więc różnica za 2025-12 trafiałaby do okresu 2026."""
    cfg, conn = spolka_od_2025
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    _naleznosc_stala(monkeypatch, "5034.74")
    umowa_id = _umowa(
        cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01"
    )
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2025-12", wyplata="2026-01-08", numer="12/2025")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-01", wyplata="2026-02-09", numer="01/2026")

    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2026-01", dzisiaj=date(2026, 2, 17)
    )
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2026-02", dzisiaj=date(2026, 3, 17)
    )

    wiersze = conn.execute(
        "SELECT r.data_ujecia, o.nazwa, r.kwota_grosze FROM roznica_podatkowa AS r "
        "JOIN okres_obrotowy AS o ON o.id = r.okres_id WHERE r.rodzaj = 'nkup' ORDER BY r.data_ujecia"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("2025-12-31", "2025", 122880), ("2026-01-31", "2026", 122880)]

def test_decyzja_kol15_dla_wplaty_i_zatwierdzenia_dzieli_ta_sama_regule(jdg_bez_zatwierdzonej_listy, monkeypatch):
    """Jedna reguła ujęcia (`_decyzja_kol15_dra`) dla wpłaty i zatwierdzenia: ta sama lista i te same wpłaty
    dają ten sam dzień, miesiąc i kwotę. JDG (forma `jdg`, dzień DRA 20.) ma termin DRA za 2026-12 na 20.01.2027.
    Pracownica 6000,00 za 2026-11 (wypłata 10.12.2026), zatwierdzona. Wpłata 2517,37 zł z 16.01.2027 jest w terminie
    i domyka należne przypięte na 2517,37 zł. Pracownik w terminie idzie do miesiąca należności
    (`_skladki_do_kpir`, w_terminie=True): kol. 15 za 2026-11 = 1228,80 zł z datą 16.01.2027.
    Przed poprawką wpłata i zatwierdzenie miały dwie osobne kopie reguły i mogły się rozjechać w dacie albo miesiącu."""
    cfg, conn = jdg_bez_zatwierdzonej_listy
    _naleznosc_stala(monkeypatch, "2517.37")
    kontekst = kontekst_testowy("lista płac")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-12-10", numer_tekst="11/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000.00", godziny_tekst=None
    )
    _zaplac(cfg, conn, data_tekst="2027-01-16", kwota_tekst="2517,37")

    wynik = uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol15_pozostale_wydatki FROM kpir_wpis WHERE kol4_nr_dowodu = 'DRA 2026-12'"
    ).fetchall()
    assert [(w[0], w[1], w[2]) for w in wpisy] == [(2026, "2026-11", "2027-01-16")], wynik.uwagi
    assert Decimal(wpisy[0][3]) == Decimal("1228.80")


def test_przywrocenie_nkup_za_zamkniety_okres_odmawia_bez_zapisu(spolka_od_2025, monkeypatch):
    """Spółka od 1.01.2025, DRA 2026-02 z dwiema listami: 2025-12 (wypłata 09.02.2026, nkup za 31.12.2025, okres 2025)
    i 2026-01 (wypłata 09.02.2026, nkup za 31.01.2026, okres 2026). Należne 2 × 2517,37 = 5034,74 zł (przypięte, rachunek
    w `test_nkup_dwoch_lat_kazda_lista_do_swojego_okresu`). Nkup ujęty 17.03.2026 (po terminie 16.03.2026): dwie różnice po 122880 gr.
    Wpłata 5034,74 zł z 10.03.2026 (w terminie 15.03.2026) zdejmuje oba nkup. Okres 2025 zamknięty. Usunięcie tej
    wpłaty wywołuje przywrócenie: brakujący nkup za 2025-12 trafia do zamkniętego okresu, więc przywrócenie odmawia
    zdaniem „nie został ujęty” i nie zapisuje żadnego nkup (0 różnic nkup, 0 wierszy nkup_dra). Wpłata sama się usuwa,
    bo odmowa przywrócenia nie cofa usunięcia wpłaty. Uruchomienie: niesprawdzone, wynik pokaże wspólny bieg."""
    cfg, conn = spolka_od_2025
    kontekst = kontekst_testowy("lista płac")
    _stopa(cfg, conn, kontekst)
    _naleznosc_stala(monkeypatch, "5034.74")
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2025-12", wyplata="2026-02-09", numer="12/2025")
    _lista_jednej_osoby(cfg, conn, umowa_id, miesiac="2026-01", wyplata="2026-02-09", numer="01/2026")
    uslugi_place.ujmij_nkup_skladek_spolki(
        cfg, conn, kontekst=kontekst_testowy("nkup"), okres="2026-02", dzisiaj=date(2026, 3, 17)
    )
    assert _roznice_nkup(conn) == 2

    wynik = _zaplac_dra(cfg, conn, okres="2026-02", data_tekst="2026-03-10", kwota_tekst="5034,74")
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0

    okres_2025 = next(o for o in uslugi_ksiegi.okresy(conn) if o.nazwa == "2025")
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres_2025.id)

    zdanie = uslugi_podatki.usun_wplate(
        cfg, conn, wynik.wplata_id, kontekst=kontekst_testowy("usunięcie wpłaty"), dzisiaj=date(2026, 3, 17)
    )

    assert zdanie is not None and "nie został ujęty" in zdanie and "„2025” jest zamknięty" in zdanie, zdanie
    assert _roznice_nkup(conn) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM nkup_dra") == 0

