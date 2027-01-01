"""Reguły zaliczenia wpłaty i formy zapłaty: kolejność długów, podział wpłaty i dozwolona forma."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_zaliczenie import DaneFormyZaplaty, DaneZaliczenia, Dlug, KanalZaplaty, PodatekWplaty
from eliczydlo.moduly.ordynacja.podstawy import (
    OP_55_2,
    OP_61_1,
    OP_61_1A,
    OP_61_1B,
    OP_61_3_1,
    OP_62_1A,
    OP_62_6,
    OP_63_3,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.wplata_niedodatnia",
    "ordynacja.dlug_powtorzony",
    "ordynacja.kwota_ujemna",
)

# Wpłaty wskazane na te podatki idą tylko na długi tego podatku (art. 62 § 6).
_PODATKI_Z_ART_62_6: tuple[PodatekWplaty, ...] = (
    PodatekWplaty.VAT_IMPORT,
    PodatekWplaty.AKCYZA_IMPORT,
    PodatekWplaty.RYCZALT_ZAGRANICZNY,
)


def _sprawdz(d: DaneZaliczenia) -> None:
    if d.wplata <= 0:
        raise Odmowa(
            "ordynacja.wplata_niedodatnia",
            "Wpłata musi być większa od zera.",
            "Popraw kwotę albo wycofaj błędny wpis.",
            pole="wplata",
        )
    if d.koszty_upomnienia < 0:
        raise Odmowa(
            "ordynacja.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="koszty_upomnienia",
        )
    widziane: set[str] = set()
    for numer, dlug in enumerate(d.dlugi):
        if dlug.kwota < 0 or dlug.odsetki < 0:
            raise Odmowa(
                "ordynacja.kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Wpisz 0 albo więcej.",
                pole=f"dlugi.{numer}.kwota",
            )
        if dlug.id in widziane:
            raise Odmowa(
                "ordynacja.dlug_powtorzony",
                "Ten dług jest na liście dwa razy.",
                "Usuń powtórzony wiersz.",
                pole=f"dlugi.{numer}.id",
            )
        widziane.add(dlug.id)


def _termin(dlug: Dlug) -> date:
    return dlug.termin


def _kolejnosc(d: DaneZaliczenia) -> tuple[Dlug, ...]:
    # Zaległości idą przed zobowiązaniami (art. 62 § 1 zdanie drugie i pierwsze), a w każdej grupie wskazany podatek
    # pierwszy. Równe terminy zostają w kolejności z listy, bo sortowanie jest stabilne.
    wskazany = d.wskazany_podatek
    if wskazany in _PODATKI_Z_ART_62_6:
        return tuple(sorted((dlug for dlug in d.dlugi if dlug.podatek is wskazany), key=_termin))

    def klucz(dlug: Dlug) -> tuple[bool, date]:
        return (dlug.podatek is not wskazany, dlug.termin)

    zalegle = [dlug for dlug in d.dlugi if dlug.termin < d.dzien]
    zobowiazania = [dlug for dlug in d.dlugi if dlug.termin >= d.dzien]
    return (*sorted(zalegle, key=klucz), *sorted(zobowiazania, key=klucz))


def _splac(r: Rachunek, dlug: Dlug, zostalo: Kwota) -> tuple[Kwota, Kwota, Kwota]:
    # Wolna kwota pokrywa cały dług, albo dzieli się proporcjonalnie na należność i odsetki (art. 55 § 2).
    ident = dlug.id
    naleznosc = r.dana(f"naleznosc@{ident}", f"Należność {ident}", dlug.kwota, Jednostka.ZL)
    odsetki = r.dana(f"odsetki@{ident}", f"Odsetki {ident}", dlug.odsetki, Jednostka.ZL)
    calosc = r.suma(f"calosc@{ident}", f"Należność z odsetkami {ident}", naleznosc, odsetki, przepisy=(OP_55_2,))
    if r.porownaj(
        f"pokrywa@{ident}", "Wolna kwota pokrywa należność z odsetkami", calosc, Relacja.NIE_WIEKSZE, zostalo, (OP_55_2,)
    ):
        na_naleznosc = r.suma(f"na_naleznosc@{ident}", f"Na należność {ident}", naleznosc, przepisy=(OP_55_2,))
        na_odsetki = r.suma(f"na_odsetki@{ident}", f"Na odsetki {ident}", odsetki, przepisy=(OP_55_2,))
    else:
        czesc = r.proporcja(
            f"na_naleznosc_surowa@{ident}",
            "Część wolnej kwoty na należność przed zaokrągleniem",
            zostalo,
            naleznosc,
            calosc,
            (OP_55_2,),
        )
        # Art. 63 § 3 wyłącza zaokrąglenie do złotych dla części zaliczanej na zaległość, więc zostaje grosz od połowy.
        na_naleznosc = r.zaokraglij(
            f"na_naleznosc@{ident}",
            "Część należności zaokrąglona do grosza",
            czesc,
            Zaokraglenie.GROSZ_OD_POLOWY,
            (OP_63_3,),
        )
        # Odsetki dostają resztę, żeby wpłata nie zostawiła grosza poza długiem.
        na_odsetki = r.roznica(
            f"na_odsetki@{ident}", "Odsetki z reszty wpłaty", zostalo, na_naleznosc, przepisy=(OP_55_2,)
        )
    po_dlugu = r.roznica(
        f"zostalo@{ident}", "Wolna kwota po tym długu", zostalo, na_naleznosc, na_odsetki, przepisy=(OP_55_2,)
    )
    return na_naleznosc, na_odsetki, po_dlugu


def _zero_dlugu(r: Rachunek, dlug: Dlug) -> tuple[Kwota, Kwota]:
    # Dług na innym podatku niż wskazany w wpłacie nie dostaje nic, więc jego kwoty są zerem z podstawą z art. 62 § 6.
    ident = dlug.id
    na_naleznosc = r.zero(
        f"na_naleznosc@{ident}", f"Należność {ident} bez zaliczenia", "wpłata nie idzie na ten podatek", (OP_62_6,)
    )
    na_odsetki = r.zero(
        f"na_odsetki@{ident}", f"Odsetki {ident} bez zaliczenia", "wpłata nie idzie na ten podatek", (OP_62_6,)
    )
    return na_naleznosc, na_odsetki


def zaliczenie_wplaty(r: Rachunek, d: DaneZaliczenia) -> Obliczenie:
    _sprawdz(d)
    wplata = r.dana("wplata", "Wpłata", d.wplata, Jednostka.ZL)
    koszty = r.dana("koszty_upomnienia", "Koszty doręczonego upomnienia", d.koszty_upomnienia, Jednostka.ZL)
    # Koszty upomnienia idą pierwsze (art. 62 § 1a).
    na_koszty = r.mniejsza("na_koszty", "Koszty upomnienia z wpłaty", koszty, wplata, przepisy=(OP_62_1A,))
    zostalo = r.roznica("zostalo_po_kosztach", "Wpłata po kosztach upomnienia", wplata, na_koszty, przepisy=(OP_62_1A,))
    rozdzial: dict[str, tuple[Kwota, Kwota]] = {}
    for dlug in _kolejnosc(d):
        na_naleznosc, na_odsetki, zostalo = _splac(r, dlug, zostalo)
        rozdzial[dlug.id] = (na_naleznosc, na_odsetki)
    for dlug in d.dlugi:
        if dlug.id not in rozdzial:
            rozdzial[dlug.id] = _zero_dlugu(r, dlug)
    nadwyzka = r.roznica("nadwyzka", "Nadwyżka ponad długi", zostalo)
    wyniki: list[Kwota] = [na_koszty, nadwyzka]
    for dlug in d.dlugi:
        wyniki.extend(rozdzial[dlug.id])
    return r.wynik(*wyniki)


def forma_przy_ksiegach(r: Rachunek, d: DaneFormyZaplaty) -> Obliczenie:
    if not d.zwiazany_z_dzialalnoscia:
        # Art. 61 § 3 pkt 1 wyłącza obowiązek formy, więc każda forma jest dozwolona.
        r.ustal(
            "dozwolona", "Forma zapłaty dozwolona", True, "Podatek niezwiązany z działalnością, każda forma.", (OP_61_3_1,)
        )
        return r.wynik()
    match d.kanal:
        case KanalZaplaty.PRZELEW | KanalZaplaty.INSTRUMENT_E_URZAD:
            dozwolona = True
            opis = "Przelew albo instrument płatniczy przez konto w e-Urzędzie Skarbowym."
            podstawy = (OP_61_1,)
        case KanalZaplaty.INSTRUMENT_POZA_E_URZEDEM:
            dozwolona = False
            opis = "Instrument płatniczy poza e-Urzędem nie jest dozwolony dla podatku związanego z działalnością."
            podstawy = (OP_61_1,)
        case KanalZaplaty.GOTOWKA:
            if d.oplata_skarbowa:
                dozwolona = True
                opis = "Gotówka na opłatę skarbową."
                podstawy = (OP_61_1A,)
            elif d.mikroprzedsiebiorca:
                dozwolona = True
                opis = "Gotówka dla mikroprzedsiębiorcy."
                podstawy = (OP_61_1B,)
            else:
                dozwolona = False
                opis = "Gotówka dla podatku związanego z działalnością tylko dla mikro albo opłaty skarbowej."
                podstawy = (OP_61_1B,)
        case _:
            assert_never(d.kanal)
    r.ustal("dozwolona", "Forma zapłaty dozwolona", dozwolona, opis, podstawy)
    return r.wynik()


def forma_dowolna(r: Rachunek, d: DaneFormyZaplaty) -> Obliczenie:
    # Ewidencja ryczałtu nie jest księgą rachunkową ani KPiR, więc art. 61 § 1 jej nie obejmuje.
    r.ustal(
        "dozwolona", "Forma zapłaty dozwolona", True, "Ryczałt z ewidencji nie ma ograniczenia formy zapłaty.", (OP_61_1,)
    )
    return r.wynik()


ZALICZENIE_WPLATY = Wybor(
    klucz="ordynacja.zaliczenie_wplaty",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zaliczenie_wplaty, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

FORMA_ZAPLATY = Wybor(
    klucz="ordynacja.forma_zaplaty",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            regula=forma_przy_ksiegach,
            okno=Okno(OD, None),
        ),
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=forma_dowolna, okno=Okno(OD, None)),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (ZALICZENIE_WPLATY, FORMA_ZAPLATY)
