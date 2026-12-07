"""Ewidencja przychodów ryczałtowca: wpis, lista roku i plik JPK_EWP(4).

Droga wspólna dla CLI, okna i strony (`klienci/polecenia.py` i wiersz poleceń).
Wpis zapisuje punkt art. 12 ust. 1 i stawkę z rejestru reguł na dzień uzyskania
przychodu. Niczego nie wysyła: plik JPK zostaje w katalogu bieżących plików.

Data wpisu i data wytworzenia pliku są podawane przez wołającego. Usługa nie
czyta zegara, więc testy i ponowne wygenerowanie dają ten sam wynik.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.jpk import ewp as jpk_ewp
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.core.kontekst import Kontekst

_GROSZ = Decimal("0.01")
#: TZnakowyJPK w schemacie: najwyżej 256 znaków.
_MAKS_DLUGOSC_DOWODU = 256
#: TKwotowy w schemacie: 18 cyfr łącznie, 2 po przecinku. Większa kwota albo suma
#: okresu nie przejdzie walidacji XSD, więc odmawiamy przed zapisem.
_MAKS_KWOTA = Decimal("9999999999999999.99")


@dataclass(frozen=True)
class PrzychodRyczaltu:
    id: int
    data_wpisu: date
    data_uzyskania: date
    numer_dowodu: str
    kwota: Decimal
    punkt: str
    #: Stawka w procentach jako napis (`17`, `8.5`), zapisana w chwili wpisu.
    stawka_procent: str


@dataclass(frozen=True)
class EwidencjaRyczaltu:
    rok: int
    wiersze: tuple[PrzychodRyczaltu, ...]

    @property
    def suma(self) -> Decimal:
        return sum((w.kwota for w in self.wiersze), Decimal("0"))


@dataclass(frozen=True)
class WynikJpkEwp:
    sciezka: Path
    liczba_wierszy: int
    suma: Decimal
    sha256: str


def _sprawdz_wpis(kwota: Decimal, numer_dowodu: str) -> tuple[Decimal, str]:
    numer = numer_dowodu.strip()
    if not numer:
        raise NieprawidloweDaneError("Podaj numer dowodu (np. numer faktury).", kod="ryczalt.numer_dowodu_pusty")
    if len(numer) > _MAKS_DLUGOSC_DOWODU:
        raise NieprawidloweDaneError(
            f"Numer dowodu ma {len(numer)} znaków, a schemat JPK_EWP(4) przyjmuje najwyżej "
            f"{_MAKS_DLUGOSC_DOWODU}.",
            kod="ryczalt.numer_dowodu_za_dlugi",
        )
    if not kwota.is_finite():
        raise NieprawidloweDaneError("Kwota przychodu musi być liczbą.", kod="ryczalt.kwota_nieskonczona")
    if kwota > _MAKS_KWOTA:
        raise NieprawidloweDaneError(
            f"Kwota przychodu jest większa niż {_MAKS_KWOTA}. Schemat JPK_EWP(4) przyjmuje "
            "najwyżej 18 cyfr, w tym 2 po przecinku.",
            kod="ryczalt.kwota_za_duza",
        )
    if kwota <= 0:
        raise NieprawidloweDaneError("Kwota przychodu musi być większa od zera.", kod="ryczalt.kwota_niedodatnia")
    if kwota != kwota.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            "Kwota przychodu ma więcej niż dwa miejsca po przecinku.", kod="ryczalt.kwota_za_dokladna"
        )
    return kwota.quantize(_GROSZ), numer


def dodaj_przychod(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_uzyskania: date,
    kwota: Decimal,
    punkt: str,
    numer_dowodu: str,
    data_wpisu: date,
) -> PrzychodRyczaltu:
    """Dopisuje przychód do ewidencji. Odmawia przed zapisem, gdy punkt jest poza
    tą wersją (4, 8, 1b) albo kwota i numer dowodu są złe."""
    punkt_znormalny = punkt.strip().lower()
    kwota, numer = _sprawdz_wpis(kwota, numer_dowodu)
    stawka = podatki_ryczalt.stawka_punktu(punkt_znormalny, data_uzyskania)
    stawka_tekst = podatki_ryczalt.stawka_procent_tekst(stawka)

    with operacja(conn, kontekst):
        with transakcja(conn):
            cur = conn.execute(
                """
                INSERT INTO ryczalt_przychod
                    (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    data_wpisu.isoformat(),
                    data_uzyskania.isoformat(),
                    numer,
                    format(kwota, "f"),
                    punkt_znormalny,
                    stawka_tekst,
                ),
            )
            id_wiersza = wymagany_lastrowid(cur)
            dziennik.zapisz(
                conn,
                operacja="ryczalt_przychod_dodaj",
                encja="ryczalt_przychod",
                encja_id=id_wiersza,
                dane_po={
                    "data_uzyskania": data_uzyskania.isoformat(),
                    "punkt": punkt_znormalny,
                    "kwota": format(kwota, "f"),
                    "stawka_procent": stawka_tekst,
                },
            )
    return PrzychodRyczaltu(
        id=id_wiersza,
        data_wpisu=data_wpisu,
        data_uzyskania=data_uzyskania,
        numer_dowodu=numer,
        kwota=kwota,
        punkt=punkt_znormalny,
        stawka_procent=stawka_tekst,
    )


