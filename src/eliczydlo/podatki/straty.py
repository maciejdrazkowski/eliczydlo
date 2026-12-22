"""Ewidencja strat z lat ubiegłych — art. 9 ust. 3 ustawy o PIT.

Strata ze źródła (pozarolnicza działalność gospodarcza) poniesiona w roku
`R` obniża dochód uzyskany z tego źródła w najbliższych pięciu latach
(t.j. Dz.U. 2026 poz. 592, art. 9 ust. 3). Ustawa daje dwie drogi:

* pkt 1: obniżenie w każdym z pięciu lat, z tym że kwota w którymkolwiek
  roku nie przekracza 50% straty;
* pkt 2: jednorazowe obniżenie w jednym z pięciu lat o kwotę nieprzekraczającą
  5 000 000 zł; nieodliczona kwota rozlicza się w pozostałych latach okresu,
  z limitem 50% straty w każdym z nich.

Obie drogi łączy się w dowolnej kolejności lat okresu: odliczenie do 50% można wpisać przed
jednorazowym i po nim, a jednorazowe najwyżej raz dla danej straty. Suma odliczeń nie przekracza
straty.

Limit 5 000 000 zł jest w pkt 2, nie w art. 9 ust. 3a (ust. 3a wyłącza
niektóre straty z ust. 3, nie wprowadza limitu).

Przyjęte wykładnie:

* Limit 50% dotyczy każdego odliczenia do udziału, także przed jednorazowym i po nim. Tekst
  pkt 2 („w pozostałych latach ... w którymkolwiek z tych lat”) ustawia go dla reszty po
  jednorazowym.
* Odliczenie między formami jest dozwolone. Strata i dochód należą do
  jednego źródła (pozarolnicza działalność), a forma opodatkowania nie
  wchodzi do warunków art. 9 ust. 3.
* Limity liczy się od pierwotnej straty, nie od jej reszty.
* Jednorazowe odliczenie przed programem (`jednorazowe_przed_programem`) wyczerpuje pkt 2: w programie
  wolno wtedy tylko odliczenie do udziału. Brak tej odpowiedzi (wiersz sprzed migracji 0356) to odmowa,
  nie zgadywanie.
* W roku odliczenia kwota nie przekracza dochodu tego roku ze źródła
  („obniżyć dochód uzyskany z tego źródła”). Dochód to wynik z KPiR po
  korekcie remanentowej, bez składek.
* Straty za rok z dochodem ujemnym w roku odliczenia nie da się odliczyć
  w tym roku: odliczenie jest najwyżej równe dochodowi.
* Art. 9 ust. 3a: strata z KPiR nie jest wyłączona z ust. 3, bo pkt 1 dotyczy
  zbycia rzeczy i praw z art. 10 ust. 1 pkt 8, czyli spoza działalności. Strata
  wpisana ręcznie (`reczne`) nie ma źródła widocznego dla programu, więc wyłączeń
  z ust. 3a nie sprawdza się; odpowiada za to wpisujący.

Reguły (50%, 5 000 000 zł, 5 lat) są w `podatki.rejestr_regul` z datami.
Program zna je od 1.01.2026, więc odliczenie za rok wcześniejszy niż 2026
program odmawia (`podatki.brak_reguly`); strata sprzed tego roku wpisuje się
jako `odliczono_przed_programem`. Reguły czyta się na 1 grudnia roku
odliczenia, tym samym dniem co pozostałe progi roczne.

Moduł czyta i zapisuje wiersze tabel strat, jak `podatki.pit37`. Bramę KPiR,
kwoty przepisane z tekstu i dziennik zdarzeń ma `uslugi.straty`. Importuje
wyłącznie `kpir.zamkniecie_roku`: `pit36_roczny` i `pit36l_roczny` wołają tu
`odliczone_w_roku`, więc ten moduł nie może wołać żadnego z nich (brak cyklu).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.kwoty import formatuj_kwote, formatuj_procent
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import rejestr_regul

__all__ = [
    "POCHODZENIA",
    "ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE",
    "Odliczenie",
    "Strata",
    "StanStraty",
    "dochod_po_innych_stratach",
    "dochod_zrodla_roku",
    "maks_odliczenie",
    "odliczenia_straty",
    "odliczone_w_roku",
    "sprawdz_odliczenia",
    "sprawdz_zgodnosc_z_ksiegami",
    "strata_z_ksiag",
    "usun_odliczenie",
    "usun_strate",
    "wczytaj_odliczenie",
    "wczytaj_strate",
    "wczytaj_straty",
    "wstaw_odliczenie",
    "wstaw_strate",
]

POCHODZENIA = ("reczne", "ksiegi")
_ZERO = Decimal("0")
_GROSZ = Decimal("0.01")
_KOD_JEDNORAZOWE_NIEZNANE = "podatki.strata_jednorazowe_nieznane"
_KOMUNIKAT_JEDNORAZOWE_NIEZNANE = (
    "Nie wiadomo, czy przed programem użyto jednorazowego odliczenia tej straty (wpis sprzed "
    "tej wersji programu). Usuń odliczenia tej straty i stratę, potem wpisz stratę ponownie z "
    "odpowiedzią „tak” albo „nie”."
)

#: Zdanie na wydruku rocznym, gdy odliczono stratę. Zaliczki miesięczne liczy ten sam
#: silnik co zeznanie: strata za rok pomniejsza dochód narastająco, nie więcej niż
#: dochód narastająco do danego miesiąca.
ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE = (
    "Zaliczki miesięczne za ten rok liczono narastająco od dochodu pomniejszonego o odliczoną stratę "
    "z lat ubiegłych (art. 44 ust. 3f dla liniowego, ust. 3 pkt 2 i 3 dla skali, w związku z art. 26 ust. 1 i art. 30c ust. 2 ustawy o PIT). "
    "Podatek do zapłaty albo nadpłata to podatek należny po odliczeniu minus zaliczki zapłacone."
)


@dataclass(frozen=True)
class Strata:
    id: int
    rok_powstania: int
    kwota: Decimal
    pochodzenie: str
    odliczono_przed_programem: Decimal
    uwagi: str | None
    jednorazowe_przed_programem: bool | None


@dataclass(frozen=True)
class Odliczenie:
    id: int
    strata_id: int
    rok: int
    kwota: Decimal
    jednorazowe: bool


@dataclass(frozen=True)
class StanStraty:
    """Strata razem z jej odliczeniami i tym, co z niej zostało."""

    strata: Strata
    odliczenia: tuple[Odliczenie, ...]

    @property
    def odliczono_w_programie(self) -> Decimal:
        return sum((o.kwota for o in self.odliczenia), _ZERO)

    @property
    def pozostalo(self) -> Decimal:
        return self.strata.kwota - self.strata.odliczono_przed_programem - self.odliczono_w_programie


def reguly(rok_odliczenia: int) -> tuple[Decimal, Decimal, int]:
    """(udział w 50%, limit jednorazowy, liczba lat) obowiązujące 1 grudnia
    roku odliczenia. Brak reguły na ten rok to `podatki.brak_reguly`."""
    dzien = date(rok_odliczenia, 12, 1)
    udzial = rejestr_regul.wartosc(rejestr_regul.PIT_STRATA_UDZIAL_ROCZNY, dzien)
    limit = rejestr_regul.wartosc(rejestr_regul.PIT_STRATA_LIMIT_JEDNORAZOWY, dzien)
    lata = int(rejestr_regul.wartosc(rejestr_regul.PIT_STRATA_LATA, dzien))
    return udzial, limit, lata


def _w_oknie(strata: Strata, rok: int) -> bool:
    _, _, lata = reguly(rok)
    return strata.rok_powstania < rok <= strata.rok_powstania + lata


def _strata(w: tuple) -> Strata:
    return Strata(
        id=w[0],
        rok_powstania=w[1],
        kwota=Decimal(w[2]),
        pochodzenie=w[3],
        odliczono_przed_programem=Decimal(w[4]),
        uwagi=w[5],
        jednorazowe_przed_programem=None if w[6] is None else bool(w[6]),
    )


def _odliczenie(w: tuple) -> Odliczenie:
    return Odliczenie(id=w[0], strata_id=w[1], rok=w[2], kwota=Decimal(w[3]), jednorazowe=bool(w[4]))


_SELECT_STRATA = (
    "SELECT id, rok_powstania, kwota, pochodzenie, odliczono_przed_programem, uwagi, "
    "jednorazowe_przed_programem FROM strata_z_lat"
)
_SELECT_ODLICZENIE = "SELECT id, strata_id, rok, kwota, jednorazowe FROM strata_odliczenie"


def wczytaj_strate(conn: sqlite3.Connection, strata_id: int) -> Strata | None:
    w = conn.execute(f"{_SELECT_STRATA} WHERE id = ?", (strata_id,)).fetchone()
    return None if w is None else _strata(tuple(w))


def wczytaj_odliczenie(conn: sqlite3.Connection, odliczenie_id: int) -> Odliczenie | None:
    w = conn.execute(f"{_SELECT_ODLICZENIE} WHERE id = ?", (odliczenie_id,)).fetchone()
    return None if w is None else _odliczenie(tuple(w))


def odliczenia_straty(conn: sqlite3.Connection, strata_id: int) -> tuple[Odliczenie, ...]:
    wiersze = conn.execute(f"{_SELECT_ODLICZENIE} WHERE strata_id = ? ORDER BY rok, id", (strata_id,)).fetchall()
    return tuple(_odliczenie(tuple(w)) for w in wiersze)


def wczytaj_straty(conn: sqlite3.Connection) -> tuple[StanStraty, ...]:
    """Wszystkie straty z ich odliczeniami, rok powstania rosnąco."""
    straty = [_strata(tuple(w)) for w in conn.execute(f"{_SELECT_STRATA} ORDER BY rok_powstania").fetchall()]
    wszystkie = [_odliczenie(tuple(w)) for w in conn.execute(f"{_SELECT_ODLICZENIE} ORDER BY rok, id").fetchall()]
    return tuple(
        StanStraty(strata=s, odliczenia=tuple(o for o in wszystkie if o.strata_id == s.id)) for s in straty
    )


def dochod_zrodla_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Dochód roku ze źródła (KPiR po korekcie remanentowej), nie niższy od
    zera. Najpierw kompletność roku — ten sam wzorzec co PIT-36 i PIT-36L:
    niezamknięty miesiąc to niewiedza, nie zero dochodu."""
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)
    return max(kpir_zamkniecie_roku.dochod_roczny(conn, rok), _ZERO)


