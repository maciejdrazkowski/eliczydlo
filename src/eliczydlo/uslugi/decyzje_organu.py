"""Decyzje organu o ratach i odroczeniu płatności.

Podstawy: art. 67a § 1 pkt 1 i 2 ustawy Ordynacja podatkowa (podatek i zaległość z odsetkami)
oraz art. 29 ust. 1 ustawy o systemie ubezpieczeń społecznych (składki; tam ulga zapada
w formie umowy, ust. 1a, a nie decyzji).

Program nie układa harmonogramu. Raty są takie, jak wpisano je z dokumentu: numer, termin
i kwota. Program liczy tylko termin po przesunięciu na dzień roboczy (art. 12 § 5 OP)
i stan rat (zapłacono, pozostało). Dokument nie wpływa na zobowiązanie, z którego wynika:
zmienia tylko to, co zaległości pokazują o tym zobowiązaniu.

Wpłaty rat są w osobnej tabeli, nie w `wplata`. Rata ma inny termin i kwotę niż
zobowiązanie za okres, więc zapis w `wplata` zmieniłby stan zaliczek i VAT.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.rozliczenie import skladki_spoleczne_jdg_poza_dra as skladki_jdg_poza_dra

__all__ = [
    "NAZWY_ZOBOWIAZAN",
    "DecyzjaOrganu",
    "PodgladRat",
    "Rata",
    "WierszPodgladuRaty",
    "dodaj",
    "podglad_rat",
    "rozbij_rate",
    "lista",
    "usun",
    "zaplac",
]

#: Zobowiązania, których dotyczy dokument. Klucze zapisane w CHECK migracji 0230 i 0506.
NAZWY_ZOBOWIAZAN: dict[str, str] = {
    "vat": "VAT",
    "zaliczka-pit": "Zaliczka PIT",
    "zaliczka-cit": "Zaliczka CIT",
    "skladka-zdrowotna": "Składka zdrowotna",
    "zus-dra": "ZUS DRA",
    "doplata-zeznania": "Dopłata z zeznania",
}

#: Rodzaj ulgi wybiera podstawę. Składki idą zawsze na ustawie o SUS, a podatki na Ordynacji.
PODSTAWY: dict[str, str] = {
    "podatek": "art. 67a § 1 pkt 1 OP",
    "zaleglosc": "art. 67a § 1 pkt 2 OP",
    "skladka": "art. 29 ust. 1 SUS",
}

_SKLADKOWE = frozenset({"skladka-zdrowotna", "zus-dra"})
_DATA = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Rata:
    nr: int
    #: Termin wpisany z dokumentu.
    termin_podany: date
    #: Termin po przesunięciu na dzień roboczy (art. 12 § 5 OP).
    termin: date
    kwota: Decimal
    zaplacono: Decimal

    @property
    def pozostalo(self) -> Decimal:
        return self.kwota - self.zaplacono

    @property
    def oplacona(self) -> bool:
        return self.pozostalo <= 0


@dataclass(frozen=True)
class DecyzjaOrganu:
    id: int
    zobowiazanie: str
    okres: str
    rodzaj: str
    podstawa: str
    data_decyzji: date
    doreczono: date | None
    kwota: Decimal
    oplata_prolongacyjna: Decimal | None
    uwagi: str | None
    raty: tuple[Rata, ...]


@dataclass(frozen=True)
class WierszPodgladuRaty:
    nr: int
    termin_podany: date
    termin: date
    kwota_tekst: str


@dataclass(frozen=True)
class PodgladRat:
    wiersze: tuple[WierszPodgladuRaty, ...]
    suma_tekst: str
    #: Kwota dokumentu minus suma rat; zero, gdy raty są zgodne z dokumentem.
    roznica_tekst: str
    zgodne: bool


def _data(tekst: str, pole: str) -> date:
    if not _DATA.fullmatch(tekst.strip()):
        raise NieprawidloweDaneError(
            f"{pole}: podaj datę w postaci RRRR-MM-DD, jest „{tekst}”.",
            kod="decyzja.data",
        )
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"{pole}: „{tekst}” nie jest istniejącą datą.", kod="decyzja.data"
        ) from blad


def _kwota(tekst: str, pole: str) -> Decimal:
    wartosc = parsuj_kwote(tekst)
    if wartosc <= 0:
        raise NieprawidloweDaneError(f"{pole}: kwota musi być dodatnia.", kod="decyzja.kwota")
    return wartosc


def _sprawdz_okres(zobowiazanie: str, okres: str) -> None:
    if zobowiazanie == "doplata-zeznania":
        # Dopłata z zeznania idzie za rok, bez miesiąca (`wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA`).
        if not re.fullmatch(r"\d{4}", okres):
            raise NieprawidloweDaneError(
                f"Dopłata z zeznania ma okres w postaci RRRR, jest „{okres}”.",
                kod="decyzja.okres",
            )
        return
    wplaty.sprawdz_okres(okres)


def rozbij_rate(wpisy: Sequence[str]) -> list[tuple[str, str]]:
    """Raty z dokumentu, każda jako `RRRR-MM-DD:kwota` (CLI `--rata`, okno i strona). Wpis bez
    dwukropka albo z pustą częścią to odmowa: program nie zgaduje, którą część wpisano."""
    wynik: list[tuple[str, str]] = []
    for wpis in wpisy:
        termin, _, kwota = wpis.partition(":")
        if not termin.strip() or not kwota.strip():
            raise NieprawidloweDaneError(
                f"rata „{wpis}” ma postać TERMIN:KWOTA, np. 2027-03-20:2000.", kod="decyzja.rata_postac"
            )
        wynik.append((termin.strip(), kwota.strip()))
    return wynik


def _rozpisz_raty(raty: Sequence[tuple[str, str]]) -> list[tuple[date, date, Decimal]]:
    """Raty jako (termin podany, termin po przesunięciu na dzień roboczy, kwota). Terminy muszą rosnąć."""
    if not raty:
        raise NieprawidloweDaneError("Dokument bez rat nie jest rozłożeniem na raty.", kod="decyzja.raty")
    wiersze: list[tuple[date, date, Decimal]] = []
    for termin_tekst, kwota_raty in raty:
        termin_podany = _data(termin_tekst, "termin raty")
        if wiersze and termin_podany <= wiersze[-1][0]:
            raise NieprawidloweDaneError(
                f"Terminy rat muszą rosnąć: {termin_podany:%d.%m.%Y} nie jest po "
                f"{wiersze[-1][0]:%d.%m.%Y}.",
                kod="decyzja.raty",
            )
        wiersze.append(
            (termin_podany, przesun_na_dzien_roboczy(termin_podany), _kwota(kwota_raty, "kwota raty"))
        )
    return wiersze


def podglad_rat(*, kwota: str, raty: Sequence[tuple[str, str]]) -> PodgladRat:
    """Pokazuje raty przed zapisem dokumentu: te same reguły co `dodaj` (terminy, przesunięcie na dzień roboczy,
    suma równa kwocie dokumentu). Nic nie zapisuje i niczego nie dopisuje do rat."""
    kwota_dok = _kwota(kwota, "kwota dokumentu")
    wiersze = _rozpisz_raty(raty)
    suma = sum((kwota_raty for _, _, kwota_raty in wiersze), Decimal("0"))
    roznica = kwota_dok - suma
    return PodgladRat(
        wiersze=tuple(
            WierszPodgladuRaty(nr=nr, termin_podany=podany, termin=efektywny, kwota_tekst=formatuj_kwote(kwota_raty))
            for nr, (podany, efektywny, kwota_raty) in enumerate(wiersze, start=1)
        ),
        suma_tekst=formatuj_kwote(suma),
        roznica_tekst=formatuj_kwote(roznica),
        zgodne=roznica == 0,
    )


def dodaj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zobowiazanie: str,
    okres: str,
    rodzaj: str,
    data_decyzji: str,
    doreczono: str | None,
    kwota: str,
    raty: Sequence[tuple[str, str]],
    oplata_prolongacyjna: str | None = None,
    uwagi: str | None = None,
) -> int:
    """Zapisuje dokument z ratami. Odmawia, gdy raty nie dają kwoty dokumentu: program
    nie dopisuje reszty ani nie zgaduje brakującej raty."""
    if zobowiazanie not in NAZWY_ZOBOWIAZAN:
        raise NieprawidloweDaneError(
            "Nieznane zobowiązanie. Dopuszczalne: " + ", ".join(NAZWY_ZOBOWIAZAN) + ".",
            kod="decyzja.zobowiazanie",
        )
    if rodzaj not in PODSTAWY:
        raise NieprawidloweDaneError(
            "Nieznany rodzaj ulgi. Dopuszczalne: " + ", ".join(PODSTAWY) + ".",
            kod="decyzja.rodzaj",
        )
    if (zobowiazanie in _SKLADKOWE) != (rodzaj == "skladka"):
        raise NieprawidloweDaneError(
            "Składki (skladka-zdrowotna, zus-dra) idą z rodzajem „skladka” (art. 29 ust. 1 SUS), "
            "podatki z „podatek” albo „zaleglosc” (art. 67a § 1 OP).",
            kod="decyzja.rodzaj",
        )
    _sprawdz_okres(zobowiazanie, okres)
    if zobowiazanie == "zaliczka-cit":
        okres_obrotowy = ksiegi_model.okres_dla_daty(conn, date(int(okres[:4]), int(okres[5:7]), 1))
        if okres_obrotowy is None:
            # Bez okresu obrotowego nie wiadomo, do kiedy liczyć odsetki od rat (CIT-8 z końca okresu). Zgadywać nie wolno.
            raise NieprawidloweDaneError(
                f"Miesiąc {okres} nie należy do żadnego okresu obrotowego, więc nie wiadomo, do kiedy liczyć odsetki "
                "od rat zaliczki CIT.\nCO ZROBIĆ: otwórz okres obejmujący ten miesiąc (`ksiegi okres`), potem wpisz decyzję.",
                kod="decyzja.okres_bez_okresu",
            )
        # Częstotliwość zaliczek z kartoteki decyduje o terminie raty kwartalnej. Bez kartoteki lista zaległości
        # nie mogłaby policzyć tej decyzji, więc odmowa idzie tu, przed zapisem.
        if podatki_cit.profil_lub_brak(conn, okres_obrotowy.data_do) is None:
            raise NieprawidloweDaneError(
                f"Na koniec okresu {okres_obrotowy.data_do.isoformat()} nie ma kartoteki CIT spółki, a od niej zależy "
                "częstotliwość zaliczek i termin raty.\nCO ZROBIĆ: zapisz kartotekę poleceniem `cit profil ustal`, "
                "potem wpisz decyzję.",
                kod="decyzja.brak_kartoteki_cit",
            )
    data_dok = _data(data_decyzji, "data decyzji")
    data_dor = None if not doreczono else _data(doreczono, "data doręczenia")
    kwota_dok = _kwota(kwota, "kwota dokumentu")
    oplata = None if not oplata_prolongacyjna else _kwota(oplata_prolongacyjna, "opłata prolongacyjna")
    wiersze = _rozpisz_raty(raty)
    suma = sum((kwota for _, _, kwota in wiersze), Decimal("0"))
    if suma != kwota_dok:
        raise NieprawidloweDaneError(
            f"Raty dają {formatuj_kwote(suma)} zł, a dokument {formatuj_kwote(kwota_dok)} zł. "
            "Popraw raty albo kwotę z dokumentu; program nie dopisuje reszty.",
            kod="decyzja.suma_rat",
        )

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, podstawa, data_decyzji, "
            "doreczono, kwota, oplata_prolongacyjna, uwagi) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zobowiazanie,
                okres,
                rodzaj,
                PODSTAWY[rodzaj],
                data_dok.isoformat(),
                None if data_dor is None else data_dor.isoformat(),
                str(kwota_dok),
                None if oplata is None else str(oplata),
                (uwagi or "").strip() or None,
            ),
        )
        id_nowy = wymagany_lastrowid(cur)
        for nr, (podany, efektywny, kwota_wiersza) in enumerate(wiersze, start=1):
            conn.execute(
                "INSERT INTO decyzja_organu_rata (decyzja_id, nr, termin_podany, termin, kwota) "
                "VALUES (?, ?, ?, ?, ?)",
                (id_nowy, nr, podany.isoformat(), efektywny.isoformat(), str(kwota_wiersza)),
            )
        dziennik.zapisz(
            conn,
            operacja="decyzja_organu_dodana",
            encja="decyzja_organu",
            encja_id=id_nowy,
            dane_po={
                "zobowiazanie": zobowiazanie,
                "okres": okres,
                "podstawa": PODSTAWY[rodzaj],
                "data_decyzji": data_dok.isoformat(),
                "kwota": str(kwota_dok),
                "raty": len(wiersze),
            },
        )
    return id_nowy


def _wczytaj(conn: sqlite3.Connection, where: str, parametry: tuple[object, ...]) -> tuple[DecyzjaOrganu, ...]:
    wiersze = conn.execute(
        "SELECT id, zobowiazanie, okres, rodzaj, podstawa, data_decyzji, doreczono, kwota, "
        f"oplata_prolongacyjna, uwagi FROM decyzja_organu {where} ORDER BY data_decyzji, id",
        parametry,
    ).fetchall()
    wynik: list[DecyzjaOrganu] = []
    for w in wiersze:
        raty_wiersze = conn.execute(
            "SELECT id, nr, termin_podany, termin, kwota FROM decyzja_organu_rata "
            "WHERE decyzja_id = ? ORDER BY nr",
            (w[0],),
        ).fetchall()
        raty: list[Rata] = []
        for rata_id, nr, podany, efektywny, kwota_raty in raty_wiersze:
            zaplacono = sum(
                (
                    Decimal(kwota)
                    for (kwota,) in conn.execute(
                        "SELECT kwota FROM decyzja_organu_wplata WHERE rata_id = ?", (rata_id,)
                    ).fetchall()
                ),
                Decimal("0"),
            )
            raty.append(
                Rata(
                    nr=nr,
                    termin_podany=date.fromisoformat(podany),
                    termin=date.fromisoformat(efektywny),
                    kwota=Decimal(kwota_raty),
                    zaplacono=zaplacono,
                )
            )
        wynik.append(
            DecyzjaOrganu(
                id=w[0],
                zobowiazanie=w[1],
                okres=w[2],
                rodzaj=next(k for k, v in PODSTAWY.items() if v == w[4]),
                podstawa=w[4],
                data_decyzji=date.fromisoformat(w[5]),
                doreczono=None if w[6] is None else date.fromisoformat(w[6]),
                kwota=Decimal(w[7]),
                oplata_prolongacyjna=None if w[8] is None else Decimal(w[8]),
                uwagi=w[9],
                raty=tuple(raty),
            )
        )
    return tuple(wynik)


def lista(conn: sqlite3.Connection) -> tuple[DecyzjaOrganu, ...]:
    return _wczytaj(conn, "", ())


def usun(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, decyzja_id: int
) -> None:
    """Usuwa dokument wpisany błędnie. Stan przed usunięciem (z ratami i wpłatami) idzie do
    dziennika, więc wpłaty nie znikają bez śladu."""
    wynik = _wczytaj(conn, "WHERE id = ?", (decyzja_id,))
    if not wynik:
        raise NieprawidloweDaneError(f"Nie ma decyzji organu nr {decyzja_id}.", kod="decyzja.brak")
    decyzja = wynik[0]
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="decyzja_organu_usunieta",
            encja="decyzja_organu",
            encja_id=decyzja_id,
            dane_przed={
                "zobowiazanie": decyzja.zobowiazanie,
                "okres": decyzja.okres,
                "kwota": str(decyzja.kwota),
                "raty": [
                    {"nr": r.nr, "termin": r.termin.isoformat(), "kwota": str(r.kwota), "zaplacono": str(r.zaplacono)}
                    for r in decyzja.raty
                ],
            },
        )
        conn.execute("DELETE FROM decyzja_organu WHERE id = ?", (decyzja_id,))


def zaplac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    decyzja_id: int,
    rata_nr: int,
    data_wplaty: str,
    kwota: str,
) -> str:
    """Rejestruje wpłatę jednej raty i zapisuje ją w rejestrze wpłat, z wiązaniem `wplata_id`, żeby zaległość nie
    odejmowała jej drugi raz. Zwraca zdanie dla użytkownika: rata jest już zapisana, więc nie dopisuje się jej ręcznie.
    Ponad kwotę raty program nie przyjmuje: nadpłaty raty nie ma w dokumencie, więc nie wie, dokąd ją zaliczyć."""
    wynik = _wczytaj(conn, "WHERE id = ?", (decyzja_id,))
    if not wynik:
        raise NieprawidloweDaneError(f"Nie ma decyzji organu nr {decyzja_id}.", kod="decyzja.brak")
    decyzja = wynik[0]
    rata = next((r for r in decyzja.raty if r.nr == rata_nr), None)
    if rata is None:
        raise NieprawidloweDaneError(
            f"Decyzja nr {decyzja_id} nie ma raty nr {rata_nr}.", kod="decyzja.brak_raty"
        )
    dzien = _data(data_wplaty, "data wpłaty")
    kwota_wplaty = _kwota(kwota, "kwota wpłaty")
    if kwota_wplaty > rata.pozostalo:
        raise NieprawidloweDaneError(
            f"Rata nr {rata_nr} ma pozostało {formatuj_kwote(rata.pozostalo)} zł; "
            f"wpłata {formatuj_kwote(kwota_wplaty)} zł przekracza ją.",
            kod="decyzja.nadplata_raty",
        )
    rata_id = conn.execute(
        "SELECT id FROM decyzja_organu_rata WHERE decyzja_id = ? AND nr = ?",
        (decyzja_id, rata_nr),
    ).fetchone()[0]
    with operacja(conn, kontekst), transakcja(conn):
        zobowiazanie = decyzja.zobowiazanie
        rodzaj, okres = _rodzaj_i_okres_raty(cfg, conn, zobowiazanie, decyzja.okres, dzien)
        zdanie = ""
        if rodzaj == wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
            from eliczydlo.uslugi import place as uslugi_place  # noqa: PLC0415

            wynik_platnika = uslugi_place.zaplac_skladki_platnika(
                cfg, conn, kontekst=kontekst, okres=okres, data_tekst=dzien.isoformat(),
                kwota_tekst=str(kwota_wplaty),
                uwagi=f"rata nr {rata_nr} decyzji nr {decyzja_id}",
            )
            wplata_id = wynik_platnika.wplata_id
            zdanie = wynik_platnika.komunikat
        else:
            from eliczydlo.uslugi import podatki as uslugi_podatki  # noqa: PLC0415

            wplata_id = uslugi_podatki.zapisz_wplate(
                cfg, conn, kontekst=kontekst, rodzaj=rodzaj, data_tekst=dzien.isoformat(), okres=okres,
                kwota_tekst=str(kwota_wplaty), uwagi=f"rata nr {rata_nr} decyzji nr {decyzja_id}",
            )
        cur = conn.execute(
            "INSERT INTO decyzja_organu_wplata (rata_id, data_wplaty, kwota, wplata_id) VALUES (?, ?, ?, ?)",
            (rata_id, dzien.isoformat(), str(kwota_wplaty), wplata_id),
        )
        dziennik.zapisz(
            conn,
            operacja="decyzja_organu_rata_zaplacona",
            encja="decyzja_organu_wplata",
            encja_id=wymagany_lastrowid(cur),
            dane_po={
                "decyzja_id": decyzja_id,
                "rata_nr": rata_nr,
                "data_wplaty": dzien.isoformat(),
                "kwota": str(kwota_wplaty),
                "wplata_id": wplata_id,
            },
        )
    if not zdanie:
        zdanie = (
            f"Zapisano wpłatę {formatuj_kwote(kwota_wplaty)} zł na ratę {rata_nr} decyzji nr {decyzja_id} "
            "w rejestrze wpłat; nie dopisuj jej ręcznie."
        )
    return zdanie


def _rodzaj_i_okres_raty(
    cfg: Konfiguracja, conn: sqlite3.Connection, zobowiazanie: str, okres: str, dzien: date
) -> tuple[str, str]:
    """Rodzaj wpłaty i okres, w którym rata trafia do rejestru, według zobowiązania decyzji. Dopłata z zeznania ma
    okres roczny `RRRR-12`, jak jej pozycja w zaleganiu."""
    if zobowiazanie == "vat":
        return wplaty.RODZAJ_VAT, okres
    if zobowiazanie == "zaliczka-pit":
        if podatki_profil.forma_ryczalt_dnia(conn, date(int(okres[:4]), int(okres[5:7]), 1)):
            return wplaty.RODZAJ_ZALICZKA_RYCZALTU, okres
        return wplaty.RODZAJ_ZALICZKA_PIT, okres
    if zobowiazanie == "skladka-zdrowotna":
        return wplaty.RODZAJ_SKLADKA_ZDROWOTNA, okres
    if zobowiazanie == "zus-dra":
        if skladki_jdg_poza_dra(cfg, conn, okres):
            return wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, okres
        return wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, okres
    if zobowiazanie == "doplata-zeznania":
        return wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA, f"{okres[:4]}-12"
    raise NieprawidloweDaneError(f"Nieznane zobowiązanie decyzji: {zobowiazanie}.", kod="decyzja.zobowiazanie")
