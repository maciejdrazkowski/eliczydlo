"""Licznik limitu zwolnienia podmiotowego z VAT (art. 113 ustawy o VAT).

Podatnik zwolniony z VAT musi wiedzieć, ile rocznego limitu (240 000 zł
w 2026 r.) już zużył. Od czynności, którą przekroczono limit, zwolnienie
traci moc (art. 113 ust. 5): od tej czynności podlega VAT cała, nie tylko
nadwyżka. Aktualizację zgłoszenia VAT-R trzeba złożyć PRZED dniem utraty
(art. 96 ust. 5 pkt 2).

Dzień utraty to dzień obowiązku podatkowego czynności z rejestru sprzedaży
(art. 19a, `podatki.momenty.data_obowiazku_vat`), tą samą funkcją co okres
w `rejestr_vat`, więc dzień przekroczenia zgadza się z okresem w JPK.

Suma to podstawy netto K_10, K_13, K_15, K_17 i K_19 rejestru sprzedaży roku.
Rejestr nie oznacza sprzedaży wyłączonych z limitu (art. 113 ust. 2: środki
trwałe, czynności z art. 43 ust. 1), więc suma może być zawyżona. Dzień utraty
jest więc wynikiem według rejestru, nie ustaleniem prawnym, i teksty tak to
mówią.

Od 1.01.2027 art. 113 ust. 1a (Dz.U. 2026 poz. 1270, art. 1 pkt 29) wlicza do
limitu też przemieszczenie towarów do innego państwa UE (art. 13 ust. 3).
Za 2026 r. obowiązuje stara treść (art. 5 poz. 1270). Rejestr takich czynności
nie prowadzi, więc suma może być zaniżona.

Zwolnienie z art. 113 ust. 1 wymaga, by sprzedaż nie przekroczyła limitu
w poprzednim ani w bieżącym roku podatkowym. Dlatego `licznik` sprawdza też
rok poprzedni i zwraca `UtrataPrawaWRoku`, gdy jego suma przekroczyła limit.
Powrót do zwolnienia jest możliwy najwcześniej po roku licząc od końca roku
utraty (art. 113 ust. 11).

Status VAT na dany dzień (`status_vat_na_dzien`): przed dniem przekroczenia zwolnienie działa i status to status z profilu. Od dnia utraty status to `czynny`, gdy profil ma VAT od dnia nie późniejszego niż dzień utraty. Program nie zna daty złożenia VAT-R, więc przyjmuje początek VAT z profilu jako datę zgłoszenia. Inaczej status to `utrata`. Gdy program nie wie, czym firma była przed tym dniem, status to `nieustalony`.

Moduł liczy i klasyfikuje. Teksty pozycji skrzynki składa `uslugi.skrzynka`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Literal, cast

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk.dane import KorektyZakupu
from eliczydlo.kpir.model import PROG_SRODKA_TRWALEGO
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.podatki import momenty as podatki_momenty
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.faktury.model import DaneFaktury

__all__ = [
    "PROG_ALARMU",
    "PROG_OSTRZEZENIA",
    "ROK_PRZEMIESZCZENIA_W_LIMICIE",
    "LicznikZwolnienia",
    "NieustalonaUtrata",
    "Przekroczenie",
    "UtrataPrawaWRoku",
    "UtrataWRoku",
    "NaliczonyPrzedUtrata",
    "ZwPoUtracie",
    "licznik",
    "limit_roku",
    "naliczony_przed_utrata",
    "odmowa_zw_po_przekroczeniu",
    "ostrzezenia_dla_faktury",
    "poziom_tekstem",
    "status_vat_na_dzien",
    "cofnij_zwiazek_zakupu",
    "korekty_kwartalu",
    "korekty_zakupu",
    "ustaw_zwiazek_zakupu",
    "z_ostrzezeniami_limitu",
    "zw_po_utracie",
]

#: Poziomy zużycia limitu, od najspokojniejszego. „Cisza" nie daje pozycji
#: w skrzynce, bo poniżej progu ostrzeżenia licznik nie jest decyzją.
POZIOMY = ("cisza", "ostrzezenie", "alarm", "przekroczony")

#: Progi ostrzeżeń wobec limitu roku. 80 %: od tego miejsca jedna większa
#: faktura może zużyć resztę limitu, więc warto rozważyć rezygnację ze
#: zwolnienia (art. 113 ust. 4) albo przyspieszyć aktualizację VAT-R.
#: 95 %: każda następna sprzedaż może być tą, od której zwolnienie traci moc
#: (art. 113 ust. 5). Progi wybiera program, ustawa zna tylko limit.
PROG_OSTRZEZENIA = Decimal("0.80")
PROG_ALARMU = Decimal("0.95")

#: Podstawy netto rejestru sprzedaży wliczane do limitu. Kolumn podatku
#: (K_16, K_18, K_20) nie ma w limicie: liczy się sprzedaż bez podatku.
#: K_21 (WDT) i K_22 (eksport) wchodzą do sprzedaży z art. 2 pkt 22, na którą
#: patrzy art. 113 ust. 1, więc limit je liczy także przy zwolnieniu.
_KOLUMNY_SPRZEDAZY = ("k_10", "k_13", "k_15", "k_17", "k_19", "k_21", "k_22")

#: Przejście 2025→2026 (art. 2 ust. 1 i 2 ustawy z 24.06.2025 r., Dz.U.
#: 2025 poz. 896): suma 2025 r. do 240 000 zł nie odbiera zwolnienia w 2026 r.
#: Dla podatników, którzy rozpoczęli działalność w 2025 r., ten próg jest w
#: proporcji do okresu działalności (art. 2 ust. 2), tak jak limit z art. 113
#: ust. 9, więc `licznik` stosuje `_limit_w_proporcji`. Porównanie z 200 000 zł
#: z dawnego modułu stawek fałszywie odbierałoby prawo.
_LIMIT_2025_PRZEJSCIOWY = Decimal("240000.00")

#: Rok, od którego do limitu wlicza się przemieszczenie towarów do innego
#: państwa UE (art. 113 ust. 1a, Dz.U. 2026 poz. 1270, art. 1 pkt 29; za
#: rok 2026 obowiązuje stara treść, art. 5 poz. 1270).
ROK_PRZEMIESZCZENIA_W_LIMICIE = 2027
_PRZESUNIECIE_ID_PRZEMIESZCZEN = 10**9
#: Id raportów kasy w porządku `_wiersze_roku`: po fakturach i przemieszczeniach, także tego samego dnia.
_PRZESUNIECIE_ID_RAPORTOW = 2 * 10**9

#: Kod wyjątku, gdy moduł stawek roku nie niesie limitu. Program nie zgaduje
#: limitu: bez niego nie ma oceny, a wołający to zgłasza.
_KOD_BRAK_STAWEK = "podatki.brak_stawek_dla_roku"

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class Przekroczenie:
    """Czynność, po której suma sprzedaży roku przekroczyła limit.

    `data` to dzień obowiązku podatkowego (art. 19a). Od tego dnia zwolnienie
    traci moc i cała czynność podlega VAT. `numer` wskazuje ją w rejestrze,
    `id` to id wiersza rejestru w porządku `_wiersze_roku` (w tym samym dniu wiersz o mniejszym id jest przed
    przekroczeniem), `netto` to jej podstawa, `suma` to suma narastająco po niej, `limit` to
    limit roku po proporcji z art. 113 ust. 9."""

    numer: str
    id: int
    data: date
    netto: Decimal
    suma: Decimal
    limit: Decimal

    def zdanie(self) -> str:
        """Czynność jednym zdaniem, np. „Sprzedaż FV/2026/9 z dnia wskazanego w rejestrze
        (20 000,00 zł netto) przekroczyła limit: suma narastająco 240 000,01 z 240 000,00 zł”."""
        return (
            f"Sprzedaż {self.numer} z dnia {self.data.isoformat()} "
            f"({formatuj_kwote(self.netto)} zł netto) przekroczyła limit: suma narastająco "
            f"{formatuj_kwote(self.suma)} z {formatuj_kwote(self.limit)} zł"
        )


@dataclass(frozen=True)
class UtrataWRoku:
    """Zwolnienie straciło moc w tym roku od czynności `przekroczenie`.

    `zadeklarowany_od` to początek VAT z profilu podatkowego obejmującego
    późniejszy okres (None, gdy profil nie zawiera rejestracji w ogóle).
    `spozniona` jest True, gdy VAT-R nie była zgłoszona przed dniem utraty:
    brak deklaracji albo jej początek przypada po tym dniu. Program nie zna
    daty złożenia VAT-R, więc przyjmuje początek z profilu jako zgłoszony
    przed tym dniem, gdy przypada na dzień utraty lub wcześniej."""

    przekroczenie: Przekroczenie
    zadeklarowany_od: date | None
    spozniona: bool


@dataclass(frozen=True)
class NieustalonaUtrata:
    """Przekroczenie w roku, ale program nie wie, czym firma była w dniu utraty.

    Konfiguracja mówi „czynny", a żaden wpis obejmujący dzień przekroczenia nie
    istnieje: u firmy profil podatkowy, u spółki wpis kartoteki statusu VAT. Program
    nie zgaduje „czynny od 1 stycznia", tylko pokazuje to jako pozycję do rozstrzygnięcia."""

    przekroczenie: Przekroczenie
    #: Powód, gdy niepewność nie wynika z profilu, tylko z danych sprzedaży (`_niepewna_sprzedaz_skladnika`).
    powod: str | None = None

    def zdanie(self, *, spolka: bool, status_w_configu: bool) -> str:
        """Przekroczenie i brak wpisu obejmującego dzień: program nie orzeka o utracie.

        `spolka` mówi, czym jest ten wpis. Spółka nie ma profilu podatkowego (`zapisz_profil_podatkowy`
        odmawia), tylko kartotekę statusu VAT, więc zdanie wskazuje kartotekę i nie wspomina o profilu."""
        if self.powod is not None:
            return self.przekroczenie.zdanie() + ". " + self.powod
        dzien = self.przekroczenie.data.isoformat()
        if spolka:
            return (
                self.przekroczenie.zdanie()
                + f". Żaden wpis kartoteki statusu VAT spółki nie obejmuje dnia {dzien}, a "
                f"{_zdanie_o_statusie_z_configu(status_w_configu)}. Bez wpisu nie wiadomo, czy zwolnienie działało "
                "w tym dniu, więc program nie orzeka o utracie."
            )
        return (
            self.przekroczenie.zdanie()
            + f". Żaden profil podatkowy nie obejmuje dnia {dzien}, a "
            f"{_zdanie_o_statusie_z_configu(status_w_configu)}. Bez profilu nie wiadomo, czy zwolnienie działało "
            "w tym dniu, więc program nie orzeka o utracie."
        )


@dataclass(frozen=True)
class LicznikZwolnienia:
    """Zużycie rocznego limitu zwolnienia z VAT.

    `limit` jest już po proporcji z art. 113 ust. 9. `uzycie` to suma podstaw
    netto rejestru sprzedaży roku, bez wyłączeń z ust. 2. `utrata` jest
    ustawiona, gdy w tym roku zwolnienie straciło moc."""

    rok: int
    limit: Decimal
    uzycie: Decimal
    utrata: UtrataWRoku | None = None
    #: Część `uzycie` z przychodu KPiR bez faktury; program nie odróżnia jej od sprzedaży, więc pokazuje ją osobno.
    w_tym_bez_faktury: Decimal = Decimal("0")
    #: Netto faktur do paragonu roku poza sumą (art. 109 ust. 3d): kwotę pokazuje się przy limicie, bo program nie wie,
    #: który raport kasy obejmuje który paragon.
    fp_poza_suma: Decimal = Decimal("0")

    def zdanie_bez_faktury(self) -> str:
        """Zdanie o części `uzycie` z przychodu KPiR bez faktury i o fakturach do paragonu poza sumą, albo `""`, gdy ich nie ma. Program nie odróżnia
        tej sprzedaży od sprzedaży z faktur w sumie, więc mówi, ile jej jest; dla ryczałtu to przychód ewidencji."""
        zdanie = ""
        if self.w_tym_bez_faktury != _ZERO:
            zdanie += (
                f" W tym {formatuj_kwote(self.w_tym_bez_faktury)} zł przychodu zaksięgowanego w KPiR albo w ewidencji ryczałtu bez faktury "
                "(program nie rozróżnia tej sprzedaży od sprzedaży z faktur w sumie)."
            )
        if self.fp_poza_suma != _ZERO:
            zdanie += (
                f" Faktury do paragonu na {formatuj_kwote(self.fp_poza_suma)} zł nie są w sumie, bo w ich miesiącu "
                "jest raport kasy RO. Program nie wie, który raport obejmuje który paragon: jeśli paragonu "
                "nie ma w raporcie, limit jest zaniżony o tę kwotę."
            )
        return zdanie

    @property
    def procent(self) -> Decimal | None:
        """Zużycie w procentach limitu, w dół do pełnego procentu (w górę
        twierdziłoby o zużyciu, którego nie ma). `None` dla zerowego limitu."""
        if self.limit == _ZERO:
            return None
        return (self.uzycie / self.limit * 100).quantize(Decimal("1"), rounding=ROUND_DOWN)

    @property
    def poziom(self) -> str:
        """Jeden z `POZIOMY`."""
        if self.uzycie >= self.limit:
            return "przekroczony"
        if self.uzycie >= self.limit * PROG_ALARMU:
            return "alarm"
        if self.uzycie >= self.limit * PROG_OSTRZEZENIA:
            return "ostrzezenie"
        return "cisza"

    def zdanie_naruszenia(self) -> str:
        """Liczby pozycji skrzynki jednym napisem, np. „sprzedaż narastająco
        w 2026 r. doszła 84% limitu zwolnienia z VAT (115 000,00 z 136 986,30 zł)"."""
        procent = self.procent
        procent_tekst = "" if procent is None else f" {procent:.0f}%"
        return (
            f"Sprzedaż narastająco w {self.rok} r. doszła{procent_tekst} limitu "
            f"zwolnienia z VAT ({formatuj_kwote(self.uzycie)} z "
            f"{formatuj_kwote(self.limit)} zł)"
        )


