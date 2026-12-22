"""Informacje VAT-UE i VAT-UEK — warstwa usług (CLI, okno i strona wołają
TĘ SAMĄ funkcję przez `klienci.polecenia`).

Przebieg:
  * `generuj` liczy stan z rejestru (`vat_ue.dane`), buduje XML, waliduje go
    wobec XSD, zapisuje plik i w TEJ SAMEJ transakcji wpis informacji z PEŁNYM
    stanem. Plik i wpis opisują ten sam snapshot rejestru.
  * `odnotuj` przyjmuje skrót pliku z wydruku i odnotowuje złożenie w rejestrze
    `zlozenie` (kanał `inny`, zrodlo `recznie`: złożył człowiek w e-formularzu).
    Złożona informacja staje się stanem BYŁO dla korekty tego okresu.
  * VAT-UEK liczy zmiany względem stanu ZŁOŻONEGO, nie względem tego, co
    program kiedyś wygenerował.

Nie wysyła niczego: VAT-UE nie idzie przez bramkę JPK ani e-Deklaracje (patrz
WYNIK-vat-ue.md, kanał).
"""

from __future__ import annotations

import calendar
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from eliczydlo.bledy import VatUeError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from eliczydlo.vat_ue.model import RODZAJE_INFORMACJI, Klucz, klucz_sortowania
from eliczydlo.vat_ue.model import zmiany as roznica_stanow

_RE_OKRES = re.compile(r"(\d{4})-(\d{2})")


@dataclass(frozen=True)
class WynikInformacji:
    okres: str
    rodzaj: str
    sciezka_xml: Path
    sha256: str
    #: Pełny stan wysłany do pliku (VAT-UE) albo stan po korekcie (VAT-UEK).
    stan: tuple[tuple[Klucz, int], ...]
    #: Dla VAT-UEK: (klucz, BYŁO, JEST). Puste dla VAT-UE.
    zmiany: tuple[tuple[Klucz, int, int], ...]
    ostrzezenia: tuple[str, ...]


@dataclass(frozen=True)
class WpisInformacji:
    id: int
    okres: str
    rodzaj: str
    sciezka_xml: str
    sha256: str
    zlozono: bool


def sprawdz_okres(okres: str) -> None:
    m = _RE_OKRES.fullmatch(okres or "")
    if m is None or not 1 <= int(m.group(2)) <= 12:
        raise VatUeError(
            f"Okres {okres!r} ma zły kształt. Podaj rok i miesiąc jako RRRR-MM, np. 2026-09.",
            kod="vat_ue.zly_okres",
        )


