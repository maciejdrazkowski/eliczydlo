"""Usługi kartoteki: pozycje faktur, plan „wystaw podobną”, szablony
faktur cyklicznych i plany do zatwierdzenia (`plan_faktury`).

Granica tej warstwy: TO MIEJSCE niczego nie wysyła i nie rezerwuje
numeru. Plan to wiersz w `plan_faktury` w stanie `czeka` — bez numeru i
bez wiersza w `faktura_sprzedazy`; wysyłka biegnie wyłącznie przez
adapter `klienci.polecenia.wystaw_fakture_z_planu` (ta sama ścieżka
formularza co `faktury wystaw`), na osobne polecenie użytkownika.
Plany są w bazie, nie w `20_BIEZACE`: zrzut bazy przenosi je razem ze
stanami, a okno zdalne czyta kopię bazy.

Pozycje kartoteki i szablony mutują bazę wyłącznie tutaj (klienci wołają
usługi, reguła 1 testu architektury); SQL i walidacja danych mieszkają
w `faktury.kartoteka`, dziennik zdarzeń, transakcje i przejścia stanów
planu — tutaj.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import kartoteka as fak_kartoteka
from eliczydlo.faktury.model import DaneFaktury
from eliczydlo.faktury.odtworz import OdtworzenieNiepewneError
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikPlanow:
    """Plany przygotowane dla JEDNEGO szablonu cyklicznego."""

    szablon_id: int
    szablon_nazwa: str
    #: Pary (termin cyklu, id wstawionego planu).
    plany: tuple[tuple[date, int], ...]


def _plan_lub_odmowa(conn: sqlite3.Connection, plan_id: int) -> fak_kartoteka.PlanFaktury:
    plan = fak_kartoteka.plan_po_id(conn, plan_id)
    if plan is None:
        raise FakturyError(f"Nie ma planu faktury nr {plan_id}.", kod="kartoteka.plan_nie_ma")
    return plan


# ---------------------------------------------------------------------
# Pozycje kartoteki
# ---------------------------------------------------------------------


def lista_pozycji(
    conn: sqlite3.Connection, *, tylko_aktywne: bool = False
) -> tuple[fak_kartoteka.PozycjaKartoteki, ...]:
    """Definicje pozycji do listy (CLI, okno). Czysty odczyt."""
    return fak_kartoteka.pozycje_kartoteki(conn, tylko_aktywne=tylko_aktywne)


def dodaj_pozycje(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    jm: str,
    cena_netto: str,
    stawka_vat: str,
    zalacznik_15: bool,
    kontekst: Kontekst,
) -> int:
    """Nowa definicja pozycji + wpis w dzienniku zdarzeń."""
    with operacja(conn, kontekst), transakcja(conn):
        pozycja_id = fak_kartoteka.dodaj_pozycje(
            conn,
            nazwa=nazwa,
            jm=jm,
            cena_netto=cena_netto,
            stawka_vat=stawka_vat,
            zalacznik_15=zalacznik_15,
        )
        dziennik.zapisz(
            conn,
            operacja="pozycja_kartoteki_dodana",
            encja="pozycja_kartoteki",
            encja_id=pozycja_id,
            dane_po={
                "nazwa": nazwa.strip(),
                "jm": jm.strip(),
                "cena_netto": cena_netto,
                "stawka_vat": stawka_vat,
                "zalacznik_15": zalacznik_15,
            },
        )
    return pozycja_id


def _pozycja_lub_odmowa(conn: sqlite3.Connection, pozycja_id: int) -> fak_kartoteka.PozycjaKartoteki:
    pozycja = fak_kartoteka.pozycja_po_id(conn, pozycja_id)
    if pozycja is None:
        raise FakturyError(
            f"Nie ma pozycji nr {pozycja_id} w kartotece.", kod="kartoteka.pozycja_nie_ma"
        )
    return pozycja


def ustaw_cene(
    conn: sqlite3.Connection,
    pozycja_id: int,
    cena_netto: str,
    *,
    kontekst: Kontekst,
) -> fak_kartoteka.PozycjaKartoteki:
    """Zmiana ceny definicji z wpisem przed/po w dzienniku. Brak wiersza
    to odmowa, nie ciche powodzenie."""
    with operacja(conn, kontekst), transakcja(conn):
        pozycja = _pozycja_lub_odmowa(conn, pozycja_id)
        fak_kartoteka.ustaw_cene_pozycji(conn, pozycja_id, cena_netto)
        wynik = fak_kartoteka.pozycja_po_id(conn, pozycja_id)
        if wynik is None:
            raise FakturyError(
                f"Nie ma pozycji nr {pozycja_id} w kartotece.",
                kod="kartoteka.pozycja_nie_ma",
            )
        dziennik.zapisz(
            conn,
            operacja="pozycja_kartoteki_cena",
            encja="pozycja_kartoteki",
            encja_id=pozycja_id,
            dane_przed={"cena_netto": str(pozycja.cena_netto)},
            dane_po={"cena_netto": str(wynik.cena_netto)},
        )
    return wynik


def zmien_stan_pozycji(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    aktywna: bool,
    kontekst: Kontekst,
) -> fak_kartoteka.PozycjaKartoteki:
    """Wycofanie definicji z użycia albo powrót do użycia, z wpisem w
    dzienniku. Wiersze faktur wystawionych z tej pozycji nie zmieniają
    treści — kartoteka nie jest źródłem faktur, tylko podręcznikiem."""
    with operacja(conn, kontekst), transakcja(conn):
        pozycja = _pozycja_lub_odmowa(conn, pozycja_id)
        if pozycja.aktywna == aktywna:
            raise FakturyError(
                f"Pozycja nr {pozycja_id} ({pozycja.nazwa}) jest już "
                f"{'aktywna' if aktywna else 'nieaktywna'}.",
                kod="kartoteka.stan_bez_zmiany",
            )
        fak_kartoteka.ustaw_stan_pozycji(conn, pozycja_id, aktywna=aktywna)
        dziennik.zapisz(
            conn,
            operacja="pozycja_kartoteki_stan",
            encja="pozycja_kartoteki",
            encja_id=pozycja_id,
            dane_przed={"aktywna": pozycja.aktywna},
            dane_po={"aktywna": aktywna},
        )
    wynik = fak_kartoteka.pozycja_po_id(conn, pozycja_id)
    if wynik is None:
        raise FakturyError(
            f"Nie ma pozycji nr {pozycja_id} w kartotece.", kod="kartoteka.pozycja_nie_ma"
        )
    return wynik


def suma_planu(pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> tuple[Decimal, Decimal, Decimal]:
    """(netto, VAT, brutto) wierszy planu — do pokazania przy
    zatwierdzaniu. Liczy `faktury.model.podsumuj_pozycje` na pozycjach
    zbudowanych w `faktury.kartoteka` (tam wolno je budować, reguła 19),
    więc przy zatwierdzaniu widać dokładnie te sumy, które potem pójdą
    do XML."""
    return fak_kartoteka.suma_wierszy(tuple(pozycje))


# ---------------------------------------------------------------------
# Plan „wystaw podobną”
# ---------------------------------------------------------------------


def _plan_z_danych(
    dane: DaneFaktury,
    *,
    data_wystawienia: date,
    data_sprzedazy: date,
) -> dict[str, Any]:
    """Nagłówek planu w kształcie `PolaFaktury` z odtworzonej faktury
    źródłowej. Daty są NOWE (decyzja użytkownika); tryb VAT, pozycje i
    obaj kontrahenci z adresami przechodzą ze źródła bez zmian —
    „podobna” kopiuje treść, nie daty. NIP i nazwa sprzedawcy nie są w
    planie wcale, bo formularz zawsze bierze je z configu podmiotu przy
    wystawieniu."""
    return {
        "data_wystawienia": data_wystawienia.isoformat(),
        "data_sprzedazy": data_sprzedazy.isoformat(),
        "miejsce_wystawienia": dane.miejsce_wystawienia,
        "sprzedawca_adres_l1": dane.sprzedawca.adres_l1,
        "sprzedawca_adres_l2": dane.sprzedawca.adres_l2,
        "nabywca_nazwa": dane.nabywca.nazwa,
        "nabywca_adres_l1": dane.nabywca.adres_l1,
        "nabywca_adres_l2": dane.nabywca.adres_l2,
        "tryb_vat": dane.tryb_vat,
        "usluga_budowlana": dane.usluga_budowlana,
    }


def plan_podobnej(
    conn: sqlite3.Connection,
    *,
    numer_zrodlowy: str,
    data_wystawienia: date,
    data_sprzedazy: date,
    gtu: str = "",
    tp: bool = False,
    kontekst: Kontekst,
) -> int:
    """Przygotowuje plan faktury „podobnej” do `numer_zrodlowy`: wiersz
    `plan_faktury` w stanie `czeka` + wpis w dzienniku, w JEDNEJ
    transakcji. Nic nie rezerwuje numeru, nie dotyka `faktura_sprzedazy`
    ani sieci. Termin płatności źródła zapisuje się jako LICZBA DNI od
    wystawienia źródła (`termin_platnosci_dni`), nie jako bezwzględna
    data — konkretna data liczy się dopiero przy zatwierdzeniu, od daty,
    która faktycznie idzie na fakturę. GTU i TP NIE przechodzą ze źródła
    — to decyzje księgowe pod kolejną wysyłkę; podaje je właściciel już
    przy zapisie planu, a kody GTU sprawdza ten sam czytnik co przy
    wystawieniu (`rejestr_vat.model.kody_gtu`) — zła lista to odmowa
    zapisu planu, nie cisza w rejestrze VAT. `usluga_budowlana` przeciwnie:
    przechodzi ze źródła (cecha usługi), bo decyduje o obowiązku VAT z
    art. 19a ust. 5 ustawy o VAT — trafia i do kolumny podglądu, i do
    `pola`, z których formularz buduje fakturę."""
    from eliczydlo.faktury import odtworz
    from eliczydlo.uslugi import faktury as uslugi_faktury
    try:
        kody = rv_model.kody_gtu(gtu or "")
    except ValueError as e:
        raise NieprawidloweDaneError(
            f"Kody GTU: {e}", kod="kartoteka.zle_dane"
        ) from e
    gtu_zapis = ",".join(sorted(kody))

    with operacja(conn, kontekst):
        faktura_id = uslugi_faktury.faktura_po_numerze(conn, numer_zrodlowy)
        if faktura_id is None:
            raise FakturyError(
                f"Nie ma faktury sprzedaży o numerze {numer_zrodlowy}.",
                kod="kartoteka.zrodlo_nie_ma",
            )
        wiersz = conn.execute(
            "SELECT seria FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is not None and wiersz[0] != "FV":
            raise FakturyError(
                f"{numer_zrodlowy} to faktura korygująca (seria {wiersz[0]}) — "
                "„wystaw podobną” dotyczy faktur podstawowych (seria FV).",
                kod="kartoteka.zrodlo_korekta",
            )
        try:
            dane = odtworz.odtworz_z_bazy(conn, faktura_id)
        except OdtworzenieNiepewneError as e:
            raise FakturyError(
                f"XML faktury {numer_zrodlowy} nie odtwarza się do danych "
                f"wyjściowych: {e}",
                kod="kartoteka.zrodlo_nieczytelny",
            ) from e
        except ValueError as e:
            raise FakturyError(
                f"Faktury {numer_zrodlowy} nie da się odtworzyć z XML: {e}",
                kod="kartoteka.zrodlo_bez_xml",
            ) from e

        termin_dni = (
            None
            if dane.termin_platnosci is None
            else (dane.termin_platnosci - dane.data_wystawienia).days
        )
        pola = _plan_z_danych(
            dane, data_wystawienia=data_wystawienia, data_sprzedazy=data_sprzedazy
        )
        with transakcja(conn):
            plan_id = fak_kartoteka.wstaw_plan(
                conn,
                zrodlo="podobna",
                szablon_id=None,
                numer_zrodlowy=numer_zrodlowy,
                termin=None,
                nabywca_nip=dane.nabywca.nip,
                pola=pola,
                pozycje=[
                    {
                        "nazwa": p.nazwa,
                        "ilosc": str(p.ilosc),
                        "jm": p.jm,
                        "cena_netto": str(p.cena_netto),
                        "stawka_vat": p.stawka_vat,
                        "zalacznik_15": p.zalacznik_15,
                    }
                    for p in dane.pozycje
                ],
                termin_platnosci_dni=termin_dni,
                gtu=gtu_zapis,
                tp=tp,
                # Cecha usługi ze źródła (ta sama wartość idzie w `pola`,
                # z których formularz buduje fakturę), nie decyzja księgowa
                # jak GTU i TP — podgląd planu pokazuje tę kolumnę.
                usluga_budowlana=dane.usluga_budowlana,
            )
            dziennik.zapisz(
                conn,
                operacja="plan_faktury_wstawiony",
                encja="plan_faktury",
                encja_id=plan_id,
                dane_po={"zrodlo": "podobna", "numer_zrodlowy": numer_zrodlowy,
                         "gtu": gtu_zapis, "tp": tp},
            )
    return plan_id


# ---------------------------------------------------------------------
# Szablony cykliczne
# ---------------------------------------------------------------------


def lista_szablonow(
    conn: sqlite3.Connection, *, tylko_aktywne: bool = False
) -> tuple[fak_kartoteka.SzablonCykliczny, ...]:
    """Szablony do listy (CLI, okno). Czysty odczyt."""
    return fak_kartoteka.szablony(conn, tylko_aktywne=tylko_aktywne)


def _szablon_lub_odmowa(conn: sqlite3.Connection, szablon_id: int) -> fak_kartoteka.SzablonCykliczny:
    szablon = fak_kartoteka.szablon_po_id(conn, szablon_id)
    if szablon is None:
        raise FakturyError(
            f"Nie ma szablonu cyklicznego nr {szablon_id}.", kod="kartoteka.szablon_nie_ma"
        )
    return szablon


def dodaj_szablon(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    nabywca_nip: str,
    nabywca_nazwa: str,
    nabywca_adres_l1: str,
    nabywca_adres_l2: str,
    tryb_vat: str,
    miejsce_wystawienia: str,
    sprzedawca_adres_l1: str,
    sprzedawca_adres_l2: str,
    termin_platnosci_dni: int | None,
    pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    gtu: str = "",
    tp: bool = False,
    usluga_budowlana: bool = False,
    co_ile_miesiecy: int,
    dzien_wystawienia: int,
    od: date,
    kontekst: Kontekst,
) -> int:
    """Nowy szablon cykliczny + wpis w dzienniku. Kody GTU sprawdzane
    tym samym czytnikiem co przy wystawieniu (`rejestr_vat.model
    .kody_gtu`) — zła lista to odmowa zapisu, nie cisza w rejestrze."""
    try:
        kody = rv_model.kody_gtu(gtu or "")
    except ValueError as e:
        raise NieprawidloweDaneError(
            f"Kody GTU: {e}", kod="kartoteka.zle_dane"
        ) from e
    gtu_zapis = ",".join(sorted(kody))
    with operacja(conn, kontekst), transakcja(conn):
        szablon_id = fak_kartoteka.dodaj_szablon(
            conn,
            nazwa=nazwa,
            nabywca_nip=nabywca_nip,
            nabywca_nazwa=nabywca_nazwa,
            nabywca_adres_l1=nabywca_adres_l1,
            nabywca_adres_l2=nabywca_adres_l2,
            tryb_vat=tryb_vat,
            miejsce_wystawienia=miejsce_wystawienia,
            sprzedawca_adres_l1=sprzedawca_adres_l1,
            sprzedawca_adres_l2=sprzedawca_adres_l2,
            termin_platnosci_dni=termin_platnosci_dni,
            pozycje=pozycje,
            gtu=gtu_zapis,
            tp=tp,
            usluga_budowlana=usluga_budowlana,
            co_ile_miesiecy=co_ile_miesiecy,
            dzien_wystawienia=dzien_wystawienia,
            od=od,
        )
        dziennik.zapisz(
            conn,
            operacja="szablon_cykliczny_dodany",
            encja="szablon_cykliczny",
            encja_id=szablon_id,
            dane_po={
                "nazwa": nazwa.strip(),
                "nabywca_nip": nabywca_nip.strip(),
                "co_ile_miesiecy": co_ile_miesiecy,
                "dzien_wystawienia": dzien_wystawienia,
                "od": od.isoformat(),
                "gtu": gtu_zapis,
                "tp": tp,
                "usluga_budowlana": usluga_budowlana,
            },
        )
    return szablon_id


def zatrzymaj_szablon(
    conn: sqlite3.Connection, szablon_id: int, *, kontekst: Kontekst
) -> fak_kartoteka.SzablonCykliczny:
    """Zatrzymanie szablonu (zapis wiersza, nie kasowanie) z wpisem w
    dzienniku. Zatrzymany drugi raz to odmowa, nie ciche powodzenie."""
    with operacja(conn, kontekst), transakcja(conn):
        szablon = _szablon_lub_odmowa(conn, szablon_id)
        if not szablon.aktywny:
            raise FakturyError(
                f"Szablon nr {szablon_id} ({szablon.nazwa}) jest już zatrzymany.",
                kod="kartoteka.stan_bez_zmiany",
            )
        fak_kartoteka.zatrzymaj_szablon(conn, szablon_id)
        dziennik.zapisz(
            conn,
            operacja="szablon_cykliczny_zatrzymany",
            encja="szablon_cykliczny",
            encja_id=szablon_id,
            dane_przed={"aktywny": True},
            dane_po={"aktywny": False},
        )
    wynik = fak_kartoteka.szablon_po_id(conn, szablon_id)
    if wynik is None:
        raise FakturyError(
            f"Nie ma szablonu cyklicznego nr {szablon_id}.", kod="kartoteka.szablon_nie_ma"
        )
    return wynik


def wznow_szablon(
    conn: sqlite3.Connection, szablon_id: int, *, kontekst: Kontekst
) -> fak_kartoteka.SzablonCykliczny:
    """Powrót zatrzymanego szablonu do użytku, z wpisem w dzienniku."""
    with operacja(conn, kontekst), transakcja(conn):
        szablon = _szablon_lub_odmowa(conn, szablon_id)
        if szablon.aktywny:
            raise FakturyError(
                f"Szablon nr {szablon_id} ({szablon.nazwa}) jest już aktywny.",
                kod="kartoteka.stan_bez_zmiany",
            )
        fak_kartoteka.wznow_szablon(conn, szablon_id)
        dziennik.zapisz(
            conn,
            operacja="szablon_cykliczny_wznowiony",
            encja="szablon_cykliczny",
            encja_id=szablon_id,
            dane_przed={"aktywny": False},
            dane_po={"aktywny": True},
        )
    wynik = fak_kartoteka.szablon_po_id(conn, szablon_id)
    if wynik is None:
        raise FakturyError(
            f"Nie ma szablonu cyklicznego nr {szablon_id}.", kod="kartoteka.szablon_nie_ma"
        )
    return wynik


def przygotuj_plany_cykliczne(
    conn: sqlite3.Connection,
    *,
    do_dnia: date,
    kontekst: Kontekst,
) -> tuple[WynikPlanow, ...]:
    """Plany wszystkich terminów aktywnych szablonów do `do_dnia`
    włącznie, których jeszcze NIE MA w `plan_faktury` — w jednej
    transakcji na szablon (wstawienie + dziennik + brzeg
    `UNIQUE (szablon_id, termin)` razem). Wysyłki tu nie ma i numeru
    też: powstają wyłącznie wiersze w stanie `czeka`, a każdą fakturę
    wysyła `wystaw-z-planu` po zatwierdzeniu treści."""
    wyniki: list[WynikPlanow] = []
    with operacja(conn, kontekst):
        szablony = fak_kartoteka.szablony(conn, tylko_aktywne=True)
        for szablon in szablony:
            brakujace = [
                termin
                for termin in fak_kartoteka.terminy_szablonu(szablon, do_dnia)
                if termin not in fak_kartoteka.terminy_z_planami(conn, szablon.id)
            ]
            if not brakujace:
                continue
            with transakcja(conn):
                pary: list[tuple[date, int]] = []
                for termin in brakujace:
                    plan_id = fak_kartoteka.wstaw_plan(
                        conn,
                        zrodlo="cykliczna",
                        szablon_id=szablon.id,
                        numer_zrodlowy=None,
                        termin=termin,
                        nabywca_nip=szablon.nabywca_nip,
                        pola={
                            "data_wystawienia": termin.isoformat(),
                            "data_sprzedazy": termin.isoformat(),
                            "miejsce_wystawienia": szablon.miejsce_wystawienia,
                            "sprzedawca_adres_l1": szablon.sprzedawca_adres_l1,
                            "sprzedawca_adres_l2": szablon.sprzedawca_adres_l2,
                            "nabywca_nazwa": szablon.nabywca_nazwa,
                            "nabywca_adres_l1": szablon.nabywca_adres_l1,
                            "nabywca_adres_l2": szablon.nabywca_adres_l2,
                            "tryb_vat": szablon.tryb_vat,
                            "usluga_budowlana": szablon.usluga_budowlana,
                        },
                        pozycje=[dict(w) for w in szablon.pozycje],
                        termin_platnosci_dni=szablon.termin_platnosci_dni,
                        gtu=szablon.gtu,
                        tp=szablon.tp,
                        usluga_budowlana=szablon.usluga_budowlana,
                    )
                    dziennik.zapisz(
                        conn,
                        operacja="plan_faktury_wstawiony",
                        encja="plan_faktury",
                        encja_id=plan_id,
                        dane_po={"zrodlo": "cykliczna", "szablon_id": szablon.id,
                                 "termin": termin.isoformat()},
                    )
                    pary.append((termin, plan_id))
            wyniki.append(
                WynikPlanow(szablon_id=szablon.id, szablon_nazwa=szablon.nazwa, plany=tuple(pary))
            )
    return tuple(wyniki)


# ---------------------------------------------------------------------
# Plany: lista, podgląd, przejścia stanów
# ---------------------------------------------------------------------


def lista_planow(
    conn: sqlite3.Connection, *, tylko_czekajace: bool = True
) -> tuple[fak_kartoteka.PlanFaktury, ...]:
    """Plany do listy (CLI, okno). Domyślnie tylko `czeka`; wystawione
    i odrzucone nie wracają na listę czekających."""
    return fak_kartoteka.plany(conn, tylko_czekajace=tylko_czekajace)


def plan_po_id(conn: sqlite3.Connection, plan_id: int) -> fak_kartoteka.PlanFaktury:
    """Plan o podanym id albo odmowa — dla podglądu i adaptera."""
    return _plan_lub_odmowa(conn, plan_id)


def termin_z_planu(
    plan: fak_kartoteka.PlanFaktury, data_wystawienia: date
) -> date | None:
    """Termin płatności liczony PRZY ZATWIERDZENIU: liczba dni planu
    od daty wystawienia, która faktycznie idzie na fakturę (nie od
    terminu cyklu i nie od daty ze źródła „podobnej”)."""
    if plan.termin_platnosci_dni is None:
        return None
    return data_wystawienia + timedelta(days=plan.termin_platnosci_dni)


def wymagaj_otwartego_miesiaca_przychodu(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    *,
    data_sprzedazy: date,
    data_wystawienia: date,
) -> None:
    """Odmowa, gdy miesiąc przychodu faktury (tor KPiR, art. 14 ust. 1c:
    najwcześniejsza z dat sprzedaży i wystawienia) jest ZAMKNIĘTY —
    wołana PRZED rezerwacją numeru, bo na zwykłej drodze `wystaw` taka
    odmowa przychodzi dopiero po KSeF. Na torze ksiąg rachunkowych
    program nie ma jeszcze predykatu zamkniętego okresu obrotowego dla
    daty (zostało) — ta funkcja tam milczy, jak milczy cała zwykła
    droga dekretowania."""
    from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
    from eliczydlo.podatki.momenty import data_przychodu_pit, okres_miesieczny
    from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

    if prowadzi_ksiegi_handlowe(cfg):
        return
    okres = okres_miesieczny(data_przychodu_pit(data_sprzedazy, data_wystawienia))
    if kpir_zamkniecie.czy_zamkniety(conn, okres):
        raise FakturyError(
            f"Miesiąc {okres} księgi przychodów jest zamknięty, a data przychodu "
            "tej faktury wypada w nim — wystawienie pisałoby wpis po pieczęci "
            "zamknięcia miesiąca.\n"
            "CO ZROBIĆ: przygotuj plan z datą w otwartym miesiącu albo odmów "
            "zamknięcia miesiąca, jeśli zostało zamknięte za wcześnie.",
            kod="kartoteka.miesiac_zamkniety",
        )


def porzuc_plan(conn: sqlite3.Connection, plan_id: int, *, kontekst: Kontekst) -> fak_kartoteka.PlanFaktury:
    """Jawne odrzucenie planu przez właściciela (`porzucona`) — także
    rozstrzygnięcie `wystawiana` bez wyniku (awaria między oznaczeniem
    a wystawieniem blokuje plan do tego momentu). Plan `wystawiona` albo
    `odrzucona` już JEST fakturą (albo odmową KSeF) i porzucić się nie
    da — ma numer i historię w dzienniku."""
    with operacja(conn, kontekst), transakcja(conn):
        plan = _plan_lub_odmowa(conn, plan_id)
        if plan.status not in ("czeka", "wystawiana"):
            raise FakturyError(
                f"Plan nr {plan_id} jest w stanie {plan.status!r} — porzucić "
                "można plan `czeka` albo zablokowany `wystawiana`.",
                kod="kartoteka.stan_bez_zmiany",
            )
        fak_kartoteka.ustaw_status_planu(conn, plan_id, status="porzucona")
        dziennik.zapisz(
            conn,
            operacja="plan_faktury_porzucony",
            encja="plan_faktury",
            encja_id=plan_id,
            dane_przed={"status": plan.status},
            dane_po={"status": "porzucona"},
        )
    wynik = fak_kartoteka.plan_po_id(conn, plan_id)
    if wynik is None:
        raise FakturyError(f"Nie ma planu faktury nr {plan_id}.", kod="kartoteka.plan_nie_ma")
    return wynik


def oznacz_wystawiana(conn: sqlite3.Connection, plan_id: int, *, kontekst: Kontekst) -> None:
    """Przejście `czeka` -> `wystawiana` tuż PRZED krokiem, którego nie
    da się cofnąć (rezerwacja numeru i KSeF). Plan już `wystawiana`
    (drugie polecenie w trakcie) albo rozstrzygnięty jest ODMAWIANY —
    nigdy druga taka sama faktura. Zapis idzie warunkowo
    (`WHERE status = 'czeka'`), więc wyścig dwóch poleceń przechodzi
    najwyżej raz."""
    with operacja(conn, kontekst), transakcja(conn):
        _plan_lub_odmowa(conn, plan_id)
        cur = conn.execute(
            "UPDATE plan_faktury SET status = 'wystawiana', "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'czeka'",
            (plan_id,),
        )
        if cur.rowcount == 0:
            plan = _plan_lub_odmowa(conn, plan_id)
            if plan.status == "wystawiana":
                raise FakturyError(
                    f"Plan nr {plan_id} ma wystawianie w toku bez wyniku — "
                    "rozstrzygnij go jawnie: `faktury plan odrzuc --id "
                    f"{plan_id}` (albo sprawdź, czy faktura nie powstała).",
                    kod="kartoteka.plan_w_trakcie",
                )
            if plan.status == "wystawiona":
                raise FakturyError(
                    f"Plan nr {plan_id} jest już wystawiony jako {plan.numer}.",
                    kod="kartoteka.plan_juz_wystawiony",
                )
            raise FakturyError(
                f"Plan nr {plan_id} jest w stanie {plan.status!r} — wystawić "
                "można tylko plan `czeka`.",
                kod="kartoteka.zly_stan_planu",
            )
        dziennik.zapisz(
            conn,
            operacja="plan_faktury_wystawianie",
            encja="plan_faktury",
            encja_id=plan_id,
            dane_po={"status": "wystawiana"},
        )


def oznacz_wystawiona(
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    faktura_id: int,
    numer: str,
    kontekst: Kontekst,
) -> None:
    """Zamknięcie pomyślnego wystawienia: stan `wystawiona` z id i numerem
    faktury. Idzie po udanym `wystaw_fakture`, więc plan wskazuje na
    fakturę, która naprawdę powstała."""
    with operacja(conn, kontekst), transakcja(conn):
        _plan_lub_odmowa(conn, plan_id)
        cur = conn.execute(
            "UPDATE plan_faktury SET status = 'wystawiona', faktura_id = ?, numer = ?, "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'wystawiana'",
            (faktura_id, numer, plan_id),
        )
        if cur.rowcount == 0:
            plan = _plan_lub_odmowa(conn, plan_id)
            raise FakturyError(
                f"Plan nr {plan_id} nie jest w trakcie wystawiania "
                f"(stan {plan.status!r}) — nie można oznaczyć wystawienia.",
                kod="kartoteka.zly_stan_planu",
            )
        dziennik.zapisz(
            conn,
            operacja="plan_faktury_wystawiony",
            encja="plan_faktury",
            encja_id=plan_id,
            dane_po={"status": "wystawiona", "numer": numer, "faktura_id": faktura_id},
        )


def oznacz_odrzucona(conn: sqlite3.Connection, plan_id: int, *, kontekst: Kontekst) -> None:
    """Zamknięcie wystawienia, którego KSeF odmówił (`odrzucona`): plan
    wskazuje, że treść przeszła przez formularz i numerację, ale urzędu
    nie przyjął. Treść planu zostaje w bazie jako materiał do poprawki."""
    with operacja(conn, kontekst), transakcja(conn):
        _plan_lub_odmowa(conn, plan_id)
        cur = conn.execute(
            "UPDATE plan_faktury SET status = 'odrzucona', "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'wystawiana'",
            (plan_id,),
        )
        if cur.rowcount == 0:
            plan = _plan_lub_odmowa(conn, plan_id)
            raise FakturyError(
                f"Plan nr {plan_id} nie jest w trakcie wystawiania "
                f"(stan {plan.status!r}) — nie można oznaczyć odrzucenia.",
                kod="kartoteka.zly_stan_planu",
            )
        dziennik.zapisz(
            conn,
            operacja="plan_faktury_odrzucony",
            encja="plan_faktury",
            encja_id=plan_id,
            dane_po={"status": "odrzucona"},
        )