@dataclass(frozen=True)
class UtrataPrawaWRoku:
    """Prawo do zwolnienia utracone w roku poprzednim: w `rok` zwolnienie z art. 113
    ust. 1 nie przysługuje od 1 stycznia, bo suma roku `rok_utraty` przekroczyła
    limit. `limit` to limit roku utraty po proporcji z ust. 9. Ponowne
    skorzystanie ze zwolnienia jest możliwe najwcześniej od 1 stycznia
    `najwczesniejszy_powrot` (art. 113 ust. 11)."""

    rok: int
    rok_utraty: int
    suma: Decimal
    limit: Decimal

    @property
    def procent(self) -> Decimal:
        """Zużycie limitu w roku utraty, w dół do pełnego procentu. Suma jest tu
        większa od limitu, więc wynik zawsze ma sens."""
        if self.limit == _ZERO:
            return Decimal("100")
        return (self.suma / self.limit * 100).quantize(Decimal("1"), rounding=ROUND_DOWN)

    @property
    def najwczesniejszy_powrot(self) -> int:
        """Prawo utracone w roku R wraca najwcześniej 1 stycznia R+2 (art. 113 ust. 11)."""
        return self.rok_utraty + 2

    def zdanie_naruszenia(self) -> str:
        """Liczby pozycji skrzynki o roku utraty, w tej samej postaci co
        `LicznikZwolnienia.zdanie_naruszenia`."""
        return (
            f"Sprzedaż narastająco w {self.rok_utraty} r. doszła "
            f"{self.procent:.0f}% limitu zwolnienia z VAT "
            f"({formatuj_kwote(self.suma)} z {formatuj_kwote(self.limit)} zł)"
        )


def limit_roku(rok: int) -> Decimal:
    """Limit z art. 113 ust. 1 dla roku, z rejestru reguł na 1 stycznia roku.

    Nie przez moduł stawek roku: moduł niesie stawki osoby fizycznej, więc brak
    jednej z nich (np. PIT) odmówiłby limitu także spółce, która PIT nie płaci.
    Limit jest roczny (okno 1.01–31.12), więc każdy dzień roku daje tę samą kwotę,
    a 1 stycznia to początek roku z art. 113 ust. 9. Brak reguły na ten rok to
    `podatki.brak_stawek_dla_roku` z nazwą klucza i źródłem: program nie zgaduje
    limitu (reguła twarda 5), bo zgadnięty byłby po cichu za niski albo za wysoki."""
    try:
        return rejestr_regul.wartosc(
            rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113, date(rok, 1, 1)
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_reguly":
            raise
        raise PodatkiError(
            f"Brak limitu zwolnienia z VAT na {rok} r. w rejestrze reguł. {blad}",
            kod="podatki.brak_stawek_dla_roku",
        ) from blad


def _limit_w_proporcji(limit: Decimal, data_rozpoczecia: date, rok: int) -> Decimal:
    """Limit roku pomniejszony proporcją z art. 113 ust. 9, gdy działalność
    zaczyna się w trakcie roku. Ustawa nie wskazuje metody, więc program liczy
    dniami: od dnia rozpoczęcia (włącznie) do 31 grudnia, dzielone przez dni
    roku, z zaokrągleniem do grosza HALF_UP. Działalność rozpoczęta przed rokiem
    dostaje limit pełny, a rozpoczęta po końcu roku zero."""
    start_roku = date(rok, 1, 1)
    koniec_roku = date(rok, 12, 31)
    if data_rozpoczecia <= start_roku:
        return limit
    if data_rozpoczecia > koniec_roku:
        return _ZERO.quantize(_GROSZ)
    dni_dzialalnosci = (koniec_roku - data_rozpoczecia).days + 1
    dni_roku = (date(rok + 1, 1, 1) - start_roku).days
    return (limit * dni_dzialalnosci / dni_roku).quantize(_GROSZ, ROUND_HALF_UP)


def _suma_wierszy_sprzedazy(wiersze: list[sqlite3.Row]) -> Decimal:
    """Suma podstaw netto wierszy rejestru sprzedaży przez `Decimal` (SQLite `SUM`
    nad tekstem liczyłby na floatach)."""
    suma = _ZERO
    for wiersz in wiersze:
        for kolumna in _KOLUMNY_SPRZEDAZY:
            wartosc = wiersz[kolumna]
            if wartosc is not None:
                suma += wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))
    return suma.quantize(_GROSZ)


@dataclass(frozen=True)
class _Wiersz:
    id: int
    numer: str
    dzien: date
    netto: Decimal
    #: Przychód KPiR zaksięgowany bez faktury: nie ma wiersza rejestru sprzedaży.
    bez_faktury: bool = False


_ID_KPIR_BEZ_FAKTURY = -1_000_000_000
_ID_RYCZALT_BEZ_FAKTURY = -2_000_000_000

#: Raport kasy żywy: nie jest storniem i nie ma storna. Storno wpisuje się z `koryguje_dowod` i kwotami ze znakiem
#: minus, a para raport i storno wychodzi zerem, więc znika z listy przed liczeniem narastającym.
_RO_ZYWE_SQL = (
    "rk.koryguje_dowod IS NULL AND rk.dowod_sprzedazy NOT IN "
    "(SELECT koryguje_dowod FROM rejestr_vat_raport_kasy WHERE koryguje_dowod IS NOT NULL)"
)

#: Faktura do paragonu (FP) poza sumą tylko wtedy, gdy w miesiącu jej sprzedaży jest żywy raport RO (art. 109 ust. 3d):
#: paragon już jest w raporcie kasy. Bez raportu w tym miesiącu FP liczy się do sumy. Alias `r` to rejestr sprzedaży.
#: FP z miesiąca raportu w ocenie raportu, który dopiero ma się zapisać: wyłączone jak przy żywym RO.
_FP_W_MIESIACU_SQL = "(COALESCE(r.typ_dokumentu, '') = 'FP' AND r.okres = ?)"


def _parametry_miesiaca(miesiac_raportu: str | None) -> tuple[str, ...]:
    """Parametr `_FP_W_MIESIACU_SQL`: dla oceny bez raportu w miesiącu nic nie wyłącza, więc warunek
    dostaje miesiąc, którego nie ma w rejestrze (pusty napis)."""
    return (miesiac_raportu if miesiac_raportu is not None else "",)


_FP_POZA_SUMA_SQL = (
    "(COALESCE(r.typ_dokumentu, '') = 'FP' AND EXISTS "
    f"(SELECT 1 FROM rejestr_vat_raport_kasy rk WHERE rk.okres = r.okres AND {_RO_ZYWE_SQL}))"
)


@dataclass
class _GrupaBezFaktury:
    """Jedna grupa przychodu bez faktury: wpisy KPiR z tym samym dowodem albo jeden wpis ryczałtu. `dzien` to tekst
    `RRRR-MM-DD` z bazy, a `min` na takim tekście daje ten sam wynik co na datach."""

    id: int
    dzien: str
    numer: str
    netto: Decimal


def _przychody_bez_faktury(
    conn: sqlite3.Connection, *, rok: int | None = None, okresy: tuple[str, ...] = ()
) -> tuple[_Wiersz, ...]:
    """Przychód bez faktury z KPiR (kol. 9) i z ewidencji ryczałtu za `rok` albo za miesiące `okresy`.

    Wpisy z tym samym dowodem idą razem: ujemny wpis KPiR z dowodem wpisu pierwotnego, a w ryczałcie korekta
    z `korygowany_id`. Para dająca zero znika, a dzień grupy to dzień wpisu pierwotnego. Wpis KPiR zbycia składnika
    (wyłączenie ze składki) nie jest obrotem (art. 113 ust. 2 pkt 3), więc go pomija. Id są ujemne i unikalne,
    więc sortują się przed fakturami tego dnia i nie zlewają się w pętli o niepewnej sprzedaży."""
    warunek_kpir: str
    warunek_ryczalt: str
    parametry_kpir: tuple[object, ...]
    parametry_ryczalt: tuple[object, ...]
    if rok is not None:
        warunek_kpir, parametry_kpir = "k.rok = ?", (rok,)
        warunek_ryczalt, parametry_ryczalt = "substr(r.data_uzyskania, 1, 4) = ?", (f"{rok:04d}",)
    elif okresy:
        znaki = ", ".join("?" for _ in okresy)
        warunek_kpir, parametry_kpir = f"k.miesiac IN ({znaki})", tuple(okresy)
        warunek_ryczalt, parametry_ryczalt = f"substr(r.data_uzyskania, 1, 7) IN ({znaki})", tuple(okresy)
    else:
        return ()
    kpir = conn.execute(
        "SELECT k.id, k.data_zdarzenia, k.kol4_nr_dowodu, k.kol9_wartosc_sprzedanych_towarow FROM kpir_wpis k "
        f"WHERE {warunek_kpir} AND k.zrodlo_typ = 'faktura_sprzedazy' AND k.zrodlo_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_sprzedaz r WHERE r.dowod_sprzedazy = k.kol4_nr_dowodu) "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_raport_kasy rk WHERE rk.dowod_sprzedazy = k.kol4_nr_dowodu) "
        "AND NOT EXISTS (SELECT 1 FROM wylaczenie_ze_skladki w "
        "WHERE w.kpir_wpis_id = k.id AND w.srodek_trwaly_id IS NOT NULL) "
        "ORDER BY k.data_zdarzenia, k.id",
        parametry_kpir,
    ).fetchall()
    ryczalt = conn.execute(
        "SELECT r.id, r.data_uzyskania, r.numer_dowodu, r.kwota FROM ryczalt_przychod r "
        f"WHERE r.korygowany_id IS NULL AND {warunek_ryczalt} "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_sprzedaz s WHERE s.dowod_sprzedazy = r.numer_dowodu) "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_raport_kasy rk WHERE rk.dowod_sprzedazy = r.numer_dowodu) "
        "ORDER BY r.data_uzyskania, r.id",
        parametry_ryczalt,
    ).fetchall()
    korekty: dict[int, Decimal] = {}
    for korygowany, kwota in conn.execute(
        "SELECT korygowany_id, kwota FROM ryczalt_przychod WHERE korygowany_id IS NOT NULL"
    ).fetchall():
        korekty[int(korygowany)] = korekty.get(int(korygowany), _ZERO) + Decimal(str(kwota))
    grupy: dict[str, _GrupaBezFaktury] = {}
    for kid, dzien, dowod, kwota in kpir:
        klucz = f"d:{dowod}" if dowod else f"k:{kid}"
        grupa = grupy.get(klucz)
        if grupa is None:
            grupa = _GrupaBezFaktury(
                id=_ID_KPIR_BEZ_FAKTURY - int(kid),
                dzien=dzien,
                numer=dowod or "KPiR bez faktury",
                netto=_ZERO,
            )
            grupy[klucz] = grupa
        grupa.id = max(grupa.id, _ID_KPIR_BEZ_FAKTURY - int(kid))
        grupa.dzien = min(grupa.dzien, dzien)
        grupa.netto += Decimal(str(kwota))
    for rid, dzien, numer, kwota in ryczalt:
        netto = Decimal(str(kwota)) + korekty.get(int(rid), _ZERO)
        grupy[f"r:{rid}"] = _GrupaBezFaktury(
            id=_ID_RYCZALT_BEZ_FAKTURY - int(rid), dzien=dzien, numer=str(numer), netto=netto
        )
    wyniki = [
        _Wiersz(id=g.id, numer=g.numer, dzien=date.fromisoformat(g.dzien), netto=g.netto, bez_faktury=True)
        for g in grupy.values()
        if g.netto != _ZERO
    ]
    return tuple(sorted(wyniki, key=lambda w: (w.dzien, w.id)))


