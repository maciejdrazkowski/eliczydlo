"""Reguły ekwiwalentu za niewykorzystany urlop i terminów wypłaty: rozporządzenie o urlopach (DU/1997/14), KP art. 85 i 171."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_ekwiwalent import (
    DaneEkwiwalentu,
    DaneTerminuEkwiwalentu,
    DaneTerminuWyplaty,
    SkladnikiZmienne,
)
from eliczydlo.moduly.place.podstawy import (
    KP_171_4,
    URL_15,
    URL_16_1,
    URL_16_2,
    URL_17_1,
    URL_18,
    URL_19_2,
    URL_19_3,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Przepisy o ekwiwalencie i o terminach czytane z dane/place.toml obowiązują od tych dat.
OD_EKWIWALENT = date(2026, 8, 27)
OD_WYPLATA = date(2025, 2, 7)

KLUCZ_EKWIWALENT = "ekwiwalent"
KLUCZ_PODSTAWA = "podstawa_miesieczna"
KLUCZ_WSPOLCZYNNIK = "wspolczynnik"
KLUCZ_NORMA = "norma_dobowa"
KLUCZ_TERMIN = "termin"
KLUCZ_TERMIN_WYPLATY_DNIA = "place.wynagrodzenie_termin_wyplaty_dnia"

_DOBA = 24


def _sprawdz_skladnik(s: SkladnikiZmienne, pole: str) -> None:
    # Bez wypłaconej kwoty nie ma czego przeliczać, więc dni sprawdza się tylko przy kwocie.
    if s.wyplacono == 0:
        return
    if not 0 < s.dni_pracy <= s.dni_obowiazujace:
        raise Odmowa(
            "place.dni_pracy_bledne",
            "Dni pracy muszą być większe od zera i nie większe niż obowiązujące, gdy podano wypłacone składniki.",
            "Popraw dni.",
            pole=f"{pole}.dni_pracy",
        )


def _skladnik(
    r: Rachunek,
    nazwa: str,
    klucz: str,
    s: SkladnikiZmienne,
    miesiace_klucz: str,
    podstawy: tuple[Podstawa, ...],
) -> Kwota:
    wyplacono = r.dana(f"{klucz}.wyplacono", f"{nazwa}, wypłacono", s.wyplacono, Jednostka.ZL)
    if s.wyplacono != 0 and s.dni_pracy < s.dni_obowiazujace:
        # Kwota za krótszy okres przelicza się na cały, bo w tym czasie pracownik zarabiał przez cały okres.
        dni_pracy = r.dana(f"{klucz}.dni_pracy", f"{nazwa}, dni pracy", Decimal(s.dni_pracy), Jednostka.DNI)
        dni_obowiazujace = r.dana(
            f"{klucz}.dni_obowiazujace", f"{nazwa}, dni obowiązujące", Decimal(s.dni_obowiazujace), Jednostka.DNI
        )
        wyplacono = r.proporcja(
            f"{klucz}.przeliczono", f"{nazwa}, przeliczone na cały okres", wyplacono, dni_obowiazujace, dni_pracy,
            podstawy,
        )
    miesiace = r.przepis(miesiace_klucz)
    return r.iloraz(f"{klucz}.miesieczny", f"{nazwa}, za miesiąc", wyplacono, miesiace, podstawy)


def _ekwiwalent_urlopu(r: Rachunek, d: DaneEkwiwalentu) -> Obliczenie:
    if d.godziny <= 0:
        raise Odmowa(
            "place.ekwiwalent_godziny",
            "Liczba godzin urlopu musi być większa od zera.",
            "Wpisz godziny niewykorzystanego urlopu.",
            pole="godziny",
        )
    if not 0 < d.norma_dobowa <= _DOBA:
        raise Odmowa(
            "place.norma_dobowa_bledna",
            "Dobowa norma czasu pracy musi być od więcej niż 0 do 24 godzin.",
            "Popraw normę w umowie.",
            pole="norma_dobowa",
        )
    _sprawdz_skladnik(d.zmienne, "zmienne")
    _sprawdz_skladnik(d.dluzsze, "dluzsze")

    stale = r.dana("stale", "Składniki stałe za miesiąc nabycia prawa", d.stale, Jednostka.ZL)
    zmienne = _skladnik(
        r, "Składniki zmienne z trzech miesięcy", "zmienne", d.zmienne, "place.ekwiwalent_miesiace_zmienne",
        (URL_16_1, URL_16_2),
    )
    dluzsze = _skladnik(
        r, "Składniki za okresy dłuższe", "dluzsze", d.dluzsze, "place.ekwiwalent_miesiace_dluzsze", (URL_17_1, URL_16_2),
    )
    podstawa = r.suma(KLUCZ_PODSTAWA, "Podstawa miesięczna ekwiwalentu", stale, zmienne, dluzsze, przepisy=(URL_15, URL_16_1, URL_17_1))

    dni_roku = r.dana("dni_roku", "Dni w roku", Decimal(d.dni_roku), Jednostka.DNI)
    niedziele = r.dana("niedziele", "Niedziele w roku", Decimal(d.niedziele), Jednostka.DNI)
    swieta = r.dana("swieta", "Święta poza niedzielami", Decimal(d.swieta), Jednostka.DNI)
    wolne = r.dana("dni_wolne", "Dni wolne z rozkładu", Decimal(d.dni_wolne_z_rozkladu), Jednostka.DNI)
    do_pracy = r.roznica("dni_do_pracy", "Dni do pracy w roku", dni_roku, niedziele, swieta, wolne, przepisy=(URL_19_2,))
    miesiace_roku = r.przepis("place.ekwiwalent_miesiace_roku")
    etat = r.iloraz(
        "etat",
        "Wymiar etatu",
        r.dana("etat_licznik", "Wymiar etatu, licznik", Decimal(d.etat_licznik), Jednostka.SZTUKI),
        r.dana("etat_mianownik", "Wymiar etatu, mianownik", Decimal(d.etat_mianownik), Jednostka.SZTUKI),
        (URL_19_3,),
    )
    # Dni pracy mnoży się przez etat i dopiero wtedy dzieli przez 12. Ułamek dnia zostaje jako ułamek, bo
    # liczba dni w jednostce DNI musi być całkowita.
    dni_etatu = r.iloczyn("dni_etatu", "Dni pracy przy wymiarze etatu", etat, do_pracy, przepisy=(URL_19_2, URL_19_3))
    wspolczynnik = r.iloraz(KLUCZ_WSPOLCZYNNIK, "Współczynnik ekwiwalentu", dni_etatu, miesiace_roku, (URL_19_2,))

    za_dzien = r.iloraz("za_dzien", "Ekwiwalent za jeden dzień", podstawa, wspolczynnik, (URL_18,))
    norma = r.dana(KLUCZ_NORMA, "Norma dobowa z umowy", d.norma_dobowa, Jednostka.GODZINY)
    za_godzine = r.iloraz("za_godzine", "Ekwiwalent za godzinę", za_dzien, norma, (URL_18,))
    godziny = r.dana("godziny", "Godziny niewykorzystanego urlopu", d.godziny, Jednostka.GODZINY)
    surowy = r.iloczyn("ekwiwalent_surowy", "Ekwiwalent przed zaokrągleniem", za_godzine, godziny, przepisy=(URL_18,))
    ekwiwalent = r.zaokraglij(KLUCZ_EKWIWALENT, "Ekwiwalent za urlop", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (URL_18,))
    return r.wynik(ekwiwalent)


def _termin_ekwiwalentu(r: Rachunek, d: DaneTerminuEkwiwalentu) -> Obliczenie:
    if d.dzien_wyplaty_firmy is not None and d.dzien_wyplaty_firmy >= d.ustanie:
        r.ustal(
            KLUCZ_TERMIN,
            "Termin ekwiwalentu",
            d.dzien_wyplaty_firmy,
            "Dzień wypłaty firmy, bo przypada po ustaniu stosunku pracy.",
            (KP_171_4,),
        )
    else:
        # Bez dnia wypłaty po ustaniu termin to dziesięć dni od ustania, bo to wcześniejszy z możliwych terminów.
        termin = r.termin("place.termin_ekwiwalentu_po_ustaniu", d.ustanie)
        r.ustal(
            KLUCZ_TERMIN,
            "Termin ekwiwalentu",
            termin.dzien,
            "Dziesięć dni od ustania stosunku pracy.",
            termin.podstawy,
        )
    return r.wynik()


def _termin_wyplaty(r: Rachunek, _: DaneTerminuWyplaty) -> Obliczenie:
    r.termin(KLUCZ_TERMIN_WYPLATY_DNIA, r.dzien)
    return r.wynik()


WYBOR_EKWIWALENTU: Wybor[DaneEkwiwalentu] = Wybor(
    klucz="place.ekwiwalent_urlopu",
    od=OD_EKWIWALENT,
    wiersze=(Wiersz(gdy=Gdy(), regula=_ekwiwalent_urlopu, okno=Okno(OD_EKWIWALENT, None)),),
)

WYBOR_TERMIN_EKWIWALENTU: Wybor[DaneTerminuEkwiwalentu] = Wybor(
    klucz="place.termin_ekwiwalentu",
    od=OD_EKWIWALENT,
    wiersze=(Wiersz(gdy=Gdy(), regula=_termin_ekwiwalentu, okno=Okno(OD_EKWIWALENT, None)),),
)

WYBOR_TERMIN_WYPLATY: Wybor[DaneTerminuWyplaty] = Wybor(
    klucz="place.termin_wyplaty",
    od=OD_WYPLATA,
    wiersze=(Wiersz(gdy=Gdy(), regula=_termin_wyplaty, okno=Okno(OD_WYPLATA, None)),),
)
