"""Reguła prawa do korekty w kontroli celno-skarbowej (ustawa o KAS, art. 62, 82 i 83). Liczy jedną kontrolę naraz."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_kontrola_kas import (
    DaneKorektyKas,
    KoniecKontroliKas,
    PrzyczynaKorektyKas,
)
from eliczydlo.moduly.ordynacja.podstawy import KAS_62_4, KAS_62_4C, KAS_82_3, KAS_82_4, KAS_83_1A, KAS_83_1C
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_wyniku_kas",)

_WOLNO = (KAS_62_4, KAS_62_4C, KAS_82_3, KAS_82_4, KAS_83_1A, KAS_83_1C)
_PRZYCZYNA = (KAS_62_4, KAS_82_3, KAS_83_1A)
_NIE_COFA = (KAS_62_4C, KAS_82_4, KAS_83_1C)
_ZGODNA = (KAS_82_3,)

type _Ocena = tuple[PrzyczynaKorektyKas, bool, bool]


def prawo_do_korekty_kas_regula(r: Rachunek, d: DaneKorektyKas) -> Obliczenie:
    przyczyna, nie_cofa, zgodna = _ocena(r, d)
    wolno = przyczyna is not PrzyczynaKorektyKas.PO_TERMINIE_KAS
    r.ustal(
        "wolno",
        "Korektę wolno złożyć",
        wolno,
        "Nie ma przeszkody z ustawy o KAS." if wolno else "Korekta przyszła po terminie z ustawy o KAS.",
        _WOLNO,
    )
    r.ustal(
        "przyczyna",
        "Przyczyna braku prawa do korekty",
        przyczyna.name,
        "Brak przyczyny znaczy, że korekta jest dozwolona.",
        _PRZYCZYNA,
    )
    r.ustal(
        "nie_cofa_ustalen",
        "Korekta nie cofa ustaleń kontroli",
        nie_cofa,
        "Korekta po zakończeniu kontroli nie cofa jej ustaleń.",
        _NIE_COFA,
    )
    r.ustal(
        "zgodna_z_wynikiem",
        "Korekta zgodna z wynikiem kontroli",
        zgodna,
        "Korekta musi zgadzać się z wynikiem kontroli w całości albo w części.",
        _ZGODNA,
    )
    return r.wynik()


def _ocena(r: Rachunek, d: DaneKorektyKas) -> _Ocena:
    k = d.kontrola
    if r.porownaj_dni(
        "przed_upowaznieniem",
        "Korekta jest przed doręczeniem upoważnienia",
        d.dzien,
        Relacja.MNIEJSZE,
        k.doreczono_upowaznienie,
        (KAS_62_4,),
    ):
        return PrzyczynaKorektyKas.BRAK, False, False
    zakonczono = k.zakonczono
    if zakonczono is None or r.porownaj_dni(
        "przed_zakonczeniem",
        "Korekta jest przed zakończeniem kontroli",
        d.dzien,
        Relacja.MNIEJSZE,
        zakonczono,
        (KAS_62_4,),
    ):
        return _w_trakcie(r, d)
    match k.koniec:
        case KoniecKontroliKas.ZAWIADOMIENIE:
            return PrzyczynaKorektyKas.BRAK, True, False
        case KoniecKontroliKas.WYNIK:
            return _po_wyniku(r, d, zakonczono)
        case None:
            raise ValueError("Zakończona kontrola bez końca to błąd danych.")
        case _:
            assert_never(k.koniec)


def _w_trakcie(r: Rachunek, d: DaneKorektyKas) -> _Ocena:
    # Korektę w trakcie kontroli składa się w 14 dni od doręczenia upoważnienia, bez względu na wynik.
    termin = r.termin(
        "ordynacja.korekta_kontrola_kas",
        d.kontrola.doreczono_upowaznienie,
        jako="termin_kontroli",
        wersja_na=r.dzien,
    )
    if r.porownaj_dni(
        "po_terminie_kontroli",
        "Korekta jest po terminie 14 dni od doręczenia upoważnienia",
        d.dzien,
        Relacja.WIEKSZE,
        termin.dzien,
        (KAS_62_4,),
    ):
        return PrzyczynaKorektyKas.PO_TERMINIE_KAS, False, False
    return PrzyczynaKorektyKas.BRAK, False, False


def _po_wyniku(r: Rachunek, d: DaneKorektyKas, zakonczono: date) -> _Ocena:
    k = d.kontrola
    if k.nieprawidlowosci is None:
        raise Odmowa(
            "ordynacja.brak_wyniku_kas",
            "Nie wiadomo, czy kontrola wykazała nieprawidłowości.",
            "Przepisz odpowiedź z wyniku kontroli.",
            pole="kontrola.nieprawidlowosci",
            przepisy=(KAS_82_3,),
        )
    if not k.nieprawidlowosci:
        # Bez nieprawidłowości korektę wolno złożyć bez terminu i nie ma ustaleń do cofnięcia.
        return PrzyczynaKorektyKas.BRAK, False, False
    if k.przeksztalcono is not None and r.porownaj_dni(
        "przeksztalcona",
        "Dzień korekty jest nie wcześniej niż przekształcenie w postępowanie",
        d.dzien,
        Relacja.NIE_MNIEJSZE,
        k.przeksztalcono,
        (KAS_83_1A,),
    ):
        # O korekcie decyduje wtedy art. 81b dla postępowania podatkowego, sprawdzany w usłudze korekty.
        return PrzyczynaKorektyKas.PRZEKSZTALCONA, False, False
    if k.uwzgledniono is not None and r.porownaj_dni(
        "uwzgledniona",
        "Dzień korekty jest nie wcześniej niż uwzględnienie korekty po wyniku",
        d.dzien,
        Relacja.NIE_MNIEJSZE,
        k.uwzgledniono,
        (KAS_82_4, KAS_83_1C),
    ):
        return PrzyczynaKorektyKas.BRAK, True, False
    termin = r.termin(
        "ordynacja.korekta_wynik_kas",
        zakonczono,
        jako="termin_wyniku",
        wersja_na=r.dzien,
    )
    if r.porownaj_dni(
        "po_terminie_wyniku",
        "Korekta jest po terminie 14 dni od doręczenia wyniku",
        d.dzien,
        Relacja.WIEKSZE,
        termin.dzien,
        (KAS_82_3,),
    ):
        # Art. 83 ust. 1c: korekta po zakończeniu kontroli nie cofa ustaleń także wtedy, gdy jest po terminie.
        return PrzyczynaKorektyKas.PO_TERMINIE_KAS, True, False
    # Art. 83 ust. 1c: korekta w terminie, zanim urząd ją uwzględnił, też nie cofa ustaleń.
    return PrzyczynaKorektyKas.BRAK, True, True


_OD = date(2026, 10, 21)

PRAWO_DO_KOREKTY_KAS = Wybor(
    "ordynacja.korekta_przy_kontroli_kas",
    _OD,
    (Wiersz(Gdy(), prawo_do_korekty_kas_regula, Okno(_OD, None)),),
)
