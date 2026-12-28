"""Roczne rozliczenie składki zdrowotnej — rok składkowy 1.02–31.01.

Oczekiwane kwoty policzone RĘCZNIE z przepisu, nie testowaną funkcją.
Scenariusz: JDG od 14.07.2026,
podatek liniowy, zbieg tytułów (składki społeczne z działalności zerowe).
"""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import dataclasses
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, rejestr_regul, skladka_roczna, wplaty
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import skladki_spoleczne, ubezpieczenie
from tests.conftest import (
    PESEL_WLASCICIELA_TESTOWY,
    SKLADKA_SPOLECZNA_MIESIECZNA,
    zasiej_zbieg_tytulow,
    zasiej_zus_wlasciciela,
)

#: Dzień po końcu roku składkowego 2026/2027 — od niego rozliczenie w
#: ogóle wolno policzyć.
PO_KONCU_OKRESU = date(2027, 2, 1)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    # Kartoteka od pierwszego dnia miesiąca startu: minimum roczne liczy
    # miesiące podlegania z kartoteki, a start w trakcie miesiąca ma proporcję
    # z art. 18 ust. 9 u.s.u.s. (ta sprawa nie jest tu przedmiotem testu).
    zasiej_zbieg_tytulow(polaczenie, od=date(2026, 7, 1))
    yield polaczenie
    polaczenie.close()


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date(int(miesiac[:4]), int(miesiac[5:7]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _profil(conn: sqlite3.Connection, **nadpisz) -> int:
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return podatki_profil.zapisz(conn, **pola)


def _rok_2026_z_dochodami(
    conn: sqlite3.Connection,
    dochody: dict[str, str],
    *,
    forma_opodatkowania: str | None = "liniowy",
) -> None:
    """Księga roku 2026 z remanentami zerowymi i podanymi przychodami.

    Profil od 1.01.2026 w formie `forma_opodatkowania` (None: bez profilu,
    wtedy test zapisuje go sam).

    Remanent początkowy sam jest pozycją nr 1 księgi (`miesiac` =
    2026-07, z `data_spisu` niżej), więc `zamkniecie_roku.miesiace_roku`
    liczy zakres roku od lipca do grudnia NIEZALEŻNIE od tego, które
    miesiące mają przychody w `dochody` — stąd zamknięcie wszystkich
    miesięcy VII-XII tutaj, nie tylko tych z wpisem."""
    if forma_opodatkowania is not None:
        _profil(conn, forma_opodatkowania=forma_opodatkowania)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    for miesiac, kwota in dochody.items():
        _przychod(conn, miesiac, kwota)
    for m in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )


def test_start_w_polowie_miesiaca_liczy_profil_od_dnia_startu(conn: sqlite3.Connection):
    """Profil zaczyna się 14.07.2026, czyli w dniu rozpoczęcia działalności, a nie 1.07.
    Przed poprawką rozliczenie szukało profilu na 1.07 i odmawiało `podatki.brak_profilu`.

    Ręcznie: te same przychody co w scenariuszu pełnym wyżej, więc składki miesięczne
    4 883,08 zł (432,54 + 588,00 + 735,00 + 432,54 + 980,00 + 882,00 + 833,00), składka
    roczna max(4,9% × 90 000; 9% × 6 × 4 806) = max(4 410,00; 2 595,24) = 4 410,00 zł,
    nadpłata 473,08 zł."""
    _profil(conn, obowiazuje_od=date(2026, 7, 14), forma_opodatkowania="liniowy")
    _rok_2026_z_dochodami(
        conn,
        {
            "2026-07": "12000",
            "2026-08": "15000",
            "2026-09": "8000",
            "2026-10": "20000",
            "2026-11": "18000",
            "2026-12": "17000",
        },
        forma_opodatkowania=None,
    )

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert r.miesiace[0].miesiac == "2026-07"
    assert r.miesiace[0].forma == "liniowy"
    assert r.suma_skladek_naleznych == Decimal("4883.08")
    assert r.skladka_roczna == Decimal("4410.00")
    assert r.roznica == Decimal("473.08")


# --- granice okresu -------------------------------------------------------


def test_rok_skladkowy_zaczyna_sie_w_lutym_i_konczy_w_styczniu():
    assert skladka_roczna.granice_roku_skladkowego(2026) == (
        date(2026, 2, 1),
        date(2027, 1, 31),
    )
    miesiace = skladka_roczna.miesiace_roku_skladkowego(2026)
    assert len(miesiace) == 12
    assert miesiace[0] == "2026-02"
    assert miesiace[-1] == "2027-01"


def test_styczen_nalezy_do_roku_skladkowego_zaczetego_rok_wczesniej():
    """Cała pułapka tego pojęcia w jednej asercji."""
    assert skladka_roczna.rok_skladkowy_dla("2027-01") == 2026
    assert skladka_roczna.rok_skladkowy_dla("2026-02") == 2026
    assert skladka_roczna.rok_skladkowy_dla("2026-01") == 2025


# --- pełne rozliczenie na liczbach z przepisu -----------------------------


def test_rozliczenie_roczne_na_pelnym_scenariuszu(conn: sqlite3.Connection):
    """Rachunek rozpisany krok po kroku, wg art. 79a ust. 1 i art. 81
    ust. 2, 2b, 2c, 2i.

    Przychody miesięczne (koszty zerowe, więc dochód = przychód):
    VII 12 000, VIII 15 000, IX 8 000, X 20 000, XI 18 000, XII 17 000.

    Składki miesięczne — każda od dochodu miesiąca POPRZEDNIEGO:
      za VII: czerwiec (działalności nie było) ->      minimum   432,54
      za VIII: lipiec   12 000 * 4,9% =                           588,00
      za IX: sierpień 15 000 * 4,9% =                           735,00
      za X: wrzesień  8 000 * 4,9% = 392,00 < minimum ->       432,54
      za XI: październik 20 000 * 4,9% =                        980,00
      za XII: listopad 18 000 * 4,9% =                           882,00
      za I.2027: grudzień 17 000 * 4,9% =                          833,00
                                                        suma =  4 883,08

    Roczna podstawa = dochód roku KALENDARZOWEGO 2026 = 90 000,00.
    Miesięcy podlegania w 2026 r. = 6 (VII–XII).
    Minimalna roczna podstawa = 6 * 4 806,00 = 28 836,00.
    Składka roczna = max(4,9% * 90 000; 9% * 28 836)
                   = max(4 410,00; 2 595,24) = 4 410,00.
    Różnica = 4 883,08 - 4 410,00 = +473,08 -> NADPŁATA.
    """
    _rok_2026_z_dochodami(
        conn,
        {
            "2026-07": "12000",
            "2026-08": "15000",
            "2026-09": "8000",
            "2026-10": "20000",
            "2026-11": "18000",
            "2026-12": "17000",
        },
    )

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert [m.miesiac for m in r.miesiace] == [
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
        "2026-12",
        "2027-01",
    ]
    assert [m.skladka for m in r.miesiace] == [
        Decimal("432.54"),
        Decimal("588.00"),
        Decimal("735.00"),
        Decimal("432.54"),
        Decimal("980.00"),
        Decimal("882.00"),
        Decimal("833.00"),
    ]
    assert r.suma_skladek_naleznych == Decimal("4883.08")

    assert r.rok_dochodu == 2026
    assert r.roczna_podstawa == Decimal("90000.00")
    assert r.miesiecy_podlegania_w_roku_dochodu == 6
    assert r.minimalna_roczna_podstawa == Decimal("28836.00")
    assert r.skladka_od_dochodu == Decimal("4410.00")
    assert r.skladka_od_minimum == Decimal("2595.24")
    assert r.skladka_roczna == Decimal("4410.00")

    assert r.roznica == Decimal("473.08")
    assert r.kierunek == "nadpłata"
    assert r.kwota == Decimal("473.08")
    assert r.termin_rozliczenia == date(2027, 5, 20)
    # Przy takim dochodzie minimum nie wiąże, więc spór o liczbę miesięcy
    # nie zmienia tu ani grosza.
    assert r.rozbieznosc_interpretacyjna is False


def test_styczen_na_ryczalcie_wypada_z_sumy_roku_skladkowego(conn: sqlite3.Connection):
    """Liniowy od 14.07.2026 do 31.12.2026, ryczałt od 1.01.2027. Styczeń 2027 nie wchodzi do sumy roku
    składkowego 2026: jego składkę i wpłatę zalicza rozliczenie ryczałtu za 2027.

    Ręcznie, bez dochodu (minimum 432,54 zł za miesiąc): suma VII–XII = 6 × 432,54 = 2 595,24 zł.
    Minimum roczne za 6 miesięcy 2026 = 6 × 4 806 = 28 836,00, 9% z niego = 2 595,24 zł, więc różnica 0,00 zł."""
    _profil(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=date(2026, 12, 31),
        forma_opodatkowania="liniowy",
    )
    _profil(conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="ryczalt")
    _rok_2026_z_dochodami(conn, {}, forma_opodatkowania=None)

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert [m.miesiac for m in r.miesiace] == [
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
        "2026-12",
    ]
    assert r.styczen_na_ryczalcie is True
    assert r.suma_skladek_naleznych == Decimal("2595.24")
    assert r.skladka_roczna == Decimal("2595.24")
    assert r.roznica == Decimal("0")
    assert r.kierunek == "zero"
    assert "jest na ryczałcie, więc do sumy nie wchodzi" in skladka_roczna.formatuj_wydruk(r)


def test_skala_nie_ma_wariantu_z_art_79a(conn: sqlite3.Connection):
    """Wariant z art. 79a ust. 1 pkt 2 dotyczy podatku liniowego. Na skali nie ma sporu o liczbę
    miesięcy, więc wydruk nie pokazuje ani wariantu, ani rozstrzygnięcia dla właściciela.

    Ręcznie: 2026 ma 6 miesięcy podlegania (VII–XII), minimalna roczna podstawa 6 × 4 806 = 28 836,00,
    9% z niej to 2 595,24 zł. Dochód roczny 1 000 zł daje 9% = 90,00 zł, więc składka roczna 2 595,24 zł.
    Składki miesięczne: siedem miesięcy roku składkowego po 432,54 zł (minimum), razem 3 027,78 zł.
    Różnica 432,54 zł to nadpłata."""
    _rok_2026_z_dochodami(conn, {"2026-12": "1000"}, forma_opodatkowania="skala")

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert r.skladka_roczna == Decimal("2595.24")
    assert r.suma_skladek_naleznych == Decimal("3027.78")
    assert r.roznica == Decimal("432.54")
    assert r.skladka_roczna_wariant_zus is None
    assert r.rozbieznosc_interpretacyjna is False
    tekst = skladka_roczna.formatuj_wydruk(r)
    assert "Rozstrzygnięcie należące do właściciela" not in tekst
    assert "## Składka roczna (art. 79 ust. 1)" in tekst


def test_styczen_nastepnego_roku_wchodzi_do_sumy(conn: sqlite3.Connection):
    """Kto zsumuje tylko miesiące roku kalendarzowego, zaniży sumę składek
    i wyliczy dopłatę, której nie ma."""
    _rok_2026_z_dochodami(conn, {"2026-12": "17000"})

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    ostatni = r.miesiace[-1]
    assert ostatni.miesiac == "2027-01"
    assert ostatni.miesiac_podstawy == "2026-12"
    assert ostatni.dochod_podstawy == Decimal("17000")
    # Ręcznie: 17 000 * 4,9% = 833,00 — a nie minimum.
    assert ostatni.skladka == Decimal("833.00")
    # Dochód stycznia 2027 do rocznej podstawy NIE wchodzi (art. 81 ust. 2
    # mówi o roku kalendarzowym) — podstawa to wyłącznie dochód 2026 r.
    assert r.roczna_podstawa == Decimal("17000.00")


def test_dochod_ponizej_minimum_daje_nadplate(conn: sqlite3.Connection):
    """Kierunek dodatni (nadpłata): składka roczna niższa od sumy miesięcznych.

    Ręcznie: dochód roczny 2026 = 3 000 (jeden miesiąc). Składki
    miesięczne: siedem miesięcy, z czego za sierpień podstawą jest lipcowe
    3 000 (4,9% = 147,00 < minimum) — wszystkie po 432,54, razem 3 027,78.
    Składka roczna = max(4,9% * 3 000; 9% * 6 * 4 806)
                   = max(147,00; 2 595,24) = 2 595,24.
    Różnica = 3 027,78 - 2 595,24 = +432,54, czyli nadpłata — minimum
    miesięczne za siedem miesięcy przewyższa minimum roczne za sześć.
    Tu właśnie widać spór o liczbę miesięcy."""
    _rok_2026_z_dochodami(conn, {"2026-07": "3000"})

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert r.suma_skladek_naleznych == Decimal("432.54") * 7
    assert r.skladka_roczna == Decimal("2595.24")
    assert r.roznica == Decimal("432.54")
    assert r.kierunek == "nadpłata"
    # Wariant z art. 79a ust. 1 pkt 2 liczy minimum z siedmiu miesięcy roku
    # składkowego: 9% * 7 * 4 806 = 3 027,78 — i wtedy różnicy nie ma.
    assert r.skladka_roczna_wariant_zus == Decimal("3027.78")
    assert r.rozbieznosc_interpretacyjna is True
    assert r.miesiecy_podlegania_w_roku_dochodu == 6
    assert r.miesiecy_podlegania_w_roku_skladkowym == 7


# --- odmowy ---------------------------------------------------------------


def test_odmowa_gdy_rok_skladkowy_jeszcze_trwa(conn: sqlite3.Connection):
    """Liczba z niedokończonego okresu wygląda jak dopłata do zapłacenia,
    a nią nie jest."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})

    with pytest.raises(PodatkiError, match="jeszcze trwa"):
        skladka_roczna.wylicz(
            conn,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 7, 14),
            dzis=date(2026, 8, 27),
        )
    # Granica jest domknięta: 31.01.2027 to jeszcze okres, 01.02.2027 już nie.
    with pytest.raises(PodatkiError):
        skladka_roczna.wylicz(
            conn,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 7, 14),
            dzis=date(2027, 1, 31),
        )


def test_odmowa_gdy_rok_dochodu_bez_remanentu_koncowego(conn: sqlite3.Connection):
    _profil(conn, forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-07", "12000")

    with pytest.raises(PodatkiError, match="nie jest domknięty"):
        skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
        )


def test_miesiace_przed_rozpoczeciem_dzialalnosci_nie_maja_skladki(
    conn: sqlite3.Connection,
):
    """Przed rozpoczęciem działalności nie było tytułu do ubezpieczenia —
    składka za te miesiące nie jest zerowa, tylko nie istnieje."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert "2026-02" not in [m.miesiac for m in r.miesiace]
    assert len(r.miesiace) == 7


# --- projekcja ------------------------------------------------------------


def test_miesiace_z_przyszlosci_sa_oznaczone_jako_projekcja(conn: sqlite3.Connection):
    """Podgląd w trakcie roku ma odróżniać kwotę policzoną z księgi od
    kwoty założonej — miesiąc, który jeszcze nie minął, nie ma dochodu
    „zerowego", tylko nieznany."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})

    miesiace = skladka_roczna.skladki_miesieczne(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=date(2026, 8, 27)
    )

    przeszle = [m.miesiac for m in miesiace if not m.projekcja]
    przyszle = [m.miesiac for m in miesiace if m.projekcja]
    assert przeszle == ["2026-07", "2026-08"]
    assert przyszle == ["2026-09", "2026-10", "2026-11", "2026-12", "2027-01"]


# --- spójność z torem miesięcznym ----------------------------------------


def test_ta_sama_skladka_co_wydruk_miesieczny(conn: sqlite3.Connection):
    """Dwie ścieżki liczenia tej samej kwoty to dwa miejsca do rozjazdu.
    Ten test istnieje po to, żeby rozjazd był czerwony, a nie cichy."""
    _rok_2026_z_dochodami(conn, {"2026-09": "40000"})

    roczne = skladka_roczna.skladki_miesieczne(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )
    po_miesiacu = {m.miesiac: m.skladka for m in roczne}

    # Start działalności jak w `skladki_miesieczne`: dzień rozpoczęcia, nie pierwszy dzień miesiąca.
    od_dzialalnosci = date(2026, 7, 14)
    for miesiac in ("2026-09", "2026-10", "2026-11"):
        wynik = deklaracja.wylicz_narastajaco(
            conn, "2026-07", miesiac, od_dzialalnosci=od_dzialalnosci
        )
        assert wynik.skladka_zdrowotna == po_miesiacu[miesiac], miesiac


# --- wpłaty przez granicę roku -------------------------------------------


def test_wplaty_sumuja_sie_przez_granice_roku_kalendarzowego(
    conn: sqlite3.Connection,
):
    """Wpłata za styczeń 2027 należy do TEGO roku składkowego. Funkcje
    `podatki.wplaty` filtrują w obrębie jednego roku kalendarzowego, więc
    złożenie obu lat jest tu warunkiem poprawności, a nie ozdobą."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 18),
        okres="2026-07",
        kwota=Decimal("432.54"),
        uwagi="",
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 2, 18),
        okres="2027-01",
        kwota=Decimal("432.54"),
        uwagi="",
    )
    # Wpłata za okres SPOZA roku składkowego — nie ma prawa się doliczyć.
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 3, 18),
        okres="2027-02",
        kwota=Decimal("999.99"),
        uwagi="",
    )

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert r.suma_skladek_zaplaconych == Decimal("865.08")


