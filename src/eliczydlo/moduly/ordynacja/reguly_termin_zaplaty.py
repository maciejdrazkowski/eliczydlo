"""Reguła terminu zapłaty w umowie między firmami: początek liczenia, limit, termin z umowy i odstąpienie."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_handlowe import RodzajDluznika
from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import DaneTerminuZaplaty
from eliczydlo.moduly.ordynacja.podstawy_termin_zaplaty import (
    UTZ_7_2,
    UTZ_7_2A,
    UTZ_7_3A,
    UTZ_7_4,
    UTZ_8_2,
    UTZ_8_5,
    UTZ_9_1,
    UTZ_9_2,
    UTZ_13_2,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

_PUBLICZNI = (RodzajDluznika.PUBLICZNY, RodzajDluznika.PUBLICZNY_LECZNICZY)

# Umowy zawarte przed 1.01.2020 r. ocenia się według dotychczasowych przepisów, więc wybór zaczyna się od tej daty.
OD = date(2020, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.sprzeczny_dluznik",
    "ordynacja.badanie_przed_otrzymaniem",
    "ordynacja.badanie_za_dlugie",
    "ordynacja.termin_bez_oceny",
)


def _klucz_limitu(dluznik: RodzajDluznika) -> str:
    match dluznik:
        case RodzajDluznika.NIEPUBLICZNY:
            return "ordynacja.zaplata_niepubliczny"
        case RodzajDluznika.PUBLICZNY:
            return "ordynacja.zaplata_publiczny"
        case RodzajDluznika.PUBLICZNY_LECZNICZY:
            return "ordynacja.zaplata_leczniczy"
        case _:
            assert_never(dluznik)


def termin_zaplaty_umowy(r: Rachunek, d: DaneTerminuZaplaty) -> Obliczenie:
    publiczny = d.dluznik in _PUBLICZNI
    if publiczny and d.duzy_wobec_mniejszego:
        raise Odmowa(
            "ordynacja.sprzeczny_dluznik",
            "Podmiot publiczny nie jest tu dużym przedsiębiorcą.",
            "Zmień rodzaj dłużnika albo odznacz to pole.",
            pole="duzy_wobec_mniejszego",
        )
    if d.badanie_zakonczone is not None and d.badanie_zakonczone < d.otrzymanie:
        raise Odmowa(
            "ordynacja.badanie_przed_otrzymaniem",
            "Badanie towaru nie może skończyć się przed jego otrzymaniem.",
            "Popraw jedną z dat.",
            pole="badanie_zakonczone",
        )
    if d.badanie_zakonczone is not None:
        koniec_badania = r.termin("ordynacja.badanie_towaru", d.otrzymanie, jako="koniec_badania", wersja_na=r.dzien)
        if r.porownaj_dni(
            "badanie_za_dlugie",
            "Badanie trwało dłużej niż 30 dni",
            d.badanie_zakonczone,
            Relacja.WIEKSZE,
            koniec_badania.dzien,
            (UTZ_9_1,),
        ):
            raise Odmowa(
                "ordynacja.badanie_za_dlugie",
                "Badanie towaru nie może trwać dłużej niż 30 dni.",
                "Popraw datę albo ustal termin z prawnikiem.",
                pole="badanie_zakonczone",
                przepisy=(UTZ_9_1,),
            )

    # Początek liczenia wynika z dat: otrzymania towaru, doręczenia faktury albo końca badania. Faktura doręczona przed dostawą nie zaczyna biegu terminu, więc liczy się od dostawy.
    if d.doreczenie is None:
        poczatek = d.otrzymanie
        przepisy_poczatku = (UTZ_7_4,)
        opis_poczatku = "Nie znamy dnia doręczenia faktury, więc liczymy od dnia otrzymania towaru."
    else:
        przepisy_dostawy = (UTZ_8_5,) if publiczny else (UTZ_7_4,)
        przepisy_doreczenia = (UTZ_8_2,) if publiczny else (UTZ_7_2,)
        if r.porownaj_dni(
            "faktura_przed_dostawa",
            "Faktura doręczona przed dostawą",
            d.doreczenie,
            Relacja.MNIEJSZE,
            d.otrzymanie,
            przepisy_dostawy,
        ):
            poczatek = d.otrzymanie
            przepisy_poczatku = przepisy_dostawy
            opis_poczatku = "Faktura doręczona przed dostawą, więc liczymy od dnia otrzymania towaru."
        else:
            poczatek = d.doreczenie
            przepisy_poczatku = przepisy_doreczenia
            opis_poczatku = "Liczymy od dnia doręczenia faktury."
        if d.badanie_zakonczone is not None and r.porownaj_dni(
            "faktura_przed_koncem_badania",
            "Faktura doręczona najpóźniej w dniu końca badania",
            d.doreczenie,
            Relacja.NIE_WIEKSZE,
            d.badanie_zakonczone,
            (UTZ_9_2,),
        ):
            poczatek = d.badanie_zakonczone
            przepisy_poczatku = (UTZ_9_2,)
            opis_poczatku = "Faktura doręczona przed końcem badania, więc liczymy od końca badania."
    r.ustal("poczatek", "Początek liczenia terminu", poczatek, opis_poczatku, przepisy_poczatku)

    limit = r.termin(_klucz_limitu(d.dluznik), poczatek, jako="limit", wersja_na=r.dzien)
    if publiczny:
        przepisy_limitu = (UTZ_8_2,)
    elif d.duzy_wobec_mniejszego:
        przepisy_limitu = (UTZ_7_2A,)
    else:
        przepisy_limitu = (UTZ_7_2,)
    przekracza = r.porownaj_dni(
        "przekracza_limit",
        "Termin z umowy jest dłuższy niż dopuszczalny",
        d.termin_umowny,
        Relacja.WIEKSZE,
        limit.dzien,
        przepisy_limitu,
    )

    # Ostatni dzień zapłaty: termin z umowy tylko wtedy, gdy nie przekracza limitu albo strony go wyraźnie uzgodniły.
    if not przekracza:
        ostatni = d.termin_umowny
        ustawowy = False
        opis_ustawowego = "Termin z umowy mieści się w limicie."
    elif d.dluznik is RodzajDluznika.NIEPUBLICZNY and not d.duzy_wobec_mniejszego and d.dluzszy_uzgodniony is True:
        ostatni = d.termin_umowny
        ustawowy = False
        opis_ustawowego = "Dłuższy termin został wyraźnie uzgodniony i nie jest rażąco krzywdzący."
    elif d.dluznik is RodzajDluznika.NIEPUBLICZNY and not d.duzy_wobec_mniejszego and d.dluzszy_uzgodniony is None:
        raise Odmowa(
            "ordynacja.termin_bez_oceny",
            "Termin z umowy jest dłuższy niż 60 dni.",
            "Zaznacz, czy strony wyraźnie go ustaliły i czy nie krzywdzi rażąco wierzyciela.",
            pole="dluzszy_uzgodniony",
            przepisy=(UTZ_7_2,),
        )
    else:
        ostatni = limit.dzien
        ustawowy = True
        opis_ustawowego = "Zamiast terminu z umowy obowiązuje termin ustawowy."
    r.ustal("termin_ustawowy", "Zamiast terminu z umowy obowiązuje ustawowy", ustawowy, opis_ustawowego, (UTZ_13_2,))

    if d.dluznik is RodzajDluznika.NIEPUBLICZNY:
        prog = r.termin("ordynacja.zaplata_odstapienie", poczatek, jako="prog_odstapienia", wersja_na=r.dzien)
        ponad = r.porownaj_dni(
            "ponad_120_dni",
            "Termin z umowy jest dłuższy niż 120 dni",
            d.termin_umowny,
            Relacja.WIEKSZE,
            prog.dzien,
            (UTZ_7_3A,),
        )
        mozna = ponad and not d.duzy_wobec_mniejszego and d.dluzszy_uzgodniony is False
        przepisy_odstapienia = (UTZ_7_3A,)
        opis_odstapienia = (
            "Termin z umowy przekracza 120 dni, nie jest duży wobec mniejszego i nie został uzgodniony."
            if mozna
            else "Termin z umowy nie przekracza 120 dni albo nie spełnia warunków odstąpienia."
        )
        if ponad and d.duzy_wobec_mniejszego:
            # Odczyt A zostaje w wyniku jako ostrożny; odczyt B daje odstąpienie, więc program pokazuje obie wątpliwości.
            r.ustal(
                "uwaga", "Uwaga",
                "Art. 7 ust. 3a wymaga naruszenia ust. 2, a nie wymienia ust. 2a. "
                "Przy dużym dłużniku i terminie ponad 120 dni program przyjmuje, że odstąpienie nie przysługuje; drugi odczyt je daje.",
                "Dwa odczyty art. 7 ust. 2, 2a i 3a przy dużym dłużniku.", (UTZ_7_2, UTZ_7_2A, UTZ_7_3A),
            )
    else:
        # Dłużnik publiczny nie daje wierzycielowi prawa do odstąpienia, więc próg nie jest liczony.
        mozna = False
        przepisy_odstapienia = (UTZ_8_2,)
        opis_odstapienia = "Dłużnik publiczny: wierzyciel nie odstępuje od umowy na tej podstawie."
    r.ustal("mozna_odstapic", "Wierzyciel może odstąpić od umowy", mozna, opis_odstapienia, przepisy_odstapienia)

    r.termin("ordynacja.dzien_cywilny", dzien_przed(ostatni), jako="najpozniejszy_dzien_zaplaty")
    return r.wynik()


TERMIN_ZAPLATY_UMOWY = Wybor(
    klucz="ordynacja.termin_zaplaty_umowy",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=termin_zaplaty_umowy, okno=Okno(OD, None)),),
)
