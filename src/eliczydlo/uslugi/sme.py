"""Zwolnienie z VAT w innym państwie UE: procedura SME (art. 113b ustawy o VAT).

Człowiek wpisuje numer EX nadany przez naczelnika urzędu skarbowego (art. 113b ust. 4 pkt 1),
państwa, w których z niego korzysta, i kurs euro EBC roku (art. 113a ust. 8 w zw. z art. 113b
ust. 21). Z tego program liczy:

- roczny obrót na terytorium UE z faktur sprzedaży: nabywcom z Polski i z państw UE, w euro.
  Limit 100 000 euro w poprzednim i w bieżącym roku (art. 113a ust. 1 pkt 1, na który odsyła
  art. 113b ust. 1). Kraj nabywcy przesądza o miejscu świadczenia, bo faktura niesie kraj
  nabywcy, a nie miejsce czynności. Złotówki przelicza się kursem euro EBC roku sprzedaży; inna waluta bez kursu EBC tej waluty to odmowa,
- odmowę faktury ze zwolnieniem SME, gdy brakuje numeru EX, państwa nie ma na liście, numer
  jeszcze nie obowiązuje albo sprzedaż przekracza limit od dnia tej sprzedaży (art. 113a ust. 7),
- informację kwartalną (art. 113b ust. 14 i 15) i termin jej złożenia.

Zwolnienie w innym państwie dotyczy tylko sprzedaży, którą to państwo opodatkowuje. Adnotację
wymaganą przez prawo tego państwa program nie wpisuje.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import podsumuj_pozycje
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.terminarz.swieta import dzien_roboczy_numer
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.faktury.model import DaneFaktury

__all__ = [
    "EU_BEZ_POLSKI",
    "InformacjaKwartalna",
    "Przekroczenie",
    "SprzedazUE",
    "StanRoku",
    "Zwolnienie",
    "granice_kwartalu",
    "informacja_kwartalna",
    "informacja_zlozona",
    "kurs_euro",
    "kurs_wpis",
    "kurs_z_tekstu",
    "limit_roku",
    "limit_roku_znany",
    "przekroczenie",
    "stan_roku",
    "suma_roku",
    "termin_nominalny_informacji",
    "termin_informacji_kwartalnej",
    "termin_przekroczenia",
    "zapisz_kurs_euro",
    "zapisz_wydruk_informacji",
    "zapisz_zlozenie_informacji",
    "zapisz_zwolnienie",
    "zastosuj_zwolnienie",
    "zwolnienie",
]

#: Państwa członkowskie UE bez Polski: państwa, w których podatnik z Polski może korzystać ze SME.
EU_BEZ_POLSKI: frozenset[str] = frozenset(
    {
        "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
        "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PT", "RO", "SE", "SI", "SK",
    }
)

#: Kraje nabywcy liczone do obrotu UE: Polska (sprzedaż na terytorium kraju wchodzi do limitu,
#: art. 113a ust. 1 pkt 1: „w tym wartość sprzedaży na terytorium kraju”) i państwa UE.
_KRAJE_OBROTU_UE: frozenset[str] = EU_BEZ_POLSKI | {"PL"}

_NUMER_EX = re.compile(r"PL[A-Z0-9]{1,20}EX")
_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


def limit_roku(rok: int) -> Decimal:
    """Limit obrotu UE z rejestru reguł (100 000 euro). Brak wartości to wyjątek, nie domyślna."""
    return rejestr_regul.wartosc(rejestr_regul.SME_LIMIT_OBROTU_UE, date(rok, 1, 1))


def limit_roku_znany(rok: int) -> Decimal | None:
    """Limit obrotu UE roku albo `None`, gdy rejestr regł nie ma reguły na ten rok (przed 1.01.2025, od kiedy
    obowiązują art. 113a i 113b). Brak reguły to nie zero: nie wolno go porównywać z obrotem."""
    if not rejestr_regul.obowiazuje_klucz(rejestr_regul.SME_LIMIT_OBROTU_UE, date(rok, 1, 1)):
        return None
    return limit_roku(rok)


@dataclass(frozen=True)
class Zwolnienie:
    """Numer EX podmiotu i państwa, w których z niego korzysta."""

    numer_ex: str
    panstwa: tuple[str, ...]
    od: date


@dataclass(frozen=True)
class StanRoku:
    """Stan zwolnienia SME roku dla ekranu: numer EX, kurs EBC z jego źródłem, obrót UE wobec limitu.

    `obrot` jest `None`, gdy nie da się go policzyć (np. faktura w walucie obcej bez kursu). Powód
    jest w `brak_obrotu`, żeby ekran pokazał przyczynę zamiast zera. `limit` jest `None`, gdy rejestr
    nie ma limitu na ten rok; powód jest w `brak_limitu`, a obrót nie jest wtedy porównywany z niczym."""

    rok: int
    zwolnienie: Zwolnienie | None
    kurs: Decimal | None
    kurs_dzien: date | None
    kurs_zrodlo: str | None
    limit: Decimal | None
    brak_limitu: str | None
    obrot: Decimal | None
    brak_obrotu: str | None
    przekroczenie: Przekroczenie | None

    @property
    def kurs_tekst(self) -> str | None:
        """Kurs z przecinkiem, tak jak go zapisano (cztery miejsca zostają): `4,2500`."""
        return None if self.kurs is None else format(self.kurs, "f").replace(".", ",")

    def opis_przekroczenia(self) -> str | None:
        """Zdanie dla człowieka: która sprzedaż przekroczyła limit i do kiedy informacja (art. 113b ust. 17)."""
        if self.przekroczenie is None:
            return None
        sprzedaz = self.przekroczenie.sprzedaz
        return (
            f"Limit przekroczony sprzedażą {sprzedaz.numer} z {sprzedaz.dzien.strftime('%d.%m.%Y')} "
            f"({sprzedaz.kraj}): obrót {formatuj_kwote(self.przekroczenie.suma)} euro wobec limitu "
            f"{formatuj_kwote(self.przekroczenie.limit)} euro. Od tej sprzedaży zwolnienie SME traci moc "
            "(art. 113a ust. 7 ustawy o VAT), a informacja o przekroczeniu jest do "
            f"{termin_przekroczenia(sprzedaz.dzien).strftime('%d.%m.%Y')} (art. 113b ust. 17)."
        )


@dataclass(frozen=True)
class SprzedazUE:
    """Sprzedaż faktury wliczona do obrotu UE: wartość netto w euro."""

    faktura_id: int
    numer: str
    dzien: date
    kraj: str
    eur: Decimal


@dataclass(frozen=True)
class Przekroczenie:
    """Sprzedaż, po której narastający obrót roku przekroczył limit."""

    sprzedaz: SprzedazUE
    suma: Decimal
    limit: Decimal


@dataclass(frozen=True)
class InformacjaKwartalna:
    """Dane informacji kwartalnej (art. 113b ust. 15): obroty per państwo za kwartał."""

    rok: int
    kwartal: int
    numer_ex: str
    obroty: tuple[tuple[str, Decimal], ...]
    termin: date
    termin_nominalny: date

    @property
    def razem(self) -> Decimal:
        return sum((eur for _, eur in self.obroty), _ZERO)

    def tekst(self) -> str:
        """Treść wydruku: to, co trafia do e-Urzędu Skarbowego (ust. 18), zapisane dla człowieka."""
        linie = [
            f"Informacja kwartalna SME za {self.kwartal}. kwartał {self.rok} r.",
            f"Numer identyfikacyjny EX: {self.numer_ex}",
            f"Termin złożenia: {self.termin.strftime('%d.%m.%Y')} (art. 113b ust. 14 pkt 1 ustawy o VAT)",
        ]
        if self.termin != self.termin_nominalny:
            linie.append(
                f"  ostatni dzień terminu {self.termin_nominalny.strftime('%d.%m.%Y')} przypada na dzień wolny, "
                "więc termin przechodzi na najbliższy dzień roboczy"
            )
        linie.append("Obroty w euro per państwo (art. 113b ust. 15):")
        if not self.obroty:
            linie.append("  brak sprzedaży w kwartale")
        for kraj, eur in self.obroty:
            opis = " (sprzedaż na terytorium kraju)" if kraj == "PL" else ""
            linie.append(f"  {kraj}{opis}: {formatuj_kwote(eur)} euro")
        linie.append(f"Razem: {formatuj_kwote(self.razem)} euro")
        linie.append(
            "Składa się wyłącznie przez konto w e-Urzędzie Skarbowym (art. 113b ust. 18); "
            "program przygotowuje treść, nie wysyła."
        )
        return "\n".join(linie) + "\n"


def kurs_z_tekstu(tekst: str) -> Decimal:
    """Kurs wpisany w formularzu albo w wierszu poleceń: „4,2500” albo „4.2500”, dodatni."""
    try:
        kurs = Decimal(tekst.strip().replace(",", "."))
    except (InvalidOperation, AttributeError) as blad:
        raise NieprawidloweDaneError(f"Kurs {tekst!r} nie jest liczbą, np. 4,2500.") from blad
    if not kurs.is_finite() or kurs <= 0:
        raise NieprawidloweDaneError("Kurs euro musi być dodatni.")
    return kurs


def zwolnienie(conn: sqlite3.Connection) -> Zwolnienie | None:
    """Wpisany numer EX i państwa, albo `None`, gdy podmiot nie ma numeru SME."""
    wiersz = conn.execute("SELECT numer_ex, panstwa, od FROM zwolnienie_sme WHERE id = 1").fetchone()
    if wiersz is None:
        return None
    return Zwolnienie(
        numer_ex=wiersz[0],
        panstwa=tuple(wiersz[1].split(",")),
        od=date.fromisoformat(wiersz[2]),
    )


def zapisz_zwolnienie(
    conn: sqlite3.Connection,
    *,
    numer_ex: str,
    panstwa: Iterable[str],
    od: date,
    kontekst: Kontekst,
) -> Zwolnienie:
    """Zapisuje numer EX, państwa i dzień obowiązywania. Ponowny zapis zastępuje poprzedni."""
    numer = numer_ex.strip().upper()
    if not _NUMER_EX.fullmatch(numer):
        raise NieprawidloweDaneError(
            f"Numer EX {numer_ex!r} nie ma postaci PL, znaków i końcówki EX, np. PL123456EX. "
            "Przepisz go z decyzji naczelnika urzędu skarbowego (art. 113b ust. 4 pkt 1)."
        )
    kody = sorted({k.strip().upper() for k in panstwa if k.strip()})
    if not kody:
        raise NieprawidloweDaneError("Podaj co najmniej jedno państwo członkowskie, w którym korzystasz ze zwolnienia.")
    if "PL" in kody:
        raise NieprawidloweDaneError("PL to kraj podatnika, nie państwo SME. Podaj państwa UE bez Polski.")
    obce = [k for k in kody if k not in EU_BEZ_POLSKI]
    if obce:
        raise NieprawidloweDaneError(
            f"Nie ma takiego państwa członkowskiego: {', '.join(obce)}. Podaj dwuliterowe kody UE, np. DE, CZ."
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO zwolnienie_sme (id, numer_ex, panstwa, od) VALUES (1, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET numer_ex = excluded.numer_ex, "
                "panstwa = excluded.panstwa, od = excluded.od",
                (numer, ",".join(kody), od.isoformat()),
            )
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_zapisane",
                encja="zwolnienie_sme",
                encja_id=1,
                dane_po={"numer_ex": numer, "panstwa": kody, "od": od.isoformat()},
            )
    return Zwolnienie(numer_ex=numer, panstwa=tuple(kody), od=od)


def kurs_wpis(conn: sqlite3.Connection, rok: int) -> tuple[Decimal, date, str] | None:
    """Kurs euro EBC roku `rok` z dniem ogłoszenia i źródłem, albo `None`, gdy nikt go nie wpisał."""
    wiersz = conn.execute("SELECT kurs, dzien_kursu, zrodlo FROM kurs_euro_sme WHERE rok = ?", (rok,)).fetchone()
    if wiersz is None:
        return None
    return Decimal(wiersz[0]), date.fromisoformat(wiersz[1]), wiersz[2]


def kurs_euro(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Kurs euro EBC roku `rok`, albo `None`, gdy nikt go nie wpisał."""
    wpis = kurs_wpis(conn, rok)
    return None if wpis is None else wpis[0]