# ---: forma opodatkowania w torze miesięcznym --------------------------


def test_skladki_miesieczne_uzywa_stawki_skala_gdy_profil_wskazuje_skale(
    conn: sqlite3.Connection,
):
    """Przed ta funkcja liczyła KAŻDY miesiąc stawką liniowca (4,9%)
    niezależnie od profilu — to dokładnie ten defekt, który zamyka."""
    _rok_2026_z_dochodami(conn, {"2026-07": "40000"}, forma_opodatkowania="skala")

    miesiace = skladka_roczna.skladki_miesieczne(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )
    sierpien = next(m for m in miesiace if m.miesiac == "2026-08")

    assert sierpien.forma == "skala"
    assert sierpien.stopa == Decimal("0.09")
    # Kwota faktycznie inna niż dałoby 4,9% — nie tylko inna etykieta.
    kwota_gdyby_liniowy = deklaracja.skladka_za_miesiac(
        conn, "2026-08", od_dzialalnosci=date(2026, 7, 1)
    )[2]
    assert sierpien.skladka != kwota_gdyby_liniowy


def _polacz_z_kartoteka_od(tmp_path, od: date) -> sqlite3.Connection:
    """Baza z jednym właścicielem, którego okres ubezpieczenia zaczyna się `od`."""
    polaczenie = db.polacz(tmp_path / "pelny.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie, od=od)
    return polaczenie


def _rok_2026_pelny(conn: sqlite3.Connection, dochody: dict[str, str]) -> None:
    """Księga całego roku 2026 od stycznia: wszystkie miesiące zamknięte,
    remanenty zerowe, przychody z `dochody`."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    for miesiac, kwota in dochody.items():
        _przychod(conn, miesiac, kwota)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )


def test_pelny_rok_liczy_dwanascie_miesiecy_z_kartoteki(tmp_path):
    """Art. 81 ust. 2b: minimum to liczba miesięcy podlegania w roku
    KALENDARZOWYM dochodu. Okres od 1.01.2026 daje 12, także styczeń, który
    należy do roku składkowego 2025/2026 i nie wchodzi do sumy miesięcznej.

    Ręcznie: minimum 12 × 4 806,00 = 57 672,00; 9% z tego = 5 190,48.
    Dochód 50 000 × 4,9% = 2 450,00 < 5 190,48, więc minimum wiąże.
    Liczenie z miesięcy roku składkowego (11) dałoby 4 757,94."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    try:
        _rok_2026_pelny(conn, {"2026-06": "50000"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
    finally:
        conn.close()

    assert r.miesiecy_podlegania_w_roku_dochodu == 12
    assert r.minimalna_roczna_podstawa == Decimal("57672.00")
    assert r.skladka_od_dochodu == Decimal("2450.00")
    assert r.skladka_roczna == Decimal("5190.48")


def test_miesiace_podlegania_z_kartoteki_licza_miesiac_z_okresem_od_polowy(tmp_path):
    """Okres od 14.07.2026 nachodzi na lipiec choćby jednym dniem: lipiec,
    sierpień … grudzień to 6 miesięcy. Rok bez okresu to 0, nie błąd."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 7, 14))
    try:
        assert skladki_spoleczne.miesiace_podlegania_w_roku(conn, 2026) == 6
        assert skladki_spoleczne.miesiace_podlegania_w_roku(conn, 2025) == 0
    finally:
        conn.close()


def test_skala_liczy_dziewiec_procent_podstawy_zamiast_odmowy(tmp_path):
    """Art. 79 ust. 1: składka 9% podstawy. Minimum z art. 81 ust. 2b obowiązuje
    tak samo jak przy liniowym.

    Ręcznie: dochód 100 000 × 9% = 9 000,00 > minimum 5 190,48, więc 9 000,00."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    try:
        _profil(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="skala")
        _rok_2026_pelny(conn, {"2026-06": "100000"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
    finally:
        conn.close()

    assert {m.forma for m in r.miesiace} == {"skala"}
    assert r.roczna_podstawa == Decimal("100000.00")
    assert r.skladka_od_dochodu == Decimal("9000.00")
    assert r.skladka_roczna == Decimal("9000.00")


def test_termin_rozliczenia_i_wniosku_przesuwaja_sie_na_dzien_roboczy(tmp_path):
    """Rozliczenie za 2026: 20.05.2027 (czwartek). Wniosek RZS-R: zeznanie do
    30.04.2027 (piątek), miesiąc później 30.05.2027 (niedziela), więc 31.05.2027.

    Rozliczenie za 2027: 20.05.2028 to sobota, więc 22.05.2028. Zeznanie
    za 2027 do 30.04.2028 (niedziela): 1.05.2028 jest świętem, więc zeznanie
    upływa 2.05.2028 (wtorek); miesiąc później to 2.06.2028 (piątek). Wniosku
    za 2027 nie ma: od 17.09.2027 zwrot idzie z urzędu, więc termin jest None."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    try:
        _rok_2026_pelny(conn, {"2026-06": "50000"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
    finally:
        conn.close()

    assert r.termin_rozliczenia == date(2027, 5, 20)
    assert r.termin_wniosku == date(2027, 5, 31)
    za_2027 = dataclasses.replace(r, rok_dochodu=2027)
    assert za_2027.termin_rozliczenia == date(2028, 5, 22)
    assert za_2027.termin_wniosku is None


def test_wydruk_zwrotu_od_2027_nie_mowi_o_wniosku_rzs_r(tmp_path):
    """Wniosek RZS-R za 2026 wypada 31.05.2027, przed 17.09.2027, więc wydruk za 2026 go podaje z terminem.
    Za 2027 zwrot idzie z urzędu (Dz.U. 2026 poz. 1713, art. 11 pkt 2 i art. 1 pkt 25 lit. c), więc wydruk
    nie wspomina RZS-R ani terminu wniosku. Nadpłatę ustawiam na 1000,00 zł: test sprawdza wykład zwrotu,
    nie kwotę."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    try:
        _profil(conn, forma_opodatkowania="liniowy")
        _rok_2026_pelny(conn, {"2026-06": "50000"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
    finally:
        conn.close()
    nadplata = dataclasses.replace(r, roznica=Decimal("1000.00"))

    za_2026 = skladka_roczna.formatuj_wydruk(nadplata)
    za_2027 = skladka_roczna.formatuj_wydruk(dataclasses.replace(nadplata, rok_dochodu=2027))

    assert "RZS-R" in za_2026
    assert "**2027-05-31**" in za_2026
    assert "RZS-R" not in za_2027
    assert "**2028-06-02**" not in za_2027
    assert "z urzędu" in za_2027


def test_wylicz_odmawia_gdy_forma_zmienia_sie_w_trakcie_roku(conn: sqlite3.Connection):
    """Rok składkowy z MIESZANĄ formą (część liniowy, część skala) też ma
    odmówić — `formy_wystepujace != {"liniowy"}` obejmuje mieszankę, nie
    tylko czystą skalę."""
    _rok_2026_z_dochodami(conn, {"2026-07": "40000", "2026-10": "40000"}, forma_opodatkowania=None)
    _profil(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 9, 30),
        forma_opodatkowania="liniowy",
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 10, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )

    with pytest.raises(PodatkiError):
        skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
        )


def test_wylicz_dziala_normalnie_gdy_caly_rok_jawnie_liniowy(conn: sqlite3.Connection):
    """Kontrola: profil zapisany JAWNIE jako liniowy (nie sam brak
    profilu) ma dalej dawać normalne rozliczenie roczne — nowa odmowa w
    `wylicz` nie ma się uruchamiać, gdy forma jest jednolicie liniowa."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    assert r.skladka_roczna > Decimal("0")


def test_odmawia_dla_roku_dochodu_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    """: `wylicz` bierze roczną podstawę z `zamkniecie_roku.
    dochod_roczny(conn, rok_dochodu)`, który wcześniej sprawdzał
    WYŁĄCZNIE oba remanenty — nie sprawdzał, czy każdy miesiąc roku
    dochodu jest formalnie zamknięty. Rok z zapomnianym, niezamkniętym
    miesiącem przechodził jako kompletny i liczył roczną podstawę (a
    więc i składkę roczną) od niepełnego dochodu, cicho. Ten sam defekt,
    który (`pit36_roczny`, skala) i (`pit36l_roczny`, liniowy)
    już zamykają — tu domykany w trzecim rozliczeniu rocznym.

    Miesiąc bez wpisów, ale bez zamknięcia (`2026-09` niżej), NIE jest
    miesiącem z zerowym dochodem — jest miesiącem, o którym program
    niczego nie wie."""
    _profil(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-07", "12000")
    for m in ("2026-07", "2026-08", "2026-10", "2026-11", "2026-12"):
        zamkniecie.zamknij_miesiac(conn, m)
    # `2026-09` CELOWO niezamknięty.
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )

    with pytest.raises(PodatkiError, match="2026-09"):
        skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
        )


def test_zmiana_formy_od_stycznia_nie_blokuje_rozliczenia_poprzedniego_roku(conn: sqlite3.Connection):
    """Liniowy w 2026, skala od 1.01.2027. Rok składkowy 2026/2027 rozlicza dochód 2026 stawką 4,9 %,
    a składka za styczeń 2027 ma podstawę minimalną, nie dochód grudnia na dawnej formie."""
    _rok_2026_z_dochodami(conn, {"2026-07": "12000", "2026-12": "60000"}, forma_opodatkowania=None)
    _profil(conn, forma_opodatkowania="liniowy", obowiazuje_do=date(2026, 12, 31))
    _profil(conn, forma_opodatkowania="skala", obowiazuje_od=date(2027, 1, 1))

    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )
    styczen = skladka_roczna.skladki_miesieczne(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )[-1]

    # 4,9 % × 72 000 zł = 3 528 zł, więcej niż minimum (432,54 zł za miesiąc).
    assert r.skladka_roczna == Decimal("3528.00")
    # Ręcznie: 6 × 432,54 (VII, IX–I) + 588,00 (VIII, od lipcowego dochodu 12 000 zł po 4,9 %) = 3 183,24.
    # 3 183,24 − 3 528,00 = −344,76: to dopłata, a nie nadpłata.
    assert (r.kierunek, r.roznica) == ("dopłata", Decimal("-344.76"))
    assert (styczen.miesiac, styczen.forma, styczen.dochod_podstawy) == ("2027-01", "skala", Decimal("0"))
    assert styczen.skladka == rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2027, 1, 1))


def test_miesiace_po_zakonczeniu_dzialalnosci_nie_maja_skladki(conn: sqlite3.Connection):
    _rok_2026_z_dochodami(conn, {"2026-07": "12000"})

    miesiace = skladka_roczna.skladki_miesieczne(
        conn,
        rok_skladkowy=2026,
        data_rozpoczecia=date(2026, 7, 14),
        dzis=PO_KONCU_OKRESU,
        data_zakonczenia=date(2026, 9, 30),
    )

    assert [m.miesiac for m in miesiace] == ["2026-07", "2026-08", "2026-09"]


def test_skladki_spoleczne_pomniejszaja_roczna_podstawe(tmp_path):
    """Art. 81 ust. 2 ustawy o świadczeniach: dochód pomniejsza się o składki na ubezpieczenia
    emerytalne, rentowe, chorobowe i wypadkowe opłacone w roku. Właściciel z pełnym ZUS (05 10 00).

    Ręcznie: dochód 2026 = 100 000,48 zł; składki społeczne za 12 miesięcy = 12 × 1 788,29 = 21 459,48 zł.
    Roczna podstawa = 100 000,48 − 21 459,48 = 78 541,00 zł; 4,9 % z niej = 3 848,509, czyli 3 848,51 zł.
    Minimum 12 × 4 806,00 zł × 9 % = 5 190,48 zł jest wyższe, więc składka roczna = 5 190,48 zł.
    Bez odliczenia składka od dochodu wyniosłaby 4,9 % × 100 000,48 = 4 900,02 zł."""
    conn = db.polacz(tmp_path / "zus.db")
    db.migruj(conn)
    zasiej_zus_wlasciciela(conn, rok=2026)
    _profil(conn, forma_opodatkowania="liniowy")
    try:
        _rok_2026_pelny(conn, {"2026-06": "100000.48"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
    finally:
        conn.close()

    assert r.skladki_spoleczne_odliczone == Decimal("21459.48")
    assert r.roczna_podstawa == Decimal("78541.00")
    assert r.skladka_od_dochodu == Decimal("3848.51")
    assert r.skladka_roczna == Decimal("5190.48")


def test_zalegla_skladka_grudnia_nie_blokuje_rocznego_rozliczenia(tmp_path):
    """Pełny ZUS właściciela od 1.01.2026, składki społeczne wpłacone za styczeń–listopad, grudzień zaległy.
    Rozliczenie roczne odlicza tylko wpłacone kwoty i podaje grudzień na liście zaległości, zamiast odmawiać.

    Ręcznie: dochod 2026 = 100 000,00 zł; składki społeczne za 11 miesięcy = 11 × 1 788,29 = 19 671,19 zł.
    Roczna podstawa = 100 000,00 − 19 671,19 = 80 328,81 zł. Przed poprawką `wylicz` odmawiał `podatki.skladka_nieoplacona`
    za 2026-12. Bramka PIT (`odliczenie_zaplacone_w_roku`) nadal odmawia za taką samą zaległość."""
    conn = db.polacz(tmp_path / "zus.db")
    db.migruj(conn)
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=(12,))
    _profil(conn, forma_opodatkowania="liniowy")
    try:
        _rok_2026_pelny(conn, {"2026-06": "100000"})
        r = skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
        )
        with pytest.raises(PodatkiError) as blad:
            skladki_spoleczne.odliczenie_zaplacone_w_roku(
                conn, rok=2026, miesiac_startowy="2026-01", data_zakonczenia=None
            )
    finally:
        conn.close()

    assert r.skladki_spoleczne_odliczone == Decimal("19671.19")
    assert r.roczna_podstawa == Decimal("80328.81")
    assert r.skladki_niezaplacone == ("2026-12",)
    assert blad.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA


def test_minimum_roczne_liczy_miesiace_do_zakonczenia_dzialalnosci(tmp_path):
    """Okres w kartotece nie ma daty końca, a działalność kończy się 30.09.2026 (config). Minimum z art. 81
    ust. 2b liczy miesiące podlegania do tej daty, tak jak składki miesięczne.

    Ręcznie: przychód 12 000 zł w lipcu. Składki VII–IX: lipiec i wrzesień po 432,54 zł (minimum, podstawa
    zerowa), sierpień 588,00 zł (4,9 % z lipcowego dochodu). Razem 1 453,08 zł.
    Minimum: 3 × 4 806,00 × 9 % = 1 297,62 zł, większe od 4,9 % z 12 000 (588,00 zł), więc składka roczna = 1 297,62 zł.
    Nadpłata 1 453,08 − 1 297,62 = 155,46 zł. Liczone do grudnia: 6 × 432,54 = 2 595,24 zł, fałszywa
    dopłata 1 142,16 zł."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 7, 1))
    # Forma liczy się od dnia rozpoczęcia (14.07), nie od 1.07: bez profilu na ten dzień rozliczenie odmawia
    # `podatki.brak_profilu`, a profil zaczyna się właśnie w dniu startu.
    _profil(conn, obowiazuje_od=date(2026, 7, 14), forma_opodatkowania="liniowy")
    try:
        # Remanent końcowy na dzień zakończenia (30.09), tak jak wymaga config; remanent 31.12 przy
        # dacie zakończenia w configu to rozjazd, który rozliczenie odmawia (`_zgodnosc_konca_roku`).
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 1), wartosc=Decimal("0"))
        _przychod(conn, "2026-07", "12000")
        for m in (7, 8, 9):
            zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            rok=2026,
            data_spisu=date(2026, 9, 30),
            wartosc=Decimal("0"),
            pozycje=[],
            dni_spisu_zakonczenia=frozenset({date(2026, 9, 30)}),
            ze_spisu_zakonczenia=True,
        )
        r = skladka_roczna.wylicz(
            conn,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 7, 14),
            dzis=PO_KONCU_OKRESU,
            data_zakonczenia=date(2026, 9, 30),
        )
    finally:
        conn.close()

    assert r.miesiecy_podlegania_w_roku_dochodu == 3
    assert r.suma_skladek_naleznych == Decimal("1453.08")
    assert r.skladka_roczna == Decimal("1297.62")
    assert (r.kierunek, r.roznica) == ("nadpłata", Decimal("155.46"))


def test_rok_zamkniety_w_czerwcu_nie_odmawia_skladek_za_lipiec(tmp_path):
    """Rozliczenie roczne odliczało składki społeczne do grudnia (`odliczenie_zaplacone_w_roku`
    bez `miesiac_koncowy`), więc rok zamknięty 30.06 odmawiał za lipiec, bo okres ubezpieczenia kończy się w czerwcu.
    Koniec roku jest ten sam co w PIT: miesiąc remanentu końcowego.
    Ręcznie: okres 05 10 00 od 1.01 do 30.06, składka 1 788,29 zł za każdy z 6 miesięcy, odliczenie
    6 × 1 788,29 = 10 729,74 zł."""
    polaczenie = db.polacz(tmp_path / "zamkniety.db")
    db.migruj(polaczenie)
    try:
        _profil(polaczenie, forma_opodatkowania="liniowy")
        uid = ubezpieczenie.zapisz_ubezpieczonego(
            polaczenie, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
        )
        ubezpieczenie.zapisz_okres(
            polaczenie,
            ubezpieczony_id=uid,
            kod_tytulu="05 10 00",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=date(2026, 6, 30),
            podstawa_zdrowotnej="dochod",
            zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
            podstawa_deklarowana="5652.00",
        )
        for miesiac in range(1, 7):
            wplaty.zapisz(
                polaczenie,
                rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
                data_wplaty=date(2026, miesiac, 10),
                okres=f"2026-{miesiac:02d}",
                kwota=SKLADKA_SPOLECZNA_MIESIECZNA,
            )
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )
        _przychod(polaczenie, "2026-01", "50000")
        for miesiac in range(1, 7):
            zamkniecie.zamknij_miesiac(polaczenie, f"2026-{miesiac:02d}")
        zamkniecie_roku.zapisz_remanent_koncowy(
            polaczenie,
            rok=2026,
            data_spisu=date(2026, 6, 30),
            wartosc=Decimal("0"),
            pozycje=[],
            dni_spisu_zakonczenia=frozenset({date(2026, 6, 30)}),
            ze_spisu_zakonczenia=True,
        )

        r = skladka_roczna.wylicz(
            polaczenie,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 1, 1),
            dzis=PO_KONCU_OKRESU,
            data_zakonczenia=date(2026, 6, 30),
        )
    finally:
        polaczenie.close()

    assert r.skladki_spoleczne_odliczone == Decimal("10729.74")