def _wiersze(conn: sqlite3.Connection, od: date, do: date) -> tuple[PrzychodRyczaltu, ...]:
    rows = conn.execute(
        """
        SELECT id, data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent
          FROM ryczalt_przychod
         WHERE data_uzyskania BETWEEN ? AND ?
         ORDER BY data_uzyskania, id
        """,
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(
        PrzychodRyczaltu(
            id=int(r[0]),
            data_wpisu=date.fromisoformat(str(r[1])),
            data_uzyskania=date.fromisoformat(str(r[2])),
            numer_dowodu=str(r[3]),
            kwota=Decimal(str(r[4])),
            punkt=str(r[5]),
            stawka_procent=str(r[6]),
        )
        for r in rows
    )


def ewidencja(conn: sqlite3.Connection, rok: int) -> EwidencjaRyczaltu:
    """Wszystkie przychody roku, od najstarszego. Czysty odczyt."""
    return EwidencjaRyczaltu(rok=rok, wiersze=_wiersze(conn, date(rok, 1, 1), date(rok, 12, 31)))


def zapisz_jpk_ewp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    od: date,
    do: date,
    data_wytworzenia: datetime,
) -> WynikJpkEwp:
    """Generuje JPK_EWP(4) za okres [od, do], waliduje go wobec schematu MF i
    zapisuje plik. Okres bez wpisów to odmowa: schemat wymaga LiczbaWierszy
    większej od zera, więc pusty plik byłby odrzucony przez urząd.

    Ponowne wygenerowanie tego samego okresu nadpisuje plik. Każdy zapis ma
    wpis w dzienniku z SHA-256 pliku, więc stan na dysku da się porównać z
    ostatnim zapisem. Czas wytworzenia musi mieć strefę (`jpk_ewp.czas_utc`)."""
    wytworzenie = jpk_ewp.czas_utc(data_wytworzenia)
    if do < od:
        raise NieprawidloweDaneError(
            "Data końca okresu jest wcześniejsza niż data początku.", kod="ryczalt.okres_odwrocony"
        )
    wiersze = _wiersze(conn, od, do)
    if not wiersze:
        raise PodatkiError(
            f"JPK_EWP(4): w okresie od {od.isoformat()} do {do.isoformat()} nie ma żadnego "
            "wpisu ewidencji. Schemat wymaga LiczbaWierszy większej od zera, więc plik bez "
            "wpisów byłby odrzucony; program go nie zapisuje.",
            kod="ryczalt.jpk_ewp_brak_wpisow",
        )

    suma = sum((w.kwota for w in wiersze), Decimal("0"))
    if suma > _MAKS_KWOTA:
        raise NieprawidloweDaneError(
            f"Suma przychodów za okres to {suma}, a schemat JPK_EWP(4) przyjmuje najwyżej "
            f"{_MAKS_KWOTA}. Plik nie został zapisany.",
            kod="ryczalt.suma_za_duza",
        )

    nip = cfg.firma_nip
    email = cfg.podatnik_email or None
    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=od,
        ostatni_dzien_okresu=do,
        data_wytworzenia=wytworzenie.date(),
    )
    wiersze_ewp = tuple(
        jpk_ewp.WierszEWP(
            lp=i,
            data_wpisu=w.data_wpisu,
            data_uzyskania=w.data_uzyskania,
            numer_dowodu=w.numer_dowodu,
            kwota=w.kwota,
            stawka_procent=w.stawka_procent,
        )
        for i, w in enumerate(wiersze, start=1)
    )
    xml = jpk_ewp.buduj_xml(
        wiersze_ewp,
        nip=nip,
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=cfg.podatnik_data_urodzenia,
        email=email,
        kod_urzedu=kod_urzedu,
        data_od=od,
        data_do=do,
        data_wytworzenia=wytworzenie,
    )
    jpk_ewp.waliduj(xml, cfg.sciezka("xsd") / jpk_ewp.NAZWA_XSD)

    skrot = hashlib.sha256(xml).hexdigest()
    sciezka = cfg.sciezka("biezace") / str(od.year) / "jpk" / f"JPK_EWP_{od.isoformat()}_{do.isoformat()}.xml"

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="ryczalt_jpk_ewp_zapisz",
                encja="jpk_ewp",
                dane_po={
                    "od": od.isoformat(),
                    "do": do.isoformat(),
                    "liczba_wierszy": len(wiersze),
                    "suma": format(suma.quantize(_GROSZ), "f"),
                    "sciezka": str(sciezka),
                    "sha256": skrot,
                },
            )
            po_zatwierdzeniu(conn, lambda: _zapisz_plik(sciezka, xml))
    return WynikJpkEwp(sciezka=sciezka, liczba_wierszy=len(wiersze), suma=suma, sha256=skrot)


def _zapisz_plik(sciezka: Path, xml: bytes) -> None:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(xml)


def punkty_do_wyboru() -> tuple[tuple[str, str], ...]:
    """Punkty art. 12 ust. 1 do wyboru na formularzu (strona i okno), jako pary
    (punkt, etykieta). Są tu także punkty, których program nie przyjmuje: wybór
    takiego punktu pokazuje przepis z odmowy, a nie znika z listy."""

    def klucz(punkt: str) -> tuple[int, str]:
        return int(punkt.rstrip("ab")), punkt

    punkty = sorted({*podatki_ryczalt.STAWKI_PUNKTOW, *podatki_ryczalt.ODMOWY_PUNKTOW}, key=klucz)
    return tuple(
        (
            p,
            f"pkt {p}"
            + ("" if p in podatki_ryczalt.STAWKI_PUNKTOW else " (program tego punktu nie przyjmuje)"),
        )
        for p in punkty
    )
