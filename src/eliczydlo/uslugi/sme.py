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
- informację kwartalną (art. 113b ust. 14 i 15) i termin jej złożenia.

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
    "granice_kwartalu",
    "informacja_kwartalna",
    "informacja_zlozona",
    "kurs_ebc_wpis",
    "kurs_euro",
    "kurs_wpis",
    "kurs_z_tekstu",
    "limit_roku",
    "limit_roku_znany",
    "przekroczenie",
    "rezygnuj_zwolnienie",
    "skutecznosc_rezygnacji",
    "stan_roku",
    "suma_roku",
    "termin_informacji_kwartalnej",
    "termin_przekroczenia",
    "popraw_kurs_ebc",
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
    """Numer EX podmiotu: początek (`od`) i koniec (`numer_do`, gdy dezaktywowany), a także okresy państw.
    `panstwa` to państwa, w których zwolnienie trwa bez końca."""

    numer_ex: str
    od: date
    numer_do: date | None
    okresy: tuple[PanstwoZwolnienia, ...]

    @property
    def panstwa(self) -> tuple[str, ...]:
        return tuple(p.kod for p in self.okresy if p.do is None)

    def panstwo(self, kod: str) -> PanstwoZwolnienia | None:
        return next((p for p in self.okresy if p.kod == kod), None)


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
    numer_ex: str
    obroty: tuple[tuple[str, Decimal], ...]
    okres_od: date
    okres_do: date
    #: `True`, gdy limit przekroczono w tym kwartale: informacja obejmuje okres do dnia przekroczenia
    #: włącznie i ma termin z art. 113b ust. 17, a nie zwykły termin kwartalny.
    po_przekroczeniu: bool
    termin: date

    @property
    def razem(self) -> Decimal:
        return sum((eur for _, eur in self.obroty), _ZERO)

    def tekst(self) -> str:
        """Treść wydruku: to, co trafia do e-Urzędu Skarbowego (ust. 18), zapisane dla człowieka."""
        linie = [
            f"Informacja kwartalna SME za {self.kwartal}. kwartał {self.rok} r.",
            f"Numer identyfikacyjny EX: {self.numer_ex}",
        ]
        if self.po_przekroczeniu:
            linie.append(
                f"Okres: od {self.okres_od.strftime('%d.%m.%Y')} do {self.okres_do.strftime('%d.%m.%Y')} "
                "(do dnia przekroczenia limitu włącznie, art. 113b ust. 17 ustawy o VAT)"
            )
            linie.append(
                f"Termin złożenia: {self.termin.strftime('%d.%m.%Y')} "
                "(art. 113b ust. 17 ustawy o VAT: 15 dni roboczych od dnia przekroczenia)"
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


def zwolnienie(conn: sqlite3.Connection) -> Zwolnienie | None:
    """Wpisany numer EX i państwa, albo `None`, gdy podmiot nie ma numeru SME."""
    wiersz = conn.execute("SELECT numer_ex, numer_od, numer_do FROM zwolnienie_sme WHERE id = 1").fetchone()
    if wiersz is None:
        return None
    okresy = tuple(
        PanstwoZwolnienia(kod=kod, od=date.fromisoformat(od), do=None if do is None else date.fromisoformat(do))
        for kod, od, do in conn.execute("SELECT panstwo, od, do FROM zwolnienie_sme_panstwo ORDER BY panstwo").fetchall()
    )
    return Zwolnienie(
        numer_ex=wiersz[0],
        od=date.fromisoformat(wiersz[1]),
        numer_do=None if wiersz[2] is None else date.fromisoformat(wiersz[2]),
        okresy=okresy,
    )


def zapisz_zwolnienie(
    conn: sqlite3.Connection,
    *,
    numer_ex: str,
    panstwa: Iterable[str],
    od: date,
    kontekst: Kontekst,
) -> Zwolnienie:
    """Zapisuje numer EX i państwa ze zwolnieniem od `od`. Nowy numer (albo numer po dezaktywacji) dostaje `od`
    jako początek. Nowe państwo dostaje `od` swoje, a państwo już czynne zostaje z dniem, od którego działa.
    Numer czynny nie zmienia się przy dopisaniu państw (art. 113b ust. 8). Państwa czynnego ta funkcja nie
    usuwa: na to jest `rezygnuj_zwolnienie`."""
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
            biezacy = zwolnienie(conn)
            if biezacy is None or biezacy.numer_do is not None:
                if biezacy is not None and biezacy.numer_do is not None and numer == biezacy.numer_ex:
                    raise NieprawidloweDaneError(
                        f"Numer EX {numer} został dezaktywowany, ostatni dzień jego ważności to "
                        f"{biezacy.numer_do.strftime('%d.%m.%Y')}. "
                        "Nowy numer nadaje naczelnik urzędu skarbowego, a wpisanego już nie wpisuje się ponownie."
                    )
                conn.execute("DELETE FROM zwolnienie_sme_panstwo")
                conn.execute(
                    "INSERT INTO zwolnienie_sme (id, numer_ex, numer_od, numer_do) VALUES (1, ?, ?, NULL) "
                    "ON CONFLICT(id) DO UPDATE SET numer_ex = excluded.numer_ex, "
                    "numer_od = excluded.numer_od, numer_do = NULL",
                    (numer, od.isoformat()),
                )
                nowe = kody
            else:
                if numer != biezacy.numer_ex:
                    raise NieprawidloweDaneError(
                        f"Numer EX {biezacy.numer_ex} jest czynny. Zmiana numeru wymaga rezygnacji ze wszystkich "
                        "państw (`sme rezygnacja`), a potem wpisania nowego numeru."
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
            for kod in nowe:
                conn.execute(
                    "INSERT INTO zwolnienie_sme_panstwo (panstwo, od, do) VALUES (?, ?, NULL) "
                    "ON CONFLICT(panstwo) DO UPDATE SET od = excluded.od, do = NULL",
                    (kod, od.isoformat()),
                )
            dziennik.zapisz(
                conn,
                operacja="zwolnienie_sme_zapisane",
                encja="zwolnienie_sme",
                encja_id=1,
                dane_po={"numer_ex": numer, "panstwa": nowe, "od": od.isoformat()},
            )
    wynik = zwolnienie(conn)
    if wynik is None:
        raise NieprawidloweDaneError("Zapis numeru EX nie zostawił wiersza zwolnienia.")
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
    if zlozono > date.today():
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
    with operacja(conn, kontekst):
        with transakcja(conn):
            for kod in kody:
                conn.execute(
                    "UPDATE zwolnienie_sme_panstwo SET do = ? WHERE panstwo = ?", (ostatni_dzien.isoformat(), kod)
                )
            po = zwolnienie(conn)
            if po is None:
                raise NieprawidloweDaneError("Rezygnacja nie zostawiła wiersza zwolnienia.")
            numer_do = None
            if not po.panstwa:
                numer_do = max(p.do for p in po.okresy if p.do is not None)
                conn.execute("UPDATE zwolnienie_sme SET numer_do = ? WHERE id = 1", (numer_do.isoformat(),))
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
    if data_zlozenia > date.today():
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
    if not any(p.od <= koniec and (p.do is None or p.do >= od) for p in zw.okresy):
        raise NieprawidloweDaneError(
            f"W {kwartal}. kwartale {rok} r. nie korzystano ze zwolnienia SME w żadnym państwie, więc informacji "
            "kwartalnej za ten kwartał nie ma (art. 113b ust. 14 ustawy o VAT). CO ZROBIĆ: sprawdź okresy poleceniem `sme pokaz`."
        )
    przekroczenie_roku = przekroczenie(conn, rok)
    if przekroczenie_roku is not None and od <= przekroczenie_roku.sprzedaz.dzien <= koniec:
        do = przekroczenie_roku.sprzedaz.dzien
        termin = termin_przekroczenia(do)
        po_przekroczeniu = True
    else:
        do = koniec
        termin = termin_informacji_kwartalnej(rok, kwartal)
        po_przekroczeniu = False
    sprzedaz, braki = _sprzedaz_w_przedziale(conn, od, do)
    if braki:
        raise NieprawidloweDaneError(
            f"Informacja kwartalna nie może pominąć sprzedaży bez kursu EBC: {', '.join(braki)}. CO ZROBIĆ: wpisz "
            "kurs EBC tej waluty poleceniem `sme kurs-waluty` i przygotuj informację ponownie.",
            kod="sme.brak_kursu_ebc_waluty",
        )
    obroty: dict[str, Decimal] = {}
    for sprzedaz_ue in sprzedaz:
        obroty[sprzedaz_ue.kraj] = obroty.get(sprzedaz_ue.kraj, _ZERO) + sprzedaz_ue.eur
    return InformacjaKwartalna(
        rok=rok,
        kwartal=kwartal,
        numer_ex=zw.numer_ex,
        obroty=tuple(sorted((k, v.quantize(_GROSZ, ROUND_HALF_UP)) for k, v in obroty.items())),
        okres_od=od,
        okres_do=do,
        po_przekroczeniu=po_przekroczeniu,
        termin=termin,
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
    okres = zw.panstwo(kraj)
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
    dzien = dane.data_sprzedazy or dane.data_wystawienia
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

