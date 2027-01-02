"""Reguły obowiązku przesłania księgi i granicy błędów przychodu w księdze."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.dane_obowiazek import DaneBledow, DaneObowiazkuJpk
from eliczydlo.moduly.kpir.podstawy import PIT_24A_1E, R_4_4
from eliczydlo.moduly.kpir.reguly_wspolne import KPIR, wylaczenia
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wiersz, Wybor

# Nowe brzmienie art. 24a ust. 1e PIT wchodzi w życie 1 lipca 2026 r. (DU/2026/779, art. 5).
OD_OBOWIAZKU = date(2026, 7, 1)
# Rozporządzenie o księdze obowiązuje od 1 stycznia 2026 r. (DU/2025/1299, § 25).
OD_BLEDOW = date(2026, 1, 1)

KLUCZ_TERMINU_JPK = "kpir.termin_jpk_rocznego"
KLUCZ_TOLERANCJI = "kpir.tolerancja_bledow"


def obowiazek_jpk(r: Rachunek, d: DaneObowiazkuJpk) -> Obliczenie:
    # Okres miesięcznego JPK_V7M i okres pozostałych podatników to dwa różne przepisy, każdy od innego roku.
    if d.jpk_v7m:
        jest = r.obowiazuje("kpir.jpk_pkpir_miesieczny", d.poczatek_roku)
    else:
        jest = r.obowiazuje("kpir.jpk_pkpir_pozostali", d.poczatek_roku)
    r.ustal(
        "obowiazek", "Księgę za ten rok trzeba przesłać", jest,
        "Przepis obejmuje rok podatkowy, który zaczyna się po dniu z przepisu.", (PIT_24A_1E,),
    )
    if jest:
        koniec = r.koniec_roku("koniec_roku", "Koniec roku podatkowego", d.poczatek_roku, (PIT_24A_1E,))
        r.termin(KLUCZ_TERMINU_JPK, koniec)
    return r.wynik()


def bledy_przychodu(r: Rachunek, d: DaneBledow) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód w księdze", d.przychod_ksiegi, Jednostka.ZL)
    # Granicę liczy się bez zaokrąglenia, bo przepis o tym milczy.
    granica = r.iloczyn("granica", "Granica błędów", przychod, r.przepis(KLUCZ_TOLERANCJI), przepisy=(R_4_4,))
    bledy = r.dana("bledy", "Błędy razem", d.bledy, Jednostka.ZL)
    r.porownaj("w_granicy", "Błędy mieszczą się w granicy", bledy, Relacja.NIE_WIEKSZE, granica, (R_4_4,))
    return r.wynik(granica)


WYBOR_OBOWIAZEK = Wybor[DaneObowiazkuJpk](
    klucz="kpir.obowiazek_jpk",
    od=OD_OBOWIAZKU,
    wiersze=(
        Wiersz(gdy=KPIR, regula=obowiazek_jpk, okno=Okno(OD_OBOWIAZKU, None)),
        *wylaczenia(OD_OBOWIAZKU),
    ),
)

WYBOR_BLEDOW = Wybor[DaneBledow](
    klucz="kpir.bledy_przychodu",
    od=OD_BLEDOW,
    wiersze=(
        Wiersz(gdy=KPIR, regula=bledy_przychodu, okno=Okno(OD_BLEDOW, None)),
        *wylaczenia(OD_BLEDOW),
    ),
)
