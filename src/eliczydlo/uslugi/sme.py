"""Zwolnienie z VAT w innym państwie UE: procedura SME (art. 113b ustawy o VAT).

Człowiek wpisuje numer EX nadany przez naczelnika urzędu skarbowego (art. 113b ust. 4 pkt 1),
państwa, w których z niego korzysta, i kurs euro EBC roku (art. 113a ust. 8 w zw. z art. 113b
ust. 21). Z tego program liczy:

- roczny obrót na terytorium UE z faktur sprzedaży, raportów kasy (RO) i zestawień IOSS, w euro: sprzedaż,
  której miejscem opodatkowania jest Polska albo państwo UE. Limit 100 000 euro w poprzednim i w
  bieżącym roku (art. 113a ust. 1 pkt 1, na który odsyła art. 113b ust. 1). Państwo opodatkowania
  ustala się z pozycji faktury, a nie z kraju nabywcy (`_panstwo_opodatkowania`). Zwykła zwolniona sprzedaż
  bez P_19C liczy się w Polsce. Zaliczka i rozliczenie biorą kwoty z XML dokumentu, a korekta odejmuje wartość
  sprzed korekty. Storno raportu kasy zdejmuje obrót w dacie raportu, którego dotyczy. Złotówki przelicza
  się kursem euro EBC roku sprzedaży. Inna waluta przelicza się kursem EBC tej waluty z tego samego
  roku (`kurs_ebc_waluty`). Brak takiego kursu to odmowa tylko tej faktury, a obrót roku pokazuje
  brak z powodem,
- odmowę faktury ze zwolnieniem SME, gdy brakuje numeru EX, państwa nie ma na liście, numer
  jeszcze nie obowiązuje albo sprzedaż przekracza limit od dnia tej sprzedaży (art. 113a ust. 7),
- informację kwartalną (art. 113b ust. 14 i 15) i termin jej złożenia. Kwartał przed nadaniem numeru EX, od daty
  uprzedniego powiadomienia, ma informację składaną razem z kwartałem nadania (ust. 16). Przekroczenie limitu liczy się
  od 1 stycznia, więc braki kursu od tego dnia do końca kwartału odmawiają informacji.

Numery EX i okresy państw są historią: dezaktywowany numer zostaje, a nowy go nie kasuje. Dezaktywację postanowieniem
naczelnika z dniem zamyka okresy (ust. 12). Korekta kursu euro EBC roku idzie z powodem do dziennika.

Zwolnienie w innym państwie dotyczy tylko sprzedaży, którą to państwo opodatkowuje. Adnotację
wymaganą przez prawo tego państwa program nie wpisuje.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.model import podsumuj_pozycje
from eliczydlo.oss.model import RODZAJ_POZA_OSS
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.swieta import dzien_roboczy_numer
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.faktury.model import DaneFaktury

__all__ = [
    "BrakKursuEbcWaluty",
    "EU_BEZ_POLSKI",
    "InformacjaKwartalna",
    "PanstwoZwolnienia",
    "Przekroczenie",
    "SprzedazUE",
    "StanRoku",
    "Zwolnienie",
    "dezaktywuj_numer_ex",
    "granice_kwartalu",
    "informacja_kwartalna",
    "informacja_zlozona",
    "korzystano_w_kwartale",
    "kurs_ebc_wpis",
    "kurs_euro",
    "kurs_wpis",
    "kurs_z_tekstu",
    "limit_roku",
    "limit_roku_znany",
    "numery",
    "przekroczenie",
    "rezygnuj_zwolnienie",
    "skutecznosc_rezygnacji",
    "stan_roku",
    "suma_roku",
    "termin_informacji_kwartalnej",
    "termin_przed_nadaniem",
    "termin_przekroczenia",
    "popraw_kurs_ebc",
    "popraw_kurs_euro",
    "ustaw_uprzednie_powiadomienie",
    "zapisz_kurs_ebc",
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

#: Stawki, których miejscem opodatkowania jest Polska: stawki krajowe i 0% (`0`), WDT i eksport (0 WDT, 0 EX).
#: Towar wysłany z Polski jest opodatkowany tu, bo wysyłka zaczyna się w Polsce (art. 22 ust. 1 pkt 1 ustawy o VAT).
_STAWKI_OPODATKOWANE_W_PL: frozenset[str] = frozenset({"23", "8", "5", "0", "0 WDT", "0 EX"})

_NUMER_EX = re.compile(r"PL[A-Z0-9]{1,20}EX")
_WALUTA = re.compile(r"[A-Z]{3}")
_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


class BrakKursuEbcWaluty(NieprawidloweDaneError):
    """Faktura w walucie innej niż PLN i EUR, której roku nie ma kursu EBC tej waluty. Odmowa dotyczy
    tej faktury: reszta obrotu i inne faktury się nie zatrzymują."""


def limit_roku(rok: int) -> Decimal:
    """Limit obrotu UE z rejestru reguł (100 000 euro). Brak wartości to wyjątek, nie domyślna."""
    return rejestr_regul.wartosc(rejestr_regul.SME_LIMIT_OBROTU_UE, date(rok, 1, 1))


def limit_roku_znany(rok: int) -> Decimal | None:
    """Limit obrotu UE roku albo `None`, gdy rejestr reguł nie ma reguły na ten rok (przed 1.01.2025, od kiedy
    obowiązują art. 113a i 113b). Brak reguły to nie zero: nie wolno go porównywać z obrotem."""
    if not rejestr_regul.obowiazuje_klucz(rejestr_regul.SME_LIMIT_OBROTU_UE, date(rok, 1, 1)):
        return None
    return limit_roku(rok)


@dataclass(frozen=True)
class PanstwoZwolnienia:
    """Państwo, w którym podatnik korzysta ze zwolnienia SME: pierwszy dzień (`od`) i ostatni dzień (`do`, włącznie).
    `do` to `None`, gdy zwolnienie w tym państwie trwa bez końca."""

    kod: str
    od: date
    do: date | None


@dataclass(frozen=True)
class Zwolnienie:
    """Numer EX podmiotu: początek (`od`) i koniec (`numer_do`, gdy dezaktywowany), okresy państw, a także dzień
    uprzedniego powiadomienia (art. 113b ust. 16), `None` w starym profilu. `panstwa` to państwa, w których zwolnienie
    trwa bez końca. Okresy są posortowane według państwa i dnia `od`."""

    numer_ex: str
    od: date
    numer_do: date | None
    okresy: tuple[PanstwoZwolnienia, ...]
    uprzednie_powiadomienie: date | None = None

    @property
    def panstwa(self) -> tuple[str, ...]:
        return tuple(p.kod for p in self.okresy if p.do is None)

    def panstwo(self, kod: str) -> PanstwoZwolnienia | None:
        """Okres państwa: czynny, a gdy go nie ma, ostatni z historii. `None`, gdy państwa nie było w numerze."""
        okresy = [p for p in self.okresy if p.kod == kod]
        czynne = [p for p in okresy if p.do is None]
        if czynne:
            return czynne[-1]
        return okresy[-1] if okresy else None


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
    """Sprzedaż pozycji faktury albo raportu kasy wliczona do obrotu UE: wartość netto w euro.
    Wiersz sprzed korekty (`stan_przed`) ma wartość ujemną. `faktura_id` to `None` dla raportu kasy (RO) i zestawienia IOSS."""

    faktura_id: int | None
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
    #: Numery EX, których okresy leżą w kwartale albo których kwartał jest przed nadaniem (art. 113b ust. 16).
    numery_ex: tuple[str, ...]
    obroty: tuple[tuple[str, Decimal], ...]
    okres_od: date
    okres_do: date
    #: `True`, gdy limit przekroczono w tym kwartale: informacja obejmuje okres do dnia przekroczenia
    #: włącznie i ma termin z art. 113b ust. 17, a nie zwykły termin kwartalny.
    po_przekroczeniu: bool
    termin: date
    #: `True`, gdy kwartał leży przed nadaniem numeru EX i nie ma w nim korzystania ze zwolnienia: informacja
    #: składa się razem z informacją za kwartał nadania (art. 113b ust. 16).
    przed_nadaniem: bool = False

    @property
    def razem(self) -> Decimal:
        return sum((eur for _, eur in self.obroty), _ZERO)

    def tekst(self) -> str:
        """Treść wydruku: to, co trafia do e-Urzędu Skarbowego (ust. 18), zapisane dla człowieka."""
        linie = [
            f"Informacja kwartalna SME za {self.kwartal}. kwartał {self.rok} r.",
            f"Numer identyfikacyjny EX: {', '.join(self.numery_ex)}",
        ]
        if self.przed_nadaniem:
            linie.append(
                "Kwartał przed nadaniem numeru EX, od uprzedniego powiadomienia (art. 113b ust. 16 ustawy o VAT): "
                "składa się razem z informacją za kwartał nadania numeru."
            )
        if self.po_przekroczeniu:
            linie.append(
                f"Okres: od {self.okres_od.strftime('%d.%m.%Y')} do {self.okres_do.strftime('%d.%m.%Y')} "
                "(do dnia przekroczenia limitu włącznie, art. 113b ust. 17 ustawy o VAT)"
            )
            linie.append(
                f"Termin złożenia: {self.termin.strftime('%d.%m.%Y')} "
                "(art. 113b ust. 17 ustawy o VAT: 15 dni roboczych od dnia przekroczenia)"
            )
        elif self.przed_nadaniem:
            linie.append(
                f"Termin złożenia: {self.termin.strftime('%d.%m.%Y')} (termin informacji za kwartał nadania numeru, "
                "art. 113b ust. 16 ustawy o VAT)"
            )
        else:
            linie.append(
                f"Termin złożenia: {self.termin.strftime('%d.%m.%Y')} (art. 113b ust. 14 pkt 1 ustawy o VAT)"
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


#: Ostatni dzień miesiąca stycznia, do którego kurs EBC roku może być z dnia publikacji (art. 113a ust. 8 w zw.
#: z art. 113b ust. 21): pierwszy dzień roku albo najbliższy dzień, w którym EBC go opublikował. Po 1 stycznia
#: publikacja przypada zwykle w najbliższy dzień roboczy, więc dzień z dalszego ciągu roku to pomyłka wpisu.
#: Granicę 7 stycznia ustala program; to decyzja właściciela, nie przepis.
_OSTATNI_DZIEN_KURSU_EBC = 7


def _dzien_kursu_ebc_poprawny(dzien: date, rok: int) -> bool:
    return dzien.year == rok and dzien.month == 1 and dzien.day <= _OSTATNI_DZIEN_KURSU_EBC


def numery(conn: sqlite3.Connection) -> tuple[Zwolnienie, ...]:
    """Wszystkie numery EX podmiotu, od najstarszego. Dezaktywowany numer zostaje w historii: nowy numer go nie kasuje."""
    okresy: dict[int, list[PanstwoZwolnienia]] = {}
    for numer_id, kod, od, do in conn.execute(
        "SELECT numer_id, panstwo, od, do FROM zwolnienie_sme_panstwo ORDER BY numer_id, panstwo, od"
    ).fetchall():
        okresy.setdefault(numer_id, []).append(
            PanstwoZwolnienia(kod=kod, od=date.fromisoformat(od), do=None if do is None else date.fromisoformat(do))
        )
    wynik: list[Zwolnienie] = []
    for numer_id, numer_ex, numer_od, numer_do, uprzednie in conn.execute(
        "SELECT id, numer_ex, numer_od, numer_do, uprzednie_powiadomienie FROM zwolnienie_sme ORDER BY id"
    ).fetchall():
        wynik.append(
            Zwolnienie(
                numer_ex=numer_ex,
                od=date.fromisoformat(numer_od),
                numer_do=None if numer_do is None else date.fromisoformat(numer_do),
                okresy=tuple(okresy.get(numer_id, [])),
                uprzednie_powiadomienie=None if uprzednie is None else date.fromisoformat(uprzednie),
            )
        )
    return tuple(wynik)


def zwolnienie(conn: sqlite3.Connection) -> Zwolnienie | None:
    """Bieżący numer EX: czynny, a gdy żadnego czynnego nie ma, ostatni dezaktywowany. `None`, gdy podmiot nie ma
    numeru SME."""
    wszystkie = numery(conn)
    czynne = [z for z in wszystkie if z.numer_do is None]
    if czynne:
        return czynne[-1]
    return wszystkie[-1] if wszystkie else None


def _id_numeru(conn: sqlite3.Connection, numer_ex: str) -> int:
    wiersz = conn.execute("SELECT id FROM zwolnienie_sme WHERE numer_ex = ?", (numer_ex,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Numer EX {numer_ex} nie jest w programie.")
    return int(wiersz[0])


def _dzis() -> date:
    """Dzień, względem którego odmawia się dat z przyszłości. Osobna funkcja, żeby test ustawił dzień bez zmiany zegara."""
    return date.today()


def _sprawdz_uprzednie(data: date, *, nadanie: date) -> None:
    """Uprzednie powiadomienie (art. 113b ust. 2) jest przed nadaniem numeru (ust. 4) i nie z przyszłości."""
    if data > nadanie:
        raise NieprawidloweDaneError(
            f"Uprzednie powiadomienie z {data.strftime('%d.%m.%Y')} jest po dacie numeru EX ({nadanie.strftime('%d.%m.%Y')}). "
            "Powiadomienie składa się przed nadaniem numeru (art. 113b ust. 2 i 4 ustawy o VAT).",
            kod="sme.uprzednie_po_numerze",
        )
    if data > _dzis():
        raise NieprawidloweDaneError(
            f"Nie odnotuje się powiadomienia z przyszłości: {data.strftime('%d.%m.%Y')} jest po dzisiejszym dniu. "
            "Podaj dzień, w którym powiadomienie złożono.",
            kod="sme.uprzednie_przyszlosc",
        )


def zapisz_zwolnienie(
    conn: sqlite3.Connection,
    *,
    numer_ex: str,
    panstwa: Iterable[str],
    od: date,
    kontekst: Kontekst,
    uprzednie_powiadomienie: date | None = None,
) -> Zwolnienie:
    """Zapisuje numer EX i państwa ze zwolnieniem od `od`. Nowy numer dostaje `od` jako początek i dopisuje się
    obok poprzednich: dezaktywowany numer zostaje w historii. Nowe państwo w czynnym numerze dostaje swój okres
    od `od`, a państwo już czynne zostaje z dniem, od którego działa. Numer czynny nie zmienia się przy dopisaniu
    państw (art. 113b ust. 8). Państwa czynnego ta funkcja nie usuwa: na to jest `rezygnuj_zwolnienie`.
    `uprzednie_powiadomienie` podaje się przy nowym numerze (art. 113b ust. 16); w czynnym numerze zmienia się je
    `ustaw_uprzednie_powiadomienie`."""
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
    if uprzednie_powiadomienie is not None:
        _sprawdz_uprzednie(uprzednie_powiadomienie, nadanie=od)
    with operacja(conn, kontekst):
        with transakcja(conn):
            biezacy = zwolnienie(conn)
            if biezacy is not None and biezacy.numer_do is None:
                if numer != biezacy.numer_ex:
                    raise NieprawidloweDaneError(
                        f"Numer EX {biezacy.numer_ex} jest czynny. Zmiana numeru wymaga rezygnacji ze wszystkich "
                        "państw (`sme rezygnacja`), a potem wpisania nowego numeru."
                    )
                if uprzednie_powiadomienie is not None:
                    raise NieprawidloweDaneError(
                        "Numer EX jest czynny, więc data uprzedniego powiadomienia zmienia się poleceniem "
                        "`sme uprzednie`, a nie przy dopisaniu państwa."
                    )
                brakujace = [k for k in biezacy.panstwa if k not in kody]
                if brakujace:
                    raise NieprawidloweDaneError(
                        f"Państwa {', '.join(brakujace)} mają czynne zwolnienie, a nie ma ich na liście. Rezygnację "
                        "wpisuje się poleceniem `sme rezygnacja`, nie przez ponowny zapis listy."
                    )
                nowe = [k for k in kody if k not in biezacy.panstwa]
                if not nowe:
                    raise NieprawidloweDaneError(
                        f"Państwa {', '.join(kody)} już mają czynne zwolnienie. Nie ma nic do dopisania."
                    )
                numer_id = _id_numeru(conn, numer)
            else:
                martwy = next((z for z in numery(conn) if z.numer_ex == numer), None)
                if martwy is not None:
                    raise NieprawidloweDaneError(
                        f"Numer EX {numer} został dezaktywowany, ostatni dzień jego ważności to "
                        f"{martwy.numer_do.strftime('%d.%m.%Y') if martwy.numer_do else '-'}. "
                        "Dezaktywowanego numeru nie wpisuje się ponownie: nowy nadaje naczelnik urzędu skarbowego."
                    )
                kursor = conn.execute(
                    "INSERT INTO zwolnienie_sme (numer_ex, numer_od, numer_do, uprzednie_powiadomienie) "
                    "VALUES (?, ?, NULL, ?)",
                    (
                        numer,
                        od.isoformat(),
                        None if uprzednie_powiadomienie is None else uprzednie_powiadomienie.isoformat(),
                    ),
                )
                numer_id = wymagany_lastrowid(kursor)
                nowe = kody
            for kod in nowe:
                nakladajacy = conn.execute(
                    "SELECT 1 FROM zwolnienie_sme_panstwo WHERE numer_id = ? AND panstwo = ? "
                    "AND (do IS NULL OR do >= ?)",
                    (numer_id, kod, od.isoformat()),
                ).fetchone()
                if nakladajacy is not None:
                    raise NieprawidloweDaneError(
                        f"Państwo {kod} ma już okres zwolnienia, który trwa po {od.strftime('%d.%m.%Y')}. Okresy jednego "
                        "państwa nie mogą się nakładać."
                    )
                conn.execute(
                    "INSERT INTO zwolnienie_sme_panstwo (numer_id, panstwo, od, do) VALUES (?, ?, ?, NULL)",
                    (numer_id, kod, od.isoformat()),
                )
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_zapisane",
                encja="zwolnienie_sme",
                encja_id=numer_id,
                dane_po={
                    "numer_ex": numer,
                    "panstwa": nowe,
                    "od": od.isoformat(),
                    "uprzednie_powiadomienie": None
                    if uprzednie_powiadomienie is None
                    else uprzednie_powiadomienie.isoformat(),
                },
            )
    wynik = zwolnienie(conn)
    if wynik is None:
        raise NieprawidloweDaneError("Zapis numeru EX nie zostawił wiersza zwolnienia.")
    return wynik


def ustaw_uprzednie_powiadomienie(
    conn: sqlite3.Connection, *, data: date, numer_ex: str | None = None, kontekst: Kontekst
) -> Zwolnienie:
    """Zapisuje dzień uprzedniego powiadomienia (art. 113b ust. 16) w numerze `numer_ex`, a bez niego w bieżącym.
    Dezaktywowany numer dostaje datę tą drogą, bo bieżący jest nowszy. Stare profile go nie mają: program go nie
    zgaduje, tylko prosi o datę. Dzień musi być przed nadaniem numeru i nie z przyszłości. Poprzednia data idzie do
    dziennika razem z nową."""
    if numer_ex is None:
        zw = zwolnienie(conn)
        if zw is None:
            raise NieprawidloweDaneError(
                "Brak numeru EX, więc nie ma do czego przypisać daty uprzedniego powiadomienia. CO ZROBIĆ: wpisz numer EX "
                "poleceniem `sme ustaw`."
            )
    else:
        zw = next((z for z in numery(conn) if z.numer_ex == numer_ex.strip().upper()), None)
        if zw is None:
            raise NieprawidloweDaneError(f"Numer EX {numer_ex} nie jest w programie.")
    _sprawdz_uprzednie(data, nadanie=zw.od)
    numer_id = _id_numeru(conn, zw.numer_ex)
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE zwolnienie_sme SET uprzednie_powiadomienie = ? WHERE id = ?", (data.isoformat(), numer_id)
            )
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_uprzednie_powiadomienie",
                encja="zwolnienie_sme",
                encja_id=numer_id,
                dane_przed={
                    "uprzednie_powiadomienie": None
                    if zw.uprzednie_powiadomienie is None
                    else zw.uprzednie_powiadomienie.isoformat()
                },
                dane_po={"uprzednie_powiadomienie": data.isoformat(), "numer_ex": zw.numer_ex},
            )
    wynik = next((z for z in numery(conn) if z.numer_ex == zw.numer_ex), None)
    if wynik is None:
        raise NieprawidloweDaneError("Zapis daty uprzedniego powiadomienia nie zostawił wiersza zwolnienia.")
    return wynik


def skutecznosc_rezygnacji(zlozono: date) -> date:
    """Pierwszy dzień, od którego rezygnacja ze zwolnienia jest skuteczna (art. 113b ust. 10 ustawy o VAT): pierwszy
    miesiąc kwartału następującego po kwartale zgłoszenia, gdy zgłoszono w pierwszym albo drugim miesiącu kwartału,
    a drugi miesiąc, gdy zgłoszono w ostatnim. Program liczy to z daty zgłoszenia, bez zgadywania."""
    indeks = zlozono.year * 12 + (zlozono.month - 1)
    poczatek_nastepnego = (indeks // 3 + 1) * 3
    skuteczny = poczatek_nastepnego + (1 if indeks % 3 == 2 else 0)
    return date(skuteczny // 12, skuteczny % 12 + 1, 1)


def rezygnuj_zwolnienie(
    conn: sqlite3.Connection,
    *,
    panstwa: Iterable[str],
    zlozono: date,
    kontekst: Kontekst,
) -> Zwolnienie:
    """Rezygnacja ze zwolnienia w wybranych państwach (art. 113b ust. 7 pkt 2 i ust. 10). Ostatni dzień zwolnienia to
    dzień przed `skutecznosc_rezygnacji(zlozono)`. Gdy rezygnacja obejmuje wszystkie czynne państwa, numer EX jest
    dezaktywowany tym samym dniem (ust. 11). Program nie zgaduje: państwo bez czynnego zwolnienia to odmowa."""
    zw = zwolnienie(conn)
    if zw is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX, więc nie ma z czego rezygnować. CO ZROBIĆ: wpisz numer EX poleceniem `sme ustaw`."
        )
    kody = sorted({k.strip().upper() for k in panstwa if k.strip()})
    if not kody:
        raise NieprawidloweDaneError("Podaj co najmniej jedno państwo, z którego rezygnujesz.")
    if zlozono > _dzis():
        raise NieprawidloweDaneError(
            f"Nie odnotuje się rezygnacji z przyszłości: {zlozono.strftime('%d.%m.%Y')} jest po dzisiejszym dniu. "
            "Podaj dzień, w którym rezygnacja została zgłoszona."
        )
    nieczynne = [k for k in kody if k not in zw.panstwa]
    if nieczynne:
        raise NieprawidloweDaneError(
            f"Państwa {', '.join(nieczynne)} nie mają czynnego zwolnienia SME, więc nie ma z czego rezygnować. "
            "Stan widać poleceniem `sme pokaz`."
        )
    skuteczna = skutecznosc_rezygnacji(zlozono)
    ostatni_dzien = skuteczna - timedelta(days=1)
    for kod in kody:
        okres = zw.panstwo(kod)
        if okres is not None and ostatni_dzien < okres.od:
            raise NieprawidloweDaneError(
                f"Rezygnacja z {kod} byłaby skuteczna od {skuteczna.strftime('%d.%m.%Y')}, czyli przed dniem, od którego "
                f"zwolnienie w {kod} obowiązuje ({okres.od.strftime('%d.%m.%Y')}). Zgłoszenie musi być późniejsze."
            )
    numer_id = _id_numeru(conn, zw.numer_ex)
    with operacja(conn, kontekst):
        with transakcja(conn):
            for kod in kody:
                conn.execute(
                    "UPDATE zwolnienie_sme_panstwo SET do = ? WHERE numer_id = ? AND panstwo = ? AND do IS NULL",
                    (ostatni_dzien.isoformat(), numer_id, kod),
                )
            po = zwolnienie(conn)
            if po is None:
                raise NieprawidloweDaneError("Rezygnacja nie zostawiła wiersza zwolnienia.")
            numer_do = None
            if not po.panstwa:
                numer_do = max(p.do for p in po.okresy if p.do is not None)
                conn.execute(
                    "UPDATE zwolnienie_sme SET numer_do = ? WHERE id = ?", (numer_do.isoformat(), numer_id)
                )
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_rezygnacja",
                encja="zwolnienie_sme",
                encja_id=1,
                dane_po={
                    "panstwa": kody,
                    "zlozono": zlozono.isoformat(),
                    "skuteczna_od": skuteczna.isoformat(),
                    "numer_do": None if numer_do is None else numer_do.isoformat(),
                },
            )
    wynik = zwolnienie(conn)
    if wynik is None:
        raise NieprawidloweDaneError("Rezygnacja nie zostawiła wiersza zwolnienia.")
    return wynik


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
    if not _dzien_kursu_ebc_poprawny(dzien_kursu, rok):
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem z początku roku {rok}. Podaj dzień od 1 do "
            f"{_OSTATNI_DZIEN_KURSU_EBC} stycznia {rok}: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował."
        )
    if not zrodlo.strip():
        raise NieprawidloweDaneError("Podaj źródło kursu, np. „kurs EBC EUR/PLN z 4.01.2027”.")
    if kurs_euro(conn, rok) is not None:
        raise NieprawidloweDaneError(
            f"Kurs euro EBC na rok {rok} już jest. Kursu roku nie zmienia się zapisem, bo wpływa na przeliczone "
            "faktury. Błąd wpisu poprawia się poleceniem `sme kurs-popraw` z powodem.",
            kod="sme.kurs_istnieje",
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

def kurs_ebc_wpis(conn: sqlite3.Connection, rok: int, waluta: str) -> tuple[Decimal, date, str] | None:
    """Kurs EBC waluty `waluta` (jednostek za 1 euro) roku `rok` z dniem ogłoszenia i źródłem, albo `None`."""
    wiersz = conn.execute(
        "SELECT kurs, dzien_kursu, zrodlo FROM kurs_ebc_waluty WHERE rok = ? AND waluta = ?", (rok, waluta)
    ).fetchone()
    if wiersz is None:
        return None
    return Decimal(wiersz[0]), date.fromisoformat(wiersz[1]), wiersz[2]


def zapisz_kurs_ebc(
    conn: sqlite3.Connection,
    *,
    rok: int,
    waluta: str,
    dzien_kursu: date,
    kurs: Decimal,
    zrodlo: str,
    kontekst: Kontekst,
) -> None:
    """Zapisuje kurs EBC waluty `waluta` (inna niż PLN i EUR) roku `rok`, ogłoszony `dzien_kursu`:
    pierwszy dzień roku albo najbliższy, w którym EBC go opublikował (art. 113a ust. 8 w zw. z art. 113b
    ust. 21 ustawy o VAT). Kurs roku jest niezmienny, bo wpływa na przeliczone faktury."""
    waluta = waluta.strip().upper()
    if not _WALUTA.fullmatch(waluta):
        raise NieprawidloweDaneError(f"Waluta {waluta!r} nie jest trzyliterowym kodem ISO, np. SEK.", kod="sme.waluta")
    if waluta in ("PLN", "EUR"):
        raise NieprawidloweDaneError(
            "PLN i EUR mają swój kurs (`sme kurs`), a ten zapis jest dla walut obcych, np. SEK.", kod="sme.waluta"
        )
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs musi być dodatni.", kod="sme.kurs")
    if dzien_kursu.year != rok:
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem roku {rok}. Podaj dzień z roku {rok}: "
            "pierwszy dzień roku albo najbliższy, w którym EBC go opublikował.",
            kod="sme.kurs_dzien",
        )
    if not _dzien_kursu_ebc_poprawny(dzien_kursu, rok):
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem z początku roku {rok}. Podaj dzień od 1 do "
            f"{_OSTATNI_DZIEN_KURSU_EBC} stycznia {rok}: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował.",
            kod="sme.kurs_dzien",
        )
    if not zrodlo.strip():
        raise NieprawidloweDaneError("Podaj źródło kursu, np. „kurs EBC SEK z 2.01.2027”.", kod="sme.zrodlo")
    if kurs_ebc_wpis(conn, rok, waluta) is not None:
        raise NieprawidloweDaneError(
            f"Kurs EBC {waluta} na rok {rok} już jest. Kursu roku nie zmienia się, bo wpływa na przeliczone faktury.",
            kod="sme.kurs_istnieje",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu, zrodlo) VALUES (?, ?, ?, ?, ?)",
                (rok, waluta, format(kurs, "f"), dzien_kursu.isoformat(), zrodlo.strip()),
            )
            dziennik.zapisz(
                conn,
                operacja="kurs_ebc_waluty_zapisany",
                encja="kurs_ebc_waluty",
                encja_id=rok,
                dane_po={
                    "rok": rok,
                    "waluta": waluta,
                    "kurs": format(kurs, "f"),
                    "dzien_kursu": dzien_kursu.isoformat(),
                    "zrodlo": zrodlo.strip(),
                },
            )


def popraw_kurs_ebc(
    conn: sqlite3.Connection,
    *,
    rok: int,
    waluta: str,
    dzien_kursu: date,
    kurs: Decimal,
    zrodlo: str,
    powod: str,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """Korekta błędnie wpisanego kursu EBC waluty roku `rok` (np. 112,345 zamiast 11,2345). Program nie zgaduje:
    korekta wymaga powodu, a stary i nowy kurs idą do dziennika. Obrót liczy się od razu nowym kursem (`_eur`),
    więc zwraca numery faktur tej waluty z roku: mogły dostać numer ze zwolnieniem przy starym kursie. Program ich
    nie zmienia, tylko ostrzega."""
    waluta = waluta.strip().upper()
    if not _WALUTA.fullmatch(waluta):
        raise NieprawidloweDaneError(f"Waluta {waluta!r} nie jest trzyliterowym kodem ISO, np. SEK.", kod="sme.waluta")
    if waluta in ("PLN", "EUR"):
        raise NieprawidloweDaneError(
            "PLN i EUR mają swój kurs (`sme kurs`), a ta korekta jest dla walut obcych.", kod="sme.waluta"
        )
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs musi być dodatni.", kod="sme.kurs")
    if dzien_kursu.year != rok or not _dzien_kursu_ebc_poprawny(dzien_kursu, rok):
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem z początku roku {rok}. Podaj dzień od 1 do "
            f"{_OSTATNI_DZIEN_KURSU_EBC} stycznia {rok}: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował.",
            kod="sme.kurs_dzien",
        )
    if not zrodlo.strip():
        raise NieprawidloweDaneError("Podaj źródło kursu, np. „kurs EBC SEK z 2.01.2027”.", kod="sme.zrodlo")
    if not powod.strip():
        raise NieprawidloweDaneError(
            "Podaj powód korekty, np. „literówka w kursie”: trafi do dziennika.", kod="sme.powod"
        )
    wpis = kurs_ebc_wpis(conn, rok, waluta)
    if wpis is None:
        raise NieprawidloweDaneError(
            f"Kursu EBC {waluta} na rok {rok} nie ma, więc nie ma czego korygować. Wpisz go poleceniem `sme kurs-waluty`.",
            kod="sme.brak_kursu_ebc_waluty",
        )
    stary = {"kurs": format(wpis[0], "f"), "dzien_kursu": wpis[1].isoformat(), "zrodlo": wpis[2]}
    nowy = {"kurs": format(kurs, "f"), "dzien_kursu": dzien_kursu.isoformat(), "zrodlo": zrodlo.strip()}
    if stary == nowy:
        raise NieprawidloweDaneError("Kurs jest już taki, więc korekta nic nie zmienia.", kod="sme.korekta_bez_zmian")
    faktury = tuple(
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT numer FROM faktura_sprzedazy "
            "WHERE waluta = ? AND status NOT IN ('robocza', 'odrzucona') "
            "AND COALESCE(data_sprzedazy, data_wystawienia) BETWEEN ? AND ? "
            "ORDER BY COALESCE(data_sprzedazy, data_wystawienia), id",
            (waluta, date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
        ).fetchall()
    )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE kurs_ebc_waluty SET kurs = ?, dzien_kursu = ?, zrodlo = ? WHERE rok = ? AND waluta = ?",
                (nowy["kurs"], nowy["dzien_kursu"], nowy["zrodlo"], rok, waluta),
            )
            dziennik.zapisz(
                conn,
                operacja="kurs_ebc_waluty_skorygowany",
                encja="kurs_ebc_waluty",
                encja_id=rok,
                dane_przed=stary,
                dane_po={**nowy, "rok": rok, "waluta": waluta, "powod": powod.strip()},
            )
    return faktury


def _sprzedaze_w_zlotych_roku(conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Numery sprzedaży roku w złotych, które przelicza się kursem euro roku: faktury w PLN, raporty kasy (RO) i
    zestawienia IOSS w PLN. Przy korekcie kursu obrot liczy się nowym kursem, więc te numery trafiają do ostrzeżenia."""
    faktury = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT numer FROM faktura_sprzedazy "
            "WHERE waluta = 'PLN' AND status NOT IN ('robocza', 'odrzucona') "
            "AND COALESCE(data_sprzedazy, data_wystawienia) BETWEEN ? AND ? "
            "ORDER BY COALESCE(data_sprzedazy, data_wystawienia), id",
            (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
        ).fetchall()
    ]
    raporty = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy "
            "WHERE koryguje_dowod IS NULL AND data_raportu BETWEEN ? AND ? ORDER BY data_raportu, id",
            (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
        ).fetchall()
    ]
    ioss = [
        f"IOSS {wiersz[0]}-{wiersz[1]:02d} {wiersz[2]}"
        for wiersz in conn.execute(
            "SELECT rok, miesiac, kraj FROM ioss_zestawienie WHERE rok = ? AND waluta = 'PLN' ORDER BY rok, miesiac, id",
            (rok,),
        ).fetchall()
    ]
    return tuple(faktury + raporty + ioss)


