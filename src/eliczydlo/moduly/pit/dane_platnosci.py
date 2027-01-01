"""Dane płatności poza rachunkiem: wejście reguły `pit.platnosc_poza_rachunkiem` i rodzaje naruszenia art. 22p PIT."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class Naruszenie(Enum):
    BRAK = auto()
    BEZ_RACHUNKU = auto()
    INNY_RACHUNEK = auto()
    BEZ_PODZIELONEJ = auto()


class PoPlatnosci(Enum):
    # Korekta idzie za miesiąc płatności, bo firma działa dalej na tej samej formie.
    NIC = auto()
    # Korekta idzie za miesiąc likwidacji działalności.
    LIKWIDACJA = auto()
    # Korekta idzie za rok przed zmianą formy na ryczałt albo podatek tonażowy.
    ZMIANA_FORMY = auto()


@dataclass(frozen=True, slots=True)
class DanePlatnosci:
    # Druga strona jest przedsiębiorcą; None, gdy nie wiadomo.
    przedsiebiorca: bool | None
    # Brutto w zł. Transakcja w walucie jest przeliczona kursem NBP z art. 19 pkt 2 ustawy Prawo przedsiębiorców.
    wartosc_transakcji: Decimal
    # Ta płatność w zł, dodatnia.
    platnosc: Decimal
    # Koszt albo dotychczasowe odpisy od środka trwałego.
    koszt_transakcji: Decimal
    # Koszt już ujęty w księdze; bez tego korekta nie zmniejsza kosztów.
    zaliczono_do_kosztow: bool
    # Koszty okresu korekty przed tą korektą: miesiąca przy NIC, inaczej całego roku korekty.
    koszty_okresu: Decimal
    # None oznacza transakcję bez faktury.
    data_faktury: date | None
    przez_rachunek: bool
    # Stan na dzień zlecenia przelewu.
    sprzedawca_vat_czynny: bool | None
    rachunek_w_wykazie: bool | None
    adnotacja_podzielonej: bool | None
    zaplacono_podzielona: bool | None
    # Pierwsza zapłata na ten rachunek; od niej liczy się termin zawiadomienia.
    pierwszy_przelew: date | None
    # Dzień złożenia zawiadomienia ZAW-NR; None oznacza, że nie złożono.
    zawiadomienie: date | None
    # Bank albo sprzedawca poinformował, że rachunek jest z art. 22p ust. 4 pkt 2.
    rachunek_banku: bool
    # WNT, import albo dostawa rozliczana przez nabywcę.
    rozlicza_nabywca: bool
    po_platnosci: PoPlatnosci
    # Ostatni dzień działalności albo pierwszy dzień nowej formy.
    dzien_zdarzenia: date | None
