"""Dane uchwał wspólników spółki z o.o.: rodzaje, tryby, polecenia i wyniki. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class RodzajUchwaly(Enum):
    ZATWIERDZENIE_SPRAWOZDANIA = auto()
    ABSOLUTORIUM = auto()
    PODZIAL_ZYSKU = auto()
    POKRYCIE_STRATY = auto()
    DOPLATY = auto()
    ZWROT_DOPLAT = auto()
    PODWYZSZENIE_KAPITALU = auto()
    OBNIZENIE_KAPITALU = auto()
    UMORZENIE_UDZIALOW = auto()
    ZMIANA_UMOWY = auto()
    ISTOTNA_ZMIANA_PRZEDMIOTU = auto()
    ZBYCIE_PRZEDSIEBIORSTWA = auto()
    ROZWIAZANIE_SPOLKI = auto()
    DALSZE_ISTNIENIE = auto()
    PELNOMOCNIK_DO_UMOWY_Z_ZARZADEM = auto()
    NABYCIE_ART_229 = auto()
    ZGODA_ART_230 = auto()
    POWOLANIE_ZARZADU = auto()
    ODWOLANIE_ZARZADU = auto()
    BEZ_ZGROMADZENIA_ZAWIESZENIE = auto()
    INNA = auto()


class TrybUchwaly(Enum):
    ZGROMADZENIE = auto()
    PISEMNA_ZGODA = auto()
    GLOSOWANIE_PISEMNE = auto()
    WZORZEC_S24 = auto()


class FormaProtokolu(Enum):
    ZWYKLA = auto()
    NOTARIALNA = auto()
    WZORZEC = auto()


@dataclass(frozen=True, slots=True)
class ZapiszUchwale:
    dzien: date
    rodzaj: RodzajUchwaly
    tryb: TrybUchwaly
    forma: FormaProtokolu
    tresc: str
    bilans: date | None
    # Kwota wymagana przy podziale zysku, poza nim bez znaczenia.
    kwota: Decimal | None
    # Przy trybie pisemnej zgody wszystkie trzy głosy są puste.
    glosy_za: int | None
    glosy_przeciw: int | None
    glosy_wstrzymane: int | None
    # Głosy oddane przez wspólnika, którego odpowiedzialności dotyczy uchwała.
    glosy_wylaczone: int
    # Przy pisemnej zgodzie: zgoda na treść, przy głosowaniu pisemnym: zgoda na tryb.
    wszyscy_zgodzili: bool | None
    # Przy wzorcu S24: czy wszyscy głosowali.
    wszyscy_glosowali: bool | None
    # Wymagane przy podwyższeniu kapitału, poza nim None znaczy nie.
    zmienia_umowe: bool | None
    zwieksza_swiadczenia: bool
    zgoda_dotyczonych: bool | None
    strata_art_233: bool
    # Większość z umowy spółki: oba pola albo żadne.
    umowa_licznik: int | None
    umowa_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneUchwaly:
    """Wejście reguły `uchwala`. Składa je usługa z zapisu, umowy spółki i roku obrotowego."""

    uchwala: ZapiszUchwale
    umowa_z_wzorca: bool
    # Tylko przy BEZ_ZGROMADZENIA_ZAWIESZENIE, w pozostałych None.
    rok_zawieszony: bool | None
    ksiegi_zamkniete: bool | None


@dataclass(frozen=True, slots=True)
class Uchwala:
    id: int
    dzien: date
    rodzaj: RodzajUchwaly
    tryb: TrybUchwaly
    forma: FormaProtokolu
    tresc: str
    bilans: date | None
    kwota: Decimal | None
    glosy_za: int | None
    glosy_przeciw: int | None
    glosy_wstrzymane: int | None
    podjeta: bool
    wpisano_do_ksiegi: date | None
    wycofano: bool
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class PodgladUchwaly:
    rodzaj: RodzajUchwaly
    dzien: date
    podjeta: bool
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszUchwaly:
    id: int
    dzien: date
    rodzaj: RodzajUchwaly
    tryb: TrybUchwaly
    podjeta: bool
    wpisano_do_ksiegi: date | None


@dataclass(frozen=True, slots=True)
class ListaUchwal:
    wiersze: tuple[WierszUchwaly, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazUchwaly:
    rok: int


@dataclass(frozen=True, slots=True)
class CofnijUchwale:
    id: int
    powod: str
