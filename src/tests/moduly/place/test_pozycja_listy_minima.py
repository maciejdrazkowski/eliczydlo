"""Pozycja listy i minima z kroku N06-place-1-6: wartości przepisane z przykładów P-01 do P-05, G-01 do G-05 i M-01 do M-04."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_pozycja import DaneGodzinowe, DaneMiesieczne, DanePozycji
from eliczydlo.moduly.place.reguly_pozycja import WYBOR_MINIMUM_GODZINOWE, WYBOR_MINIMUM_MIESIECZNE, WYBOR_POZYCJI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_PODSTAWA = Podstawa("DU/2025/1242", "§ 1")


def _pary(przepisy: tuple[Podstawa, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((p.eli, p.jednostka) for p in przepisy)

# Wartości z przepisy/dane: płaca minimalna (rdzen) i minimalna stawka godzinowa (place) na 2026 i 2027 rok.
_WARTOSCI: dict[str, tuple[tuple[date, date, str, Jednostka], ...]] = {
    "rdzen.minimalne_wynagrodzenie": (
        (date(2026, 1, 1), date(2026, 12, 31), "4806", Jednostka.ZL),
        (date(2027, 1, 1), date(2027, 12, 31), "4950", Jednostka.ZL),
    ),
    "place.minimalna_stawka_godzinowa": (
        (date(2026, 1, 1), date(2026, 12, 31), "31.40", Jednostka.ZL),
        (date(2027, 1, 1), date(2027, 12, 31), "32.30", Jednostka.ZL),
    ),
}


class PrzepisyPozycji:
    """Protokół `Przepisy` tylko dla pozycji i minimów. Brak wartości na dzień to odmowa, jak w prawdziwym odczycie."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for od, do, wartosc, jednostka in _WARTOSCI[klucz]:
            okno = Okno(od, do)
            if okno.zawiera(dzien):
                return Wartosc(klucz, "Wartość testowa", Decimal(wartosc), jednostka, okno, (_PODSTAWA,))
        raise Odmowa(
            "przepisy.brak_wartosci",
            f"Brak wartości {klucz} na {dzien:%d.%m.%Y}.",
            "Uzupełnij przepis o ten dzień.",
        )

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez pozycję listy i minima.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez pozycję listy i minima.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> object:
        raise NotImplementedError("Terminy nie są używane przez pozycję listy i minima.")

    def obowiazuje(self, klucz: str, dzien: date) -> object:
        raise NotImplementedError("Stosowanie nie jest używane przez pozycję listy i minima.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> object:
        raise NotImplementedError("Brzmienie nie jest używane przez pozycję listy i minima.")


PRZEPISY = PrzepisyPozycji()
CECHY_JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _pozycja(
    wynagrodzenie: str = "0",
    zasilki: str = "0",
    skladki_ub: str = "0",
    zdrowotna: str = "0",
    podatek: str = "0",
    ppk_ub: str = "0",
    skladki_platnika: str = "0",
    fp_fs: str = "0",
    fgsp: str = "0",
    ppk_pracodawca: str = "0",
) -> DanePozycji:
    return DanePozycji(
        wynagrodzenie=Decimal(wynagrodzenie),
        zasilki=Decimal(zasilki),
        skladki_ubezpieczonego=Decimal(skladki_ub),
        zdrowotna=Decimal(zdrowotna),
        podatek=Decimal(podatek),
        ppk_uczestnika=Decimal(ppk_ub),
        skladki_platnika=Decimal(skladki_platnika),
        fp_fs=Decimal(fp_fs),
        fgsp=Decimal(fgsp),
        ppk_pracodawcy=Decimal(ppk_pracodawca),
    )


def _pozycja_listy(dane: DanePozycji) -> Obliczenie:
    return policz(WYBOR_POZYCJI, dane, cechy=CECHY_JDG, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)


def _godzinowe(dzien: date, godziny: str, wynagrodzenie: str, wylaczone: bool = False) -> Obliczenie:
    dane = DaneGodzinowe(wynagrodzenie=Decimal(wynagrodzenie), godziny=Decimal(godziny), wylaczone=wylaczone)
    return policz(WYBOR_MINIMUM_GODZINOWE, dane, cechy=CECHY_JDG, na_dzien=dzien, przepisy=PRZEPISY)


def _miesieczne(dzien: date, licznik: int, mianownik: int, wynagrodzenie: str) -> Obliczenie:
    dane = DaneMiesieczne(
        wynagrodzenie=Decimal(wynagrodzenie), wymiar_licznik=licznik, wymiar_mianownik=mianownik,
    )
    return policz(WYBOR_MINIMUM_MIESIECZNE, dane, cechy=CECHY_JDG, na_dzien=dzien, przepisy=PRZEPISY)


def test_p01_etat_z_pelnymi_skladkami_daje_netto_naleznosc_i_koszt() -> None:
    ob = _pozycja_listy(_pozycja(
        wynagrodzenie="5000", skladki_ub="685.50", zdrowotna="388.31", podatek="188",
        skladki_platnika="896.50", fp_fs="122.50", fgsp="5.00",
    ))
    assert ob.kwota("netto").wartosc == Decimal("3738.19")
    assert ob.kwota("naleznosc_od_osoby").wartosc == Decimal("0")
    assert ob.kwota("koszt_pracodawcy").wartosc == Decimal("6024.00")


def test_p02_niedobor_o_zlotowke_daje_zero_netto_i_naleznosc_od_osoby() -> None:
    ob = _pozycja_listy(_pozycja(wynagrodzenie="100", skladki_ub="80", podatek="21"))
    assert ob.kwota("netto").wartosc == Decimal("0")
    assert ob.kwota("naleznosc_od_osoby").wartosc == Decimal("1.00")
    assert ob.kwota("koszt_pracodawcy").wartosc == Decimal("100.00")


def test_p03_zero_po_odliczeniach_nie_jest_niedoborem() -> None:
    ob = _pozycja_listy(_pozycja(wynagrodzenie="100", skladki_ub="80", podatek="20"))
    assert ob.kwota("netto").wartosc == Decimal("0.00")
    assert ob.kwota("naleznosc_od_osoby").wartosc == Decimal("0")


def test_p04_grosz_nadwyzki_daje_netto_grosz() -> None:
    ob = _pozycja_listy(_pozycja(wynagrodzenie="100", skladki_ub="80", podatek="19"))
    assert ob.kwota("netto").wartosc == Decimal("1.00")
    assert ob.kwota("naleznosc_od_osoby").wartosc == Decimal("0")


def test_p05_zasilki_i_ppk_wchodza_do_netto_a_zasilki_nie_do_kosztu() -> None:
    ob = _pozycja_listy(_pozycja(wynagrodzenie="1000", zasilki="500", ppk_ub="20", ppk_pracodawca="15"))
    assert ob.kwota("netto").wartosc == Decimal("1480.00")
    assert ob.kwota("koszt_pracodawcy").wartosc == Decimal("1015.00")


def test_g01_minimum_godzinowe_rowne_stawce_daje_brakuje_zero() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "314")
    assert ob.kwota("brakuje").wartosc == Decimal("0")


