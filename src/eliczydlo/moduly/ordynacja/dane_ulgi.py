"""Dane rodzaju stawki, opłaty prolongacyjnej i milczącego umorzenia: wejścia reguł, polecenia i wyniki operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki


class Ujawnienie(Enum):
    BEZ_KOREKTY = auto()
    KOREKTA_WLASNA = auto()
    # Korekty po czynnościach organu nie dostają obniżonej stawki. Przy zaniżeniu mogą dostać podwyższoną,
    # ale dopiero po progu z art. 56b pkt 2.
    KOREKTA_PO_ZAWIADOMIENIU = auto()
    KOREKTA_PO_UPOWAZNIENIU = auto()
    KOREKTA_PO_CZYNNOSCIACH = auto()
    UJAWNIONE_W_KONTROLI = auto()
    BRAK_DEKLARACJI = auto()


class RodzajUlgi(Enum):
    PODATEK = "podatek"
    ZALEGLOSC = "zaleglosc"
    SKLADKA = "skladka"


@dataclass(frozen=True, slots=True)
class DaneRodzajuStawki:
    # True dla zaległości w podatku od towarów i usług; tylko dla niej działa art. 56ba.
    podatek_vat: bool
    ujawnienie: Ujawnienie
    termin_deklaracji: date | None
    # None znaczy, że nie było korekty.
    korekta: date | None
    zaplata: date
    # Kwota zaniżenia i kwota należna są wymagane tylko przy korekcie po czynnościach organu (art. 56b pkt 2).
    zanizenie: Decimal | None
    nalezna: Decimal | None
    # Dzień po terminie płatności; na ten dzień czyta się płacę minimalną.
    dzien_po_terminie: date
    # Dodatkowe zobowiązanie z art. 112b albo 112c ustawy o VAT wyłącza art. 56b w VAT (art. 56ba).
    sankcja_vat: bool
    # True dla zaległości w podatku akcyzowym, która wchodzi w art. 56b; art. 56ba jej nie wyłącza.
    podatek_akcyzowy: bool = False
    # Dla zaległości VAT: czy zachodzą warunki z art. 108c ust. 2–4 ustawy o VAT (co najmniej 95 % naliczonego z faktur
    # zapłaconych mechanizmem podzielonej płatności, zaległość nie przekracza dwukrotności naliczonego, brak przesłanek
    # z ust. 3). Bez tej informacji reguła nie wybiera stawki, gdy zaległość wchodzi w art. 56b.
    podzielona_platnosc: bool | None = None


@dataclass(frozen=True, slots=True)
class DaneProlongacyjnej:
    # Należność główna jednej raty albo odroczonej kwoty, bez odsetek.
    kwota: Decimal
    rodzaj: RodzajUlgi
    # Termin płatności po przesunięciu.
    termin_pierwotny: date
    # Dzień złożenia wniosku o ulgę.
    podanie: date
    termin_raty: date
    decyzja: date
    kleska_albo_wypadek_losowy: bool
    # Przy składce podatek_panstwowy=True.
    podatek_panstwowy: bool


@dataclass(frozen=True, slots=True)
class DaneUmorzenia:
    wniosek: date
    rok_podatkowy_od: date
    # Suma wniosków podatnika do tego organu w tym podatku w roku, z tym wnioskiem.
    kwota_w_roku: Decimal
    wezwanie: bool
    # Organ, którego zgoda jest wymagana do udzielenia ulgi (art. 67a), odmówił wyrażenia zgody.
    odmowa_zgody: bool
    # Termin upływa w stanie klęski żywiołowej albo wyjątkowym, w stanie epidemii albo zagrożenia epidemicznego
    # na obszarze organu albo w 60 dniach od ich zniesienia, odwołania lub zakończenia.
    stan_nadzwyczajny: bool
    dni_zawieszenia: int
    # None znaczy, że nie ma decyzji ani postanowienia.
    rozstrzygnieto: date | None


@dataclass(frozen=True, slots=True)
class PoliczStawke:
    """Polecenie operacji `ordynacja.stawka_odsetek`: dane rodzaju stawki i zaległość, żeby pokazać odsetki."""

    kwota: Decimal
    podatek_vat: bool
    ujawnienie: Ujawnienie
    termin_deklaracji: date | None
    korekta: date | None
    zaplata: date
    zanizenie: Decimal | None
    nalezna: Decimal | None
    dzien_po_terminie: date
    sankcja_vat: bool
    podatek_akcyzowy: bool = False
    # Patrz `DaneRodzajuStawki.podzielona_platnosc`.
    podzielona_platnosc: bool | None = None


@dataclass(frozen=True, slots=True)
class WynikStawki:
    # Odsetki liczone tą stawką za dni po terminie do zapłaty.
    rodzaj: RodzajStawki
    odsetki: Decimal


@dataclass(frozen=True, slots=True)
class WynikProlongacyjnej:
    oplata: Decimal
    # Odsetki za ten sam okres, za który liczy się opłatę, do porównania.
    odsetki: Decimal


@dataclass(frozen=True, slots=True)
class WynikUmorzenia:
    milczaco: bool
    koniec: date | None
    zalatwiono: date | None
    ostateczne: date | None
