"""Reguły modułu faktury: wybory i kody odmów. Reguła każdego tematu leży w `reguly_<temat>.py`."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.faktury.dane import DaneSposobuWystawienia
from eliczydlo.moduly.faktury.dane_daty import DaneDatFaktury
from eliczydlo.moduly.faktury.dane_doslanie import DaneDoslania
from eliczydlo.moduly.faktury.dane_skutki import DaneKary, DaneSankcji
from eliczydlo.moduly.faktury.reguly_daty import daty_faktury
from eliczydlo.moduly.faktury.reguly_doslanie import termin_doslania
from eliczydlo.moduly.faktury.reguly_skutki import KARA_KSEF, SANKCJA_NABYCA
from eliczydlo.moduly.faktury.reguly_sposob import sposob_wystawienia
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Obowiązek wystawiania faktur ustrukturyzowanych zaczyna się 1.02.2026, wcześniej przepisu nie ma.
OD = date(2026, 2, 1)

KODY_ODMOW: tuple[str, ...] = (
    "faktury.brak_sprzedazy_2024",
    "faktury.nie_przeslano",
    "faktury.przyczyna_trwa",
    "faktury.komunikat_przed_wystawieniem",
    "faktury.koniec_przed_poczatkiem",
    "faktury.naruszenie_niezgodne",
    "faktury.kwota_ujemna",
    "faktury.nie_osoba_fizyczna",
)

# Gdy() bez warunku: obowiązek dotyczy każdej formy i księgi. Zwolnienie z art. 113a jest wyłączeniem, a nie wejściem.
SPOSOB = Wybor(
    klucz="faktury.sposob_wystawienia",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=sposob_wystawienia, okno=Okno(OD, None)),),
)

# Daty dotyczą każdej faktury, niezależnie od formy i księgi, więc warunku nie ma.
DATY = Wybor(
    klucz="faktury.daty_faktury",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=daty_faktury, okno=Okno(OD, None)),),
)

# Dosłanie dotyczy każdej faktury wystawionej offline, bez względu na formę i księgę, jak obowiązek.
TERMIN_DOSLANIA = Wybor(
    klucz="faktury.termin_doslania",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=termin_doslania, okno=Okno(OD, None)),),
)

WYBORY: tuple[
    Wybor[DaneSposobuWystawienia] | Wybor[DaneDatFaktury] | Wybor[DaneDoslania] | Wybor[DaneKary] | Wybor[DaneSankcji],
    ...,
] = (
    SPOSOB,
    DATY,
    TERMIN_DOSLANIA,
    KARA_KSEF,
    SANKCJA_NABYCA,
)