def _rok_zamkniety_30_06_bez_wpisu(tmp_path) -> sqlite3.Connection:
    """Kartoteka z okresem 05 10 od 1.01 bez daty końca, przychód 50 000 zł w styczniu, miesiące I–VI zamknięte,
    remanent końcowy 30.06 ze spisu zakończenia z configu. Bez wpisu przekształcenia, więc data końca musi być w configu.
    Zwraca połączenie, zamknięcie po stronie testu."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _przychod(conn, "2026-01", "50000")
    for m in range(1, 7):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 6, 30),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(2026, 6, 30)}),
        ze_spisu_zakonczenia=True,
    )
    return conn


def test_remanent_w_czerwcu_bez_daty_zakonczenia_w_configu_odmawia(tmp_path):
    """Dwa źródła końca roku (recenzja W44, uwaga 3): remanent 30.06 i pusta `data_zakonczenia` w configu.
    Okres w kartotece nie ma końca, więc bez odmowy składki miesięczne i miesiące podlegania liczyłyby się do
    grudnia, a PIT odliczałby składki tylko do czerwca. Program ma odmówić i podać obie daty, nie podać kwoty."""
    conn = _rok_zamkniety_30_06_bez_wpisu(tmp_path)
    try:
        with pytest.raises(PodatkiError, match="w configu brak"):
            skladka_roczna.wylicz(
                conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU
            )
    finally:
        conn.close()


def test_data_zakonczenia_w_configu_inna_niz_remanent_odmawia(tmp_path):
    """Ten sam rok, remanent 30.06, a config podaje 5.07. Składki miesięczne liczyłyby lipiec (miesiąc 5.07),
    a odliczenie składek i PIT kończą się czerwcem. Odmowa z obiema datami, zamiast jednej z dwóch kwot."""
    conn = _rok_zamkniety_30_06_bez_wpisu(tmp_path)
    try:
        with pytest.raises(PodatkiError, match="na 2026-06"):
            skladka_roczna.wylicz(
                conn,
                rok_skladkowy=2026,
                data_rozpoczecia=date(2026, 1, 1),
                dzis=PO_KONCU_OKRESU,
                data_zakonczenia=date(2026, 7, 5),
            )
    finally:
        conn.close()


def _wpis_przeksztalcenia(conn: sqlite3.Connection, wpis: date) -> None:
    """Wpis przekształcenia do KRS w bazie, jak zapisuje go `przeksztalcenie zapisz` (migracja 0199)."""
    conn.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (wpis.isoformat(),))
    conn.commit()


def _rok_z_wpisem_przeksztalcenia(tmp_path, wpis: date, *, ostatni_miesiac: int) -> sqlite3.Connection:
    """Okres 05 10 od 1.01 bez daty końca, bez przychodu: każdy miesiąc podlega minimalnej składce 432,54 zł.
    Wpis przekształcenia na `wpis`, miesiące 1–`ostatni_miesiac` zamknięte, remanent końcowy na DZIEŃ WPISU
    (spis przekształcenia zamyka JDG). Koniec działalności to dzień przed wpisem, a config jest pusty."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    for m in range(1, ostatni_miesiac + 1):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    _wpis_przeksztalcenia(conn, wpis)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=wpis,
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({wpis}),
        ze_spisu_zakonczenia=True,
    )
    return conn