def test_g02_minimum_godzinowe_o_grosz_nizej_daje_brakuje_grosz() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "313")
    assert ob.kwota("brakuje").wartosc == Decimal("1.00")


def test_g03_minimum_godzinowe_powyzej_stawki_daje_brakuje_zero() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "315")
    assert ob.kwota("brakuje").wartosc == Decimal("0")


def test_g04_minimum_godzinowe_w_2027_liczy_stawke_z_2027() -> None:
    ob = _godzinowe(date(2027, 1, 31), "10", "314")
    assert ob.kwota("brakuje").wartosc == Decimal("9.00")


def test_g05_wylaczenie_z_art_8d_daje_brakuje_zero() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "100", wylaczone=True)
    assert ob.kwota("brakuje").wartosc == Decimal("0")


def test_m01_etat_polowy_rowny_polowie_minimum_daje_brakuje_zero() -> None:
    ob = _miesieczne(date(2026, 12, 31), 1, 2, "2403")
    assert ob.kwota("naleznosc").wartosc == Decimal("2403")
    assert ob.kwota("brakuje").wartosc == Decimal("0")


def test_m02_etat_polowy_o_grosz_nizej_daje_brakuje_grosz() -> None:
    ob = _miesieczne(date(2026, 12, 31), 1, 2, "2402")
    assert ob.kwota("brakuje").wartosc == Decimal("1.00")


def test_m03_etat_polowy_powyzej_minimum_daje_brakuje_zero() -> None:
    ob = _miesieczne(date(2026, 12, 31), 1, 2, "2404")
    assert ob.kwota("brakuje").wartosc == Decimal("0")


def test_m04_etat_polowy_w_2027_liczy_minimum_z_2027() -> None:
    ob = _miesieczne(date(2027, 1, 31), 1, 2, "2403")
    assert ob.kwota("brakuje").wartosc == Decimal("72.00")


def test_m05_minimum_w_wymiarze_cytuje_art_8_ust_1() -> None:
    ob = _miesieczne(date(2026, 12, 31), 1, 2, "2403")
    assert _pary(ob.kwota("naleznosc").przepisy) == (("DU/2002/1679", "art. 8 ust. 1"),)


def test_g06_bez_wylaczenia_art_8a_opiera_sie_na_art_8d_ust_1() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "314")
    assert ob.ustalenie("zastosowanie").wartosc is True
    assert _pary(ob.ustalenie("zastosowanie").przepisy) == (("DU/2002/1679", "art. 8d ust. 1"),)


def test_g07_wylaczenie_z_art_8d_cytuje_art_8d_ust_1() -> None:
    ob = _godzinowe(date(2026, 12, 31), "10", "100", wylaczone=True)
    assert _pary(ob.kwota("brakuje").przepisy) == (("DU/2002/1679", "art. 8d ust. 1"),)
