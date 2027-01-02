"""Reguły ulg firmy: zwiększenie przychodów (ekspansja), doliczenie wzrostu przychodów i sponsoring.

Ekspansja odlicza koszty z 2026 r. do miliona złotych w roku, a od 2027 r. zostają tylko reszty z lat do 2026 r.
Doliczenie oddaje odliczoną kwotę, gdy przychody ze sprzedaży produktów nie wzrosły w okresie dwóch lat.
Sponsoring odlicza połowę kosztów sportu, kultury i nauki.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelSponsoringu,
    DaneEkspansja,
    DaneSponsoring,
    DaneWzrostu,
    KosztSponsoringu,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_26GB_1,
    PIT_26GB_4,
    PIT_26GB_6,
    PIT_26GB_7,
    PIT_26GB_8,
    PIT_26GB_9,
    PIT_26GB_10,
    PIT_26HA_1,
    PIT_26HA_2,
    PIT_26HA_4,
    PIT_26HA_5,
    PIT_26HA_6,
    PIT_26HA_7,
)
from eliczydlo.moduly.pit.reguly_termin import KLUCZ_LINIOWY, KLUCZ_SKALA
from eliczydlo.moduly.pit.reguly_ulgi_wspolne import doliczenia_roku, kwota_reszty_roku, rozlicz, zestaw_a, zestaw_b
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Wiersz, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 1.04.2026. Ekspansja liczy koszty tylko z lat do 2026 r.,
# a od 2027 r. zostają same reszty (art. 6 ust. 1 DU/2026/1541).
OD = date(2026, 4, 1)
KONIEC_KOSZTOW = date(2026, 12, 31)
OD_RESZT = date(2027, 1, 1)

_SKALA_LINIOWY = Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY))


def ulga_ekspansja(r: Rachunek, d: DaneEkspansja) -> Obliczenie:
    koszty_dane = r.dana("koszty", "Koszty zwiększenia przychodów", d.koszty, Jednostka.ZL)
    koszty = r.suma("koszty_razem", "Koszty zwiększenia przychodów", koszty_dane, przepisy=(PIT_26GB_7,))
    zwrocone = r.dana(
        "zwrocone_lub_odliczone", "Koszty zwrócone albo odliczone", d.zwrocone_lub_odliczone, Jednostka.ZL
    )
    zwolnione = r.dana(
        "w_dochodzie_zwolnionym", "Koszty w dochodzie zwolnionym", d.w_dochodzie_zwolnionym, Jednostka.ZL
    )
    do_ulgi = r.roznica(
        "koszty_do_ulgi", "Koszty po wyłączeniach", koszty, zwrocone, zwolnione, przepisy=(PIT_26GB_8, PIT_26GB_10)
    )
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana(
        "udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI
    )
    udzial_koszty = r.iloczyn(
        "koszty_udzial", "Koszty według udziału w spółce", do_ulgi, licznik, przepisy=(PIT_26GB_7,)
    )
    koszty_podatnika = r.iloraz(
        "koszty_podatnika", "Koszty przypadające podatnikowi", udzial_koszty, mianownik, przepisy=(PIT_26GB_7,)
    )
    limit_przepisu = r.przepis("pit.ekspansja_limit")
    # Koszty ponad limit z przepisu nie przechodzą dalej, bo limit dotyczy kosztów poniesionych w roku.
    kwota_surowa = r.mniejsza(
        "kwota_surowa", "Koszty do limitu z przepisu", koszty_podatnika, limit_przepisu, przepisy=(PIT_26GB_1,)
    )
    biezaca = r.zaokraglij(
        "kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26GB_1,)
    )
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    dochod_porownywany = r.mniejsza(
        "dochod_porownywany", "Dochód do porównania z kwotą ulgi", dochod_dostepny, dochod_z, przepisy=(PIT_26GB_9,)
    )
    nizszy = r.porownaj(
        "dochod_nizszy", "Dochód niższy od kwoty ulgi", dochod_porownywany, Relacja.MNIEJSZE, biezaca, (PIT_26GB_9,)
    )
    limit = r.mniejsza(
        "limit", "Limit ulgi w roku", limit_przepisu, dochod_z, dochod_dostepny, przepisy=(PIT_26GB_1,)
    )
    lata = r.przepis("pit.ekspansja_lata")
    # Przepisy milczą o kolejności. Gdy dochód nie pokrywa kwoty roku, najpierw idzie reszta, bo wygasa pierwsza.
    odliczenie = rozlicz(r, d.reszty, (biezaca,), limit, lata, (PIT_26GB_9,), najpierw_biezace=not nizszy)
    przeniesienie = r.suma(
        "do_przeniesienia.0", "Część kosztów przechodząca na kolejne lata", kwota_reszty_roku(r, 0),
        przepisy=(PIT_26GB_9,),
    )
    zapis = r.suma("do_zapisu.0", "Kwota ulgi powstała w tym roku", biezaca, przepisy=(PIT_26GB_9,))
    return r.wynik(odliczenie, przeniesienie, zapis)


def ulga_ekspansja_reszty(r: Rachunek, d: DaneEkspansja) -> Obliczenie:
    # Od 2027 r. nie ma nowych kosztów, więc odlicza się tylko reszty z kosztów poniesionych do 2026 r.
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    limit = r.mniejsza(
        "limit", "Limit ulgi w roku", r.przepis("pit.ekspansja_limit"), dochod_z, dochod_dostepny,
        przepisy=(PIT_26GB_1,),
    )
    lata = r.przepis("pit.ekspansja_lata")
    odliczenie = rozlicz(r, d.reszty, (), limit, lata, (PIT_26GB_9,))
    return r.wynik(odliczenie)


def doliczenie_wzrostu(r: Rachunek, d: DaneWzrostu) -> Obliczenie:
    # Okres warunku liczy się od roku poniesienia kosztów, a jego koniec to przesunięcie roku bazowego o lata z przepisu.
    lata = r.przepis("pit.ekspansja_lata_warunku")
    r.przesun("koniec_okresu", "Koniec okresu warunku wzrostu", d.koniec_roku_bazowego, lata, (PIT_26GB_4,))
    bazowe = r.dana(
        "przychody_bazowe", "Przychody ze sprzedaży produktów na koniec roku bazowego", d.przychody_bazowe,
        Jednostka.ZL,
    )
    pierwszy = r.dana(
        "przychody_rok_pierwszy", "Przychody ze sprzedaży produktów w roku kosztów", d.przychody_rok_pierwszy,
        Jednostka.ZL,
    )
    drugi = r.dana(
        "przychody_rok_drugi", "Przychody ze sprzedaży produktów w kolejnym roku", d.przychody_rok_drugi,
        Jednostka.ZL,
    )
    wzrost_pierwszy = r.porownaj(
        "wzrost_pierwszy", "Wzrost przychodów w roku kosztów", pierwszy, Relacja.WIEKSZE, bazowe, (PIT_26GB_4,)
    )
    wzrost_drugi = r.porownaj(
        "wzrost_drugi", "Wzrost przychodów w kolejnym roku", drugi, Relacja.WIEKSZE, bazowe, (PIT_26GB_4,)
    )
    r.ustal(
        "nowe_produkty_rok_pierwszy", "Nowe produkty w roku kosztów", d.nowe_produkty_rok_pierwszy,
        "Produkty dotąd nieoferowane w roku kosztów.", (PIT_26GB_4,),
    )
    r.ustal(
        "nowe_produkty_rok_drugi", "Nowe produkty w kolejnym roku", d.nowe_produkty_rok_drugi,
        "Produkty dotąd nieoferowane w kolejnym roku.", (PIT_26GB_4,),
    )
    spelniony = wzrost_pierwszy or wzrost_drugi or (d.nowe_produkty_rok_pierwszy and d.nowe_produkty_rok_drugi)
    r.ustal(
        "warunek_spelniony", "Warunek wzrostu przychodów spełniony", spelniony,
        "Wzrost w jednym z dwóch lat albo nowe produkty w obu latach."
        if spelniony
        else "Brak wzrostu i nowych produktów w obu latach.",
        (PIT_26GB_4,),
    )
    odliczono = r.dana("odliczono", "Ulga odliczona z roku kosztów", d.odliczono, Jednostka.ZL)
    if spelniony:
        doliczenie = r.zero(
            "doliczenie", "Kwota doliczona do podstawy", "Warunek wzrostu jest spełniony, nic nie doliczasz.",
            (PIT_26GB_6,),
        )
    else:
        doliczenie = r.suma("doliczenie", "Kwota doliczona do podstawy", odliczono, przepisy=(PIT_26GB_6,))
    if not spelniony and d.nowe_produkty_rok_pierwszy != d.nowe_produkty_rok_drugi:
        r.ustal(
            "uwaga_nowe_produkty", "Nowe produkty tylko w jednym roku", True,
            "Przepis można też czytać tak, że wystarczy jeden rok. Wtedy doliczenia nie ma. Zapytaj doradcę.",
            (PIT_26GB_4,),
        )
    if not spelniony and r.cechy.opodatkowanie is Opodatkowanie.RYCZALT:
        r.ustal(
            "uwaga_ryczalt", "Doliczenie na ryczałcie", True,
            "Ustawa nie mówi, w którym zeznaniu ryczałtowiec wykazuje tę kwotę. Zapytaj doradcę.",
            (PIT_26GB_6,),
        )
    r.ustal(
        "rok_odliczenia.0", "Rok poniesienia kosztów", str(r.dzien.year - 1),
        "Ulga odliczona w roku poniesienia kosztów, czyli w roku przed drugim rokiem okresu.", (PIT_26GB_4,),
    )
    # Doliczenie wraca w roku poniesienia kosztów, czyli w roku przed drugim rokiem okresu warunku.
    roczne = doliczenia_roku(r, {r.dzien.year - 1: [doliczenie]}, "zwrot", (PIT_26GB_6,))
    return r.wynik(doliczenie, *roczne)


def ulga_sponsoring(r: Rachunek, d: DaneSponsoring) -> Obliczenie:
    pozycje = [_koszt_sponsoringu(r, j, koszt, d.zalozyciel_uczelni) for j, koszt in enumerate(d.pozycje)]
    koszty = r.suma(
        "koszty_po_wylaczeniach", "Koszty sponsoringu po wyłączeniach", *pozycje, przepisy=(PIT_26HA_1,)
    )
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana(
        "udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI
    )
    udzial_koszty = r.iloczyn(
        "koszty_udzial", "Koszty według udziału w spółce", koszty, licznik, przepisy=(PIT_26HA_1,)
    )
    koszty_podatnika = r.iloraz(
        "koszty_podatnika", "Koszty przypadające podatnikowi", udzial_koszty, mianownik, przepisy=(PIT_26HA_1,)
    )
    stawka = r.przepis("pit.sponsoring_stawka")
    kwota_surowa = r.iloczyn(
        "kwota_surowa", "Kwota odliczenia przed zaokrągleniem", koszty_podatnika, stawka, przepisy=(PIT_26HA_1,)
    )
    kwota_roku = r.zaokraglij(
        "kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26HA_1,)
    )
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    odliczenie = r.mniejsza(
        "odliczenie", "Odliczenie w roku", kwota_roku, dochod_z, dochod_dostepny, przepisy=(PIT_26HA_1,)
    )
    # Informacja o kosztach idzie w zeznaniu za rok poniesienia, więc termin jest ten sam co zeznania tego roku.
    klucz = KLUCZ_LINIOWY if r.cechy.opodatkowanie is Opodatkowanie.LINIOWY else KLUCZ_SKALA
    r.termin(klucz, r.dzien, wersja_na=date(r.dzien.year + 1, 4, 30))
    return r.wynik(odliczenie)


def _koszt_sponsoringu(r: Rachunek, j: int, koszt: KosztSponsoringu, zalozyciel_uczelni: bool) -> Kwota:
    wylaczenie = _wylaczenie(koszt, zalozyciel_uczelni)
    if wylaczenie is not None:
        powod, podstawa = wylaczenie
        return r.zero(f"pozycja.{j}", "Koszt poza ulgą", powod, (podstawa,))
    kwota = r.dana(f"kwota.{j}", "Kwota kosztu", koszt.kwota, Jednostka.ZL)
    zwrocone = r.dana(f"zwrocone.{j}", "Koszt zwrócony albo odliczony", koszt.zwrocone_lub_odliczone, Jednostka.ZL)
    return r.roznica(f"pozycja.{j}", "Koszt po wyłączeniach", kwota, zwrocone, przepisy=(_podstawa_celu(koszt.cel),))


def _wylaczenie(koszt: KosztSponsoringu, zalozyciel_uczelni: bool) -> tuple[str, Podstawa] | None:
    # Wyłączenia dotyczą tylko nauki. Założyciel uczelni niepublicznej nie odlicza jej wcale. Koszty z umową
    # z uczelnią wymagają tej umowy, a None oznacza stypendium z pkt 1, które nie jest wyłączone.
    if koszt.cel is not CelSponsoringu.NAUKA:
        return None
    if zalozyciel_uczelni:
        return "Założyciel uczelni niepublicznej nie odlicza kosztów nauki.", PIT_26HA_7
    if koszt.umowa_z_uczelnia is False:
        return "Koszty nauki odlicza się tylko z umowy z uczelnią.", PIT_26HA_6
    return None


def _podstawa_celu(cel: CelSponsoringu) -> Podstawa:
    match cel:
        case CelSponsoringu.SPORT:
            return PIT_26HA_2
        case CelSponsoringu.KULTURA:
            return PIT_26HA_4
        case CelSponsoringu.NAUKA:
            return PIT_26HA_5
        case _:
            assert_never(cel)


def _wiersze_ekspansji() -> tuple[Wiersz[DaneEkspansja] | Brak, ...]:
    # Koszty z 2026 r. i reszty od 2027 r. to dwa okna, a odmowy bierze się z zestawu A bez jego wiersza liczącego.
    odmowy = tuple(wiersz for wiersz in zestaw_a(OD, ulga_ekspansja) if isinstance(wiersz, Brak))
    return (
        Wiersz(_SKALA_LINIOWY, ulga_ekspansja, Okno(OD, KONIEC_KOSZTOW)),
        Wiersz(_SKALA_LINIOWY, ulga_ekspansja_reszty, Okno(OD_RESZT, None)),
        *odmowy,
    )


ULGA_ZWIEKSZENIE_PRZYCHODOW = Wybor[DaneEkspansja](
    klucz="pit.ulga_zwiekszenie_przychodow",
    od=OD,
    wiersze=_wiersze_ekspansji(),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW = Wybor[DaneWzrostu](
    klucz="pit.doliczenie_zwiekszenie_przychodow",
    od=OD,
    wiersze=zestaw_b(OD, doliczenie_wzrostu),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ULGA_SPONSORING = Wybor[DaneSponsoring](
    klucz="pit.ulga_sport_kultura_nauka",
    od=OD,
    wiersze=zestaw_a(OD, ulga_sponsoring),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneEkspansja] | Wybor[DaneWzrostu] | Wybor[DaneSponsoring], ...] = (
    ULGA_ZWIEKSZENIE_PRZYCHODOW,
    DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW,
    ULGA_SPONSORING,
)