def popraw_kurs_euro(
    conn: sqlite3.Connection,
    *,
    rok: int,
    dzien_kursu: date,
    kurs: Decimal,
    zrodlo: str,
    powod: str,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """Korekta błędnie wpisanego kursu euro EBC roku `rok` (np. 42,5000 zamiast 4,2500). Jak `popraw_kurs_ebc`:
    korekta wymaga powodu, a stary i nowy kurs idą do dziennika. Obrót liczy się od razu nowym kursem, więc zwraca
    numery sprzedaży w złotych tego roku, które mogły dostać numer ze zwolnieniem przy starym kursie. Program ich nie
    zmienia, tylko ostrzega."""
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs euro musi być dodatni.", kod="sme.kurs")
    if dzien_kursu.year != rok or not _dzien_kursu_ebc_poprawny(dzien_kursu, rok):
        raise NieprawidloweDaneError(
            f"Kurs EBC z {dzien_kursu.strftime('%d.%m.%Y')} nie jest kursem z początku roku {rok}. Podaj dzień od 1 do "
            f"{_OSTATNI_DZIEN_KURSU_EBC} stycznia {rok}: pierwszy dzień roku albo najbliższy, w którym EBC go opublikował.",
            kod="sme.kurs_dzien",
        )
    if not zrodlo.strip():
        raise NieprawidloweDaneError("Podaj źródło kursu, np. „kurs EBC EUR/PLN z 4.01.2027”.", kod="sme.zrodlo")
    if not powod.strip():
        raise NieprawidloweDaneError(
            "Podaj powód korekty, np. „literówka w kursie”: trafi do dziennika.", kod="sme.powod"
        )
    wpis = kurs_wpis(conn, rok)
    if wpis is None:
        raise NieprawidloweDaneError(
            f"Kursu euro EBC na rok {rok} nie ma, więc nie ma czego korygować. Wpisz go poleceniem `sme kurs`.",
            kod="sme.brak_kursu_euro",
        )
    stary = {"kurs": format(wpis[0], "f"), "dzien_kursu": wpis[1].isoformat(), "zrodlo": wpis[2]}
    nowy = {"kurs": format(kurs, "f"), "dzien_kursu": dzien_kursu.isoformat(), "zrodlo": zrodlo.strip()}
    if stary == nowy:
        raise NieprawidloweDaneError("Kurs jest już taki, więc korekta nic nie zmienia.", kod="sme.korekta_bez_zmian")
    sprzedaze = _sprzedaze_w_zlotych_roku(conn, rok)
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE kurs_euro_sme SET kurs = ?, dzien_kursu = ?, zrodlo = ? WHERE rok = ?",
                (nowy["kurs"], nowy["dzien_kursu"], nowy["zrodlo"], rok),
            )
            dziennik.zapisz(
                conn,
                operacja="kurs_euro_sme_skorygowany",
                encja="kurs_euro_sme",
                encja_id=rok,
                dane_przed=stary,
                dane_po={**nowy, "rok": rok, "powod": powod.strip()},
            )
    return sprzedaze