def zapisz_kurs_euro(
    conn: sqlite3.Connection,
    *,
    rok: int,
    dzien_kursu: date,
    kurs: Decimal,
    zrodlo: str,
    kontekst: Kontekst,
) -> None:
    """Zapisuje kurs euro EBC roku `rok`, ogłoszony `dzien_kursu`: pierwszy dzień roku albo najbliższy,
    w którym EBC go opublikował. Kurs roku jest niezmienny, bo wpływa na przeliczone faktury."""
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs euro musi być dodatni.")
    if dzien_kursu.year != rok:
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem roku {rok}. Podaj dzień z roku {rok}: "
            "pierwszy dzień roku albo najbliższy, w którym EBC go opublikował."
        )
    if not zrodlo.strip():
        raise NieprawidloweDaneError("Podaj źródło kursu, np. „kurs EBC EUR/PLN z 4.01.2027”.")
    if kurs_euro(conn, rok) is not None:
        raise NieprawidloweDaneError(
            f"Kurs euro EBC na rok {rok} już jest. Kursu roku nie zmienia się, bo wpływa na przeliczone faktury."
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO kurs_euro_sme (rok, kurs, dzien_kursu, zrodlo) VALUES (?, ?, ?, ?)",
                (rok, format(kurs, "f"), dzien_kursu.isoformat(), zrodlo.strip()),
            )
            dziennik.zapisz(
                conn,
                operacja="kurs_euro_sme_zapisany",
                encja="kurs_euro_sme",
                encja_id=rok,
                dane_po={
                    "rok": rok,
                    "kurs": format(kurs, "f"),
                    "dzien_kursu": dzien_kursu.isoformat(),
                    "zrodlo": zrodlo.strip(),
                },
            )