def dochod_po_innych_stratach(conn: sqlite3.Connection, rok: int, strata_id: int) -> Decimal:
    """Dochód roku ze źródła pomniejszony o odliczenia INNYCH strat za ten rok. Odliczenie
    obniża dochód (art. 9 ust. 3), więc kolejna strata dostaje tylko resztę po wcześniejszych
    odliczeniach, nie mniej niż zero."""
    inne = sum(
        (
            Decimal(w[0])
            for w in conn.execute(
                "SELECT kwota FROM strata_odliczenie WHERE rok = ? AND strata_id <> ?", (rok, strata_id)
            ).fetchall()
        ),
        _ZERO,
    )
    return max(dochod_zrodla_roku(conn, rok) - inne, _ZERO)


def _limit_udzialu(kwota: Decimal, udzial: Decimal) -> Decimal:
    """Udział w stracie zaokrąglony W DÓŁ do grosza: limit nie może wyjść
    wyższy niż udział policzony dokładnie (100 000,01 zł straty to 50 000,00 zł)."""
    return (kwota * udzial).quantize(_GROSZ, rounding=ROUND_DOWN)


def maks_odliczenie(
    strata: Strata,
    istniejace: Sequence[Odliczenie],
    rok: int,
    *,
    jednorazowe: bool,
    dochod_roku: Decimal,
) -> Decimal:
    """Najwyższa kwota, jaką wolno odliczyć za `rok` przy `istniejących`
    odliczeniach tej straty. Zero, gdy nic nie wolno (rok poza oknem, strata
    wyczerpana, jednorazowe już użyte dla tej straty).

    `istniejące` to odliczenia INNYCH lat; odliczenie za `rok` nie może już
    istnieć (jedno odliczenie na rok i stratę pilnuje `sprawdz_odliczenia`)."""
    if not _w_oknie(strata, rok):
        return _ZERO
    if jednorazowe and strata.jednorazowe_przed_programem is None:
        raise PodatkiError(_KOMUNIKAT_JEDNORAZOWE_NIEZNANE, kod=_KOD_JEDNORAZOWE_NIEZNANE)
    udzial, limit, _ = reguly(rok)
    pozostalo = strata.kwota - strata.odliczono_przed_programem - sum((o.kwota for o in istniejace), _ZERO)
    if pozostalo <= _ZERO or dochod_roku <= _ZERO:
        return _ZERO
    if jednorazowe:
        if strata.jednorazowe_przed_programem or any(o.jednorazowe for o in istniejace):
            return _ZERO
        return min(limit, pozostalo, dochod_roku)
    return min(_limit_udzialu(strata.kwota, udzial), pozostalo, dochod_roku)


