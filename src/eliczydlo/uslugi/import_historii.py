"""Import faktur z plików FA(3) do rejestru historii (`faktura_import`).

Droga wspólna dla CLI (`import-historii fa3`), okna i strony. Dwa kroki:
`podglad_faktur_fa3` czyta pliki i bazę i NICZEGO nie zapisuje;
`zatwierdz_faktury_fa3` ponawia te same sprawdzenia i dopiero wtedy wstawia
wiersze (jedna transakcja, wpis w `dziennik_zdarzen` per faktura, kopia pliku
po zatwierdzeniu). Zatwierdzenie odmawia całości, gdy choć jeden plik jest
nieczytelny: użytkownik zatwierdza dokładnie to, co widział w podglądzie, więc
partia wchodzi w całości albo wcale.

Duplikaty: plik o numerze i NIP-ie nabywcy już obecnym w bazie (albo w tej
samej partii) jest duplikatem i przy zatwierdzeniu go POMIJAMY, wypisując go
w wyniku. Numer obecny w bazie z innym NIP-em nabywcy nie jest odmową (różne
firmy mają prawo mieć równy numer faktury, a unikalność (numer, nabywca_nip) to
rozstrzyga), ale podgląd go oznacza, żeby właściciel widział, co wchodzi.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.import_historii.fa3 import NAZWA_XSD, FakturaZImportu, czytaj_fa3
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.core.kontekst import Kontekst

STAN_NOWA = "nowa"
STAN_DUPLIKAT = "duplikat"
STAN_ODMOWA = "odmowa"

#: Katalog kopii plików w `katalog_zalacznikow` (poza gitem, w kopii zapasowej
#: razem ze zrzutem bazy, jak całe `zalaczniki`).
KATALOG_KOPII = "import-historii"
#: Napis, który użytkownik wpisuje przy zatwierdzeniu (strona porównuje go
#: przez `ekrany.sprawdz_potwierdzenie`). Jedno źródło dla strony, okna i testów.
FRAZA_POTWIERDZENIA = "IMPORT"


@dataclass(frozen=True)
class WierszPodgladu:
    """Jeden plik partii: co jest w środku i co z nim będzie."""

    nazwa_pliku: str
    stan: str
    numer: str = ""
    data_wystawienia: date | None = None
    nabywca_nip: str | None = None
    nabywca_nazwa: str = ""
    netto: Decimal | None = None
    vat: Decimal | None = None
    brutto: Decimal | None = None
    waluta: str = ""
    liczba_pozycji: int = 0
    plik_sha256: str = ""
    #: Treść odmowy (plik nieczytelny) albo uwaga przy nowej (numer już
    #: w rejestrze dla innego nabywcy).
    powod: str | None = None


@dataclass(frozen=True)
class PodgladImportu:
    wiersze: tuple[WierszPodgladu, ...]

    @property
    def liczba_nowych(self) -> int:
        return sum(1 for w in self.wiersze if w.stan == STAN_NOWA)

    @property
    def liczba_duplikatow(self) -> int:
        return sum(1 for w in self.wiersze if w.stan == STAN_DUPLIKAT)

    @property
    def liczba_odmow(self) -> int:
        return sum(1 for w in self.wiersze if w.stan == STAN_ODMOWA)


@dataclass(frozen=True)
class WierszImportu:
    """Wiersz rejestru `faktura_import` do listy w CLI, oknie i na stronie."""

    id: int
    numer: str
    nabywca_nip: str | None
    rok: int
    data_wystawienia: date
    nabywca_nazwa: str
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    waluta: str
    sciezka_xml: str


@dataclass(frozen=True)
class WynikZatwierdzenia:
    importowane: tuple[WierszImportu, ...]
    pominiete_duplikaty: tuple[str, ...]


def _sciezka_xsd(cfg: Konfiguracja) -> Path:
    return cfg.sciezka("xsd") / NAZWA_XSD


def _sciezka_kopii(cfg: Konfiguracja, faktura: FakturaZImportu) -> Path:
    # Numer może się powtórzyć dla dwóch różnych nabywców (unikalność (numer,
    # nabywca_nip) na to pozwala), więc do nazwy idzie skrót sha256 pliku.
    numer_pliku = faktura.numer.replace("/", "_")
    return cfg.katalog_zalacznikow / KATALOG_KOPII / f"{numer_pliku}-{faktura.plik_sha256[:8]}.xml"


def _wiersz_rejestru(id_wiersza: int, faktura: FakturaZImportu, sciezka_xml: Path) -> WierszImportu:
    return WierszImportu(
        id=id_wiersza,
        numer=faktura.numer,
        nabywca_nip=faktura.nabywca_nip,
        rok=faktura.data_wystawienia.year,
        data_wystawienia=faktura.data_wystawienia,
        nabywca_nazwa=faktura.nabywca_nazwa,
        netto=faktura.netto,
        vat=faktura.vat,
        brutto=faktura.brutto,
        waluta=faktura.waluta,
        sciezka_xml=str(sciezka_xml),
    )


def _klucz(nip: str | None, identyfikator: str | None, nazwa: str) -> str:
    """Nabywca jako jeden napis: NIP, a bez NIP-u identyfikator i nazwa. Ten klucz rozstrzyga
    duplikat numeru tak jak w bazie: UNIQUE (numer, nabywca_nip) i indeks
    `ux_faktura_import_bez_nip` (migracja 0278), bo NULL w UNIQUE nie dedupuje."""
    if nip is not None:
        return nip
    return f"{identyfikator}, {nazwa}"


def _klucze_rejestru(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Numer -> klucze nabywców już obecnych w `faktura_import`."""
    klucze: dict[str, set[str]] = {}
    for numer, nip, identyfikator, nazwa in conn.execute(
        "SELECT numer, nabywca_nip, nabywca_identyfikator, nabywca_nazwa FROM faktura_import"
    ).fetchall():
        klucze.setdefault(str(numer), set()).add(_klucz(nip, identyfikator, str(nazwa)))
    return klucze