def _wiersze_bez_faktury(conn: sqlite3.Connection, rok: int) -> tuple[_Wiersz, ...]:
    """Przychód bez faktury roku `rok` (`_przychody_bez_faktury`). Gdy numer dowodu już jest w rejestrze, sprzedaż jest
    tam zarejestrowana i nie liczy się drugi raz."""
    return _przychody_bez_faktury(conn, rok=rok)


def _suma_bez_faktury_okresow(conn: sqlite3.Connection, okresy: tuple[str, ...]) -> Decimal:
    """Suma przychodu bez faktury w miesiącach `RRRR-MM` (ryczałt datuje się miesiącem uzyskania, KPiR miesiącem zdarzenia)."""
    return _suma(_przychody_bez_faktury(conn, okresy=okresy))


def _wiersze_roku(
    conn: sqlite3.Connection, rok: int, *, miesiac_raportu: str | None = None
) -> tuple[_Wiersz, ...]:
    """Wiersze rejestru sprzedaży roku w kolejności dnia obowiązku VAT.

    Dzień liczy `podatki.momenty.data_obowiazku_vat` tak samo jak okres w
    `rejestr_vat`, więc dzień przekroczenia zgadza się z okresem w JPK. W tym
    samym dniu kolejność to kolejność zasilenia rejestru (id). Kwoty są tekstem
    z groszami, więc sumuje się je w `Decimal`, a nie w SQLite (tam float
    rozstrzygałby o alarmie przy kwocie 240 000 zł)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT r.id, r.dowod_sprzedazy, r.data_wystawienia, r.data_sprzedazy, "
        "f.usluga_budowlana, f.tryb_vat, f.usluga_art19a_5pkt4, f.termin_platnosci, f.nabywca_rodzaj_id, f.typ_korekty, "
        f"{', '.join('r.' + k for k in _KOLUMNY_SPRZEDAZY)} "
        "FROM rejestr_vat_sprzedaz r "
        "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
        f"WHERE r.okres LIKE ? AND NOT {_FP_POZA_SUMA_SQL} "
        f"AND NOT {_FP_W_MIESIACU_SQL} "
        f"AND {rv_model.wylaczenie_dostawy_srodka_sql('r')}",
        (f"{rok:04d}-%", *_parametry_miesiaca(miesiac_raportu)),
    ).fetchall()
    wyniki: list[_Wiersz] = []
    for wiersz in wiersze:
        # Korekta typu 2 (FA(3) TypKorekty 2) ma skutek w dacie wystawienia korekty, a nie w dacie sprzedaży pierwotnej,
        # więc przy niej data sprzedaży z kopii pierwotnej nie decyduje o miesiącu limitu.
        if wiersz["typ_korekty"] == 2:
            wykonanie = date.fromisoformat(wiersz["data_wystawienia"])
        else:
            wykonanie = date.fromisoformat(wiersz["data_sprzedazy"] or wiersz["data_wystawienia"])
        dzien = podatki_momenty.data_obowiazku_vat(
            wykonanie,
            date.fromisoformat(wiersz["data_wystawienia"]),
            usluga_budowlana=podatki_momenty.znacznik_budowlany_wiaze(
                usluga_budowlana=bool(wiersz["usluga_budowlana"]), tryb_vat=wiersz["tryb_vat"]
            ),
            nabywca_rodzaj_id=wiersz["nabywca_rodzaj_id"],
            usluga_art19a_5pkt4=bool(wiersz["usluga_art19a_5pkt4"]),
            termin_platnosci=(
                date.fromisoformat(wiersz["termin_platnosci"]) if wiersz["termin_platnosci"] else None
            ),
        )
        netto = _ZERO
        for kolumna in _KOLUMNY_SPRZEDAZY:
            wartosc = wiersz[kolumna]
            if wartosc is not None:
                netto += Decimal(str(wartosc))
        wyniki.append(
            _Wiersz(
                id=int(wiersz["id"]),
                numer=str(wiersz["dowod_sprzedazy"]),
                dzien=dzien,
                netto=netto,
            )
        )
    # Przemieszczenie własnego towaru do innego państwa UE (art. 13 ust. 3) wlicza się do wartości
    # sprzedaży od 1.01.2027 (art. 113 ust. 1a) w roku dokonania czynności, czyli według dnia przemieszczenia.
    # Kolumna `okres` to miesiąc obowiązku JPK (15. dzień następnego miesiąca), więc WDT z grudnia
    # wpada w styczniu następnego roku i nie może służyć do wyboru roku limitu.
    if rok >= ROK_PRZEMIESZCZENIA_W_LIMICIE:
        for przem in conn.execute(
            "SELECT id, dowod_sprzedazy, data_przemieszczenia, k_21 FROM rejestr_vat_przemieszczenie "
            "WHERE rodzaj = 'wdt' AND anulowany_powod IS NULL AND data_przemieszczenia LIKE ?",
            (f"{rok:04d}-%",),
        ).fetchall():
            wyniki.append(
                _Wiersz(
                    # Id przemieszczeń po przesunięciu poza zakres id sprzedaży, żeby sortowanie było jednoznaczne.
                    id=_PRZESUNIECIE_ID_PRZEMIESZCZEN + int(przem[0]),
                    numer=str(przem[1]),
                    dzien=date.fromisoformat(przem[2]),
                    netto=Decimal(str(przem[3])),
                )
            )
    # Raport kasy (RO) to sprzedaż bez faktury we wszystkich stawkach, także zwolnionej (art. 113 ust. 1). Storno
    # (wiersz z minusem) stoi w miesiącu raportu, więc para raport i storno wychodzi zerem.
    for raport in conn.execute(
        "SELECT rk.id, rk.dowod_sprzedazy, rk.data_raportu, rk.netto FROM rejestr_vat_raport_kasy rk "
        f"WHERE rk.data_raportu LIKE ? AND {_RO_ZYWE_SQL}",
        (f"{rok:04d}-%",),
    ).fetchall():
        wyniki.append(
            _Wiersz(
                id=_PRZESUNIECIE_ID_RAPORTOW + int(raport[0]),
                numer=str(raport[1]),
                dzien=date.fromisoformat(raport[2]),
                netto=Decimal(str(raport[3])),
            )
        )
    wyniki.extend(_wiersze_bez_faktury(conn, rok))
    return tuple(sorted(wyniki, key=lambda w: (w.dzien, w.id)))


def _suma(wiersze: tuple[_Wiersz, ...]) -> Decimal:
    suma = _ZERO
    for wiersz in wiersze:
        suma += wiersz.netto
    return suma.quantize(_GROSZ)


def ostatni_miesiac_sprzedazy(conn: sqlite3.Connection, rok: int) -> int:
    """Numer ostatniego miesiąca roku z wierszem rejestru sprzedaży (0, gdy wierszy nie
    ma). Miesiąc z wierszem wchodzi do zużycia jako wpisany, więc prognoza dolicza tempo
    dopiero od następnego miesiąca."""
    okres = conn.execute(
        "SELECT MAX(okres) FROM (SELECT okres FROM rejestr_vat_sprzedaz WHERE okres LIKE ? "
        "UNION ALL SELECT okres FROM rejestr_vat_raport_kasy WHERE okres LIKE ?)",
        (f"{rok:04d}-%", f"{rok:04d}-%"),
    ).fetchone()[0]
    ostatni = int(okres[5:7]) if okres else 0
    return max([ostatni, *(w.dzien.month for w in _wiersze_bez_faktury(conn, rok))])


def sprzedaz_okresow(conn: sqlite3.Connection, okresy: tuple[str, ...]) -> Decimal:
    """Suma podstaw netto rejestru sprzedaży za podane okresy 'RRRR-MM'. Tempo
    osi progów liczy się z zamkniętych miesięcy, nie z całego roku. FP i pary raportu z storno
    liczą się tak samo jak w `_wiersze_roku`."""
    if not okresy:
        return _ZERO.quantize(_GROSZ)
    znaki = ", ".join("?" for _ in okresy)
    wiersze = conn.execute(
        f"SELECT {', '.join('r.' + k for k in _KOLUMNY_SPRZEDAZY)} FROM rejestr_vat_sprzedaz r "
        f"WHERE r.okres IN ({znaki}) AND NOT {_FP_POZA_SUMA_SQL} "
        f"AND {rv_model.wylaczenie_dostawy_srodka_sql('r')}",
        tuple(okresy),
    ).fetchall()
    raporty = conn.execute(
        f"SELECT rk.netto FROM rejestr_vat_raport_kasy rk WHERE rk.okres IN ({znaki}) AND {_RO_ZYWE_SQL}",
        tuple(okresy),
    )
    netto_raportow = sum((Decimal(str(netto)) for (netto,) in raporty.fetchall()), _ZERO)
    return (
        _suma_wierszy_sprzedazy(wiersze) + _suma_bez_faktury_okresow(conn, okresy) + netto_raportow.quantize(_GROSZ)
    )


def _pierwsze_przekroczenie(wiersze: tuple[_Wiersz, ...], limit: Decimal) -> Przekroczenie | None:
    """Pierwsza czynność, po której suma narastająco jest WYŻSZA od limitu.

    Równość z limitem nie przekracza go (art. 113 ust. 1 „nie przekroczyła"),
    więc porównanie jest ścisłe. Kolejne czynności nie zmieniają dnia utraty."""
    suma = _ZERO
    for wiersz in wiersze:
        suma += wiersz.netto
        if suma > limit:
            return Przekroczenie(
                numer=wiersz.numer,
                id=wiersz.id,
                data=wiersz.dzien,
                netto=wiersz.netto,
                suma=suma.quantize(_GROSZ),
                limit=limit,
            )
    return None


def _poczatek_czynnosci(profile: tuple[podatki_status_vat.OkresVat, ...], indeks: int) -> date:
    """Początek nieprzerwanego ciągu profili „czynny" kończącego się na profilu
    `indeks`. Dwa sąsiednie profile „czynny" to jeden okres VAT, więc zmiana
    danych w połowie okresu nie przesuwa początku VAT."""
    poczatek = profile[indeks].obowiazuje_od
    i = indeks
    while i > 0:
        poprzedni = profile[i - 1]
        if (
            poprzedni.status_vat != "czynny"
            or poprzedni.obowiazuje_do is None
            or poprzedni.obowiazuje_do + timedelta(days=1) != profile[i].obowiazuje_od
        ):
            break
        poczatek = poprzedni.obowiazuje_od
        i -= 1
    return poczatek


def _ocena_w_roku(
    cfg: Konfiguracja,
    profile: tuple[podatki_status_vat.OkresVat, ...],
    rok: int,
    przekroczenie: Przekroczenie,
) -> UtrataWRoku | NieustalonaUtrata | None:
    """Czy przekroczenie odebrało zwolnienie w `rok`. `None`: nie odebrało.

    Tak jest, gdy VAT obowiązywał już od 1 stycznia (rejestracja z poprzedniego
    roku) albo od początku miesiąca, który był przed dniem przekroczenia
    (skuteczna rezygnacja z art. 113 ust. 4). Wtedy zwolnienie nie ma czego
    tracić. W innym razie zwolnienie straciło moc od dnia przekroczenia
    (art. 113 ust. 5), nawet gdy VAT-R przyszła później."""
    d = przekroczenie.data
    indeks = next((i for i, p in enumerate(profile) if p.obowiazuje(d)), None)
    if indeks is None:
        if podatki_profil.status_vat_z_configu(cfg) == "niezarejestrowany":
            # Config mówi wprost: VAT-R na dzień przekroczenia nie było. Profil
            # może jednak zaczynać VAT później, więc `zadeklarowany_od` czyta
            # to samo wyszukiwanie co gałąź zwolniona niżej; inaczej skrzynka
            # udawałaby, że rejestracji nie ma w ogóle.
            pozniejszy = next(
                (p.obowiazuje_od for p in profile if p.status_vat == "czynny" and p.obowiazuje_od > d),
                None,
            )
            return UtrataWRoku(przekroczenie=przekroczenie, zadeklarowany_od=pozniejszy, spozniona=True)
        return NieustalonaUtrata(przekroczenie=przekroczenie)
    biezacy = profile[indeks]
    if biezacy.status_vat == "czynny":
        poczatek = _poczatek_czynnosci(profile, indeks)
        if poczatek < date(rok, 1, 1):
            return None
        if poczatek.day == 1:
            return None
        return UtrataWRoku(przekroczenie=przekroczenie, zadeklarowany_od=poczatek, spozniona=False)
    pozniejszy = next(
        (p.obowiazuje_od for p in profile if p.status_vat == "czynny" and p.obowiazuje_od > d),
        None,
    )
    return UtrataWRoku(przekroczenie=przekroczenie, zadeklarowany_od=pozniejszy, spozniona=True)


@dataclass(frozen=True)
class _Rok:
    limit: Decimal
    wiersze: tuple[_Wiersz, ...]
    suma: Decimal
    przekroczenie: Przekroczenie | None
    ocena: UtrataWRoku | NieustalonaUtrata | None
    #: Część `suma` z przychodu KPiR bez faktury, pokazywana osobno.
    bez_faktury: Decimal
    #: Netto faktur do paragonu poza sumą (art. 109 ust. 3d): ich sprzedaż jest w raporcie kasy, a program nie wie,
    #: który raport obejmuje który paragon, więc kwotę pokazuje przy limicie.
    fp_poza_suma: Decimal = Decimal("0")


def _niepewne_skladniki(conn: sqlite3.Connection, rok: int) -> dict[int, str]:
    """Wiersze rejestru roku, których faktura jest zbyciem składnika majątkowego i ma kilka pozycji.
    Kwota składnika jest nieznana, a cała faktura wchodzi do sumy. Zwraca id wiersza i numer faktury."""
    return {
        int(wiersz[0]): str(wiersz[1])
        for wiersz in conn.execute(
            "SELECT r.id, r.dowod_sprzedazy FROM rejestr_vat_sprzedaz r "
            f"WHERE r.okres LIKE ? AND {rv_model.zbycie_wielopozycyjne_sql('r')}",
            (f"{rok:04d}-%",),
        ).fetchall()
    }


def _niepewna_sprzedaz_skladnika(
    conn: sqlite3.Connection, rok: int, wiersze: tuple[_Wiersz, ...], przekroczenie: Przekroczenie
) -> str | None:
    """Powod, gdy przed dniem przekroczenia (włącznie) jest zbycie składnika fakturą z kilkoma pozycjami.

    Taka faktura wchodzi do sumy w całości, bo program nie zna kwoty samego składnika, więc suma jest
    zawyżona i dzień przekroczenia może być wcześniejszy niż w rzeczywistości. Wtedy utraty nie orzeka się.
    Wiersze po przekroczeniu nie zmieniają dnia utraty, więc nie są tu brane pod uwagę. `None`: nic takiego nie ma."""
    niepewne = _niepewne_skladniki(conn, rok)
    for wiersz in wiersze:
        if wiersz.id in niepewne:
            return (
                f"Faktura {niepewne[wiersz.id]} ma kilka pozycji i jest zbyciem składnika majątkowego. "
                "Program nie zna kwoty składnika, a suma zawiera całą fakturę, więc nie orzeka "
                "o utracie zwolnienia z tego powodu."
            )
        if wiersz.id == przekroczenie.id:
            break
    return None


def _suma_fp(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Netto faktur do paragonu (FP) roku poza sumą limitu: w miesiącu ich sprzedaży jest żywy raport kasy, który
    już je obejmuje. Ta sama reguła co w `_wiersze_roku` i `sprzedaz_okresow`."""
    suma = _ZERO
    for wiersz in conn.execute(
        f"SELECT {', '.join('r.' + k for k in _KOLUMNY_SPRZEDAZY)} FROM rejestr_vat_sprzedaz r "
        f"WHERE r.okres LIKE ? AND {_FP_POZA_SUMA_SQL} "
        f"AND {rv_model.wylaczenie_dostawy_srodka_sql('r')}",
        (f"{rok:04d}-%",),
    ).fetchall():
        for wartosc in wiersz:
            if wartosc is not None:
                suma += Decimal(str(wartosc))
    return suma.quantize(_GROSZ)


def _rok(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, miesiac_raportu: str | None = None) -> _Rok:
    """Limit, wiersze, suma i ocena utraty jednego roku. Rzuca `PodatkiError`,
    gdy moduł stawek roku nie niesie limitu."""
    limit = _limit_w_proporcji(limit_roku(rok), cfg.data_rozpoczecia, rok)
    wiersze = _wiersze_roku(conn, rok, miesiac_raportu=miesiac_raportu)
    przekroczenie = _pierwsze_przekroczenie(wiersze, limit)
    ocena = None
    if przekroczenie is not None:
        ocena = _ocena_w_roku(cfg, _profile_rosnaco(conn), rok, przekroczenie)
        powod = _niepewna_sprzedaz_skladnika(conn, rok, wiersze, przekroczenie)
        if powod is not None and isinstance(ocena, UtrataWRoku):
            ocena = NieustalonaUtrata(przekroczenie=przekroczenie, powod=powod)
    return _Rok(
        limit=limit,
        wiersze=wiersze,
        suma=_suma(wiersze),
        przekroczenie=przekroczenie,
        ocena=ocena,
        bez_faktury=_suma(tuple(w for w in wiersze if w.bez_faktury)),
        fp_poza_suma=_suma_fp(conn, rok),
    )


def _profile_rosnaco(conn: sqlite3.Connection) -> tuple[podatki_status_vat.OkresVat, ...]:
    return tuple(sorted(podatki_status_vat.okresy(conn), key=lambda p: p.obowiazuje_od))


def _limit_roku_poprzedniego(cfg: Konfiguracja, rok: int) -> Decimal:
    """Próg roku `rok` przy sprawdzaniu roku poprzedniego. Rok 2025 ma próg
    przejściowy z art. 2 ust. 1 i 2 Dz.U. 2025 poz. 896 (240 000 zł, w proporcji
    dla startu w 2025 r.). Ten próg jest w ustawie, więc nie czyta modułu
    stawek 2025: takiego modułu nie ma, a przy `brak_stawek` sprawdzenie po cichu
    by się nie odbyło."""
    if rok == 2025:
        return _limit_w_proporcji(_LIMIT_2025_PRZEJSCIOWY, cfg.data_rozpoczecia, rok)
    return _limit_w_proporcji(limit_roku(rok), cfg.data_rozpoczecia, rok)


def _czynny_od_poczatku_roku(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy profil albo kartoteka mówi, że VAT obowiązywał 1 stycznia `rok`."""
    okres = podatki_status_vat.na_dzien(conn, date(rok, 1, 1))
    return okres is not None and okres.status_vat == "czynny"


def utrata_z_roku_poprzedniego(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int
) -> UtrataPrawaWRoku | NieustalonaUtrata | None:
    """Zwolnienie z art. 113 ust. 1 nie przysługuje w `rok`, bo suma roku `rok - 1`
    przekroczyła limit (ust. 1 i 11). Jedno źródło dla licznika, statusu na dzień,
    ostrzeżenia przy fakturze, skrzynki i osi progu.

    Odpowiedź nie zależy od statusu na dziś: rejestracja VAT-R po dniu utraty
    nie przywraca zwolnienia (ust. 11), a `status_vat_na_dzien` czyta statusy
    dni sprzed rejestracji. Brak stawek roku poprzedniego też `None`, a nie
    zgadywany wynik. `NieustalonaUtrata` z powodem: suma przekracza limit tylko razem
    z fakturami z kilkoma pozycjami, które są zbyciem składnika; bez nich mieści się w limicie."""
    if cfg.data_rozpoczecia.year > rok - 1:
        return None
    # VAT obowiązywał już 1 stycznia `rok`: zwolnienia w tym roku nie ma, więc nie ma czego utracić.
    # Liczy się profil roku `rok`, a nie roku poprzedniego: sprzedaż ponad limit odbiera zwolnienie,
    # jeśli od 1 stycznia `rok` firma jest zwolniona (art. 113 ust. 1 ustawy o VAT).
    if _czynny_od_poczatku_roku(conn, rok):
        return None
    try:
        limit_poprzedni = _limit_roku_poprzedniego(cfg, rok - 1)
        wiersze = _wiersze_roku(conn, rok - 1)
    except PodatkiError as blad:
        if blad.kod != _KOD_BRAK_STAWEK:
            raise
        return None
    # Rozstrzyga wartość sprzedaży całego roku, a nie najwyższy stan w ciągu roku: korekta zmniejszająca z tego
    # samego roku może sprowadzić sumę do limitu i wtedy zwolnienie w `rok` przysługuje (art. 113 ust. 1).
    if _suma(wiersze) <= limit_poprzedni:
        return None
    przekroczenie = _pierwsze_przekroczenie(wiersze, limit_poprzedni)
    if przekroczenie is None:
        return None
    niepewne = _niepewne_skladniki(conn, rok - 1)
    suma_bez_niepewnych = _suma(tuple(w for w in wiersze if w.id not in niepewne))
    if suma_bez_niepewnych <= limit_poprzedni:
        # Bez faktur ze zbyciem składnika suma mieści się w limicie, a z nimi go przekracza: program nie zna
        # kwoty składnika, więc nie orzeka o utracie w `rok`.
        numery = ", ".join(niepewne[w.id] for w in wiersze if w.id in niepewne)
        return NieustalonaUtrata(
            przekroczenie=przekroczenie,
            powod=(
                f"Zbycie składnika majątkowego w fakturze z kilkoma pozycjami w {rok - 1} r. ({numery}): "
                "program nie zna kwoty składnika, a suma zawiera całą fakturę. Bez takich faktur suma "
                f"mieści się w limicie, z nimi go przekracza, więc nie orzeka o utracie zwolnienia w {rok} r."
            ),
        )
    return UtrataPrawaWRoku(
        rok=rok,
        rok_utraty=rok - 1,
        suma=_suma(wiersze),
        limit=limit_poprzedni,
    )


def licznik(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, dzisiaj: date
) -> LicznikZwolnienia | UtrataPrawaWRoku | NieustalonaUtrata | None:
    """Zużycie limitu zwolnienia z VAT roku.

    Zwraca `UtrataPrawaWRoku` albo `NieustalonaUtrata` z powodem, gdy suma roku poprzedniego
    przekroczyła limit (zwolnienia nie ma od 1 stycznia `rok` albo nie wiadomo, czy go nie ma). W innym razie `LicznikZwolnienia`
    (z `utrata`, gdy zwolnienie straciło moc w `rok`), `NieustalonaUtrata`, gdy
    dzień utraty nie ma pokrycia w profilach, albo `None`.

    Dla czynnego dziś podatnika zwraca tylko utratę w roku: jego zwolnienie już
    nie działa, więc licznik zużycia byłby pozorem. Status czytany przez
    `podatki.profil.status_vat_biezacy` na `dzisiaj`."""
    utrata_poprzednia = utrata_z_roku_poprzedniego(cfg, conn, rok=rok)
    if utrata_poprzednia is not None:
        return utrata_poprzednia
    czynny = podatki_profil.status_vat_biezacy(cfg, conn, dzisiaj) == "czynny"
    try:
        dane = _rok(cfg, conn, rok)
    except PodatkiError as blad:
        if czynny and blad.kod == _KOD_BRAK_STAWEK:
            return None
        raise
    ocena = dane.ocena
    if isinstance(ocena, NieustalonaUtrata):
        return ocena
    if isinstance(ocena, UtrataWRoku):
        return LicznikZwolnienia(
            rok=rok, limit=dane.limit, uzycie=dane.suma, utrata=ocena,
            w_tym_bez_faktury=dane.bez_faktury,
            fp_poza_suma=dane.fp_poza_suma,
        )
    if czynny:
        return None
    return LicznikZwolnienia(
        rok=rok,
        limit=dane.limit,
        uzycie=dane.suma,
        w_tym_bez_faktury=dane.bez_faktury,
        fp_poza_suma=dane.fp_poza_suma,
    )


def status_vat_na_dzien(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> str:
    """Status VAT na `dzien`, z uwzględnieniem utraty zwolnienia w roku.

    Wartości: `czynny`, `zwolniony`, `niezarejestrowany` (jak w profilu),
    `utrata` (zwolnienie straciło moc, a VAT-R nie była zgłoszona przed dniem
    utraty) i `nieustalony` (program nie wie, czym firma była w tym dniu).
    Bez utraty w roku wynik to status z profilu na `dzien`."""
    utrata_poprzednia = utrata_z_roku_poprzedniego(cfg, conn, rok=dzien.year)
    if utrata_poprzednia is not None:
        return _status_z_roku_poprzedniego(conn, dzien, utrata_poprzednia)
    try:
        dane = _rok(cfg, conn, dzien.year)
    except PodatkiError as blad:
        if blad.kod != _KOD_BRAK_STAWEK:
            raise
        return podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    return _status_na_dzien(cfg, conn, dzien, dane)


def _status_z_roku_poprzedniego(
    conn: sqlite3.Connection, dzien: date, utrata: UtrataPrawaWRoku | NieustalonaUtrata
) -> str:
    """Status w roku po przekroczeniu limitu w roku poprzednim (art. 113 ust. 1 i 11).

    Zwolnienie nie przysługuje przez cały rok (nie tylko od 1 stycznia), więc status
    na `dzien` to status z profilu obowiązującego tego dnia: `czynny`, gdy VAT
    obowiązuje. Przy pewnej utracie pozostałe dni to `utrata` (zwolnienia nie ma, a VAT-R
    nie była zgłoszona przed dniem utraty, art. 96 ust. 5 pkt 2). Przy niepewnej ocenie program
    nie orzeka: `nieustalony`. Brak profilu obejmującego `dzien` to `nieustalony`."""
    okres = podatki_status_vat.na_dzien(conn, dzien)
    if okres is None:
        return "nieustalony"
    if okres.status_vat == "czynny":
        return "czynny"
    if isinstance(utrata, NieustalonaUtrata):
        return "nieustalony"
    return "utrata"


def _status_na_dzien(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date, dane: _Rok) -> str:
    ocena = dane.ocena
    if ocena is None:
        return podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    d = ocena.przekroczenie.data
    if dzien < d:
        return _deklarowany(cfg, conn, dzien) or "nieustalony"
    if isinstance(ocena, NieustalonaUtrata):
        return "nieustalony"
    return "utrata" if ocena.spozniona else "czynny"


def _deklarowany(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> str | None:
    """Status z profilu obejmującego `dzien`. Bez profilu: `niezarejestrowany`
    z konfiguracji (brak VAT-R jest tu pewny), a `czynny` z konfiguracji bez
    daty to `None`, bo nie wiadomo, od kiedy."""
    okres = podatki_status_vat.na_dzien(conn, dzien)
    if okres is not None:
        return okres.status_vat
    if podatki_profil.status_vat_z_configu(cfg) == "niezarejestrowany":
        return "niezarejestrowany"
    return None


def poziom_tekstem(poziom: str) -> str:
    """Poziom po polsku do tytułu pozycji skrzynki. Jedno źródło nazw, żeby
    okno, strona i CLI nazywały stopień zużycia tymi samymi słowami."""
    return {
        "ostrzezenie": "zbliża się do limitu zwolnienia z VAT",
        "alarm": "prawie wyczerpuje limit zwolnienia z VAT",
        "przekroczony": "przekroczył limit zwolnienia z VAT",
    }[poziom]


def _ro_zywy_w_miesiacu(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy w miesiącu `dzien` jest żywy raport kasy (`_RO_ZYWE_SQL`). Tak samo jak przy liczeniu sumy."""
    okres = f"{dzien.year:04d}-{dzien.month:02d}"
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT EXISTS (SELECT 1 FROM rejestr_vat_raport_kasy rk WHERE rk.okres = ? AND {_RO_ZYWE_SQL})", (okres,)
    ).fetchone()
    return wiersz is not None and int(wiersz[0]) == 1


def _netto_do_limitu(conn: sqlite3.Connection, dane: DaneFaktury) -> Decimal:
    """Netto faktury liczone do limitu zwolnienia. Dostawa własnego środka z jedną pozycją (art. 113 ust. 2 pkt 3)
    nie wchodzi do limitu. Z kilkoma pozycjami wchodzi w całości, bo program nie zna kwoty samego składnika.
    Faktura do paragonu nie wchodzi, gdy w miesiącu jej sprzedaży jest żywy raport kasy (ta sama reguła co w sumie)."""
    if dane.dostawa_srodka_trwalego is True and len(dane.pozycje) == 1:
        return Decimal("0")
    if dane.faktura_do_paragonu and _ro_zywy_w_miesiacu(conn, _dzien_obowiazku_faktury(dane)):
        return Decimal("0")
    return dane.netto


def _dzien_obowiazku_faktury(dane: DaneFaktury) -> date:
    """Dzień obowiązku podatkowego faktury (art. 19a), ten sam co okres w rejestrze."""
    wykonanie = dane.data_sprzedazy or dane.data_wystawienia
    return podatki_momenty.data_obowiazku_vat(
        wykonanie,
        dane.data_wystawienia,
        usluga_budowlana=podatki_momenty.znacznik_budowlany_wiaze(
            usluga_budowlana=dane.usluga_budowlana, tryb_vat=dane.tryb_vat
        ),
        nabywca_rodzaj_id=dane.nabywca.rodzaj_id,
        usluga_art19a_5pkt4=dane.usluga_art19a_5pkt4,
        termin_platnosci=dane.termin_platnosci,
    )


def _ostrzezenie_nieustalone_po_utracie(
    conn: sqlite3.Connection, dzien: date, utrata: UtrataPrawaWRoku | NieustalonaUtrata, *, spolka: bool
) -> tuple[str, ...]:
    """Ostrzeżenie dla faktury zwolnionej w roku po przekroczeniu limitu w roku poprzednim, gdy program
    nie wie, czy zwolnienie działa tego dnia. Znany status daje odmowę (`odmowa_zw_po_przekroczeniu`),
    nie ostrzeżenie."""
    if _status_z_roku_poprzedniego(conn, dzien, utrata) != "nieustalony":
        return ()
    if isinstance(utrata, NieustalonaUtrata) and utrata.powod is not None:
        return (f"{utrata.powod} Sprawdź przed wystawieniem faktury bez VAT.",)
    if spolka:
        return (
            f"Nie wiadomo, czym firma była 1 stycznia {dzien.year} r.: suma {dzien.year - 1} r. "
            "przekroczyła limit, a żaden wpis kartoteki statusu VAT spółki nie obejmuje tego dnia. "
            "Sprawdź „Kartotekę statusu VAT spółki”, zanim uznasz fakturę bez VAT za poprawną.",
        )
    return (
        f"Nie wiadomo, czym firma była 1 stycznia {dzien.year} r.: suma {dzien.year - 1} r. "
        "przekroczyła limit, a żaden profil nie obejmuje tego dnia. Sprawdź profil, "
        "zanim uznasz fakturę bez VAT za poprawną.",
    )


def ostrzezenia_dla_faktury(cfg: Konfiguracja, conn: sqlite3.Connection, dane: DaneFaktury) -> tuple[str, ...]:
    """Ostrzeżenia dla faktury w trybie `zwolniony_113`, liczone w stanie
    rejestru na dzień sprzedaży.

    Sprzedaż zwolniona, która przekroczy limit, sama odbiera zwolnienie od swojego
    dnia (art. 113 ust. 5). Teksty mówią o stanie PO wystawieniu: wszystkie kanały
    (okno, strona, CLI) pokazują je przy fakturze, która już powstała, więc każą ją
    skorygować z VAT i złożyć VAT-R, a nie „wystaw z VAT przed wysyłką". Faktura z VAT
    nie dostaje ostrzeżeń z tej funkcji. Brak stawek roku i nieustalony status są
    napisane wprost. Ostrzeżenia nie blokują wystawienia."""
    if dane.tryb_vat != "zwolniony_113" or dane.zwolnienie_sme_kraj is not None:
        # Faktura SME nie podlega limitowi krajowemu z art. 113 (zob. `odmowa_zw_po_przekroczeniu`).
        return ()
    dzien = _dzien_obowiazku_faktury(dane)
    utrata_poprzednia = utrata_z_roku_poprzedniego(cfg, conn, rok=dzien.year)
    if utrata_poprzednia is not None:
        spolka = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
        return _ostrzezenie_nieustalone_po_utracie(conn, dzien, utrata_poprzednia, spolka=spolka)
    try:
        rok = _rok(cfg, conn, dzien.year)
    except PodatkiError as blad:
        if blad.kod != _KOD_BRAK_STAWEK:
            raise
        return (
            f"Nie policzono limitu zwolnienia z VAT na {dzien.year} r. (brak stawek "
            "roku). Sprawdź limit, zanim wystawisz fakturę bez VAT.",
        )
    status = _status_na_dzien(cfg, conn, dzien, rok)
    ocena = rok.ocena
    if dane.dostawa_srodka_trwalego is True and len(dane.pozycje) > 1:
        return (_ZDANIE_KILKA_POZYCJI,)
    if status == "nieustalony" and isinstance(ocena, NieustalonaUtrata) and ocena.powod is not None:
        if dzien >= ocena.przekroczenie.data:
            return (f"{ocena.powod} Sprawdź przed wystawieniem faktury bez VAT.",)
    if status == "nieustalony":
        if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
            return (
                f"Nie wiadomo, czym firma była w dniu {dzien.isoformat()}: wpis kartoteki statusu VAT spółki "
                f"tego dnia nie obejmuje, a {_zdanie_o_statusie_z_configu(not cfg.status_vat_do_uzupelnienia)}. Sprawdź „Kartotekę statusu "
                "VAT spółki” przed wystawieniem faktury bez VAT.",
            )
        return (
            f"Nie wiadomo, czym firma była w dniu {dzien.isoformat()}: profil podatkowy "
            f"tego dnia nie obejmuje, a {_zdanie_o_statusie_z_configu(not cfg.status_vat_do_uzupelnienia)}. Sprawdź "
            "profil przed wystawieniem faktury bez VAT.",
        )
    return ()


def _zdanie_o_statusie_z_configu(status_w_configu: bool) -> str:
    """Zdanie o statusie z configu w ostrzeżeniu o nieustalonej utracie. Pusty status (nowa firma albo spółka, zanim
    właściciel go poda) nie jest statusem „czynny”, więc program nie może go tak opisać."""
    if status_w_configu:
        return "w konfiguracji jest status „czynny”"
    return "w konfiguracji statusu VAT nie ma"


_ZDANIE_KILKA_POZYCJI = (
    "Faktura z kilkoma pozycjami, która jest dostawą środka, wchodzi do sumy w całości, bo program nie zna "
    "kwoty samego składnika. Jeśli składnik jest tylko częścią, rozdziel go na osobną fakturę."
)
_ZDANIE_BEZ_ODPOWIEDZI = (
    "Bez odpowiedzi „Tak” na pytanie o dostawę własnego środka trwałego sprzedaż wchodzi do limitu i do "
    "proporcji art. 90 jak zwykła sprzedaż. Jeśli to dostawa środka, oznacz ją jako „Tak”."
)


def _zdanie_o_dostawie(dane: DaneFaktury) -> str:
    """Dopisek do odmowy o odpowiedzi na pytanie o dostawę środka: kilka pozycji albo brak odpowiedzi."""
    if dane.dostawa_srodka_trwalego is True and len(dane.pozycje) > 1:
        return " " + _ZDANIE_KILKA_POZYCJI
    if dane.dostawa_srodka_trwalego is None:
        return " " + _ZDANIE_BEZ_ODPOWIEDZI
    return ""


def odmowa_zw_po_przekroczeniu(cfg: Konfiguracja, conn: sqlite3.Connection, dane: DaneFaktury) -> str | None:
    """Treść odmowy dla faktury zwolnionej (`zwolniony_113`), która wypada po przekroczeniu
    limitu albo sama go przekracza (art. 113 ust. 5 ustawy o VAT: zwolnienie traci moc od
    czynności, którą przekroczono kwotę). Taka sprzedaż podlega VAT, więc program nie
    wystawia jej jako zwolnionej i nie zgaduje stawki. Odmowa pada przed rezerwacją numeru.
    Dokument już wystawiony program nie przelicza. Brak stawek roku i nieustalony status to
    ostrzeżenia (`ostrzezenia_dla_faktury`), nie odmowa."""
    if dane.tryb_vat != "zwolniony_113":
        return None
    # Zwolnienie SME (art. 113b ust. 1) nie zależy od limitu krajowego z art. 113: jedynym progiem
    # jest 100 000 euro, który pilnuje `uslugi.sme.zastosuj_zwolnienie`.
    if dane.zwolnienie_sme_kraj is not None:
        return None
    return _odmowa_zw_na_dzien(
        cfg,
        conn,
        _dzien_obowiazku_faktury(dane),
        _netto_do_limitu(conn, dane),
        faktura=True,
        dopisek=_zdanie_o_dostawie(dane),
    )


def odmowa_zw_raportu(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date, netto: Decimal) -> str | None:
    """Odmowa dla raportu kasy na stawkę zw (art. 113 ust. 5): ta sama ocena co dla faktury zwolnionej w tym dniu.
    Raport zapisuje się tylko przy statusie zwolnionym na dzień raportu (`status_vat_biezacy`), bo czynny podatnik
    nie liczy zwolnienia z art. 113 i nie ma tu czego odmawiać."""
    if podatki_profil.status_vat_biezacy(cfg, conn, dzien) != "zwolniony":
        return None
    # Raport jeszcze nie jest w bazie: jego miesiąc wyłącza FP z sumy i z utraty, tak jak żywy raport (N1).
    return _odmowa_zw_na_dzien(
        cfg, conn, dzien, netto, faktura=False, miesiac_raportu=f"{dzien.year:04d}-{dzien.month:02d}"
    )


def _odmowa_zw_na_dzien(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dzien: date,
    netto: Decimal,
    *,
    faktura: bool,
    dopisek: str = "",
    miesiac_raportu: str | None = None,
) -> str | None:
    """Wspólna ocena odmowy zwolnienia dla dnia `dzien` i netto `netto` (faktura albo raport kasy zw)."""
    if faktura:
        sprzedaz = f"Sprzedaż z dnia {dzien.isoformat()}"
        podmiot = "faktura"
        koniec_bez = "nie wystawia się jej bez VAT."
        koniec_jako = "nie wystawia się jej jako zwolnionej."
        ta = "Ta sprzedaż"
    else:
        sprzedaz = f"Raport kasy na stawkę zw z dnia {dzien.isoformat()}"
        podmiot = "raport"
        koniec_bez = "nie zapisuje się go jako zwolnionego."
        koniec_jako = koniec_bez
        ta = "Ten raport"
    utrata_poprzednia = utrata_z_roku_poprzedniego(cfg, conn, rok=dzien.year)
    if utrata_poprzednia is not None:
        if isinstance(utrata_poprzednia, NieustalonaUtrata):
            return None
        if _status_z_roku_poprzedniego(conn, dzien, utrata_poprzednia) == "nieustalony":
            return None
        return (
            f"Zwolnienie z VAT nie przysługuje w {dzien.year} r. (art. 113 ust. 1 i 11 ustawy "
            f"o VAT): suma {dzien.year - 1} r. ({formatuj_kwote(utrata_poprzednia.suma)} z "
            f"{formatuj_kwote(utrata_poprzednia.limit)} zł) przekroczyła limit. {sprzedaz} podlega VAT, "
            f"więc {koniec_bez}"
        )
    try:
        rok = _rok(cfg, conn, dzien.year, miesiac_raportu=miesiac_raportu)
    except PodatkiError as blad:
        if blad.kod != _KOD_BRAK_STAWEK:
            raise
        return None
    status = _status_na_dzien(cfg, conn, dzien, rok)
    ocena = rok.ocena
    if status == "nieustalony":
        return None
    if isinstance(ocena, UtrataWRoku) and dzien >= ocena.przekroczenie.data:
        if status == "utrata":
            return (
                f"Zwolnienie z VAT straciło moc od {ocena.przekroczenie.data.isoformat()} "
                "(art. 113 ust. 5 ustawy o VAT), a VAT-R nie była zgłoszona przed tym "
                f"dniem. {sprzedaz} podlega VAT, więc {koniec_jako} "
                "Aktualizację VAT-R złożyć jak najszybciej (art. 96 ust. 5 pkt 2)."
            )
        if ocena.zadeklarowany_od == ocena.przekroczenie.data:
            # Zgłoszenie z dniem równym dniu utraty nie dowodzi terminu: art. 96 ust. 5 pkt 2
            # każe złożyć VAT-R PRZED dniem utraty.
            wpis = (
                "wpis kartoteki statusu VAT spółki"
                if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
                else "profil podatkowy"
            )
            return (
                f"Zwolnienie z VAT straciło moc od {ocena.przekroczenie.data.isoformat()} "
                f"(art. 113 ust. 5 ustawy o VAT), a {wpis} zaczyna VAT od tego "
                "samego dnia: art. 96 ust. 5 pkt 2 wymaga zgłoszenia aktualizacji VAT-R "
                f"PRZED dniem utraty, więc sprawdź, czy została złożona w terminie. {sprzedaz} "
                f"podlega VAT, więc {koniec_jako}"
            )
        return (
            f"Zwolnienie z VAT nie działa od {ocena.przekroczenie.data.isoformat()} "
            f"(art. 113 ust. 5 ustawy o VAT). {sprzedaz} podlega VAT, więc {koniec_jako}"
        )
    if status in ("zwolniony", "niezarejestrowany"):
        suma_po = _suma(tuple(w for w in rok.wiersze if w.dzien <= dzien)) + netto
        if suma_po > rok.limit:
            return (
                f"{ta} przekroczyłaby limit zwolnienia z VAT: suma narastająco po niej "
                f"{formatuj_kwote(suma_po)} z {formatuj_kwote(rok.limit)} zł. Według rejestru, "
                "z wyłączeniami z art. 113 ust. 2 (dostawa środka z jedną pozycją). Od tej czynności zwolnienie traci moc "
                f"(art. 113 ust. 5), więc {podmiot} podlega VAT i {koniec_jako}" + dopisek
            )
    return None


def z_ostrzezeniami_limitu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
) -> tuple[Callable[[str], DaneFaktury], list[str]]:
    """Owija `zbuduj_dane` sprawdzeniem limitu zwolnienia. Okno, web i CLI
    wystawiają fakturę tym samym owijaczem: ostrzeżenia powstają przy budowie
    danych, czyli przed rezerwacją numeru i wysyłką do KSeF. Odmowa limitu jest wyjątkiem, nie ostrzeżeniem. Zwrócona lista jest uzupełniana
    przy każdym wywołaniu funkcji owijającej."""
    ostrzezenia: list[str] = []

    def zbuduj(numer: str) -> DaneFaktury:
        # Zwolnienie SME (art. 113b) to zwolnienie w innym państwie: jego odmowa i numer EX
        # idą tą samą drogą co zwolnienie z art. 113, przed rezerwacją numeru.
        dane = uslugi_sme.zastosuj_zwolnienie(conn, zbuduj_dane(numer), numer)
        odmowa = odmowa_zw_po_przekroczeniu(cfg, conn, dane)
        if odmowa is not None:
            raise FakturyError(odmowa, kod="uslugi.zwolnienie_vat.limit_zwolnienia")
        ostrzezenia[:] = ostrzezenia_dla_faktury(cfg, conn, dane)
        return dane

    return zbuduj, ostrzezenia


