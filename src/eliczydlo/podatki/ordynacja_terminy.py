"""Terminy i daty doręczeń w korespondencji z organem (Ordynacja podatkowa i ustawy powiązane).

Funkcje czyste: przyjmują daty, zwracają daty, bez bazy. Koniec terminu do wykonania czynności
przesuwa się na następny dzień roboczy (art. 12 § 5 Ordynacji), daty doręczenia się nie przesuwają,
bo przepis mówi o upływie okresu wprost. Rachunki z testów są liczone ręcznie z przepisów.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

#: Art. 150 § 1 pkt 1-2 w zw. z § 4 Ordynacji: pismo przechowuje się 14 dni od pierwszego zawiadomienia.
DNI_PRZECHOWANIA_AWIZO = 14
#: Art. 144 § 1a w zw. z art. 42 ust. 2 ustawy o doręczeniach elektronicznych: 14 dni od wpłynięcia.
DNI_DORECZENIA_E = 14
#: Art. 35e ust. 10 pkt 1 i 2 ustawy o KAS (e-US): 14 dni od dnia następującego po umieszczeniu.
DNI_PRZECHOWANIA_E_US = 14
#: Art. 14d § 1 Ordynacji: interpretacja indywidualna w 3 miesiące od otrzymania wniosku.
MIESIACE_NA_INTERPRETACJE = 3
#: Art. 14f § 1 Ordynacji: opłata 40 zł w 7 dni od złożenia wniosku.
DNI_NA_OPLATE_INTERPRETACJI = 7
#: Art. 86b § 1 i art. 86c § 1 Ordynacji: informacja o schemacie w 30 dni.
DNI_NA_MDR_SCHEMAT = 30
#: Art. 86c § 5 Ordynacji (brzmienie od 1.10.2026): 14 dni od otrzymania informacji o obowiązku po terminie.
DNI_NA_MDR_SCHEMAT_PO_INFORMACJI = 14
#: Wybór programu, nie przepis: pozycja w skrzynce pojawia się tyle dni przed końcem pełnomocnictwa.
DNI_PRZED_KONCEM_PELNOMOCNICTWA = 30


def _koniec_miesiaca(rok: int, miesiac: int) -> date:
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def dodaj_dni(od: date, dni: int) -> date:
    """Koniec terminu liczonego w dniach od `od` (art. 12 § 1 i § 5): dnia zdarzenia nie wlicza
    się, koniec na sobotę albo dzień wolny przechodzi na następny dzień roboczy."""
    return przesun_na_dzien_roboczy(od + timedelta(days=dni))


def dodaj_miesiace(od: date, miesiace: int) -> date:
    """Art. 12 § 3 Ordynacji: dzień o tym samym numerze w miesiącu docelowym, a gdy go brak,
    ostatni dzień tego miesiąca. Bez przesunięcia na dzień roboczy."""
    numer = od.month - 1 + miesiace
    rok = od.year + numer // 12
    miesiac = numer % 12 + 1
    return date(rok, miesiac, min(od.day, calendar.monthrange(rok, miesiac)[1]))


def termin_miesiace(od: date, miesiace: int) -> date:
    """Koniec terminu liczonego w miesiącach od `od` (art. 12 § 3 i § 5)."""
    return przesun_na_dzien_roboczy(dodaj_miesiace(od, miesiace))


def termin_od(
    od: date,
    *,
    dni: int = 0,
    miesiace: int = 0,
    lata: int = 0,
    koniec_roku: bool = False,
    roboczy: bool = True,
) -> date:
    """Termin liczony od dnia zdarzenia `od`: najpierw lata i miesiące (art. 12 § 3), potem dni (art. 12 § 1),
    potem koniec roku kalendarzowego, na końcu przesunięcie na dzień roboczy (art. 12 § 5), gdy `roboczy`."""
    dzien = dodaj_miesiace(od, 12 * lata + miesiace)
    dzien = dzien + timedelta(days=dni)
    if koniec_roku:
        dzien = date(dzien.year, 12, 31)
    if roboczy:
        dzien = przesun_na_dzien_roboczy(dzien)
    return dzien


def termin_pisma(doreczenie: date, rodzaj: str, liczba: int) -> date:
    """Koniec terminu z pisma organu liczonego od dnia doręczenia (art. 12 § 1 i § 3)."""
    if rodzaj == "dni":
        return dodaj_dni(doreczenie, liczba)
    if rodzaj == "miesiace":
        return termin_miesiace(doreczenie, liczba)
    raise ValueError(f"nieznany rodzaj terminu: {rodzaj}")


def _doreczenie_po_okresie(poczatek: date, dni: int, odebranie: date | None) -> date:
    """Pismo zostaje doręczone w chwili odebrania, a gdy nie zostało odebrane, z upływem okresu
    (art. 150 § 4 Ordynacji dla awizo; ten sam schemat dla e-US). Doręczenie nie przesuwa się."""
    koniec = poczatek + timedelta(days=dni)
    if odebranie is not None and odebranie <= koniec:
        return odebranie
    return koniec


def doreczenie_awizo(pierwsze_zawiadomienie: date, odebranie: date | None = None) -> date:
    """Doręczenie zastępcze po awizo: z upływem 14. dnia od pierwszego zawiadomienia (art. 150 § 4)."""
    return _doreczenie_po_okresie(pierwsze_zawiadomienie, DNI_PRZECHOWANIA_AWIZO, odebranie)


def doreczenie_e_us(umieszczenie: date, odebranie: date | None = None) -> date:
    """Doręczenie na konto w e-US: w chwili odebrania albo z upływem 14. dnia od następnego dnia
    po umieszczeniu pisma (ustawa o KAS, art. 35e ust. 10)."""
    return _doreczenie_po_okresie(umieszczenie, DNI_PRZECHOWANIA_E_US, odebranie)


def doreczenie_e_doreczenia(wplyniecie: date, odebranie: date | None = None) -> date:
    """Doręczenie na adres do doręczeń elektronicznych (art. 144a § 2 Ordynacji i art. 42 ust. 1-2
    ustawy o doręczeniach elektronicznych). Gdy adresat odebrał przed upływem 14 dni od wpłynięcia,
    doręczenie następuje w chwili odebrania. W przeciwnym razie w dniu następującym po upływie 14 dni."""
    if odebranie is not None and odebranie <= wplyniecie + timedelta(days=DNI_DORECZENIA_E):
        return odebranie
    return wplyniecie + timedelta(days=DNI_DORECZENIA_E + 1)


def termin_zachowany(termin_koniec: date, nadanie: date) -> bool:
    """Art. 12 § 6 Ordynacji: termin zachowany, gdy pismo zostało nadane (placówka) albo wysłane
    (e-doręczenia z dowodem otrzymania) przed jego upływem. Dzień końca terminu się liczy."""
    return nadanie <= termin_koniec


def pelnomocnictwo_aktywne(
    data_od: date, data_do: date | None, data_odwolania: date | None, na_dzien: date
) -> bool:
    """Pełnomocnictwo działa od `data_od`, do `data_do` włącznie, a najwcześniej odwołane
    z dniem odwołania przestaje działać."""
    if na_dzien < data_od:
        return False
    if data_do is not None and na_dzien > data_do:
        return False
    return data_odwolania is None or na_dzien < data_odwolania


def termin_wydania_interpretacji(zlozenie: date, dni_wylaczone: int) -> date:
    """Art. 14d § 1 Ordynacji: 3 miesiące od otrzymania wniosku. Dni z art. 139 § 4, które nie
    wliczają się do terminu, wydłużają go o liczbę tych dni."""
    return przesun_na_dzien_roboczy(dodaj_miesiace(zlozenie, MIESIACE_NA_INTERPRETACJE) + timedelta(days=dni_wylaczone))


#: Stany wydania interpretacji wobec terminu z art. 14d § 1 (zwracane przez `stan_wydania_interpretacji`).
WYDANA_W_TERMINIE = "wydana_w_terminie"
WYDANA_PO_TERMINIE = "wydana_po_terminie"
BRAK_WYDANIA = "brak_wydania"
NIEZNANE = "nieznane"
#: Zamknięcie wniosku, w którym człowiek przyjmuje interpretację milczącą (art. 14o).
ZAMKNIECIE_PRZYJETA_MILCZACA = "przyjeta_milczaca"


def stan_wydania_interpretacji(termin_wydania: date, data_wydania: date | None, data_doreczenia: date | None) -> str:
    """Art. 14o § 1 w zw. z art. 14d § 1 i § 2 Ordynacji: liczy się data wydania, a nie doręczenia.
    Gdy wydania nie wpisano, doręczenie po terminie nie dowodzi, że wydano po terminie (papier może być
    wydany w terminie i doręczony później), więc stan jest `NIEZNANE` i program o nim nie zgaduje."""
    if data_wydania is not None:
        return WYDANA_W_TERMINIE if data_wydania <= termin_wydania else WYDANA_PO_TERMINIE
    if data_doreczenia is None:
        return BRAK_WYDANIA
    return WYDANA_W_TERMINIE if data_doreczenia <= termin_wydania else NIEZNANE


def interpretacja_milczaca_od(stan: str, termin_wydania: date, zamkniecie: str | None = None) -> date | None:
    """Art. 14o § 1 Ordynacji: w dniu następującym po upływie terminu uznaje się, że wydano
    interpretację stwierdzającą prawidłowość stanowiska wnioskodawcy w pełnym zakresie. Milczenie
    obowiązuje od wydania po terminie albo gdy człowiek zamknął wniosek jako przyjęty milczący.
    Brak wydania i brak doręczenia to nie jest milczenie: program o nim nie orzeka, tylko pyta.
    Zamknięcie innego rodzaju wyłącza milczenie. `None`, gdy milczenia nie ma albo nie wiadomo."""
    if zamkniecie is not None:
        return termin_wydania + timedelta(days=1) if zamkniecie == ZAMKNIECIE_PRZYJETA_MILCZACA else None
    if stan == WYDANA_PO_TERMINIE:
        return termin_wydania + timedelta(days=1)
    return None


def oplata_interpretacji_do(zlozenie: date) -> date:
    """Art. 14f § 1 Ordynacji: opłatę 40 zł wpłaca się w 7 dni od złożenia wniosku."""
    return dodaj_dni(zlozenie, DNI_NA_OPLATE_INTERPRETACJI)


def koniec_ochrony_interpretacji(data_zmiany: date, rozliczenie: str, koniec_roku: date | None) -> date | None:
    """Art. 14m § 2 Ordynacji: zwolnienie po zmianie interpretacji obejmuje okres do końca roku,
    kwartału albo miesiąca, w którym doręczono zmienioną interpretację, stwierdzono jej wygaśnięcie albo doręczono organowi odpis orzeczenia. Dla kwartału i miesiąca także
    następny kwartał albo miesiąc. Przy rocznym rozliczeniu `koniec_roku` to koniec roku podatkowego
    (`podatki.ordynacja.koniec_roku_dla`); `None` oznacza, że nie da się go ustalić, więc ochrony nie ma czym policzyć."""
    if rozliczenie == "roczne":
        return koniec_roku
    if rozliczenie == "kwartalne":
        miesiac_koncowy = ((data_zmiany.month - 1) // 3 + 1) * 3
        rok_nastepny, miesiac_nastepny = _miesiac_pozniej(data_zmiany.year, miesiac_koncowy, 3)
        return _koniec_miesiaca(rok_nastepny, miesiac_nastepny)
    if rozliczenie == "miesieczne":
        rok_nastepny, miesiac_nastepny = _miesiac_pozniej(data_zmiany.year, data_zmiany.month, 1)
        return _koniec_miesiaca(rok_nastepny, miesiac_nastepny)
    raise ValueError(f"nieznane rozliczenie: {rozliczenie}")


def _miesiac_pozniej(rok: int, miesiac: int, o: int) -> tuple[int, int]:
    numer = miesiac - 1 + o
    return rok + numer // 12, numer % 12 + 1


def termin_mdr_schemat(data_zdarzenia: date) -> date:
    """MDR-1, art. 86b § 1 i art. 86c § 1 Ordynacji: 30 dni od dnia następnego po zdarzeniu."""
    return dodaj_dni(data_zdarzenia, DNI_NA_MDR_SCHEMAT)


def termin_mdr_schemat_po_informacji(otrzymano: date) -> date:
    """Art. 86c § 5 Ordynacji (od 1.10.2026): korzystający poinformowany o obowiązku po upływie terminu z § 1
    przekazuje informację niezwłocznie, nie później niż w 14 dni od dnia otrzymania tej informacji."""
    return dodaj_dni(otrzymano, DNI_NA_MDR_SCHEMAT_PO_INFORMACJI)


def termin_mdr_stosowania(koniec_okresu: date) -> date:
    """MDR-3, art. 86j § 1 pkt 1 i 2 Ordynacji: do końca czwartego miesiąca następującego po końcu roku
    podatkowego (PIT, CIT) albo kalendarzowego (pozostali). Od daty końca okresu, a nie od roku
    kalendarzowego: np. rok podatkowy do 30.06.2027 daje 31.10.2027."""
    numer = koniec_okresu.month + 4 - 1
    rok = koniec_okresu.year + numer // 12
    miesiac = numer % 12 + 1
    return przesun_na_dzien_roboczy(_koniec_miesiaca(rok, miesiac))
