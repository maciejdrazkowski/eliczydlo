"""Stawki amortyzacyjne CIT na prawdziwych danych przepisu: Wykaz, indywidualna stawka, WNiP i zmiana stawki, art. 16i–16m.

Oczekiwane wartości są przepisane z przykładów kroku N09-3-9, nie z wyniku programu.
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
from eliczydlo.moduly.cit.usluga_amortyzacja import wiersze_wykazu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
ROK_2026 = date(2026, 12, 31)
ROK_2027 = date(2027, 12, 31)
TERMIN_2028 = date(2028, 3, 31)
WPROWADZONO_2026 = date(2026, 6, 1)


def _liczenie[D](wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


def _stawka(o: Obliczenie) -> Decimal:
    # Wykaz daje jeden wynik: stawkę podwyższoną, obniżoną albo samą stawkę z Wykazu.
    wartosci = [k.wartosc for k in o.kwoty if k.klucz in o.wyniki]
    assert len(wartosci) == 1
    return wartosci[0]


def _wynik(o: Obliczenie, klucz: str) -> Decimal:
    return next(k.wartosc for k in o.kwoty if k.klucz == klucz)


# Wykaz, art. 16i ust. 2 i 5, przykłady 001 do 013 kroku N09-3-9.
@pytest.mark.parametrize(
    ("kod", "przyczyna", "wspolczynnik", "stawka_obnizona", "na_dzien", "oczekiwana"),
    [
        ("07_20_741", PrzyczynaWspolczynnika.BRAK, None, None, ROK_2026, Decimal("0.20")),
        ("04_30_487", PrzyczynaWspolczynnika.POSTEP, Decimal("2.0"), None, ROK_2026, Decimal("0.60")),
        ("04_30_487", PrzyczynaWspolczynnika.POSTEP, Decimal("1.99"), None, ROK_2026, Decimal("0.597")),
        ("01_25_110", PrzyczynaWspolczynnika.ZLE, Decimal("1.4"), None, ROK_2026, Decimal("0.035")),
        ("01_25_110", PrzyczynaWspolczynnika.ZLE, Decimal("1.39"), None, ROK_2026, Decimal("0.03475")),
        ("01_25_110", PrzyczynaWspolczynnika.POGORSZONE, Decimal("1.2"), None, ROK_2026, Decimal("0.03")),
        ("01_25_110", PrzyczynaWspolczynnika.POGORSZONE, Decimal("1.19"), None, ROK_2026, Decimal("0.02975")),
        ("07_20_742", PrzyczynaWspolczynnika.INTENSYWNE, Decimal("1.4"), None, ROK_2026, Decimal("0.28")),
        ("07_20_742", PrzyczynaWspolczynnika.INTENSYWNE, Decimal("1.39"), None, ROK_2026, Decimal("0.278")),
        ("07_20_741", PrzyczynaWspolczynnika.OBNIZENIE, None, Decimal("0.10"), ROK_2026, Decimal("0.10")),
        ("07_20_741", PrzyczynaWspolczynnika.OBNIZENIE, None, Decimal("0.20"), ROK_2026, Decimal("0.20")),
        # Przykład 013: składnik wprowadzony 10.01.2026, stawka na dzień 31.12.2026.
        ("07_20_741", PrzyczynaWspolczynnika.BRAK, None, None, date(2026, 12, 31), Decimal("0.20")),
    ],
)
def test_stawka_wykazu_wartosc(
    kod: str,
    przyczyna: PrzyczynaWspolczynnika,
    wspolczynnik: Decimal | None,
    stawka_obnizona: Decimal | None,
    na_dzien: date,
    oczekiwana: Decimal,
) -> None:
    o = _liczenie(WYBOR_STAWKA_WYKAZU, DaneStawkiWykazu(kod, przyczyna, wspolczynnik, stawka_obnizona), na_dzien)
    assert _stawka(o) == oczekiwana


@pytest.mark.parametrize(
    ("kod", "przyczyna", "wspolczynnik", "stawka_obnizona", "kod_odmowy"),
    [
        ("04_30_487", PrzyczynaWspolczynnika.POSTEP, Decimal("2.01"), None, "cit.stawka_wspolczynnik"),
        ("01_25_110", PrzyczynaWspolczynnika.ZLE, Decimal("1.41"), None, "cit.stawka_wspolczynnik"),
        ("01_25_110", PrzyczynaWspolczynnika.POGORSZONE, Decimal("1.21"), None, "cit.stawka_wspolczynnik"),
        ("07_20_742", PrzyczynaWspolczynnika.INTENSYWNE, Decimal("1.41"), None, "cit.stawka_wspolczynnik"),
        ("07_20_741", PrzyczynaWspolczynnika.POSTEP, Decimal("2.0"), None, "cit.stawka_wspolczynnik"),
        ("07_20_741", PrzyczynaWspolczynnika.OBNIZENIE, None, Decimal("0.21"), "cit.stawka_powyzej_wykazu"),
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
        _liczenie(WYBOR_STAWKA_WYKAZU, DaneStawkiWykazu(kod, przyczyna, wspolczynnik, stawka_obnizona), ROK_2026)
    assert blad.value.kod == kod_odmowy


def _indywidualna(
    rodzaj: RodzajSkladnika,
    okres: int,
    wartosc: str = "100000",
    uzywany: int | None = None,
    ulepszenie: str | None = None,
    oddano: date | None = None,
    wprowadzono: date = WPROWADZONO_2026,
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


M = RodzajSkladnika.MASZYNA_GRUPY_3_6_8
T = RodzajSkladnika.SRODEK_TRANSPORTU
B = RodzajSkladnika.BUDYNEK_LUB_BUDOWLA
B3 = RodzajSkladnika.BUDYNEK_TRZYLETNI
B25 = RodzajSkladnika.BUDYNEK_STAWKA_2_5


# Stawka indywidualna, przykłady 001 do 014 kroku N09-3-9: pierwszy raz w ewidencji, używany 6 miesięcy.
@pytest.mark.parametrize(
    ("dane", "najkrotszy", "stawka"),
    [
        (_indywidualna(M, 24, "25000", uzywany=6), Decimal(24), Decimal("0.5")),
        (_indywidualna(M, 25, "24999", uzywany=6), Decimal(24), Decimal("0.48")),
        (_indywidualna(M, 36, "50000", uzywany=6), Decimal(36), Decimal("0.3333333333333333333333333333")),
        (_indywidualna(M, 60, "50001", uzywany=6), Decimal(60), Decimal("0.2")),
        (_indywidualna(M, 36, "49999", uzywany=6), Decimal(36), Decimal("0.3333333333333333333333333333")),
        (_indywidualna(T, 30, "25000", uzywany=6), Decimal(30), Decimal("0.4")),
        (_indywidualna(B, 120, "100000", uzywany=60), Decimal(120), Decimal("0.1")),
        (_indywidualna(B3, 36, "100000", uzywany=60), Decimal(36), Decimal("0.3333333333333333333333333333")),
        (
            _indywidualna(B25, 240, "100000", uzywany=240, oddano=date(2006, 5, 1), wprowadzono=date(2026, 5, 1)),
            Decimal(240),
            Decimal("0.05"),
        ),
        (
            _indywidualna(B25, 120, "100000", uzywany=240, oddano=date(1980, 5, 1), wprowadzono=date(2026, 5, 1)),
            Decimal(120),
            Decimal("0.1"),
        ),
    ],
)
def test_stawka_indywidualna_wartosc(dane: DaneStawkiIndywidualnejCit, najkrotszy: Decimal, stawka: Decimal) -> None:
    o = _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane, ROK_2026)
    assert _wynik(o, "najkrotszy_okres") == najkrotszy
    assert _wynik(o, "stawka") == stawka


# Przykład 008 kroku: ulepszenie równo 20 % wartości 10 000 jest dopuszczone; 015 ma trzy warianty dopuszczone.
@pytest.mark.parametrize(
    "dane",
    [
        _indywidualna(M, 24, "10000", ulepszenie="2000"),
        _indywidualna(M, 24, "10000", uzywany=7, ulepszenie="2001"),
        _indywidualna(B, 120, "10000", uzywany=61),
        _indywidualna(B, 120, "10000", ulepszenie="3000"),
    ],
)
def test_stawka_indywidualna_dopuszczona(dane: DaneStawkiIndywidualnejCit) -> None:
    _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane, ROK_2026)


@pytest.mark.parametrize(
    ("dane", "kod_odmowy"),
    [
        (_indywidualna(M, 24, "25001", uzywany=6), "cit.okres_amortyzacji_za_krotki"),
        (_indywidualna(T, 29, "25000", uzywany=6), "cit.okres_amortyzacji_za_krotki"),
        (_indywidualna(M, 24, "10000", uzywany=5), "cit.stawka_indywidualna_warunki"),
        (_indywidualna(M, 24, "10000", ulepszenie="1999"), "cit.stawka_indywidualna_warunki"),
        (_indywidualna(B, 120, "100000", uzywany=59), "cit.stawka_indywidualna_warunki"),
    ],
)
def test_stawka_indywidualna_odmowa(dane: DaneStawkiIndywidualnejCit, kod_odmowy: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane, ROK_2026)
    assert blad.value.kod == kod_odmowy


def test_stawka_indywidualna_bez_pierwszego_wprowadzenia_odmowa() -> None:
    dane = DaneStawkiIndywidualnejCit(
        rodzaj=M,
        pierwszy_raz_w_ewidencji=False,
        uzywany_miesiecy=6,
        wartosc_poczatkowa=Decimal("25000"),
        wydatki_na_ulepszenie=None,
        wprowadzono=WPROWADZONO_2026,
        oddano_pierwszy_raz=None,
        okres_miesiecy=24,
    )
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_INDYWIDUALNA, dane, ROK_2026)
    assert blad.value.kod == "cit.stawka_indywidualna_warunki"


# Wartości niematerialne i prawne, art. 16m, przykłady 001 do 007 kroku N09-3-9.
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
    o = _liczenie(WYBOR_STAWKA_WNIP, DaneStawkiWnip(rodzaj, okres, umowa), ROK_2026)
    assert _wynik(o, "stawka") == stawka


@pytest.mark.parametrize(
    ("rodzaj", "okres"),
    [
        (RodzajWnip.LICENCJA_I_PRAWA_AUTORSKIE, 23),
        (RodzajWnip.POZOSTALE, 59),
        (RodzajWnip.PRACE_ROZWOJOWE, 11),
    ],
)
def test_stawka_wnip_odmowa(rodzaj: RodzajWnip, okres: int) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_STAWKA_WNIP, DaneStawkiWnip(rodzaj, okres, None), ROK_2026)
    assert blad.value.kod == "cit.okres_amortyzacji_za_krotki"


def _zmiana(
    rodzaj: RodzajZmianyStawki,
    przyczyna: PrzyczynaWspolczynnika,
    od_miesiaca: Okres,
    dzien_zmiany: date = TERMIN_2028,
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
        termin_zeznania=TERMIN_2028,
        dzialalnosc_zwolniona=zwolniona,
    )


_STYCZEN_2027 = Okres.miesiac(2027, 1)
_MAJ_2027 = Okres.miesiac(2027, 5)
_CZERWIEC_2027 = Okres.miesiac(2027, 6)
_KWIECIEN_2027 = Okres.miesiac(2027, 4)
_OKOLICZNOSC_MAJ = date(2027, 5, 10)

# Zmiana stawki, przykłady 001 do 010 kroku N09-3-9: obniżenie od 1.01.2027, środek z poprzedniego roku.
# Dzień zmiany 10.05.2027 w przykładach 006 i 009 nie jest podany w przykładzie; przyjęto dzień przed terminem.
@pytest.mark.parametrize(
    "dane",
    [
        _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _STYCZEN_2027, dzien_zmiany=date(2028, 3, 31)),
        _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _STYCZEN_2027, dzien_zmiany=date(2028, 3, 30)),
        _zmiana(
            RodzajZmianyStawki.PODWYZSZENIE,
            PrzyczynaWspolczynnika.ZLE,
            _CZERWIEC_2027,
            dzien_zmiany=_OKOLICZNOSC_MAJ,
            dzien_okolicznosci=_OKOLICZNOSC_MAJ,
        ),
        _zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.POSTEP, _STYCZEN_2027),
        _zmiana(
            RodzajZmianyStawki.REZYGNACJA,
            PrzyczynaWspolczynnika.ZLE,
            _CZERWIEC_2027,
            dzien_zmiany=_OKOLICZNOSC_MAJ,
            dzien_okolicznosci=_OKOLICZNOSC_MAJ,
        ),
        _zmiana(
            RodzajZmianyStawki.REZYGNACJA,
            PrzyczynaWspolczynnika.POSTEP,
            _KWIECIEN_2027,
            wprowadzono=date(2027, 3, 12),
        ),
    ],
)
def test_zmiana_stawki_dozwolona(dane: DaneZmianyStawki) -> None:
    _liczenie(WYBOR_ZMIANA_STAWKI, dane, ROK_2027)


@pytest.mark.parametrize(
    ("dane", "kod_odmowy"),
    [
        (
            _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _STYCZEN_2027, dzien_zmiany=date(2028, 4, 1)),
            "cit.zmiana_stawki_po_terminie",
        ),
        (
            _zmiana(
                RodzajZmianyStawki.OBNIZENIE,
                PrzyczynaWspolczynnika.BRAK,
                Okres.miesiac(2026, 1),
                dzien_zmiany=date(2027, 3, 31),
                poczatek_roku=date(2026, 1, 1),
                wprowadzono=date(2025, 6, 1),
            ),
            "cit.zmiana_stawki_po_terminie",
        ),
        (_zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _MAJ_2027), "cit.zmiana_stawki_miesiac"),
        (
            _zmiana(
                RodzajZmianyStawki.PODWYZSZENIE,
                PrzyczynaWspolczynnika.ZLE,
                _MAJ_2027,
                dzien_zmiany=_OKOLICZNOSC_MAJ,
                dzien_okolicznosci=_OKOLICZNOSC_MAJ,
            ),
            "cit.zmiana_stawki_miesiac",
        ),
        (
            _zmiana(RodzajZmianyStawki.OBNIZENIE, PrzyczynaWspolczynnika.BRAK, _STYCZEN_2027, zwolniona=True),
            "cit.zmiana_stawki_miesiac",
        ),
        (
            _zmiana(RodzajZmianyStawki.REZYGNACJA, PrzyczynaWspolczynnika.POSTEP, _MAJ_2027),
            "cit.zmiana_stawki_miesiac",
        ),
        (
            _zmiana(
                RodzajZmianyStawki.REZYGNACJA,
                PrzyczynaWspolczynnika.ZLE,
                _MAJ_2027,
                dzien_zmiany=_OKOLICZNOSC_MAJ,
                dzien_okolicznosci=_OKOLICZNOSC_MAJ,
            ),
            "cit.zmiana_stawki_miesiac",
        ),
    ],
)
def test_zmiana_stawki_odmowa(dane: DaneZmianyStawki, kod_odmowy: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(WYBOR_ZMIANA_STAWKI, dane, ROK_2027)
    assert blad.value.kod == kod_odmowy


# Wiersze Wykazu dla symbolu KŚT: symbol 506 ma dwie pozycje, 05 7 i 05 20, a 7412 bierze najdłuższy przedrostek 741.
def test_wiersze_wykazu_wszystkie_trafienia() -> None:
    tabela = wczytaj_przepisy().tabela("cit.wykaz_stawek", ROK_2026)
    kody = {w.kod for w in wiersze_wykazu(tabela, "506")}
    assert kody == {"05_7_506", "05_20_506"}


def test_wiersze_wykazu_najdluzszy_przedrostek() -> None:
    tabela = wczytaj_przepisy().tabela("cit.wykaz_stawek", ROK_2026)
    assert [w.kod for w in wiersze_wykazu(tabela, "7412")] == ["07_20_741"]
    assert wiersze_wykazu(tabela, "9999") == ()