def dezaktywuj_numer_ex(conn: sqlite3.Connection, *, dzien: date, podstawa: str, kontekst: Kontekst) -> Zwolnienie:
    """Dezaktywacja numeru EX z dniem postanowienia naczelnika (art. 113b ust. 11 i 12 ustawy o VAT). Postanowienie
    podlega natychmiastowemu wykonaniu, więc `dzien` jest pierwszym dniem bez zwolnienia: numer i wszystkie okresy
    państw kończą się dzień wcześniej (ostatni dzień ważności, włącznie). Po dezaktywacji można wpisać nowy numer.
    `podstawa` to powód z postanowienia (np. „art. 113b ust. 12 pkt 1”) i idzie do dziennika: program go nie zgaduje."""
    zw = zwolnienie(conn)
    if zw is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX, więc nie ma czego dezaktywować. CO ZROBIĆ: wpisz numer EX poleceniem `sme ustaw`."
        )
    if zw.numer_do is not None:
        raise NieprawidloweDaneError(
            f"Numer EX {zw.numer_ex} jest już dezaktywowany, ostatni dzień jego ważności to "
            f"{zw.numer_do.strftime('%d.%m.%Y')}."
        )
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę dezaktywacji, np. „art. 113b ust. 12 pkt 1”: trafi do dziennika.", kod="sme.podstawa"
        )
    if dzien > _dzis():
        raise NieprawidloweDaneError(
            f"Nie odnotuje się dezaktywacji z przyszłości: {dzien.strftime('%d.%m.%Y')} jest po dzisiejszym dniu. "
            "Podaj dzień postanowienia."
        )
    if dzien <= zw.od:
        raise NieprawidloweDaneError(
            f"Dezaktywacja z {dzien.strftime('%d.%m.%Y')} przypada nie po nadaniu numeru ({zw.od.strftime('%d.%m.%Y')}). "
            "Podaj dzień postanowienia późniejszy niż dzień, od którego numer obowiązuje."
        )
    ostatni = dzien - timedelta(days=1)
    for okres in zw.okresy:
        if okres.od > ostatni:
            raise NieprawidloweDaneError(
                f"Zwolnienie w {okres.kod} zaczyna się {okres.od.strftime('%d.%m.%Y')}, czyli po dezaktywacji "
                f"{dzien.strftime('%d.%m.%Y')}. Nie ma czego zamknąć w tym państwie.",
                kod="sme.okres_po_dezaktywacji",
            )
    numer_id = _id_numeru(conn, zw.numer_ex)
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE zwolnienie_sme_panstwo SET do = CASE WHEN do IS NULL OR do > ? THEN ? ELSE do END "
                "WHERE numer_id = ?",
                (ostatni.isoformat(), ostatni.isoformat(), numer_id),
            )
            conn.execute("UPDATE zwolnienie_sme SET numer_do = ? WHERE id = ?", (ostatni.isoformat(), numer_id))
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_dezaktywacja",
                encja="zwolnienie_sme",
                encja_id=numer_id,
                dane_po={
                    "numer_ex": zw.numer_ex,
                    "dzien": dzien.isoformat(),
                    "numer_do": ostatni.isoformat(),
                    "podstawa": podstawa.strip(),
                },
            )
    wynik = zwolnienie(conn)
    if wynik is None:
        raise NieprawidloweDaneError("Dezaktywacja nie zostawiła wiersza zwolnienia.")
    return wynik


