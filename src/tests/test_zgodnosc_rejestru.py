"""Test zgodności starego rejestru stawek z danymi przepisów .

Dla każdego wiersza `tests/dane/przepisy/stare_klucze.tsv`, który ma przeniesiony zapis, porównuje
stary zapis z nowym na każdym początku i końcu okna wspólnego dla obu. Dla początku bez daty
(`date.min`) okno wspólne zaczyna się od pierwszego dnia nowego okna. Stary rejestr czyta tylko
ten test; kod programu go nie importuje.
"""

from __future__ import annotations

import sys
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

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import przenies_rejestr as pr  # noqa: E402

ZESTAWIENIE = Path(__file__).resolve().parent / "dane" / "przepisy" / "stare_klucze.tsv"
PRZENIESIONE = ("przeniesiony", "przeniesiony_z_roznica", "juz_w_dane")
STATUSY = (*PRZENIESIONE, "nieprzeniesiony")
KONIEC = date.max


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
TERMINY = pr._tablica(pr.TERMINY)
OKRESY = pr._tablica(pr.OKRESY)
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
        if w.kod not in PRZENIESIONE or w.stary == pr.WYKAZ_STARY or w.stary in TERMINY:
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
    wykaz = [w for w in WIERSZE if w.stary == pr.WYKAZ_STARY]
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