def informacja_zlozona(conn: sqlite3.Connection, *, rok: int, kwartal: int) -> date | None:
    """Dzień złożenia informacji kwartalnej roku i kwartału wpisany przez człowieka, albo `None`."""
    wiersz = conn.execute(
        "SELECT data_zlozenia FROM sme_informacja_zlozona WHERE rok = ? AND kwartal = ?", (rok, kwartal)
    ).fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def zapisz_zlozenie_informacji(
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    data_zlozenia: date,
    kontekst: Kontekst,
) -> None:
    """Odnotowuje, że informację kwartalną za `kwartal` roku `rok` złożono w e-Urzędzie Skarbowym dnia
    `data_zlozenia`. Program jej nie wysyła, więc wpis jest oświadczeniem człowieka. Pozycja kwartału znika
    ze Skrzynki. Informacja składa się po końcu kwartału, a wpisu jednego kwartału nie zmienia się."""
    if kwartal not in (1, 2, 3, 4):
        raise NieprawidloweDaneError(f"Kwartał {kwartal} nie istnieje: podaj 1, 2, 3 albo 4.")
    if zwolnienie(conn) is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX: informacja kwartalna dotyczy podatnika z numerem SME. CO ZROBIĆ: "
            "wpisz numer EX poleceniem `sme ustaw --ex PLxxxxEX --panstwa DE --od RRRR-MM-DD`."
        )
    koniec = granice_kwartalu(rok, kwartal)[1]
    if data_zlozenia < koniec:
        raise NieprawidloweDaneError(
            f"Informację za {kwartal}. kwartał {rok} r. składa się po jego końcu ({koniec.strftime('%d.%m.%Y')}), "
            f"a podano {data_zlozenia.strftime('%d.%m.%Y')}."
        )
    zlozona = informacja_zlozona(conn, rok=rok, kwartal=kwartal)
    if zlozona is not None:
        raise NieprawidloweDaneError(
            f"Złożenie informacji za {kwartal}. kwartał {rok} r. jest już odnotowane z dnia "
            f"{zlozona.strftime('%d.%m.%Y')}. Program nie zmienia tego wpisu."
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO sme_informacja_zlozona (rok, kwartal, data_zlozenia) VALUES (?, ?, ?)",
                (rok, kwartal, data_zlozenia.isoformat()),
            )
            dziennik.zapisz(
                conn,
                operacja="sme_informacja_zlozona_zapisana",
                encja="sme_informacja_zlozona",
                dane_po={"rok": rok, "kwartal": kwartal, "data_zlozenia": data_zlozenia.isoformat()},
            )


