"""Dane środków trwałych KPiR: rodzaje, sposoby, kartoteka i rekordy. Bez SQL, reguł i odmów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, StrEnum, auto

from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie


class RodzajWEwidencji(StrEnum):
    SRODEK_TRWALY = auto()
    WNIP = auto()


class RodzajWnip(StrEnum):
    OPROGRAMOWANIE_PRAWA_AUTORSKIE = auto()
    FILMY_EMISJA = auto()
    PRACE_ROZWOJOWE = auto()
    WARTOSC_FIRMY = auto()
    SPOLDZIELCZE_LOKAL_UZYTKOWY = auto()
    POZOSTALE = auto()


class SposobPowstania(StrEnum):
    KUPNO = auto()
    ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO = auto()
    PRZENIESIENIE_Z_UE_OPODATKOWANE = auto()
    INNY = auto()


class MetodaAmortyzacji(StrEnum):
    LINIOWA = auto()
    INDYWIDUALNA = auto()
    JEDNORAZOWA_DO_PROGU = auto()


class RodzajStawki(StrEnum):
    WYKAZ = auto()
    OBNIZONA = auto()
    INDYWIDUALNA = auto()
    WNIP = auto()
    BEZ_ODPISOW = auto()


class RytmOdpisow(StrEnum):
    MIESIECZNY = auto()
    KWARTALNY = auto()
    ROCZNY = auto()


class WymiarOdpisu(StrEnum):
    PODATKOWY = auto()
    BILANSOWY = auto()


class PodzialSezonu(StrEnum):
    MIESIACE_SEZONU = auto()
    DWANASCIE = auto()


class KategoriaSamochodu(StrEnum):
    ELEKTRYCZNY_WODOROWY = auto()
    NISKOEMISYJNY = auto()
    POZOSTALY = auto()


class SposobNabycia(StrEnum):
    KUPNO = auto()
    CZESCIOWO_ODPLATNE = auto()
    WYTWORZENIE = auto()
    SPADEK_DAROWIZNA = auto()
    WKLAD = auto()
    LIKWIDACJA_SPOLKI = auto()
    KONTYNUACJA = auto()
    LOKAL_SPOLDZIELCZY = auto()
    WYCENA = auto()


class RodzajPodwyzszenia(StrEnum):
    POGORSZONE = auto()
    ZLE = auto()
    INTENSYWNE = auto()
    POSTEP_TECHNICZNY = auto()


@dataclass(frozen=True, slots=True)
class OpisSkladnika:
    opis: str | None
    lokalizacja: str | None
    miejsce_uzytkowania: str | None
    osoba_odpowiedzialna: str | None
    stan_techniczny: str | None
    numer_rejestracyjny: str | None
    numer_vin: str | None
    emisja_co2: int | None
    naped: str | None


@dataclass(frozen=True, slots=True)
class SrodekTrwaly:
    """Kartoteka środka. `stawka` jest roczna, ułamkiem, z dnia przyjęcia i bez współczynnika."""

    id: int
    nazwa: str
    numer_inwentarzowy: str | None
    rodzaj: RodzajWEwidencji
    rodzaj_wnip: RodzajWnip | None
    sposob_powstania_firmy: SposobPowstania | None
    symbol_kst: str | None
    # NULL = stawka nie pochodzi z Wykazu.
    kod_wykazu: str | None
    # NULL = stary program tego nie zapisał.
    samochod_osobowy: bool | None
    kategoria_samochodu: KategoriaSamochodu | None
    # NULL = nie zapytano; wymagane przy samochodzie osobowym.
    oddawany_w_najem: bool | None
    wlasny_lub_uprawniony: bool
    kompletny: bool
    # Wymagane tylko w spółce z o.o.
    zrodlo_kapitalowe: bool | None
    sposob_nabycia: SposobNabycia | None
    data_nabycia: date | None
    # Dzień oddania do używania.
    data_przyjecia: date
    # Dzień wpisu do ewidencji.
    data_wprowadzenia: date
    dokument: str | None
    rodzaj_dokumentu: str | None
    wartosc_poczatkowa: Decimal
    metoda: MetodaAmortyzacji
    # NULL = stary program tego nie zapisał albo stawkę przepisano.
    rodzaj_stawki: RodzajStawki | None
    stawka: Decimal
    # 1 oznacza brak podwyższenia.
    wspolczynnik: Decimal
    rytm: RytmOdpisow
    sezon_od: int | None
    sezon_do: int | None
    podzial_sezonu: PodzialSezonu | None
    uzywany_ulepszony: bool | None
    # Wszystkie podatkowe odpisy sprzed programu, także niebędące kosztem.
    odpisy_przed: Decimal
    # Ostatni dzień odpisów sprzed programu.
    odpisy_przed_do: date | None
    # NULL = nie podano, nigdy zero.
    odpisy_przed_bilansowe: Decimal | None
    # 0 oznacza brak dofinansowania.
    czesc_sfinansowana: Decimal
    faktura_zakupu_id: int | None
    z_dawnej_ewidencji: bool
    opis_skladnika: OpisSkladnika


@dataclass(frozen=True, slots=True)
class Ulepszenie:
    data: date
    kwota: Decimal
    w_tym_czesci: Decimal


@dataclass(frozen=True, slots=True)
class ZmianaStawki:
    od: date
    stawka: Decimal
    wspolczynnik: Decimal
    podwyzszenie: RodzajPodwyzszenia | None


@dataclass(frozen=True, slots=True)
class NowyOdpis:
    srodek_id: int
    wymiar: WymiarOdpisu
    okres: Okres
    kwota: Decimal
    nkup: Decimal
    kpir_wpis_id: int | None


@dataclass(frozen=True, slots=True)
class WierszOdpisu:
    id: int
    srodek_id: int
    wymiar: WymiarOdpisu
    okres: Okres
    kwota: Decimal
    nkup: Decimal
    kpir_wpis_id: int | None


@dataclass(frozen=True, slots=True)
class DaneStawkiWykazu:
    symbol_kst: str
    kod_wykazu: str
    podwyzszenie: RodzajPodwyzszenia | None
    wspolczynnik: Decimal
    stawka_obnizona: Decimal | None
    poprzednie_podwyzszenie: RodzajPodwyzszenia | None
    poprzednia_obnizona: Decimal | None
    miesiac_od: Okres
    data_wprowadzenia: date
    dzien_okolicznosci: date | None
    dzien_decyzji: date


class RodzajMajatku(Enum):
    RZECZ = auto()
    PRAWO = auto()
    INWESTYCJA_OBCA = auto()
    BUDYNEK_OBCY_GRUNT = auto()
    PRACE_ROZWOJOWE = auto()
    WARTOSC_FIRMY = auto()
    GRUNT = auto()
    MIESZKANIE = auto()
    DZIELO_SZTUKI = auto()


class WyborDoProgu(Enum):
    KOSZT_OD_RAZU = auto()
    EWIDENCJA = auto()


@dataclass(frozen=True, slots=True)
class DaneKwalifikacji:
    """Pola przyjęcia składnika potrzebne do kwalifikacji. Brak odpowiedzi to `None`, nigdy domyślna wartość."""

    rodzaj: RodzajMajatku
    sposob_powstania_firmy: SposobPowstania | None
    wartosc_poczatkowa: Decimal
    okres_uzywania_miesiecy: int
    na_dzialalnosc: bool
    nabyte_od_innego: bool | None
    data_przyjecia: date
    data_wprowadzenia: date | None
    wybor_do_progu: WyborDoProgu | None


@dataclass(frozen=True, slots=True)
class DaneSprzedazy:
    """Zbycie składnika poza ewidencją. `data_likwidacji` to `None`, gdy działalność trwa.

    `otrzymany_z_likwidacji_spolki` to warunek art. 24a ust. 3 pkt 4 lit. b: składnik otrzymany w związku z likwidacją
    spółki niebędącej osobą prawną, wystąpieniem z takiej spółki albo zmniejszeniem udziału kapitałowego. Sama
    otrzymanie od spółki tego nie spełnia.
    """

    data_zbycia: date
    data_likwidacji: date | None
    otrzymany_z_likwidacji_spolki: bool


class RodzajIndywidualny(Enum):
    RUCHOMOSC = auto()
    TRANSPORT = auto()
    BUDYNEK = auto()
    BUDYNEK_KROTKI = auto()
    BUDYNEK_NIEMIESZKALNY = auto()
    INWESTYCJA_BUDYNEK = auto()
    INWESTYCJA_RUCHOMOSC = auto()
    INWESTYCJA_TRANSPORT = auto()


@dataclass(frozen=True, slots=True)
class DaneStawkiIndywidualnej:
    """Dane indywidualnej stawki. Pole bez odpowiedzi to `None`, nigdy wartość domyślna."""

    rodzaj: RodzajIndywidualny
    pierwszy_raz: bool
    # Używanie przez inny podmiot przed nabyciem, w miesiącach.
    uzywany_miesiecy: int | None
    wydatki_na_ulepszenie: Decimal | None
    wartosc_poczatkowa: Decimal
    # Dzień pierwszego oddania budynku do używania; wymagany przy BUDYNEK_NIEMIESZKALNY.
    oddano_pierwszy_raz: date | None
    data_wprowadzenia: date
    okres_miesiecy: int


@dataclass(frozen=True, slots=True)
class DaneOdpisu:
    """Dane odpisu liniowego. `suma_odpisow` to wszystkie podatkowe odpisy przed `okres`, także niebędące kosztem."""

    wartosc_poczatkowa: Decimal
    stawka: Decimal
    wspolczynnik: Decimal
    suma_odpisow: Decimal
    data_wprowadzenia: date
    okres: Okres
    sezon_od: int | None
    sezon_do: int | None
    podzial_sezonu: PodzialSezonu | None
    # Dzień likwidacji, zbycia albo niedoboru; `None` znaczy, że środek jest czynny.
    koniec: date | None
    # Zawieszenia są nieprzycięte do okresu.
    zawieszenia: tuple[Okno, ...]


@dataclass(frozen=True, slots=True)
class DaneOdpisuDoProgu:
    wartosc_poczatkowa: Decimal
    suma_odpisow: Decimal
    data_przyjecia: date
    okres: Okres


@dataclass(frozen=True, slots=True)
class CzescRaty:
    okres: Okres
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class DaneRaty:
    czesci: tuple[CzescRaty, ...]