def sprawdz_odliczenia(strata: Strata, odliczenia: Sequence[Odliczenie]) -> None:
    """Sprawdza CAŁY zestaw odliczeń jednej straty (istniejące razem z nowym).

    Odmawia `PodatkiError` z przepisem i kwotą dopuszczalną, gdy któryś
    wpis łamie art. 9 ust. 3. Kontroluje też sumę: odliczenia razem z kwotą
    odliczoną przed programem nie mogą przekroczyć straty.
    Limit roku (dochód ze źródła) to inna kontrola, `odliczone_w_roku`."""
    lata = [o.rok for o in odliczenia]
    if len(set(lata)) != len(lata):
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma już odliczenie za ten rok. "
            "Jedno odliczenie na rok i stratę: usuń istniejące, zanim wpiszesz nowe.",
            kod="podatki.strata_odliczenie_duplikat",
        )
    jednorazowe = [o for o in odliczenia if o.jednorazowe]
    if len(jednorazowe) > 1:
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma już jednorazowe odliczenie za {jednorazowe[0].rok}. "
            "Jednorazowe odliczenie (art. 9 ust. 3 pkt 2) można wykorzystać raz dla jednej straty.",
            kod="podatki.strata_jednorazowe_drugi_raz",
        )
    suma = strata.odliczono_przed_programem
    for o in sorted(odliczenia, key=lambda x: (x.rok, x.id)):
        if o.kwota <= _ZERO:
            raise PodatkiError("Kwota odliczenia musi być dodatnia.", kod="podatki.strata_kwota")
        if not _w_oknie(strata, o.rok):
            _, _, lata_okna = reguly(o.rok)
            raise PodatkiError(
                f"Odliczenie za {o.rok} rok jest poza pięcioletnim okresem straty z {strata.rok_powstania} "
                f"(art. 9 ust. 3: {lata_okna} lata po roku powstania).",
                kod="podatki.strata_poza_okresem",
            )
        udzial, limit, _ = reguly(o.rok)
        if o.jednorazowe:
            if strata.jednorazowe_przed_programem is None:
                raise PodatkiError(_KOMUNIKAT_JEDNORAZOWE_NIEZNANE, kod=_KOD_JEDNORAZOWE_NIEZNANE)
            if strata.jednorazowe_przed_programem:
                raise PodatkiError(
                    f"Strata z {strata.rok_powstania} ma jednorazowe odliczenie przed programem (art. 9 ust. 3 "
                    "pkt 2 wykorzystane). W programie wolno tylko odliczenie do udziału z pkt 1.",
                    kod="podatki.strata_jednorazowe_przed_programem",
                )
            inne = sum((x.kwota for x in odliczenia if x.id != o.id), _ZERO)
            dopuszczalne = min(limit, strata.kwota - strata.odliczono_przed_programem - inne)
            if o.kwota > dopuszczalne:
                raise PodatkiError(
                    f"Odliczenie jednorazowe za {o.rok} rok: najwyżej {formatuj_kwote(dopuszczalne)} zł "
                    f"(limit {formatuj_kwote(limit)} zł i nieodliczona część straty).",
                    kod="podatki.strata_limit_jednorazowy",
                )
        else:
            dopuszczalne = _limit_udzialu(strata.kwota, udzial)
            if o.kwota > dopuszczalne:
                raise PodatkiError(
                    f"Odliczenie za {o.rok} rok: najwyżej {formatuj_kwote(dopuszczalne)} zł, czyli {formatuj_procent(udzial)} straty "
                    f"z {strata.rok_powstania} (art. 9 ust. 3 pkt 1 i 2).",
                    kod="podatki.strata_limit_udzialu",
                )
        suma += o.kwota
    if suma > strata.kwota:
        raise PodatkiError(
            f"Odliczenia razem ({formatuj_kwote(suma)} zł, z kwotą odliczoną przed rokiem programu) przekraczają "
            f"stratę z {strata.rok_powstania} ({formatuj_kwote(strata.kwota)} zł).",
            kod="podatki.strata_suma_przekracza",
        )


