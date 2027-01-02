"""Dane sposobu wystawienia faktury: stan KSeF, wyłączenia i kwoty, z których reguła wybiera, czy faktura idzie do KSeF."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto


class SposobWystawienia(Enum):
    KSEF = auto()
    OFFLINE24 = auto()
    NIEDOSTEPNOSC = auto()
    AWARIA = auto()
    AWARIA_CALKOWITA = auto()
    POZA_KSEF = auto()


class StanKsef(Enum):
    # Komunikat w Biuletynie Informacji Publicznej albo w środkach przekazu wyznacza, który stan obowiązuje w dniu.
    DZIALA = auto()
    NIEDOSTEPNOSC = auto()
    AWARIA = auto()
    AWARIA_CALKOWITA = auto()


class Wylaczenie(Enum):
    BRAK = auto()
    # Art. 106ga ust. 2 pkt 1: podatnik bez siedziby i bez stałego miejsca prowadzenia działalności w kraju.
    BEZ_SIEDZIBY_I_STALEGO_MIEJSCA = auto()
    # Art. 106ga ust. 2 pkt 2: stałe miejsce w kraju nie uczestniczy w czynności.
    STALE_MIEJSCE_NIE_UCZESTNICZY = auto()
    # Art. 106ga ust. 2 pkt 3: procedury szczególne z działu XII.
    PROCEDURA_SZCZEGOLNA = auto()
    # Art. 106ga ust. 2 pkt 4: nabywca to osoba fizyczna nieprowadząca działalności.
    NABYWCA_OSOBA_PRYWATNA = auto()
    # Art. 106ga ust. 2 pkt 6: zwolnienie z VAT, które wyłącza fakturę ustrukturyzowaną.
    ZWOLNIENIE_113A = auto()
    AUTOSTRADA = auto()
    BILET = auto()
    OPLATY_TRASOWE = auto()
    USLUGI_ZWOLNIONE_WEZSZY_ZAKRES = auto()
    SAMOFAKTUROWANIE_NABYWCA_BEZ_NIP = auto()
    SAMOFAKTUROWANIE_SPRZEDAWCA_BEZ_NIP = auto()


class DokumentKasowy(Enum):
    NIE = auto()
    FAKTURA_Z_KASY = auto()
    PARAGON_JAKO_FAKTURA = auto()


@dataclass(frozen=True, slots=True)
class DaneSposobuWystawienia:
    wylaczenie: Wylaczenie
    # Nabywca ma numer VAT UE innego państwa, przy WDT z samofakturowaniem (rozporządzenie § 3).
    wdt_nabywca_z_vat_ue: bool
    dokument_kasowy: DokumentKasowy
    stan_ksef: StanKsef
    # Awaria albo niedostępność kończy się tego dnia, a komunikat o zakończeniu już jest, więc obowiązek KSeF wraca.
    ostatni_dzien: bool
    # Sprzedaż z podatkiem w 2024 r. z ustawienia firmy, None gdy użytkownik jej nie podał.
    sprzedaz_2024: Decimal | None
    # Brutto w złotych wcześniejszych faktur poza KSeF z tego miesiąca, we wszystkich działalnościach podatnika.
    wczesniej_poza_ksef: Decimal
    # Limit miesięczny przekroczono wcześniej, także w innym miesiącu.
    utracone_prawo: bool
    # Brutto tej faktury w złotych.
    brutto: Decimal