def _korzystano(numer: Zwolnienie, od: date, koniec: date) -> bool:
    """Czy numer ma okres któregoś państwa nakładający się na przedział dat (art. 113b ust. 14)."""
    return any(p.od <= koniec and (p.do is None or p.do >= od) for p in numer.okresy)


def korzystano_w_kwartale(conn: sqlite3.Connection, *, rok: int, kwartal: int) -> bool:
    """Czy w kwartale korzystano ze zwolnienia SME w jakimkolwiek państwie, w jakimkolwiek numerze EX."""
    od, koniec = granice_kwartalu(rok, kwartal)
    return any(_korzystano(numer, od, koniec) for numer in numery(conn))


def _okno_przed_nadaniem(numer: Zwolnienie) -> tuple[date, date] | None:
    """Kwartały od uprzedniego powiadomienia do kwartału przed nadaniem numeru (art. 113b ust. 16): pierwszy dzień
    kwartału powiadomienia i ostatni dzień kwartału przed kwartałem nadania. `None` bez daty (program jej nie zgaduje)
    albo gdy nie ma kwartału przed nadaniem."""
    if numer.uprzednie_powiadomienie is None:
        return None
    poczatek = granice_kwartalu(numer.uprzednie_powiadomienie.year, _kwartal_daty(numer.uprzednie_powiadomienie))[0]
    koniec = granice_kwartalu(numer.od.year, _kwartal_daty(numer.od))[0] - timedelta(days=1)
    if koniec < poczatek:
        return None
    return poczatek, koniec


