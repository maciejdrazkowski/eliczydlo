"""Reguły modułu faktury: wybory i kody odmów. Reguła każdego tematu leży w `reguly_<temat>.py`."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.faktury.dane import DaneSposobuWystawienia
from eliczydlo.moduly.faktury.reguly_sposob import sposob_wystawienia
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Obowiązek wystawiania faktur ustrukturyzowanych zaczyna się 1.02.2026, wcześniej przepisu nie ma.
OD = date(2026, 2, 1)

KODY_ODMOW: tuple[str, ...] = ("faktury.brak_sprzedazy_2024",)

# Gdy() bez warunku: obowiązek dotyczy każdej formy i księgi. Zwolnienie z art. 113a jest wyłączeniem, a nie wejściem.
SPOSOB = Wybor(
    klucz="faktury.sposob_wystawienia",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=sposob_wystawienia, okno=Okno(OD, None)),),
)

WYBORY: tuple[Wybor[DaneSposobuWystawienia], ...] = (SPOSOB,)
