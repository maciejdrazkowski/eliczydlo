"""Rachunek VAT: wnioski o przekazanie środków (art. 108b ustawy o VAT) i zapłaty podatku z rachunku
VAT przed terminem (art. 108d). Zapis idzie przez `operacja`, więc okno, strona i CLI wołają tę samą funkcję.

Wniosek i postanowienie są w jednej tabeli: wpis bez postanowienia to wniosek otwarty, a skrzynka
pilnuje terminu z art. 108b ust. 3 (`otwarte_wnioski`). Obniżenie zapisuje się raz na okres rozliczeniowy,
bo jedna deklaracja ma jedną kwotę zobowiązania i jedną zapłatę.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bank.rachunki import znormalizuj_rachunek_wlasny
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.rejestr_vat.nabycie import termin_deklaracji
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rachunek_vat as podatki_rachunek_vat
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "ObnizenieVat",
    "WniosekRachunekVat",
    "WynikObnizenia",
    "brak_wlasnego_rachunku",
    "wlasny_rachunek_bez_waluty",
    "dodaj_obnizenie",
    "dodaj_wniosek",
    "obnizenia",
    "opis_udzialu_108c",
    "usun_obnizenie",
    "usun_wniosek",
    "otwarte_wnioski",
    "procent_tekst",
    "wnioski",
    "zapisz_postanowienie",
]

_DATA = re.compile(r"\d{4}-\d{2}-\d{2}")
_OKRES = re.compile(r"\d{4}-\d{2}")
_WYNIKI = ("zgoda", "odmowa")


@dataclass(frozen=True)
class WniosekRachunekVat:
    id: int
    rachunek_vat: str
    rachunek_docelowy: str
    kwota: Decimal
    data_zlozenia: date
    #: Termin z art. 108b ust. 3 po przesunięciu na dzień roboczy (art. 12 § 5 OP).
    termin: date
    data_postanowienia: date | None
    wynik: str | None
    kwota_przekazana: Decimal | None
    uwagi: str | None


@dataclass(frozen=True)
class ObnizenieVat:
    id: int
    okres: str
    zobowiazanie: Decimal
    data_zaplaty: date
    termin: date
    dni: int
    stopa_procent: Decimal
    zrodlo_stopy: str
    obnizenie: Decimal
    #: P_51 deklaracji za okres, gdy jest w bazie. Po korekcie zmieniającej P_51 wpis przestaje pasować do Z.
    p_51_deklaracji: Decimal | None
    #: P_51 liczony z ewidencji tak jak przy wyliczaniu należności (`jpk.dane.zbierz`). `None`, gdy go nie da się policzyć
    #: (brak P_39 albo nieznana metoda JPK). Dopisane faktury zmieniają go bez deklaracji w bazie, więc sam
    #: `p_51_deklaracji` tego nie łapie.
    p_51_z_danych: Decimal | None

    @property
    def p_51_niezgodny(self) -> Decimal | None:
        """P_51, z którym Z się nie zgadza: najpierw z zapisanej deklaracji, potem z danych. `None`, gdy oba zgodne albo nieznane."""
        for p_51 in (self.p_51_deklaracji, self.p_51_z_danych):
            if p_51 is not None and p_51 != self.zobowiazanie:
                return p_51
        return None

    @property
    def nieaktualne(self) -> bool:
        return self.p_51_niezgodny is not None


@dataclass(frozen=True)
class WynikObnizenia:
    """Zapisane obniżenie: numer wpisu i uwaga. Uwaga jest pusta, dopóki JPK za okres nie jest przyjęty przez urząd;
    potem każda zmiana obniżenia idzie do korekty deklaracji, a program to mówi."""

    id: int
    uwaga: str


def _uwaga_o_przyjetym_jpk(conn: sqlite3.Connection, klucz: str, co: str) -> str:
    """Zdanie o korekcie, gdy urząd przyjął JPK za `klucz`: `co` to zapisane obniżenie albo usunięcie."""
    if not rv_model.jpk_zlozony_za_okres(conn, klucz):
        return ""
    return f"JPK za {klucz} jest już przyjęty przez urząd, więc {co} trzeba wpisać w korekcie deklaracji (P_67)."


def _data(tekst: str, pole: str) -> date:
    if not _DATA.fullmatch(tekst or ""):
        raise NieprawidloweDaneError(f"{pole}: podaj datę w formacie RRRR-MM-DD.", kod="rachunek_vat.data")
    try:
        return date.fromisoformat(tekst)
    except ValueError as blad:
        raise NieprawidloweDaneError(f"{pole}: {tekst} nie jest datą.", kod="rachunek_vat.data") from blad


def _dzis() -> date:
    """Dzisiejszy dzień dla odmowy daty z przyszłości. Osobny punkt, żeby testy mogły ustawić zegar."""
    return date.today()


def _kwota_dodatnia(tekst: str, pole: str) -> Decimal:
    try:
        kwota = parsuj_kwote(tekst)
    except (ValueError, ArithmeticError) as blad:
        raise NieprawidloweDaneError(f"{pole}: {tekst!r} nie jest kwotą.", kod="rachunek_vat.kwota") from blad
    if kwota <= 0:
        raise NieprawidloweDaneError(f"{pole} musi być większa od zera.", kod="rachunek_vat.kwota")
    return kwota


def _wniosek_z_wiersza(
    wiersz: tuple[int, str, str, str, str, str | None, str | None, str | None, str | None],
) -> WniosekRachunekVat:
    """Wiersz w kolejności kolumn zapytania `wnioski`. Połączenie zwraca krotki, nie `sqlite3.Row`."""
    id_, rachunek_vat, rachunek_docelowy, kwota, data_zlozenia_tekst, data_postanowienia_tekst, wynik, przekazana, uwagi = wiersz
    data_zlozenia = date.fromisoformat(data_zlozenia_tekst)
    return WniosekRachunekVat(
        id=id_,
        rachunek_vat=rachunek_vat,
        rachunek_docelowy=rachunek_docelowy,
        kwota=Decimal(kwota),
        data_zlozenia=data_zlozenia,
        termin=podatki_rachunek_vat.termin_postanowienia(data_zlozenia),
        data_postanowienia=(
            None if data_postanowienia_tekst is None else date.fromisoformat(data_postanowienia_tekst)
        ),
        wynik=wynik,
        kwota_przekazana=None if przekazana is None else Decimal(przekazana),
        uwagi=uwagi,
    )


def dodaj_wniosek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rachunek_vat: str,
    rachunek_docelowy: str,
    kwota: str,
    data_zlozenia: str,
) -> int:
    """Zapisuje wniosek o przekazanie środków (art. 108b ust. 1 i 2). Termin postanowienia liczy
    `wnioski`, nie wpis, żeby zmiana reguły nie wymagała migracji danych."""
    rachunek_vat = rachunek_vat.strip()
    rachunek_docelowy = rachunek_docelowy.strip()
    if not rachunek_vat or not rachunek_docelowy:
        raise NieprawidloweDaneError(
            "Wniosek wymaga rachunku VAT i rachunku, na który wracają środki.", kod="rachunek_vat.rachunek"
        )
    numer_vat = znormalizuj_rachunek_wlasny(rachunek_vat)
    if numer_vat == znormalizuj_rachunek_wlasny(rachunek_docelowy):
        raise NieprawidloweDaneError(
            "Rachunek VAT i rachunek, na który wracają środki, to ten sam numer. Wpisz rachunek VAT z kartoteki "
            "i osobno rachunek docelowy.",
            kod="rachunek_vat.rachunek",
        )
    # Domyślny rachunek własny to ten, którym firma płaci i na który przyjmuje; rachunek VAT jest osobnym kontem.
    domyslny = conn.execute(
        "SELECT iban FROM rachunek_bankowy WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 AND domyslny = 1"
    ).fetchone()
    if domyslny is not None and znormalizuj_rachunek_wlasny(str(domyslny[0])) == numer_vat:
        raise NieprawidloweDaneError(
            "Ten rachunek jest domyślnym rachunkiem firmy, którym płacisz i na który przyjmujesz. Rachunek VAT "
            "to osobne konto z kartoteki: wpisz jego numer.",
            kod="rachunek_vat.rachunek",
        )
    kwota_dec = _kwota_dodatnia(kwota, "kwota środków")
    data_dec = _data(data_zlozenia, "data złożenia wniosku")
    if data_dec > _dzis():
        raise NieprawidloweDaneError(
            f"Data złożenia wniosku {data_dec.isoformat()} jest z przyszłości.", kod="rachunek_vat.data"
        )
    if data_dec < podatki_rachunek_vat.POCZATEK_ART_108B:
        raise NieprawidloweDaneError(
            f"Data złożenia wniosku {data_dec.isoformat()} jest przed wejściem w życie art. 108b ustawy o VAT "
            f"({podatki_rachunek_vat.POCZATEK_ART_108B.isoformat()}). Sprawdź rok w dacie.",
            kod="rachunek_vat.data",
        )
    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            "INSERT INTO wniosek_rachunek_vat (rachunek_vat, rachunek_docelowy, kwota, data_zlozenia) "
            "VALUES (?, ?, ?, ?)",
            (rachunek_vat, rachunek_docelowy, str(kwota_dec), data_dec.isoformat()),
        )
        id_nowy = wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="wniosek_rachunek_vat_dodany",
            encja="wniosek_rachunek_vat",
            encja_id=id_nowy,
            dane_po={"kwota": str(kwota_dec), "data_zlozenia": data_dec.isoformat()},
        )
    return id_nowy


def zapisz_postanowienie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wniosek_id: int,
    data_postanowienia: str,
    wynik: str,
    kwota_przekazana: str | None = None,
) -> None:
    """Zapisuje postanowienie naczelnika albo decyzję odmowną z dokumentu. `zgoda` wymaga kwoty z
    postanowienia (art. 108b ust. 3), nie większej niż wnioskowana; odmowa nie ma kwoty. Data nie może być wcześniejsza
    niż złożenie wniosku, chyba że złożenie leży w przyszłości (wniosek sprzed poprawki): wtedy wolno każda data do dziś."""
    wiersz = conn.execute(
        "SELECT kwota, data_zlozenia, wynik FROM wniosek_rachunek_vat WHERE id = ?", (wniosek_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma wniosku o numerze {wniosek_id}.", kod="rachunek_vat.wniosek")
    kwota_wniosku_tekst, data_zlozenia_tekst, wynik_obecny = wiersz
    if wynik_obecny is not None:
        raise NieprawidloweDaneError(
            f"Wniosek {wniosek_id} ma już postanowienie.", kod="rachunek_vat.wniosek_zamkniety"
        )
    if wynik not in _WYNIKI:
        raise NieprawidloweDaneError(
            "Wynik: zgoda (postanowienie z kwotą) albo odmowa (decyzja).", kod="rachunek_vat.wynik"
        )
    dzis = _dzis()
    data_dec = _data(data_postanowienia, "data postanowienia")
    if data_dec > dzis:
        raise NieprawidloweDaneError(
            f"Data postanowienia {data_dec.isoformat()} jest z przyszłości.", kod="rachunek_vat.data"
        )
    # Dolna granica to data złożenia, o ile nie leży w przyszłości. Wniosek z datą z przyszłości (sprzed poprawki,
    # np. z literówką w roku) przyjmuje każdą datę postanowienia do dziś.
    data_zlozenia = date.fromisoformat(data_zlozenia_tekst)
    if data_zlozenia <= dzis and data_dec < data_zlozenia:
        raise NieprawidloweDaneError(
            "Postanowienie nie może być wcześniejsze niż złożenie wniosku.", kod="rachunek_vat.data"
        )
    kwota_wniosku = Decimal(kwota_wniosku_tekst)
    przekazana: Decimal | None = None
    if wynik == "zgoda":
        if kwota_przekazana is None:
            raise NieprawidloweDaneError(
                "Zgoda wymaga kwoty z postanowienia (art. 108b ust. 3 ustawy o VAT).", kod="rachunek_vat.kwota"
            )
        przekazana = _kwota_dodatnia(kwota_przekazana, "kwota z postanowienia")
        if przekazana > kwota_wniosku:
            raise NieprawidloweDaneError(
                f"Postanowienie przekazuje {formatuj_kwote(przekazana)} zł, a wniosek dotyczy "
                f"{formatuj_kwote(kwota_wniosku)} zł.",
                kod="rachunek_vat.kwota",
            )
    elif kwota_przekazana is not None:
        raise NieprawidloweDaneError("Odmowa nie ma kwoty przekazania.", kod="rachunek_vat.kwota")
    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            "UPDATE wniosek_rachunek_vat SET data_postanowienia = ?, wynik = ?, kwota_przekazana = ? "
            "WHERE id = ? AND wynik IS NULL",
            (
                data_dec.isoformat(),
                wynik,
                None if przekazana is None else str(przekazana),
                wniosek_id,
            ),
        )
        if cur.rowcount == 0:
            # Sprawdzenie wyżej stoi przed transakcją, więc drugi zapis mógł wejść między nimi. Wtedy
            # pierwsze postanowienie zostaje, a ten zapis nic nie nadpisuje.
            raise NieprawidloweDaneError(
                f"Wniosek {wniosek_id} ma już postanowienie.", kod="rachunek_vat.wniosek_zamkniety"
            )
        dziennik.zapisz(
            conn,
            operacja="wniosek_rachunek_vat_postanowienie",
            encja="wniosek_rachunek_vat",
            encja_id=wniosek_id,
            dane_po={"wynik": wynik, "data_postanowienia": data_dec.isoformat()},
        )


def wnioski(conn: sqlite3.Connection) -> tuple[WniosekRachunekVat, ...]:
    wiersze = conn.execute(
        "SELECT id, rachunek_vat, rachunek_docelowy, kwota, data_zlozenia, data_postanowienia, wynik, "
        "kwota_przekazana, uwagi FROM wniosek_rachunek_vat ORDER BY data_zlozenia, id"
    ).fetchall()
    return tuple(_wniosek_z_wiersza(w) for w in wiersze)


def otwarte_wnioski(conn: sqlite3.Connection, dzisiaj: date) -> tuple[WniosekRachunekVat, ...]:
    """Wnioski bez postanowienia, których termin z art. 108b ust. 3 już nadszedł (dzień terminu włącznie).
    To są pozycje skrzynki; wniosek przed terminem jest zwykłym zadaniem, nie zaległością."""
    return tuple(w for w in wnioski(conn) if w.wynik is None and w.termin <= dzisiaj)


def usun_wniosek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wniosek_id: int,
    potwierdzam_nie_rachunek_vat: bool = False,
) -> None:
    """Usuwa wniosek o przekazanie środków, np. wpisany z pomyłką w rachunku albo na cudzy rachunek. Dawna treść
    zostaje w dzienniku (`dane_przed`). Wniosek ze zgodą, który jest jedynym wskazującym swój rachunek VAT, zdejmuje
    ten rachunek z konta 131 na 130, więc bez `potwierdzam_nie_rachunek_vat` odmawia przed zapisem."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, rachunek_vat, rachunek_docelowy, kwota, data_zlozenia, data_postanowienia, wynik, "
            "kwota_przekazana, uwagi FROM wniosek_rachunek_vat WHERE id = ?",
            (wniosek_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma wniosku o numerze {wniosek_id}.", kod="rachunek_vat.wniosek")
        numer = znormalizuj_rachunek_wlasny(str(wiersz[1]))
        inne = conn.execute(
            "SELECT rachunek_vat FROM wniosek_rachunek_vat WHERE id <> ?", (wniosek_id,)
        ).fetchall()
        jedyny = not any(znormalizuj_rachunek_wlasny(str(r[0])) == numer for r in inne)
        if wiersz[6] == "zgoda" and jedyny and not potwierdzam_nie_rachunek_vat:
            raise NieprawidloweDaneError(
                f"Wniosek {wniosek_id} ma zgodę i jest jedynym wnioskiem dla rachunku {wiersz[1]}. Po usunięciu "
                "ten rachunek wraca na konto 130, a zapisy już zaksięgowane na 131 się nie zmienią. Jeśli to "
                "na pewno nie jest rachunek VAT, potwierdź to jawnie.",
                kod="rachunek_vat.wniosek_ze_zgoda",
            )
        conn.execute("DELETE FROM wniosek_rachunek_vat WHERE id = ?", (wniosek_id,))
        dziennik.zapisz(
            conn,
            operacja="wniosek_rachunek_vat_usuniety",
            encja="wniosek_rachunek_vat",
            encja_id=wniosek_id,
            dane_przed={
                "id": wiersz[0],
                "rachunek_vat": wiersz[1],
                "rachunek_docelowy": wiersz[2],
                "kwota": wiersz[3],
                "data_zlozenia": wiersz[4],
                "data_postanowienia": wiersz[5],
                "wynik": wiersz[6],
                "kwota_przekazana": wiersz[7],
                "uwagi": wiersz[8],
            },
        )


def dodaj_obnizenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    zobowiazanie: str,
    data_zaplaty: str,
    stopa_procent: str,
    zrodlo_stopy: str,
    w_calosci_z_rachunku_vat: bool,
) -> WynikObnizenia:
    """Zapisuje zapłatę podatku z rachunku VAT przed terminem (art. 108d ust. 1) i liczy S. Termin zapłaty to
    termin deklaracji za okres (art. 103 ust. 1 ustawy o VAT, art. 12 § 5 OP). Stopę r wpisuje człowiek razem
    z jej źródłem, bo program nie ma stopy NBP. Obniżenie w złotych zaokrąglone jak w art. 108d ust. 2.
    Zero złotych odmawia: nie ma czego wpisywać. Obniżenie przysługuje tylko, gdy całe zobowiązanie zapłacono
    z rachunku VAT, więc bez tego potwierdzenia wpis nie zostaje zapisany."""
    if not w_calosci_z_rachunku_vat:
        raise NieprawidloweDaneError(
            "Obniżenie z art. 108d przysługuje tylko, gdy całe zobowiązanie zapłacono z rachunku VAT. "
            "Potwierdź to, albo zapłata z innego źródła nie daje obniżenia.",
            kod="rachunek_vat.calosc",
        )
    rok, miesiac = _okres_rozliczeniowy(okres)
    zobowiazanie_dec = _kwota_dodatnia(zobowiazanie, "zobowiązanie (Z)")
    data_dec = _data(data_zaplaty, "data zapłaty")
    # Kwartałnik płaci jeden podatek za kwartał (art. 103 ust. 2 ustawy o VAT), więc wpis i termin dotyczą
    # końca kwartału. Klucz wpisu to ostatni miesiąc kwartału, tak jak klucz deklaracji JPK_V7K.
    kwartalny = _metoda_kwartalna(cfg, conn, okres)
    if kwartalny is None:
        # Od metody zależą klucz wpisu, termin zapłaty i P_51, z którym porównuje się Z, więc bez niej nie ma czego zapisać.
        raise NieprawidloweDaneError(
            f"Obniżenia za {okres} nie da się zapisać: {_powod_nieznanej_metody(okres)}",
            kod="rachunek_vat.brak_metody_jpk",
        )
    if kwartalny:
        miesiac_konca = 3 * ((miesiac - 1) // 3 + 1)
        miesiac_poczatku = miesiac_konca - 2
    else:
        miesiac_konca = miesiac_poczatku = miesiac
    klucz = f"{rok:04d}-{miesiac_konca:02d}"
    poczatek_okresu = date(rok, miesiac_poczatku, 1)
    if data_dec < poczatek_okresu:
        raise NieprawidloweDaneError(
            f"Zapłata {data_dec.isoformat()} jest przed początkiem okresu {klucz} ({poczatek_okresu.isoformat()}). "
            "Sprawdź datę zapłaty albo okres.",
            kod="rachunek_vat.data",
        )
    istniejacy = conn.execute(
        "SELECT id FROM obnizenie_zobowiazania_vat WHERE okres = ?", (klucz,)
    ).fetchone()
    if istniejacy is not None:
        raise NieprawidloweDaneError(
            f"Za okres {klucz} jest już wpis obniżenia (numer {istniejacy[0]}). Usuń go poleceniem "
            "obnizenie-usun, zanim wpiszesz poprawiony.",
            kod="rachunek_vat.duplikat",
        )
    termin_dec = termin_deklaracji(klucz)
    if data_dec >= termin_dec:
        raise NieprawidloweDaneError(
            "Obniżenie dotyczy zapłaty przed terminem: data zapłaty musi być wcześniej niż termin.",
            kod="rachunek_vat.data",
        )
    # Z to kwota z deklaracji przed obniżeniem (art. 108d ust. 1), więc gdy deklaracja za okres jest w bazie,
    # musi być równa jej P_51 (także 0). Bez deklaracji w bazie nie ma z czym porównać.
    p_51 = _p51_deklaracji(conn, klucz, kwartalny)
    if p_51 is not None and p_51 != zobowiazanie_dec:
        raise NieprawidloweDaneError(
            f"Zobowiązanie Z {zobowiazanie_dec} zł nie zgadza się z P_51 deklaracji za {klucz} ({p_51} zł). "
            "Z to kwota z deklaracji przed obniżeniem, więc obniżenie z innej kwoty nie zostaje zapisane.",
            kod="rachunek_vat.zobowiazanie",
        )
    stopa = _kwota_dodatnia(stopa_procent, "stopa referencyjna NBP (r)")
    if stopa >= 100:
        raise NieprawidloweDaneError("Stopa r podana w procentach, np. 5,75.", kod="rachunek_vat.kwota")
    if not zrodlo_stopy.strip():
        # Stopa r obowiązuje na dwa dni robocze przed dniem zapłaty (art. 108d ust. 1 ustawy o VAT), więc
        # ta data idzie do komunikatu: wiadomo, za który dzień szukać stopy w komunikacie NBP.
        data_stopy = ostatni_dzien_roboczy_przed(ostatni_dzien_roboczy_przed(data_dec))
        raise NieprawidloweDaneError(
            "Podaj źródło stopy r: stopa referencyjna NBP obowiązuje na dwa dni robocze przed zapłatą, "
            f"czyli na {data_stopy:%d.%m.%Y}. Wpisz komunikat NBP z tą datą, bez źródła wpis nie zostaje zapisany.",
            kod="rachunek_vat.zrodlo",
        )
    dni = podatki_rachunek_vat.dni_do_terminu(data_dec, termin_dec)
    kwota_s = podatki_rachunek_vat.obnizenie(zobowiazanie_dec, stopa, dni, termin_dec)
    if kwota_s == 0:
        raise NieprawidloweDaneError(
            "Obniżenie wychodzi 0 zł po zaokrągleniu do pełnych złotych: nie ma czego wpisywać.",
            kod="rachunek_vat.obnizenie",
        )
    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            "INSERT INTO obnizenie_zobowiazania_vat (okres, zobowiazanie, data_zaplaty, termin, dni, "
            "stopa_procent, zrodlo_stopy, obnizenie) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                klucz,
                str(zobowiazanie_dec),
                data_dec.isoformat(),
                termin_dec.isoformat(),
                dni,
                str(stopa),
                zrodlo_stopy.strip(),
                str(kwota_s),
            ),
        )
        id_nowy = wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="obnizenie_zobowiazania_vat_dodane",
            encja="obnizenie_zobowiazania_vat",
            encja_id=id_nowy,
            dane_po={"okres": klucz, "dni": dni, "obnizenie": str(kwota_s)},
        )
    return WynikObnizenia(id=id_nowy, uwaga=_uwaga_o_przyjetym_jpk(conn, klucz, "zapisane obniżenie"))