@pytest.mark.parametrize("wpis", [date(2026, 7, 1), date(2026, 6, 15)])
def test_wpis_przeksztalcenia_bez_configu_liczy_miesiace_do_dnia_przed_wpisem(tmp_path, wpis):
    """Wpis 1.07.2026 (koniec 30.06) i wpis 15.06.2026 (koniec 14.06), config pusty. Miesiące podlegania i składki
    są za sześć miesięcy, bez lipca. Ręcznie: zero przychodu, minimum 4 806,00 × 9 % = 432,54 zł za miesiąc.
    Składki luty–czerwiec 5 × 432,54 = 2 162,70 zł. Minimum roczne 6 × 432,54 = 2 595,24 zł (większe od 4,9 %
    z zera), więc dopłata 432,54 zł. Przed poprawką pusty config odmawiał (koniec roku w configu brak)."""
    conn = _rok_z_wpisem_przeksztalcenia(tmp_path, wpis, ostatni_miesiac=6)
    try:
        r = skladka_roczna.wylicz(conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU)
    finally:
        conn.close()

    assert r.miesiecy_podlegania_w_roku_dochodu == 6
    assert r.suma_skladek_naleznych == Decimal("2162.70")
    assert r.skladka_roczna == Decimal("2595.24")
    assert r.roznica == Decimal("-432.54")


