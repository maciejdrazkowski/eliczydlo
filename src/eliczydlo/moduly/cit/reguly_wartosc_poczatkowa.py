"""Reguły kwalifikacji składnika, wartości początkowej i ulepszenia środka trwałego CIT, art. 16a do 16g."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import (
    DaneKwalifikacjiCit,
    DaneUlepszeniaCit,
    DaneWartosciCit,
    SposobNabyciaCit,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_16A_1,
    CIT_16A_2,
    CIT_16B_1,
    CIT_16B_2,
    CIT_16C_1,
    CIT_16C_2A,
    CIT_16C_3,
    CIT_16D_1,
    CIT_16D_2,
    CIT_16G_1_1,
    CIT_16G_1_1A,
    CIT_16G_1_2,
    CIT_16G_1_3,
    CIT_16G_1_4,
    CIT_16G_1_4B,
    CIT_16G_1_5,
    CIT_16G_3,
    CIT_16G_5,
    CIT_16G_6,
    CIT_16G_9,
    CIT_16G_13,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Wiersz, Wybor

# Początek tekstu DU/2025/278, od którego program zna art. 16a do 16g.
OD = date(2025, 1, 17)
_OKNO = Okno(OD, None)

KLUCZ_OKRES_UZYWANIA = "cit.srodek_okres_uzywania"
KLUCZ_NISKA_WARTOSC = "cit.niska_wartosc_prog"
KLUCZ_ULEPSZENIE_PROG = "cit.ulepszenie_prog"
KLUCZ_ULEPSZENIE_CZESC_PROG = "cit.ulepszenie_czesc_prog"

TRYB_BEZ_AMORTYZACJI = "bez_amortyzacji"
TRYB_KOSZT_OD_RAZU = "koszt_od_razu"
TRYB_KOSZT_DO_ROKU = "koszt_do_roku"
TRYB_AMORTYZACJA = "amortyzacja"

KODY_ODMOW: tuple[str, ...] = (
    "cit.wartosc_brak_danych",
    "cit.wartosc_ponad_rynkowa",
    "cit.kwalifikacja_prawo_wlasne",
    "cit.kwalifikacja_brak_wyboru",
    "cit.ulepszenie_brak_odpowiedzi",
)


def _brak(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="cit.wartosc_brak_danych",
        komunikat="Brakuje kwoty potrzebnej do wartości początkowej.",
        co_dalej="Wpisz wskazaną kwotę.",
        pole=pole,
        przepisy=przepisy,
    )


def _wymagana(wartosc: Decimal | None, pole: str, przepisy: tuple[Podstawa, ...]) -> Decimal:
    if wartosc is None:
        raise _brak(pole, przepisy)
    return wartosc


def _kupno(r: Rachunek, d: DaneWartosciCit) -> tuple[Kwota, ...]:
    # Cena, VAT nieodliczony, koszty zakupu i różnice kursowe, art. 16g ust. 3 i 5.
    return (
        r.dana("cena_nabycia", "Cena nabycia", d.cena_nabycia, Jednostka.ZL),
        r.dana("vat_nieodliczony", "VAT nieodliczony", d.vat_nieodliczony, Jednostka.ZL),
        r.dana("koszty_zakupu", "Koszty zakupu", d.koszty_zakupu, Jednostka.ZL),
        r.dana("roznice_kursowe", "Różnice kursowe", d.roznice_kursowe, Jednostka.ZL),
    )


def wartosc_poczatkowa(r: Rachunek, d: DaneWartosciCit) -> Obliczenie:
    match d.sposob:
        case SposobNabyciaCit.KUPNO:
            skladniki = _kupno(r, d)
            wynik = r.suma(
                "wartosc_poczatkowa", "Wartość początkowa", *skladniki, przepisy=(CIT_16G_1_1, CIT_16G_3, CIT_16G_5)
            )
        case SposobNabyciaCit.CZESCIOWO_ODPLATNIE:
            przychod_czesciowy = _wymagana(d.przychod_czesciowy, "przychod_czesciowy", (CIT_16G_1_1A,))
            skladniki = _kupno(r, d)
            przychod = r.dana("przychod_czesciowy", "Przychód z części nieodpłatnej", przychod_czesciowy, Jednostka.ZL)
            wynik = r.suma(
                "wartosc_poczatkowa",
                "Wartość początkowa",
                *skladniki,
                przychod,
                przepisy=(CIT_16G_1_1A,),
            )
        case SposobNabyciaCit.WYTWORZENIE:
            koszt = _wymagana(d.koszt_wytworzenia, "koszt_wytworzenia", (CIT_16G_1_2,))
            koszt_k = r.dana("koszt_wytworzenia", "Koszt wytworzenia", koszt, Jednostka.ZL)
            roznice = r.dana("roznice_kursowe", "Różnice kursowe", d.roznice_kursowe, Jednostka.ZL)
            wynik = r.suma("wartosc_poczatkowa", "Wartość początkowa", koszt_k, roznice, przepisy=(CIT_16G_1_2, CIT_16G_5))
        case SposobNabyciaCit.SPADEK_DAROWIZNA:
            rynkowa_wartosc = _wymagana(d.wartosc_rynkowa, "wartosc_rynkowa", (CIT_16G_1_3,))
            rynkowa = r.dana("wartosc_rynkowa", "Wartość rynkowa", rynkowa_wartosc, Jednostka.ZL)
            podstawa = rynkowa
            if d.wartosc_z_umowy is not None:
                # Wartość z umowy bierze się tylko wtedy, gdy jest niższa od rynkowej.
                umowa = r.dana("wartosc_z_umowy", "Wartość określona w umowie", d.wartosc_z_umowy, Jednostka.ZL)
                podstawa = r.mniejsza("wartosc_ograniczona", "Niższa z wartości rynkowej i z umowy", rynkowa, umowa, przepisy=(CIT_16G_1_3,))
            montaz = r.dana("montaz", "Montaż", d.montaz, Jednostka.ZL)
            wynik = r.suma("wartosc_poczatkowa", "Wartość początkowa", podstawa, montaz, przepisy=(CIT_16G_1_3, CIT_16G_6))
        case SposobNabyciaCit.WKLAD | SposobNabyciaCit.LIKWIDACJA:
            przepis = CIT_16G_1_4 if d.sposob is SposobNabyciaCit.WKLAD else CIT_16G_1_5
            ustalona_wartosc = _wymagana(d.wartosc_ustalona, "wartosc_ustalona", (przepis,))
            rynkowa_wartosc = _wymagana(d.wartosc_rynkowa, "wartosc_rynkowa", (przepis,))
            ustalona = r.dana("wartosc_ustalona", "Wartość ustalona przez podatnika", ustalona_wartosc, Jednostka.ZL)
            rynkowa = r.dana("wartosc_rynkowa", "Wartość rynkowa", rynkowa_wartosc, Jednostka.ZL)
            if not r.porownaj(
                "ustalona_nie_wyzsza",
                "Wartość ustalona nie wyższa niż rynkowa",
                ustalona,
                Relacja.NIE_WIEKSZE,
                rynkowa,
                (przepis,),
            ):
                raise Odmowa(
                    kod="cit.wartosc_ponad_rynkowa",
                    komunikat="Ustalona wartość nie może być wyższa niż rynkowa.",
                    co_dalej="Wpisz niższą wartość.",
                    pole="wartosc_ustalona",
                    przepisy=(przepis,),
                )
            montaz = r.dana("montaz", "Montaż", d.montaz, Jednostka.ZL)
            wynik = r.suma("wartosc_poczatkowa", "Wartość początkowa", ustalona, montaz, przepisy=(przepis, CIT_16G_6))
        case SposobNabyciaCit.KONTYNUACJA:
            ustalona_wartosc = _wymagana(d.wartosc_ustalona, "wartosc_ustalona", (CIT_16G_1_4B, CIT_16G_9))
            ustalona = r.dana("wartosc_ustalona", "Wartość z ewidencji poprzednika", ustalona_wartosc, Jednostka.ZL)
            wynik = r.suma(
                "wartosc_poczatkowa",
                "Wartość początkowa",
                ustalona,
                przepisy=(CIT_16G_1_4B, CIT_16G_9),
            )
        case _:
            assert_never(d.sposob)
    return r.wynik(wynik)


def kwalifikacja_skladnika(r: Rachunek, d: DaneKwalifikacjiCit) -> Obliczenie:
    if d.grunt_lub_mieszkanie_lub_sztuka:
        r.ustal(
            "tryb",
            "Sposób ujęcia składnika",
            TRYB_BEZ_AMORTYZACJI,
            "Grunt, mieszkanie albo sztuka nie podlega amortyzacji.",
            (CIT_16C_1, CIT_16C_2A, CIT_16C_3),
        )
        return r.wynik()
    if d.nabyte_od_innego is False:
        raise Odmowa(
            kod="cit.kwalifikacja_prawo_wlasne",
            komunikat="Prawa wytworzonego przez spółkę się nie amortyzuje.",
            co_dalej="Ujmij wydatki w kosztach bieżących.",
            pole="nabyte_od_innego",
            przepisy=(CIT_16B_1,),
        )

    okres = r.dana("okres_uzywania", "Okres używania", Decimal(d.okres_uzywania_miesiecy), Jednostka.MIESIACE)
    prog_okresu = r.przepis(KLUCZ_OKRES_UZYWANIA)
    ponad_rok = d.bez_wzgledu_na_okres or r.porownaj(
        "okres_ponad_rok", "Okres używania dłuższy niż rok", okres, Relacja.WIEKSZE, prog_okresu, (CIT_16A_1,)
    )
    r.ustal(
        "ponad_rok",
        "Okres dłuższy niż rok albo składnik bez względu na okres",
        ponad_rok,
        "Składnik podlega amortyzacji.",
        (CIT_16A_1, CIT_16A_2, CIT_16B_2),
    )

    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    prog = r.przepis(KLUCZ_NISKA_WARTOSC)
    do_progu = r.porownaj(
        "do_progu", "Wartość początkowa nie wyższa niż próg", wartosc, Relacja.NIE_WIEKSZE, prog, (CIT_16D_1,)
    )

    if not ponad_rok:
        # Bez ponad roku wybór nie jest potrzebny: składnik ponad próg idzie w koszt roku, a reszta od razu.
        tryb = TRYB_KOSZT_OD_RAZU if do_progu else TRYB_KOSZT_DO_ROKU
    elif do_progu:
        if d.koszt_od_razu is None:
            raise Odmowa(
                kod="cit.kwalifikacja_brak_wyboru",
                komunikat="Składnik do 10 000 zł można od razu zaliczyć do kosztów albo amortyzować.",
                co_dalej="Wybierz jeden ze sposobów.",
                pole="koszt_od_razu",
                przepisy=(CIT_16D_1,),
            )
        tryb = TRYB_KOSZT_OD_RAZU if d.koszt_od_razu else TRYB_AMORTYZACJA
    else:
        tryb = TRYB_AMORTYZACJA
    r.ustal("tryb", "Sposób ujęcia składnika", tryb, "Ustalony z okresu, wartości i wyboru.", (CIT_16D_1,))

    if tryb in (TRYB_KOSZT_OD_RAZU, TRYB_KOSZT_DO_ROKU):
        przyjecie = d.data_przyjecia
        r.ustal(
            "miesiac_kosztu",
            "Miesiąc zaliczenia do kosztów",
            date(przyjecie.year, przyjecie.month, 1),
            "Pierwszy dzień miesiąca przyjęcia do używania.",
            (CIT_16D_1,),
        )

    najpozniej = r.koniec_miesiaca(
        "najpozniejsze_wprowadzenie",
        "Najpóźniejsze wprowadzenie do ewidencji",
        d.data_przyjecia,
        (CIT_16D_2,),
    )
    if d.data_wprowadzenia is not None:
        r.porownaj_dni(
            "ujawnienie",
            "Wprowadzenie po miesiącu przyjęcia",
            d.data_wprowadzenia,
            Relacja.WIEKSZE,
            najpozniej,
            (CIT_16D_2,),
        )
    return r.wynik()


def ulepszenie(r: Rachunek, d: DaneUlepszeniaCit) -> Obliczenie:
    przepisy = (CIT_16G_13,)
    if d.wzrost_wartosci_uzytkowej is None:
        raise Odmowa(
            kod="cit.ulepszenie_brak_odpowiedzi",
            komunikat="Nie wiadomo, czy wydatki zwiększyły wartość użytkową.",
            co_dalej="Odpowiedz na pytanie.",
            pole="wzrost_wartosci_uzytkowej",
            przepisy=przepisy,
        )
    prace = r.dana("prace", "Prace ulepszające", d.prace, Jednostka.ZL)
    czesci = tuple(
        r.dana(f"czesc_{numer}", f"Cena części {numer}", cena, Jednostka.ZL)
        for numer, cena in enumerate(d.czesci, start=1)
    )

    if not d.wzrost_wartosci_uzytkowej:
        koszt = r.suma("koszt_biezacy", "Koszt bieżący", prace, *czesci, przepisy=przepisy)
        return r.wynik(
            r.zero("zwiekszenie", "Zwiększenie wartości początkowej", "Bez wzrostu wartości użytkowej.", przepisy),
            koszt,
            r.zero("koszt_do_cofniecia", "Koszt do cofnięcia", "Bez wzrostu wartości użytkowej.", przepisy),
        )

    prog_czesci = r.przepis(KLUCZ_ULEPSZENIE_CZESC_PROG)
    do_wartosci: list[Kwota] = []
    do_kosztu: list[Kwota] = []
    for numer, czesc in enumerate(czesci, start=1):
        if r.porownaj(
            f"czesc_{numer}_ponad_prog",
            f"Cena części {numer} ponad próg części",
            czesc,
            Relacja.WIEKSZE,
            prog_czesci,
            przepisy,
        ):
            do_wartosci.append(czesc)
        else:
            do_kosztu.append(czesc)
    czesci_do_wartosci = r.suma("czesci_do_wartosci", "Części ponad próg", *do_wartosci, przepisy=przepisy)
    koszt_czesci = r.suma("czesci_do_kosztu", "Części do kosztu bieżącego", *do_kosztu, przepisy=przepisy)

    prace_wczesniej = r.dana(
        "prace_wczesniej_w_roku", "Wydatki na ulepszenie wcześniej w roku", d.prace_wczesniej_w_roku, Jednostka.ZL
    )
    razem = r.suma("razem", "Wydatki na ulepszenie w roku", prace_wczesniej, prace, czesci_do_wartosci, przepisy=przepisy)
    prog = r.przepis(KLUCZ_ULEPSZENIE_PROG)
    jest_ulepszenie = r.porownaj("ulepszenie", "Razem ponad próg ulepszenia", razem, Relacja.WIEKSZE, prog, przepisy)

    if not jest_ulepszenie:
        koszt = r.suma("koszt_biezacy", "Koszt bieżący", prace, koszt_czesci, przepisy=przepisy)
        return r.wynik(
            r.zero("zwiekszenie", "Zwiększenie wartości początkowej", "Brak ulepszenia.", przepisy),
            koszt,
            r.zero("koszt_do_cofniecia", "Koszt do cofnięcia", "Brak ulepszenia.", przepisy),
        )

    wczesniej_ponad = r.porownaj(
        "wczesniej_ponad_prog", "Wydatki wcześniej w roku ponad próg", prace_wczesniej, Relacja.WIEKSZE, prog, przepisy
    )
    if wczesniej_ponad:
        # Wcześniejsze wydatki przekroczyły próg, więc już były kosztem jako zwykłe wydatki bieżące.
        zwiekszenie = r.suma("zwiekszenie", "Zwiększenie wartości początkowej", prace, czesci_do_wartosci, przepisy=przepisy)
        cofniecie = r.zero("koszt_do_cofniecia", "Koszt do cofnięcia", "Wcześniejsze wydatki już były kosztem.", przepisy)
    else:
        zwiekszenie = r.suma("zwiekszenie", "Zwiększenie wartości początkowej", razem, przepisy=przepisy)
        cofniecie = r.suma("koszt_do_cofniecia", "Koszt do cofnięcia", prace_wczesniej, przepisy=przepisy)
    koszt = r.suma("koszt_biezacy", "Koszt bieżący", koszt_czesci, przepisy=przepisy)
    return r.wynik(zwiekszenie, koszt, cofniecie)


def _wiersze[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    return (
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,)), regula=regula, okno=_OKNO),
        # Okna odmów zaczynają się od tej samej daty co tabela, inaczej tabela miałaby dziurę przed rokiem podatkowym.
        replace(BRAK_RYCZALT, okno=_OKNO),
        replace(BRAK_FORMA, okno=_OKNO),
    )


WYBOR_KWALIFIKACJA: Wybor[DaneKwalifikacjiCit] = Wybor(
    klucz="cit.kwalifikacja_skladnika", od=OD, wiersze=_wiersze(kwalifikacja_skladnika)
)
WYBOR_WARTOSC: Wybor[DaneWartosciCit] = Wybor(klucz="cit.wartosc_poczatkowa", od=OD, wiersze=_wiersze(wartosc_poczatkowa))
WYBOR_ULEPSZENIE: Wybor[DaneUlepszeniaCit] = Wybor(klucz="cit.ulepszenie", od=OD, wiersze=_wiersze(ulepszenie))

WYBORY: tuple[Wybor[DaneKwalifikacjiCit] | Wybor[DaneWartosciCit] | Wybor[DaneUlepszeniaCit], ...] = (
    WYBOR_KWALIFIKACJA,
    WYBOR_WARTOSC,
    WYBOR_ULEPSZENIE,
)