def zapisz_wydruk_informacji(cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kwartal: int) -> Path:
    """Zapisuje do katalogu eksportu treść informacji kwartalnej (art. 113b ust. 15) i zwraca jej
    ścieżkę. Składa ją człowiek przez e-Urząd Skarbowy (ust. 18); program tylko przygotowuje plik."""
    informacja = informacja_kwartalna(conn, rok=rok, kwartal=kwartal)
    sciezka = cfg.sciezka("eksport") / f"sme-informacja-{rok}-kw{kwartal}.txt"
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_text(informacja.tekst(), encoding="utf-8", newline="\n")
    return sciezka


def _eur(conn: sqlite3.Connection, *, numer: str, dzien: date, waluta: str, netto: Decimal) -> Decimal:
    """Wartość netto faktury w euro. Waluta euro idzie wprost, złotówki przez kurs euro EBC roku
    sprzedaży (art. 113a ust. 8 w zw. z art. 113b ust. 21 ustawy o VAT). Inna waluta wymaga kursu
    EBC tej waluty z pierwszego dnia roku, którego program nie przechowuje. Nie przelicza jej kursem
    NBP z faktury: to byłoby przybliżenie, a ustawa wskazuje kurs EBC."""
    if waluta == "EUR":
        return netto.quantize(_GROSZ, ROUND_HALF_UP)
    if waluta != "PLN":
        raise NieprawidloweDaneError(
            f"Faktura {numer} w walucie {waluta} nie wchodzi do obrotu SME: limit liczy się kursem EBC "
            f"{waluta}/EUR z pierwszego dnia roku {dzien.year} (art. 113a ust. 8 w zw. z art. 113b ust. 21), "
            "a program takiego kursu nie ma. Dopóki go nie ma, obrót UE tego roku nie da się policzyć."
        )
    pln = netto
    kurs = kurs_euro(conn, dzien.year)
    if kurs is None:
        raise NieprawidloweDaneError(
            f"Brak kursu euro EBC na rok {dzien.year}, potrzebnego do przeliczenia faktury {numer} na euro "
            f"(limit SME). CO ZROBIĆ: wpisz kurs EBC z pierwszego dnia roku {dzien.year} (albo najbliższego, "
            f"w którym EBC go opublikował): sme kurs --rok {dzien.year} --kurs KURS --dzien RRRR-MM-DD "
            "--zrodlo OPIS_ZRODLA."
        )
    return (pln / kurs).quantize(_GROSZ, ROUND_HALF_UP)