def test_wpis_przeksztalcenia_z_configiem_zgodnym_z_dniem_przed_wpisem_liczy_tak_samo(tmp_path):
    """Wpis 1.07.2026 i config 30.06 podają ten sam koniec: rozliczenie przechodzi bez zmian względem pustego configu."""
    conn = _rok_z_wpisem_przeksztalcenia(tmp_path, date(2026, 7, 1), ostatni_miesiac=6)
    try:
        r = skladka_roczna.wylicz(
            conn,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 1, 1),
            dzis=PO_KONCU_OKRESU,
            data_zakonczenia=date(2026, 6, 30),
        )
    finally:
        conn.close()

    assert r.suma_skladek_naleznych == Decimal("2162.70")
    assert r.skladka_roczna == Decimal("2595.24")


def test_wpis_przeksztalcenia_z_configiem_innym_niz_dzien_przed_wpisem_odmawia(tmp_path):
    """Wpis 1.07.2026 daje koniec 30.06, a config 15.06. Program nie wybiera jednej z dat: odmawia z obiema."""
    conn = _rok_z_wpisem_przeksztalcenia(tmp_path, date(2026, 7, 1), ostatni_miesiac=6)
    try:
        with pytest.raises(PodatkiError, match="2026-06-30"):
            skladka_roczna.wylicz(
                conn,
                rok_skladkowy=2026,
                data_rozpoczecia=date(2026, 1, 1),
                dzis=PO_KONCU_OKRESU,
                data_zakonczenia=date(2026, 6, 15),
            )
    finally:
        conn.close()