def informacja_wymagana(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` są WDT albo usługi art. 28b na rzecz podatnika UE, także wykluczone bez dowodu wywozu."""
    jest = vat_dane.zbierz(conn, okres)
    return bool(jest.pozycje or jest.wykluczone)


def zlozona(conn: sqlite3.Connection, okres: str) -> bool:
    return _ostatnia_zlozona(conn, okres) is not None


def generuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    rodzaj: str,
    *,
    kontekst: Kontekst,
    data_wytworzenia: datetime | None = None,
) -> WynikInformacji:
    sprawdz_okres(okres)
    if rodzaj not in RODZAJE_INFORMACJI:
        raise VatUeError(f"Nieznany rodzaj informacji {rodzaj!r}: VAT-UE albo VAT-UEK.", kod="vat_ue.rodzaj")
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    wytworzenie = data_wytworzenia or datetime.now()

    with operacja(conn, kontekst), transakcja(conn):
        jest = vat_dane.zbierz(conn, okres)
        if rodzaj == "VAT-UE":
            _sprawdz_przed_vat_ue(conn, okres, jest)
        else:
            _sprawdz_wykluczone(okres, jest)
        kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
            cfg,
            conn,
            pierwszy_dzien_okresu=podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia),
            ostatni_dzien_okresu=date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]),
            data_wytworzenia=wytworzenie.date(),
        )
        podmiot = _podmiot(cfg)
        xsd_dir = cfg.sciezka("xsd")

        if rodzaj == "VAT-UE":
            xml = vat_xml.buduj_vat_ue(
                xsd_dir=xsd_dir, okres=okres, podmiot=podmiot, kod_urzedu=kod_urzedu, pozycje=jest.pozycje
            )
            zmiany: tuple[tuple[Klucz, int, int], ...] = ()
        else:
            # Korekta VAT-UEK to korekta deklaracji: w czasie kontroli albo postępowania jest
            # bezskuteczna (art. 81b § 1 pkt 1 i § 2 OP), więc odmowa przed zbudowaniem pliku.
            podatki_postepowania.sprawdz_korekty(
                conn,
                deklaracja="VAT-UEK",
                okres_od=okres,
                okres_do=okres,
                cel_zlozenia=2,
                na_dzien=wytworzenie.date(),
            )
            zlozona_id = _ostatnia_zlozona(conn, okres)
            if zlozona_id is None:
                raise VatUeError(
                    f"Brak złożonej informacji VAT-UE za {okres}. Korekta VAT-UEK wymaga "
                    "stanu BYŁO z tego, co złożono; program nie zgaduje go z rejestru.",
                    kod="vat_ue.brak_zlozonej",
                )
            zmiany = roznica_stanow(_pozycje_informacji(conn, zlozona_id), jest.pozycje)
            if not zmiany:
                raise VatUeError(
                    f"Stan za {okres} nie różni się od złożonej informacji: korekta nie ma czego składać.",
                    kod="vat_ue.brak_zmian",
                )
            xml = vat_xml.buduj_vat_uek(
                xsd_dir=xsd_dir, okres=okres, podmiot=podmiot, kod_urzedu=kod_urzedu, zmiany=zmiany
            )

        sha = hashlib.sha256(xml).hexdigest()
        nr = _liczba_informacji(conn, okres) + 1
        katalog = cfg.sciezka("biezace") / str(rok) / "vat-ue"
        sciezka = katalog / f"{rodzaj}_{okres}_{nr:02d}.xml"
        cur = conn.execute(
            "INSERT INTO vat_ue_informacja (okres, rodzaj, sciezka_xml, sha256) VALUES (?, ?, ?, ?)",
            (okres, rodzaj, str(sciezka), sha),
        )
        informacja_id = wymagany_lastrowid(cur)
        conn.executemany(
            "INSERT INTO vat_ue_informacja_pozycja (informacja_id, grupa, kraj, nr_vat, flaga, kwota) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (informacja_id, klucz[0], klucz[1], klucz[2], klucz[3], kwota)
                for klucz, kwota in jest.pozycje.items()
            ],
        )

        def zapisz_plik() -> None:
            katalog.mkdir(parents=True, exist_ok=True)
            sciezka.write_bytes(xml)

        po_zatwierdzeniu(conn, zapisz_plik)

    return WynikInformacji(
        okres=okres,
        rodzaj=rodzaj,
        sciezka_xml=sciezka,
        sha256=sha,
        stan=tuple(sorted(jest.pozycje.items(), key=lambda p: klucz_sortowania(p[0]))),
        zmiany=zmiany,
        ostrzezenia=jest.ostrzezenia,
    )


def odnotuj(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    sha256: str,
    zlozono: str,
    identyfikator: str | None = None,
) -> int:
    """Odnotowuje złożenie wygenerowanej informacji o skrócie `sha256`.

    Skrót to dowód, który człowiek widział na wydruku. Plik na dysku o innym
    skrócie to odmowa (`zlozenia.plik_zlozony_zmieniony`). Zwraca id wpisu
    w `zlozenie`."""
    sprawdz_okres(okres)
    skrot = sha256.lower()
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, rodzaj, sciezka_xml FROM vat_ue_informacja "
            "WHERE okres = ? AND sha256 = ? AND zlozenie_id IS NULL ORDER BY id DESC LIMIT 1",
            (okres, skrot),
        ).fetchone()
        if wiersz is None:
            raise VatUeError(
                f"Nie ma wygenerowanej, niezłożonej informacji za {okres} o skrócie {skrot}. "
                "Odnotować można wyłącznie plik wygenerowany przez program.",
                kod="vat_ue.brak_informacji",
            )
        informacja_id, rodzaj, sciezka = wiersz
        zlozenie_id = uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="inny",
            rodzaj=rodzaj,
            zlozono=zlozono,
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
            plik_zlozony=Path(sciezka),
            oczekiwany_sha256=skrot,
        )
        conn.execute(
            "UPDATE vat_ue_informacja SET zlozenie_id = ? WHERE id = ?",
            (zlozenie_id, informacja_id),
        )
    return zlozenie_id


def stan(conn: sqlite3.Connection, okres: str) -> tuple[WpisInformacji, ...]:
    """Wygenerowane informacje za okres, od najstarszej. Czyta bez zmian."""
    sprawdz_okres(okres)
    wiersze = conn.execute(
        "SELECT id, okres, rodzaj, sciezka_xml, sha256, zlozenie_id FROM vat_ue_informacja "
        "WHERE okres = ? ORDER BY id",
        (okres,),
    ).fetchall()
    return tuple(
        WpisInformacji(
            id=w[0], okres=w[1], rodzaj=w[2], sciezka_xml=w[3], sha256=w[4], zlozono=w[5] is not None
        )
        for w in wiersze
    )


def ustaw_posrednika(
    conn: sqlite3.Connection, *, kontekst: Kontekst, faktura_id: int, posrednik: bool
) -> None:
    """Oznacza fakturę WDT jako dostawę pośrednika w uproszczonej procedurze
    trójstronnej (P_Dd=2). Flaga dotyczy wyłącznie WDT z numerem VAT UE
    nabywcy; na innej fakturze to odmowa, nie cicha zmiana.

    Flaga jest też w XML (`P_23`, adnotacje art. 136), więc po zapisaniu XML
    nie zmienia się jej wartości: taka zmiana rozjechałaby rejestr VAT UE z
    dokumentem, a poprawia się ją korektą."""
    with operacja(conn, kontekst), transakcja(conn):
        faktura = conn.execute(
            "SELECT numer, nabywca_rodzaj_id, sciezka_xml, vat_ue_posrednik "
            "FROM faktura_sprzedazy WHERE id = ?",
            (faktura_id,),
        ).fetchone()
        if faktura is None:
            raise VatUeError(f"Brak faktury sprzedaży id={faktura_id}.", kod="vat_ue.faktura_nieznana")
        if faktura[2] is not None and bool(faktura[3]) != posrednik:
            raise VatUeError(
                f"Faktura {faktura[0]} ma zapisany XML, a P_23 w nim jest już ustawione: flagi "
                "pośrednika nie zmienia się po wystawieniu.",
                kod="vat_ue.posrednik_po_wystawieniu",
            )
        if posrednik:
            ma_wdt = conn.execute(
                "SELECT 1 FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? AND stawka_vat = '0 WDT' LIMIT 1",
                (faktura_id,),
            ).fetchone()
            if ma_wdt is None or faktura[1] != "vat_ue":
                raise VatUeError(
                    f"Faktura {faktura[0]} nie jest WDT z numerem VAT UE nabywcy: flaga pośrednika "
                    "dotyczy wyłącznie takiej dostawy (art. 136 ust. 1-2 ustawy o VAT).",
                    kod="vat_ue.posrednik_nie_wdt",
                )
        conn.execute(
            "UPDATE faktura_sprzedazy SET vat_ue_posrednik = ? WHERE id = ?",
            (1 if posrednik else 0, faktura_id),
        )


def _sprawdz_przed_vat_ue(conn: sqlite3.Connection, okres: str, jest: vat_dane.StanInformacji) -> None:
    """Odmowy VAT-UE, zanim cokolwiek zostanie policzone albo zapisane."""
    if zlozona(conn, okres):
        raise VatUeError(
            f"Informacja VAT-UE za {okres} jest już złożona. Zmiany idą korektą "
            "VAT-UEK (`vat-ue generuj --rodzaj VAT-UEK`), nie drugą VAT-UE.",
            kod="vat_ue.juz_zlozona",
        )
    _sprawdz_wykluczone(okres, jest)
    if not jest.pozycje:
        raise VatUeError(
            f"Za {okres} nie ma WDT ani usług art. 28b na rzecz podatnika UE: "
            "informacja VAT-UE nie powstaje.",
            kod="vat_ue.brak_transakcji",
        )


def _sprawdz_wykluczone(okres: str, jest: vat_dane.StanInformacji) -> None:
    """Odmowa, gdy WDT wypadła z informacji bez dowodu wywozu: plik bez niej byłby zły, a komunikat nie może
    mówić, że za okres nie ma transakcji, skoro jest. Lista podaje każdą dostawę z kwotą i powodem."""
    if jest.wykluczone:
        raise VatUeError(
            f"Za {okres} informacja VAT-UE nie powstaje, dopóki te dostawy nie mają dowodu wywozu albo "
            "nie są poprawione na krajowe:\n- " + "\n- ".join(jest.wykluczone),
            kod="vat_ue.wdt_bez_dowodu",
        )


def _podmiot(cfg: Konfiguracja) -> vat_xml.Podmiot:
    if cfg.forma_prawna == "jdg":
        return vat_xml.Podmiot(
            nip=cfg.firma_nip,
            imie=cfg.podatnik_imie,
            nazwisko=cfg.podatnik_nazwisko,
            data_urodzenia=cfg.podatnik_data_urodzenia,
        )
    return vat_xml.Podmiot(nip=cfg.firma_nip, pelna_nazwa=cfg.firma_nazwa)


def _ostatnia_zlozona(conn: sqlite3.Connection, okres: str) -> int | None:
    wiersz = conn.execute(
        "SELECT id FROM vat_ue_informacja WHERE okres = ? AND zlozenie_id IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (okres,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def _liczba_informacji(conn: sqlite3.Connection, okres: str) -> int:
    liczba: int = conn.execute(
        "SELECT COUNT(*) FROM vat_ue_informacja WHERE okres = ?", (okres,)
    ).fetchone()[0]
    return liczba


def _pozycje_informacji(conn: sqlite3.Connection, informacja_id: int) -> dict[Klucz, int]:
    return {
        (w[0], w[1], w[2], w[3]): w[4]
        for w in conn.execute(
            "SELECT grupa, kraj, nr_vat, flaga, kwota FROM vat_ue_informacja_pozycja "
            "WHERE informacja_id = ?",
            (informacja_id,),
        ).fetchall()
    }
