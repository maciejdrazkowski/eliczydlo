"""Reguły zawieszenia na opiekę nad dzieckiem i skutków zawieszenia dla składek. Kody odmów z nimi są tutaj,
bo `reguly.py` importuje tylko pliki reguł, a usługi czytają kody stąd."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_przerwy import DaneOpieki, DaneSkutkow
from eliczydlo.moduly.zus.podstawy import (
    SUS_14_2A,
    SUS_36A_1,
    SUS_36A_3,
    SUS_36A_4,
    SUS_36AA_1,
    SUS_36AA_2,
    SUS_6A_2,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno, Okres, dzien_przed
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Skutki zawieszenia czyta się z tekstu SUS od stanu prawnego z 7.02.2025, najstarszego przeczytanego.
OD_SKUTKOW = date(2025, 2, 7)
# Zawieszenie na opiekę: najstarszy przeczytany tekst DU/2024/497 ma stan prawny 3.04.2024.
OD_OPIEKI = date(2024, 4, 3)

KOD_OPIEKA_NIE_DLA_SPOLKI = "zus.opieka_nie_dla_spolki"
KOD_OPIEKA_ZA_KROTKO = "zus.opieka_za_krotko"
KOD_OPIEKA_ZA_DUZO_CZESCI = "zus.opieka_za_duzo_czesci"
KOD_OPIEKA_ZA_DLUGO = "zus.opieka_za_dlugo"
KOD_OPIEKA_WIEK_DZIECKA = "zus.opieka_wiek_dziecka"
KOD_OPIEKA_CZESC_BEZ_KONCA = "zus.opieka_czesc_bez_konca"
KOD_NIEZDOLNOSC_DATY = "zus.niezdolnosc_daty"
KOD_NIEZDOLNOSC_NAKLADA_SIE = "zus.niezdolnosc_naklada_sie"

_CO_DALEJ_OPIEKA = "Skróć okres albo zgłoś zwykłe zawieszenie."
_PODSTAWY_STAZU: tuple[Podstawa, ...] = (SUS_36AA_1, SUS_6A_2)


def _za_krotko() -> Odmowa:
    return Odmowa(
        KOD_OPIEKA_ZA_KROTKO,
        "Działalność trwała krócej niż 6 miesięcy ze składkami.",
        _CO_DALEJ_OPIEKA,
        pole="od",
        przepisy=_PODSTAWY_STAZU,
    )


def _za_duzo_czesci() -> Odmowa:
    return Odmowa(
        KOD_OPIEKA_ZA_DUZO_CZESCI,
        "Zawieszenie można podzielić najwyżej na 5 części.",
        _CO_DALEJ_OPIEKA,
        pole="od",
        przepisy=(SUS_36AA_2,),
    )


def _za_dlugo() -> Odmowa:
    return Odmowa(
        KOD_OPIEKA_ZA_DLUGO,
        "Łączny czas zawieszenia przekracza limit.",
        _CO_DALEJ_OPIEKA,
        pole="do",
        przepisy=(SUS_36AA_1,),
    )


def _wiek_dziecka() -> Odmowa:
    return Odmowa(
        KOD_OPIEKA_WIEK_DZIECKA,
        "Zawieszenie wykracza poza dozwolony wiek dziecka.",
        _CO_DALEJ_OPIEKA,
        pole="do",
        przepisy=(SUS_36AA_1,),
    )


def skutki_zawieszenia(r: Rachunek, d: DaneSkutkow) -> Obliczenie:
    r.ustal(
        "er_dobrowolne", "Emerytalne i rentowe dobrowolne", True,
        "W okresie zawieszenia ubezpieczenia emerytalne i rentowe są dobrowolne.", (SUS_36A_1,),
    )
    r.ustal(
        "chorobowe_i_wypadkowe", "Chorobowe i wypadkowe w zawieszeniu", False,
        "W okresie zawieszenia przedsiębiorca nie opłaca chorobowego i wypadkowego.", (SUS_36A_1,),
    )
    # DRA potrzebna, gdy zawieszenie nie obejmuje całego miesiąca, są inne osoby albo dobrowolne E i R.
    dra = not d.caly_miesiac or d.inni_ubezpieczeni or d.dobrowolne_er
    r.ustal(
        "dra_wymagana", "Deklaracja rozliczeniowa za miesiąc wymagana", dra,
        "Płatnik za siebie nie składa deklaracji tylko za cały miesiąc zawieszenia bez innych ubezpieczonych "
        "i bez dobrowolnych E i R.",
        (SUS_36A_3, SUS_14_2A),
    )
    r.ustal(
        "ponowne_zgloszenie", "Ponowne zgłoszenie po wznowieniu", False,
        "Wznowienie nie wymaga ponownego zgłoszenia do ubezpieczeń.", (SUS_36A_4,),
    )
    r.ustal(
        "chorobowe_wraca", "Dobrowolne chorobowe wraca po wznowieniu", d.chorobowe_przed,
        "Wraca, gdy przed zawieszeniem podlegało dobrowolnemu chorobowemu.", (SUS_36A_4,),
    )
    return r.wynik()


def zawieszenie_opieka(r: Rachunek, d: DaneOpieki) -> Obliczenie:
    poczatek = d.czesci[0].od
    r.ustal(
        "skladki_nieprzerwane", "Składki płacone bez przerwy przed opieką", d.skladki_nieprzerwane,
        "Odpowiedź użytkownika: składki były płacone bez przerwy bezpośrednio przed opieką.", (SUS_6A_2,),
    )
    staz_do = r.przesun(
        "staz_do", "Dzień, w którym kończy się wymagany staż", d.dzialalnosc_od,
        r.przepis("zus.opieka_staz"), _PODSTAWY_STAZU,
    )
    staz_ok = r.porownaj_dni(
        "staz_ok", "Staż skończył się przed początkiem części", staz_do, Relacja.NIE_WIEKSZE, poczatek,
        _PODSTAWY_STAZU,
    )
    if not staz_ok or not d.skladki_nieprzerwane:
        raise _za_krotko()

    liczba = r.dana("liczba_czesci", "Liczba części zawieszenia", Decimal(len(d.czesci)), Jednostka.SZTUKI)
    if not r.porownaj(
        "liczba_czesci_ok", "Części nie przekraczają najwyższej liczby", liczba, Relacja.NIE_WIEKSZE,
        r.przepis("zus.opieka_czesci"), (SUS_36AA_2,),
    ):
        raise _za_duzo_czesci()

    # Pięć części albo do 6 lat przy orzeczeniu; bez orzeczenia 3 lata od początku pierwszej części.
    lata = r.przepis("zus.opieka_lata_orzeczenie") if d.orzeczenie else r.przepis("zus.opieka_lata")
    przesuniety = r.przesun(
        "koniec_lat_przesuniety", "Początek pierwszej części przesunięty o najdłuższy okres", poczatek, lata,
        (SUS_36AA_1,),
    )
    limit = r.dni(
        "limit_dni", "Najdłuższy okres zawieszenia na opiekę w dniach", Okres(poczatek, dzien_przed(przesuniety)),
        (SUS_36AA_1,),
    )
    dni_czesci = tuple(
        r.dni(f"dni_czesci/{numer}", f"Dni części {numer + 1}", czesc, ())
        for numer, czesc in enumerate(d.czesci)
    )
    razem = r.suma("dni_razem", "Dni wszystkich części zawieszenia", *dni_czesci, przepisy=(SUS_36AA_1,))
    if not r.porownaj(
        "limit_dni_ok", "Łączny czas nie przekracza limitu", razem, Relacja.NIE_WIEKSZE, limit, (SUS_36AA_1,),
    ):
        raise _za_dlugo()

    # Bez orzeczenia dziecko do końca roku, w którym kończy 6 lat; z orzeczeniem do dnia przed 18. urodzinami.
    wiek = r.przepis("zus.opieka_wiek_orzeczenie") if d.orzeczenie else r.przepis("zus.opieka_wiek")
    wiek_od = r.przesun(
        "wiek_dziecka_od", "Dzień, w którym dziecko kończy wiek z przepisu", d.urodzenie_dziecka, wiek,
        (SUS_36AA_1,),
    )
    granica = (
        dzien_przed(wiek_od)
        if d.orzeczenie
        else r.koniec_roku("granica_wieku", "Koniec roku, w którym dziecko kończy 6 lat", wiek_od, (SUS_36AA_1,))
    )
    koniec = max(czesc.do for czesc in d.czesci)
    if not r.porownaj_dni(
        "koniec_w_wieku", "Koniec nie wykracza poza wiek dziecka", koniec, Relacja.NIE_WIEKSZE, granica,
        (SUS_36AA_1,),
    ):
        raise _wiek_dziecka()

    r.ustal(
        "najpozniejszy_koniec", "Najpóźniejszy dzień zawieszenia na opiekę", koniec,
        "Największy dzień końca ze wszystkich części.", (SUS_36AA_1,),
    )
    return r.wynik()


WYBOR_SKUTKI: Wybor[DaneSkutkow] = Wybor(
    klucz="zus.skutki_zawieszenia",
    od=OD_SKUTKOW,
    wiersze=(Wiersz(gdy=Gdy(), regula=skutki_zawieszenia, okno=Okno(OD_SKUTKOW, None)),),
)

WYBOR_OPIEKA: Wybor[DaneOpieki] = Wybor(
    klucz="zus.zawieszenie_opieka",
    od=OD_OPIEKI,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            regula=zawieszenie_opieka,
            okno=Okno(OD_OPIEKI, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=KOD_OPIEKA_NIE_DLA_SPOLKI,
            komunikat="To zawieszenie dotyczy osoby prowadzącej działalność.",
            co_dalej="Zgłoś zawieszenie spółki w KRS.",
            okno=Okno(OD_OPIEKI, None),
            przepisy=(SUS_36AA_1,),
        ),
    ),
)
