"""Dane zasiłków i przerw w nieobecnościach: kody, przyczyny, rodzaje opieki i wiersz tabeli `zasilek_nieobecnosc`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.silnik.okres import Okres


class KodNieobecnosci(Enum):
    K111 = "111"
    K121 = "121"
    K122 = "122"
    K131 = "131"
    K151 = "151"
    K152 = "152"
    K311 = "311"
    K312 = "312"
    K313 = "313"
    K314 = "314"
    K315 = "315"
    K319 = "319"
    K325 = "325"
    K327 = "327"


class PrzyczynaChoroby(Enum):
    CHOROBA = "choroba"
    CIAZA = "ciaza"
    DAWCA = "dawca"
    WYPADEK_W_DRODZE = "wypadek_w_drodze"
    WYPADEK_PRZY_PRACY = "wypadek_przy_pracy"
    GRUZLICA = "gruzlica"


class RodzajOpieki(Enum):
    DZIECKO_DO_8 = "dziecko_do_8"
    CHORE_DZIECKO_DO_14 = "chore_dziecko_do_14"
    DZIECKO_NIEPELNOSPRAWNE_2A = "dziecko_niepelnosprawne_2a"
    DZIECKO_NIEPELNOSPRAWNE_2B = "dziecko_niepelnosprawne_2b"
    INNY_CZLONEK = "inny_czlonek"


class WariantWniosku(Enum):
    # Tylko wiersze przeniesione ze starego programu mają wariant, nowe wiersze go nie mają.
    STANDARD = "standard"
    ART_30A = "art_30a"


@dataclass(frozen=True, slots=True)
class WierszNieobecnosci:
    """Wiersz `zasilek_nieobecnosc`: jedno pole na kolumnę. Kwoty są w złotych, a daty w `date`.

    Okres to `od` i `do` w jednym polu. Pola bez wartości są `None`. `przeniesione` jest `True`
    tylko dla wierszy ze starego programu.
    """

    umowa_placowa_id: int
    miesiac_naleznosci: str  # RRRR-MM
    kod: KodNieobecnosci
    okres: Okres
    utworzono: datetime
    id: int | None = None
    wyplaca: Wyplacajacy | None = None  # None: przerwa bez świadczenia
    dni: int | None = None
    kwota: Decimal | None = None
    w_tym_podwyzszenie: Decimal | None = None
    podstawa_wymiaru: Decimal | None = None
    data_wyplaty: date | None = None  # None: jeszcze nie wypłacono
    lista_plac_id: int | None = None
    rodzaj_opieki: RodzajOpieki | None = None
    przyczyna: PrzyczynaChoroby | None = None
    drugi_rodzic: bool | None = None
    wniosek_30a_data: date | None = None
    data_porodu: date | None = None
    urodzenie_dziecka: date | None = None
    inni_moga_zapewnic_opieke: bool | None = None
    wymiar_pracy: Decimal | None = None
    zasilek_bezrobotnej: Decimal | None = None
    rodzicielski_w_pierwszym_roku: bool | None = None
    przeniesione: bool = False
    pobiera_wynagrodzenie: bool | None = None
    wariant_wniosku: WariantWniosku | None = None
    dziecko_do_2_lat: bool | None = None
    pobiera_zasilek_bezrobotnych: bool | None = None
    dni_czesci_drugiego_rodzica: int | None = None
    nie_wykorzystano_rodzicielskiego: bool | None = None
    wyrownanie_do_100: bool | None = None
    wyrownanie_macierzynskiego: Decimal | None = None
    wyrownanie_miesiac_naleznosci: str | None = None  # RRRR-MM
    obliczenie_id: int | None = None
    cofa_id: int | None = None
    powod_cofniecia: str | None = None


@dataclass(frozen=True, slots=True)
class PoprzedniaPodstawa:
    """Podstawa wymiaru z ostatniego czynnego zasiłku przed wskazaną datą."""

    koniec: date
    podstawa: Decimal