def _sprzedaz_w_przedziale(conn: sqlite3.Connection, od: date, do: date) -> tuple[SprzedazUE, ...]:
    """Faktury sprzedaży wystawione (nie robocze i nie odrzucone) z obrotem UE w przedziale dat,
    w kolejności dnia sprzedaży i numeru wewnętrznego. Kwoty w euro."""
    wiersze = conn.execute(
        "SELECT id, numer, COALESCE(data_sprzedazy, data_wystawienia), nabywca_kod_kraju, waluta, "
        "netto FROM faktura_sprzedazy "
        "WHERE status NOT IN ('robocza', 'odrzucona') "
        "AND COALESCE(data_sprzedazy, data_wystawienia) BETWEEN ? AND ? "
        "ORDER BY COALESCE(data_sprzedazy, data_wystawienia), id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    wynik: list[SprzedazUE] = []
    for faktura_id, numer, dzien_tekst, kraj, waluta, netto in wiersze:
        if kraj not in _KRAJE_OBROTU_UE:
            continue
        if netto is None:
            raise NieprawidloweDaneError(f"Faktura {numer} nie ma kwoty netto, więc nie wchodzi do obrotu SME.")
        dzien = date.fromisoformat(dzien_tekst)
        wynik.append(
            SprzedazUE(
                faktura_id=faktura_id,
                numer=numer,
                dzien=dzien,
                kraj=kraj,
                eur=_eur(
                    conn,
                    numer=numer,
                    dzien=dzien,
                    waluta=waluta,
                    netto=Decimal(netto),
                ),
            )
        )
    return tuple(wynik)


def _suma(sprzedaz: Iterable[SprzedazUE]) -> Decimal:
    return sum((s.eur for s in sprzedaz), _ZERO).quantize(_GROSZ, ROUND_HALF_UP)


def _rok(conn: sqlite3.Connection, rok: int) -> tuple[SprzedazUE, ...]:
    return _sprzedaz_w_przedziale(conn, date(rok, 1, 1), date(rok, 12, 31))


def suma_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Obrót UE roku w euro, z zaokrągleniem do grosza."""
    return _suma(_rok(conn, rok))


def przekroczenie(conn: sqlite3.Connection, rok: int) -> Przekroczenie | None:
    """Pierwsza sprzedaż roku, po której narastający obrót przekracza limit. Równość z limitem
    nie przekracza go (art. 113a ust. 1 pkt 1: „nie przekroczył”). Roku bez limitu w rejestrze nie bada."""
    limit = limit_roku_znany(rok)
    if limit is None:
        return None
    suma = _ZERO
    for sprzedaz in _rok(conn, rok):
        suma += sprzedaz.eur
        if suma > limit:
            return Przekroczenie(sprzedaz=sprzedaz, suma=suma.quantize(_GROSZ, ROUND_HALF_UP), limit=limit)
    return None


def stan_roku(conn: sqlite3.Connection, rok: int) -> StanRoku:
    """Stan zwolnienia SME roku. Brak danych do policzenia obrotu nie przerywa odczytu: obrót zostaje
    pusty z powodem (`brak_obrotu`), a numer EX i kurs są widoczne, żeby człowiek wiedział, co wpisać."""
    wpis = kurs_wpis(conn, rok)
    limit = limit_roku_znany(rok)
    brak_limitu: str | None = None
    if limit is None:
        brak_limitu = (
            f"Rejestr reguł nie ma limitu obrotu UE na {rok} r. (art. 113a i 113b ustawy o VAT), "
            "więc obrót roku nie jest porównywany z limitem."
        )
    obrot: Decimal | None
    przekroczenie_roku: Przekroczenie | None
    brak: str | None
    try:
        obrot = suma_roku(conn, rok)
        przekroczenie_roku = przekroczenie(conn, rok)
        brak = None
    except NieprawidloweDaneError as blad:
        obrot = None
        przekroczenie_roku = None
        brak = str(blad)
    return StanRoku(
        rok=rok,
        zwolnienie=zwolnienie(conn),
        kurs=None if wpis is None else wpis[0],
        kurs_dzien=None if wpis is None else wpis[1],
        kurs_zrodlo=None if wpis is None else wpis[2],
        limit=limit,
        brak_limitu=brak_limitu,
        obrot=obrot,
        brak_obrotu=brak,
        przekroczenie=przekroczenie_roku,
    )


def termin_przekroczenia(dzien: date) -> date:
    """Termin informacji kwartalnej po przekroczeniu limitu: 15 dni roboczych liczonych od dnia
    przekroczenia (art. 113b ust. 17). Dzień przekroczenia się nie liczy, więc wynik to dzień roboczy."""
    return dzien_roboczy_numer(dzien, int(rejestr_regul.wartosc(rejestr_regul.SME_DNI_INFORMACJI_PO_PRZEKROCZENIU, dzien)))


def termin_nominalny_informacji(rok: int, kwartal: int) -> date:
    """Ostatni dzień miesiąca po kwartale. „W terminie miesiąca od końca kwartału” to termin miesięczny
    liczony od pierwszego dnia po kwartale (art. 113b ust. 14 pkt 1 w zw. z art. 111 § 1 i 115 § 3
    Ordynacji podatkowej). Może wypaść w dzień wolny."""
    if kwartal not in (1, 2, 3, 4):
        raise NieprawidloweDaneError(f"Kwartał {kwartal} nie istnieje: podaj 1, 2, 3 albo 4.")
    miesiac = 3 * kwartal + 1
    rok_terminu = rok + 1 if miesiac > 12 else rok
    miesiac = 1 if miesiac > 12 else miesiac
    return date(rok_terminu, miesiac, calendar.monthrange(rok_terminu, miesiac)[1])


def termin_informacji_kwartalnej(rok: int, kwartal: int) -> date:
    """Termin złożenia informacji kwartalnej. Gdy ostatni dzień terminu przypada na sobotę, niedzielę
    albo dzień ustawowo wolny, termin przechodzi na najbliższy dzień roboczy: art. 113b ust. 14 pkt 1
    („termin ten upływa również, gdy ostatni dzień terminu przypada na sobotę lub dzień ustawowo wolny
    od pracy”), tak jak art. 12 § 5 Ordynacji podatkowej (`terminarz.model.przesun_na_dzien_roboczy`)."""
    return przesun_na_dzien_roboczy(termin_nominalny_informacji(rok, kwartal))


def granice_kwartalu(rok: int, kwartal: int) -> tuple[date, date]:
    miesiac_koncowy = 3 * kwartal
    return (
        date(rok, 3 * kwartal - 2, 1),
        date(rok, miesiac_koncowy, calendar.monthrange(rok, miesiac_koncowy)[1]),
    )


def informacja_kwartalna(conn: sqlite3.Connection, *, rok: int, kwartal: int) -> InformacjaKwartalna:
    """Dane informacji kwartalnej: obroty w euro per państwo, również Polski, za kwartał."""
    zw = zwolnienie(conn)
    if zw is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX: informacja kwartalna dotyczy podatnika z numerem SME. CO ZROBIĆ: "
            "wpisz numer EX poleceniem `sme ustaw --ex PLxxxxEX --panstwa DE --od RRRR-MM-DD`."
        )
    od, do = granice_kwartalu(rok, kwartal)
    obroty: dict[str, Decimal] = {}
    for sprzedaz in _sprzedaz_w_przedziale(conn, od, do):
        obroty[sprzedaz.kraj] = obroty.get(sprzedaz.kraj, _ZERO) + sprzedaz.eur
    return InformacjaKwartalna(
        rok=rok,
        kwartal=kwartal,
        numer_ex=zw.numer_ex,
        obroty=tuple(sorted((k, v.quantize(_GROSZ, ROUND_HALF_UP)) for k, v in obroty.items())),
        termin=termin_informacji_kwartalnej(rok, kwartal),
        termin_nominalny=termin_nominalny_informacji(rok, kwartal),
    )


def zastosuj_zwolnienie(conn: sqlite3.Connection, dane: DaneFaktury, numer: str) -> DaneFaktury:
    """Sprawdza zwolnienie SME faktury i dopisuje numer EX do danych. Wołana przed rezerwacją numeru
    przez każdego klienta (przez `uslugi.zwolnienie_vat.z_ostrzezeniami_limitu`), więc odmowa nie
    zostawia numeru faktury. Bez zwolnienia SME zwraca dane bez zmian."""
    kraj = dane.zwolnienie_sme_kraj
    if kraj is None:
        return dane
    zw = zwolnienie(conn)
    if zw is None:
        raise FakturyError(
            "Faktura ze zwolnieniem SME wymaga numeru EX, którego w programie nie ma. CO ZROBIĆ: wpisz go "
            "poleceniem `sme ustaw --ex PLxxxxEX --panstwa DE --od RRRR-MM-DD`.",
            kod="sme.brak_numeru_ex",
        )
    if kraj not in zw.panstwa:
        raise FakturyError(
            f"Państwo {kraj} nie jest na liście państw ze zwolnieniem SME ({', '.join(zw.panstwa)}). "
            "CO ZROBIĆ: dodaj je poleceniem `sme ustaw` z pełną listą państw.",
            kod="sme.panstwo_spoza_listy",
        )
    dzien = dane.data_sprzedazy or dane.data_wystawienia
    if dzien < zw.od:
        raise FakturyError(
            f"Numer EX {zw.numer_ex} obowiązuje od {zw.od.strftime('%d.%m.%Y')}, a sprzedaż jest z "
            f"{dzien.strftime('%d.%m.%Y')}. Zwolnienia SME przed tą datą nie ma.",
            kod="sme.przed_numerem_ex",
        )
    limit = limit_roku(dzien.year)
    if suma_roku(conn, dzien.year - 1) > limit:
        raise FakturyError(
            f"Obrót UE w {dzien.year - 1} r. przekroczył {formatuj_kwote(limit)} euro, więc zwolnienie SME "
            f"nie przysługuje w {dzien.year} r. (art. 113a ust. 1 pkt 1 w zw. z art. 113b ust. 1 ustawy o VAT).",
            kod="sme.limit_roku_poprzedniego",
        )
    netto = podsumuj_pozycje(dane.pozycje, dzien).netto
    wartosc = _eur(conn, numer=numer, dzien=dzien, waluta=dane.waluta, netto=netto)
    przed = _suma(s for s in _rok(conn, dzien.year) if s.dzien <= dzien)
    if przed + wartosc > limit:
        raise FakturyError(
            f"Ta sprzedaż ({formatuj_kwote(wartosc)} euro) przekroczy limit obrotu UE "
            f"{formatuj_kwote(limit)} euro w {dzien.year} r. Od tej sprzedaży zwolnienie SME traci moc "
            "(art. 113a ust. 7 w zw. z art. 113b ust. 1 ustawy o VAT), więc nie wystawi się jako zwolnione.",
            kod="sme.limit_przekroczony",
        )
    return replace(dane, zwolnienie_sme_ex=zw.numer_ex)

