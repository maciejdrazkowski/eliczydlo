"""Reguły obowiązku prowadzenia ksiąg: spółka kapitałowa zawsze, osoby fizyczne i spółka cywilna według progu w euro."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi.dane_obowiazek import DaneObowiazku
from eliczydlo.moduly.ksiegi.podstawy import PIT_24A_4, PIT_24A_5, PIT_24A_6, UOR_2_1_1, UOR_2_1_2, UOR_2_2, UOR_3_3
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Próg działa od 1 stycznia 2025. Wcześniejszy dzień to odmowa braku reguły, a nie wynik „nie obowiązuje”.
OD = date(2025, 1, 1)

KLUCZ_DNIA_KURSU = "ksiegi.dzien_kursu_progu"
KLUCZ_ZAWIADOMIENIA = "ksiegi.zawiadomienie_o_ksiegach"

KODY_ODMOW: tuple[str, ...] = ("ksiegi.brak_przychodow", "ksiegi.zly_dzien_kursu", "ksiegi.pola_spolki")


def _brak(pole: str) -> Odmowa:
    # Bez przychodu albo kursu nie wolno przyjąć zera: wynik „nie” byłby zgadywaniem.
    return Odmowa(
        "ksiegi.brak_przychodow",
        "Brakuje przychodów za poprzedni rok albo kursu euro.",
        "Podaj obie kwoty przychodów i pobierz kurs.",
        pole=pole,
        przepisy=(UOR_2_1_2, PIT_24A_4),
    )


def spolka_kapitalowa(r: Rachunek, d: DaneObowiazku) -> Obliczenie:
    # Spółka z o.o. prowadzi księgi bez progu, więc podane przychody tylko wprowadzałyby w błąd.
    for pole, wartosc in (
        ("przychody_ze_sprzedazy", d.przychody_ze_sprzedazy),
        ("przychody_podatkowe", d.przychody_podatkowe),
    ):
        if wartosc is not None:
            raise Odmowa(
                "ksiegi.pola_spolki",
                "Spółka z o.o. prowadzi księgi bez względu na przychody.",
                "Usuń przychody.",
                pole=pole,
                przepisy=(UOR_2_1_1,),
            )
    r.ustal(
        "ksiegi_obowiazkowe", "Księgi obowiązkowe", True,
        "Spółka kapitałowa prowadzi księgi rachunkowe bez względu na wielkość przychodów.", (UOR_2_1_1,),
    )
    return r.wynik()


def osoby_fizyczne(r: Rachunek, d: DaneObowiazku) -> Obliczenie:
    sprzedaz = d.przychody_ze_sprzedazy
    podatkowe = d.przychody_podatkowe
    kurs_eur = d.kurs_euro
    kurs_dzien = d.kurs_dzien
    if sprzedaz is None:
        raise _brak("przychody_ze_sprzedazy")
    if podatkowe is None:
        raise _brak("przychody_podatkowe")
    if kurs_eur is None:
        raise _brak("kurs_euro")
    if kurs_dzien is None:
        raise _brak("kurs_dzien")

    # Dzień kursu bierze się z terminu, nie z formularza, więc zły dzień to błąd wejścia.
    dzien_kursu = r.termin(KLUCZ_DNIA_KURSU, r.dzien)
    if kurs_dzien != dzien_kursu.dzien:
        raise Odmowa(
            "ksiegi.zly_dzien_kursu",
            f"Próg przelicza się kursem z {dzien_kursu.dzien:%d.%m.%Y}.",
            "Pobierz średni kurs euro NBP z tego dnia.",
            pole="kurs_dzien",
            przepisy=(UOR_3_3, PIT_24A_6),
        )

    kurs = r.dana("ksiegi.kurs_euro", "Kurs euro NBP", kurs_eur, Jednostka.ZL_ZA_EUR)
    prog = r.przelicz(
        "ksiegi.prog", "Próg przychodów w złotych",
        r.przepis("ksiegi.prog_przychodow_euro"), kurs, (UOR_2_1_2,),
    )
    sprzedaz_kwota = r.dana(
        "ksiegi.przychody_sprzedazy", "Przychody netto ze sprzedaży za poprzedni rok", sprzedaz, Jednostka.ZL,
    )
    podatkowe_kwota = r.dana(
        "ksiegi.przychody_podatkowe", "Przychody z art. 14 PIT za poprzedni rok", podatkowe, Jednostka.ZL,
    )
    prog_uor = r.porownaj(
        "prog_ustawa_o_rachunkowosci", "Przychody sprzedaży co najmniej próg z ustawy o rachunkowości",
        sprzedaz_kwota, Relacja.NIE_MNIEJSZE, prog, (UOR_2_1_2,),
    )
    prog_pit = r.porownaj(
        "prog_pit", "Przychody z art. 14 co najmniej próg z ustawy o rachunkowości",
        podatkowe_kwota, Relacja.NIE_MNIEJSZE, prog, (PIT_24A_4,),
    )

    obowiazkowe = prog_uor or prog_pit
    r.ustal(
        "ksiegi_obowiazkowe", "Księgi obowiązkowe", obowiazkowe,
        "Księgi są obowiązkowe, gdy którykolwiek przychód co najmniej równa się progowi.", (UOR_2_1_2, PIT_24A_4),
    )

    # Dobrowolne księgi wymagają zawiadomienia przed rokiem i informacji w zeznaniu za rok, w którym je prowadzono.
    dobrowolne = not obowiazkowe and d.chce_dobrowolnie
    r.ustal(
        "ksiegi_dobrowolne", "Księgi dobrowolne", dobrowolne,
        "Firma poniżej progu prowadzi księgi z własnej woli.", (UOR_2_2,),
    )
    if dobrowolne:
        r.termin(KLUCZ_ZAWIADOMIENIA, r.dzien)
    r.ustal(
        "informacja_w_zeznaniu", "Informacja o księgach w zeznaniu", dobrowolne,
        "Księgi dobrowolne wykazuje się w zeznaniu za rok, w którym je prowadzono.", (PIT_24A_5,),
    )
    return r.wynik(prog)


WYBOR_OBOWIAZEK = Wybor[DaneObowiazku](
    klucz="ksiegi.obowiazek_ksiag",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=spolka_kapitalowa, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            regula=osoby_fizyczne,
            okno=Okno(OD, None),
        ),
    ),
)

WYBORY = (WYBOR_OBOWIAZEK,)
