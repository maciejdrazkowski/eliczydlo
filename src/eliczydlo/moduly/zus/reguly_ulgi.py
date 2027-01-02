"""Reguły ulgi na start, składek preferencyjnych i końca ulgi: granice okresu i odmowy z tabel ulg."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import DaneKoncaUlgi, DanePreferencji, DaneUlgiNaStart
from eliczydlo.moduly.zus.podstawy import PP_18_1, SUS_18A_1, SUS_18A_2_PKT1, SUS_18A_2_PKT2
from eliczydlo.moduly.zus.reguly_tytul import brak_odpowiedzi
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny od 1.01.2025, tak jak w pozostałych regułach składek właściciela.
OD = date(2025, 1, 1)

_KOD_BRAK_ZOO = "zus.ulga_tylko_dla_dzialalnosci"
_KOMUNIKAT_BRAK_ZOO = "Ulga przysługuje osobie fizycznej prowadzącej działalność gospodarczą, nie wspólnikowi spółki z o.o."
_CO_DALEJ_BRAK_ZOO = "Licz składki od pełnej podstawy."


def _brak_konca_poprzedniej() -> Odmowa:
    return Odmowa(
        "zus.brak_konca_poprzedniej",
        "Nie podano, kiedy skończyła się poprzednia działalność.",
        "Podaj dzień jej zakończenia albo zawieszenia.",
        pole="koniec_poprzedniej_dzialalnosci",
        przepisy=(PP_18_1,),
    )


def _ulga_nie_dla_tytulu(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "zus.ulga_nie_dla_tytulu",
        "Ta ulga dotyczy tylko osoby prowadzącej działalność.",
        "Licz składki od pełnej podstawy.",
        pole="okres_id",
        przepisy=przepisy,
    )


def _koniec(r: Rachunek, rodzaj: RodzajUlgi, liczona_od: date) -> date:
    # Koniec ulgi liczy jedna reguła `zus.koniec_ulgi`, więc każde miejsce wola ją przez wybór, a nie własnym rachunkiem.
    wynik = r.policz(WYBOR_KONIEC_ULGI, DaneKoncaUlgi(rodzaj_ulgi=rodzaj, liczona_od=liczona_od), na_dzien=liczona_od)
    wartosc = wynik.ustalenie("pierwszy_dzien_po").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Reguła końca ulgi nie zwróciła dnia to błąd programu.")
    return wartosc


def koniec_ulgi(r: Rachunek, d: DaneKoncaUlgi) -> Obliczenie:
    match d.rodzaj_ulgi:
        case RodzajUlgi.ULGA_NA_START:
            r.przesun(
                "pierwszy_dzien_po", "Pierwszy dzień po uldze", d.liczona_od,
                r.przepis("zus.ulga_na_start_okres"), (PP_18_1,),
            )
        case RodzajUlgi.PREFERENCYJNE:
            # Bieg składek preferencyjnych zaczyna się od pierwszego dnia miesiąca, w którym przypada objęcie.
            bieg = (
                d.liczona_od
                if d.liczona_od.day == 1
                else r.poczatek_nastepnego_miesiaca(
                    "bieg_preferencji", "Bieg preferencji od następnego miesiąca", d.liczona_od, (SUS_18A_1,),
                )
            )
            r.przesun(
                "pierwszy_dzien_po", "Pierwszy dzień po preferencjach", bieg,
                r.przepis("zus.preferencyjna_okres"), (SUS_18A_1,),
            )
        case RodzajUlgi.MZP:
            # Mały ZUS Plus ma limit miesięczny, a nie okno końca liczone tą regułą.
            raise ValueError("Mały ZUS Plus nie ma okna końca liczonego regułą zus.koniec_ulgi.")
        case _:
            assert_never(d.rodzaj_ulgi)
    return r.wynik()


def ulga_na_start(r: Rachunek, d: DaneUlgiNaStart) -> Obliczenie:
    if d.rodzaj is not RodzajTytulu.DZIALALNOSC:
        raise _ulga_nie_dla_tytulu((PP_18_1,))
    pierwsza = d.pierwsza_dzialalnosc
    byly = d.praca_dla_bylego_pracodawcy
    rolnik = d.ubezpieczenie_rolnicze_art_5a
    if pierwsza is None:
        raise brak_odpowiedzi("pierwsza_dzialalnosc")
    if byly is None:
        raise brak_odpowiedzi("praca_dla_bylego_pracodawcy")
    if rolnik is None:
        raise brak_odpowiedzi("ubezpieczenie_rolnicze_art_5a")
    # Przerwa liczy się tylko po poprzedniej działalności, więc pierwsza działalność jej nie wymaga.
    przerwa_wystarcza = True
    if not pierwsza:
        koniec_poprzedniej = d.koniec_poprzedniej_dzialalnosci
        if koniec_poprzedniej is None:
            raise _brak_konca_poprzedniej()
        minela = r.przesun(
            "przerwa_minela", "Koniec przerwy po poprzedniej działalności", koniec_poprzedniej,
            r.przepis("zus.ulga_na_start_przerwa"), (PP_18_1,),
        )
        # Dzień, w którym mija 60 miesięcy, jeszcze należy do przerwy, więc start musi być po nim.
        przerwa_wystarcza = r.porownaj_dni(
            "przerwa_wystarcza", "Przerwa minęła przed startem", d.poczatek_dzialalnosci, Relacja.WIEKSZE, minela,
            (PP_18_1,),
        )
    prawo = przerwa_wystarcza and not byly and not rolnik
    r.ustal(
        "prawo_do_ulgi", "Prawo do ulgi na start", prawo,
        "Przerwa minęła albo to pierwsza działalność, bez byłego pracodawcy i bez art. 5a.", (PP_18_1,),
    )
    if not prawo:
        # Bez ulgi obowiązek zaczyna się od podjęcia działalności.
        obowiazek_od = d.poczatek_dzialalnosci
    else:
        po_uldze = _koniec(r, RodzajUlgi.ULGA_NA_START, d.poczatek_dzialalnosci)
        r.ustal("po_uldze", "Pierwszy dzień po uldze", po_uldze, "Koniec ulgi liczony od podjęcia.", (PP_18_1,))
        # Odczyt ZUS liczy od pierwszego dnia miesiąca, w którym ZUS zaczyna liczyć ulgę: start w trakcie miesiąca od następnego.
        liczona_zus = (
            d.poczatek_dzialalnosci
            if d.poczatek_dzialalnosci.day == 1
            else r.poczatek_nastepnego_miesiaca(
                "poczatek_zus", "Pierwszy dzień miesiąca, od którego liczy ZUS", d.poczatek_dzialalnosci, (PP_18_1,),
            )
        )
        po_uldze_zus = _koniec(r, RodzajUlgi.ULGA_NA_START, liczona_zus)
        r.ustal(
            "po_uldze_wedlug_zus", "Pierwszy dzień po uldze według ZUS", po_uldze_zus,
            "Koniec ulgi liczony od pierwszego dnia miesiąca, od którego liczy ZUS.", (PP_18_1,),
        )
        if d.objecie_ubezpieczeniami_od is None:
            obowiazek_od = po_uldze
        else:
            objecie = d.objecie_ubezpieczeniami_od
            if objecie > po_uldze_zus:
                raise Odmowa(
                    "zus.objecie_po_uldze",
                    "Ubezpieczenia społeczne muszą zacząć się najpóźniej po zakończeniu ulgi na start.",
                    "Popraw dzień objęcia.",
                    pole="objecie_ubezpieczeniami_od",
                    przepisy=(PP_18_1,),
                )
            r.porownaj_dni(
                "odczyt_zus", "Objęcie późniejsze niż koniec ulgi liczony od podjęcia", objecie, Relacja.WIEKSZE,
                po_uldze, (PP_18_1,),
            )
            obowiazek_od = objecie
    r.ustal(
        "obowiazek_od", "Pierwszy dzień obowiązku", obowiazek_od, "Dzień, od którego ubezpieczenia obowiązują.",
        (PP_18_1,),
    )
    r.porownaj_dni(
        "obowiazek_spoleczny", "Ubezpieczenia społeczne w dniu", r.dzien, Relacja.NIE_MNIEJSZE, obowiazek_od,
        (PP_18_1,),
    )
    return r.wynik()


def prawo_do_preferencji(r: Rachunek, d: DanePreferencji) -> Obliczenie:
    if d.rodzaj is not RodzajTytulu.DZIALALNOSC:
        raise _ulga_nie_dla_tytulu((SUS_18A_1,))
    pierwsza = d.pierwsza_dzialalnosc
    byly = d.praca_dla_bylego_pracodawcy
    if pierwsza is None:
        raise brak_odpowiedzi("pierwsza_dzialalnosc")
    if byly is None:
        raise brak_odpowiedzi("praca_dla_bylego_pracodawcy")
    przerwa_wystarcza = True
    if not pierwsza:
        koniec_poprzedniej = d.koniec_poprzedniej_dzialalnosci
        if koniec_poprzedniej is None:
            raise _brak_konca_poprzedniej()
        # Przerwa w preferencjach liczy się w miesiącach kalendarzowych, więc bieg zaczyna się od następnego miesiąca.
        bieg = r.poczatek_nastepnego_miesiaca(
            "bieg_po_przerwie", "Pierwszy dzień miesiąca po końcu działalności", koniec_poprzedniej,
            (SUS_18A_2_PKT1,),
        )
        przerwa = r.przesun(
            "przerwa_kalendarzowa", "Koniec przerwy kalendarzowej", bieg, r.przepis("zus.preferencyjna_przerwa"),
            (SUS_18A_2_PKT1,),
        )
        przerwa_wystarcza = r.porownaj_dni(
            "przerwa_wystarcza", "Przerwa minęła przed startem", d.poczatek_dzialalnosci, Relacja.NIE_MNIEJSZE,
            przerwa, (SUS_18A_2_PKT1,),
        )
    po_okresie = _koniec(r, RodzajUlgi.PREFERENCYJNE, d.objecie_ubezpieczeniami_od)
    r.ustal(
        "po_okresie_preferencji", "Pierwszy dzień po preferencjach", po_okresie,
        "Koniec preferencji liczony od objęcia ubezpieczeniami.", (SUS_18A_1,),
    )
    w_okresie = r.porownaj_dni(
        "w_okresie_preferencji", "Dzień przed końcem preferencji", r.dzien, Relacja.MNIEJSZE, po_okresie,
        (SUS_18A_1,),
    )
    preferencja = przerwa_wystarcza and w_okresie and not byly and not d.inna_dzialalnosc_trwa
    r.ustal(
        "preferencja", "Prawo do składek preferencyjnych", preferencja,
        "Przerwa minęła albo to pierwsza działalność, w okresie preferencji, bez byłego pracodawcy "
        "i bez innej trwającej działalności.",
        (SUS_18A_1, SUS_18A_2_PKT1, SUS_18A_2_PKT2),
    )
    return r.wynik()


WYBOR_KONIEC_ULGI: Wybor[DaneKoncaUlgi] = Wybor(
    klucz="zus.koniec_ulgi",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=koniec_ulgi, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_BRAK_ZOO,
            komunikat=_KOMUNIKAT_BRAK_ZOO,
            co_dalej=_CO_DALEJ_BRAK_ZOO,
            okno=Okno(OD, None),
            przepisy=(PP_18_1,),
        ),
    ),
)

WYBOR_ULGA_NA_START: Wybor[DaneUlgiNaStart] = Wybor(
    klucz="zus.ulga_na_start",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=ulga_na_start, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_BRAK_ZOO,
            komunikat=_KOMUNIKAT_BRAK_ZOO,
            co_dalej=_CO_DALEJ_BRAK_ZOO,
            okno=Okno(OD, None),
            przepisy=(PP_18_1,),
        ),
    ),
)

WYBOR_PREFERENCJI: Wybor[DanePreferencji] = Wybor(
    klucz="zus.prawo_do_preferencji",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=prawo_do_preferencji, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_BRAK_ZOO,
            komunikat=_KOMUNIKAT_BRAK_ZOO,
            co_dalej=_CO_DALEJ_BRAK_ZOO,
            okno=Okno(OD, None),
            przepisy=(SUS_18A_1,),
        ),
    ),
)
