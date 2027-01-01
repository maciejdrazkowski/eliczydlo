"""Pracownicze plany kapitałowe w kartotece i na liście płac (ustawa o PPK, art. 23, 26, 27).

Wartości liczone ręcznie z przepisów, miesiąc należności listopad 2026 (jak w test_place_obliczenia):
- wpłata podstawowa pracodawcy: 1,5% × 6000 = 90,00 zł (art. 26 ust. 1), przychód pracownika
  (art. 12 ust. 1 ustawy o PIT), więc wchodzi do podstawy zaliczki;
- wpłata podstawowa uczestnika: 2% × 6000 = 120,00 zł (art. 27 ust. 1), potrącana z wynagrodzenia
  po opodatkowaniu (art. 27 ust. 9): nie zmienia podstawy zaliczki, tylko netto.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka, obliczenia
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)
PESEL_A = "90010100009"
ZAKRES_ETAT = ("emerytalne", "rentowe", "chorobowe", "wypadkowe", "zdrowotne")
STOPA = Decimal("0.0167")


def _wylicz(
    *, ppk_uczestniczy: bool, wynagrodzenie_chorobowe: str = "0", ppk_przychod: str = "0"
) -> obliczenia.WynikPozycji:
    return obliczenia.wylicz(
        brutto=Decimal("6000.00"),
        wynagrodzenie_chorobowe=Decimal(wynagrodzenie_chorobowe),
        zasilek_platnika=Decimal("0"),
        zakres=ZAKRES_ETAT,
        kup="podstawowe",
        pit2=True,
        stopa_wypadkowa=STOPA,
        plec=obliczenia.plec_z_pesel("90010100009"),
        urodzenie=kartoteka.data_urodzenia_z_pesel("90010100009"),
        pierwszy_dzien=MIESIAC,
        stawki=STAWKI,
        ppk_uczestniczy=ppk_uczestniczy,
        ppk_przychod=Decimal(ppk_przychod),
    )


def test_stawki_ppk_z_rejestru_1_5_i_2_procent():
    assert STAWKI.stawka_ppk_pracodawcy == Decimal("0.015")
    assert STAWKI.stawka_ppk_uczestnika == Decimal("0.02")


def test_uczestniczy_6000_wplaty_90_i_120_podstawa_zaliczki_z_pracodawca():
    # Wpłata pracodawcy z tej listy to koszt tej listy, a przychód PPK wchodzi do listy z miesiącem
    # przekazania (ppk_przychod). Tu przekazanie przypada na miesiąc tej listy: 90 zł w podstawie.
    wynik = _wylicz(ppk_uczestniczy=True, ppk_przychod="90")
    assert wynik.ppk_pracodawcy == Decimal("90.00")
    assert wynik.ppk_uczestnika == Decimal("120.00")
    # Podstawa PIT: 6000 − 822,60 (składki społeczne) − 250 (KUP) + 90 (przychód PPK) = 5017,40 → 5017.
    # Bez PPK było 4927,40 → 4927, więc różnica to dokładnie 90 zł.
    assert wynik.podstawa_pit == Decimal("5017")
    assert wynik.podstawa_pit - _wylicz(ppk_uczestniczy=False).podstawa_pit == Decimal("90")
    # Wpłata uczestnika nie zmienia podstawy zaliczki, zmienia netto: 120 zł poza zaliczką i składkami.
    assert wynik.netto == Decimal("4289.43")
    # Zdrowotna liczy się z podstawy E/R (art. 81 ust. 1 u.ś.o.z.), a PPK pracodawcy nie wchodzi
    # do podstawy E/R (art. 26 ust. 5 ustawy o PPK), więc zdrowotna zostaje jak bez PPK.
    assert wynik.zdrowotna == _wylicz(ppk_uczestniczy=False).zdrowotna == Decimal("465.97")


def test_wplata_pracodawcy_bez_przychodu_w_tym_miesiacu_nie_wchodzi_do_podstawy():
    # Wpłata 90 zł jest kosztem tej listy, ale przychód PPK wejdzie w miesiącu przekazania: podstawa
    # zostaje 4927 (6000 − 822,60 − 250), jak bez PPK, a koszt pracodawcy rośnie o 90 zł.
    wynik = _wylicz(ppk_uczestniczy=True)
    assert wynik.ppk_pracodawcy == Decimal("90.00")
    assert wynik.ppk_przychod == Decimal("0")
    assert wynik.podstawa_pit == _wylicz(ppk_uczestniczy=False).podstawa_pit == Decimal("4927")
    assert wynik.koszt_pracodawcy - _wylicz(ppk_uczestniczy=False).koszt_pracodawcy == Decimal("90.00")
    # Bez przychodu PPK w tym miesiącu zaliczka jest niższa o 12 % × 90 = 10,80 → 11 zł, więc netto wyższe o 11 zł niż 4289,43.
    assert wynik.netto == Decimal("4300.43")


def test_nie_uczestniczy_zero_wplat_i_stare_kwoty():
    wynik = _wylicz(ppk_uczestniczy=False)
    assert wynik.ppk_pracodawcy == Decimal("0.00")
    assert wynik.ppk_uczestnika == Decimal("0.00")
    assert wynik.netto == Decimal("4420.43")


def test_wplaty_liczone_od_podstawy_er_bez_wynagrodzenia_za_chorobe():
    # Podstawa E/R po wyjęciu 1000 zł chorobowego to 5000 zł (art. 2 pkt 40 ustawy o PPK):
    # 1,5% × 5000 = 75,00 zł, 2% × 5000 = 100,00 zł.
    wynik = _wylicz(ppk_uczestniczy=True, wynagrodzenie_chorobowe="1000")
    assert wynik.ppk_pracodawcy == Decimal("75.00")
    assert wynik.ppk_uczestnika == Decimal("100.00")


# --- kartoteka i usługa ---------------------------------------------------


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


def _zapisz(cfg, conn, kontekst, *, rodzaj="umowa_o_prace", ppk="uczestniczy", rezygnacja=None):
    kod, kup, wymiar = {
        "umowa_o_prace": ("011000", "podstawowe", "1/1"),
        "umowa_zlecenia": ("041100", "procent20", None),
    }[rodzaj]
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_A,
        rodzaj=rodzaj,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=kod,
        kup=kup,
        pit2=False,
        ppk=ppk,
        dobrowolne_chorobowe=False,
        wymiar_etatu=wymiar,
        ppk_rezygnacja_tekst=rezygnacja,
    )


def test_umowa_o_prace_z_uczestnictwem_zapisuje_sie(tmp_path, conn, kontekst):
    umowa_id = _zapisz(_cfg(tmp_path), conn, kontekst)
    assert kartoteka.pobierz_umowe(conn, umowa_id).ppk == "uczestniczy"


def test_uczestnictwo_zlecenia_z_emerytalnym_i_rentowym_zapisuje_sie(tmp_path, conn, kontekst):
    """Zleceniobiorca bez oświadczenia ma obowiązkowe emerytalne i rentowe, więc jest uczestnikiem PPK (ustawa
    o PPK, art. 2 ust. 1 pkt 18 lit. d). Przed poprawką program odmawiał i kazał wpisać „nie_uczestniczy”."""
    umowa_id = _zapisz(_cfg(tmp_path), conn, kontekst, rodzaj="umowa_zlecenia")
    assert kartoteka.pobierz_umowe(conn, umowa_id).ppk == "uczestniczy"


def test_nieznana_wartosc_ppk_odmowa(tmp_path, conn, kontekst):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(_cfg(tmp_path), conn, kontekst, ppk="kiedys")
    assert blad.value.kod == "place.ppk"


def test_rezygnacja_tylko_przy_nie_uczestniczy(tmp_path, conn, kontekst):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(_cfg(tmp_path), conn, kontekst, rezygnacja="2026-06-30")
    assert blad.value.kod == "place.ppk"
    assert kartoteka.lista_umow(conn) == []


def test_rezygnacja_zapisana_przy_nie_uczestniczy(tmp_path, conn, kontekst):
    umowa_id = _zapisz(_cfg(tmp_path), conn, kontekst, ppk="nie_uczestniczy", rezygnacja="2026-06-30")
    assert kartoteka.pobierz_umowe(conn, umowa_id).ppk_rezygnacja == date(2026, 6, 30)


@pytest.mark.parametrize(
    "dzien, oczekiwany",
    [
        (date(2026, 6, 30), date(2027, 2, 28)),
        (date(2027, 2, 28), date(2027, 2, 28)),
        (date(2027, 3, 1), date(2031, 2, 28)),
        (date(2023, 1, 2), date(2023, 2, 28)),
    ],
)
def test_termin_ponownego_zapisu_co_4_lata_do_konca_lutego(dzien, oczekiwany):
    assert kartoteka.termin_ponownego_zapisu_ppk(dzien) == oczekiwany


def _informacje_o_zapisie(terminy):
    return [t for t in terminy if "ponownym zapisie" in t.opis]


def test_rezygnacja_daje_informacje_do_28_02_2027_w_skrzynce(tmp_path, conn, kontekst):
    """Informacja o ponownym zapisie idzie do Terminarza (Pulpit) i do Skrzynki pracy z datą 28.02.2027 r.
    i dniem rezygnacji w treści. Test czyta tylko odczyty publiczne: usunięcie wpisu z gałęzi spółki w
    `terminy_podmiotu` albo w `skrzynka_pracy` wywala go."""
    cfg = _cfg(tmp_path)
    _zapisz(cfg, conn, kontekst, ppk="nie_uczestniczy", rezygnacja="2026-06-30")

    terminy = _informacje_o_zapisie(skrzynka.terminy_podmiotu(cfg, conn, date(2027, 2, 1)))
    assert [(t.data, "30.06.2026" in t.opis) for t in terminy] == [(date(2027, 2, 28), True)]

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 2, 1)).pozycje
    informacje = [p for p in pozycje if "ponownym zapisie" in f"{p.tytul} {p.zdanie}"]
    assert [p.termin for p in informacje] == [date(2027, 2, 28)]
    assert "30.06.2026" in f"{informacje[0].tytul} {informacje[0].zdanie}"


def test_rezygnacja_informacja_w_terminach_kpir(dwa_podmioty_jdg_i_spolka):
    """Ta sama informacja w torze KPiR (JDG), z gałęzi `terminy_podmiotu` dla ksiąg podatkowych. Usunięcie wpisu
    z tej gałęzi wywala ten test, a test spółki zostaje zielony, dlatego są dwa."""
    wynik = dwa_podmioty_jdg_i_spolka.jdg
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        _zapisz(cfg, conn, kontekst_testowy(), ppk="nie_uczestniczy", rezygnacja="2026-06-30")
        terminy = _informacje_o_zapisie(skrzynka.terminy_podmiotu(cfg, conn, date(2027, 2, 1)))
        assert [(t.data, "30.06.2026" in t.opis) for t in terminy] == [(date(2027, 2, 28), True)]
    finally:
        conn.close()


def test_zlecenie_studenta_do_26_z_uczestnictwem_odmowa(tmp_path, conn, kontekst):
    """R125#4: student do 26 lat na zleceniu nie podlega obowiązkowo emerytalnemu ani rentowemu (art. 6 ust. 4
    u.s.u.s.), więc nie ma składek, od których liczy się PPK (ustawa o PPK, art. 2 ust. 1 pkt 18 lit. d). Uczestnictwo
    jest odmowa z kodem place.ppk i nic nie zapisuje się w kartotece. Data urodzenia 15.06.2005, więc wiek 20 lat
    przy oswiadczeniu z 1.01.2026."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zapisz_umowe_placowa(
            _cfg(tmp_path),
            conn,
            kontekst=kontekst,
            imie="Anna",
            nazwisko="Testowa",
            pesel="05261500209",
            rodzaj="umowa_zlecenia",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu=None,
            kup="procent20",
            pit2=False,
            ppk="uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu=None,
            oswiadczenie="student_do_26",
            oswiadczenie_data_tekst="2026-01-01",
        )
    assert blad.value.kod == "place.ppk"
    assert kartoteka.lista_umow(conn) == []


def test_bez_rezygnacji_brak_informacji_w_skrzynce(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _zapisz(cfg, conn, kontekst)
    assert _informacje_o_zapisie(skrzynka.terminy_podmiotu(cfg, conn, date(2027, 2, 1))) == []


@pytest.mark.parametrize(
    "okres, ustawowy, efektywny",
    [
        # 15.12.2026 to wtorek: bez przesunięcia.
        ("2026-11", date(2026, 12, 15), date(2026, 12, 15)),
        # 15.11.2026 to niedziela: przesunięcie na poniedziałek 16.11.2026 (art. 12 § 5 OP).
        ("2026-10", date(2026, 11, 15), date(2026, 11, 16)),
    ],
)
def test_termin_wplat_ppk_15_dnia_miesiaca_nastepnego(okres, ustawowy, efektywny):
    termin = terminarz_model.termin_wplat_ppk(okres)
    assert termin.data_ustawowa == ustawowy
    assert termin.data == efektywny
