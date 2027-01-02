"""Reguła podziału raty: należność raty bez odsetek i część należności zapłaconą z wpłat na ratę."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_decyzja import DanePodzialuRaty
from eliczydlo.moduly.ordynacja.podstawy import OP_49_1, OP_55_2
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor


def podzial_raty(r: Rachunek, d: DanePodzialuRaty) -> Obliczenie:
    kwota = r.dana("kwota", "Kwota raty", d.kwota, Jednostka.ZL)
    odsetki = r.dana("odsetki", "Odsetki w racie", d.w_tym_odsetki, Jednostka.ZL)
    zaplacono = r.dana("zaplacono", "Wpłaty na ratę", d.zaplacono, Jednostka.ZL)
    naleznosc = r.roznica("naleznosc_raty", "Należność raty bez odsetek", kwota, odsetki, przepisy=(OP_49_1,))
    # Część należności liczy się z sumy wpłat raty, więc przy pełnej zapłacie wychodzi należność co do grosza.
    surowa = r.proporcja(
        "naleznosc_zaplacona_surowa",
        "Część należności zapłacona przed zaokrągleniem",
        zaplacono,
        naleznosc,
        kwota,
        (OP_55_2,),
    )
    zaokraglona = r.zaokraglij(
        "naleznosc_zaplacona_zaokraglona",
        "Część należności zaokrąglona do grosza od połowy",
        surowa,
        Zaokraglenie.GROSZ_OD_POLOWY,
        (OP_55_2,),
    )
    # Wpłata ponad należność nie zmniejsza długu poza ratę, więc wynik nie przekracza należności raty.
    zaplacona = r.mniejsza(
        "naleznosc_zaplacona",
        "Należność zapłacona, najwyżej należność raty",
        naleznosc,
        zaokraglona,
        przepisy=(OP_55_2,),
    )
    return r.wynik(naleznosc, zaplacona)


# Wybór dotyczy każdego podmiotu, a dzień liczenia nie jest wcześniejszy niż `OD`, więc wołający go ogranicza.
PODZIAL_RATY = Wybor(
    klucz="ordynacja.podzial_raty",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=podzial_raty, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (PODZIAL_RATY,)
