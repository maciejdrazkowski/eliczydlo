"""Licznik limitu zwolnienia podmiotowego z VAT (art. 113 ustawy o VAT).

Podatnik zwolniony z VAT musi wiedzieć, ile rocznego limitu (240 000 zł
w 2026 r.) już zużył, zanim go przekroczy: od czynności, którą przekroczono
limit, zwolnienie traci moc (art. 113 ust. 5), a aktualizację zgłoszenia
rejestracyjnego VAT-R trzeba złożyć PRZED dniem utraty tego prawa
(art. 96 ust. 5 pkt 2). Liczba idzie do Skrzynki pracy (`uslugi.skrzynka`),
która układa z niej pozycję o wadze zależnej od stopnia zużycia.

Co wlicza się do sumy: WSZYSTKIE podstawy netto z rejestru sprzedaży roku
(K_10, K_13, K_15, K_17, K_19). Wyłączeń z art. 113 ust. 2 (dostawa
środków trwałych, czynności z art. 43 ust. 1 i podobne) program nie
wyróżnia — rejestr ich nie oznacza — więc liczy ostrożnie: może zawyżyć
zużycie i ostrzec za wcześnie, nigdy za późno. Ten sam powód, dla którego
do sumy wchodzą też faktury FP: to zwykła sprzedaż, tylko dokumentowana
do paragonu.

Od 1.01.2027 (Dz.U. 2026 poz. 1270, art. 1 pkt 29) art. 113 ust. 1a
wlicza do wartości sprzedaży z ust. 1 także czynności z art. 13 ust. 3,
czyli przemieszczenie własnych towarów przedsiębiorstwa do innego
państwa UE; za 2026 r. obowiązuje stara treść (art. 5 poz. 1270).
Program przemieszczenia towarów nie rejestruje, więc podatnik, który je
stosuje, może mieć w programie sumę zaniżoną.


Zwolnienie z art. 113 ust. 1 trzyma się na DWÓCH latach: sprzedaż nie może
przekroczyć limitu w poprzednim ani bieżącym roku podatkowym. Dlatego
`licznik` sprawdza też rok poprzedni i zamiast licznika zwraca
`UtrataPrawaWRoku`, gdy sprzedaż roku poprzedniego limit już
przekroczyła: wtedy zwolnienie w bieżącym roku nie przysługuje od
1 stycznia i liczenie „zużycia" byłoby pozorem. Powrót do zwolnienia
jest możliwy najwcześniej po upływie roku licząc od końca roku, w którym
prawo utracono (art. 113 ust. 11).

Moduł liczy i klasyfikuje, ale NIE składa pozycji skrzynki — teksty
pozycji są kontraktem `uslugi.skrzynka` (jedna waga, jeden układ zdań
ze wszystkimi pozostałymi źródłami).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul

__all__ = [
    "PROG_ALARMU",
    "PROG_OSTRZEZENIA",
    "ROK_PRZEMIESZCZENIA_W_LIMICIE",
    "LicznikZwolnienia",
    "licznik",
    "UtrataPrawaWRoku",
    "limit_roku",
    "poziom_tekstem",
]

#: Poziomy zużycia limitu, od najspokojniejszego. „Cisza" nie daje pozycji
#: w skrzynce: poniżej progu ostrzeżenia licznik nie jest decyzją, tylko
#: ciekawostką, a skrzynka zatłoczona ciekawostkami przestaje być czytana.
POZIOMY = ("cisza", "ostrzezenie", "alarm", "przekroczony")

#: Progi ostrzeżeń wobec limitu roku. 80 %: od tego miejsca jedna większa
#: faktura potrafi zużyć resztę limitu, więc czas rozważyć rezygnację
#: ze zwolnienia (art. 113 ust. 4) albo przyspieszyć decyzję o VAT-R.
#: 95 %: każda następna sprzedaż może być tą, od której zwolnienie traci
#: moc (art. 113 ust. 5). Dobór progów jest decyzją programu, nie przepisu:
#: ustawa zna tylko sam limit.
PROG_OSTRZEZENIA = Decimal("0.80")
PROG_ALARMU = Decimal("0.95")

#: Podstawy netto rejestru sprzedaży wliczane do limitu — pary kolumn
#: stawki z `_KOLUMNY_STAWKI` (`rejestr_vat.model`). Kolumn podatku (K_16,
#: K_18, K_20) nie ma w limicie: liczy się sprzedaż BEZ podatku.
_KOLUMNY_SPRZEDAZY = ("k_10", "k_13", "k_15", "k_17", "k_19")

#: Przejście 2025→2026 (art. 2 ust. 1 i 2 ustawy z 24.06.2025 r., Dz.U.
#: 2025 poz. 896): suma sprzedaży za 2025 r. wyższa niż 200 000 zł, ale
#: nie wyższa niż 240 000 zł, nie odbiera zwolnienia w 2026 r. Prog utraty
#: dla roku utraty 2025 jest więc 240 000 zł, choćby moduł stawek 2025
#: (dziś nieistniejący) mówił starą kwotę 200 000 zł: porównanie z nią
#: ogłaszałoby fałszywą utratę prawa dla 2026 r.
_LIMIT_2025_PRZEJSCIOWY = Decimal("240000.00")

#: Rok, od którego do wartości sprzedaży z ust. 1 wlicza się też czynności
#: z art. 13 ust. 3, czyli przemieszczenie własnych towarów do innego
#: państwa UE (art. 113 ust. 1a dodany ustawą z Dz.U. 2026 poz. 1270,
#: art. 1 pkt 29, w życie z 1.01.2027 wg art. 9; art. 5 poz. 1270: za rok
#: 2026 obowiązuje stara treść). Rejestr sprzedaży takich czynności nie
#: prowadzi (sprzedaż krajowa), więc od tego roku suma licznika może być
#: zaniżona, a pozycje skrzynki o tym przypominają.
ROK_PRZEMIESZCZENIA_W_LIMICIE = 2027

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class LicznikZwolnienia:
    """Zużycie rocznego limitu zwolnienia z VAT.

    `limit` jest już PO proporcji z art. 113 ust. 9 (pełny, gdy
    działalność trwa od 1 stycznia). `uzycie` to suma podstaw netto
    rejestru sprzedaży za rok — bez wyłączeń z ust. 2, patrz docstring
    modułu."""

    rok: int
    limit: Decimal
    uzycie: Decimal

    @property
    def procent(self) -> Decimal | None:
        """Zużycie w procentach limitu, w dół do pełnego procentu
        (zaokrąglenie w górę twierdziłoby o zużyciu, którego nie ma).
        `None`, gdy limit jest zerowy — procentów z zera się nie liczy."""
        if self.limit == _ZERO:
            return None
        return (self.uzycie / self.limit * 100).quantize(
            Decimal("1"), rounding=ROUND_DOWN
        )

    @property
    def poziom(self) -> str:
        """Jeden z `POZIOMY`: cisza / ostrzezenie / alarm / przekroczony."""
        if self.uzycie >= self.limit:
            return "przekroczony"
        if self.uzycie >= self.limit * PROG_ALARMU:
            return "alarm"
        if self.uzycie >= self.limit * PROG_OSTRZEZENIA:
            return "ostrzezenie"
        return "cisza"

    def zdanie_naruszenia(self) -> str:
        """Liczby pozycji skrzynki jednym napisem: „sprzedaż narastająco
        w 2026 r. doszła 84% limitu zwolnienia z VAT (115 000,00 z
        136 986,30 zł)". Poziom „cisza" nie dochodzi do tekstów: nie daje
        pozycji w skrzynce."""
        procent = self.procent
        procent_tekst = "" if procent is None else f" {procent:.0f}%"
        return (
            f"Sprzedaż narastająco w {self.rok} r. doszła{procent_tekst} limitu "
            f"zwolnienia z VAT ({formatuj_kwote(self.uzycie)} z "
            f"{formatuj_kwote(self.limit)} zł)"
        )


@dataclass(frozen=True)
class UtrataPrawaWRoku:
    """Prawo do zwolnienia utracone w ROKU POPRZEDNIM: w `rok` zwolnienie
    z art. 113 ust. 1 nie przysługuje od 1 stycznia, bo ust. 1 liczy
    sprzedaż „w poprzednim ani bieżącym roku podatkowym", a suma roku
    `rok_utraty` limit już przekroczyła. `limit` to limit roku utraty
    PO proporcji z ust. 9; ponowne skorzystanie ze zwolnienia jest
    możliwe najwcześniej od 1 stycznia `najwczesniejszy_powrot`
    (art. 113 ust. 11)."""

    rok: int
    rok_utraty: int
    suma: Decimal
    limit: Decimal

    @property
    def procent(self) -> Decimal:
        """Zużycie limitu w roku utraty, w dół do pełnego procentu — suma
        jest tu WIĘKSZA od limitu, więc procenty z przekroczenia zawsze
        mają sens."""
        if self.limit == _ZERO:
            return Decimal("100")
        return (self.suma / self.limit * 100).quantize(
            Decimal("1"), rounding=ROUND_DOWN
        )

    @property
    def najwczesniejszy_powrot(self) -> int:
        """Pierwszy rok, w którym zwolnienie może znowu obowiązywać: prawo
        utracone w roku R wraca najwcześniej po upływie roku licząc od
        końca R, czyli 1 stycznia R+2 (art. 113 ust. 11)."""
        return self.rok_utraty + 2

    def zdanie_naruszenia(self) -> str:
        """Liczby pozycji skrzynki jednym napisem — ta sama postać co
        `LicznikZwolnienia.zdanie_naruszenia`, tylko o roku utraty:
        „sprzedaż narastająco w 2026 r. doszła 104% limitu zwolnienia
        z VAT (250 000,00 z 240 000,00 zł)"."""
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
    """Limit roku pomniejszony proporcją z art. 113 ust. 9 (start w trakcie
    roku): „w proporcji do okresu prowadzonej działalności gospodarczej
    w roku podatkowym". Ustawa nie wskazuje metody — program liczy DNiami:
    od dnia rozpoczęcia (włącznie) do 31 grudnia, dzielone przez liczbę
    dni roku, z zaokrągleniem do grosza HALF_UP. Dni są jedyną miarą,
    której nie trzeba interpretować: miesiące i kwartały zaczynają się
    w różnych dniach tygodnia i mają różne długości.
    Działalność rozpoczęta przed rokiem albo 1 stycznia dostaje limit pełny;
    rozpoczęta po końcu roku dostaje zero — każda sprzedaż tego roku byłaby
    poza okresem prowadzenia działalności."""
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
    """Suma podstaw netto wierszy rejestru sprzedaży przez `Decimal` (patrz
    `_suma_sprzedazy_roku`: SQLite `SUM` nad tekstem liczyłby na floatach)."""
    suma = _ZERO
    for wiersz in wiersze:
        for kolumna in _KOLUMNY_SPRZEDAZY:
            wartosc = wiersz[kolumna]
            if wartosc is not None:
                suma += wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))
    return suma.quantize(_GROSZ)


