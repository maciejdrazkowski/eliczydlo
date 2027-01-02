"""Składka zdrowotna pracownika, zleceniobiorcy i osoby powołanej: wiersze przykładów z opisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_zdrowotna import BezObnizenia, DaneSkladkiZdrowotnej, RodzajZaliczki, Zaliczka2021
from eliczydlo.moduly.place.reguly_zdrowotna import WYBOR_SKLADKI_ZDROWOTNEJ
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_PODSTAWA = Podstawa("DU/2004/2135", "art. 83 ust. 2b")
_OD = date(2025, 9, 25)

# Wartości z tabeli kluczy składki zdrowotnej. Stawkę 9 % podaje rdzen.zdrowotna_stawka od 25.09.2025.
_WARTOSCI: dict[str, tuple[str, Jednostka]] = {
    "rdzen.zdrowotna_stawka": ("0.09", Jednostka.ULAMEK),
    "place.pit2021_stawka_i": ("0.17", Jednostka.ULAMEK),
    "place.pit2021_stawka_ii": ("0.32", Jednostka.ULAMEK),
    "place.pit2021_prog": ("85528", Jednostka.ZL),
    "place.pit2021_kwota_zmniejszajaca": ("525.12", Jednostka.ZL),
    "place.miesiace_w_roku": ("12", Jednostka.MIESIACE),
}


class PrzepisySkladkiZdrowotnej:
    """Protokół `Przepisy` tylko dla kluczy składki zdrowotnej. Reguła czyta wyłącznie wartości."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc, jednostka = _WARTOSCI[klucz]
        okno = Okno(_OD, None)
        if not okno.zawiera(dzien):
            raise KeyError(f"{klucz} nie ma wartości na {dzien}")
        return Wartosc(klucz, "Wartość testowa", Decimal(wartosc), jednostka, okno, (_PODSTAWA,))

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez składkę zdrowotną.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez składkę zdrowotną.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez składkę zdrowotną.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez składkę zdrowotną.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez składkę zdrowotną.")


CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisySkladkiZdrowotnej()
DZIEN_WYPLATY = date(2027, 5, 31)


def _etat(
    przychod: str, skladki: str, koszty: str, *, przed: str = "0", pit2: bool = False, potracono: str = "0",
) -> DaneSkladkiZdrowotnej:
    zaliczka = Zaliczka2021(
        RodzajZaliczki.ART_32, Decimal(przychod), Decimal(koszty), Decimal(skladki), Decimal(przed), pit2,
    )
    return DaneSkladkiZdrowotnej(Decimal(przychod), Decimal(skladki), zaliczka, Decimal(potracono))


def _zlecenie(przychod: str, skladki: str, koszty: str) -> DaneSkladkiZdrowotnej:
    zaliczka = Zaliczka2021(
        RodzajZaliczki.ART_41, Decimal(przychod), Decimal(koszty), Decimal(skladki), Decimal(0), False,
    )
    return DaneSkladkiZdrowotnej(Decimal(przychod), Decimal(skladki), zaliczka, Decimal(0))


def _bez_obnizenia(
    przychod: str, skladki: str, rodzaj: BezObnizenia, *, potracono: str = "0",
) -> DaneSkladkiZdrowotnej:
    return DaneSkladkiZdrowotnej(Decimal(przychod), Decimal(skladki), rodzaj, Decimal(potracono))


def _policz(dane: DaneSkladkiZdrowotnej, dzien: date = DZIEN_WYPLATY) -> Obliczenie:
    return policz(WYBOR_SKLADKI_ZDROWOTNEJ, dane, cechy=CECHY, na_dzien=dzien, przepisy=PRZEPISY)


