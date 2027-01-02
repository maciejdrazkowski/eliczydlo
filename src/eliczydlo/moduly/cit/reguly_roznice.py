"""Reguły różnic podatkowych CIT: sumy różnic okresu, koszt niepodatkowy z kategorii i różnica amortyzacji."""

from __future__ import annotations

from collections.abc import Mapping
from typing import assert_never

from eliczydlo.moduly.cit.dane_roznice import (
    DaneKategorii,
    DaneRoznicOkresu,
    DaneRoznicyAmortyzacji,
    KategoriaNkup,
    RodzajRoznicy,
    ZrodloPrzychodow,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_7_2,
    CIT_7_3,
    CIT_15_6,
    CIT_16_1,
    CIT_16_1_14,
    CIT_16_1_15,
    CIT_16_1_18,
    CIT_16_1_28,
    CIT_16_1_46,
    CIT_16_1_54,
    CIT_16_1_57,
    CIT_16_1_57A,
    CIT_16_1_57AA,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "cit.wyjatek_nie_dotyczy",
    "cit.wyjatek_za_duzy",
    "cit.nkup_liczone_samo",
)

# Wyjątek ustawa przewiduje tylko dla darowizn i dla VAT, pozostałe kategorie mają koszt w całości.
_KATEGORIE_Z_WYJATKIEM = frozenset({KategoriaNkup.DAROWIZNA, KategoriaNkup.VAT})


def przepisy_kategorii(kategoria: KategoriaNkup) -> tuple[Podstawa, ...]:
    """Przepisy kosztu niepodatkowego z kategorii. Pusta krotka to kategoria liczona na swoim ekranie."""
    match kategoria:
        case KategoriaNkup.REPREZENTACJA:
            return (CIT_16_1_28,)
        case KategoriaNkup.DAROWIZNA:
            return (CIT_16_1_14,)
        case KategoriaNkup.PODATEK_DOCHODOWY:
            return (CIT_16_1_15,)
        case KategoriaNkup.GRZYWNA:
            return (CIT_16_1_18,)
        case KategoriaNkup.OPLATA_SANKCYJNA:
            return (CIT_16_1_54,)
        case KategoriaNkup.VAT:
            return (CIT_16_1_46,)
        case KategoriaNkup.INNA:
            return (CIT_16_1,)
        case KategoriaNkup.WYNAGRODZENIA_I_SKLADKI:
            return (CIT_16_1_57, CIT_16_1_57A, CIT_16_1_57AA)
        case (
            KategoriaNkup.SAMOCHOD_ODPIS
            | KategoriaNkup.SAMOCHOD_UBEZPIECZENIE
            | KategoriaNkup.SAMOCHOD_OPLATY
            | KategoriaNkup.SAMOCHOD_UZYWANIE
            | KategoriaNkup.ODSETKI_NIEZAPLACONE
            | KategoriaNkup.KAPITAL_WLASNY
            | KategoriaNkup.DLUG_NA_NABYCIE_SPOLKI
            | KategoriaNkup.DLUG_NA_KAPITAL
            | KategoriaNkup.ODPIS_NALEZNOSCI
            | KategoriaNkup.ODPIS_SFINANSOWANY
            | KategoriaNkup.PLATNOSC_BEZ_RACHUNKU
            | KategoriaNkup.ROZNICA_KURSOWA
            | KategoriaNkup.AMORTYZACJA
        ):
            return ()
        case _:
            assert_never(kategoria)


def _suma(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    grupy: Mapping[tuple[RodzajRoznicy, ZrodloPrzychodow], list[Kwota]],
    rodzaj: RodzajRoznicy,
    zrodlo: ZrodloPrzychodow,
) -> Kwota:
    return r.suma(klucz, nazwa, *grupy.get((rodzaj, zrodlo), ()))


def roznice_okresu(r: Rachunek, d: DaneRoznicOkresu) -> Obliczenie:
    """Cztery wyniki ze znakiem: przychody minus przychody niepodatkowe, koszty spoza ksiąg minus koszty niepodatkowe."""
    grupy: dict[tuple[RodzajRoznicy, ZrodloPrzychodow], list[Kwota]] = {}
    for n, pozycja in enumerate(d.pozycje):
        kwota = r.dana(f"pozycja.{n}", "Pozycja różnicy z okresu", pozycja.kwota, Jednostka.ZL)
        grupy.setdefault((pozycja.rodzaj, pozycja.zrodlo), []).append(kwota)

    inne = ZrodloPrzychodow.INNE
    kapitalowe = ZrodloPrzychodow.KAPITALOWE
    przychody_inne = r.roznica(
        "przychody_inne",
        "Różnice w przychodach z innych źródeł",
        _suma(r, "przychody_podatkowe_inne", "Przychody spoza ksiąg, inne źródła", grupy,
              RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG, inne),
        _suma(r, "przychody_niepodatkowe_inne", "Przychody niepodatkowe, inne źródła", grupy,
              RodzajRoznicy.PRZYCHOD_NIEPODATKOWY, inne),
        przepisy=(CIT_7_2,),
    )
    przychody_kapitalowe = r.roznica(
        "przychody_kapitalowe",
        "Różnice w przychodach z zysków kapitałowych",
        _suma(r, "przychody_podatkowe_kapitalowe", "Przychody spoza ksiąg, zyski kapitałowe", grupy,
              RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG, kapitalowe),
        _suma(r, "przychody_niepodatkowe_kapitalowe", "Przychody niepodatkowe, zyski kapitałowe", grupy,
              RodzajRoznicy.PRZYCHOD_NIEPODATKOWY, kapitalowe),
        przepisy=(CIT_7_3,),
    )
    koszty_inne = r.roznica(
        "koszty_inne",
        "Różnice w kosztach innych źródeł",
        _suma(r, "koszty_spoza_inne", "Koszty spoza ksiąg, inne źródła", grupy,
              RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG, inne),
        _suma(r, "nkup_inne", "Koszty niepodatkowe, inne źródła", grupy, RodzajRoznicy.NKUP, inne),
        przepisy=(CIT_7_2,),
    )
    koszty_kapitalowe = r.roznica(
        "koszty_kapitalowe",
        "Różnice w kosztach zysków kapitałowych",
        _suma(r, "koszty_spoza_kapitalowe", "Koszty spoza ksiąg, zyski kapitałowe", grupy,
              RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG, kapitalowe),
        _suma(r, "nkup_kapitalowe", "Koszty niepodatkowe, zyski kapitałowe", grupy, RodzajRoznicy.NKUP, kapitalowe),
        przepisy=(CIT_7_3,),
    )
    return r.wynik(przychody_inne, przychody_kapitalowe, koszty_inne, koszty_kapitalowe)


