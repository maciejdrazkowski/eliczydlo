"""Usługi kart sprawdzających ryczałtu.

Każda karta woła swoją regułę i składa jej ustalenia w wynik. Kwot nie liczy sama: bierze je z reguły,
a prawo do ryczałtu dostaje kurs euro od rdzenia. Odmowa reguły wychodzi jako wyjątek, a przy spółce cywilnej
karta utraty pokazuje odmowę każdego wspólnika osobno.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_kurs as rdzen_kurs
from eliczydlo.moduly.ryczalt import usluga_odczyt
from eliczydlo.moduly.ryczalt.dane_karty import (
    KartaWyniku,
    PozycjaKarty,
    SprawdzOswiadczenie,
    SprawdzPrawo,
    SprawdzRzetelnosc,
    SprawdzStawkeZastepcza,
    SprawdzUtrate,
    SprawdzWolnyZawod,
    SprawdzZbycie,
    SprawdzZwolnienie,
)
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje
from eliczydlo.moduly.ryczalt.dane_oswiadczenia import DaneOswiadczenia
from eliczydlo.moduly.ryczalt.dane_prawo import DanePrawa, DaneUtraty
from eliczydlo.moduly.ryczalt.dane_przychod import DaneRzetelnosci
from eliczydlo.moduly.ryczalt.dane_skladniki import DaneZbycia
from eliczydlo.moduly.ryczalt.dane_zastepcza import DaneZastepcza, DaneZawodu, DaneZwolnieniaArt10
from eliczydlo.moduly.ryczalt.reguly_oswiadczenia import TERMIN_OSWIADCZENIA
from eliczydlo.moduly.ryczalt.reguly_prawo import PRAWO_DO_RYCZALTU, UTRATA_RYCZALTU
from eliczydlo.moduly.ryczalt.reguly_przychod import RZETELNOSC
from eliczydlo.moduly.ryczalt.reguly_skladniki import ZBYCIE
from eliczydlo.moduly.ryczalt.reguly_zastepcza import STAWKA_ZASTEPCZA, WOLNY_ZAWOD, ZWOLNIENIE_ART10
from eliczydlo.silnik.firma import Cechy, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia

# Zdania zbycia po wartości `sposob` z reguły. Nieznana wartość idzie w zdaniu ogólnym.
_ZDANIA_ZBYCIA: dict[str, str] = {
    "ryczalt": "Zbycie wchodzi do przychodu ryczałtu.",
    "poza_ryczaltem": "Zbycie jest poza ryczałtem.",
    "art_30e": "Sprzedaż przed upływem pięciu lat rozlicza się poza ryczałtem, na zasadach art. 30e PIT.",
}


def prawo_sprawdz(k: Kontekst, p: SprawdzPrawo) -> KartaWyniku:
    poczatek = date(p.rok, 1, 1)
    dzien = p.pierwszy_przychod if p.rozpoczyna and p.pierwszy_przychod is not None else poczatek
    kurs, dzien_kursu = _kurs_prawa(k, p, poczatek)
    dane = DanePrawa(
        poczatek_roku=poczatek,
        rozpoczyna=p.rozpoczyna,
        karta_teraz=p.karta_teraz,
        karta_rok_wczesniej=p.karta_rok_wczesniej,
        pierwszy_przychod=p.pierwszy_przychod,
        przychod_samodzielny=p.przychod_samodzielny,
        przychod_spolki=p.przychod_spolki,
        kurs=kurs,
        dzien_kursu=dzien_kursu,
    )
    ob = policz(PRAWO_DO_RYCZALTU, dane, cechy=_cechy(k, p.wspolnik_id, dzien), na_dzien=dzien, przepisy=k.przepisy)
    if _prawo_z_ustalen(ob):
        zdanie = f"Ryczałt za {p.rok} rok przysługuje."
    else:
        zdanie = f"Ryczałt za {p.rok} rok nie przysługuje."
    return _karta(k, ob, zdanie, (_podpowiedz_przychodu(k, p.rok),))


def utrata_sprawdz(k: Kontekst, p: SprawdzUtrate) -> KartaWyniku:
    dane = DaneUtraty(
        przyczyna=p.przyczyna,
        dzien=p.dzien,
        byla_rok_wczesniej=p.byla_rok_wczesniej,
        tylko_energia_oze=p.tylko_energia_oze,
        malzonek_na_skali=p.malzonek_na_skali,
        czynnosci_ze_stosunku_pracy=p.czynnosci_ze_stosunku_pracy,
    )
    cechy_firmy = k.firma.na_dzien(p.dzien)
    if cechy_firmy.opodatkowanie is Opodatkowanie.U_WSPOLNIKOW:
        return _utrata_wspolnikow(k, dane)
    ob = policz(UTRATA_RYCZALTU, dane, cechy=cechy_firmy, na_dzien=p.dzien, przepisy=k.przepisy)
    return _karta(k, ob, _zdanie_utraty(ob, p.dzien))


def oswiadczenie_termin_sprawdz(k: Kontekst, p: SprawdzOswiadczenie) -> KartaWyniku:
    dane = DaneOswiadczenia(
        rodzaj=p.rodzaj,
        pierwszy_przychod=p.pierwszy_przychod,
        zlozono=p.zlozono,
        rozpoczyna=p.rozpoczyna,
    )
    ob = policz(
        TERMIN_OSWIADCZENIA,
        dane,
        cechy=_cechy(k, p.wspolnik_id, p.pierwszy_przychod),
        na_dzien=p.pierwszy_przychod,
        przepisy=k.przepisy,
    )
    termin = _wartosc(ob, "termin")
    if isinstance(termin, date):
        zdanie = f"Oświadczenie trzeba złożyć do {termin:%d.%m.%Y}."
    else:
        zdanie = "Nie ustalono terminu oświadczenia."
    return _karta(k, ob, zdanie)


def zbycie_sprawdz(k: Kontekst, p: SprawdzZbycie) -> KartaWyniku:
    dane = DaneZbycia(
        rodzaj=p.rodzaj,
        grupa=p.grupa,
        przychod=p.przychod,
        wartosc_poczatkowa=p.wartosc_poczatkowa,
        wycofano=p.wycofano,
        nabyto=p.nabyto,
    )
    ob = policz(ZBYCIE, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    return _karta(k, ob, _zdanie_zbycia(_wartosc(ob, "sposob")))


def stawka_zastepcza_sprawdz(k: Kontekst, p: SprawdzStawkeZastepcza) -> KartaWyniku:
    dane = DaneZastepcza(
        punkty=tuple(pozycja.punkt for pozycja in p.punkty),
        ewidencja_dla_kazdego_rodzaju=p.ewidencja_dla_kazdego_rodzaju,
    )
    ob = policz(STAWKA_ZASTEPCZA, dane, cechy=_cechy(k, p.wspolnik_id, p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    zdanie = "Nie ustalono stawki zastępczej."
    stawka = _kwota(ob, "stawka")
    if stawka is not None:
        zdanie = f"Stawka zastępcza wynosi {wartosc_tekst(stawka.wartosc, stawka.jednostka)}."
    if _wartosc(ob, "kilka_stawek") is True:
        zdanie += " Przepis daje więcej niż jedną stawkę, więc przyjęto najwyższą."
    return _karta(k, ob, zdanie)


def wolny_zawod_sprawdz(k: Kontekst, p: SprawdzWolnyZawod) -> KartaWyniku:
    dane = DaneZawodu(zawod=p.zawod, zatrudnia_do_istoty_zawodu=p.zatrudnia_do_istoty_zawodu)
    ob = policz(WOLNY_ZAWOD, dane, cechy=_cechy(k, p.wspolnik_id, p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    if _wartosc(ob, "wolny_zawod") is True:
        zdanie = "Działalność jest wolnym zawodem."
    else:
        zdanie = "Działalność nie jest wolnym zawodem, więc wskazuje punkt 2 tabeli stawek."
    return _karta(k, ob, zdanie)


def zwolnienie_sprawdz(k: Kontekst, p: SprawdzZwolnienie) -> KartaWyniku:
    dane = DaneZwolnieniaArt10(kod=p.kod, przychod=p.przychod)
    ob = policz(ZWOLNIENIE_ART10, dane, cechy=_cechy(k, p.wspolnik_id, p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    zwolniony = _kwota(ob, "zwolniony")
    if zwolniony is None:
        zdanie = "Nie ustalono kwoty zwolnienia."
    else:
        zdanie = f"Zwolnienie z ryczałtu obejmuje {wartosc_tekst(zwolniony.wartosc, zwolniony.jednostka)}."
    return _karta(k, ob, zdanie)


def rzetelnosc_sprawdz(k: Kontekst, p: SprawdzRzetelnosc) -> KartaWyniku:
    przychod = usluga_odczyt.ewidencja(k, PokazEwidencje(okres=Okres.rok(p.dzien.year))).suma
    dane = DaneRzetelnosci(bledne_wpisy=p.bledne_wpisy, przychod_ewidencji=przychod)
    ob = policz(RZETELNOSC, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    if _wartosc(ob, "miesci_sie") is True:
        zdanie = "Błędy mieszczą się w dopuszczalnej granicy."
    else:
        # Przekroczenie granicy nie przesądza nierzetelności, bo przepis ma jeszcze inne warunki.
        zdanie = (
            "Błędy przekraczają dopuszczalną granicę. To nie przesądza nierzetelności, "
            "bo przepis ma jeszcze inne warunki."
        )
    return _karta(k, ob, zdanie)


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    # Reguły wzoru A i B dostają cechy wspólnika, gdy go wskazano. Bez wskazania liczą się cechy firmy,
    # a spółka cywilna odmawia wtedy kodem `ryczalt.u_wspolnika`.
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _kurs_prawa(k: Kontekst, p: SprawdzPrawo, poczatek: date) -> tuple[Decimal | None, date | None]:
    # Kurs jest potrzebny tylko tam, gdzie reguła go czyta: nie przy rozpoczęciu i nie przy karcie podatkowej.
    if p.rozpoczyna or p.karta_teraz:
        return None, None
    dzien = k.przepisy.termin("ryczalt.dzien_kursu_limitu", poczatek).dzien
    try:
        kurs = rdzen_kurs.kurs_nbp_dnia(k, "EUR", dzien)
    except Odmowa as blad:
        # Brak kursu nie jest błędem karty: reguła sama odmówi z `ryczalt.brak_kursu`. Kurs z innego dnia idzie dalej.
        if blad.kod == "rdzen.brak_kursu":
            return None, None
        raise
    return kurs.kurs, dzien


def _podpowiedz_przychodu(k: Kontekst, rok: int) -> PozycjaKarty:
    # Podpowiedź z poprzedniego roku nie wchodzi do reguły: to tylko pomoc przy wpisywaniu przychodu.
    suma = usluga_odczyt.ewidencja(k, PokazEwidencje(okres=Okres.rok(rok - 1))).suma
    return PozycjaKarty(
        nazwa=f"Przychód z ewidencji za {rok - 1} rok (podpowiedź)",
        wartosc=(
            f"{wartosc_tekst(suma, Jednostka.ZL)}, nie obejmuje części roku poza ryczałtem ani innych firm"
        ),
    )


def _prawo_z_ustalen(ob: Obliczenie) -> bool:
    # Reguła podaje łączne przysługiwanie, gdy nie ma rozbicia. Przy rozbiciu na działalność i spółkę
    # ryczałt przysługuje, gdy oba części mieszczą się w limicie.
    wprost = _wartosc(ob, "przysluguje")
    if isinstance(wprost, bool):
        return wprost
    czesci = [
        wartosc
        for wartosc in (_wartosc(ob, "samodzielnie_miesci_sie"), _wartosc(ob, "spolka_miesci_sie"))
        if isinstance(wartosc, bool)
    ]
    return all(czesci)


def _utrata_wspolnikow(k: Kontekst, dane: DaneUtraty) -> KartaWyniku:
    wspolnicy = tuple(
        wspolnik
        for wspolnik in k.firma.wspolnicy
        if wspolnik.okno.zawiera(dane.dzien) and wspolnik.opodatkowanie is Opodatkowanie.RYCZALT
    )
    if not wspolnicy:
        raise Odmowa(
            "ryczalt.u_wspolnika",
            "Spółka cywilna nie ma wspólnika na ryczałcie na ten dzień.",
            "Wskaż wspólnika na ryczałcie albo sprawdź formę spółki.",
        )
    pozycje: list[PozycjaKarty] = []
    for wspolnik in wspolnicy:
        try:
            ob = policz(
                UTRATA_RYCZALTU,
                dane,
                cechy=k.firma.cechy_wspolnika(wspolnik.id, dane.dzien),
                na_dzien=dane.dzien,
                przepisy=k.przepisy,
            )
        except Odmowa as blad:
            pozycje.append(PozycjaKarty(nazwa=wspolnik.nazwa, wartosc=blad.komunikat))
            continue
        pozycje.append(PozycjaKarty(nazwa=wspolnik.nazwa, wartosc=_zdanie_utraty(ob, dane.dzien)))
    return KartaWyniku(
        zdanie=f"Utrata ryczałtu sprawdzona u wspólników na ryczałcie: {len(wspolnicy)}.",
        pozycje=tuple(pozycje),
        zastrzezenie=tekst_zastrzezenia(k.przepisy.stan_prawny),
    )


def _zdanie_utraty(ob: Obliczenie, dzien: date) -> str:
    if _wartosc(ob, "przysluguje") is True:
        return "Ryczałt nadal przysługuje."
    return f"Ryczałt nie przysługuje od {dzien:%d.%m.%Y}."


def _zdanie_zbycia(sposob: date | bool | str | None) -> str:
    if isinstance(sposob, str) and sposob in _ZDANIA_ZBYCIA:
        return _ZDANIA_ZBYCIA[sposob]
    if isinstance(sposob, str):
        return f"Sposób rozliczenia zbycia: {sposob}."
    return "Sposób rozliczenia zbycia nie jest ustalony."


def _karta(k: Kontekst, ob: Obliczenie, zdanie: str, przed: tuple[PozycjaKarty, ...] = ()) -> KartaWyniku:
    # Pozycje idą z kwot i ustaleń reguły w kolejności powstania, a przed nimi stoją pozycje usługi.
    pozycje = (
        *przed,
        *(_pozycja_kwoty(kwota) for kwota in ob.kwoty),
        *(_pozycja_ustalenia(ustalenie) for ustalenie in ob.ustalenia),
    )
    return KartaWyniku(
        zdanie=zdanie,
        pozycje=pozycje,
        zastrzezenie=tekst_zastrzezenia(k.przepisy.stan_prawny),
    )


def _pozycja_kwoty(kwota: Kwota) -> PozycjaKarty:
    return PozycjaKarty(nazwa=kwota.nazwa, wartosc=wartosc_tekst(kwota.wartosc, kwota.jednostka))


def _pozycja_ustalenia(ustalenie: Ustalenie) -> PozycjaKarty:
    return PozycjaKarty(nazwa=ustalenie.nazwa, wartosc=_tekst_wartosci(ustalenie.wartosc))


def _tekst_wartosci(wartosc: date | bool | str) -> str:
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, date):
        return f"{wartosc:%d.%m.%Y}"
    return wartosc


def _wartosc(ob: Obliczenie, klucz: str) -> date | bool | str | None:
    for ustalenie in ob.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    return None


def _kwota(ob: Obliczenie, klucz: str) -> Kwota | None:
    for kwota in ob.kwoty:
        if kwota.klucz == klucz:
            return kwota
    return None