def _kwartal_daty(dzien: date) -> int:
    return (dzien.month - 1) // 3 + 1


def _numer_przed_nadaniem(numery_podmiotu: Sequence[Zwolnienie], od: date, koniec: date) -> Zwolnienie | None:
    """Numer, którego kwartał (od..koniec) leży przed nadaniem, po uprzednim powiadomieniu (art. 113b ust. 16)."""
    for numer in numery_podmiotu:
        okno = _okno_przed_nadaniem(numer)
        if okno is not None and okno[0] <= od and koniec <= okno[1]:
            return numer
    return None


def termin_przed_nadaniem(conn: sqlite3.Connection, *, rok: int, kwartal: int) -> date | None:
    """Termin informacji za kwartał przed nadaniem numeru (art. 113b ust. 16): informacje za te kwartały składa się
    razem z informacją za kwartał nadania numeru, więc termin to termin kwartału nadania. `None`, gdy kwartał nie
    leży przed nadaniem."""
    od, koniec = granice_kwartalu(rok, kwartal)
    numer = _numer_przed_nadaniem(numery(conn), od, koniec)
    if numer is None:
        return None
    return termin_informacji_kwartalnej(numer.od.year, _kwartal_daty(numer.od))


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
    ze Skrzynki. Informacja składa się po końcu kwartału, a w kwartale przekroczenia limitu od dnia przekroczenia
    (art. 113b ust. 17). Wpisu jednego kwartału nie zmienia się."""
    if kwartal not in (1, 2, 3, 4):
        raise NieprawidloweDaneError(f"Kwartał {kwartal} nie istnieje: podaj 1, 2, 3 albo 4.")
    if zwolnienie(conn) is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX: informacja kwartalna dotyczy podatnika z numerem SME. CO ZROBIĆ: "
            "wpisz numer EX poleceniem `sme ustaw --ex PLxxxxEX --panstwa DE --od RRRR-MM-DD`."
        )
    poczatek, koniec = granice_kwartalu(rok, kwartal)
    przekroczenie_roku = przekroczenie(conn, rok)
    w_kwartale = przekroczenie_roku is not None and poczatek <= przekroczenie_roku.sprzedaz.dzien <= koniec
    if w_kwartale and przekroczenie_roku is not None and data_zlozenia < przekroczenie_roku.sprzedaz.dzien:
        dzien = przekroczenie_roku.sprzedaz.dzien.strftime("%d.%m.%Y")
        raise NieprawidloweDaneError(
            f"Informację za {kwartal}. kwartał {rok} r. składa się od dnia przekroczenia limitu ({dzien}), "
            f"a podano {data_zlozenia.strftime('%d.%m.%Y')}."
        )
    if not w_kwartale and data_zlozenia < koniec:
        raise NieprawidloweDaneError(
            f"Informację za {kwartal}. kwartał {rok} r. składa się po jego końcu ({koniec.strftime('%d.%m.%Y')}), "
            f"a podano {data_zlozenia.strftime('%d.%m.%Y')}."
        )
    if data_zlozenia > _dzis():
        raise NieprawidloweDaneError(
            f"Nie odnotuje się złożenia z przyszłości: {data_zlozenia.strftime('%d.%m.%Y')} jest po dzisiejszym dniu. "
            "Podaj dzień, w którym informacja została złożona."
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


def _panstwo_opodatkowania(stawka: str, oss_rodzaj: str | None, kraj_nabywcy: str, zwolnienie_sme: bool) -> str:
    """Państwo, które opodatkowuje pozycję faktury (art. 113a ust. 1 pkt 1 ustawy o VAT). Z pozycji, nie z kraju
    nabywcy: towar wysłany z Polski (0 WDT, 0 EX) i stawki krajowe są w PL, `poza_oss` rozlicza się w Polsce,
    a WSTO, TBE i IOSS w kraju konsumenta, czyli kraju nabywcy. Usługi (np I, np II) i zwolnienie SME (P_19C) są w
    kraju nabywcy, bo to tam jest miejsce świadczenia. Zwykłe zwolnienie krajowe (`zw` bez P_19C) zostaje w Polsce,
    tak jak w rejestrze VAT (K_10)."""
    if oss_rodzaj == RODZAJ_POZA_OSS or stawka in _STAWKI_OPODATKOWANE_W_PL:
        return "PL"
    if stawka == "zw" and not zwolnienie_sme:
        return "PL"
    return kraj_nabywcy


def _zwolnienie_sme_faktury(conn: sqlite3.Connection, faktura_id: int, numer: str, kraj_nabywcy: str) -> bool:
    """Czy zwolniona sprzedaż faktury jest zwolnieniem SME: P_19C w XML (`faktury.odtworz`), a nie sam kod `zw`.
    Nabywca z Polski to sprzedaż krajowa. Spoza Polski bez XML nie wiadomo, czy to SME, więc odmowa, jak w rejestrze VAT."""
    if kraj_nabywcy == "PL":
        return False
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or wiersz[0] is None or not Path(wiersz[0]).is_file():
        raise NieprawidloweDaneError(
            f"Faktura {numer} ma zwolnienie od VAT, nabywca jest spoza Polski, a jej XML nie jest zapisany. Bez XML nie "
            "wiadomo, czy to zwolnienie SME, więc sprzedaży nie da się przypisać do państwa. CO ZROBIĆ: odtwórz albo "
            "zapisz XML faktury.",
            kod="sme.zw_bez_xml",
        )
    return faktury_odtworz.zwolnienie_sme_z_bazy(conn, faktura_id) is not None


def _eur(conn: sqlite3.Connection, *, numer: str, dzien: date, waluta: str, netto: Decimal) -> Decimal:
    """Wartość netto faktury w euro. Waluta euro idzie wprost, złotówki przez kurs euro EBC roku
    sprzedaży (`kurs_euro_sme`, art. 113a ust. 8 w zw. z art. 113b ust. 21 ustawy o VAT). Inna waluta
    przelicza się kursem EBC tej waluty z tego samego roku (`kurs_ebc_waluty`): euro = netto / kurs,
    bo EBC podaje jednostki waluty za 1 euro. Brak takiego kursu to `BrakKursuEbcWaluty` dla tej faktury.
    Nie przelicza się kursem NBP z faktury: ustawa wskazuje kurs EBC, a NBP byłby przybliżeniem."""
    if waluta == "EUR":
        return netto.quantize(_GROSZ, ROUND_HALF_UP)
    if waluta == "PLN":
        kurs_roku = kurs_euro(conn, dzien.year)
        if kurs_roku is None:
            raise NieprawidloweDaneError(
                f"Brak kursu euro EBC na rok {dzien.year}, potrzebnego do przeliczenia faktury {numer} na euro "
                f"(limit SME). CO ZROBIĆ: wpisz kurs EBC z pierwszego dnia roku {dzien.year} (albo najbliższego, "
                f"w którym EBC go opublikował): sme kurs --rok {dzien.year} --kurs KURS --dzien RRRR-MM-DD "
                "--zrodlo OPIS_ZRODLA."
            )
        return (netto / kurs_roku).quantize(_GROSZ, ROUND_HALF_UP)
    wpis = kurs_ebc_wpis(conn, dzien.year, waluta)
    if wpis is None:
        raise BrakKursuEbcWaluty(
            f"Faktura {numer} w walucie {waluta} nie ma kursu EBC {waluta} na rok {dzien.year}, więc nie wchodzi "
            "do obrotu SME: limit liczy się w euro kursem EBC z pierwszego dnia roku (art. 113a ust. 8 w zw. z "
            f"art. 113b ust. 21 ustawy o VAT). CO ZROBIĆ: wpisz kurs EBC {waluta} poleceniem `sme kurs-waluty "
            f"--rok {dzien.year} --waluta {waluta} --kurs KURS --dzien RRRR-MM-DD --zrodlo OPIS_ZRODLA`.",
            kod="sme.brak_kursu_ebc_waluty",
        )
    return (netto / wpis[0]).quantize(_GROSZ, ROUND_HALF_UP)


def _sprzedaz_w_przedziale(
    conn: sqlite3.Connection, od: date, do: date
) -> tuple[tuple[SprzedazUE, ...], tuple[str, ...]]:
    """Sprzedaż UE w przedziale dat, w kolejności dnia i numeru, w euro. Wchodzą pozycje faktur sprzedaży
    (nie robocze, nie odrzucone, nie faktury do paragonu), netto raportów kasy (RO) i zestawienia IOSS. Każda pozycja
    liczy się do państwa, które ją opodatkowuje (`_panstwo_opodatkowania`); pozycje poza UE nie wchodzą do wyniku.

    Raport kasy to sprzedaż w Polsce. Faktura do paragonu jest już w tym raporcie, więc się jej nie liczy.

    Zwraca (policzone, braki). Faktura w walucie bez kursu EBC nie przerywa reszty: trafia do `braki`
    jako napis z numerem i walutą, a wołający decyduje, czy brak go zatrzymuje (informacja kwartalna)
    czy tylko zaznacza obrót (stan roku)."""
    wiersze = conn.execute(
        "SELECT f.id, f.numer, COALESCE(f.data_sprzedazy, f.data_wystawienia), f.nabywca_kod_kraju, f.waluta, "
        "f.seria, k.seria FROM faktura_sprzedazy AS f "
        "LEFT JOIN faktura_sprzedazy AS k ON k.id = f.koryguje_fakture_id "
        "WHERE f.status NOT IN ('robocza', 'odrzucona') AND f.faktura_do_paragonu = 0 "
        "AND COALESCE(f.data_sprzedazy, f.data_wystawienia) BETWEEN ? AND ? "
        "ORDER BY COALESCE(f.data_sprzedazy, f.data_wystawienia), f.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    wynik: list[SprzedazUE] = []
    braki: list[str] = []
    for faktura_id, numer, dzien_tekst, kraj_nabywcy, waluta, seria, seria_korygowanej in wiersze:
        dzien = date.fromisoformat(dzien_tekst)
        pozycje = conn.execute(
            "SELECT stawka_vat, oss_rodzaj, wartosc_netto, stan_przed FROM pozycja_faktury_sprzedazy "
            "WHERE faktura_id = ? ORDER BY lp",
            (faktura_id,),
        ).fetchall()
        # Kwoty niesie dokument, tak jak w rejestrze VAT. Zaliczka i rozliczenie (także ich korekty, po rodzaju
        # korygowanej) mają w pozycjach całe zamówienie, więc ich netto bierze się z XML. Reszta idzie z pozycji,
        # a wiersz `stan_przed` korekty niesie wartość sprzed korekty i odejmuje się od obrotu.
        rodzaj = seria_korygowanej if seria == "FK" else seria
        if rodzaj in ("ZAL", "ROZ"):
            obroty = [
                (stawka, _oss_stawki(pozycje, stawka), netto)
                for stawka, netto in _netto_zal_roz(conn, faktura_id, numer).items()
            ]
        else:
            obroty = [
                (stawka, oss_rodzaj, -Decimal(netto) if stan_przed else Decimal(netto))
                for stawka, oss_rodzaj, netto, stan_przed in pozycje
            ]
        zw_sme = any(stawka == "zw" for stawka, _oss, _netto in obroty) and _zwolnienie_sme_faktury(
            conn, faktura_id, numer, kraj_nabywcy
        )
        for stawka, oss_rodzaj, netto in obroty:
            panstwo = _panstwo_opodatkowania(stawka, oss_rodzaj, kraj_nabywcy, zw_sme)
            if panstwo not in _KRAJE_OBROTU_UE:
                continue
            try:
                eur = _eur(conn, numer=numer, dzien=dzien, waluta=waluta, netto=netto)
            except BrakKursuEbcWaluty:
                opis = f"{numer} z {dzien.strftime('%d.%m.%Y')} w {waluta}"
                if opis not in braki:
                    braki.append(opis)
                continue
            wynik.append(SprzedazUE(faktura_id=faktura_id, numer=numer, dzien=dzien, kraj=panstwo, eur=eur))
    osierocone = conn.execute(
        "SELECT s.dowod_sprzedazy FROM rejestr_vat_raport_kasy AS s WHERE s.koryguje_dowod IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM rejestr_vat_raport_kasy AS r WHERE r.dowod_sprzedazy = s.koryguje_dowod)",
    ).fetchall()
    if osierocone:
        raise NieprawidloweDaneError(
            f"Storno {', '.join(numer for (numer,) in osierocone)} wskazuje raport kasy, którego nie ma w rejestrze. "
            "CO ZROBIĆ: sprawdź rejestr VAT raportów kasy: bez raportu nie wiadomo, którego dnia obrót zdjąć.",
            kod="sme.storno_bez_raportu",
        )
    # Storno (`koryguje_dowod`) liczy się w dacie raportu, który równoważy, i zdejmuje jego kwotę od razu. Gdyby
    # storno stało w dacie własnej, przekroczenie zostałoby po stornie: oryginał (500 000 zł) przekracza limit przed
    # zdjęciem. Kwoty sumuje się w Pythonie, bo w SQLite dałyby float.
    for numer_raportu, dzien_tekst, netto, netto_storna in conn.execute(
        "SELECT r.dowod_sprzedazy, r.data_raportu, r.netto, s.netto FROM rejestr_vat_raport_kasy AS r "
        "LEFT JOIN rejestr_vat_raport_kasy AS s ON s.koryguje_dowod = r.dowod_sprzedazy "
        "WHERE r.koryguje_dowod IS NULL AND r.data_raportu BETWEEN ? AND ? ORDER BY r.data_raportu, r.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall():
        dzien = date.fromisoformat(dzien_tekst)
        kwota = Decimal(netto) if netto_storna is None else Decimal(netto) + Decimal(netto_storna)
        eur = _eur(conn, numer=numer_raportu, dzien=dzien, waluta="PLN", netto=kwota)
        wynik.append(SprzedazUE(faktura_id=None, numer=numer_raportu, dzien=dzien, kraj="PL", eur=eur))
    # Sprzedaż IOSS wpisana jako zestawienie miesięczne nie ma faktury ani dnia sprzedaży. Jest opodatkowana w
    # państwie konsumenta w UE, więc wchodzi do obrotu UE w ostatnim dniu swojego miesiąca, kiedy zna się jej pełny obrót.
    for rok_wpisu, miesiac, kraj, netto, waluta in conn.execute(
        "SELECT rok, miesiac, kraj, netto, waluta FROM ioss_zestawienie WHERE rok BETWEEN ? AND ? "
        "ORDER BY rok, miesiac, id",
        (od.year, do.year),
    ).fetchall():
        dzien = date(rok_wpisu, miesiac, calendar.monthrange(rok_wpisu, miesiac)[1])
        if not (od <= dzien <= do) or kraj not in _KRAJE_OBROTU_UE:
            continue
        numer_zestawienia = f"IOSS {rok_wpisu}-{miesiac:02d} {kraj}"
        eur = _eur(conn, numer=numer_zestawienia, dzien=dzien, waluta=waluta, netto=Decimal(netto))
        wynik.append(SprzedazUE(faktura_id=None, numer=numer_zestawienia, dzien=dzien, kraj=kraj, eur=eur))
    # Sortowanie jest stabilne: faktury z danego dnia zostają przed raportem kasy z tego dnia.
    wynik.sort(key=lambda sprzedaz: sprzedaz.dzien)
    return tuple(wynik), tuple(braki)


def _netto_zal_roz(conn: sqlite3.Connection, faktura_id: int, numer: str) -> dict[str, Decimal]:
    """Netto {stawka: kwota} zaliczki, rozliczenia albo ich korekty, z XML dokumentu (`sumy_per_stawka`). Tak
    samo liczy rejestr VAT. Korekta niesie różnicę, więc kwota może być ujemna. Bez XML nie ma czego liczyć."""
    try:
        sumy = faktury_odtworz.odtworz_z_bazy(conn, faktura_id).sumy_per_stawka()
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Faktura {numer} (zaliczkowa albo rozliczeniowa) nie ma odtwarzalnego XML: {blad} CO ZROBIĆ: "
            "odtwórz albo zapisz XML faktury, a obrót SME policzy się z jej kwot.",
            kod="sme.xml_zal_roz",
        ) from blad
    return {stawka: netto for stawka, (netto, _vat) in sumy.items()}


def _oss_stawki(pozycje: Sequence[tuple[str, str | None, str, int]], stawka: str) -> str | None:
    """Rodzaj OSS pozycji o tej stawce. Dwa rodzaje w jednej stawce nie mają jednego państwa dla kwoty z XML,
    więc program odmawia zamiast wybierać jedno."""
    rodzaje = {oss for st, oss, _netto, _stan in pozycje if st == stawka and oss is not None}
    if len(rodzaje) > 1:
        raise NieprawidloweDaneError(
            f"Stawka {stawka} ma pozycje o różnych rodzajach OSS ({', '.join(sorted(rodzaje))}), więc kwoty nie da się "
            "przypisać do jednego państwa.",
            kod="sme.oss_mieszany",
        )
    return next(iter(rodzaje), None)


def _suma(sprzedaz: Iterable[SprzedazUE]) -> Decimal:
    return sum((s.eur for s in sprzedaz), _ZERO).quantize(_GROSZ, ROUND_HALF_UP)


def _to_ta_faktura(sprzedaz: SprzedazUE, numer: str) -> bool:
    """Wiersz faktury o tym numerze (raport kasy ma `faktura_id` `None`, więc nigdy nie jest pomijany)."""
    return sprzedaz.faktura_id is not None and sprzedaz.numer == numer


def _rok(conn: sqlite3.Connection, rok: int) -> tuple[SprzedazUE, ...]:
    return _sprzedaz_w_przedziale(conn, date(rok, 1, 1), date(rok, 12, 31))[0]


def braki_roku(conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Sprzedaż UE roku bez kursu EBC waluty: napisy z numerem, datą i walutą faktury."""
    return _sprzedaz_w_przedziale(conn, date(rok, 1, 1), date(rok, 12, 31))[1]