def test_wpis_przeksztalcenia_1_stycznia_nastepnego_roku_nie_liczy_stycznia(tmp_path):
    """Wpis 1.01.2027 zamyka JDG 31.12.2026. Rok składkowy 2026/2027 ma wtedy składki za luty–grudzień 2026, a styczeń
    2027 nie wchodzi. Taże ma minimalne roczne za 12 miesięcy dochodu. Ręcznie: 11 × 432,54 = 4 757,94 zł składek
    naleznych, 12 × 432,54 = 5 190,48 zł minimum, dopłata 432,54 zł. Przed poprawką styczeń 2027 wchodził do sum."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    _wpis_przeksztalcenia(conn, date(2027, 1, 1))
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    try:
        r = skladka_roczna.wylicz(conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 1, 1), dzis=PO_KONCU_OKRESU)
    finally:
        conn.close()

    assert r.miesiecy_podlegania_w_roku_dochodu == 12
    assert r.suma_skladek_naleznych == Decimal("4757.94")
    assert r.skladka_roczna == Decimal("5190.48")
    assert r.roznica == Decimal("-432.54")


@pytest.mark.parametrize(
    ("wpis", "data_zakonczenia"), [(date(2027, 7, 1), None), (None, date(2027, 6, 30))]
)
def test_koniec_dzialalnosci_w_nastepnym_roku_nie_blokuje_rozliczenia(tmp_path, wpis, data_zakonczenia):
    """Działalność kończy się 30.06.2027 (z wpisu albo z configu), a rozliczany jest cały rok 2026 z remanentem 31.12.
    To nie jest rozjazd dat. Ręcznie: luty 2026 – styczeń 2027 to 12 × 432,54 = 5 190,48 zł składek, minimum
    roczne 12 × 432,54 = 5 190,48 zł, różnica 0."""
    conn = _polacz_z_kartoteka_od(tmp_path, date(2026, 1, 1))
    _profil(conn, forma_opodatkowania="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    if wpis is not None:
        _wpis_przeksztalcenia(conn, wpis)
    try:
        r = skladka_roczna.wylicz(
            conn,
            rok_skladkowy=2026,
            data_rozpoczecia=date(2026, 1, 1),
            dzis=PO_KONCU_OKRESU,
            data_zakonczenia=data_zakonczenia,
        )
    finally:
        conn.close()

    assert r.miesiecy_podlegania_w_roku_dochodu == 12
    assert r.suma_skladek_naleznych == Decimal("5190.48")
    assert r.skladka_roczna == Decimal("5190.48")
    assert r.roznica == Decimal("0")


def test_wydruk_rozbieznosci_podaje_obie_podstawy_bez_poradnika(conn: sqlite3.Connection):
    """Rozbieżność w wydruku cytuje oba przepisy: art. 81 ust. 2b (rok kalendarzowy) i art. 79a ust. 1 pkt 2
    (rok składkowy). Ani jeden nie jest „poradnikiem”.

    Dane jak w test_dochod_ponizej_minimum_daje_nadplate: 3 000 zł w lipcu. Minimum z 6 miesięcy
    (art. 81 ust. 2b) to 2 595,24 zł; z 7 miesięcy (art. 79a pkt 2) to 3 027,78 zł."""
    _rok_2026_z_dochodami(conn, {"2026-07": "3000"})
    r = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=PO_KONCU_OKRESU
    )

    tekst = skladka_roczna.formatuj_wydruk(r)

    assert "| ustawa, art. 81 ust. 2b („w roku kalendarzowym”) | 6 | 2595.24 zł |" in tekst
    assert "| ustawa, art. 79a ust. 1 pkt 2 („w roku składkowym”) | 7 | 3027.78 zł |" in tekst
    assert "poradnik" not in tekst


def _zawieszenie_wrzesien_z_metoda_kasowa(conn: sqlite3.Connection) -> None:
    """Zawieszenie 1–30.09.2026 z odpowiedzią „tak” na pytanie o metodę kasową okresu."""
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, przychody_kasowe) "
        "VALUES ('2026-09-01', '2026-09-30', 'wniosek testowy', 1)"
    )


def _korekta_fk_nabywcy_z_nip(conn: sqlite3.Connection, kwota: str) -> int:
    """Faktura FV/2026/1 z 10.09.2026 i jej korekta FK/2026/2 z 12.09.2026 dla nabywcy z NIP (kol. 5
    „PL1234567890”). Wpis KPiR korekty niesie kwotę ze znakiem i wskazuje fakturę FK jako źródło."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana) VALUES (1, 'FV/2026/1', 2026, 1, 'FV', '2026-09-10', '2026-09-10', 0)"
    )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana, koryguje_fakture_id, typ_korekty) "
        "VALUES (2, 'FK/2026/2', 2026, 2, 'FK', '2026-09-12', '2026-09-10', 0, 1, 1)"
    )
    kursor = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis, "
        "zrodlo_typ, zrodlo_id, kol11_razem_przychod, kol16_razem_wydatki) "
        "VALUES (2026, 1, '2026-09', '2026-09-12', 'PL1234567890', 'Korekta FK/2026/2', "
        "'faktura_sprzedazy', 2, ?, '0')",
        (kwota,),
    )
    return kursor.lastrowid


