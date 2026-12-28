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
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from eliczydlo.vat_ue.model import GRUPA_CALL_OFF, RODZAJE_INFORMACJI, Klucz, klucz_sortowania
from eliczydlo.vat_ue.model import zmiany as roznica_stanow

_RE_OKRES = re.compile(r"(\d{4})-(\d{2})")

#: Zapowiedź w wyniku, gdy WDT bez dowodu wywozu wypadły z pliku: po dowodzie wchodzą korektą VAT-UEK za
#: okres powstania obowiązku (art. 42 ust. 12a ustawy o VAT), a nie za miesiąc, w którym dowód wpisano.
_ZAPOWIEDZ_KOREKTY_WDT = (
    "Dostawy WDT bez dowodu wywozu nie weszły do informacji za {okres}. Po wpisaniu dowodu wejdą korektą "
    "VAT-UEK za ten okres (art. 42 ust. 12a ustawy o VAT)."
)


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


def korekta_wymagana(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy złożona informacja za `okres` przestała zgadzać się z rejestrem, czyli VAT-UEK do złożenia (art. 101 ustawy o VAT).

    Porównanie to samo co w `generuj` dla VAT-UEK (BYŁO ze złożonej, JEST z rejestru), więc skrzynka nie pokazuje
    korekty, której generowanie odmówiłoby z powodu braku zmian."""
    zlozona_id = _ostatnia_zlozona(conn, okres)
    if zlozona_id is None:
        return False
    jest = vat_dane.zbierz(conn, okres)
    return bool(roznica_stanow(_pozycje_informacji(conn, zlozona_id), jest.pozycje))


def _ostrzezenie_call_off(okres: str, zmiany_co: tuple[tuple[Klucz, int, int], ...]) -> str:
    lista = ", ".join(
        f"{kraj} {nr} ({'powrót' if flaga == 2 else 'wysyłka'})" for (_grupa, kraj, nr, flaga), _byl, _jest in zmiany_co
    )
    return (
        f"Ten plik nie ma korekty pozycji call-off (grupa 4): {lista}. Złóż ją poza programem, a potem odnotuj: "
        f"`python -m eliczydlo vat-ue odnotuj-call-off --okres {okres} --potwierdzam`, w oknie i na stronie VAT-UE: "
        "„Odnotuj korektę call-off”."
    )


def _pozycje_co(pozycje: dict[Klucz, int]) -> dict[Klucz, int]:
    return {klucz: kwota for klucz, kwota in pozycje.items() if klucz[0] == GRUPA_CALL_OFF}


def _lista_pozycji(pozycje: dict[Klucz, int]) -> list[list[str | int]]:
    return [
        [klucz[1], klucz[2], klucz[3], kwota]
        for klucz, kwota in sorted(pozycje.items(), key=lambda p: klucz_sortowania(p[0]))
    ]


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
        kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
            cfg,
            conn,
            pierwszy_dzien_okresu=podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia),
            ostatni_dzien_okresu=date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]),
            data_wytworzenia=wytworzenie.date(),
        )
        podmiot = _podmiot(cfg)
        xsd_dir = cfg.sciezka("xsd")
        # Stan zapisany w wierszu informacji. VAT-UEK bez pozycji call-off niesie w nim CO ze stanu BYŁO, bo
        # korekty CO program nie złożył: następne porównanie nadal widzi zmianę CO.
        pozycje_zapisu = jest.pozycje
        ostrzezenia_co: tuple[str, ...] = ()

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
            pozycje_zlozone = _pozycje_informacji(conn, zlozona_id)
            zmiany = roznica_stanow(pozycje_zlozone, jest.pozycje)
            if not zmiany:
                raise VatUeError(
                    f"Stan za {okres} nie różni się od złożonej informacji: korekta nie ma czego składać.",
                    kod="vat_ue.brak_zmian",
                )
            zmiany_co = tuple(z for z in zmiany if z[0][0] == GRUPA_CALL_OFF)
            zmiany = tuple(z for z in zmiany if z[0][0] != GRUPA_CALL_OFF)
            if not zmiany:
                raise VatUeError(
                    f"Za {okres} zmieniły się tylko pozycje call-off (grupa 4), a ich korekty program nie tworzy. "
                    f"Złóż ją poza programem, a potem odnotuj: `python -m eliczydlo vat-ue odnotuj-call-off --okres {okres} --potwierdzam`, "
                    "w oknie i na stronie VAT-UE: „Odnotuj korektę call-off”.",
                    kod="vat_ue.call_off_korekta",
                )
            xml = vat_xml.buduj_vat_uek(
                xsd_dir=xsd_dir, okres=okres, podmiot=podmiot, kod_urzedu=kod_urzedu, zmiany=zmiany
            )
            if zmiany_co:
                ostrzezenia_co = (_ostrzezenie_call_off(okres, zmiany_co),)
            pozycje_zapisu = {
                **{klucz: kwota for klucz, kwota in jest.pozycje.items() if klucz[0] != GRUPA_CALL_OFF},
                **_pozycje_co(pozycje_zlozone),
            }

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
                for klucz, kwota in pozycje_zapisu.items()
            ],
        )
        # Plik idzie na dysk po commicie, atomowo, a wpis dziennika powstaje w tej samej transakcji co wiersz
        # (`core.plik_wyniku`): przerwany zapis nie zostawia skrótu bez pliku ani pliku bez śladu.
        zapisz_wpis_z_plikiem(
            conn,
            operacja="vat_ue_wygenerowana",
            encja="vat_ue_informacja",
            encja_id=informacja_id,
            sciezka=sciezka,
            bajty=xml,
            dane_po={"okres": okres, "rodzaj": rodzaj},
        )

    ostrzezenia = (*ostrzezenia_co, *jest.ostrzezenia)
    if jest.wykluczone:
        ostrzezenia = (_ZAPOWIEDZ_KOREKTY_WDT.format(okres=okres), *ostrzezenia)
    return WynikInformacji(
        okres=okres,
        rodzaj=rodzaj,
        sciezka_xml=sciezka,
        sha256=sha,
        stan=tuple(sorted(pozycje_zapisu.items(), key=lambda p: klucz_sortowania(p[0]))),
        zmiany=zmiany,
        ostrzezenia=ostrzezenia,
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


def odnotuj_korekte_call_off(
    conn: sqlite3.Connection,
    *,
    okres: str,
    potwierdzono: bool,
    kontekst: Kontekst,
) -> int:
    """Odnotowuje, że korektę pozycji call-off (grupa 4) złożono poza programem. Program jej nie tworzy, więc
    CO w ostatniej złożonej informacji i w niezłożonych po niej wyrównuje się do rejestru. Zwraca liczbę zmienionych
    pozycji CO."""
    sprawdz_okres(okres)
    if not potwierdzono:
        raise VatUeError(
            "Potwierdź, że korekta grupy 4 została złożona poza programem.",
            kod="vat_ue.brak_potwierdzenia",
        )
    with operacja(conn, kontekst), transakcja(conn):
        zlozona_id = _ostatnia_zlozona(conn, okres)
        if zlozona_id is None:
            raise VatUeError(
                f"Za {okres} nie ma złożonej informacji VAT-UE, do której można odnotować korektę call-off.",
                kod="vat_ue.brak_zlozonej",
            )
        co_przed = _pozycje_co(_pozycje_informacji(conn, zlozona_id))
        co_po = _pozycje_co(vat_dane.zbierz(conn, okres).pozycje)
        if co_przed == co_po:
            raise VatUeError(
                f"Pozycje call-off za {okres} są takie same jak w złożonej informacji: nie ma czego odnotowywać.",
                kod="vat_ue.brak_zmian",
            )
        # Wiersze niezłożone po złożonej informacji (np. VAT-UEK czekająca na złożenie) też mają CO zgodne z rejestrem.
        informacje = [
            w[0]
            for w in conn.execute(
                "SELECT id FROM vat_ue_informacja WHERE okres = ? AND (id = ? OR (id > ? AND zlozenie_id IS NULL)) "
                "ORDER BY id",
                (okres, zlozona_id, zlozona_id),
            ).fetchall()
        ]
        for informacja_id in informacje:
            conn.execute(
                "DELETE FROM vat_ue_informacja_pozycja WHERE informacja_id = ? AND grupa = ?",
                (informacja_id, GRUPA_CALL_OFF),
            )
            conn.executemany(
                "INSERT INTO vat_ue_informacja_pozycja (informacja_id, grupa, kraj, nr_vat, flaga, kwota) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(informacja_id, klucz[0], klucz[1], klucz[2], klucz[3], kwota) for klucz, kwota in co_po.items()],
            )
        liczba = sum(1 for klucz in set(co_przed) | set(co_po) if co_przed.get(klucz) != co_po.get(klucz))
        dziennik.zapisz(
            conn,
            "vat_ue_call_off_odnotowana",
            "vat_ue_informacja",
            dane_przed={"okres": okres, "pozycje_call_off": _lista_pozycji(co_przed)},
            dane_po={"okres": okres, "pozycje_call_off": _lista_pozycji(co_po), "zmienione_informacje": informacje},
            encja_id=zlozona_id,
        )
    return liczba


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


def _sprawdz_przed_vat_ue(conn: sqlite3.Connection, okres: str, jest: vat_dane.StanInformacji) -> None:
    """Odmowy VAT-UE, zanim cokolwiek zostanie policzone albo zapisane."""
    if zlozona(conn, okres):
        raise VatUeError(
            f"Informacja VAT-UE za {okres} jest już złożona. Zmiany idą korektą "
            "VAT-UEK (`vat-ue generuj --rodzaj VAT-UEK`), nie drugą VAT-UE. Gdy urząd odrzucił złożenie, "
            "oznacz je: `zlozenia status --id <id z zlozenia lista> --status odrzucone`.",
            kod="vat_ue.juz_zlozona",
        )
    if not jest.pozycje:
        if jest.wykluczone:
            raise VatUeError(
                f"Za {okres} nie ma pozycji VAT-UE poza WDT bez dowodu wywozu, więc plik nie ma czego zawierać. "
                "Wpisz dowód wywozu tych dostaw:\n- "
                + "\n- ".join(jest.wykluczone),
                kod="vat_ue.wdt_bez_dowodu",
            )
        raise VatUeError(
            f"Za {okres} nie ma pozycji do informacji VAT-UE: informacja nie powstaje."
            + "".join(f"\n- {uwaga}" for uwaga in jest.ostrzezenia),
            kod="vat_ue.brak_transakcji",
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
    """Ostatnia informacja za okres, której złożenie nie jest oznaczone jako odrzucone: to ona jest stanem BYŁO.

    Odrzucone złożenie (`zlozenia status --status odrzucone`) nie jest złożeniem: nie blokuje VAT-UE i nie wchodzi
    do BYŁO, tak jak w `zlozono_warunkiem` dla pozostałych rejestrów."""
    wiersz = conn.execute(
        "SELECT i.id FROM vat_ue_informacja AS i JOIN zlozenie AS z ON z.id = i.zlozenie_id "
        "WHERE i.okres = ? AND z.status <> 'odrzucone' ORDER BY i.id DESC LIMIT 1",
        (okres,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def _liczba_informacji(conn: sqlite3.Connection, okres: str) -> int:
    liczba: int = conn.execute(
        "SELECT COUNT(*) FROM vat_ue_informacja WHERE okres = ?", (okres,)
    ).fetchone()[0]
    return liczba


def _pozycje_informacji(conn: sqlite3.Connection, informacja_id: int) -> dict[Klucz, int]:
    # Pozycja call-off w zapisanej informacji niesie obecność, a nie liczbę wysyłek: zapis sprzed tej zasady
    # z liczbą większą od 1 odpowiada temu, co poszło do urzędu, więc czyta się go jako 1.
    return {
        (w[0], w[1], w[2], w[3]): min(w[4], 1) if w[0] == GRUPA_CALL_OFF else w[4]
        for w in conn.execute(
            "SELECT grupa, kraj, nr_vat, flaga, kwota FROM vat_ue_informacja_pozycja "
            "WHERE informacja_id = ?",
            (informacja_id,),
        ).fetchall()
    }
