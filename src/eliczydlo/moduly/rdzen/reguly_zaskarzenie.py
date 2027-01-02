"""Reguła zaskarżenia uchwały wspólników: ostatni dzień na pozew z art. 251 KSH."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_zaskarzenie import DaneZaskarzenia
from eliczydlo.moduly.rdzen.podstawy import BRAK_ZOO, KSH_251
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = ("rdzen.wiadomosc_przed_uchwala",)


def termin_zaskarzenia(r: Rachunek, d: DaneZaskarzenia) -> Obliczenie:
    # Wiadomość nie może być wcześniejsza niż sama uchwała, bo wspólnik dowiaduje się o czymś, co już zapadło.
    if not r.porownaj_dni(
        "wiadomosc_po_uchwale",
        "Wiadomość o uchwale nie wcześniej niż uchwała",
        d.wiadomosc,
        Relacja.NIE_MNIEJSZE,
        d.uchwala,
        (KSH_251,),
    ):
        raise Odmowa(
            "rdzen.wiadomosc_przed_uchwala",
            "Wiadomość o uchwale nie może być wcześniejsza niż uchwała.",
            "Popraw datę.",
            pole="wiadomosc",
            przepisy=(KSH_251,),
        )
    od_wiadomosci = r.termin("rdzen.termin_zaskarzenia_od_wiadomosci", d.wiadomosc, wersja_na=d.uchwala)
    od_uchwaly = r.termin("rdzen.termin_zaskarzenia_od_uchwaly", d.uchwala)
    # Pozew wnosi się w miesiąc od wiadomości, ale nie później niż sześć miesięcy od uchwały, więc wygrywa wcześniejszy dzień.
    r.ustal(
        "ostatni_dzien",
        "Ostatni dzień na pozew",
        min(od_wiadomosci.dzien, od_uchwaly.dzien),
        "Wcześniejszy z terminu od wiadomości i terminu od uchwały.",
        (KSH_251,),
    )
    return r.wynik()


W_ZASKARZENIE: Wybor[DaneZaskarzenia] = Wybor(
    klucz="rdzen.zaskarzenie_uchwaly",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=termin_zaskarzenia, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