def suma_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Obrót UE roku w euro z faktur, które da się przeliczyć, z zaokrągleniem do grosza. Faktury bez
    kursu EBC waluty nie wchodzą do sumy: `stan_roku` zaznacza wtedy obrót jako niepełny."""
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
        braki = braki_roku(conn, rok)
        brak = None
        if braki:
            obrot = None
            brak = (
                f"Obrót roku jest niepełny: brak kursu EBC dla faktur {', '.join(braki)}. Bez nich obrót "
                "i ostrzeżenie o limicie nie są pełne. CO ZROBIĆ: wpisz kurs EBC tej waluty poleceniem `sme kurs-waluty`."
            )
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


def termin_informacji_kwartalnej(rok: int, kwartal: int) -> date:
    """Termin złożenia informacji kwartalnej: ostatni dzień miesiąca po kwartale (art. 113b ust. 14 pkt 1 w zw. z art. 111
    § 1 i 115 § 3 Ordynacji podatkowej). Ustawa mówi, że termin „upływa również, gdy ostatni dzień terminu przypada na
    sobotę lub dzień ustawowo wolny od pracy”, więc nie przesuwa się na dzień roboczy, tak jak przy VIU-DO i IOSS
    (`terminarz.model.termin_viu_do`)."""
    if kwartal not in (1, 2, 3, 4):
        raise NieprawidloweDaneError(f"Kwartał {kwartal} nie istnieje: podaj 1, 2, 3 albo 4.")
    miesiac = 3 * kwartal + 1
    rok_terminu = rok + 1 if miesiac > 12 else rok
    miesiac = 1 if miesiac > 12 else miesiac
    return date(rok_terminu, miesiac, calendar.monthrange(rok_terminu, miesiac)[1])


def granice_kwartalu(rok: int, kwartal: int) -> tuple[date, date]:
    miesiac_koncowy = 3 * kwartal
    return (
        date(rok, 3 * kwartal - 2, 1),
        date(rok, miesiac_koncowy, calendar.monthrange(rok, miesiac_koncowy)[1]),
    )


def informacja_kwartalna(conn: sqlite3.Connection, *, rok: int, kwartal: int) -> InformacjaKwartalna:
    """Dane informacji kwartalnej: obroty w euro per państwo, również Polski, za kwartał. Gdy limit przekroczono
    w tym kwartale, informacja idzie za okres od początku kwartału do dnia przekroczenia włącznie, z terminem
    15 dni roboczych od tego dnia (art. 113b ust. 17 ustawy o VAT)."""
    zw = zwolnienie(conn)
    if zw is None:
        raise NieprawidloweDaneError(
            "Brak numeru EX: informacja kwartalna dotyczy podatnika z numerem SME. CO ZROBIĆ: "
            "wpisz numer EX poleceniem `sme ustaw --ex PLxxxxEX --panstwa DE --od RRRR-MM-DD`."
        )
    od, koniec = granice_kwartalu(rok, kwartal)
    # Przekroczenie ustala się z obrotu od 1 stycznia, więc braki kursu do końca kwartału trzeba wykluczyć przed nim:
    # sprzedaż bez kursu mogłaby przesunąć dzień przekroczenia i z nim termin (art. 113b ust. 17).
    braki_do_konca_kwartalu = _sprzedaz_w_przedziale(conn, date(rok, 1, 1), koniec)[1]
    if braki_do_konca_kwartalu:
        raise NieprawidloweDaneError(
            f"Informacja kwartalna nie może pominąć sprzedaży bez kursu EBC: {', '.join(braki_do_konca_kwartalu)}. "
            "Przekroczenie limitu ustala się z obrotu od 1 stycznia do końca kwartału, więc bez tych kursów nie wiadomo, "
            "czy i kiedy limit przekroczono. CO ZROBIĆ: wpisz kurs EBC tej waluty poleceniem `sme kurs-waluty` i przygotuj "
            "informację ponownie.",
            kod="sme.brak_kursu_ebc_waluty",
        )
    wszystkie = numery(conn)
    okresowe = [numer for numer in wszystkie if _korzystano(numer, od, koniec)]
    przed = _numer_przed_nadaniem(wszystkie, od, koniec)
    if not okresowe and przed is None:
        if any(numer.uprzednie_powiadomienie is None and koniec < numer.od for numer in wszystkie):
            raise NieprawidloweDaneError(
                f"Kwartał {kwartal}. {rok} r. może leżeć przed nadaniem numeru EX, a profil nie ma daty uprzedniego "
                "powiadomienia. Bez niej program nie wie, czy informacja za ten kwartał jest wymagana (art. 113b ust. 16 "
                "ustawy o VAT). CO ZROBIĆ: wpisz datę poleceniem `sme uprzednie --data RRRR-MM-DD`.",
                kod="sme.brak_daty_uprzedniego",
            )
        raise NieprawidloweDaneError(
            f"W {kwartal}. kwartale {rok} r. nie korzystano ze zwolnienia SME w żadnym państwie, więc informacji "
            "kwartalnej za ten kwartał nie ma (art. 113b ust. 14 ustawy o VAT). CO ZROBIĆ: sprawdź okresy poleceniem `sme pokaz`."
        )
    przekroczenie_roku = przekroczenie(conn, rok)
    przed_nadaniem = not okresowe and przed is not None
    if przekroczenie_roku is not None and od <= przekroczenie_roku.sprzedaz.dzien <= koniec:
        do = przekroczenie_roku.sprzedaz.dzien
        termin = termin_przekroczenia(do)
        po_przekroczeniu = True
    else:
        do = koniec
        if przed_nadaniem and przed is not None:
            termin = termin_informacji_kwartalnej(przed.od.year, _kwartal_daty(przed.od))
        else:
            termin = termin_informacji_kwartalnej(rok, kwartal)
        po_przekroczeniu = False
    sprzedaz, _braki = _sprzedaz_w_przedziale(conn, od, do)
    obroty: dict[str, Decimal] = {}
    for sprzedaz_ue in sprzedaz:
        obroty[sprzedaz_ue.kraj] = obroty.get(sprzedaz_ue.kraj, _ZERO) + sprzedaz_ue.eur
    return InformacjaKwartalna(
        rok=rok,
        kwartal=kwartal,
        numery_ex=tuple(
            numer.numer_ex for numer in wszystkie if numer in okresowe or (przed is not None and numer is przed)
        ),
        obroty=tuple(sorted((k, v.quantize(_GROSZ, ROUND_HALF_UP)) for k, v in obroty.items())),
        okres_od=od,
        okres_do=do,
        po_przekroczeniu=po_przekroczeniu,
        termin=termin,
        przed_nadaniem=przed_nadaniem,
    )


def _numer_i_okres(
    conn: sqlite3.Connection, kraj: str, dzien: date, biezacy: Zwolnienie
) -> tuple[Zwolnienie, PanstwoZwolnienia | None]:
    """Numer EX i okres państwa, które obejmują dzień sprzedaży. Przy kilku numerach w historii liczy się ten, który
    dzień obejmuje. Gdy żaden, wracają bieżący numer i jego okres, a odmowa idzie tym samym komunikatem co przy jednym numerze."""
    for numer in numery(conn):
        if numer.od > dzien or (numer.numer_do is not None and dzien > numer.numer_do):
            continue
        obejmujace = [p for p in numer.okresy if p.kod == kraj and p.od <= dzien and (p.do is None or dzien <= p.do)]
        if obejmujace:
            return numer, obejmujace[-1]
    return biezacy, biezacy.panstwo(kraj)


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
    dzien = dane.data_sprzedazy or dane.data_wystawienia
    zw, okres = _numer_i_okres(conn, kraj, dzien, zw)
    if okres is None:
        raise FakturyError(
            f"Państwo {kraj} nie jest na liście państw ze zwolnieniem SME ({', '.join(zw.panstwa) or 'brak czynnych'}). "
            "CO ZROBIĆ: dopisz je poleceniem `sme ustaw` z listą państw.",
            kod="sme.panstwo_spoza_listy",
        )
    # Zwolnienie w państwie SME dotyczy tylko sprzedaży, którą to państwo opodatkowuje (art. 113a ust. 1 pkt 1). Dla
    # usługi i WDT to kraj nabywcy, więc nabywca z innego państwa, w tym z Polski, odmawia przed numerem faktury.
    if dane.nabywca.kod_kraju != kraj:
        raise FakturyError(
            f"Zwolnienie SME w {kraj} dotyczy sprzedaży opodatkowanej w {kraj}, a nabywca jest z {dane.nabywca.kod_kraju}. "
            f"Faktury ze zwolnieniem SME w {kraj} nie wystawi się dla nabywcy z innego państwa, w tym z Polski. "
            "CO ZROBIĆ: wpisz kraj nabywcy zgodny z państwem SME albo wystaw fakturę bez zwolnienia SME.",
            kod="sme.nabywca_spoza_panstwa",
        )
    if zw.numer_do is not None and dzien > zw.numer_do:
        raise FakturyError(
            f"Numer EX {zw.numer_ex} został dezaktywowany, ostatni dzień jego ważności to "
            f"{zw.numer_do.strftime('%d.%m.%Y')}. Sprzedaż z {dzien.strftime('%d.%m.%Y')} nie może być zwolniona "
            "ze zwolnieniem SME.",
            kod="sme.numer_dezaktywowany",
        )
    if dzien < zw.od:
        raise FakturyError(
            f"Numer EX {zw.numer_ex} obowiązuje od {zw.od.strftime('%d.%m.%Y')}, a sprzedaż jest z "
            f"{dzien.strftime('%d.%m.%Y')}. Zwolnienia SME przed tą datą nie ma.",
            kod="sme.przed_numerem_ex",
        )
    if dzien < okres.od:
        raise FakturyError(
            f"Zwolnienie w {kraj} obowiązuje od {okres.od.strftime('%d.%m.%Y')}, a sprzedaż jest z "
            f"{dzien.strftime('%d.%m.%Y')}.",
            kod="sme.przed_panstwem",
        )
    if okres.do is not None and dzien > okres.do:
        raise FakturyError(
            f"Zwolnienie w {kraj} przestało obowiązywać {okres.do.strftime('%d.%m.%Y')} (rezygnacja, art. 113b "
            f"ust. 10 ustawy o VAT), więc sprzedaż z {dzien.strftime('%d.%m.%Y')} nie może być zwolniona w {kraj}.",
            kod="sme.po_rezygnacji",
        )
    limit = limit_roku(dzien.year)
    if suma_roku(conn, dzien.year - 1) > limit:
        raise FakturyError(
            f"Obrót UE w {dzien.year - 1} r. przekroczył {formatuj_kwote(limit)} euro, więc zwolnienie SME "
            f"nie przysługuje w {dzien.year} r. (art. 113a ust. 1 pkt 1 w zw. z art. 113b ust. 1 ustawy o VAT).",
            kod="sme.limit_roku_poprzedniego",
        )
    # Sprzedaż w walucie bez kursu EBC wypada z sumy, więc limit roku bieżącego i poprzedniego jest nieznany:
    # faktura SME nie dostaje numeru, dopóki kurs nie zostanie wpisany (art. 113b ust. 1 w zw. z art. 113a ust. 8).
    braki = braki_roku(conn, dzien.year - 1) + braki_roku(conn, dzien.year)
    if braki:
        raise FakturyError(
            "Nie wystawię faktury SME: w roku są sprzedaże w walucie bez kursu EBC, więc limit 100 000 euro "
            f"jest nieznany. Brak kursu: {', '.join(braki)}. CO ZROBIĆ: wpisz kurs EBC tych walut poleceniem "
            "`sme kurs-waluty` i wystaw fakturę ponownie.",
            kod="sme.brak_kursu_ebc_waluty",
        )
    netto = podsumuj_pozycje(dane.pozycje, dzien, nabywca_podatnik=dane.nabywca.czy_podatnik).netto
    wartosc = _eur(conn, numer=numer, dzien=dzien, waluta=dane.waluta, netto=netto)
    # Po wysyłce do KSeF wiersz tej faktury już jest w bazie, więc drugie wywołanie (budowa danych po
    # wystawieniu) nie może go dodać do obrotu przed nią. Liczy się tylko to, co było przed nią.
    przed = _suma(
        s for s in _rok(conn, dzien.year) if s.dzien <= dzien and not _to_ta_faktura(s, numer)
    )
    if przed + wartosc > limit:
        raise FakturyError(
            f"Ta sprzedaż ({formatuj_kwote(wartosc)} euro) przekroczy limit obrotu UE "
            f"{formatuj_kwote(limit)} euro w {dzien.year} r. Od tej sprzedaży zwolnienie SME traci moc "
            "(art. 113a ust. 7 w zw. z art. 113b ust. 1 ustawy o VAT), więc nie wystawi się jako zwolnione.",
            kod="sme.limit_przekroczony",
        )
    return replace(dane, zwolnienie_sme_ex=zw.numer_ex)