def _przygotuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, pliki: Sequence[tuple[str, bytes]]
) -> tuple[PodgladImportu, dict[str, FakturaZImportu]]:
    """Wspólna treść podglądu i zatwierdzenia. Zwraca wiersze podglądu i
    sparsowane pliki (klucz: nazwa pliku, unikalna w partii)."""
    if not pliki:
        raise NieprawidloweDaneError(
            "Nie wskazano żadnego pliku do importu.", kod="import_historii.pusta_partia"
        )
    nazwy = [nazwa for nazwa, _ in pliki]
    if len(set(nazwy)) != len(nazwy):
        raise NieprawidloweDaneError(
            "Partia ma dwa pliki o tej samej nazwie — bez rozróżnienia plików "
            "zatwierdzenie nie jest możliwe.",
            kod="import_historii.powtorzona_nazwa",
        )
    w_bazie = _klucze_rejestru(conn)
    w_partii: dict[str, set[str]] = {}
    sciezka_xsd = _sciezka_xsd(cfg)
    sparsowane: dict[str, FakturaZImportu] = {}
    wiersze: list[WierszPodgladu] = []
    for nazwa, zawartosc in pliki:
        try:
            faktura = czytaj_fa3(zawartosc, sciezka_xsd=sciezka_xsd)
        except NieprawidloweDaneError as blad:
            wiersze.append(WierszPodgladu(nazwa_pliku=nazwa, stan=STAN_ODMOWA, powod=str(blad)))
            continue
        if faktura.sprzedawca_nip != cfg.firma_nip:
            wiersze.append(
                WierszPodgladu(
                    nazwa_pliku=nazwa,
                    stan=STAN_ODMOWA,
                    powod=(
                        f"sprzedawca z NIP {faktura.sprzedawca_nip} to nie ta firma "
                        f"(NIP {cfg.firma_nip}): plik nie jest fakturą sprzedaży tej firmy."
                    ),
                )
            )
            continue
        sparsowane[nazwa] = faktura
        klucz = _klucz(faktura.nabywca_nip, faktura.nabywca_identyfikator, faktura.nabywca_nazwa)
        znane = w_bazie.get(faktura.numer, set()) | w_partii.get(faktura.numer, set())
        if klucz in znane:
            stan, uwaga = STAN_DUPLIKAT, None
        else:
            stan = STAN_NOWA
            uwaga = None
            inne = sorted(znane)
            if inne:
                uwaga = f"numer już w rejestrze dla nabywcy {', '.join(inne)}"
        w_partii.setdefault(faktura.numer, set()).add(klucz)
        wiersze.append(
            WierszPodgladu(
                nazwa_pliku=nazwa,
                stan=stan,
                numer=faktura.numer,
                data_wystawienia=faktura.data_wystawienia,
                nabywca_nip=faktura.nabywca_nip,
                nabywca_nazwa=faktura.nabywca_nazwa,
                netto=faktura.netto,
                vat=faktura.vat,
                brutto=faktura.brutto,
                waluta=faktura.waluta,
                liczba_pozycji=faktura.liczba_pozycji,
                plik_sha256=faktura.plik_sha256,
                powod=uwaga,
            )
        )
    return PodgladImportu(wiersze=tuple(wiersze)), sparsowane