@pytest.mark.parametrize(
    ("dane", "dzien", "oczekiwane"),
    [
        pytest.param(
            _etat("6000", "822.60", "250", przed="20000", pit2=True), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "5177.40", "skladka_zdrowotna": "465.97", "zaliczka_2021": "793.83"},
            id="wiersz-01-etat-z-pit2",
        ),
        pytest.param(
            _etat("500", "68.55", "250", pit2=True), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "431.45", "skladka_zdrowotna": "0.00", "zaliczka_2021": "0.00"},
            id="wiersz-02-etat-z-pit2-zaliczka-ponizej-zera",
        ),
        pytest.param(
            _etat("500", "68.55", "250"), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "431.45", "skladka_zdrowotna": "30.77", "zaliczka_2021": "30.77"},
            id="wiersz-03-etat-bez-pit2",
        ),
        pytest.param(
            _bez_obnizenia("100.49", "0", BezObnizenia.UMOWA_MIEDZYNARODOWA), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "9.04"},
            id="wiersz-04-umowa-miedzynarodowa-w-dol",
        ),
        pytest.param(
            _bez_obnizenia("100.50", "0", BezObnizenia.UMOWA_MIEDZYNARODOWA), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "9.05"},
            id="wiersz-05-umowa-miedzynarodowa-w-gore",
        ),
        pytest.param(
            _etat("5250", "0", "250", przed="80527"), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "5250.00", "zaliczka_2021": "850.00", "skladka_zdrowotna": "472.50"},
            id="wiersz-06-etat-prog-przed-80527",
        ),
        pytest.param(
            _etat("5250", "0", "250", przed="80528"), DZIEN_WYPLATY,
            {"zaliczka_2021": "850.00", "skladka_zdrowotna": "472.50"},
            id="wiersz-07-etat-prog-rowny-80528",
        ),
        pytest.param(
            _etat("5250", "0", "250", przed="80529"), DZIEN_WYPLATY,
            {"zaliczka_2021": "850.15", "skladka_zdrowotna": "472.50"},
            id="wiersz-08-etat-prog-przed-80529",
        ),
        pytest.param(
            _etat("5250", "0", "250", przed="85527", pit2=True), DZIEN_WYPLATY,
            {"zaliczka_2021": "1556.09", "skladka_zdrowotna": "472.50"},
            id="wiersz-09-etat-prog-85527-z-pit2",
        ),
        pytest.param(
            _etat("5250", "0", "250", przed="85528", pit2=True), DZIEN_WYPLATY,
            {"zaliczka_2021": "1600.00", "skladka_zdrowotna": "472.50"},
            id="wiersz-10-etat-prog-rowny-85528-z-pit2",
        ),
        pytest.param(
            _zlecenie("1000", "112.60", "177.48"), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "887.40", "zaliczka_2021": "120.70", "skladka_zdrowotna": "79.87"},
            id="wiersz-11-zlecenie-zaliczka-710",
        ),
        pytest.param(
            _zlecenie("1000", "112.60", "443.70"), DZIEN_WYPLATY,
            {"zaliczka_2021": "75.48", "skladka_zdrowotna": "75.48"},
            id="wiersz-12-zlecenie-zaliczka-444",
        ),
        pytest.param(
            _bez_obnizenia("3000", "0", BezObnizenia.POWOLANIE), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "3000.00", "skladka_zdrowotna": "270.00"},
            id="wiersz-13-powolanie-bez-obnizenia",
        ),
        pytest.param(
            _bez_obnizenia("200", "0", BezObnizenia.RYCZALT), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "18.00"},
            id="wiersz-14-ryczalt-bez-obnizenia",
        ),
        pytest.param(
            _bez_obnizenia("1000", "137.10", BezObnizenia.WNIOSEK_ART_32_UST_6), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "862.90", "skladka_zdrowotna": "77.66"},
            id="wiersz-15-wniosek-art-32-ust-6",
        ),
        pytest.param(
            _bez_obnizenia("1000", "0", BezObnizenia.INNE_ZWOLNIENIE), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "0.00"},
            id="wiersz-16-inne-zwolnienie-zero",
        ),
        pytest.param(
            _etat("5000", "685.50", "250", pit2=True), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "4314.50", "zaliczka_2021": "647.29", "skladka_zdrowotna": "388.31"},
            id="wiersz-17-mlody-zaliczka-bez-zwolnienia",
        ),
        pytest.param(
            _etat("6000", "822.60", "250", przed="20000", pit2=True, potracono="200.00"), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "465.97", "zdrowotna_do_potracenia": "265.97"},
            id="wiersz-18-potracono-wczesniej-200",
        ),
        pytest.param(
            _etat("500", "68.55", "250", potracono="40.00"), DZIEN_WYPLATY,
            {"skladka_zdrowotna": "30.77", "zdrowotna_do_potracenia": "-9.23"},
            id="wiersz-19-potracono-wiecej-niz-skladka",
        ),
        pytest.param(
            _bez_obnizenia("3000", "0", BezObnizenia.POWOLANIE), date(2025, 9, 30),
            {"skladka_zdrowotna": "270.00"},
            id="wiersz-22-najstarszy-okres-30-09-2025",
        ),
        pytest.param(
            _bez_obnizenia("300", "0", BezObnizenia.POWOLANIE), DZIEN_WYPLATY,
            {"podstawa_zdrowotna": "300.00", "skladka_zdrowotna": "27.00"},
            id="wiersz-23-powolanie-300",
        ),
    ],
)
def test_przyklad_skladki_zdrowotnej(dane: DaneSkladkiZdrowotnej, dzien: date, oczekiwane: dict[str, str]) -> None:
    ob = _policz(dane, dzien)
    for klucz, wartosc in oczekiwane.items():
        assert ob.kwota(klucz).wartosc == Decimal(wartosc), klucz


def test_wiersz_20_skladki_wieksze_od_przychodu() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(_zlecenie("100", "100.01", "0"))
    assert blad.value.kod == "place.skladki_wieksze_od_przychodu"
    assert blad.value.pole == "skladki_ubezpieczonego"


def test_wiersz_21_kwota_ujemna() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(_bez_obnizenia("-1", "0", BezObnizenia.INNE_ZWOLNIENIE))
    assert blad.value.kod == "place.kwota_zdrowotnej_ujemna"
    assert blad.value.pole == "przychod"


def test_wiersz_24_powolanie_ze_skladkami() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(_bez_obnizenia("300", "10", BezObnizenia.POWOLANIE))
    assert blad.value.kod == "place.powolanie_ze_skladkami"
    assert blad.value.pole == "skladki_ubezpieczonego"


def test_wiersz_25_dzien_przed_obowiazkiem() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(_bez_obnizenia("3000", "0", BezObnizenia.POWOLANIE), date(2025, 8, 31))
    assert blad.value.kod == "przepisy.brak_reguly"
