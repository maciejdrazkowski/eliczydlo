"""Reguły małego podatnika i metody kasowej VAT (art. 2 pkt 25 i art. 21 ustawy o VAT).

Każda reguła liczy czynność na dzień `r.dzien`. Firma zwolniona z VAT dostaje odmowę `vat.tylko_czynny` z tabeli wyboru.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane import (
    DaneKasowe,
    DaneMalego,
    DaneRezygnacji,
    DaneUtraty,
    DaneWyboruKasowej,
    RodzajMalego,
    Wplata,
)
from eliczydlo.moduly.vat.podstawy import (
    OD,
    VAT_2_25_A,
    VAT_2_25_B,
    VAT_21_1,
    VAT_21_1_PKT_1,
    VAT_21_1_PKT_2,
    VAT_21_3,
    VAT_21_4,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_kursu_malego_podatnika",
    "vat.kasowa_nie_maly",
    "vat.brak_statusu_nabywcy",
    "vat.kasowa_poczatek_okresu",
)

# Limit w euro zależy od rodzaju przychodu: sprzedaż (art. 2 pkt 25 lit. a) albo prowizje pośrednika (lit. b).
_LIMIT_EUR: dict[RodzajMalego, str] = {
    RodzajMalego.SPRZEDAZ: "vat.maly_podatnik_euro",
    RodzajMalego.PROWIZJE: "vat.maly_podatnik_posrednik_euro",
}


def _wplaty_do(wplaty: tuple[Wplata, ...], dzien: date) -> Decimal:
    # Wpłata z dnia wcześniejszego albo tego samego dnia wlicza się do obowiązku, późniejsza nie.
    return sum((wplata.kwota for wplata in wplaty if wplata.dzien <= dzien), Decimal(0))


def _poczatek_okresu(dzien: date, kwartalnie: bool) -> date:
    # Okres rozliczeniowy zaczyna się pierwszego dnia kwartału albo miesiąca.
    miesiac = (dzien.month - 1) // 3 * 3 + 1 if kwartalnie else dzien.month
    return date(dzien.year, miesiac, 1)


def _sprawdz_poczatek(r: Rachunek, kwartalnie: bool, przepisy: tuple[Podstawa, ...]) -> None:
    # Zmiana metody i rezygnacja działają tylko od początku okresu, bo rozliczenie jest za cały okres.
    poczatek = _poczatek_okresu(r.dzien, kwartalnie)
    if not r.porownaj_dni(
        "poczatek_okresu", "Dzień jest początkiem okresu rozliczeniowego", r.dzien, Relacja.ROWNE, poczatek, przepisy
    ):
        raise Odmowa(
            kod="vat.kasowa_poczatek_okresu",
            komunikat="Metoda kasowa zaczyna się i kończy z początkiem okresu rozliczeniowego.",
            co_dalej="Wybierz pierwszy dzień kwartału, a przy rozliczeniu miesięcznym pierwszy dzień miesiąca.",
            pole="od",
            przepisy=przepisy,
        )


def _poczatek_po_kwartale(dzien: date) -> date:
    # Utrata działa od rozliczenia za miesiąc po kwartale, w którym przekroczono limit (art. 21 ust. 4).
    koniec_kwartalu = (dzien.month - 1) // 3 * 3 + 3
    if koniec_kwartalu == 12:
        return date(dzien.year + 1, 1, 1)
    return date(dzien.year, koniec_kwartalu + 1, 1)


def maly_podatnik(r: Rachunek, d: DaneMalego) -> Obliczenie:
    przepisy = (VAT_2_25_A,) if d.rodzaj is RodzajMalego.SPRZEDAZ else (VAT_2_25_B,)
    r.termin("vat.maly_podatnik_dzien_kursu", date(r.dzien.year, 1, 1), wersja_na=r.dzien)
    if d.kurs is None:
        raise Odmowa(
            kod="vat.brak_kursu_malego_podatnika",
            komunikat="Brakuje kursu euro do limitu małego podatnika.",
            co_dalej="Pobierz albo wpisz średni kurs NBP z pierwszego dnia roboczego października poprzedniego roku.",
            pole="kurs",
            przepisy=przepisy,
        )
    limit_eur = r.przepis(_LIMIT_EUR[d.rodzaj], date(r.dzien.year, 1, 1))
    kurs = r.dana("kurs_euro", "Średni kurs euro NBP z dnia kursu", d.kurs, Jednostka.ZL_ZA_EUR)
    limit_przed = r.przelicz("limit_przed_zaokragleniem", "Limit w złotych przed zaokrągleniem", limit_eur, kurs, przepisy)
    limit_zl = r.zaokraglij(
        "limit_zl", "Limit małego podatnika w złotych", limit_przed, Zaokraglenie.TYSIAC_ZL_OD_POLOWY, przepisy
    )
    sprzedaz = r.dana("wartosc_z_podatkiem", "Sprzedaż z VAT w poprzednim roku", d.wartosc_z_podatkiem, Jednostka.ZL)
    r.porownaj("maly_podatnik", "Firma jest małym podatnikiem", sprzedaz, Relacja.NIE_WIEKSZE, limit_zl, przepisy)
    return r.wynik(limit_zl)


def kasowa_wybor(r: Rachunek, d: DaneWyboruKasowej) -> Obliczenie:
    if not d.maly_podatnik:
        raise Odmowa(
            kod="vat.kasowa_nie_maly",
            komunikat="Metodę kasową może wybrać tylko mały podatnik.",
            co_dalej="Sprawdź sprzedaż z VAT za poprzedni rok.",
            pole="maly_podatnik",
            przepisy=(VAT_21_1,),
        )
    _sprawdz_poczatek(r, d.rozliczenie_kwartalne, (VAT_21_1,))
    r.termin("vat.kasowa_zawiadomienie", r.dzien)
    r.ustal(
        "mozna",
        "Zmiana jest możliwa",
        True,
        "Zawiadomienie składa się do końca miesiąca przed okresem, od którego działa metoda.",
        (VAT_21_1,),
    )
    return r.wynik()


def kasowa_obowiazek(r: Rachunek, d: DaneKasowe) -> Obliczenie:
    if d.nabywca_czynny is None:
        raise Odmowa(
            kod="vat.brak_statusu_nabywcy",
            komunikat="Nie wiadomo, czy nabywca był czynnym podatnikiem VAT w dniu sprzedaży.",
            co_dalej="Sprawdź nabywcę w wykazie podatników na ten dzień.",
            pole="nabywca_czynny",
            przepisy=(VAT_21_1_PKT_1, VAT_21_1_PKT_2),
        )
    brutto = r.dana("brutto", "Należność brutto", d.brutto, Jednostka.ZL)
    if d.nabywca_czynny:
        # Nabywca czynny płaci od wpłat, a obowiązek nie powstaje po 180 dniach (art. 21 ust. 1 pkt 1).
        zaplacono = r.dana(
            "wplaty_do_dnia", "Wpłaty do dnia obowiązku", _wplaty_do(d.wplaty, r.dzien), Jednostka.ZL
        )
        z_wplat = r.mniejsza("z_wplat", "Obowiązek z wpłat, nie więcej niż brutto", zaplacono, brutto,
                             przepisy=(VAT_21_1_PKT_1,))
        po_180 = r.zero(
            "po_180_dniach",
            "Obowiązek po 180 dniach",
            "Nabywca czynny nie wywołuje obowiązku po 180 dniach.",
            (VAT_21_1_PKT_1,),
        )
        razem = r.suma("razem", "Obowiązek razem", z_wplat, po_180, przepisy=(VAT_21_1_PKT_1,))
        return r.wynik(z_wplat, po_180, razem)
    # Inny nabywca: obowiązek powstaje niepóźniej niż 180. dnia od wydania (art. 21 ust. 1 pkt 2).
    dzien_graniczny = r.termin("vat.kasowa_nabywca_nieczynny_dni", d.wydanie, wersja_na=r.dzien).dzien
    zaplacono = r.dana(
        "wplaty_do_dnia",
        "Wpłaty do wcześniejszego z dni: obowiązku albo granicznego",
        _wplaty_do(d.wplaty, min(r.dzien, dzien_graniczny)),
        Jednostka.ZL,
    )
    z_wplat = r.mniejsza(
        "z_wplat", "Obowiązek z wpłat, nie więcej niż brutto", zaplacono, brutto, przepisy=(VAT_21_1_PKT_2,)
    )
    minal = r.porownaj_dni(
        "minal_dzien_graniczny",
        "Dzień graniczny minął",
        r.dzien,
        Relacja.NIE_MNIEJSZE,
        dzien_graniczny,
        (VAT_21_1_PKT_2,),
    )
    if minal:
        po_180 = r.roznica("po_180_dniach", "Reszta ceny po 180 dniach", brutto, z_wplat, przepisy=(VAT_21_1_PKT_2,))
        r.ustal(
            "dzien_obowiazku_reszty",
            "Dzień obowiązku od niezapłaconej reszty",
            dzien_graniczny,
            "Niezapłacona reszta powstaje niepóźniej niż 180. dnia.",
            (VAT_21_1_PKT_2,),
        )
    else:
        po_180 = r.zero(
            "po_180_dniach",
            "Reszta ceny po 180 dniach",
            "Dzień graniczny jeszcze nie minął.",
            (VAT_21_1_PKT_2,),
        )
    razem = r.suma("razem", "Obowiązek razem", z_wplat, po_180, przepisy=(VAT_21_1_PKT_2,))
    return r.wynik(z_wplat, po_180, razem)


def kasowa_rezygnacja(r: Rachunek, d: DaneRezygnacji) -> Obliczenie:
    _sprawdz_poczatek(r, True, (VAT_21_3,))
    najkrocej = r.przepis("vat.kasowa_minimalny_okres")
    najwczesniej = r.przesun("najwczesniej", "Najwcześniejsza rezygnacja", d.stosowana_od, najkrocej, (VAT_21_3,))
    mozna = r.porownaj_dni(
        "mozna", "Rezygnacja jest możliwa", r.dzien, Relacja.NIE_MNIEJSZE, najwczesniej, (VAT_21_3,)
    )
    if mozna:
        r.termin("vat.kasowa_rezygnacja", r.dzien)
    return r.wynik()


def kasowa_utrata(r: Rachunek, d: DaneUtraty) -> Obliczenie:
    limit = r.dana("limit", "Limit sprzedaży dla metody kasowej", d.limit, Jednostka.ZL)
    suma = Decimal(0)
    dzien_przekroczenia: date | None = None
    for sprzedaz in sorted(d.sprzedaz, key=lambda s: (s.dzien, s.id)):
        suma += sprzedaz.brutto
        narastajaco = r.dana(
            f"suma.{sprzedaz.id}", f"Sprzedaż narastająco do {sprzedaz.dzien:%d.%m.%Y}", suma, Jednostka.ZL
        )
        przekracza = r.porownaj(
            f"przekracza.{sprzedaz.id}",
            "Sprzedaż narastająco przekracza limit",
            narastajaco,
            Relacja.WIEKSZE,
            limit,
            (VAT_21_4,),
        )
        if przekracza and dzien_przekroczenia is None:
            dzien_przekroczenia = sprzedaz.dzien
    if dzien_przekroczenia is None:
        r.ustal("utrata", "Firma traci metodę kasową", False, "Sprzedaż nie przekroczyła limitu.", (VAT_21_4,))
        return r.wynik()
    r.ustal("utrata", "Firma traci metodę kasową", True, "Sprzedaż przekroczyła limit.", (VAT_21_4,))
    r.ustal(
        "dzien_przekroczenia",
        "Dzień przekroczenia limitu",
        dzien_przekroczenia,
        "Pierwsza sprzedaż, po której suma narastająco przekracza limit.",
        (VAT_21_4,),
    )
    r.ustal(
        "utrata_od",
        "Pierwszy dzień bez metody kasowej",
        _poczatek_po_kwartale(dzien_przekroczenia),
        "Utrata działa od miesiąca po kwartale przekroczenia.",
        (VAT_21_4,),
    )
    return r.wynik()


def _brak_tylko_czynny(przepisy: tuple[Podstawa, ...]) -> Brak:
    # Firma zwolniona nie rozlicza VAT, więc metoda kasowa i jej limit jej nie dotyczą.
    return Brak(
        gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="vat.tylko_czynny",
        komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
        co_dalej="Sprawdź status VAT firmy na ten dzień.",
        okno=Okno(OD, None),
        przepisy=przepisy,
    )


WYBOR_MALY_PODATNIK = Wybor(
    klucz="vat.maly_podatnik",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=maly_podatnik, okno=Okno(OD, None)),
        _brak_tylko_czynny((VAT_2_25_A,)),
    ),
)

WYBOR_KASOWA_WYBOR = Wybor(
    klucz="vat.kasowa_wybor",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=kasowa_wybor, okno=Okno(OD, None)),
        _brak_tylko_czynny((VAT_21_1,)),
    ),
)

WYBOR_KASOWA_OBOWIAZEK = Wybor(
    klucz="vat.kasowa_obowiazek",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=kasowa_obowiazek, okno=Okno(OD, None)),
        _brak_tylko_czynny((VAT_21_1,)),
    ),
)

WYBOR_KASOWA_REZYGNACJA = Wybor(
    klucz="vat.kasowa_rezygnacja",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=kasowa_rezygnacja, okno=Okno(OD, None)),
        _brak_tylko_czynny((VAT_21_3,)),
    ),
)

WYBOR_KASOWA_UTRATA = Wybor(
    klucz="vat.kasowa_utrata",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=kasowa_utrata, okno=Okno(OD, None)),
        _brak_tylko_czynny((VAT_21_4,)),
    ),
)

WYBORY: tuple[
    Wybor[DaneMalego] | Wybor[DaneWyboruKasowej] | Wybor[DaneKasowe] | Wybor[DaneRezygnacji] | Wybor[DaneUtraty],
    ...,
] = (WYBOR_MALY_PODATNIK, WYBOR_KASOWA_WYBOR, WYBOR_KASOWA_OBOWIAZEK, WYBOR_KASOWA_REZYGNACJA, WYBOR_KASOWA_UTRATA)
