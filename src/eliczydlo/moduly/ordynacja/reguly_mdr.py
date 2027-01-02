"""Reguła informacji o stosowaniu schematu podatkowego (MDR-3): obowiązek i termin za rok.

Schemat i jego termin od zdarzenia liczy moduł cit, a tu jest tylko stosowanie, bo to ordynacja prowadzi rejestr.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_mdr import DaneStosowania
from eliczydlo.moduly.ordynacja.podstawy_mdr import MDR_2026_26, ORD_86J_1
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KLUCZ_WYBORU_STOSOWANIA_MDR = "ordynacja.stosowanie_mdr"
KLUCZ_OBOWIAZKU_STOSOWANIA = "obowiazek"
KLUCZ_TERMINU_STOSOWANIA = "termin_stosowania"
# Klucz terminu w `przepisy/dane/ordynacja.toml`.
TERMIN_STOSOWANIA_MDR = "ordynacja.mdr_stosowanie"

# Nowe przepisy o informacji o stosowaniu obowiązują od tego dnia, DU/2026/846 art. 35.
OD_STOSOWANIA_MDR = date(2026, 10, 1)
# Okresy zakończone od 1.06 do 30.09.2026 idą według nowego terminu, bo DU/2026/846 art. 25 stosuje go do przekazań
# od 1.10.2026. Przy starszych okresach reguła nie ma wersji i odmawia.
_OD_OKRESU_PRZEJSCIOWEGO = date(2026, 6, 1)


def dzien_reguly(koniec_okresu: date) -> date:
    """Dzień, na który wybiera się wersję przepisów dla okresu zakończonego `koniec_okresu`."""
    if _OD_OKRESU_PRZEJSCIOWEGO <= koniec_okresu < OD_STOSOWANIA_MDR:
        return OD_STOSOWANIA_MDR
    return koniec_okresu


def stosowanie_mdr(r: Rachunek, d: DaneStosowania) -> Obliczenie:
    if d.zgloszony_przed_zmiana and not d.transgraniczny:
        r.ustal(
            KLUCZ_OBOWIAZKU_STOSOWANIA,
            "Obowiązek informacji o stosowaniu schematu",
            False,
            "Schemat zgłoszony przed zmianą przepisów nie ma informacji o stosowaniu.",
            (MDR_2026_26,),
        )
        return r.wynik()

    r.ustal(
        KLUCZ_OBOWIAZKU_STOSOWANIA,
        "Obowiązek informacji o stosowaniu schematu",
        True,
        "Obowiązek jest.",
        (ORD_86J_1,),
    )
    # Termin liczy się od końca okresu, a wersję przepisów wybiera dzień reguły, bo dla okresu przejściowego są inne.
    r.termin(TERMIN_STOSOWANIA_MDR, d.koniec_okresu, jako=KLUCZ_TERMINU_STOSOWANIA, wersja_na=r.dzien)
    return r.wynik()


# Schemat dotyczy każdej formy, bo art. 86j § 1 nie ogranicza korzystających. VAT i akcyzę wyłącza art. 86a § 1, to sprawdza usługa.
WYBOR_STOSOWANIA_MDR: Wybor[DaneStosowania] = Wybor(
    klucz=KLUCZ_WYBORU_STOSOWANIA_MDR,
    od=OD_STOSOWANIA_MDR,
    wiersze=(
        Wiersz(
            gdy=Gdy(),
            regula=stosowanie_mdr,
            okno=Okno(OD_STOSOWANIA_MDR, None),
        ),
    ),
)

WYBORY_MDR: tuple[Wybor[DaneStosowania], ...] = (WYBOR_STOSOWANIA_MDR,)
