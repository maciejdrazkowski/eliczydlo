"""Reguły kursu do VAT: dzień i źródło kursu przy przeliczeniu (art. 31a i 31b) oraz zmiana zasady kursu.

Zmiana zasady wiąże się według art. 31a ust. 2b i 2c.

Dzień kursu liczy się od dnia obowiązku, chyba że ustawa wskazuje inny dzień: przychód, fakturę korygującą albo
dzień pierwotnego wpisu. Pierwszy pasujący punkt kończy regułę.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.vat.dane_kurs import DaneKursu, DaneZmianyZasady, ZasadaKursu, ZmianaPodstawy
from eliczydlo.moduly.vat.podstawy import (
    OD_D1,
    VAT_31A_1,
    VAT_31A_2,
    VAT_31A_2A,
    VAT_31A_2B,
    VAT_31A_2C,
    VAT_31A_2D,
    VAT_31A_4,
    VAT_31B_1,
    VAT_31B_2,
    VAT_31B_3,
    VAT_31B_4,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.kurs_celny",
    "vat.kurs_opustu_brak",
    "vat.kurs_brak_pierwotnego",
    "vat.kurs_brak_przychodu",
    "vat.kurs_brak_faktury",
    "vat.kurs_zasada_wiaze",
    "vat.kurs_zasada_bez_zmiany",
)


def _dzien_tekst(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w przepisach i w innych komunikatach programu.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _kurs_celny() -> Odmowa:
    return Odmowa(
        kod="vat.kurs_celny",
        komunikat="Program nie zna kursów celnych.",
        co_dalej="Przelicz kwotę kursem celnym i wpisz ją w złotych albo wybierz zwykły kurs.",
        pole="kurs_celny_wybrany",
        przepisy=(VAT_31A_4,),
    )


def _kurs_opustu_brak() -> Odmowa:
    return Odmowa(
        kod="vat.kurs_opustu_brak",
        komunikat="Nie wybrano kursu dla opustu.",
        co_dalej="Wybierz kurs NBP albo EBC.",
        pole="kurs_opustu",
        przepisy=(VAT_31B_2, VAT_31B_3),
    )


def _brak_pierwotnego() -> Odmowa:
    return Odmowa(
        kod="vat.kurs_brak_pierwotnego",
        komunikat="Nie znamy kursu z pierwotnej faktury.",
        co_dalej="Wpisz kurs z pierwotnej faktury.",
        pole="pierwotny_dzien",
        przepisy=(VAT_31B_1,),
    )


def _brak_przychodu() -> Odmowa:
    # Bez dnia przychodu nie wiadomo, czy kurs jest z podatku dochodowego, więc odmowa jest lepsza niż zgadywanie.
    return Odmowa(
        kod="vat.kurs_brak_przychodu",
        komunikat="Nie znamy dnia przychodu z podatku dochodowego.",
        co_dalej="Wybierz zasady przeliczania przychodu w podatku dochodowym, żeby program znał dzień przychodu.",
        pole="przychod",
        przepisy=(VAT_31A_2A,),
    )


def _brak_faktury() -> Odmowa:
    return Odmowa(
        kod="vat.kurs_brak_faktury",
        komunikat="Opust wymaga faktury, z której liczy się kurs.",
        co_dalej="Wpisz dzień wystawienia faktury z opustem.",
        pole="faktura",
        przepisy=(VAT_31B_2, VAT_31B_3),
    )


def _zasada_wiaze(najwczesniej: date) -> Odmowa:
    return Odmowa(
        kod="vat.kurs_zasada_wiaze",
        komunikat="Wybraną zasadę kursu trzeba stosować co najmniej 12 miesięcy.",
        co_dalej=f"Zmień zasadę od dnia {_dzien_tekst(najwczesniej)}.",
        pole="wniosek",
        przepisy=(VAT_31A_2B, VAT_31A_2C),
    )


def _bez_zmiany() -> Odmowa:
    # Ponowny zapis tej samej zasady nie zaczyna nowego okresu, ale zerowałby licznik z art. 31a ust. 2b.
    return Odmowa(
        kod="vat.kurs_zasada_bez_zmiany",
        komunikat="Ta zasada kursu już obowiązuje, więc zmiana nie ma skutku.",
        co_dalej="Zostaw obecną zasadę albo wybierz inną, różną od obecnej.",
        pole="nowa",
        przepisy=(VAT_31A_2B,),
    )


def _wynik(r: Rachunek, dzien: date, zasada: ZasadaKursu, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal(
        "dzien_odniesienia", "Dzień, przed którym szuka się kursu", dzien,
        "Kurs szuka się przed tym dniem, według zasady kursu.", podstawy,
    )
    r.ustal(
        "zasada_kursu", "Źródło kursu", zasada.name,
        "Źródłem kursu jest zasada przeliczania, którą wskazuje przepis.", podstawy,
    )
    return r.wynik()


def _dochodowa(r: Rachunek, d: DaneKursu) -> Obliczenie:
    if d.przychod is None:
        raise _brak_przychodu()
    podstawy = (VAT_31A_2A,) if d.zmiana is ZmianaPodstawy.BRAK else (VAT_31A_2A, VAT_31B_4)
    return _wynik(r, d.przychod, ZasadaKursu.PODATEK_DOCHODOWY, podstawy)


def _opust_z_korekty(r: Rachunek, d: DaneKursu, dzien: date | None, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    # Opust z faktury korygującej bierze kurs wybrany przy korekcie, więc bez wyboru nie ma z czego liczyć.
    if d.kurs_opustu is None or d.kurs_opustu is ZasadaKursu.PODATEK_DOCHODOWY:
        raise _kurs_opustu_brak()
    if dzien is None:
        raise _brak_faktury()
    return _wynik(r, dzien, d.kurs_opustu, podstawy)


def _pierwotny(r: Rachunek, d: DaneKursu) -> Obliczenie:
    if d.pierwotny_dzien is None or d.pierwotna_zasada is None:
        raise _brak_pierwotnego()
    # Transakcja nieprzeliczana w podatku dochodowym wraca do zasad ogólnych, art. 31b ust. 4 zdanie drugie.
    podstawy = (
        (VAT_31B_1, VAT_31B_4) if d.zasada is ZasadaKursu.PODATEK_DOCHODOWY else (VAT_31B_1,)
    )
    return _wynik(r, d.pierwotny_dzien, d.pierwotna_zasada, podstawy)


def _faktura_przed_obowiazkiem(r: Rachunek, d: DaneKursu) -> Obliczenie:
    if d.faktura is not None and r.porownaj_dni(
        "faktura_przed_obowiazkiem", "Faktura wystawiona przed obowiązkiem", d.faktura, Relacja.MNIEJSZE,
        d.obowiazek, (VAT_31A_2,),
    ):
        dzien = d.faktura
        podstawa = VAT_31A_2
    else:
        dzien = d.obowiazek
        podstawa = VAT_31A_1
    # Przy zasadzie z podatku dochodowego transakcja nieprzeliczana tą zasadą ma kurs z NBP, art. 31a ust. 2d.
    if d.zasada is ZasadaKursu.PODATEK_DOCHODOWY:
        return _wynik(r, dzien, ZasadaKursu.NBP, (podstawa, VAT_31A_2D))
    return _wynik(r, dzien, d.zasada, (podstawa,))


def kurs_dzien(r: Rachunek, d: DaneKursu) -> Obliczenie:
    if d.kurs_celny_wybrany:
        raise _kurs_celny()
    if d.zmiana is ZmianaPodstawy.OPUST_NABYCIE and d.kurs_z_korekty:
        return _opust_z_korekty(r, d, d.faktura, (VAT_31B_3,))
    if d.zasada is ZasadaKursu.PODATEK_DOCHODOWY and d.transakcja_w_dochodowym:
        return _dochodowa(r, d)
    if d.zmiana is ZmianaPodstawy.ZMIANA or (d.zmiana is not ZmianaPodstawy.BRAK and not d.kurs_z_korekty):
        return _pierwotny(r, d)
    if d.zmiana is ZmianaPodstawy.OPUST_ZBIORCZY and d.kurs_z_korekty:
        return _opust_z_korekty(r, d, d.faktura, (VAT_31B_2,))
    return _faktura_przed_obowiazkiem(r, d)


def _najwczesniejsza(r: Rachunek, od: date, podstawy: tuple[Podstawa, ...]) -> date:
    # Od pierwszego dnia miesiąca `od` liczy się co najmniej tyle miesięcy, ile podaje przepis.
    minimum = r.przepis("vat.kurs_zasada_minimum")
    return r.przesun("najwczesniejsza_zmiana", "Najwcześniejsza zmiana zasady", od, minimum, podstawy)


def _pierwszy_dzien_miesiaca(dzien: date) -> date:
    return date(dzien.year, dzien.month, 1)


def _pierwszy_dzien_nastepnego(dzien: date) -> date:
    return date(dzien.year + dzien.month // 12, dzien.month % 12 + 1, 1)


def zmiana_zasady(r: Rachunek, d: DaneZmianyZasady) -> Obliczenie:
    if d.nowa is d.obecna:
        raise _bez_zmiany()
    if d.nowa is ZasadaKursu.PODATEK_DOCHODOWY:
        # Wybór zasad dochodowych, art. 31a ust. 2a; wiąże 12 miesięcy od miesiąca wyboru, ust. 2b.
        # Ustawa liczy okres od miesiąca wyboru i nie podaje dnia skutku, więc wybór działa od początku tego miesiąca.
        obowiazuje_od = _pierwszy_dzien_miesiaca(d.wniosek)
        r.ustal(
            "obowiazuje_od", "Zasada obowiązuje od", obowiazuje_od,
            "Zasada obowiązuje od pierwszego dnia miesiąca wyboru.", (VAT_31A_2A, VAT_31A_2B),
        )
        # Po rezygnacji zasada NBP albo EBC wiąże 12 miesięcy od miesiąca następującego po rezygnacji, ust. 2c.
        # Liczą się od pierwszego dnia po ostatniej zasadzie dochodowej, a nie od obecnej zasady NBP albo EBC,
        # bo zmiana między NBP a EBC nie zaczyna nowego okresu wiążącego.
        najwczesniejsza = (
            _najwczesniejsza(r, _pierwszy_dzien_miesiaca(d.poczatek_po_dochodowej), (VAT_31A_2C,))
            if d.poczatek_po_dochodowej is not None else None
        )
    elif d.obecna is ZasadaKursu.PODATEK_DOCHODOWY:
        # Rezygnacja z zasad dochodowych, art. 31a ust. 2a i 2c; zasada dochodowa wiąże, ust. 2b.
        # Rezygnacja działa od pierwszego dnia miesiąca następującego po wniosku, bo wiążące 12 miesięcy liczy się od miesiąca następującego po rezygnacji.
        obowiazuje_od = _pierwszy_dzien_nastepnego(d.wniosek)
        r.ustal(
            "obowiazuje_od", "Zasada obowiązuje od", obowiazuje_od,
            "Rezygnacja działa od pierwszego dnia następnego miesiąca.", (VAT_31A_2A, VAT_31A_2C),
        )
        najwczesniejsza = _najwczesniejsza(r, _pierwszy_dzien_miesiaca(d.obecna_od), (VAT_31A_2B,))
    else:
        # Zmiana między NBP a EBC nie ma okresu wiążącego, więc działa od dnia wniosku.
        obowiazuje_od = d.wniosek
        r.ustal(
            "obowiazuje_od", "Zasada obowiązuje od", obowiazuje_od,
            "Zmiana między NBP a EBC działa od dnia wniosku.", (VAT_31A_1,),
        )
        najwczesniejsza = None
    if najwczesniejsza is not None and obowiazuje_od < najwczesniejsza:
        raise _zasada_wiaze(najwczesniejsza)
    return r.wynik()


WYBOR_KURS = Wybor(
    klucz="vat.kurs_dzien",
    od=OD_D1,
    wiersze=(Wiersz(gdy=Gdy(), regula=kurs_dzien, okno=Okno(OD_D1, None)),),
)

WYBOR_ZMIANA_ZASADY = Wybor(
    klucz="vat.kurs_zmiana_zasady",
    od=OD_D1,
    wiersze=(Wiersz(gdy=Gdy(), regula=zmiana_zasady, okno=Okno(OD_D1, None)),),
)

WYBORY: tuple[Wybor[DaneKursu] | Wybor[DaneZmianyZasady], ...] = (WYBOR_KURS, WYBOR_ZMIANA_ZASADY)
