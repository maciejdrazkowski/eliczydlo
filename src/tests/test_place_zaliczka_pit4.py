"""Zaliczka PIT-4 płatnika miesięcznie (płace E4a): termin w terminarzu, pozycja w skrzynce,
zaległość przy braku wpłaty i kod QR na mikrorachunek.

Przepisy (źródło: ustawa o PIT, t.j. Dz.U. 2026 poz. 592, plik `/var/tmp/pit-tj-592.txt`):
- art. 38 ust. 1 i art. 42 ust. 1: „przekazują … kwoty pobranych zaliczek na podatek … w terminie
  do 20 dnia miesiąca następującego po miesiącu, w którym pobrano zaliczki … na rachunek urzędu
  skarbowego”. Miesiąc pobrania to miesiąc wypłaty z listy, nie miesiąc należności.
- art. 12 § 5 Ordynacji podatkowej (przez `terminarz.model.przesun_na_dzien_roboczy`): termin
  przypadający w sobotę przechodzi na najbliższy dzień roboczy.
- wykaz MF (rozporządzenie z 17.11.2026, Dz.U. 2026 poz. 1510, część II, Lp. 2): symbol „PIT-4R”.

Liczby oczekiwane policzone ręcznie z przepisów (te same co w `test_place_pit4r.py`):
- pracownik 6000,00, umowa o pracę z PIT-2: KUP 250, podstawa PIT 4927; 12% = 591,24; −300 (art. 27 ust. 1)
  = 291,24 → zaliczka 291;
- zleceniobiorca 3000,00, bez PIT-2: składki 337,80, KUP 20% z 2662,20 = 532,44, podstawa 2129,76 →
  2130; 12% = 255,60 → zaliczka 256 (art. 41 ust. 1, bez kwoty zmniejszającej);
- członek zarządu 5000,00 bez PIT-2: KUP 250, podstawa 4750; 12% = 570 → zaliczka 570.
Suma zaliczek za wypłatę 10.12.2026: 291 + 256 + 570 = 1117.

Dane fikcyjne: PESEL-e z poprawną sumą kontrolną, NIP testowy z `tests.conftest`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import mikrorachunek
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat, potwierdz_stawke_cit_testowo

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_NAZWA_SKROCONA = "PRZYKLAD SP Z O O"
#: Fikcyjny rachunek składkowy (poprawna suma kontrolna), jak w `test_place_wplaty.py`.
_RACHUNEK_ZUS = "74101000712222111111111100"
#: Kod urzędu skarbowego z configu testowego (szablon `inicjacja` zostawia pole puste).
_KOD_URZEDU = "1472"

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20
PESEL_ZARZAD = "78030500007"  # 1978-03-05

#: Lista za 2026-11 wypłacona 2026-12-10: pracownik, zleceniobiorca i zarząd.
_GRUDZIEN = (
    ("pracownik", "6000,00"),
    ("zlecenie", "3000,00"),
    ("zarzad", "5000,00"),
)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 (i 2027 na wpłaty stycznia), planem kont,
    rachunkiem składkowym ZUS i kodem urzędu skarbowego (mikrorachunek potrzebuje odbiorcy)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = Path(wynik.plik_config)
    tekst = plik.read_text(encoding="utf-8")
    assert tekst.count('kod_urzedu_skarbowego = ""') == 1
    tekst = tekst.replace('kod_urzedu_skarbowego = ""', f'kod_urzedu_skarbowego = "{_KOD_URZEDU}"')
    plik.write_text(
        tekst + f'\n[zus]\nnazwa_skrocona_platnika = "{_NAZWA_SKROCONA}"\n'
        f'rachunek_skladkowy = "{_RACHUNEK_ZUS}"\n',
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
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


def _godziny_zlecenia(conn, umowa_id: int, brutto_tekst: str) -> str | None:
    """Godziny pozycji zlecenia w teście: brutto // 40, czyli stawka 40 zł za godzinę (powyżej
    minimum 31,40 zł z 2026 r. i 32,30 zł z 2027 r.). Dla umowy innej niż zlecenie None."""
    rodzaj = conn.execute("SELECT rodzaj FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    if rodzaj != "umowa_zlecenia":
        return None
    return str(int(Decimal(brutto_tekst.replace(",", ".")) // 40))


def _umowy(cfg, conn, kontekst, *, naleznosc_zlecenia: str | None = None) -> dict[str, int]:
    """Stopa wypadkowa i trzy umowy: pracownik z PIT-2, zlecenie bez PIT-2, zarząd bez PIT-2."""
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    wspolne = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "obowiazuje_od_tekst": "2026-01-01",
        "obowiazuje_do_tekst": None,
        "wynagradzany": True,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
    }
    pracownik = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        kod_tytulu="011000",
        kup="podstawowe",
        zarzad_inny_platnik=None,
        pit2=True,
        **wspolne,
        wymiar_etatu="1/1",
    )
    zlecenie = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        zarzad_inny_platnik=None,
        pit2=False,
        **wspolne,
        naleznosc_umowy_tekst=naleznosc_zlecenia,
    )
    zarzad = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_ZARZAD,
        rodzaj="powolanie",
        kod_tytulu="225000",
        kup="podstawowe",
        zarzad_inny_platnik=False,
        pit2=False,
        naleznosc_nieokreslona=True,
        **wspolne,
    )
    return {"pracownik": pracownik, "zlecenie": zlecenie, "zarzad": zarzad}


def _lista(
    cfg,
    conn,
    kontekst,
    umowy: dict[str, int],
    *,
    miesiac: str,
    wyplata: str,
    pozycje: tuple[tuple[str, str], ...],
    zatwierdz: bool = True,
) -> int:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=wyplata,
        numer_tekst=miesiac,
    )
    for nazwa, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowy[nazwa],
            brutto_tekst=brutto,
            godziny_tekst=_godziny_zlecenia(conn, umowy[nazwa], brutto),
        )
    if zatwierdz:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    return lista_id


def _pit4_terminy(cfg, conn, dzisiaj: date):
    return [t for t in skrzynka.terminy_podmiotu(cfg, conn, dzisiaj) if "(PIT-4, art. 38 ust. 1 i art. 42 ust. 1" in t.opis]


# --- termin i kwota z listy ---------------------------------------------------


def test_zaliczki_z_listy_grudniowej_daja_1117_i_termin_20_stycznia(spolka):
    # 291 (pracownik) + 256 (zlecenie) + 570 (zarząd) = 1117; wypłata 10.12.2026 → termin
    # 20.01.2027 (środa, bez przesunięcia).
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)

    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("1117")}
    terminy = _pit4_terminy(cfg, conn, date(2026, 12, 15))
    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2027, 1, 20), date(2027, 1, 20))]
    assert "za wypłaty 2026-12" in terminy[0].opis


def test_termin_pit4_przesuwa_sie_z_soboty_na_poniedzialek(spolka):
    # Wypłata 10.01.2027 → zaliczki za styczeń 2027, termin 20.02.2027. To sobota, więc termin
    # przechodzi na poniedziałek 22.02.2027 (art. 12 § 5 Ordynacji podatkowej). Pracownik: 291.
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst)
    _lista(
        cfg,
        conn,
        kontekst,
        umowy,
        miesiac="2026-12",
        wyplata="2027-01-10",
        pozycje=(("pracownik", "6000,00"),),
    )
    terminy = _pit4_terminy(cfg, conn, date(2027, 1, 11))
    assert [(t.data, t.data_ustawowa) for t in terminy] == [
        (date(2027, 2, 22), date(2027, 2, 20))
    ]
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("291")}


def test_lista_robocza_nie_daje_terminu_ani_kwoty(spolka):
    # Art. 42 ust. 1 mówi o pobranych zaliczkach; zanim lista jest zatwierdzona, nic nie pobrano.
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(
        cfg,
        conn,
        kontekst,
        umowy,
        miesiac="2026-11",
        wyplata="2026-12-10",
        pozycje=_GRUDZIEN,
        zatwierdz=False,
    )
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {}
    assert _pit4_terminy(cfg, conn, date(2026, 12, 15)) == []


# --- zaległość i wpłata ------------------------------------------------------


def _zaleglosc_pit4(cfg, conn, dzisiaj: date):
    pozycje = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj).pozycje
    return [p for p in pozycje if p.obowiazek == "Zaliczka PIT-4"]


def test_brak_wplaty_po_terminie_daje_zaleglosc_czesciowa_wplata_ja_zmniejsza(spolka):
    # Termin 20.01.2027. W dniu terminu nic jeszcze nie jest zaległe (art. 42 ust. 1: „do 20”).
    # 21.01.2027 bez wpłaty: zaległość 1117. Wpłata 1000 zostawia 117; pełna 1117 zamyka.
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)

    assert _zaleglosc_pit4(cfg, conn, date(2027, 1, 20)) == []

    zal = _zaleglosc_pit4(cfg, conn, date(2027, 1, 21))
    assert len(zal) == 1
    assert zal[0].brakuje == Decimal("1117")
    assert zal[0].termin == date(2027, 1, 20)
    assert zal[0].dni_po_terminie == 1

    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("1000"),
    )
    assert _zaleglosc_pit4(cfg, conn, date(2027, 1, 21))[0].brakuje == Decimal("117")

    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 21),
        okres="2026-12",
        kwota=Decimal("117"),
    )
    assert _zaleglosc_pit4(cfg, conn, date(2027, 1, 22)) == []


# --- kod QR na mikrorachunek -------------------------------------------------


def test_qr_zaliczek_pit4_niesie_1117_na_mikrorachunek_z_symbolem_pit4r(spolka):
    # Odbiorca: mikrorachunek podatkowy z NIP (`mikrorachunek.numer`), kwota 1117,00 → "|111700|",
    # symbol „PIT-4R” z wykazu MF i okres 26M12 (przelew za grudzień 2026).
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)

    wynik = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        kontekst=kontekst_testowy("qr"),
        dzisiaj=date(2027, 1, 15),
    )
    assert wynik.kwota == Decimal("1117")
    assert wynik.rachunek == mikrorachunek.numer(NIP_TESTOWY)[2:]
    assert wynik.tytul == f"PIT-4R 26M12 / NIP {NIP_TESTOWY}"
    assert "|111700|" in wynik.lancuch


def test_qr_zaliczek_pit4_odmowa_bez_zatwierdzonej_listy_za_miesiac(spolka):
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)
    with pytest.raises(PodatkiError, match="zaliczka_pit4") as blad:
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2027-01",
            podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
            kontekst=kontekst_testowy("qr"),
            dzisiaj=date(2027, 1, 15),
        )
    assert blad.value.kod == "przelew_qr.brak_pozycji"


def test_qr_zaliczek_pit4_odmowa_gdy_wyrownane(spolka):
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 19),
        okres="2026-12",
        kwota=Decimal("1117"),
    )
    with pytest.raises(PodatkiError, match="wyrównane"):
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-12",
            podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
            kontekst=kontekst_testowy("qr"),
            dzisiaj=date(2027, 1, 20),
        )


# --- krok 6: zobowiązania płatnika w „płatnościach miesiąca” -------------------
#
# Lista za 2026-11 (`_GRUDZIEN`), wypłata 10.12.2026, okres kroku 6 2026-12:
# - zaliczka PIT-4 1117 (291 + 256 + 570), termin 20.01.2027;
# - DRA IV.37 2774,10 (pracownik i zlecenie: 585,60 + 292,80 + 585,60 + 292,80 + 90 + 45
#   + 390 + 195 + 147 + 100,20 + 50,10) + VI.07 1155,57 (zdrowotna 465,97 + 239,60 + 450,00,
#   zarząd 5000 × 9%) + VII.03 156,00 (147 + 6 + 3) = 4085,67, termin 15.01.2027 (spółka).
# Razem płatnika 1117 + 4085,67 = 5202,67.

_KROK6_PIT4_KWOTA = Decimal("1117")
_KROK6_DRA_KWOTA = Decimal("4085.67")


def _krok6(cfg, conn, dzisiaj: date):
    return uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=dzisiaj)


def _pozycja_platnika(wynik, rodzaj: str):
    pozycje = [p for p in wynik.pozycje if p.rodzaj == rodzaj]
    assert len(pozycje) == 1, f"rodzaj {rodzaj}: {len(pozycje)} pozycji"
    return pozycje[0]


def _lista_grudniowa(cfg, conn):
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="3000,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_GRUDZIEN)


def test_krok6_bez_listy_nie_ma_zobowiazan_platnika(spolka):
    cfg, conn = spolka
    wynik = _krok6(cfg, conn, date(2027, 1, 15))
    assert [p for p in wynik.pozycje if p.rodzaj in uslugi_rozliczenie.RODZAJE_PLATNIKA] == []


def test_krok6_pozycje_platnika_maja_kwoty_terminy_z_listy(spolka):
    cfg, conn = spolka
    _lista_grudniowa(cfg, conn)
    wynik = _krok6(cfg, conn, date(2027, 1, 15))
    pit4 = _pozycja_platnika(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT4)
    dra = _pozycja_platnika(wynik, podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)
    assert pit4.kwota == _KROK6_PIT4_KWOTA
    assert pit4.termin == "2027-01-20"
    assert dra.kwota == _KROK6_DRA_KWOTA
    assert dra.termin == "2027-01-15"


def test_krok6_razem_rosnie_o_zobowiazania_platnika_a_zostaje_liczy_je_jak_inne(spolka):
    cfg, conn = spolka
    # Profil VAT i nadwyżka za grudzień wpisana przez człowieka (zero). Bez któregokolwiek kwota VAT jest nieznana,
    # a z obojgiem „razem” i „zostaje” są liczone.
    oznacz_profil_vat(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst_testowy("krok 6 razem"))
    przed = _krok6(cfg, conn, date(2027, 1, 15))
    _lista_grudniowa(cfg, conn)
    po = _krok6(cfg, conn, date(2027, 1, 15))
    suma = _KROK6_PIT4_KWOTA + _KROK6_DRA_KWOTA
    assert po.razem - przed.razem == suma
    assert po.pozostalo - przed.pozostalo == suma


def test_krok6_wplata_pit4_zmniejsza_zostalo_o_zaplacona_kwote(spolka):
    cfg, conn = spolka
    # Profil VAT i nadwyżka za grudzień wpisana przez człowieka (zero), jak w kroku 6 z kwotą VAT.
    oznacz_profil_vat(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst_testowy("krok 6 wplata"))
    _lista_grudniowa(cfg, conn)
    przed = _krok6(cfg, conn, date(2027, 1, 19))
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 19),
        okres="2026-12",
        kwota=Decimal("1000"),
    )
    po = _krok6(cfg, conn, date(2027, 1, 19))
    pit4 = _pozycja_platnika(po, podatki_wplaty.RODZAJ_ZALICZKA_PIT4)
    assert pit4.zaplacono == Decimal("1000")
    assert pit4.status == "czesciowo"
    assert po.zarejestrowano - przed.zarejestrowano == Decimal("1000")
    # `przed` jest już po zatwierdzeniu listy: wpłata 1000 zmniejsza zostaje dokładnie o 1000.
    assert po.pozostalo - przed.pozostalo == -Decimal("1000")


def test_krok6_qr_niesie_te_sama_kwote_co_pozycja(spolka):
    cfg, conn = spolka
    _lista_grudniowa(cfg, conn)
    wynik_pit4 = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        kontekst=kontekst_testowy("qr"),
        dzisiaj=date(2027, 1, 15),
    )
    assert wynik_pit4.kwota == _KROK6_PIT4_KWOTA
    assert "|111700|" in wynik_pit4.lancuch
    wynik_dra = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        kontekst=kontekst_testowy("qr"),
        dzisiaj=date(2027, 1, 15),
    )
    assert wynik_dra.kwota == _KROK6_DRA_KWOTA
    assert wynik_dra.rachunek == _RACHUNEK_ZUS
    assert "|408567|" in wynik_dra.lancuch


# --- zryczałtowany podatek z zlecenia do 200 zł (PIT-8AR) -------------------------------------
#
# Lista za 2026-11 wypłacona 2026-12-10: jedno zlecenie 200,00 zł (art. 30 ust. 1 pkt 5a ustawy o PIT,
# ryczałt 12 %). Liczone ręcznie: 200,00 × 12 % = 24 zł. Termin 20.01.2027 (art. 42 ust. 1 ustawy o PIT),
# bo 20.01.2027 to środa. Zaliczki PIT-4 z tej listy nie ma: ryczałt nie jest zaliczką.

_RYCZALT_ZLECENIA = (("zlecenie", "200,00"),)
_RYCZALT_PODATEK = Decimal("24")
_RYCZALT_OBOWIAZEK = "PIT-8AR (zlecenia 12 %)"


def _lista_ryczaltu(cfg, conn) -> None:
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="200,00")
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=_RYCZALT_ZLECENIA)


def _pit8ar_zaleglosci(cfg, conn, dzisiaj: date):
    pozycje = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj).pozycje
    return [p for p in pozycje if p.obowiazek == _RYCZALT_OBOWIAZEK]


def _pit8ar_terminy(cfg, conn, dzisiaj: date):
    return [t for t in skrzynka.terminy_podmiotu(cfg, conn, dzisiaj) if "(PIT-8AR, art. 30 ust. 1 pkt 5a" in t.opis]


PESEL_ZLECENIUSZ_DRUGI = "86060600002"  # 1986-06-06, suma kontrolna zgodna


def _zleceniobiorca_drugi(cfg, conn, kontekst, *, naleznosc_umowy_tekst: str | None = None) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_ZLECENIUSZ_DRUGI,
        imie="Beata",
        nazwisko="Testowa",
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        zarzad_inny_platnik=None,
        pit2=False,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
    )


# Dwa zlecenia w jednym miesiącu: lista pobiera 12 % z każdej pozycji osobno, zaokrąglone do złotego.
# 105 zł: 12,60 → 13 zł, razem 26 zł. 103 zł: 12,36 → 12 zł, razem 24 zł. 12 % od sumy (210 zł i 206 zł)
# dałoby 25,20 → 25 zł i 24,72 → 25 zł, czyli kwotę inną niż pobrana z list.
@pytest.mark.parametrize("brutto, pobrano", [("105,00", Decimal("26")), ("103,00", Decimal("24"))])
def test_pit8ar_to_suma_podatku_pobranego_na_listach_nie_12_procent_od_sumy(spolka, brutto, pobrano):
    cfg, conn = spolka
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia=brutto)
    umowy["zlecenie_drugi"] = _zleceniobiorca_drugi(cfg, conn, kontekst, naleznosc_umowy_tekst=brutto)
    _lista(
        cfg,
        conn,
        kontekst,
        umowy,
        miesiac="2026-11",
        wyplata="2026-12-10",
        pozycje=(("zlecenie", brutto), ("zlecenie_drugi", brutto)),
    )
    assert place_lista.podatek_ryczaltu_po_miesiacu_wyplaty(conn) == {"2026-12": pobrano}
    assert uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn) == {"2026-12": pobrano}
    pit8ar = _pozycja_platnika(_krok6(cfg, conn, date(2027, 1, 15)), podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR)
    assert pit8ar.kwota == pobrano
    assert pit8ar.zaplacono == Decimal("0")


def test_ryczalt_zlecenia_jest_w_podatku_ryczaltu_a_nie_w_zaliczce_pit4(spolka):
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {}
    assert uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn) == {"2026-12": _RYCZALT_PODATEK}


def test_krok6_ryczalt_zlecenia_to_osobne_zobowiazanie_pit8ar(spolka):
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    wynik = _krok6(cfg, conn, date(2027, 1, 15))
    pit8ar = _pozycja_platnika(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR)
    assert pit8ar.kwota == _RYCZALT_PODATEK
    assert pit8ar.termin == "2027-01-20"
    assert pit8ar.zaplacono == Decimal("0")
    assert pit8ar.tytul_przelewu == f"PIT-8AR 26M12 / NIP {NIP_TESTOWY}"
    assert [p for p in wynik.pozycje if p.rodzaj == podatki_wplaty.RODZAJ_ZALICZKA_PIT4] == []


def test_termin_pit8ar_w_skrzynce_to_20_stycznia_z_listy(spolka):
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    terminy = _pit8ar_terminy(cfg, conn, date(2026, 12, 22))
    assert [t.data for t in terminy] == [date(2027, 1, 20)]
    assert "za wypłaty 2026-12" in terminy[0].opis


def test_zaleglosc_pit8ar_po_terminie_i_wplata_ja_zmniejsza(spolka):
    # 20.01.2027 jeszcze nie zaległość (art. 42 ust. 1: „do 20”). 21.01.2027 bez wpłaty: 24 zł.
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    assert _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 20)) == []
    zal = _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 21))
    assert len(zal) == 1
    assert zal[0].brakuje == _RYCZALT_PODATEK
    assert zal[0].termin == date(2027, 1, 20)

    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("10"),
    )
    assert _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 21))[0].brakuje == Decimal("14")
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=date(2027, 1, 21),
        okres="2026-12",
        kwota=Decimal("14"),
    )
    assert _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 22)) == []


def _lista_z_pracownikiem_i_ryczaltem(cfg, conn) -> None:
    # PIT-4 pracownika 6000 zł to 291 zł; zlecenie 200 zł to ryczałt 24 zł, który nie wchodzi do PIT-4.
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst, naleznosc_zlecenia="200,00")
    _lista(
        cfg,
        conn,
        kontekst,
        umowy,
        miesiac="2026-11",
        wyplata="2026-12-10",
        pozycje=(("pracownik", "6000,00"), ("zlecenie", "200,00")),
    )


def test_nadplata_pit4_przy_zaleglosci_pit8ar_wyjasnia_wplate_sprzed_poprawki(spolka):
    # Przed poprawką ryczzałt był w zaliczce PIT-4: wpłacono 315 zł (291 + 24). Teraz PIT-4 to 291 zł,
    # nadpłata 24 zł, a PIT-8AR 24 zł jest nieopłacony. Program mówi o tym, a nie przeksięgowuje wpłaty.
    cfg, conn = spolka
    _lista_z_pracownikiem_i_ryczaltem(cfg, conn)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 15),
        okres="2026-12",
        kwota=Decimal("315"),
    )
    zal = _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 21))
    assert len(zal) == 1
    assert zal[0].brakuje == _RYCZALT_PODATEK
    assert "Na PIT-4 za 2026-12 wpłacono" in zal[0].zdanie
    assert "nadpłata" in zal[0].zdanie
    assert "nie zamyka PIT-8AR" in zal[0].zdanie
    assert [p for p in uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 21)).pozycje
            if p.obowiazek == "Zaliczka PIT-4"] == []
    pit8ar = _pozycja_platnika(_krok6(cfg, conn, date(2027, 1, 21)), podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR)
    assert pit8ar.uwaga.startswith("Na PIT-4 za 2026-12 wpłacono")
    assert pit8ar.status == "nieoplacone"

    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=date(2027, 1, 21),
        okres="2026-12",
        kwota=_RYCZALT_PODATEK,
    )
    assert _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 21)) == []
    assert _pozycja_platnika(_krok6(cfg, conn, date(2027, 1, 21)), podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR).uwaga == ""


def test_nadplata_pit4_jest_w_informacjach_platnosci_miesiaca(spolka):
    # Okno i strona pokazują płatności miesiąca przez `informacje` (pod tabelą), a pole `uwaga` pozycji żaden ekran
    # nie czyta. Bez wpisu w `informacje` właściciel z nieopłaconym PIT-8AR nie widzi, że 315 zł poszło pod PIT-4.
    cfg, conn = spolka
    _lista_z_pracownikiem_i_ryczaltem(cfg, conn)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 15),
        okres="2026-12",
        kwota=Decimal("315"),
    )
    wyjasnienia = [z for z in _krok6(cfg, conn, date(2027, 1, 21)).informacje if z.startswith("Na PIT-4 za 2026-12")]
    assert len(wyjasnienia) == 1
    assert "wpłacono 315" in wyjasnienia[0]
    assert "nadpłata 24" in wyjasnienia[0]

    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=date(2027, 1, 21),
        okres="2026-12",
        kwota=_RYCZALT_PODATEK,
    )
    assert not [z for z in _krok6(cfg, conn, date(2027, 1, 21)).informacje if z.startswith("Na PIT-4")]


def test_bez_nadplaty_pit4_zaleglosc_pit8ar_nie_ma_wyjasnienia(spolka):
    cfg, conn = spolka
    _lista_z_pracownikiem_i_ryczaltem(cfg, conn)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2027, 1, 15),
        okres="2026-12",
        kwota=Decimal("291"),
    )
    zal = _pit8ar_zaleglosci(cfg, conn, date(2027, 1, 21))
    assert zal[0].brakuje == _RYCZALT_PODATEK
    assert "Na PIT-4" not in zal[0].zdanie
    assert _pozycja_platnika(_krok6(cfg, conn, date(2027, 1, 21)), podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR).uwaga == ""


def test_formularz_wplaty_oferuje_pit8ar_poza_podsumowaniem_roku(spolka):
    # Okno i strona biorą listę wyboru z `dane_ewidencji_wplat`. PIT-8AR jest na niej, a w podsumowaniu roku
    # nie ma go, tak jak PIT-4 (ewidencja roku liczy zaliczki miesięczne z toru PIT).
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    dane = uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026)
    assert dict(dane.rodzaje)[podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR] == podatki_wplaty.NAZWY_RODZAJOW[
        podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR
    ]
    assert podatki_wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA in dict(dane.rodzaje)
    assert podatki_wplaty.NAZWY_RODZAJOW[podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR] not in dane.podsumowanie


def test_qr_pit8ar_niesie_24_zl_na_mikrorachunek_z_symbolem_pit8ar(spolka):
    # Kwota 24,00 zł w groszach, co najmniej sześć cyfr → "|002400|"; odbiorca mikrorachunek z NIP; symbol PIT-8AR z wykazu MF, okres 26M12.
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    wynik = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        kontekst=kontekst_testowy("qr"),
        dzisiaj=date(2027, 1, 15),
    )
    assert wynik.kwota == _RYCZALT_PODATEK
    assert wynik.rachunek == mikrorachunek.numer(NIP_TESTOWY)[2:]
    assert wynik.tytul == f"PIT-8AR 26M12 / NIP {NIP_TESTOWY}"
    assert "|002400|" in wynik.lancuch


# --- pozycja listy bez rodzaju umowy (sprzed migracji 0343) -----------------------------------------
#
# Liczby policzone z ustaw: pracownik 6000,00 to PIT-4 291 zł (jak wyżej). Lista za 2026-11 (wypłata 10.12.2026)
# traci rodzaj pozycji, więc miesiąc 2026-12 nie ma kwoty PIT-4 ani PIT-8AR i dostaje jeden komunikat z poleceniem.
# Lista za 2026-12 (wypłata 10.01.2027) jest w normalnym stanie: PIT-4 za 2027-01 to 291 zł i ma termin 20.02.2027.


def _lista_z_pozycja_bez_rodzaju(cfg, conn) -> int:
    """Zwraca numer pozycji bez rodzaju umowy (lista za 2026-11), której rodzaj zniknął jak sprzed migracji 0343."""
    kontekst = kontekst_testowy("lista")
    umowy = _umowy(cfg, conn, kontekst)
    lista = _lista(
        cfg, conn, kontekst, umowy, miesiac="2026-11", wyplata="2026-12-10", pozycje=(("pracownik", "6000,00"),)
    )
    pozycja = conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista,)).fetchone()[0]
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))
    _lista(cfg, conn, kontekst, umowy, miesiac="2026-12", wyplata="2027-01-10", pozycje=(("pracownik", "6000,00"),))
    return pozycja


def test_sumy_pomijaja_miesiac_bez_rodzaju_zamiast_odmawiac_calej_bazy(spolka):
    cfg, conn = spolka
    pozycja = _lista_z_pozycja_bez_rodzaju(cfg, conn)
    assert place_lista.okresy_bez_rodzaju(conn) == {"2026-12": (pozycja,)}
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("291")}
    assert uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn) == {}


def test_zaleglosci_bez_rodzaju_daja_wpis_z_poleceniem_zamiast_kwoty(spolka):
    cfg, conn = spolka
    pozycja = _lista_z_pozycja_bez_rodzaju(cfg, conn)
    # 20.02.2027 to sobota, termin przesuwa się na 22.02 (art. 12 § 5 Ordynacji), więc 23.02 zaległość już jest.
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 23))
    pit4 = [p for p in wynik.pozycje if p.obowiazek == "Zaliczka PIT-4"]
    assert [p.brakuje for p in pit4] == [Decimal("291")]
    nie = [n for n in wynik.nie_sprawdzono if n.okres == "2026-12" and n.obowiazek == "PIT-4 i PIT-8AR"]
    assert len(nie) == 1
    assert f"`place lista pozycja-rodzaj --id {pozycja} --rodzaj R`" in nie[0].powod
    assert "zł" not in nie[0].powod


def test_skrzynka_ma_termin_z_komunikatem_bez_kwoty_a_nastepny_miesiac_z_kwota(spolka):
    cfg, conn = spolka
    pozycja = _lista_z_pozycja_bez_rodzaju(cfg, conn)
    terminy = _pit4_terminy(cfg, conn, date(2027, 1, 15))
    bez_kwoty = [t for t in terminy if "nie policzone" in t.opis]
    assert [t.data_ustawowa for t in bez_kwoty] == [date(2027, 1, 20)]
    assert f"`place lista pozycja-rodzaj --id {pozycja} --rodzaj R`" in bez_kwoty[0].opis
    assert [t.data_ustawowa for t in terminy if "nie policzone" not in t.opis] == [date(2027, 2, 20)]


def test_rozliczenie_miesiaca_bez_rodzaju_pokazuje_pit4_bez_kwoty(spolka):
    cfg, conn = spolka
    pozycja = _lista_z_pozycja_bez_rodzaju(cfg, conn)
    wynik = _krok6(cfg, conn, date(2027, 1, 21))
    pit4 = _pozycja_platnika(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT4)
    assert pit4.kwota is None
    assert pit4.pozostalo is None
    assert f"`place lista pozycja-rodzaj --id {pozycja} --rodzaj R`" in pit4.powod_braku_kwoty
    assert not [p for p in wynik.pozycje if p.rodzaj == podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR]
    wynik_stycznia = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2027-01", dzisiaj=date(2027, 2, 21))
    assert _pozycja_platnika(wynik_stycznia, podatki_wplaty.RODZAJ_ZALICZKA_PIT4).kwota == Decimal("291")


def test_pulpit_zaleglosci_nie_wysypuja_sie_i_pokazuja_komunikat(spolka):
    cfg, conn = spolka
    pozycja = _lista_z_pozycja_bez_rodzaju(cfg, conn)
    zal = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=date(2027, 2, 23)).zaleglosci
    assert zal is not None
    assert not [n for n in zal.nie_sprawdzono if "nie zostały policzone" in n.powod]
    nie = [n for n in zal.nie_sprawdzono if n.okres == "2026-12" and n.obowiazek == "PIT-4 i PIT-8AR"]
    assert len(nie) == 1
    assert f"`place lista pozycja-rodzaj --id {pozycja} --rodzaj R`" in nie[0].powod
    assert [p.brakuje for p in zal.pozycje if p.obowiazek == "Zaliczka PIT-4"] == [Decimal("291")]


def test_pit8ar_za_rok_z_pozycja_bez_rodzaju_dalej_odmawia(spolka):
    cfg, conn = spolka
    _lista_z_pozycja_bez_rodzaju(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="pozycja-rodzaj") as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 21))
    assert blad.value.kod == "place.pit8ar"


def test_rok_z_ryczaltem_w_miesiacu_bez_rodzaju_ma_roczny_pit8ar(spolka):
    # Jedyny ryczałt 2026 to zlecenie 200,00 zł (24 zł) z listy za 2026-11. Pozycja traci rodzaj, więc miesiąc nie ma
    # kwoty PIT-8AR, ale rok z pobranym podatkiem zryczałtowanym ma roczny PIT-8AR do 31.01.2027 (art. 42 ust. 1a).
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL")
    assert uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(conn) == {}
    assert skrzynka._lata_pit8ar(conn) == [2026]
    assert [d for d, _opis in skrzynka._terminy_pit8ar_roczne(conn, None)] == [date(2027, 1, 31)]


def test_wplata_pit8ar_za_miesiac_bez_rodzaju_wchodzi_do_zaplaconych_wspolnego_wiersza(spolka):
    # Pozycja bez rodzaju z listy za 2026-11 zabiera kwotę PIT-4 i PIT-8AR za 2026-12. Wpłata PIT-8AR 24 zł za ten
    # miesiąc ma się pokazać w zapłaconych wspólnego wiersza, tak jak wpłata PIT-4, a nie znikać.
    cfg, conn = spolka
    _lista_z_pozycja_bez_rodzaju(cfg, conn)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=date(2027, 1, 15),
        okres="2026-12",
        kwota=_RYCZALT_PODATEK,
    )
    wspolny = _pozycja_platnika(_krok6(cfg, conn, date(2027, 1, 21)), podatki_wplaty.RODZAJ_ZALICZKA_PIT4)
    assert wspolny.kwota is None
    assert wspolny.zaplacono == Decimal("24")


def test_umowa_o_prace_na_pozycji_z_ryczaltem_odmawia_wpisu_rodzaju(spolka):
    # Zlecenie 200,00 zł idzie ryczałtem 12 % (PIT-8AR). Wpisanie etatu dałoby kwotę do PIT-4R i PIT-11, więc odmowa.
    cfg, conn = spolka
    _lista_ryczaltu(cfg, conn)
    pozycja = conn.execute("SELECT id FROM pozycja_listy_plac WHERE ryczalt_zlecenia = 1").fetchone()[0]
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))
    with pytest.raises(NieprawidloweDaneError, match="etatem") as blad:
        uslugi_place.ustaw_rodzaj_pozycji_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("rodzaj"), pozycja_id=pozycja, rodzaj="umowa_o_prace"
        )
    assert blad.value.kod == "place.rodzaj"
    assert conn.execute("SELECT rodzaj_umowy FROM pozycja_listy_plac WHERE id = ?", (pozycja,)).fetchone()[0] is None
