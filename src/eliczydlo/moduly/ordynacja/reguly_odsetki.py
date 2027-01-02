"""Reguła odsetek za zwłokę: stawka z odcinków, próg trzykrotności opłaty i zaokrąglenie do złotych."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_odsetki import DaneOdsetek, RodzajStawki
from eliczydlo.moduly.ordynacja.podstawy import (
    ODS_2_1,
    ODS_2A_1,
    ODS_2B_1,
    OP_53_1,
    OP_53_2,
    OP_53_4,
    OP_54_1_5,
    OP_55_2,
    OP_56A_1,
    OP_56B,
    OP_56C,
    OP_63_1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Ordynacja ma dane od 17.12.2024, bo tekst DU/2025/111 obejmuje zmiany ogłoszone przed tą datą.
OD = date(2024, 12, 17)

KODY_ODMOW: tuple[str, ...] = ("ordynacja.kwota_ujemna",)


def _udzial(r: Rachunek, rodzaj: RodzajStawki) -> Kwota | None:
    # Udział czyta się raz na rachunek, bo drugi odczyt tego samego faktu wymagałby `jako`.
    match rodzaj:
        case RodzajStawki.PODSTAWOWA:
            return None
        case RodzajStawki.OBNIZONA:
            return r.przepis("ordynacja.stawka_obnizona_udzial")
        case RodzajStawki.PODWYZSZONA:
            return r.przepis("ordynacja.stawka_podwyzszona_udzial")
        case _:
            assert_never(rodzaj)


def _podstawa_stawki(rodzaj: RodzajStawki) -> tuple[Podstawa, ...]:
    match rodzaj:
        case RodzajStawki.PODSTAWOWA:
            return ()
        case RodzajStawki.OBNIZONA:
            return (OP_56A_1,)
        case RodzajStawki.PODWYZSZONA:
            return (OP_56B,)
        case _:
            assert_never(rodzaj)


def _podstawa_licznika(rodzaj: RodzajStawki) -> tuple[Podstawa, ...]:
    match rodzaj:
        case RodzajStawki.PODSTAWOWA:
            return (ODS_2_1,)
        case RodzajStawki.OBNIZONA:
            return (ODS_2A_1,)
        case RodzajStawki.PODWYZSZONA:
            return (ODS_2B_1,)
        case _:
            assert_never(rodzaj)


def kwota_za_dni(r: Rachunek, kwota: Kwota, okresy: tuple[Okres, ...], rodzaj: RodzajStawki) -> Kwota:
    """Odsetki za dni z okresów, przed progiem i zaokrągleniem. Tę samą funkcję używa N11-1-4."""
    udzial = _udzial(r, rodzaj)
    licznik: list[Kwota] = []
    for okres in okresy:
        # Każdy odcinek ma swoją stawkę, więc wzór liczy się osobno i dopiero suma składa odsetki.
        for odcinek in r.odcinki("rdzen.stawka_odsetek_zwloki", okres):
            dzien = odcinek.okres.od.isoformat()
            # Nowa stawka działa od dnia zmiany stopy lombardowej (art. 56c), więc odcinek,
            # który zaczyna się po początku okresu, ma ten przepis.
            zmiana = odcinek.okres.od != okres.od
            stawka = (
                odcinek.wartosc
                if udzial is None
                else r.iloczyn(
                    f"stawka@{dzien}", "Stawka odsetek po uwzględnieniu udziału", odcinek.wartosc, udzial,
                    przepisy=_podstawa_stawki(rodzaj),
                )
            )
            dni = r.dni(f"dni@{dzien}", "Dni odcinka", odcinek.okres)
            licznik.append(
                r.iloczyn(
                    f"licznik@{dzien}", "Kwota, stawka i dni odcinka", kwota, stawka, dni,
                    przepisy=(*_podstawa_licznika(rodzaj), OP_56C) if zmiana else _podstawa_licznika(rodzaj),
                )
            )
    suma = r.suma("licznik", "Suma odcinków", *licznik, przepisy=(ODS_2_1,))
    # Jedno dzielenie na końcu, bo dzielenie po każdym odcinku zmienia ostatnią cyfrę przy progu.
    dni_roku = r.przepis("rdzen.dni_roku_odsetek")
    return r.iloraz("odsetki_okresu", "Odsetki za dni w okresach", suma, dni_roku, przepisy=(ODS_2_1,))


def odsetki_za_zwloke(r: Rachunek, d: DaneOdsetek) -> Obliczenie:
    if d.kwota < 0 or d.surowe_wczesniej < 0 or d.odsetki_wczesniej < 0:
        raise Odmowa(
            "ordynacja.kwota_ujemna",
            "Kwota zaległości nie może być ujemna.",
            "Wpisz kwotę, której nie zapłacono w terminie.",
        )
    kwota = r.dana("kwota", "Zaległość bez odsetek", d.kwota, Jednostka.ZL)
    surowe_wczesniej = r.dana(
        "surowe_wczesniej", "Odsetki z wcześniejszych wpłat przed zaokrągleniem", d.surowe_wczesniej, Jednostka.ZL,
    )
    odsetki_wczesniej = r.dana(
        "odsetki_wczesniej", "Odsetki pokryte wcześniejszymi wpłatami", d.odsetki_wczesniej, Jednostka.ZL,
    )
    if not d.okresy and d.surowe_wczesniej == 0:
        powod = "nie ma dni, za które nalicza się odsetki"
        surowe = r.zero("odsetki_surowe", "Odsetki przed zaokrągleniem", powod, (OP_53_4,), (kwota,))
        naliczone = r.zero("odsetki_naliczone", "Odsetki naliczone", powod, (OP_53_4,), (surowe,))
        odsetki = r.zero("odsetki", "Odsetki do zapłaty", powod, (OP_53_4,), (naliczone,))
        return r.wynik(surowe, naliczone, odsetki)

    odsetki_okresu = kwota_za_dni(r, kwota, d.okresy, d.rodzaj)
    # Okresy zaczynają się dniem po terminie, a ten dzień wyznacza art. 53 § 4, więc suma odsetek go cytuje.
    surowe = r.suma(
        "odsetki_surowe", "Odsetki przed zaokrągleniem", odsetki_okresu, surowe_wczesniej,
        przepisy=(OP_53_1, OP_53_2, OP_53_4),
    )

    # Próg liczy się od kwoty przed zaokrągleniem (art. 54 § 1 pkt 5), a zaokrąglenie dopiero przy naliczeniu.
    oplata = r.przepis("ordynacja.oplata_za_polecenie")
    krotnosc = r.przepis("ordynacja.odsetki_krotnosc_oplaty")
    prog = r.iloczyn("prog", "Próg: trzykrotność opłaty za polecenie", oplata, krotnosc, przepisy=(OP_54_1_5,))
    if r.porownaj("w_progu", "Odsetki nie przekraczają progu", surowe, Relacja.NIE_WIEKSZE, prog, (OP_54_1_5,)):
        powod = "odsetki w progu, nie nalicza się"
        naliczone = r.zero("odsetki_naliczone", "Odsetki naliczone", powod, (OP_54_1_5,), (surowe, prog))
        odsetki = r.zero("odsetki", "Odsetki do zapłaty", powod, (OP_54_1_5,), (surowe, prog))
        return r.wynik(surowe, naliczone, odsetki)

    naliczone = r.zaokraglij(
        "odsetki_naliczone", "Odsetki zaokrąglone do złotych", surowe, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    po_wplatach = r.roznica(
        "odsetki_po_wplatach", "Odsetki naliczone minus pokryte wcześniej", naliczone, odsetki_wczesniej,
    )
    zero = r.zero("zero", "Zero", "brak nadwyżki ponad wcześniejsze wpłaty", (OP_55_2,), (po_wplatach,))
    odsetki = r.wieksza("odsetki", "Odsetki do zapłaty, nie mniej niż zero", po_wplatach, zero)
    return r.wynik(surowe, naliczone, odsetki)


ODSETKI = Wybor(
    klucz="ordynacja.odsetki_za_zwloke",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=odsetki_za_zwloke, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (ODSETKI,)