def _suma_sprzedazy_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma podstaw netto rejestru sprzedaży roku. Kwoty w rejestrze są
    tekstem z groszami (`rejestr_vat.model` zapisuje `str(Decimal)`), więc
    suma idzie przez `Decimal` w Pythonie: SQLite `SUM` nad tekstem liczyłby
    na floatach, a dwie dziesiąte grosza różnicy na kwocie 240 000 zł
    rozstrzyga, czy pozycja alarmu ma się pokazać."""
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_SPRZEDAZY)} FROM rejestr_vat_sprzedaz "
        "WHERE okres LIKE ?",
        (f"{rok:04d}-%",),
    ).fetchall()
    return _suma_wierszy_sprzedazy(wiersze)


def ostatni_miesiac_sprzedazy(conn: sqlite3.Connection, rok: int) -> int:
    """Numer ostatniego miesiąca roku z wierszem rejestru sprzedaży (0, gdy wierszy nie
    ma). Miesiąc z wierszem wchodzi do zużycia jako wpisany, więc prognoza dolicza tempo
    dopiero od następnego miesiąca."""
    okres = conn.execute(
        "SELECT MAX(okres) FROM rejestr_vat_sprzedaz WHERE okres LIKE ?", (f"{rok:04d}-%",)
    ).fetchone()[0]
    return int(okres[5:7]) if okres else 0


def sprzedaz_okresow(conn: sqlite3.Connection, okresy: tuple[str, ...]) -> Decimal:
    """Suma podstaw netto rejestru sprzedaży za podane okresy 'RRRR-MM'. Tempo
    osi progów liczy się z zamkniętych miesięcy, nie z całego roku."""
    if not okresy:
        return _ZERO.quantize(_GROSZ)
    znaki = ", ".join("?" for _ in okresy)
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_SPRZEDAZY)} FROM rejestr_vat_sprzedaz "
        f"WHERE okres IN ({znaki})",
        tuple(okresy),
    ).fetchall()
    return _suma_wierszy_sprzedazy(wiersze)


def licznik(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, dzisiaj: date
) -> LicznikZwolnienia | UtrataPrawaWRoku | None:
    """Zużycie limitu zwolnienia z VAT roku, odmowa prawa z roku
    poprzedniego (`UtrataPrawaWRoku`) albo `None` dla czynnego podatnika
    VAT — pozycja limitu ma sens tylko tam, gdzie zwolnienie jeszcze
    obowiązuje albo dopiero się kończy.

    Art. 113 ust. 1 liczy sprzedaż „w poprzednim ani bieżącym roku
    podatkowym", więc najpierw rok poprzedni: gdy jego suma (naprawdę,
    nie ostrzegawczo: ust. 1 zwalnia, gdy sprzedaż limitu NIE
    przekroczyła, więc równość z limitem prawa nie odbiera) przekroczyła
    limit tamtego roku, w `rok` zwolnienie nie przysługuje od 1 stycznia
    i liczenie zużycia byłoby pozorem. Działalność rozpoczęta dopiero
    w `rok` tej oceny nie dostaje — w roku poprzednim firmy nie było.
    Roku poprzedniego bez stawek nie da się ocenić: pomijam go bez
    zgadywania i zostaje licznik bieżącego roku.
    Rok utraty 2025 jest wyjątkiem przejściowym: art. 2 ust. 1 i 2
    Dz.U. 2025 poz. 896 zostawia zwolnienie w 2026 r., gdy suma 2025 r.
    doszła do 240 000 zł, choć stary limit był 200 000 zł.

    Status czytany przez `podatki.profil.status_vat_biezacy` na `dzisiaj`:
    profil podatkowy wygrywa z `config.toml`, tak jak wszędzie. Wartości
    „zwolniony" i „niezarejestrowany" liczą się tu tak samo: oba znaczą,
    że firma sprzedaje bez naliczonego VAT w oparciu o art. 113."""
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzisiaj)
    if status == "czynny":
        return None
    rok_poprzedni = rok - 1
    if cfg.data_rozpoczecia.year <= rok_poprzedni:
        try:
            limit_poprzedni = _limit_w_proporcji(
                limit_roku(rok_poprzedni), cfg.data_rozpoczecia, rok_poprzedni
            )
            suma_poprzednia = _suma_sprzedazy_roku(conn, rok_poprzedni)
        except PodatkiError as blad:
            if blad.kod != "podatki.brak_stawek_dla_roku":
                raise
        else:
            if rok_poprzedni == 2025:
                # art. 2 ust. 1 i 2 Dz.U. 2025 poz. 896: suma 2025 r. do
                # 240 000 zł zachowuje zwolnienie w 2026 r., choćby moduł
                # stawek 2025 mówił starą kwotę 200 000 zł.
                limit_poprzedni = max(limit_poprzedni, _LIMIT_2025_PRZEJSCIOWY)
            if suma_poprzednia > limit_poprzedni:
                return UtrataPrawaWRoku(
                    rok=rok,
                    rok_utraty=rok_poprzedni,
                    suma=suma_poprzednia,
                    limit=limit_poprzedni,
                )
    limit = _limit_w_proporcji(limit_roku(rok), cfg.data_rozpoczecia, rok)
    return LicznikZwolnienia(
        rok=rok, limit=limit, uzycie=_suma_sprzedazy_roku(conn, rok)
    )


def poziom_tekstem(poziom: str) -> str:
    """Poziom po polsku do tytułu pozycji skrzynki — jedno źródło nazw,
    żeby okno, strona i CLI nazywały stopień zużycia tymi samymi słowami."""
    return {
        "ostrzezenie": "zbliża się do limitu zwolnienia z VAT",
        "alarm": "prawie wyczerpuje limit zwolnienia z VAT",
        "przekroczony": "przekroczył limit zwolnienia z VAT",
    }[poziom]
