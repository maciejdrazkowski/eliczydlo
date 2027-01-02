"""Stawki amortyzacyjne CIT na prawdziwych danych przepisu: Wykaz, indywidualna stawka, WNiP i zmiana stawki, art. 16i do 16m.

Oczekiwane wartości są przepisane z przykładów kroku N09-3-9, nie są liczone funkcjami testowanymi.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
    PrzyczynaWspolczynnika,
    RodzajSkladnika,
    RodzajWnip,
    RodzajZmianyStawki,
)
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import (
    WYBOR_STAWKA_INDYWIDUALNA,
    WYBOR_STAWKA_WNIP,
    WYBOR_STAWKA_WYKAZU,
    WYBOR_ZMIANA_STAWKI,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
NA_DZIEN = date(2027, 12, 31)
WPROWADZONO_2026 = date(2026, 6, 1)
TERMIN_2027 = date(2028, 3, 31)


def _liczenie[D](wybor: Wybor[D], dane: D) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=NA_DZIEN, przepisy=wczytaj_przepisy())


def _wynik(o: Obliczenie) -> dict[str, Decimal]:
    return {k.klucz: k.wartosc for k in o.kwoty if k.klucz in o.wyniki}


def _okres_i_stawka(o: Obliczenie) -> tuple[Decimal, Decimal]:
    wynik = _wynik(o)
    return next(v for k, v in wynik.items() if k != "stawka"), wynik["stawka"]


def _okres(miesiac: int, rok: int) -> Okres:
    return Okres.miesiac(rok, miesiac)


# Wykaz: współczynniki z art. 16i ust. 2 i obniżenie z ust. 5.
@pytest.mark.parametrize(
    ("kod", "przyczyna", "wspolczynnik", "stawka_obnizona", "oczekiwana"),
    [
        ("05_20_506", PrzyczynaWspolczynnika.BRAK, None, None, Decimal("0.2")),
        ("01_25_10", PrzyczynaWspolczynnika.POGORSZONE, Decimal("1.2"), None, Decimal("0.03")),
        ("01_25_10", PrzyczynaWspolczynnika.ZLE, Decimal("1.4"), None, Decimal("0.035")),
        ("05_20_506", PrzyczynaWspolczynnika.INTENSYWNE, Decimal("1.4"), None, Decimal("0.28")),
        ("05_20_506", PrzyczynaWspolczynnika.POSTEP, Decimal("2.0"), None, Decimal("0.4")),
        ("01_25_10", PrzyczynaWspolczynnika.OBNIZENIE, None, Decimal("0.001"), Decimal("0.001")),
    ],
)
def test_stawka_wykazu_wartosc(
    kod: str,
    przyczyna: PrzyczynaWspolczynnika,
    wspolczynnik: Decimal | None,
    stawka_obnizona: Decimal | None,
    oczekiwana: Decimal,
) -> None:
    o = _liczenie(WYBOR_STAWKA_WYKAZU, DaneStawkiWykazu(kod, przyczyna, wspolczynnik, stawka_obnizona))
    klucz = "stawka_obnizona" if przyczyna is PrzyczynaWspolczynnika.OBNIZENIE else "stawka_podwyzszona"
    assert _wynik(o)[klucz] == oczekiwana


@pytest.mark.parametrize(
    ("kod", "przyczyna", "wspolczynnik", "stawka_obnizona", "kod_odmowy"),
    [
        ("02_25_224", PrzyczynaWspolczynnika.POSTEP, Decimal("2.0"), None, "cit.stawka_wspolczynnik"),
        ("07_7_77", PrzyczynaWspolczynnika.INTENSYWNE, Decimal("1.4"), None, "cit.stawka_wspolczynnik"),
        ("05_20_506", PrzyczynaWspolczynnika.POSTEP, Decimal("2.1"), None, "cit.stawka_wspolczynnik"),
        ("05_20_506", PrzyczynaWspolczynnika.POSTEP, Decimal("0.9"), None, "cit.stawka_wspolczynnik"),
        ("01_25_10", PrzyczynaWspolczynnika.OBNIZENIE, None, Decimal("0.03"), "cit.stawka_powyzej_wykazu"),
    ],
)
def test_stawka_wykazu_odmowa(
    kod: str,
    przyczyna: PrzyczynaWspolczynnika,
    wspolczynnik: Decimal | None,
    stawka_obnizona: Decimal | None,
    kod_odmowy: str,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_WYKAZU, DaneStawkiWykazu(kod, przyczyna, wspolczynnik, stawka_obnizona))
    assert blad.value.kod == kod_odmowy


def _indywidualna(
    rodzaj: RodzajSkladnika,
    okres: int,
    wartosc: str = "100000",
    uzywany: int | None = None,
    ulepszenie: str | None = None,
    wprowadzono: date = WPROWADZONO_2026,
    oddano: date | None = None,
) -> DaneStawkiIndywidualnejCit:
    return DaneStawkiIndywidualnejCit(
        rodzaj=rodzaj,
        pierwszy_raz_w_ewidencji=True,
        uzywany_miesiecy=uzywany,
        wartosc_poczatkowa=Decimal(wartosc),
        wydatki_na_ulepszenie=None if ulepszenie is None else Decimal(ulepszenie),
        wprowadzono=wprowadzono,
        oddano_pierwszy_raz=oddano,
        okres_miesiecy=okres,
    )


# Indywidualna stawka: najkrótszy okres i stawka, art. 16j ust. 1 i 2.
@pytest.mark.parametrize(
    ("dane", "najkrotszy", "stawka"),
    [
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 24, "25000", uzywany=6), Decimal(24), Decimal("0.5")),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 25, "24999", uzywany=6), Decimal(24), Decimal("0.48")),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 36, "50000", uzywany=6), Decimal(36), Decimal("0.3333333333333333333333333333")),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 60, "50001", uzywany=6), Decimal(60), Decimal("0.2")),
        (_indywidualna(RodzajSkladnika.SRODEK_TRANSPORTU, 30, "25000", uzywany=6), Decimal(30), Decimal("0.4")),
        (_indywidualna(RodzajSkladnika.BUDYNEK_LUB_BUDOWLA, 120, "100000", uzywany=60), Decimal(120), Decimal("0.1")),
        (_indywidualna(RodzajSkladnika.BUDYNEK_TRZYLETNI, 36, "100000", uzywany=60), Decimal(36), Decimal("0.3333333333333333333333333333")),
        (
            _indywidualna(RodzajSkladnika.BUDYNEK_STAWKA_2_5, 240, "100000", uzywany=240, wprowadzono=date(2026, 5, 1), oddano=date(2006, 5, 1)),
            Decimal(240),
            Decimal("0.05"),
        ),
        (
            _indywidualna(RodzajSkladnika.BUDYNEK_STAWKA_2_5, 120, "100000", uzywany=240, wprowadzono=date(2026, 5, 1), oddano=date(1980, 5, 1)),
            Decimal(120),
            Decimal("0.1"),
        ),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 24, "10000", ulepszenie="2000"), Decimal(24), Decimal("0.5")),
        (_indywidualna(RodzajSkladnika.BUDYNEK_LUB_BUDOWLA, 120, "10000", uzywany=5, ulepszenie="3000"), Decimal(120), Decimal("0.1")),
    ],
)
def test_stawka_indywidualna_wartosc(dane: DaneStawkiIndywidualnejCit, najkrotszy: Decimal, stawka: Decimal) -> None:
    o = _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane)
    okres, wynik_stawka = _okres_i_stawka(o)
    assert okres == najkrotszy
    assert wynik_stawka == stawka


@pytest.mark.parametrize(
    ("dane", "kod_odmowy"),
    [
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 24, "25001", uzywany=6), "cit.okres_amortyzacji_za_krotki"),
        (_indywidualna(RodzajSkladnika.SRODEK_TRANSPORTU, 29, "25000", uzywany=6), "cit.okres_amortyzacji_za_krotki"),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 24, "10000", uzywany=5), "cit.stawka_indywidualna_warunki"),
        (_indywidualna(RodzajSkladnika.MASZYNA_GRUPY_3_6_8, 24, "10000", ulepszenie="1999"), "cit.stawka_indywidualna_warunki"),
    ],
)
def test_stawka_indywidualna_odmowa(dane: DaneStawkiIndywidualnejCit, kod_odmowy: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane)
    assert blad.value.kod == kod_odmowy


# Wartości niematerialne i prawne, art. 16m ust. 1 i 2.
@pytest.mark.parametrize(
    ("rodzaj", "okres", "umowa", "stawka"),
    [
        (RodzajWnip.LICENCJA_I_PRAWA_AUTORSKIE, 24, None, Decimal("0.5")),
        (RodzajWnip.POZOSTALE, 60, None, Decimal("0.2")),
        (RodzajWnip.PRACE_ROZWOJOWE, 12, None, Decimal(1)),
        (RodzajWnip.LICENCJA_FILMOWA, 18, 18, Decimal("0.6666666666666666666666666667")),
        (RodzajWnip.LICENCJA_I_PRAWA_AUTORSKIE, 25, None, Decimal("0.48")),
        (RodzajWnip.POZOSTALE, 61, None, Decimal("0.1967213114754098360655737705")),
    ],
)
def test_stawka_wnip_wartosc(rodzaj: RodzajWnip, okres: int, umowa: int | None, stawka: Decimal) -> None:
    o = _liczenie(WYBOR_STAWKA_WNIP, DaneStawkiWnip(rodzaj, okres, umowa))
    assert _wynik(o)["stawka"] == stawka


@pytest.mark.parametrize(
    ("rodzaj", "okres", "kod_odmowy"),
    [
        (RodzajWnip.LICENCJA_I_PRAWA_AUTORSKIE, 23, "cit.okres_amortyzacji_za_krotki"),
        (RodzajWnip.POZOSTALE, 59, "cit.okres_amortyzacji_za_krotki"),
        (RodzajWnip.PRACE_ROZWOJOWE, 11, "cit.okres_amortyzacji_za_krotki"),
    ],
)
def test_stawka_wnip_odmowa(rodzaj: RodzajWnip, okres: int, kod_odmowy: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_WNIP, DaneStawkiWnip(rodzaj, okres, None))
    assert blad.value.kod == kod_odmowy


def _zmiana(
    rodzaj: RodzajZmianyStawki,
    przyczyna: PrzyczynaWspolczynnika,
    od_miesiaca: Okres,
    dzien_zmiany: date = TERMIN_2027,
    poczatek_roku: date = date(2027, 1, 1),
    wprowadzono: date = WPROWADZONO_2026,
    dzien_okolicznosci: date | None = None,
    zwolniona: bool = False,
) -> DaneZmianyStawki:
    return DaneZmianyStawki(
        rodzaj=rodzaj,
        przyczyna=przyczyna,
        od_miesiaca=od_miesiaca,
        wprowadzono=wprowadzono,
        poczatek_roku=poczatek_roku,
        dzien_okolicznosci=dzien_okolicznosci,
        dzien_zmiany=dzien_zmiany,
        termin_zeznania=TERMIN_2027,
        dzialalnosc_zwolniona=zwolniona,
    )


# Zmiana stawki: miesiąc z art. 16i ust. 3 do 5 i termin z ust. 9, przykłady 001 do 010 kroku.
@pytest.mark.parametrize(
    "dane",
    [
        _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _okres(1, 2027)),
        _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _okres(1, 2027), dzien_zmiany=date(2028, 3, 30)),
        _zmiana(RodzajZmianyStawki.PODWYZSZENIE, PrzyczynaWspolczynnika.ZLE, _okres(6, 2027), dzien_okolicznosci=date(2027, 5, 10)),
        _zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.POSTEP, _okres(1, 2027)),
        _zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.ZLE, _okres(6, 2027), dzien_okolicznosci=date(2027, 5, 10)),
        _zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.POSTEP, _okres(4, 2027), wprowadzono=date(2027, 3, 12)),
        _zmiana(
            RodzajZmianyStawki.OBNIZENIE,
            PrzyczynaWspolczynnika.BRAK,
            _okres(1, 2026),
            dzien_zmiany=date(2027, 3, 31),
            poczatek_roku=date(2026, 1, 1),
            wprowadzono=date(2025, 6, 1),
        ),
    ],
)
def test_zmiana_stawki_dozwolona(dane: DaneZmianyStawki) -> None:
    _liczenie(WYBOR_ZMIANA_STAWKI, dane)


@pytest.mark.parametrize(
    ("dane", "kod_odmowy"),
    [
        (_zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _okres(1, 2027), dzien_zmiany=date(2028, 4, 1)), "cit.zmiana_stawki_po_terminie"),
        (
            _zmiana(
                RodzajZmianyStawki.OBNIZENIE,
                PrzyczynaWspolczynnika.BRAK,
                _okres(1, 2026),
                dzien_zmiany=date(2027, 3, 31),
                poczatek_roku=date(2026, 1, 1),
                wprowadzono=date(2025, 6, 1),
            ),
            "cit.zmiana_stawki_po_terminie",
        ),
        (_zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _okres(5, 2027)), "cit.zmiana_stawki_miesiac"),
        (_zmiana(RodzajZmianyStawki.PODWYZSZENIE, PrzyczynaWspolczynnika.ZLE, _okres(5, 2027), dzien_okolicznosci=date(2027, 5, 10)), "cit.zmiana_stawki_miesiac"),
        (_zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _okres(1, 2027), zwolniona=True), "cit.zmiana_stawki_miesiac"),
        (_zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.POSTEP, _okres(5, 2027)), "cit.zmiana_stawki_miesiac"),
    ],
)
def test_zmiana_stawki_odmowa(dane: DaneZmianyStawki, kod_odmowy: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_ZMIANA_STAWKI, dane)
    assert blad.value.kod == kod_odmowy
