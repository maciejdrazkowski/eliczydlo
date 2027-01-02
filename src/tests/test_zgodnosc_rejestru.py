"""Test zgodności starego rejestru stawek z danymi przepisów .

Dla każdego wiersza `tests/dane/przepisy/stare_klucze.tsv`, który ma przeniesiony zapis, porównuje
stary zapis z nowym na każdym początku i końcu okna wspólnego dla obu. Dla początku bez daty
(`date.min`) okno wspólne zaczyna się od pierwszego dnia nowego okna. Stary rejestr czyta tylko
ten test; kod programu go nie importuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.podatki import rejestr_regul as stary
from eliczydlo.przepisy import zbior
from eliczydlo.przepisy.kalendarz import czy_roboczy
from eliczydlo.przepisy.terminy import przesun, przesuniecie_z_tekstu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

ZESTAWIENIE = Path(__file__).resolve().parent / "dane" / "przepisy" / "stare_klucze.tsv"
PRZENIESIONE = ("przeniesiony", "przeniesiony_z_roznica", "juz_w_dane")
STATUSY = (*PRZENIESIONE, "nieprzeniesiony")
KONIEC = date.max
WYKAZ_STARY = "WYKAZ_STAWEK_AMORTYZACYJNYCH"


@dataclass(frozen=True, slots=True)
class Wiersz:
    stary: str
    nowy: str
    kod: str
    powod: str


def _wczytaj_zestawienie() -> list[Wiersz]:
    wynik: list[Wiersz] = []
    for linia in ZESTAWIENIE.read_text(encoding="utf-8").splitlines()[1:]:
        stary_klucz, nowy, kod, powod = (linia.split("\t") + ["", "", "", ""])[:4]
        wynik.append(Wiersz(stary_klucz, nowy, kod, powod))
    return wynik


WIERSZE = _wczytaj_zestawienie()
ZBIOR = zbior.wczytaj()


def _tablica(tekst: str) -> dict[str, tuple[str, ...]]:
    wynik: dict[str, tuple[str, ...]] = {}
    for linia in tekst.strip().splitlines():
        czesci = tuple(linia.split("|"))
        wynik[czesci[0]] = czesci[1:]
    return wynik


# Terminy: stary klucz, nowy klucz, typ (dzien: dzień miesiąca następnego, dni: po dniach,
# dni_roboczych: po dniach roboczych), przesunięcie, nazwa.
TERMINY = _tablica("""
dra_dzien_pozostali|zus.dra_dzien_pozostali|dzien|NASTEPNY_ROBOCZY|Termin DRA dla pozostałych płatników
dra_dzien_osoby_prawnej|zus.dra_dzien_osoby_prawnej|dzien|NASTEPNY_ROBOCZY|Termin DRA dla osób prawnych
zaliczka_pit_dzien|pit.zaliczka_dzien|dzien|NASTEPNY_ROBOCZY|Termin zaliczki PIT
pit4_dzien_zaliczki|pit.pit4_dzien_zaliczki|dzien|NASTEPNY_ROBOCZY|Termin wpłaty zaliczek płatnika na PIT-4
zaliczka_cit_dzien|cit.zaliczka_dzien|dzien|NASTEPNY_ROBOCZY|Termin zaliczki CIT
jpk_vat_dzien|vat.jpk_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_VAT
jpk_v7k_ewidencja_dzien|vat.jpk_v7k_ewidencja_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_V7K z ewidencji
jpk_v7k_kwartal_dzien|vat.jpk_v7k_kwartal_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_V7K kwartalnego
vat_ue_dzien|vat.ue_dzien|dzien|NASTEPNY_ROBOCZY|Termin składania informacji podsumowującej VAT-UE
zawiadomienie_kwartalne_vat_dzien|vat.zawiadomienie_kwartalne_dzien|dzien|NASTEPNY_ROBOCZY|Termin zawiadomienia o rozliczaniu kwartalnym
vat_dzien_deklaracji|vat.dzien_deklaracji|dzien|NASTEPNY_ROBOCZY|Termin składania deklaracji VAT
zapis_przychodu_kpir_dzien|kpir.termin_zapisu_przychodu|dzien|NASTEPNY_ROBOCZY|Termin zapisu przychodu w KPiR
wycena_spisu_dni|kpir.wycena_spisu_dni|dni|BRAK|Termin wyceny spisu z natury
pfron_dzien_wplaty|place.pfron_dzien_wplaty|dzien|NASTEPNY_ROBOCZY|Termin wpłaty na PFRON
ppk_wplaty_dzien|place.ppk_wplaty_dzien|dzien|NASTEPNY_ROBOCZY|Termin wpłaty PPK
wynagrodzenie_termin_wyplaty_dnia|place.wynagrodzenie_termin_wyplaty_dnia|dzien|POPRZEDNI_ROBOCZY|Termin wypłaty wynagrodzenia
korekta_119g_termin_dni|ordynacja.korekta_119g_termin_dni|dni|NASTEPNY_ROBOCZY|Termin korekty po zawiadomieniu z art. 200
vat_dni_ulgi_zle_dlugi|vat.ulga_zle_dlugi_dni|dni|BRAK|Liczba dni od terminu płatności dla ulgi na złe długi
vat_dni_kasowa_nabywca_nieczynny|vat.kasowa_nabywca_nieczynny_dni|dni|BRAK|Liczba dni dla kasowego rozliczenia z nabywcą nieczynnym
vat_dni_faktury_budowlanej|vat.faktura_budowlana_dni|dni|NASTEPNY_ROBOCZY|Liczba dni od wykonania usługi budowlanej na fakturze
vat_rachunek_termin_postanowienia_dni|vat.rachunek_termin_postanowienia_dni|dni|NASTEPNY_ROBOCZY|Termin wydania postanowienia przy rachunku
sme_dni_informacji_po_przekroczeniu|vat.sme_dni_informacji_po_przekroczeniu|dni_roboczych|BRAK|Termin informacji po przekroczeniu limitu SME
biala_lista_dni_zaw_nr|bank.biala_lista_dni_zaw_nr|dni|NASTEPNY_ROBOCZY|Termin zgłoszenia ZAW-NR po zleceniu przelewu
zmiana_danych_ceidg_termin_dni|ordynacja.zmiana_danych_ceidg_dni|dni|BRAK|Termin zgłoszenia zmiany danych w CEIDG
crbr_termin_dni_roboczych|bank.crbr_termin_dni_roboczych|dni_roboczych|BRAK|Termin zgłoszenia do rejestru beneficjentów
pcc_zgloszenie_termin_dni|pcc.zgloszenie_termin_dni|dni|NASTEPNY_ROBOCZY|Termin zgłoszenia czynności PCC
cit_zle_dlugi_dni|cit.zle_dlugi_dni|dni|BRAK|Liczba dni od terminu płatności dla złych długów CIT
zaplata_dni_od_doreczenia|ordynacja.zaplata_dni_od_doreczenia|dni|NASTEPNY_ROBOCZY|Termin płatności od doręczenia decyzji
zasilek_termin_wniosku_30a_dni|place.zasilek_termin_wniosku_30a_dni|dni|BRAK|Termin wniosku o zasiłek po porodzie
""")

# Okresy obowiązywania: stary klucz, nowy klucz, nazwa. Test bierze z nich zbiór nowych kluczy okresów.
OKRESY = _tablica("""
jpk_st_pit_zwolnienie|pit.jpk_st_zwolnienie|Zwolnienie z obowiązku JPK_ST dla PIT
ksiegi_st_cit_zwolnienie|ksiegi.st_cit_zwolnienie|Zwolnienie z obowiązku sprawozdania finansowego dla CIT
vat_mpp_numer_ksef_w_komunikacie|vat.mpp_numer_ksef_w_komunikacie|Obowiązek podania numeru KSeF w komunikacie MPP
biala_lista_zaplata_spoza_wykazu_wyklucza_koszt|bank.zaplata_spoza_wykazu_wyklucza_koszt|Zapłata spoza białej listy wyklucza koszt, PIT i CIT
mpp_zaplata_poza_mpp_wyklucza_koszt|vat.zaplata_poza_mpp_wyklucza_koszt|Zapłata poza MPP wyklucza koszt
zwrot_nadplaty_skladki_wniosek_rzs_r|zus.wniosek_rzs_r_zwrot_nadplaty|Termin wniosku RZS-R o zwrot nadpłaty składki zdrowotnej
""")
OKNA_STAREGO: dict[str, list[stary.Regula]] = {}
for _g in stary.REGULY:
    OKNA_STAREGO.setdefault(_g.klucz, []).append(_g)


def _wartosc_starego(klucz: str, dzien: date) -> Decimal | None:
    for g in OKNA_STAREGO.get(klucz, []):
        if g.obowiazuje(dzien):
            return g.wartosc
    return None


OKRESY_NOWE = {nowy for nowy, _ in OKRESY.values()}


def _wartosc_nowego(nowy: str, dzien: date) -> Decimal | None:
    """Wartość nowego zapisu na dzień. Okres bez obowiązywania to 0, a brak wartości to `None`."""
    try:
        if "/" in nowy:
            klucz, kod = nowy.split("/")
            for wiersz in ZBIOR.tabela(klucz, dzien).wiersze:
                if wiersz.kod == kod:
                    return wiersz.wartosc(f"{klucz}/{kod}/stawka").wartosc
            return None
        if nowy in OKRESY_NOWE:
            return Decimal(1) if ZBIOR.obowiazuje(nowy, dzien).obowiazuje else Decimal(0)
        return ZBIOR.wartosc(nowy, dzien).wartosc
    except Odmowa:
        # Okres bez wpisu nie obowiązuje, a wartość faktów bez wpisu jest brakiem.
        return Decimal(0) if nowy in OKRESY_NOWE else None


def _okna_nowego(nowy: str) -> list[tuple[date, date | None]]:
    klucz = nowy.split("/")[0]
    return [(o.od, o.do) for o in ZBIOR.wersje(klucz)]


def _wspolne_dni(stare: tuple[date, date | None], nowe: tuple[date, date | None]) -> list[date]:
    poczatek = max(stare[0], nowe[0])
    koniec = min(stare[1] or KONIEC, nowe[1] or KONIEC)
    if poczatek > koniec:
        return []
    return [poczatek] if koniec == KONIEC else [poczatek, koniec]


def _pary_do_sprawdzenia() -> list[tuple[str, str, date]]:
    """Pary faktów, okresów i wierszy tabel. Terminy sprawdza osobny test."""
    wynik: list[tuple[str, str, date]] = []
    for w in WIERSZE:
        if w.kod not in PRZENIESIONE or w.stary == WYKAZ_STARY or w.stary in TERMINY:
            continue
        for g in OKNA_STAREGO.get(w.stary, []):
            for nowe in _okna_nowego(w.nowy):
                for dzien in _wspolne_dni((g.obowiazuje_od, g.obowiazuje_do), nowe):
                    wynik.append((w.stary, w.nowy, dzien))
    return wynik


def _dzien_nastepnego_miesiaca(zdarzenie: date, dzien: int) -> date:
    pierwszy = (zdarzenie.replace(day=1) + timedelta(days=32)).replace(day=1)
    ostatni = (pierwszy + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return pierwszy.replace(day=min(dzien, ostatni.day))


def test_kazdy_stary_klucz_ma_wiersz() -> None:
    stare = set(OKNA_STAREGO)
    assert stare <= {w.stary for w in WIERSZE}
    assert len(stare) == 261


def test_liczby_sumuja_sie() -> None:
    stare = set(OKNA_STAREGO)
    klucze = [w for w in WIERSZE if w.stary in stare]
    assert len(klucze) == len(stare)
    assert all(w.kod in STATUSY for w in WIERSZE)
    wykaz = [w for w in WIERSZE if w.stary == WYKAZ_STARY]
    assert len(wykaz) == len(stary.WYKAZ_STAWEK_AMORTYZACYJNYCH)


def test_roznica_ma_powod_z_jednostka() -> None:
    for w in WIERSZE:
        if w.kod == "przeniesiony_z_roznica":
            assert "DU/" in w.powod or "MP/" in w.powod, w.stary


def test_nieprzeniesiony_ma_powod() -> None:
    for w in WIERSZE:
        if w.kod == "nieprzeniesiony":
            assert w.powod, w.stary


@pytest.mark.parametrize(("stary_klucz", "nowy", "dzien"), _pary_do_sprawdzenia())
def test_wartosc_zgodna_na_wspolnym_oknie(stary_klucz: str, nowy: str, dzien: date) -> None:
    oczekiwana = _wartosc_starego(stary_klucz, dzien)
    assert oczekiwana is not None, (stary_klucz, dzien)
    assert _wartosc_nowego(nowy, dzien) == oczekiwana, (stary_klucz, nowy, dzien)


def _n_dzien_roboczy(zdarzenie: date, liczba: int) -> date:
    # Dzień zdarzenia się nie liczy, a dzień roboczy to dzień z kalendarza (bez sobót, niedziel i świąt).
    dzien = zdarzenie
    pozostalo = liczba
    while pozostalo:
        dzien += timedelta(days=1)
        if czy_roboczy(dzien):
            pozostalo -= 1
    return dzien


def _oczekiwany_termin(typ: str, zdarzenie: date, liczba: int) -> date | None:
    if typ == "dzien":
        return _dzien_nastepnego_miesiaca(zdarzenie, liczba)
    if typ == "dni":
        return zdarzenie + timedelta(days=liczba)
    if typ == "dni_roboczych":
        return _n_dzien_roboczy(zdarzenie, liczba)
    return None


def test_termin_zgodny_z_rejestrem() -> None:
    for w in WIERSZE:
        if w.kod not in PRZENIESIONE or w.stary not in TERMINY:
            continue
        typ = TERMINY[w.stary][1]
        przesuniecie = przesuniecie_z_tekstu(TERMINY[w.stary][2])
        for g in OKNA_STAREGO[w.stary]:
            for nowe in _okna_nowego(w.nowy):
                for dzien in _wspolne_dni((g.obowiazuje_od, g.obowiazuje_do), nowe):
                    oczekiwany = _oczekiwany_termin(typ, dzien, int(g.wartosc))
                    if oczekiwany is None:
                        continue
                    termin = ZBIOR.termin(w.nowy, dzien)
                    assert termin.dzien_ustawowy == oczekiwany, (w.stary, dzien)
                    assert termin.dzien == przesun(oczekiwany, przesuniecie), (w.stary, dzien, przesuniecie)


def test_odsetki_handlowe_dwa_okna_z_dwoma_obwieszczeniami() -> None:
    okna = ZBIOR.wartosci("faktury.odsetki_handlowe_stopa", Okres(date(2026, 12, 15), date(2027, 1, 10)))
    assert [w.wartosc for w in okna] == [Decimal("0.1375"), Decimal("0.1375")]
    assert [w.podstawy[-1].eli for w in okna] == ["MP/2026/642", "MP/2026/1231"]


def test_limit_zwolnienia_vat_dziala_od_2028() -> None:
    assert ZBIOR.wartosc("vat.limit_zwolnienia", date(2028, 1, 1)).wartosc == Decimal("240000")


def test_dra_przed_2022_jest_opisana_roznica() -> None:
    wiersz = next(w for w in WIERSZE if w.stary == "dra_dzien_pozostali")
    assert wiersz.kod == "przeniesiony_z_roznica"
    assert "2021-12-31" in wiersz.powod


def test_wykaz_stawek_ma_wszystkie_wiersze_po_cieciu() -> None:
    tabela = ZBIOR.tabela("pit.wykaz_stawek_amortyzacyjnych", date(2026, 6, 1))
    assert len(tabela.wiersze) == len(stary.WYKAZ_STAWEK_AMORTYZACYJNYCH)


@pytest.mark.parametrize(
    ("klucz", "wartosc"),
    [("rdzen.fp_stawka", "0.01"), ("rdzen.fs_stawka", "0.0145"), ("rdzen.fgsp_stawka", "0.001")],
)
def test_fundusze_w_2025_na_30_06_2025(klucz: str, wartosc: str) -> None:
    # Odczyt w środku 2025 r. ma trafić w okno tego roku, a nie dać brak wartości.
    assert ZBIOR.wartosc(klucz, date(2025, 6, 30)).wartosc == Decimal(wartosc)