def strata_z_ksiag(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Strata roku wyliczona z zamkniętych ksiąg: `-dochod_roczny`, gdy
    dochód jest ujemny. Dochód dodatni albo zerowy to odmowa z komunikatem:
    program nie zapisuje straty zerowej ani nie zgaduje, że rok stratny."""
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)
    dochod = kpir_zamkniecie_roku.dochod_roczny(conn, rok)
    if dochod >= _ZERO:
        raise PodatkiError(
            f"Rok {rok} nie ma straty: dochód z ksiąg to {dochod} zł. Stratę wpisuje się tylko z "
            "roku, w którym dochód ze źródła jest ujemny.",
            kod="podatki.strata_brak_w_roku",
        )
    return -dochod


def sprawdz_zgodnosc_z_ksiegami(conn: sqlite3.Connection, strata: Strata) -> None:
    """Strata wyliczona z ksiąg musi nadal zgadzać się z zamkniętymi księgami
    roku powstania. Zmiana remanentu albo wpisów po wyliczeniu to odmowa,
    nie cicha różnica między zapisem a księgami."""
    if strata.pochodzenie != "ksiegi":
        return
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, strata.rok_powstania)
    dochod = kpir_zamkniecie_roku.dochod_roczny(conn, strata.rok_powstania)
    teraz = -dochod if dochod < _ZERO else _ZERO
    if teraz != strata.kwota:
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} zapisana z ksiąg ({strata.kwota} zł) nie zgadza się z "
            f"księgami teraz ({teraz} zł). Usuń ją i wylicz ponownie z ksiąg albo wpisz ręcznie.",
            kod="podatki.strata_niezgodna_z_ksiegami",
        )


def suma_odliczen_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma odliczeń strat za `rok`. Każda strata, której dotyczy ten rok,
    jest sprawdzona w całości (zestaw odliczeń, zgodność z księgami). Zero,
    gdy brak odliczeń: wtedy księgi nie są czytane, więc rok bez straty nie
    wymaga kompletności.

    Nie porównuje sumy z dochodem roku. Ten warunek wymaga zamkniętego roku,
    a zaliczka miesięczna liczy się w trakcie roku (`deklaracja.wylicz_narastajaco`
    sama ogranicza odliczenie do dochodu narastająco). Zeznanie roczne sprawdza
    sumę przez `odliczone_w_roku`."""
    strata_ids = [
        int(w[0])
        for w in conn.execute(
            "SELECT DISTINCT strata_id FROM strata_odliczenie WHERE rok = ? ORDER BY strata_id", (rok,)
        ).fetchall()
    ]
    if not strata_ids:
        return _ZERO
    suma = _ZERO
    for strata_id in strata_ids:
        strata = wczytaj_strate(conn, strata_id)
        if strata is None:
            raise PodatkiError(
                f"Odliczenie za {rok} wskazuje na nieistniejącą stratę {strata_id}.",
                kod="podatki.strata_brak",
            )
        odliczenia = odliczenia_straty(conn, strata_id)
        sprawdz_odliczenia(strata, odliczenia)
        sprawdz_zgodnosc_z_ksiegami(conn, strata)
        suma += sum((o.kwota for o in odliczenia if o.rok == rok), _ZERO)
    return suma


def odliczone_w_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Odliczenie strat do zeznania rocznego: suma odliczeń roku (sprawdzona
    przez `suma_odliczen_roku`), która nie przekracza dochodu roku ze źródła."""
    suma = suma_odliczen_roku(conn, rok)
    if suma == _ZERO:
        return suma
    dochod = dochod_zrodla_roku(conn, rok)
    if suma > dochod:
        raise PodatkiError(
            f"Odliczenia straty za {rok} rok ({formatuj_kwote(suma)} zł) przekraczają dochód roku ze źródła "
            f"({formatuj_kwote(dochod)} zł). Odliczenie nie może obniżyć dochodu poniżej zera (art. 9 ust. 3).",
            kod="podatki.strata_przekracza_dochod",
        )
    return suma


def wstaw_strate(
    conn: sqlite3.Connection,
    *,
    rok_powstania: int,
    kwota: Decimal,
    pochodzenie: str,
    odliczono_przed_programem: Decimal,
    jednorazowe_przed_programem: bool,
    uwagi: str | None,
) -> int:
    """Zapisuje stratę roku i zwraca jej `id`. Jedna strata na rok: drugi
    wpis za ten sam rok to odmowa z komunikatem, nie cicha zamiana."""
    if pochodzenie not in POCHODZENIA:
        raise PodatkiError(f"Nieznane pochodzenie straty: {pochodzenie!r}.", kod="podatki.strata_pochodzenie")
    if conn.execute("SELECT 1 FROM strata_z_lat WHERE rok_powstania = ?", (rok_powstania,)).fetchone():
        raise PodatkiError(
            f"Strata za {rok_powstania} rok jest już w ewidencji. Usuń ją, zanim wpiszesz nową.",
            kod="podatki.strata_duplikat",
        )
    kursor = conn.execute(
        "INSERT INTO strata_z_lat (rok_powstania, kwota, pochodzenie, odliczono_przed_programem, uwagi, "
        "jednorazowe_przed_programem) VALUES (?, ?, ?, ?, ?, ?)",
        (
            rok_powstania,
            f"{kwota:.2f}",
            pochodzenie,
            f"{odliczono_przed_programem:.2f}",
            uwagi,
            1 if jednorazowe_przed_programem else 0,
        ),
    )
    return int(kursor.lastrowid or 0)


def usun_strate(conn: sqlite3.Connection, strata_id: int) -> Strata:
    """Usuwa stratę bez odliczeń i zwraca usunięty wiersz (do dziennika).
    Strata z odliczeniami najpierw traci odliczenia: inaczej zostałyby
    odliczenia bez straty."""
    strata = wczytaj_strate(conn, strata_id)
    if strata is None:
        raise PodatkiError(f"Nie ma straty o numerze {strata_id}.", kod="podatki.strata_brak")
    if odliczenia_straty(conn, strata_id):
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma odliczenia. Usuń je najpierw, potem stratę.",
            kod="podatki.strata_ma_odliczenia",
        )
    conn.execute("DELETE FROM strata_z_lat WHERE id = ?", (strata_id,))
    return strata


def wstaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    strata_id: int,
    rok: int,
    kwota: Decimal,
    jednorazowe: bool,
) -> int:
    """Zapisuje odliczenie straty za `rok` i zwraca jego `id`. Sprawdzenie
    art. 9 ust. 3 (limity, okres, suma) robi usługa przed zapisem."""
    kursor = conn.execute(
        "INSERT INTO strata_odliczenie (strata_id, rok, kwota, jednorazowe) VALUES (?, ?, ?, ?)",
        (strata_id, rok, f"{kwota:.2f}", 1 if jednorazowe else 0),
    )
    return int(kursor.lastrowid or 0)


def usun_odliczenie(conn: sqlite3.Connection, odliczenie_id: int) -> Odliczenie:
    """Usuwa odliczenie i zwraca usunięty wiersz (do dziennika)."""
    odliczenie = wczytaj_odliczenie(conn, odliczenie_id)
    if odliczenie is None:
        raise PodatkiError(
            f"Nie ma odliczenia o numerze {odliczenie_id}.", kod="podatki.strata_odliczenie_brak"
        )
    conn.execute("DELETE FROM strata_odliczenie WHERE id = ?", (odliczenie_id,))
    return odliczenie