@dataclass(frozen=True)
class NaliczonyPrzedUtrata:
    """Zakup z wpływem przed dniem utraty zwolnienia: z prawem do odliczenia albo bez
    (`brak`, wtedy cały VAT był w kosztach KPiR). W dniu wpływu faktury czynności były
    zwolnione (albo program nie wie, czym firma była), więc ten VAT nie wchodzi do p_48 ani do
    JPK (art. 86 ust. 1 ustawy o VAT, odliczenie tylko w zakresie czynności
    opodatkowanych; okres rozliczeniowy wg art. 86 ust. 10b pkt 1, a dla samonaliczenia wg ust. 10 i 10b pkt 3)."""

    faktura_zakupu_id: int
    okres: str
    dowod: str
    data_wplywu: date | None
    #: VAT do P_48 po decyzji: kwoty rejestru, a przy `brak` cały VAT z faktury (rejestr nie niesie kwot).
    vat: Decimal
    #: VAT, który wszedł do kosztu KPiR przy księgowaniu (art. 23 ust. 1 pkt 43 lit. a PIT): cały przy
    #: `brak`, część nieodliczona przy `czesciowe`, zero przy `pelne`. Korekta kosztu bierze tę kwotę.
    vat_w_koszcie: Decimal
    dzien_utraty: date
    #: Prawo z rejestru przy księgowaniu: `brak` zakupu z miesiąca utraty trzeba dopisać do P_48 po decyzji.
    prawo_do_odliczenia: str
    #: Dzień decyzji właściciela z `ustaw_zwiazek_zakupu` (art. 91 ust. 7d), `None`
    #: gdy decyzji nie ma i zakup czeka w pozycji „Do decyzji”.
    data_decyzji: date | None = None
    #: Dzień obowiązku podatkowego samonaliczenia (dostawa art. 17, import usług), gdy wpływu nie ma.
    #: Wtedy to on, a nie wpływ, porównuje się z dniem utraty (art. 86 ust. 10 i 10b pkt 3 ustawy o VAT).
    #: `None` dla zakupu z datą wpływu i dla zakupu bez niej.
    dzien_obowiazku: date | None = None
    #: Środek trwały powyżej progu art. 91 ust. 7a (wartość początkowa powyżej 15 000 zł): decyzja odmawia, a korekta
    #: według tego przepisu jest poza programem, więc VAT nie wchodzi do P_48.
    srodek_powyzej_progu: bool = False
    #: Środek trwały, którego koszt nie wszedł do KPiR (wartość początkowa powyżej progu KPiR): jego VAT nie jest w
    #: koszcie, a wartość początkową i odpisy rozlicza się poza programem.
    srodek_poza_kpir: bool = False

    @property
    def decyzja_tekst(self) -> str:
        """Decyzja w tabelach okna i strony: decyzja, a bez niej „powyżej progu” dla środka, którego program nie oznacza."""
        if self.data_decyzji is not None:
            if self.srodek_poza_kpir:
                return (
                    f"z dnia {self.data_decyzji.isoformat()} (środek trwały: wartość początkową i odpisy "
                    "rozlicza się poza programem)"
                )
            return f"z dnia {self.data_decyzji.isoformat()}"
        if self.srodek_powyzej_progu:
            return "powyżej progu, poza programem"
        return "bez decyzji"

    @property
    def dzien_tekst(self) -> str:
        """Dzień zakupu do kolumny tabeli w oknie i na stronie: wpływ, a przy samonaliczeniu dzień obowiązku."""
        if self.data_wplywu is not None:
            return self.data_wplywu.isoformat()
        if self.dzien_obowiazku is not None:
            return f"obowiązek {self.dzien_obowiazku.isoformat()}"
        return "brak daty"

    def zdanie(self) -> str:
        if self.dzien_obowiazku is not None:
            wplyw = f"obowiązek {self.dzien_obowiazku.isoformat()}"
        elif self.data_wplywu is not None:
            wplyw = f"wpływ {self.data_wplywu.isoformat()}"
        else:
            wplyw = "brak daty wpływu"
        zdanie = f"{self.dowod} ({wplyw}, VAT {formatuj_kwote(self.vat)} zł)"
        if self.srodek_poza_kpir:
            zdanie += " (środek trwały: wartość początkową i odpisy rozlicza się poza programem)"
        return zdanie