def kategoria_nkup(r: Rachunek, d: DaneKategorii) -> Obliczenie:
    """Koszt niepodatkowy: wydatek minus wyjątek, gdy ustawa go przewiduje dla tej kategorii."""
    przepisy = przepisy_kategorii(d.kategoria)
    if not przepisy:
        raise Odmowa(
            kod="cit.nkup_liczone_samo",
            komunikat="Tę kategorię program liczy sam.",
            co_dalej="Dodaj koszt samochodu, odpis albo odsetki na ich ekranie.",
            pole="kategoria",
        )
    wydatek = r.dana("wydatek", "Wydatek", d.kwota, Jednostka.ZL)
    if d.kwota_wyjatku is None:
        return r.wynik(r.roznica("nkup", "Koszt niepodatkowy", wydatek, przepisy=przepisy))
    if d.kategoria not in _KATEGORIE_Z_WYJATKIEM:
        raise Odmowa(
            kod="cit.wyjatek_nie_dotyczy",
            komunikat="Dla tej kategorii ustawa nie przewiduje wyjątku.",
            co_dalej="Zostaw to pole puste.",
            pole="kwota_wyjatku",
            przepisy=przepisy,
        )
    wyjatek = r.dana("wyjatek", "Wyjątek", d.kwota_wyjatku, Jednostka.ZL)
    if not r.porownaj(
        "wyjatek_miesci_sie",
        "Wyjątek nie większy niż wydatek",
        wyjatek,
        Relacja.NIE_WIEKSZE,
        wydatek,
        przepisy,
    ):
        raise Odmowa(
            kod="cit.wyjatek_za_duzy",
            komunikat="Kwota wyjątku jest większa niż wydatek.",
            co_dalej="Popraw jedną z kwot.",
            pole="kwota_wyjatku",
            przepisy=przepisy,
        )
    return r.wynik(r.roznica("nkup", "Koszt niepodatkowy", wydatek, wyjatek, przepisy=przepisy))


def roznica_amortyzacji(r: Rachunek, d: DaneRoznicyAmortyzacji) -> Obliczenie:
    """Kosztem są odpisy z art. 16a do 16m, nie odpis bilansowy. Nieużyta gałąź daje zero pod tym samym kluczem."""
    bilansowy = r.dana("odpis_bilansowy", "Odpis bilansowy", d.odpis_bilansowy, Jednostka.ZL)
    podatkowy = r.dana("odpis_podatkowy", "Odpis podatkowy z art. 16a do 16m", d.odpis_podatkowy, Jednostka.ZL)
    if r.porownaj(
        "bilansowy_wiekszy",
        "Odpis bilansowy większy od podatkowego",
        bilansowy,
        Relacja.WIEKSZE,
        podatkowy,
        (CIT_15_6,),
    ):
        nkup = r.roznica("nkup", "Koszt niepodatkowy", bilansowy, podatkowy, przepisy=(CIT_15_6,))
        koszt = r.zero(
            "koszt_spoza_ksiag",
            "Koszt podatkowy spoza ksiąg",
            "Odpis bilansowy jest większy, więc koszt spoza ksiąg nie powstaje.",
            (CIT_15_6,),
        )
    else:
        nkup = r.zero(
            "nkup",
            "Koszt niepodatkowy",
            "Odpis podatkowy jest większy albo równy bilansowemu, więc koszt niepodatkowy nie powstaje.",
            (CIT_15_6,),
        )
        koszt = r.roznica("koszt_spoza_ksiag", "Koszt podatkowy spoza ksiąg", podatkowy, bilansowy, przepisy=(CIT_15_6,))
    return r.wynik(nkup, koszt)


_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)

WYBOR_ROZNIC_OKRESU: Wybor[DaneRoznicOkresu] = Wybor(
    klucz="cit.roznice_okresu",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=roznice_okresu, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_KATEGORII_NKUP: Wybor[DaneKategorii] = Wybor(
    klucz="cit.kategoria_nkup",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=kategoria_nkup, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_ROZNICY_AMORTYZACJI: Wybor[DaneRoznicyAmortyzacji] = Wybor(
    klucz="cit.roznica_amortyzacji",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=roznica_amortyzacji, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneRoznicOkresu] | Wybor[DaneKategorii] | Wybor[DaneRoznicyAmortyzacji], ...] = (
    WYBOR_ROZNIC_OKRESU,
    WYBOR_KATEGORII_NKUP,
    WYBOR_ROZNICY_AMORTYZACJI,
)