def test_korekta_fk_nabywcy_z_nip_z_odpowiedzia_tak_zostaje_w_podstawie(conn: sqlite3.Connection):
    """Art. 14c ust. 4 i 5 PIT: seria inna niż FV nie mówi, czy korekta jest z metody kasowej, więc o jej wejściu
    do podstawy rozstrzyga odpowiedź o tym wpisie. Ręcznie: korekta −500,00 zł z 12.09.2026 w zawieszeniu
    1–30.09.2026, nabywca z NIP. Przy „tak” nic nie wychodzi z podstawy: wyłączony przychód 0,00 zł, koszt 0,00 zł,
    więc −500,00 zł zostaje w podstawie rocznej.

    Przed poprawką `_ocena_sprzedazy_kasowej` zwracała `inna_faktura` i funkcja odmawiała
    (`podatki.zawieszenie_kasowe_nieustalone`), zanim odpowiedź o wpisie mogła cokolwiek zmienić."""
    _zawieszenie_wrzesien_z_metoda_kasowa(conn)
    wpis = _korekta_fk_nabywcy_z_nip(conn, "-500")
    conn.execute("INSERT INTO zawieszenie_wpis_kasowy (kpir_wpis_id, kasowy) VALUES (?, 1)", (wpis,))

    assert skladka_roczna._przychod_i_koszt_zawieszony(conn, 2026) == (Decimal("0"), Decimal("0"))