@dataclass(frozen=True)
class ZwPoUtracie:
    """Sprzedaż stawką „zw” na fakturze z trybem zwolnienia z art. 113, wystawiona
    od dnia, od którego zwolnienia nie ma (art. 113 ust. 5). Od tego dnia sprzedaż
    podlega VAT, więc faktura wymaga korekty z VAT (art. 106j ust. 1 pkt 1)."""

    numer: str
    dzien: date
    netto: Decimal
    dzien_utraty: date
    #: Raport kasy (RO) zamiast faktury: naprawa to storno i nowy raport ze stawką VAT, a nie korekta faktury.
    raport: bool = False

    def zdanie(self) -> str:
        return f"{self.numer} z dnia {self.dzien.isoformat()} ({formatuj_kwote(self.netto)} zł netto)"


def _granica_bez_zwolnienia(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[date, int] | None:
    """(dzień, id wiersza) czynności, od której w `rok` zwolnienia z art. 113 nie ma. `None`: w roku nie
    ma utraty, a rok nie ma limitu w rejestrze wtedy, gdy firma jest czynna na
    koniec roku (wtedy żadna sprzedaż nie była zwolniona, więc nie ma czego
    wyłączać). Utrata z roku poprzedniego: zwolnienia nie ma od 1 stycznia
    (art. 113 ust. 1 i 11), id 0 jest przed każdym wierszem roku.

    Granica to para, nie sama data: w dniu przekroczenia sprzedaż zarejestrowana wcześniej (mniejsze id,
    ten sam porządek co `_wiersze_roku`) była przed czynnością przekraczającą i zwolnienie na niej zostaje.
    `None` też przy niepewnej utracie z powodem (`NieustalonaUtrata.powod`): dzień zależy od kwoty składnika."""
    utrata_poprzednia = utrata_z_roku_poprzedniego(cfg, conn, rok=rok)
    if isinstance(utrata_poprzednia, NieustalonaUtrata):
        # Niepewna utrata z roku poprzedniego nie daje granicy: program nie wie, czy zwolnienie w ogóle było.
        return None
    if utrata_poprzednia is not None:
        return (date(rok, 1, 1), 0)
    try:
        dane = _rok(cfg, conn, rok)
    except PodatkiError as blad:
        if blad.kod != _KOD_BRAK_STAWEK:
            raise
        if podatki_profil.status_vat_biezacy(cfg, conn, date(rok, 12, 31)) == "czynny":
            return None
        raise
    if dane.przekroczenie is None or dane.ocena is None:
        # Ocena `None` to przekroczenie, po którym zwolnienia nie straciła (VAT
        # był już od początku miesiąca przekroczenia albo od 1 stycznia): nie ma
        # okresu zwolnionego do wyłączania.
        return None
    if isinstance(dane.ocena, NieustalonaUtrata) and dane.ocena.powod is not None:
        # Zbycie składnika fakturą z kilkoma pozycjami: kwota składnika nie jest znana, więc dzień utraty
        # nie jest pewny i żadnej granicy program nie podaje.
        return None
    return (dane.przekroczenie.data, dane.przekroczenie.id)


def _dzien_bez_zwolnienia(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> date | None:
    """Dzień z `_granica_bez_zwolnienia`, gdy wystarcza sama data (zakupy według dnia wpływu)."""
    granica = _granica_bez_zwolnienia(cfg, conn, rok)
    return None if granica is None else granica[0]


def _wartosc_srodka(
    conn: sqlite3.Connection, faktura_zakupu_id: int, data_zakupu: date, *, flaga: bool
) -> Decimal | None:
    """Wartość początkowa środka trwałego zakupu (netto i nieodliczony VAT, art. 22g ust. 3 PIT), a `None`, gdy zakup
    nie jest środkiem: bez wiersza ewidencji i bez flagi w rejestrze. Wartość bierze się z ewidencji, a bez wiersza
    z `uslugi_korekty_vat._wartosc_poczatkowa`, tak jak w korektach roku. `data_zakupu` to dzień, na który liczy się próg."""
    ewidencja = conn.execute(
        "SELECT wartosc_poczatkowa FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if ewidencja is not None:
        return Decimal(str(ewidencja[0]))
    if not flaga:
        return None
    zakup = uslugi_korekty_vat._zakup_z_rejestru(conn, faktura_zakupu_id)
    return uslugi_korekty_vat._wartosc_poczatkowa(conn, zakup)


def naliczony_przed_utrata(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[NaliczonyPrzedUtrata, ...]:
    """Zakupy `rok` z wpływem (samonaliczenie: z obowiązkiem) przed dniem utraty, a status VAT w tym dniu nie był
    `czynny`, także te z prawem `brak` (rejestr VAT dla zakupu zwolnionego domyślnie
    niesie `brak`, a VAT i tak był w kosztach KPiR, więc decyzja go przenosi do P_48).

    Zakup z wpływem w dniu utraty albo później nie jest tu wyłączany: od dnia
    utraty każda sprzedaż podlega VAT (art. 113 ust. 5), więc towar nabyty dla
    niej ma prawo do odliczenia (art. 86 ust. 1 i 10 ustawy o VAT). Zakup przed
    dniem utraty w okresie zwolnienia nie ma przypisanych czynności opodatkowanych
    w chwili powstania prawa do odliczenia, więc jego VAT nie wchodzi do p_48.
    Program nie wie, czy taki towar był niewykorzystany w dniu utraty i nabyty z
    zamiarem czynności opodatkowanych (art. 91 ust. 7 i 7d); to decyzja
    właściciela, dlatego zakup idzie do pozycji „Do decyzji”, a nie do odliczenia.
    Decyzja (`ustaw_zwiazek_zakupu`) przenosi jego VAT do P_48 miesiąca utraty
    (`korekty_zakupu`); okres zakupu w rejestrze zostaje bez zmian.
    Zakup bez daty wpływu (`NULL`) zostaje na liście, jak dotąd: nie wiadomo, po której stronie
    dnia utraty leży. Samonaliczenie (dostawa art. 17, import usług) nie ma wpływu w rejestrze, więc
    porównuje się jego dzień obowiązku podatkowego z `faktura_zakupu.data_obowiazku`. Ten sam dzień
    wyznacza okres wiersza rejestru, więc lista i P_48 liczą jeden dzień, a `prawo_domyslne_zakupu`
    dla tego dnia daje to samo. Kolumny `data_wplywu` tu nie wypełniamy: trafia ona do JPK.
    Prawo do odliczenia z samonaliczenia powstaje w okresie obowiązku (art. 86 ust. 2 pkt 4 lit. a i b,
    ust. 10 i 10b pkt 3 ustawy o VAT).
    WNT ma własną tabelę (`rejestr_vat_nabycie_towarow`), więc tu nie wchodzi."""
    dzien_utraty = _dzien_bez_zwolnienia(cfg, conn, rok)
    if dzien_utraty is None:
        return ()
    dane = _rok(cfg, conn, rok)
    wiersze = conn.execute(
        "SELECT r.faktura_zakupu_id, r.okres, r.dowod_zakupu, r.data_wplywu, r.k_41, r.k_43, r.srodek_trwaly, r.data_zakupu, "
        "r.prawo_do_odliczenia, r.proporcja_odliczenia, f.vat, f.reprezentacja, z.data_decyzji, f.data_obowiazku "
        "FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "LEFT JOIN zakup_zwiazany_ze_sprzedaza z ON z.faktura_zakupu_id = r.faktura_zakupu_id "
        "WHERE r.okres LIKE ? AND r.anulowany_powod IS NULL AND (r.prawo_do_odliczenia != 'brak' OR f.zrodlo = 'ksef') "
        "ORDER BY r.okres, r.faktura_zakupu_id",
        (f"{rok:04d}-%",),
    ).fetchall()
    wynik: list[NaliczonyPrzedUtrata] = []
    for (
        faktura_id, okres, dowod, wplyw, k_41, k_43, srodek_flaga, data_zakupu, prawo, proporcja, vat_faktury_txt,
        reprezentacja, decyzja, obowiazek,
    ) in wiersze:
        data_wplywu: date | None = None
        dzien_obowiazku: date | None = None
        # Dzień porównywany z utratą i statusem: wpływ, a bez niego (samonaliczenie) dzień obowiązku.
        dzien_porownania: date | None = None
        if wplyw is not None:
            data_wplywu = date.fromisoformat(wplyw)
            dzien_porownania = data_wplywu
        elif obowiazek is not None:
            dzien_obowiazku = date.fromisoformat(obowiazek)
            dzien_porownania = dzien_obowiazku
        if dzien_porownania is not None:
            if dzien_porownania >= dzien_utraty:
                continue
            if _status_na_dzien(cfg, conn, dzien_porownania, dane) == "czynny":
                continue
        # Faktura VAT RR po korekcie: VAT z `stan_rr_zakupu`. Przy odliczeniu różnica korekty po zapłacie wchodzi do
        # VAT dopiero w wierszu VATRRK, po rozliczeniu; bez odliczenia to stan bieżący bez dopłat z własnym VATRRK.
        stan_rr = rv_model.stan_rr_zakupu(conn, faktura_id)
        vat_faktury = stan_rr.zwrot if stan_rr is not None else Decimal(str(vat_faktury_txt))
        if prawo == "brak":
            # Przy `brak` rejestr nie niesie kwot (K_41 i K_43 puste): po decyzji P_48 bierze cały VAT z faktury.
            vat = vat_faktury
        else:
            vat = _ZERO
            for kwota in (k_41, k_43):
                if kwota is not None:
                    vat += Decimal(str(kwota))
        # Środek trwały powyżej progu art. 91 ust. 7a: decyzja go nie przyjmuje (`_zakup_przed_utrata`). Powyżej progu
        # KPiR (`PROG_SRODKA_TRWALEGO`, netto i nieodliczony VAT) koszt nie wchodzi do KPiR, tylko odpisy, więc VAT
        # w koszcie to zero i korekta kosztu go nie obejmuje.
        wartosc_srodka = _wartosc_srodka(
            conn, int(faktura_id), date.fromisoformat(data_zakupu), flaga=bool(srodek_flaga)
        )
        srodek_powyzej = wartosc_srodka is not None and wartosc_srodka > rejestr_regul.wartosc(
            rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date.fromisoformat(data_zakupu)
        )
        srodek_poza_kpir = wartosc_srodka is not None and wartosc_srodka > PROG_SRODKA_TRWALEGO
        # Tyle VAT zakupu wszedł do kosztu KPiR przy księgowaniu: ten sam wzór co przy zapisie kosztu.
        # Przy reprezentacji koszt jest zerem, więc korekta kosztu nic nie zmienia.
        w_koszcie = _ZERO if reprezentacja or srodek_poza_kpir else rv_model.vat_nieodliczony(
            vat_faktury,
            cast(rv_model.PrawoDoOdliczenia, prawo),
            Decimal(str(proporcja)) if proporcja is not None else None,
        )
        wynik.append(
            NaliczonyPrzedUtrata(
                faktura_zakupu_id=int(faktura_id),
                okres=str(okres),
                dowod=str(dowod),
                data_wplywu=data_wplywu,
                vat=vat.quantize(_GROSZ),
                vat_w_koszcie=w_koszcie.quantize(_GROSZ),
                dzien_utraty=dzien_utraty,
                prawo_do_odliczenia=prawo,
                data_decyzji=date.fromisoformat(decyzja) if decyzja is not None else None,
                dzien_obowiazku=dzien_obowiazku,
                srodek_powyzej_progu=srodek_powyzej,
                srodek_poza_kpir=srodek_poza_kpir,
            )
        )
    return tuple(wynik)


def prawo_domyslne_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date
) -> Literal["pelne", "brak", "nieustalony"]:
    """Prawo do odliczenia zakupu, gdy użytkownik go nie podał, według dnia wpływu faktury
    (art. 86 ust. 10b pkt 1 ustawy o VAT); dla samonaliczenia podaje się dzień obowiązku, jak w `naliczony_przed_utrata`. `pelne`: czynny podatnik, a także zakup z dnia utraty
    zwolnienia albo późniejszy, bo od tego dnia każda sprzedaż podlega VAT (art. 113 ust. 5).
    `brak`: zwolniony, niezarejestrowany (art. 88 ust. 4 ustawy o VAT: odliczenia nie stosuje się do
    podatników niezarejestrowanych jako czynni) albo utrata przed dniem utraty, czyli VAT nie odlicza się
    w chwili wpływu i idzie do kosztu KPiR (art. 23 ust. 1 pkt 43 lit. a PIT). `nieustalony`: program nie wie,
    czym firma była w tym dniu."""
    dzien_utraty = _dzien_bez_zwolnienia(cfg, conn, dzien.year)
    if dzien_utraty is not None and dzien >= dzien_utraty:
        return "pelne"
    status = status_vat_na_dzien(cfg, conn, dzien)
    if status == "nieustalony":
        return "nieustalony"
    if status in ("zwolniony", "niezarejestrowany", "utrata"):
        return "brak"
    return "pelne"


@dataclass(frozen=True)
class KorektaKosztowVat:
    """VAT zakupów sprzed utraty zwolnienia, który właściciel odlicza w miesiącu utraty
    (art. 91 ust. 7d ustawy o VAT). Ten VAT był w kosztach KPiR, bo w okresie zwolnienia nie
    było czego odliczać, więc jego koszt trzeba skorygować (objaśnienie 15 do rozporządzenia
    o KPiR). `miesiac_utraty` to miesiąc dnia utraty, `kwota` to suma VAT tych zakupów."""

    miesiac_utraty: str
    kwota: Decimal
    faktury: tuple[int, ...]


def korekta_kosztow_vat(cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int) -> KorektaKosztowVat | None:
    """Wyzwalacz korekty kosztu VAT po utracie zwolnienia w `rok`: `None`, gdy zwolnienie
    nie straciło mocy albo żaden zakup sprzed utraty nie został ustalony do odliczenia.
    Liczy te same zbiory co P_48 miesiąca utraty, więc kwota zgadza się z deklaracją."""
    dzien_utraty = _dzien_bez_zwolnienia(cfg, conn, rok)
    if dzien_utraty is None:
        return None
    miesiac = dzien_utraty.isoformat()[:7]
    dopisane = korekty_zakupu(cfg, conn, miesiac).dopisane
    if not dopisane:
        return None
    wybrane = [w for w in naliczony_przed_utrata(cfg, conn, rok) if w.faktura_zakupu_id in dopisane]
    kwota = sum((w.vat_w_koszcie for w in wybrane), _ZERO).quantize(_GROSZ)
    return KorektaKosztowVat(
        miesiac_utraty=miesiac,
        kwota=kwota,
        faktury=tuple(sorted(w.faktura_zakupu_id for w in wybrane)),
    )


def korekty_zakupu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> KorektyZakupu:
    """Wyłączenia i dopisania zakupów dla P_48 miesiąca `okres` ('RRRR-MM').

    Jedno źródło dla `jpk.dane.zbierz` (P_48 i ewidencja), pozycji skrzynki i tekstu
    VAT do zapłaty. Zakup sprzed utraty wyłącza się z własnego okresu, chyba że
    właściciel go ustalił i jego okres to miesiąc utraty. Ustalony zakup z wcześniejszego
    okresu dopisuje się do P_48 miesiąca utraty zbiorczo jako K_44/K_45 (`jpk.dane`): art. 91 ust. 7d, korekta w deklaracji
    za okres, w którym wystąpiła zmiana. Ustalony zakup `brak` z miesiąca utraty też się dopisuje:
    jego VAT był w koszcie KPiR, a rejestr nie niesie dla `brak` kwot, więc P_48 i korekta biorą go z tej listy."""
    sprzedaz, zakup = uslugi_korekty_vat.wiersze_okresu(conn, okres)
    wiersze = naliczony_przed_utrata(cfg, conn, int(okres[:4]))
    if not wiersze:
        return KorektyZakupu(sprzedaz=sprzedaz, zakup=zakup)
    miesiac_utraty = wiersze[0].dzien_utraty.isoformat()[:7]
    wykluczone = frozenset(
        w.faktura_zakupu_id
        for w in wiersze
        if w.okres == okres and not (w.data_decyzji is not None and okres == miesiac_utraty)
    )
    dopisane = frozenset(
        w.faktura_zakupu_id
        for w in wiersze
        if okres == miesiac_utraty
        and w.data_decyzji is not None
        and (w.okres != miesiac_utraty or w.prawo_do_odliczenia == "brak")
    )
    return KorektyZakupu(
        wykluczone=wykluczone, dopisane=dopisane, sprzedaz=sprzedaz, zakup=zakup
    )


def korekty_kwartalu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> dict[str, KorektyZakupu]:
    """`korekty_zakupu` dla trzech miesięcy kwartału, którego częścią jest `okres`.
    JPK_V7K sumuje ewidencje tych miesięcy, więc kwartalne kwoty muszą liczyć ten sam
    zbiór co miesięczne ewidencje."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy = (miesiac - 1) // 3 * 3 + 1
    return {
        f"{rok:04d}-{m:02d}": korekty_zakupu(cfg, conn, f"{rok:04d}-{m:02d}")
        for m in range(pierwszy, pierwszy + 3)
    }


def _wymagaj_przed_korekta_kosztu(conn: sqlite3.Connection, wiersz: NaliczonyPrzedUtrata, czynnosc: str) -> None:
    """Korekta kosztu o VAT za miesiąc utraty jest już w KPiR (miesiąc po utracie). Decyzja o związku
    zmieniłaby P_48 bez odpowiadającej korekty kosztu, a program nie wylicza różnicy, więc odmawia przed
    zmianą decyzji (zanim P_48 się ruszy)."""
    miesiac_utraty = wiersz.dzien_utraty.isoformat()[:7]
    miesiac_korekty = (wiersz.dzien_utraty.replace(day=1) + timedelta(days=32)).replace(day=1).isoformat()[:7]
    if conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE miesiac = ? AND zrodlo_typ = 'dowod_wewnetrzny' "
        "AND kol8_opis LIKE 'Korekta kosztu o VAT po utracie zwolnienia%'",
        (miesiac_korekty,),
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            f"Korekta kosztu o VAT za {miesiac_utraty} jest już w KPiR za {miesiac_korekty}. Nie da się "
            f"{czynnosc} decyzji o związku tego zakupu po jej zaksięgowaniu: program nie wylicza różnicy, "
            "a P_48 bez odpowiadającej korekty kosztu rozjechałby się z KPiR.",
            kod="zwiazek.korekta_juz_zaksiegowana",
        )


def _zakup_przed_utrata(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int, *, ustawienie: bool
) -> NaliczonyPrzedUtrata:
    """Zakup, który może dostać decyzję właściciela: wpływ przed dniem utraty w okresie
    zwolnienia. Odmawia z komunikatem, gdy zakup tego nie spełnia (program nie zgaduje).
    Środek trwały powyżej progu art. 91 ust. 7a odmawia tylko przy ustawieniu decyzji: decyzja zapisana przed
    oznaczeniem zakupu jako środka musi dać się cofnąć. Tańszy środek decyzję przyjmuje."""
    wiersz = conn.execute(
        "SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu {faktura_zakupu_id} nie ma aktywnego wiersza w rejestrze VAT zakupów "
            "(brak prawa do odliczenia, faktura nie zasilona albo wycofana)."
        )
    (okres,) = wiersz
    for w in naliczony_przed_utrata(cfg, conn, int(okres[:4])):
        if w.faktura_zakupu_id == faktura_zakupu_id:
            if ustawienie and w.srodek_powyzej_progu:
                raise NieprawidloweDaneError(
                    "Zakup środka trwałego nie ma tej ścieżki: korekta w okresie zmiany dla środków "
                    "trwałych idzie wg art. 91 ust. 7a ustawy o VAT, a program jej nie liczy."
                )
            return w
    raise NieprawidloweDaneError(
        "Zakup nie jest wyłączony z P_48: dzień wpływu (dla samonaliczenia obowiązku) przypada w dniu utraty "
        "albo później, albo w okresie, w którym status VAT był czynny. Nie ma czego ustalać."
    )


def ustaw_zwiazek_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int, *, kontekst: Kontekst
) -> None:
    """Właściciel oznacza zakup sprzed utraty jako związany ze sprzedażą opodatkowaną
    (art. 91 ust. 7d ustawy o VAT). Od tej chwili jego VAT wchodzi do P_48 miesiąca
    utraty. Program nie sprawdza, czy towar był zużyty do dnia utraty: to oświadczenie
    właściciela, bo art. 91 ust. 7d wymaga, by towar był niewykorzystany zgodnie z
    zamiarem do dnia zmiany. Zostawia wpis w dzienniku."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _zakup_przed_utrata(cfg, conn, faktura_zakupu_id, ustawienie=True)
            _wymagaj_przed_korekta_kosztu(conn, wiersz, "ustawić")
            if wiersz.data_decyzji is not None:
                raise NieprawidloweDaneError(
                    f"Zakup {wiersz.dowod} ma już decyzję z dnia {wiersz.data_decyzji.isoformat()}."
                )
            dzis = zegar.teraz().date()
            conn.execute(
                "INSERT INTO zakup_zwiazany_ze_sprzedaza (faktura_zakupu_id, data_decyzji) "
                "VALUES (?, ?)",
                (faktura_zakupu_id, dzis.isoformat()),
            )
            dziennik.zapisz(
                conn,
                operacja="zakup_zwiazany_ze_sprzedaza_ustawiony",
                encja="zakup_zwiazany_ze_sprzedaza",
                encja_id=faktura_zakupu_id,
                dane_po={
                    "dowod_zakupu": wiersz.dowod,
                    "okres_zakupu": wiersz.okres,
                    "dzien_utraty": wiersz.dzien_utraty.isoformat(),
                    "data_decyzji": dzis.isoformat(),
                },
            )


def cofnij_zwiazek_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_zakupu_id: int, *, kontekst: Kontekst
) -> None:
    """Cofa decyzję z `ustaw_zwiazek_zakupu`: VAT zakupu wraca poza P_48 miesiąca utraty.
    Wpis w dzienniku niesie treść decyzji sprzed cofnięcia, bo po usunięciu wiersza
    nie ma jej już nigdzie indziej."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _zakup_przed_utrata(cfg, conn, faktura_zakupu_id, ustawienie=False)
            _wymagaj_przed_korekta_kosztu(conn, wiersz, "cofnąć")
            if wiersz.data_decyzji is None:
                raise NieprawidloweDaneError(
                    f"Zakup {wiersz.dowod} nie ma decyzji do cofnięcia."
                )
            conn.execute(
                "DELETE FROM zakup_zwiazany_ze_sprzedaza WHERE faktura_zakupu_id = ?",
                (faktura_zakupu_id,),
            )
            dziennik.zapisz(
                conn,
                operacja="zakup_zwiazany_ze_sprzedaza_cofniety",
                encja="zakup_zwiazany_ze_sprzedaza",
                encja_id=faktura_zakupu_id,
                dane_przed={
                    "dowod_zakupu": wiersz.dowod,
                    "okres_zakupu": wiersz.okres,
                    "dzien_utraty": wiersz.dzien_utraty.isoformat(),
                    "data_decyzji": wiersz.data_decyzji.isoformat(),
                },
            )


def zw_po_utracie(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[ZwPoUtracie, ...]:
    """Sprzedaże `rok` ze stawką „zw” na fakturach z trybem zwolnienia z art. 113,
    wystawione od dnia, od którego zwolnienia nie ma (art. 113 ust. 5 ustawy o VAT:
    „zwolnienie traci moc począwszy od czynności, którą przekroczono tę kwotę”).
    Taka sprzedaż podlega VAT, więc wymaga korekty z VAT (art. 106j ust. 1 pkt 1).
    Program tych faktur nie koryguje; lista trafia do skrzynki."""
    granica = _granica_bez_zwolnienia(cfg, conn, rok)
    if granica is None:
        return ()
    dzien_utraty, id_utraty = granica
    # Korekta (seria FK) dziedziczy tryb i datę czynności z faktury korygowanej i niesie różnicę ze znakiem minus.
    # Lista pokazuje więc oryginał razem z jego korektami, datowany dniem czynności oryginału. Grupa o sumie
    # zero to faktura skorygowana w całości: nie wymaga korekty z VAT. Suma ujemna też nie jest sprzedażą.
    korekty: dict[int, Decimal] = {}
    for korygowana_id, netto_korekty in conn.execute(
        "SELECT f.koryguje_fakture_id, r.k_10 FROM rejestr_vat_sprzedaz r "
        "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
        "WHERE f.koryguje_fakture_id IS NOT NULL AND r.k_10 IS NOT NULL"
    ).fetchall():
        korekty[korygowana_id] = korekty.get(korygowana_id, _ZERO) + Decimal(str(netto_korekty))
    wiersze = conn.execute(
        "SELECT r.id, r.faktura_sprzedazy_id, r.dowod_sprzedazy, r.data_wystawienia, r.data_sprzedazy, "
        "r.k_10, f.usluga_budowlana, f.tryb_vat, f.usluga_art19a_5pkt4, f.termin_platnosci, f.nabywca_rodzaj_id "
        "FROM rejestr_vat_sprzedaz r "
        "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
        "WHERE r.okres LIKE ? AND r.k_10 IS NOT NULL AND f.tryb_vat = 'zwolniony_113' "
        "AND f.koryguje_fakture_id IS NULL ORDER BY r.id",
        (f"{rok:04d}-%",),
    ).fetchall()
    wynik: list[ZwPoUtracie] = []
    for (
        wiersz_id, faktura_id, dowod, wystawienie, sprzedaz, netto, usluga_budowlana, tryb_vat,
        usluga_art19a_5pkt4, termin_platnosci, rodzaj_id,
    ) in wiersze:
        wykonanie = date.fromisoformat(sprzedaz or wystawienie)
        dzien = podatki_momenty.data_obowiazku_vat(
            wykonanie,
            date.fromisoformat(wystawienie),
            usluga_budowlana=podatki_momenty.znacznik_budowlany_wiaze(
                usluga_budowlana=bool(usluga_budowlana), tryb_vat=tryb_vat
            ),
            nabywca_rodzaj_id=rodzaj_id,
            usluga_art19a_5pkt4=bool(usluga_art19a_5pkt4),
            termin_platnosci=date.fromisoformat(termin_platnosci) if termin_platnosci else None,
        )
        # Ten sam porządek co `_wiersze_roku`: w dniu przekroczenia wiersz o mniejszym id był przed nim.
        if (dzien, wiersz_id) < (dzien_utraty, id_utraty):
            continue
        suma = Decimal(str(netto)) + korekty.get(faktura_id, _ZERO)
        if suma <= _ZERO:
            continue
        wynik.append(
            ZwPoUtracie(
                numer=str(dowod),
                dzien=dzien,
                netto=suma.quantize(_GROSZ),
                dzien_utraty=dzien_utraty,
            )
        )
    for raport_id, dowod, dzien_raportu, netto_raportu in conn.execute(
        f"SELECT rk.id, rk.dowod_sprzedazy, rk.data_raportu, rk.netto FROM rejestr_vat_raport_kasy rk "
        f"WHERE rk.data_raportu LIKE ? AND rk.stawka = 'zw' AND {_RO_ZYWE_SQL}",
        (f"{rok:04d}-%",),
    ).fetchall():
        # Raport zw wpisany po utracie tak samo jak faktura zw: ten sam porządek (dzień, id) co `_wiersze_roku`.
        dzien = date.fromisoformat(dzien_raportu)
        if (dzien, _PRZESUNIECIE_ID_RAPORTOW + int(raport_id)) < (dzien_utraty, id_utraty):
            continue
        netto = Decimal(str(netto_raportu))
        if netto <= _ZERO:
            continue
        wynik.append(
            ZwPoUtracie(
                numer=str(dowod), dzien=dzien, netto=netto.quantize(_GROSZ), dzien_utraty=dzien_utraty, raport=True
            )
        )
    return tuple(sorted(wynik, key=lambda z: (z.dzien, z.numer)))
