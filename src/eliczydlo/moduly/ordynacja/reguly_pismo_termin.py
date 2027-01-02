"""Reguła zachowania terminu przy piśmie: który dzień się liczy dla danej drogi i czy jest nie później niż termin."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma, DrogaPisma
from eliczydlo.moduly.ordynacja.podstawy import DOR_41, OP_12_6, OP_12_6_1, OP_12_6_2
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.brak_daty_pisma",
    "ordynacja.brak_dowodu_otrzymania",
)


def _dzien_pisma(d: DanePisma) -> tuple[date | None, str, tuple[Podstawa, ...]]:
    """Dzień, który liczy się do terminu, nazwa pola z tym dniem i przepisy tej drogi."""
    match d.droga:
        case DrogaPisma.E_DORECZENIA:
            return d.wyslano, "wyslano", (OP_12_6_1, DOR_41)
        case DrogaPisma.POCZTA_POLSKA | DrogaPisma.POCZTA_UE | DrogaPisma.KONSULAT:
            return d.wyslano, "wyslano", (OP_12_6_2,)
        case DrogaPisma.POCZTA_POZA_UE:
            # Po nadaniu spoza UE liczy się dzień przyjęcia przez polską placówkę, nie dzień nadania.
            return d.dotarlo, "dotarlo", (OP_12_6_2,)
        case DrogaPisma.URZAD | DrogaPisma.KURIER:
            return d.dotarlo, "dotarlo", (OP_12_6,)
        case _:
            assert_never(d.droga)


def zachowanie_terminu(r: Rachunek, d: DanePisma) -> Obliczenie:
    if d.droga is DrogaPisma.E_DORECZENIA:
        # Bez dowodu otrzymania pismo w e-Doręczeniach nie wchodzi w termin, więc data nadania nie ma znaczenia.
        if d.dowod_otrzymania is None:
            raise Odmowa(
                "ordynacja.brak_dowodu_otrzymania",
                "Nie wiadomo, czy system wydał dowód otrzymania.",
                "Sprawdź dowód w skrzynce e-Doręczeń.",
                pole="dowod_otrzymania",
                przepisy=(OP_12_6_1, DOR_41),
            )
        if not d.dowod_otrzymania:
            r.ustal(
                "zachowany",
                "Termin zachowany",
                False,
                "Brak dowodu otrzymania, więc pismo nie weszło do systemu przed terminem.",
                (OP_12_6_1, DOR_41),
            )
            return r.wynik()
    dzien, pole, przepisy = _dzien_pisma(d)
    if dzien is None:
        raise Odmowa(
            "ordynacja.brak_daty_pisma",
            "Bez tej daty nie wiadomo, czy termin zachowano.",
            "Uzupełnij datę z potwierdzenia.",
            pole=pole,
            przepisy=przepisy,
        )
    r.ustal("dzien_pisma", "Dzień, który liczy się do terminu", dzien, f"Liczy się pole {pole}.", przepisy)
    r.porownaj_dni(
        "zachowany",
        "Dzień pisma nie jest późniejszy niż termin",
        dzien,
        Relacja.NIE_WIEKSZE,
        d.termin,
        przepisy,
    )
    return r.wynik()


ZACHOWANIE_TERMINU = Wybor(
    "ordynacja.zachowanie_terminu",
    date(2024, 12, 17),
    (Wiersz(Gdy(), zachowanie_terminu, Okno(date(2024, 12, 17), None)),),
)