def _okres_rozliczeniowy(okres: str) -> tuple[int, int]:
    """'RRRR-MM' z miesiącem 01-12. Inny zapis to odmowa, nie zgadywanie miesiąca."""
    if not _OKRES.fullmatch(okres or ""):
        raise NieprawidloweDaneError("Okres podaj jako RRRR-MM.", kod="rachunek_vat.okres")
    miesiac = int(okres[5:7])
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(f"Okres {okres}: miesiąc musi być z zakresu 01-12.", kod="rachunek_vat.okres")
    return int(okres[:4]), miesiac


def _metoda_kwartalna(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool | None:
    """Metoda JPK za `okres`: `True` kwartalna, `False` miesięczna, `None` nieznana (podatnik jest czynny albo jego status
    jest nieustalony, a kartoteka VAT nie rozstrzyga częstotliwości). Wołający nie zamienia `None` na miesięczną.

    Firma bez dnia czynnego w okresie nie ma metody, a nie „nieznaną”: zostaje przy miesiącu. Dotyczy to także utraty
    zwolnienia przed poprawką profilu, bo deklaracją tego miesiąca jest JPK_V7M (jak w `uslugi.rozliczenie`)."""
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None and podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False:
        return False
    return metoda


#: Droga naprawy braku metody JPK. Ten sam tekst niesie odmowa zapisu obniżenia i pozycja Skrzynki dla okresu.
NAPRAWA_BRAKU_METODY_JPK = "Uzupełnij profil podatkowy, a w spółce kartotekę statusu VAT."


def _powod_nieznanej_metody(okres: str) -> str:
    return (
        f"program nie zna metody JPK za {okres} (miesięczna albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). "
        "Kartoteka VAT nie obejmuje całego okresu, nie podaje częstotliwości albo zmienia ją w jego trakcie. "
        + NAPRAWA_BRAKU_METODY_JPK
    )


def naprawa_braku_udzialu(udzial: UdzialMpp) -> str:
    """Droga naprawy okresu bez orzeczenia o progu. Brak metody JPK ma drogę z odmowy zapisu; pozostałe powody
    (nadwyżka P_39, ujemne korekty) niesie już ich treść, więc tu zostaje ogólne wskazanie."""
    if udzial.powod_braku == _powod_nieznanej_metody(udzial.okres):
        return NAPRAWA_BRAKU_METODY_JPK
    return "Usuń przyczynę podaną w powodzie, a próg program policzy sam."


def _p51_deklaracji(conn: sqlite3.Connection, klucz: str, kwartalny: bool) -> Decimal | None:
    """P_51 wiersza deklaracji za `klucz` (JPK_V7K z `z_deklaracja = 1` albo JPK_V7M). `None`, gdy wiersza nie ma."""
    if kwartalny:
        wiersz = conn.execute(
            "SELECT p_51_do_zaplaty FROM jpk_v7k_deklaracja WHERE okres = ? AND z_deklaracja = 1", (klucz,)
        ).fetchone()
    else:
        wiersz = conn.execute("SELECT p_51_do_zaplaty FROM jpk_v7m_deklaracja WHERE okres = ?", (klucz,)).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return Decimal(wiersz[0])


def usun_obnizenie(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, obnizenie_id: int) -> str:
    """Usuwa wpis obniżenia z art. 108d, np. przy pomyłce w okresie, stopie albo kwocie. Dawna treść zostaje
    w dzienniku (`dane_przed`). Plik JPK z P_67 za ten okres trzeba wygenerować ponownie: wysłanego pliku ten krok nie zmienia.
    Zwraca uwagę o korekcie, gdy JPK za okres jest już przyjęty, a pusty napis w pozostałych przypadkach."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres, zobowiazanie, data_zaplaty, termin, dni, stopa_procent, zrodlo_stopy, obnizenie "
            "FROM obnizenie_zobowiazania_vat WHERE id = ?",
            (obnizenie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma wpisu obniżenia o numerze {obnizenie_id}.", kod="rachunek_vat.obnizenie"
            )
        conn.execute("DELETE FROM obnizenie_zobowiazania_vat WHERE id = ?", (obnizenie_id,))
        dziennik.zapisz(
            conn,
            operacja="obnizenie_zobowiazania_vat_usuniete",
            encja="obnizenie_zobowiazania_vat",
            encja_id=obnizenie_id,
            dane_przed={
                "id": obnizenie_id,
                "okres": wiersz[0],
                "zobowiazanie": wiersz[1],
                "data_zaplaty": wiersz[2],
                "termin": wiersz[3],
                "dni": wiersz[4],
                "stopa_procent": wiersz[5],
                "zrodlo_stopy": wiersz[6],
                "obnizenie": wiersz[7],
            },
        )
    return _uwaga_o_przyjetym_jpk(conn, wiersz[0], "usunięcie obniżenia")


def _p51_z_danych(cfg: Konfiguracja, conn: sqlite3.Connection, klucz: str, kwartalny: bool) -> Decimal | None:
    """P_51 z ewidencji, tak jak trafia do należności po obniżeniu (te same wejścia co `uslugi.rozliczenie`).
    `None`, gdy ewidencji nie da się zebrać do pliku (brak P_39 albo zakup, którego JPK nie przyjmuje): wtedy nie ma
    z czym porównać Z. Rejestr pokazuje wpis mimo to, a odmowa tego samego powodu przychodzi przy wyliczaniu należności."""
    try:
        if kwartalny:
            return jpk_dane.zbierz_kwartal(
                conn,
                klucz,
                cfg=cfg,
                korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, klucz),
            ).kwartal_dane.p_51_do_zaplaty
        return jpk_dane.zbierz(
            conn, klucz, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, klucz)
        ).p_51_do_zaplaty
    except NieprawidloweDaneError:
        return None


def obnizenia(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[ObnizenieVat, ...]:
    wiersze = conn.execute(
        "SELECT id, okres, zobowiazanie, data_zaplaty, termin, dni, stopa_procent, zrodlo_stopy, obnizenie "
        "FROM obnizenie_zobowiazania_vat ORDER BY okres, id"
    ).fetchall()
    wpisy = []
    for id_, okres, zobowiazanie, data_zaplaty, termin, dni, stopa_procent, zrodlo_stopy, obnizenie in wiersze:
        kwartalny = _metoda_kwartalna(cfg, conn, okres)
        if kwartalny is None:
            # Metody nie ma, więc P_51 z ewidencji nie liczy się wcale. Zapisana deklaracja mówi sama, jakiej jest
            # metody, więc wpis niezgodny z nią dalej jest do przeliczenia.
            p_51_deklaracji = _p51_deklaracji(conn, okres, True)
            if p_51_deklaracji is None:
                p_51_deklaracji = _p51_deklaracji(conn, okres, False)
            p_51_z_danych = None
        else:
            p_51_deklaracji = _p51_deklaracji(conn, okres, kwartalny)
            p_51_z_danych = _p51_z_danych(cfg, conn, okres, kwartalny)
        wpisy.append(
            ObnizenieVat(
                id=id_,
                okres=okres,
                zobowiazanie=Decimal(zobowiazanie),
                data_zaplaty=date.fromisoformat(data_zaplaty),
                termin=date.fromisoformat(termin),
                dni=dni,
                stopa_procent=Decimal(stopa_procent),
                zrodlo_stopy=zrodlo_stopy,
                obnizenie=Decimal(obnizenie),
                p_51_deklaracji=p_51_deklaracji,
                p_51_z_danych=p_51_z_danych,
            )
        )
    return tuple(wpisy)


@dataclass(frozen=True)
class UdzialMpp:
    okres: str
    #: Podatek naliczony (P_48) z tego samego zbioru faktur co licznik: z deklaracji okresu, a bez niej z danych.
    #: `None`, gdy P_39 okresu albo metoda JPK nie są znane: wtedy P_48 nie ma wartości i `powod_braku` mówi, czego brakuje.
    naliczony: Decimal | None
    #: Część podatku naliczonego z faktur zapłaconych w MPP (VAT z `/VAT/` tych zapłat, w części K_41 i K_43 faktury).
    z_mpp: Decimal
    #: Największy możliwy licznik: zapłaty bez rozstrzygnięcia liczone jak MPP. Równy `z_mpp`, gdy ich nie ma.
    z_mpp_najwyzej: Decimal
    #: Udział w procentach, `None` gdy okres nie ma podatku naliczonego albo deklaracja nie zgadza się z danymi.
    procent: Decimal | None
    #: Czy spełniony próg z art. 108c ust. 2; `None` bez naliczonego, dopóki zapłaty nie rozstrzygają progu,
    #: albo gdy deklaracja nie zgadza się z danymi.
    spelniony: bool | None
    #: Faktury zakupu okresu, których zapłata nie rozstrzyga progu: bez oznaczenia MPP albo bez kwoty VAT w `/VAT/`.
    nierozstrzygniete: tuple[int, ...] = ()
    #: P_48 z danych okresu, gdy różni się od P_48 zapisanej w deklaracji. Wtedy licznik i mianownik byłyby z różnych
    #: zbiorów faktur, więc udziału się nie liczy, dopóki JPK za okres nie zostanie wygenerowany ponownie.
    p48_z_danych: Decimal | None = None
    #: Powód, dla którego program nie orzeka o progu (nieznane P_39 albo metoda JPK, ujemna korekta w P_48 albo ujemny
    #: P_48); `None` w pozostałych.
    powod_braku: str | None = None

    @property
    def procent_najwyzej(self) -> Decimal | None:
        """Udział przy najwyższym liczniku (wszystkie zapłaty bez rozstrzygnięcia jako MPP). `None` bez naliczonego
        albo gdy deklaracja nie zgadza się z danymi."""
        if self.p48_z_danych is not None or self.naliczony is None:
            return None
        return podatki_rachunek_vat.udzial_mpp_procent(self.naliczony, self.z_mpp_najwyzej)


def udzial_mpp_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> UdzialMpp | None:
    """Udział zapłat MPP w podatku naliczonym (art. 108c ust. 2 ustawy o VAT). Próg dotyczy każdej
    deklaracji, nie tylko zwrotu: okres miesięczny liczy się z JPK_V7M, kwartalny z JPK_V7K za ostatni miesiąc
    kwartału. Licznik i mianownik idą z tych samych danych i korekt co generator. Mianownik to P_48 deklaracji za
    okres, a gdy jej nie ma, podatek z danych. Gdy P_48 deklaracji różni się od danych, udziału się nie liczy
    (`p48_z_danych`). `None`, gdy okres nie ma danych do JPK. Gdy P_39 okresu albo metoda JPK czynnego podatnika nie są
    znane, zwraca `UdzialMpp` z `powod_braku` (nie cichy `None` i nie udział z jednego miesiąca): powód niesie opis
    w podglądzie deklaracji."""
    kwartalny = _metoda_kwartalna(cfg, conn, okres)
    if kwartalny is None:
        return UdzialMpp(
            okres=okres,
            naliczony=None,
            z_mpp=Decimal("0"),
            z_mpp_najwyzej=Decimal("0"),
            procent=None,
            spelniony=None,
            powod_braku=_powod_nieznanej_metody(okres),
        )
    klucz = _ostatni_miesiac_kwartalu(okres) if kwartalny else okres
    try:
        if kwartalny:
            dane = jpk_dane.zbierz_kwartal(
                conn, klucz, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, klucz)
            ).kwartal_dane
        else:
            dane = jpk_dane.zbierz(conn, klucz, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, klucz))
    except NieprawidloweDaneError:
        return None
    if dane.p_39_powod:
        return UdzialMpp(
            okres=okres,
            naliczony=None,
            z_mpp=dane.vat_naliczony_zaplacony_mpp,
            z_mpp_najwyzej=dane.vat_naliczony_zaplacony_mpp_najwyzej,
            procent=None,
            spelniony=None,
            nierozstrzygniete=dane.faktury_mpp_nierozstrzygniete,
            powod_braku=dane.p_39_powod,
        )
    # Podstawa mianownika, art. 108c ust. 2 ustawy o VAT: „Do zaległości w podatku powstałej za okres rozliczeniowy, za
    # który podatnik w złożonej deklaracji podatkowej wykazał kwotę podatku naliczonego, której co najmniej 95 % wynika
    # z otrzymanych przez podatnika faktur, które zostały zapłacone z zastosowaniem mechanizmu podzielonej płatności,
    # przepisu art. 56b Ordynacji podatkowej nie stosuje się.” P_39 (nadwyżka z poprzedniej deklaracji) zostaje w
    # mianowniku, bo to część kwoty wykazanej w deklaracji (P_48). Licznik nie obejmuje faktur, z których P_39 powstał,
    # bo program ich nie śledzi: przy P_39 > 0 wynik „nie spełniony” może być zaniżony (decyzja właściciela).
    zadeklarowany = _p48_deklaracji(conn, klucz, kwartalny)
    if zadeklarowany is not None and zadeklarowany != dane.p_48_podatek_naliczony:
        return UdzialMpp(
            okres=okres,
            naliczony=zadeklarowany,
            z_mpp=dane.vat_naliczony_zaplacony_mpp,
            z_mpp_najwyzej=dane.vat_naliczony_zaplacony_mpp_najwyzej,
            procent=None,
            spelniony=None,
            nierozstrzygniete=dane.faktury_mpp_nierozstrzygniete,
            p48_z_danych=dane.p_48_podatek_naliczony,
        )
    naliczony = dane.p_48_podatek_naliczony
    if naliczony < 0 or dane.k_46 < 0:
        # Mianownik to P_48 razem z ujemnymi korektami (K_46, art. 89b), a licznik idzie tylko z faktur okresu.
        # Dzielenie dałoby udział zawyżony (np. 100 % przy połowie VAT z MPP) albo bez sensu przy ujemnym P_48.
        return UdzialMpp(
            okres=okres,
            naliczony=naliczony,
            z_mpp=dane.vat_naliczony_zaplacony_mpp,
            z_mpp_najwyzej=dane.vat_naliczony_zaplacony_mpp_najwyzej,
            procent=None,
            spelniony=None,
            nierozstrzygniete=dane.faktury_mpp_nierozstrzygniete,
            powod_braku=(
                "w podatku naliczonym są ujemne korekty (K_46), więc mianownik nie jest podatkiem z faktur okresu. "
                "Program nie orzeka o progu 95 %; sprawdź korekty okresu."
                if dane.k_46 < 0
                else "podatek naliczony jest ujemny, więc próg 95 % nie ma czego mierzyć. Program nie orzeka."
            ),
        )
    z_mpp = dane.vat_naliczony_zaplacony_mpp
    z_mpp_najwyzej = dane.vat_naliczony_zaplacony_mpp_najwyzej
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return UdzialMpp(
        okres=okres,
        naliczony=naliczony,
        z_mpp=z_mpp,
        z_mpp_najwyzej=z_mpp_najwyzej,
        procent=podatki_rachunek_vat.udzial_mpp_procent(naliczony, z_mpp),
        spelniony=podatki_rachunek_vat.ocen_prog_udzialu_mpp(
            naliczony, z_mpp, z_mpp_najwyzej, date(rok, miesiac, 1)
        ),
        nierozstrzygniete=dane.faktury_mpp_nierozstrzygniete,
    )


def _ostatni_miesiac_kwartalu(okres: str) -> str:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return f"{rok:04d}-{3 * ((miesiac - 1) // 3 + 1):02d}"


def _p48_deklaracji(conn: sqlite3.Connection, klucz: str, kwartalny: bool) -> Decimal | None:
    """P_48 wiersza deklaracji za `klucz` (JPK_V7K z `z_deklaracja = 1` albo JPK_V7M). `None`, gdy wiersza nie ma.
    Wiersz powstaje też przy wygenerowanym, niewysłanym pliku; traktowanie go jak złożonego jest do rozstrzygnięcia."""
    if kwartalny:
        wiersz = conn.execute(
            "SELECT p_48_podatek_naliczony FROM jpk_v7k_deklaracja WHERE okres = ? AND z_deklaracja = 1", (klucz,)
        ).fetchone()
    else:
        wiersz = conn.execute(
            "SELECT p_48_podatek_naliczony FROM jpk_v7m_deklaracja WHERE okres = ?", (klucz,)
        ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return Decimal(wiersz[0])


def procent_tekst(procent: Decimal) -> str:
    """Procent z dwoma miejscami po przecinku, jak w polskim zapisie (94,90)."""
    return str(procent).replace(".", ",")


def opis_udzialu_108c(udzial: UdzialMpp | None) -> str:
    """Zdanie do podglądu każdej deklaracji (V7M i V7K) o progu z art. 108c ust. 2: udział zapłat MPP w podatku
    naliczonym i wynik progu 95 %. Próg nie zależy od zwrotu na rachunek VAT. Liczby z tej samej usługi co skrzynka, więc okno, strona i CLI pokazują to samo."""
    prefiks = "Udział zapłat MPP (art. 108c ust. 2 ustawy o VAT)"
    if udzial is None:
        return f"{prefiks}: z danych okresu nie da się policzyć udziału zapłat MPP."
    if udzial.naliczony is None:
        return f"{prefiks}: {udzial.powod_braku or 'podatku naliczonego nie da się ustalić.'}"
    if udzial.p48_z_danych is not None:
        return (
            f"{prefiks}: dane okresu dają podatek naliczony {formatuj_kwote(udzial.p48_z_danych)} zł, a deklaracja za "
            f"okres ma {formatuj_kwote(udzial.naliczony)} zł. Udziału nie liczę, bo licznik i mianownik byłyby z różnych "
            "faktur; wygeneruj JPK za okres ponownie albo złóż korektę."
        )
    if udzial.powod_braku is not None:
        return f"{prefiks}: {udzial.powod_braku}"
    if udzial.procent is None:
        return f"{prefiks}: okres bez podatku naliczonego, próg 95 % nie ma zastosowania."
    procent = procent_tekst(udzial.procent)
    naliczony = formatuj_kwote(udzial.naliczony)
    gorna = udzial.procent_najwyzej
    if udzial.spelniony is None and gorna is not None:
        # Zapłaty bez oznaczenia mogłyby wejść w MPP, więc wynik to przedział: program nie zgaduje.
        return (
            f"{prefiks}: zapłaty MPP to od {procent} % do {procent_tekst(gorna)} % podatku naliczonego "
            f"({naliczony} zł). Nie da się orzec o progu 95 %, bo {len(udzial.nierozstrzygniete)} faktur zakupu "
            "ma zapłatę bez oznaczenia MPP, bez kwoty VAT w opisie wyciągu albo bez VAT w złotych na fakturze w "
            "walucie obcej; uzupełnij to, zanim uznasz wyłączenie z art. 56b za pewne."
        )
    if udzial.spelniony is True:
        # Art. 108c ust. 4 ogranicza wyłączenie do zaległości nieprzekraczającej dwukrotności podatku naliczonego
        # z deklaracji, a ust. 3 wyłącza je, gdy podatnik wiedział o wadliwości faktury; program podaje oba warunki.
        wynik = (
            "próg 95 % spełniony, wyłączenie z art. 56b Ordynacji podatkowej działa za ten okres, "
            f"ale tylko do zaległości {formatuj_kwote(udzial.naliczony * 2)} zł (dwukrotność podatku naliczonego, "
            "art. 108c ust. 4 ustawy o VAT); wyłączenia nie stosuje się też, gdy podatnik wiedział, że faktura "
            "zapłacona w MPP wystawiona jest przez podmiot nieistniejący, stwierdza czynności niedokonane, podaje kwoty "
            "niezgodne z rzeczywistością albo potwierdza nadużycie prawa (art. 108c ust. 3)"
        )
    else:
        wynik = "próg 95 % nie spełniony, wyłączenie z art. 56b Ordynacji podatkowej nie działa za ten okres"
    return f"{prefiks}: zapłaty MPP to {procent} % podatku naliczonego ({naliczony} zł), {wynik}."


def wlasny_rachunek_bez_waluty(conn: sqlite3.Connection) -> bool:
    """Czy w kartotece jest aktywny rachunek własny bez waluty (migracja 0026 zasiewa takie wiersze). Program nie
    zgaduje, że to złotówkowy rachunek, więc o takim rachunku mówi komunikat z prośbą o uzupełnienie waluty."""
    wiersz = conn.execute(
        "SELECT 1 FROM rachunek_bankowy WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 "
        "AND (waluta IS NULL OR waluta = '') LIMIT 1"
    ).fetchone()
    return wiersz is not None


def brak_wlasnego_rachunku(conn: sqlite3.Connection) -> bool:
    """Czy podmiot nie ma aktywnego rachunku własnego w kartotece (migracja 0026). Rachunek
    rozliczeniowy z art. 108e to rachunek bankowy prowadzony w związku z działalnością, w złotych
    (art. 108e: „prowadzone w walucie polskiej”), a ten program zna wyłącznie z kartoteki rachunków;
    konfiguracja nie ma osobnego pola na ten cel."""
    wiersz = conn.execute(
        "SELECT 1 FROM rachunek_bankowy WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 AND waluta = 'PLN' LIMIT 1"
    ).fetchone()
    return wiersz is None