def podglad_faktur_fa3(
    cfg: Konfiguracja, conn: sqlite3.Connection, pliki: Sequence[tuple[str, bytes]]
) -> PodgladImportu:
    """Podgląd partii plików FA(3). Czyta pliki i bazę, niczego nie zapisuje."""
    podglad, _ = _przygotuj(cfg, conn, pliki)
    return podglad


def zatwierdz_faktury_fa3(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pliki: Sequence[tuple[str, bytes]],
    *,
    kontekst: Kontekst,
) -> WynikZatwierdzenia:
    """Zatwierdzenie podglądu: sprawdzenie partii i wstawienie do rejestru."""
    podglad, sparsowane = _przygotuj(cfg, conn, pliki)
    odmowy = [w for w in podglad.wiersze if w.stan == STAN_ODMOWA]
    if odmowy:
        lista = "; ".join(f"{w.nazwa_pliku}: {w.powod}" for w in odmowy)
        raise NieprawidloweDaneError(
            f"Zatwierdzenie odmówione, pliki nieczytelne: {lista}", kod="import_historii.zly_plik"
        )
    # Konflikt numeru (podgląd pokazuje go jako uwagę przy „nowa"): numer
    # obecny w rejestrze z INNYM NIP-em nabywcy to odmowa CAŁEGO
    # zatwierdzenia — plik opisuje inną fakturę niż ten sam numer w
    # rejestrze, więc ślepe wstawienie drugiego wiersza (na które pozwala
    # unikalność (numer, nabywca_nip)) zaciążyłoby historię. Sprawdzenie idzie
    # po świeżym odczycie bazy i po partii, nie po uwagach podglądu.
    w_rejestrze = _klucze_rejestru(conn)
    konflikty: list[str] = []
    w_partii: dict[str, set[str]] = {}
    for wiersz in podglad.wiersze:
        if wiersz.stan != STAN_NOWA:
            continue
        faktura = sparsowane[wiersz.nazwa_pliku]
        klucz = _klucz(faktura.nabywca_nip, faktura.nabywca_identyfikator, faktura.nabywca_nazwa)
        znane = w_rejestrze.get(faktura.numer, set()) | w_partii.get(faktura.numer, set())
        inne = sorted(k for k in znane if k != klucz)
        if inne:
            konflikty.append(f"{faktura.numer}: rejestr ma ten numer dla nabywcy {', '.join(inne)}")
        w_partii.setdefault(faktura.numer, set()).add(klucz)
    if konflikty:
        raise NieprawidloweDaneError(
            "Zatwierdzenie odmówione, numer już w rejestrze dla innego nabywcy "
            f"({'; '.join(konflikty)}). Popraw numer w pliku albo nie importuj tej faktury.",
            kod="import_historii.konflikt_numeru",
        )
    zawartosci = dict(pliki)
    with operacja(conn, kontekst):
        with transakcja(conn):
            importowane: list[WierszImportu] = []
            pominiete: list[str] = []
            for wiersz in podglad.wiersze:
                if wiersz.stan == STAN_DUPLIKAT:
                    pominiete.append(wiersz.numer)
                    continue
                faktura = sparsowane[wiersz.nazwa_pliku]
                sciezka_xml = _sciezka_kopii(cfg, faktura)
                cur = conn.execute(
                    """
                    INSERT INTO faktura_import (
                        numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia,
                        data_sprzedazy, sprzedawca_nip, nabywca_nazwa, nabywca_adres,
                        netto, vat, brutto, waluta, termin_platnosci,
                        sciezka_xml, plik_sha256
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        faktura.numer,
                        faktura.nabywca_nip,
                        faktura.nabywca_identyfikator,
                        faktura.data_wystawienia.year,
                        faktura.data_wystawienia.isoformat(),
                        None
                        if faktura.data_sprzedazy == faktura.data_wystawienia
                        else faktura.data_sprzedazy.isoformat(),
                        faktura.sprzedawca_nip,
                        faktura.nabywca_nazwa,
                        faktura.nabywca_adres,
                        str(faktura.netto),
                        str(faktura.vat),
                        str(faktura.brutto),
                        faktura.waluta,
                        None if faktura.termin_platnosci is None else faktura.termin_platnosci.isoformat(),
                        str(sciezka_xml),
                        faktura.plik_sha256,
                    ),
                )
                id_wiersza = wymagany_lastrowid(cur)
                zapisz_wpis_z_plikiem(
                    conn,
                    operacja="import_historii_faktury",
                    encja="faktura_import",
                    sciezka=sciezka_xml,
                    bajty=zawartosci[wiersz.nazwa_pliku],
                    dane_po={
                        "id": id_wiersza,
                        "numer": faktura.numer,
                        "nabywca_nip": faktura.nabywca_nip,
                        "data_wystawienia": faktura.data_wystawienia.isoformat(),
                        "plik": wiersz.nazwa_pliku,
                        "plik_sha256": faktura.plik_sha256,
                    },
                    encja_id=id_wiersza,
                )
                importowane.append(_wiersz_rejestru(id_wiersza, faktura, sciezka_xml))
    return WynikZatwierdzenia(importowane=tuple(importowane), pominiete_duplikaty=tuple(pominiete))


def wiersze_importu(conn: sqlite3.Connection, rok: int | None = None) -> tuple[WierszImportu, ...]:
    """Lista rejestru importów, od najstarszych; `rok` zawęża."""
    pytanie = """
        SELECT id, numer, nabywca_nip, rok, data_wystawienia, nabywca_nazwa,
               netto, vat, brutto, waluta, sciezka_xml
        FROM faktura_import
    """
    parametry: tuple[int, ...] = ()
    if rok is not None:
        pytanie += " WHERE rok = ?"
        parametry = (rok,)
    pytanie += " ORDER BY data_wystawienia, id"
    wynik: list[WierszImportu] = []
    for w in conn.execute(pytanie, parametry).fetchall():
        wynik.append(
            WierszImportu(
                id=int(w[0]),
                numer=str(w[1]),
                nabywca_nip=w[2],
                rok=int(w[3]),
                data_wystawienia=date.fromisoformat(str(w[4])),
                nabywca_nazwa=str(w[5]),
                netto=Decimal(str(w[6])),
                vat=Decimal(str(w[7])),
                brutto=Decimal(str(w[8])),
                waluta=str(w[9]),
                sciezka_xml=str(w[10]),
            )
        )
    return tuple(wynik)