def test_korekta_fk_nabywcy_z_nip_z_odpowiedzia_nie_wychodzi_z_podstawy(conn: sqlite3.Connection):
    """Ta sama korekta, odpowiedź „nie”: wychodzi z podstawy jak przy odpowiedzi „nie” dla całego okresu.
    Ręcznie: wyłączony przychód −500,00 zł (ujemny, więc podstawa rośnie o 500,00 zł), koszt 0,00 zł.
    Na starym kodzie test pada na zapisie odpowiedzi (brak tabeli `zawieszenie_wpis_kasowy`), a gdyby tabela
    była, na odmowie `podatki.zawieszenie_kasowe_nieustalone` z testu „tak”."""
    _zawieszenie_wrzesien_z_metoda_kasowa(conn)
    wpis = _korekta_fk_nabywcy_z_nip(conn, "-500")
    conn.execute("INSERT INTO zawieszenie_wpis_kasowy (kpir_wpis_id, kasowy) VALUES (?, 0)", (wpis,))

    assert skladka_roczna._przychod_i_koszt_zawieszony(conn, 2026) == (Decimal("-500"), Decimal("0"))


def test_korekta_fk_bez_odpowiedzi_odmawia_z_poleceniem_wpisu(conn: sqlite3.Connection):
    """Bez odpowiedzi o wpisie odmowa nazywa polecenie z numerem tego wpisu, żeby użytkownik wiedział, co wpisać.
    Przed poprawką komunikat wskazywał tylko `ustaw-kasowe` dla okresu, a korekty FK nie dało się rozstrzygnąć."""
    _zawieszenie_wrzesien_z_metoda_kasowa(conn)
    wpis = _korekta_fk_nabywcy_z_nip(conn, "-500")

    with pytest.raises(PodatkiError) as blad:
        skladka_roczna._przychod_i_koszt_zawieszony(conn, 2026)

    assert blad.value.kod == "podatki.zawieszenie_kasowe_nieustalone"
    assert f"podatki zawieszenie wpis-kasowy --kpir {wpis} --kasowy tak|nie" in str(blad.value)


def _dwie_korekty_fk_tego_samego_nabywcy(conn: sqlite3.Connection) -> tuple[int, int]:
    """Faktura FV/2026/1 z 10.09.2026 i dwie korekty FK tego samego nabywcy z NIP: FK/2026/2 na −500 zł (12.09.2026,
    wpis Lp. 1) i FK/2026/3 na +3000 zł (20.09.2026, wpis Lp. 2). Każda korekta ma własny wpis KPiR."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana) VALUES (1, 'FV/2026/1', 2026, 1, 'FV', '2026-09-10', '2026-09-10', 0)"
    )
    wpisy = []
    for faktura_id, data, lp, kwota in ((2, "2026-09-12", 1, "-500"), (3, "2026-09-20", 2, "3000")):
        conn.execute(
            "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
            "data_sprzedazy, usluga_budowlana, koryguje_fakture_id, typ_korekty) "
            "VALUES (?, ?, 2026, ?, 'FK', ?, '2026-09-10', 0, 1, 1)",
            (faktura_id, f"FK/2026/{faktura_id}", faktura_id, data),
        )
        kursor = conn.execute(
            "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis, "
            "zrodlo_typ, zrodlo_id, kol11_razem_przychod, kol16_razem_wydatki) "
            "VALUES (2026, ?, '2026-09', ?, 'PL1234567890', ?, 'faktura_sprzedazy', ?, ?, '0')",
            (lp, data, f"Korekta FK/2026/{faktura_id}", faktura_id, kwota),
        )
        wpisy.append(kursor.lastrowid)
    return wpisy[0], wpisy[1]


def test_odmowa_podaje_numer_lp_i_polecenie_kazdego_wpisu(conn: sqlite3.Connection):
    """Ręcznie: korekta −500 zł z 12.09.2026 (wpis Lp. 1) i korekta +3000 zł z 20.09.2026 (wpis Lp. 2), obie w
    zawieszeniu 1–30.09.2026, nabywca z NIP. Każdy wpis ma własny numer, kwotę i polecenie; nic nie łączy ich
    słowem „albo”. Przed poprawką odmowa podawała wpisy bez numerów i łączyła polecenia „albo”, więc asercja na
    „wpis KPiR nr … (Lp. 1, …, przychód -500 zł” padała."""
    _zawieszenie_wrzesien_z_metoda_kasowa(conn)
    pierwszy, drugi = _dwie_korekty_fk_tego_samego_nabywcy(conn)

    with pytest.raises(PodatkiError) as blad:
        skladka_roczna._przychod_i_koszt_zawieszony(conn, 2026)

    komunikat = str(blad.value)
    assert f"wpis KPiR nr {pierwszy} (Lp. 1, 2026-09-12, kontrahent PL1234567890, przychód -500 zł" in komunikat
    assert f"podatki zawieszenie wpis-kasowy --kpir {pierwszy} --kasowy tak|nie" in komunikat
    assert f"wpis KPiR nr {drugi} (Lp. 2, 2026-09-20, kontrahent PL1234567890, przychód 3000 zł" in komunikat
    assert f"podatki zawieszenie wpis-kasowy --kpir {drugi} --kasowy tak|nie" in komunikat
    # „albo” z powodu („korekta albo faktura zaliczkowa”) zostaje; zakazany jest spójnik między poleceniami.
    assert "albo podatki" not in komunikat
