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
from eliczydlo.faktury.model import (
    ROLA_PODMIOT3_GV,
    ROLA_PODMIOT3_JST,
    DaneFaktury,
    PozycjaFaktury,
    podmioty_znacznika,
)
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikPlanow:
    """Plany przygotowane dla JEDNEGO szablonu cyklicznego."""

    szablon_id: int
    szablon_nazwa: str
    #: Pary: termin cyklu i id wstawionego planu.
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
    towar_zal15: str | None = None,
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
            towar_zal15=towar_zal15,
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
                "towar_zal15": towar_zal15,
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
        fak_kartoteka.ustaw_cene_pozycji(conn, pozycja, cena_netto)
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


def suma_planu(
    pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]], na_dzien: date
) -> tuple[Decimal, Decimal, Decimal]:
    """(netto, VAT, brutto) wierszy planu — do pokazania przy
    zatwierdzaniu. Liczy `faktury.model.podsumuj_pozycje` na pozycjach
    zbudowanych w `faktury.kartoteka` (tam wolno je budować, reguła 19),
    więc przy zatwierdzaniu widać dokładnie te sumy, które potem pójdą
    do XML. `na_dzien` to data sprzedaży planu (P_6)."""
    return fak_kartoteka.suma_wierszy(tuple(pozycje), na_dzien)


# ---------------------------------------------------------------------
# Plan „wystaw podobną”
# ---------------------------------------------------------------------


def _wiersze_planu_z_pozycji(pozycje: tuple[PozycjaFaktury, ...]) -> list[dict[str, object]]:
    """Pozycje faktury źródłowej jako wiersze planu. Kwoty zostają z kropką, bo to dane. Rodzaj towar/usługa z
    załącznika nr 15 idzie razem z pozycją, bo bramka V7K liczy próg z towarów; `None` zostaje „nie podano”."""
    return [
        {
            "nazwa": p.nazwa,
            "ilosc": str(p.ilosc),
            "jm": p.jm,
            "cena_netto": str(p.cena_netto),
            "stawka_vat": p.stawka_vat,
            "zalacznik_15": p.zalacznik_15,
            "towar_zal15": None if p.towar_zal15 is None else ("towar" if p.towar_zal15 else "usluga"),
        }
        for p in pozycje
    ]


def pozycje_planu_jako_tekst_formularza(
    pozycje: tuple[dict[str, object], ...] | list[dict[str, object]],
) -> list[dict[str, object]]:
    """Wiersze planu jako tekst formularza: kwoty z przecinkiem, jak wpisuje je człowiek. Plan trzyma kropkę, a
    czytnik formularza (`parsuj_kwote`) odmawia kwoty z kropką i trzema cyframi po niej jako dwuznacznej, więc zamiana
    idzie tu, na granicy wystawienia, a nie w zapisie. Reszta wiersza zostaje bez zmian."""
    return [
        {**w, "ilosc": str(w["ilosc"]).replace(".", ","), "cena_netto": str(w["cena_netto"]).replace(".", ",")}
        for w in pozycje
    ]


def _znacznik_planu(
    znacznik: str, tak: bool | None, nip: str | None, nazwa: str | None, rola: int, opis: str
) -> tuple[bool, str | None, str | None]:
    """Odpowiedź na JST albo GV planu „podobnej” z tą samą regułą co formularz i szablon (`podmioty_znacznika`).
    `None` to brak odpowiedzi: odmowa przed numerem i przed zapisem planu, bo plan bez odpowiedzi
    nie dałby się wystawić, a program nie zgaduje „nie” ze starej faktury."""
    try:
        podmioty = podmioty_znacznika(tak, nip or "", nazwa or "", rola, opis)
    except ValueError as e:
        kod = "kartoteka.znaczniki_brak" if tak is None else "kartoteka.zle_dane"
        raise NieprawidloweDaneError(f"Znacznik {znacznik}: {e}", kod=kod) from e
    if not podmioty:
        return False, None, None
    return True, podmioty[0].nip, podmioty[0].nazwa


def _plan_z_danych(
    dane: DaneFaktury,
    *,
    data_wystawienia: date,
    data_sprzedazy: date,
) -> dict[str, Any]:
    """Nagłówek planu w kształcie `PolaFaktury` z odtworzonej faktury
    źródłowej. Daty są NOWE (decyzja użytkownika); tryb VAT, pozycje i
    obaj kontrahenci z adresami przechodzą ze źródła bez zmian —
    „podobna” kopiuje treść, nie daty. Państwo zwolnienia SME też przechodzi ze źródła:
    numer EX dopisuje wystawienie z planu, a bez państwa plan wystawiłby podstawę krajową.
    NIP i nazwa sprzedawcy nie są w planie wcale, bo formularz zawsze bierze je z configu
    podmiotu przy wystawieniu. Odpowiedzi JST i GV NIE przechodzą ze źródła: w starym XML program wpisywał
    „nie” bez pytania, więc odpowiedź podaje właściciel przy zapisie planu (`plan_podobnej`)."""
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
        "zwolnienie_sme_kraj": dane.zwolnienie_sme_kraj,
        "usluga_budowlana": dane.usluga_budowlana,
        "usluga_art19a_5pkt4": dane.usluga_art19a_5pkt4,
        "usluga_okresowa": dane.usluga_okresowa,
        # Flaga idzie z planu, a okresu plan z faktury nie niesie: wystawienie odmawia do uzupełnienia okresu.
        "usluga_art19a_ust3_4": dane.usluga_art19a_ust3_4,
        # Potwierdzenie wywozu dotyczy jednej konkretnej dostawy, więc nowa dostawa go nie dziedziczy: podaje je człowiek
        # przy zatwierdzeniu planu (`klienci.polecenia.wystaw_fakture_z_planu`).
        "potwierdzenie_wywozu": False,
        # Waluta, kod kraju i rodzaj identyfikatora przechodzą ze źródła
        # jak reszta nagłówka: formularz przy zatwierdzeniu wymaga ich
        # jawnie (`formularze_faktury.przygotuj_dane_z_formularza` odmawia bez nich), a
        # źródło ma prawdziwe wartości, więc plan ich nie dopowiada.
        "waluta": dane.waluta,
        "nabywca_kod_kraju": dane.nabywca.kod_kraju,
        "nabywca_rodzaj_id": dane.nabywca.rodzaj_id,
        # Odpowiedzi, bez których formularz odmawia przy np I i WDT, a które przy innych stawkach są błędem.
        "nabywca_rozlicza_podatek": dane.nabywca_rozlicza_podatek,
        "vat_ue_posrednik": dane.vat_ue_posrednik if any(p.stawka_vat == "0 WDT" for p in dane.pozycje) else None,
        "vat_ue_ostatni": dane.vat_ue_ostatni,
    }


def plan_podobnej(
    conn: sqlite3.Connection,
    *,
    numer_zrodlowy: str,
    data_wystawienia: date,
    data_sprzedazy: date,
    gtu: str = "",
    tp: bool = False,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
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
    przy zapisie planu; a kody GTU sprawdza ten sam czytnik co przy
    wystawieniu (`rejestr_vat.model.kody_gtu`) — zła lista to odmowa
    zapisu planu; nie cisza w rejestrze VAT. JST i GV tak samo NIE przechodzą
    ze źródła: podaje je właściciel przy zapisie, a brak odpowiedzi to odmowa
    przed numerem i przed planem (jak przy szablonie cyklicznym). `usluga_budowlana` przeciwnie:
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
    jst_tak, jst_nip_planu, jst_nazwa_planu = _znacznik_planu(
        "JST", jst, jst_nip, jst_nazwa, ROLA_PODMIOT3_JST, "jednostki podrzędnej JST"
    )
    gv_tak, gv_nip_planu, gv_nazwa_planu = _znacznik_planu(
        "GV", gv, gv_nip, gv_nazwa, ROLA_PODMIOT3_GV, "członka grupy VAT"
    )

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
        # Waluta i OSS czytane z tabel, nie z XML: `odtworz` nie niesie waluty (`DaneFaktury` dostaje
        # domyślne PLN), więc plan z faktury w euro wystawiłby złotowki z kwotami w euro. Plan nie ma pól kursu
        # ani stawki państwa konsumenta, bo obie wartości zależą od dnia nowej faktury. Odmowa przed XML,
        # żeby zapis planu nie przechodził przez czytanie XML dla faktury, której plan i tak nie przyjmie.
        waluta_zrodla = conn.execute(
            "SELECT waluta FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()[0]
        ma_oss = conn.execute(
            "SELECT 1 FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? AND oss_rodzaj IS NOT NULL LIMIT 1",
            (faktura_id,),
        ).fetchone() is not None
        if waluta_zrodla != "PLN" or ma_oss:
            raise FakturyError(
                f"Faktura {numer_zrodlowy} jest w walucie obcej albo w procedurze OSS. Kurs i stawka państwa "
                "konsumenta zależą od dnia nowej faktury, więc wystaw ją zwykłym formularzem: "
                "`faktury wystaw` w wierszu poleceń, a w oknie i na stronie formularz faktury.",
                kod="kartoteka.zrodlo_z_kursem",
            )
        try:
            dane = odtworz.odtworz_z_bazy(conn, faktura_id)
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
        if gv_tak and gv_nip_planu == dane.nabywca.nip:
            # Ta sama reguła co `DaneFaktury`: plan z takim członkiem nie dałby się wystawić.
            raise NieprawidloweDaneError(
                "Znacznik GV: przy GV nabywcą jest grupa VAT, a członek idzie do Podmiot3 z rolą 10: "
                "NIP członka nie może być NIP nabywcy.",
                kod="kartoteka.zle_dane",
            )
        pola = _plan_z_danych(
            dane, data_wystawienia=data_wystawienia, data_sprzedazy=data_sprzedazy
        )
        pola.update(
            jst=jst_tak,
            jst_nip=jst_nip_planu,
            jst_nazwa=jst_nazwa_planu,
            gv=gv_tak,
            gv_nip=gv_nip_planu,
            gv_nazwa=gv_nazwa_planu,
        )
        with transakcja(conn):
            # Ponowienie tego samego polecenia dałoby drugi plan na tę samą
            # fakturę, datę i nabywcę; zatwierdzenie obu wystawiłoby dwie takie
            # same faktury. Odmowa, dopóki pierwszy plan czeka.
            for czekajacy in lista_planow(conn, tylko_czekajace=True):
                if (
                    czekajacy.numer_zrodlowy == numer_zrodlowy
                    and czekajacy.nabywca_nip == dane.nabywca.nip
                    and czekajacy.pola.get("data_wystawienia") == pola["data_wystawienia"]
                ):
                    raise FakturyError(
                        f"Plan nr {czekajacy.id} już czeka na fakturę podobną do "
                        f"{numer_zrodlowy} z tą samą datą wystawienia dla tego nabywcy. "
                        "Zatwierdź go albo go porzuć (`faktury plan odrzuc`) — drugi "
                        "taki sam plan dałby drugą taką samą fakturę.",
                        kod="kartoteka.plan_juz_czeka",
                    )
            plan_id = fak_kartoteka.wstaw_plan(
                conn,
                zrodlo="podobna",
                szablon_id=None,
                numer_zrodlowy=numer_zrodlowy,
                termin=None,
                nabywca_nip=dane.nabywca.nip,
                pola=pola,
                pozycje=_wiersze_planu_z_pozycji(dane.pozycje),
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
                         "gtu": gtu_zapis, "tp": tp, "jst": jst_tak, "gv": gv_tak},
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
    tp: bool,
    usluga_budowlana: bool,
    usluga_art19a_5pkt4: bool,
    usluga_okresowa: bool,
    usluga_art19a_ust3_4: bool = False,
    okres_regula: str | None = None,
    co_ile_miesiecy: int,
    dzien_wystawienia: int,
    od: date,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
    kontekst: Kontekst,
) -> int:
    """Nowy szablon cykliczny + wpis w dzienniku. Odpowiedzi JST i GV są wymagane (brak to odmowa). Kody GTU sprawdzane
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
            usluga_art19a_5pkt4=usluga_art19a_5pkt4,
            usluga_okresowa=usluga_okresowa,
            usluga_art19a_ust3_4=usluga_art19a_ust3_4,
            okres_regula=okres_regula,
            co_ile_miesiecy=co_ile_miesiecy,
            dzien_wystawienia=dzien_wystawienia,
            od=od,
            jst=jst,
            jst_nip=jst_nip,
            jst_nazwa=jst_nazwa,
            gv=gv,
            gv_nip=gv_nip,
            gv_nazwa=gv_nazwa,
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
                "usluga_art19a_5pkt4": usluga_art19a_5pkt4,
                "usluga_okresowa": usluga_okresowa,
                "usluga_art19a_ust3_4": usluga_art19a_ust3_4,
                "okres_regula": okres_regula,
                "jst": jst,
                "gv": gv,
            },
        )
    return szablon_id


@dataclass(frozen=True)
class WynikZnacznikow:
    """Zapis odpowiedzi JST i GV szablonu: szablon po zapisie i plany czekające, których nagłówek dostał te same
    odpowiedzi (numery, rosnąco). Pusta krotka znaczy, że szablon nie ma planu czekającego."""

    szablon: fak_kartoteka.SzablonCykliczny
    plany: tuple[int, ...]


def ustaw_znaczniki_szablonu(
    conn: sqlite3.Connection,
    szablon_id: int,
    *,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
    kontekst: Kontekst,
) -> WynikZnacznikow:
    """`faktury cykliczne znaczniki`: odpowiedzi JST i GV szablonu z wpisem w dzienniku. Te same odpowiedzi idą do
    nagłówków planów czekających tego szablonu, bo plan niesie podmioty na fakturę w sobie, a nie w szablonie.
    Plany wystawiane, wystawione i odrzucone zostają jak były. Ta sama usluga dla CLI, okna i strony; odmowa, gdy
    brakuje odpowiedzi albo podmiotu przy „tak”."""
    with operacja(conn, kontekst), transakcja(conn):
        przed = _szablon_lub_odmowa(conn, szablon_id)
        fak_kartoteka.ustaw_znaczniki(
            conn,
            szablon_id,
            jst=jst,
            jst_nip=jst_nip,
            jst_nazwa=jst_nazwa,
            gv=gv,
            gv_nip=gv_nip,
            gv_nazwa=gv_nazwa,
        )
        # „po” czytane z bazy po zapisie, nie z argumentów: wpis i plany dostają to, co zostało w szablonie.
        po = _szablon_lub_odmowa(conn, szablon_id)
        plany = fak_kartoteka.ustaw_znaczniki_planow_czekajacych(
            conn,
            szablon_id,
            jst=po.jst,
            jst_nip=po.jst_nip,
            jst_nazwa=po.jst_nazwa,
            gv=po.gv,
            gv_nip=po.gv_nip,
            gv_nazwa=po.gv_nazwa,
        )
        dziennik.zapisz(
            conn,
            operacja="szablon_cykliczny_znaczniki",
            encja="szablon_cykliczny",
            encja_id=szablon_id,
            dane_przed=_znaczniki_do_dziennika(przed),
            dane_po=_znaczniki_do_dziennika(po),
        )
        if plany:
            # Numery planów czekających, których nagłówek dostał nowe odpowiedzi: bez tego wpisu zmiana planu nie miałaby śladu.
            dziennik.zapisz(
                conn,
                operacja="szablon_cykliczny_plany_znaczniki",
                encja="szablon_cykliczny",
                encja_id=szablon_id,
                dane_przed=None,
                dane_po={"plany_czekajace": list(plany)},
            )
    return WynikZnacznikow(szablon=po, plany=plany)


def _znaczniki_do_dziennika(szablon: fak_kartoteka.SzablonCykliczny) -> dict[str, Any]:
    return {
        "jst": szablon.jst,
        "jst_nip": szablon.jst_nip,
        "jst_nazwa": szablon.jst_nazwa,
        "gv": szablon.gv,
        "gv_nip": szablon.gv_nip,
        "gv_nazwa": szablon.gv_nazwa,
    }


def znaczniki_planu(
    conn: sqlite3.Connection, szablon_id: int, pola: dict[str, Any]
) -> dict[str, Any]:
    """Nagłówek planu z odpowiedziami JST i GV. Plan zapisuje je przy przygotowaniu; gdy wtedy szablon ich jeszcze
    nie miał (szablon sprzed uzupełnienia), wziąć je z szablonu w chwili wystawienia. Nic nie zgaduje: brak w obu
    miejscach zostaje `None`, a odmawia wołający."""
    szablon = _szablon_lub_odmowa(conn, szablon_id)
    wynik = dict(pola)
    if wynik.get("jst") is None:
        wynik.update(jst=szablon.jst, jst_nip=szablon.jst_nip, jst_nazwa=szablon.jst_nazwa)
    if wynik.get("gv") is None:
        wynik.update(gv=szablon.gv, gv_nip=szablon.gv_nip, gv_nazwa=szablon.gv_nazwa)
    return wynik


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


@dataclass(frozen=True)
class ZalegleTerminy:
    """Terminy szablonu sprzed miesiąca `do_dnia`, na które nie ma planu."""

    szablon_id: int
    szablon_nazwa: str
    liczba: int
    najstarszy: date
    pierwszy_dzien_miesiaca: date


def _brakujace_terminy(
    conn: sqlite3.Connection, szablon: fak_kartoteka.SzablonCykliczny, do_dnia: date
) -> list[date]:
    """Terminy szablonu do `do_dnia` bez planu; rosnąco."""
    zajete = fak_kartoteka.terminy_z_planami(conn, szablon.id)
    return [t for t in fak_kartoteka.terminy_szablonu(szablon, do_dnia) if t not in zajete]


def zalegle_terminy(conn: sqlite3.Connection, *, do_dnia: date) -> tuple[ZalegleTerminy, ...]:
    """Zaległe terminy aktywnych szablonów: bez planu i sprzed pierwszego dnia
    miesiąca `do_dnia`. Szablon wznowiony po zatrzymaniu albo dodany z datą
    `od` w przeszłości ma je wszystkie, bo program nie zapisuje, do kiedy
    właściciel wystawiał poza nim. Czysty odczyt: wołający pokazuje liczbę
    przed `przygotuj_plany_cykliczne`, które zapisuje te same plany."""
    pierwszy = do_dnia.replace(day=1)
    wynik: list[ZalegleTerminy] = []
    for szablon in fak_kartoteka.szablony(conn, tylko_aktywne=True):
        zalegle = [t for t in _brakujace_terminy(conn, szablon, do_dnia) if t < pierwszy]
        if zalegle:
            wynik.append(
                ZalegleTerminy(
                    szablon_id=szablon.id,
                    szablon_nazwa=szablon.nazwa,
                    liczba=len(zalegle),
                    najstarszy=zalegle[0],
                    pierwszy_dzien_miesiaca=pierwszy,
                )
            )
    return tuple(wynik)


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
            brakujace = _brakujace_terminy(conn, szablon, do_dnia)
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
                            "usluga_art19a_5pkt4": szablon.usluga_art19a_5pkt4,
                            "usluga_okresowa": szablon.usluga_okresowa,
                            "usluga_art19a_ust3_4": szablon.usluga_art19a_ust3_4,
                            # Okres z jawnej reguły szablonu: `miesiac_sprzedazy` to od 1. dnia miesiąca daty sprzedaży
                            # do tej daty. Bez reguły szablon z tą usługą nie zostaje zapisany (`dodaj_szablon`).
                            "okres_od": (termin.replace(day=1).isoformat() if szablon.okres_regula else None),
                            "okres_do": (termin.isoformat() if szablon.okres_regula else None),
                            # Odpowiedzi na JST i GV z szablonu; brak (`None`) odmawia wystawienia planu.
                            "jst": szablon.jst,
                            "jst_nip": szablon.jst_nip,
                            "jst_nazwa": szablon.jst_nazwa,
                            "gv": szablon.gv,
                            "gv_nip": szablon.gv_nip,
                            "gv_nazwa": szablon.gv_nazwa,
                            # Szablon cykliczny jest krajowy (tryb_vat zna tylko
                            # 'vat' i 'zwolniony_113'), więc nagłówek walutowy
                            # ma te same wartości, które `faktury wystaw`
                            # przyjmuje domyślnie w wierszu poleceń; formularz
                            # przy zatwierdzeniu wymaga go jawnie.
                            "waluta": "PLN",
                            "nabywca_kod_kraju": "PL",
                            "nabywca_rodzaj_id": "nip",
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


def wymagaj_ksiegowania_przychodu_przed_numerem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    data_sprzedazy: date,
    data_wystawienia: date,
    okresowa: bool,
) -> None:
    """Odmowy księgowania przychodu z planu, które na zwykłej drodze
    przychodzą dopiero PO wysyłce do KSeF. Zamknięty okres przychodu pyta
    JEDEN predykat dla obu torów
    (`uslugi.zamkniecie_okresu.czy_miesiac_zamkniety`). Bramka końca działalności
    (`uslugi.kpir.wymagaj_przed_zakonczeniem`) obowiązuje obie formy. Dopiero potem, na torze KPiR,
    brak remanentu początkowego roku przychodu i miesiąc KPiR; podatnik na ryczałcie KPiR nie prowadzi,
    więc te dwie odmowy go nie dotyczą (`podatki.profil.forma_ryczalt_dnia`).

    Tor ksiąg pyta o miesiąc DATY SPRZEDAŻY, bo dekretacja spółki
    (`uslugi.ksiegi_dokumenty.zadekretuj_fakture_sprzedazy`) wybiera okres
    obrotowy po `data_operacji = data_sprzedazy`, a odmowa zamkniętego
    okresu (`ksiegi.okres_zamkniety`) pada u niej dopiero PO rezerwacji
    numeru i wysyłce — pytanie przed numerem osłania tamten koniec drogi.
    Tor KPiR liczy przychód tak samo jak
    `uslugi.faktury.zaksieguj_przychod_z_faktury` (art. 14 ust. 1c PIT)
    i woła te same funkcje co `kpir.model.zaksieguj_przychod`.
    Wołana PRZED rezerwacją numeru i przed oznaczeniem planu."""
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.ksiegi import model as ksiegi_model
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.podatki.momenty import data_przychodu_pit, okres_miesieczny
    from eliczydlo.uslugi import ksiegi_dokumenty, zamkniecie_okresu
    from eliczydlo.uslugi.kpir import wymagaj_przed_zakonczeniem

    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        miesiac = data_sprzedazy.strftime("%Y-%m")
        if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
            raise FakturyError(
                f"Miesiąc {miesiac} należy do zamkniętego okresu obrotowego — "
                "faktura z planu nie dostałaby dekretu, bo dekretacja odmawia "
                "księgowania w zamkniętym okresie. Odmawam przed rezerwacją "
                "numeru. Dokument dotyczący zamkniętego okresu księguje się "
                "w okresie bieżącym.",
                kod="kartoteka.plan_okres_zamkniety",
            )
        # Brak okresu obejmującego datę nie jest „zamkniętym” (`czy_miesiac_zamkniety` daje wtedy False),
        # a dekretacja i tak odmówi po wysyłce. Odmowa `okres_nieznany` stoi więc przed numerem.
        ksiegi_model.wymagaj_okres_otwarty(conn, data_sprzedazy)
        return
    dzien = data_przychodu_pit(data_sprzedazy, data_wystawienia, okresowa=okresowa)
    wymagaj_przed_zakonczeniem(cfg, conn, dzien)
    if podatki_profil.forma_ryczalt_dnia(conn, dzien):
        return
    kpir_model.wymagaj_remanent(conn, dzien.year)
    kpir_model.wymagaj_miesiac_otwarty(conn, okres_miesieczny(dzien))


def porzuc_plan(conn: sqlite3.Connection, plan_id: int, *, kontekst: Kontekst) -> fak_kartoteka.PlanFaktury:
    """Jawne odrzucenie planu przez właściciela (`porzucona`). Plan `wystawiana`
    bez faktury (przerwane przed numerem) porzuca się od razu. Plan `wystawiana`
    Z fakturą nie: faktura mogła już wyjść do KSeF, więc rozstrzyga ją
    `wznow_plan_faktury`. Plan `wystawiona` albo `odrzucona` już JEST fakturą
    (albo odmową KSeF) i porzucić się nie da."""
    with operacja(conn, kontekst), transakcja(conn):
        plan = _plan_lub_odmowa(conn, plan_id)
        if plan.status not in ("czeka", "wystawiana"):
            raise FakturyError(
                f"Plan nr {plan_id} jest w stanie {plan.status!r} — porzucić "
                "można plan `czeka` albo zablokowany `wystawiana`.",
                kod="kartoteka.stan_bez_zmiany",
            )
        if plan.status == "wystawiana" and plan.faktura_id is not None:
            raise FakturyError(
                f"Plan nr {plan_id} ma fakturę w toku wystawiania (id={plan.faktura_id}) "
                "i nie wolno go porzucić: faktura mogła już wyjść do KSeF. "
                f"Wznów plan: `faktury plan wznow --id {plan_id}`.",
                kod="kartoteka.plan_ma_fakture",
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


def migawka_ksef(conn: sqlite3.Connection) -> tuple[int, int]:
    """Liczniki, po których widać, czy wysyłka albo zapis faktury ruszyły
    od tej chwili: liczba prób wysyłki i liczba faktur poza stanem
    `robocza`. Nic nie kasuje wierszy w tych tabelach ani nie cofa statusu
    do `robocza`, więc zmiana licznika zawsze oznacza ruch do przodu."""
    proby = conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0]
    poza_robocza = conn.execute(
        "SELECT COUNT(*) FROM faktura_sprzedazy WHERE status <> 'robocza'"
    ).fetchone()[0]
    return int(proby), int(poza_robocza)


def _zapisz_powrot_do_czeka(conn: sqlite3.Connection, plan_id: int, *, powod: str) -> bool:
    """Zapis `wystawiana` -> `czeka` z wyczyszczeniem powiązania z fakturą
    (plan `czeka` nie ma faktury). Wołający trzyma transakcję. Zwraca, czy
    stan się zmienił."""
    cur = conn.execute(
        "UPDATE plan_faktury SET status = 'czeka', faktura_id = NULL, numer = NULL, "
        "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE id = ? AND status = 'wystawiana'",
        (plan_id,),
    )
    if not cur.rowcount:
        return False
    dziennik.zapisz(
        conn,
        operacja="plan_faktury_cofniety",
        encja="plan_faktury",
        encja_id=plan_id,
        dane_przed={"status": "wystawiana"},
        dane_po={"status": "czeka", "powod": powod},
    )
    return True


def cofnij_plan_do_czeka(
    conn: sqlite3.Connection, plan_id: int, *, powod: str, kontekst: Kontekst
) -> None:
    """Jawny powrót planu `wystawiana` do `czeka`, gdy wiadomo, że faktura do
    KSeF nie doszła (albo nigdy nie wyszła): `wznow_plan_faktury` po
    rozstrzygnięciu. Tylko z tym dowodem; bez niego plan zostaje `wystawiana`.

    Szkic z próbą wysyłki nie wraca do `czeka`: czyszczenie `faktura_id` zostawiłoby plan bez
    związku z fakturą, którą można wysłać ponownie, a następne zatwierdzenie wystawiłoby drugą."""
    with operacja(conn, kontekst), transakcja(conn):
        plan = _plan_lub_odmowa(conn, plan_id)
        if plan.faktura_id is not None and ksef_proba.ma_probe(conn, plan.faktura_id):
            raise FakturyError(
                f"Plan nr {plan_id} ma szkic {plan.numer} z próbą wysyłki, więc nie wraca do `czeka`. "
                f"Ponów wysyłkę: `python -m eliczydlo faktury ponow-wysylke --id {plan.faktura_id}`, "
                f"a potem wznów plan: `faktury plan wznow --id {plan_id}`.",
                kod="kartoteka.cofnij_z_proba",
            )
        if not _zapisz_powrot_do_czeka(conn, plan_id, powod=powod):
            raise FakturyError(
                f"Plan nr {plan_id} nie jest w trakcie wystawiania, więc nie ma czego cofnąć.",
                kod="kartoteka.zly_stan_planu",
            )


def cofnij_wystawianie_przed_ksef(
    conn: sqlite3.Connection,
    plan_id: int,
    migawka: tuple[int, int],
    *,
    kontekst: Kontekst,
) -> None:
    """Powrót `wystawiana` -> `czeka`, gdy wystawienie padło PRZED wysyłką do
    KSeF i nic nie wyszło poza niedokończonym szkicem. Jeśli wysyłka się
    zaczęła albo faktura wyszła z `robocza`, plan zostaje `wystawiana` do
    jawnego rozstrzygnięcia. Błąd samego sprawdzenia albo cofnięcia też
    zostawia `wystawiana` (stan bezpieczny); oryginalny wyjątek wystawienia idzie
    dalej z adaptera, a nie błąd cofnięcia."""
    try:
        with operacja(conn, kontekst), transakcja(conn):
            if migawka_ksef(conn) != migawka:
                return
            _zapisz_powrot_do_czeka(conn, plan_id, powod="awaria przed wysyłką do KSeF")
    except Exception:
        return


def zwiaz_plan_z_faktura(conn: sqlite3.Connection, plan_id: int, numer: str) -> None:
    """Zapisuje, która faktura należy do planu w trakcie wystawiania.

    `wystaw` rezerwuje numer (wiersz `robocza`) i dopiero potem buduje treść
    przez `zbuduj_dane(numer)`; PRÓBA KSeF otwiera się po tym, więc
    wpisany tu związek przychodzi przed jakąkolwiek wysyłką. Bez niego
    plan `wystawiana` nie wie, którą fakturę sprawdzić przy wznowieniu.
    Plan jest wyznaczony po numerze, nie po zgadywaniu z ostatniego wiersza."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        if wiersz is None:
            raise FakturyError(
                f"Nie ma faktury o numerze {numer} do powiązania z planem nr {plan_id}.",
                kod="kartoteka.brak_faktury",
            )
        # Idempotentne: `zbuduj_dane` wołane drugi raz (po numerze, przy zapisie rachunku)
        # trafia w ten sam związek. Wtedy nie ma zmiany i nie ma drugiego wpisu dziennika.
        powiazana = conn.execute(
            "SELECT faktura_id FROM plan_faktury WHERE id = ? AND status = 'wystawiana'",
            (plan_id,),
        ).fetchone()
        if powiazana is None:
            raise FakturyError(
                f"Plan nr {plan_id} nie jest w trakcie wystawiania, więc nie wiąże się go z fakturą {numer}.",
                kod="kartoteka.zly_stan_planu",
            )
        if powiazana[0] == wiersz[0]:
            return
        conn.execute(
            "UPDATE plan_faktury SET faktura_id = ?, "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'wystawiana'",
            (wiersz[0], plan_id),
        )
        dziennik.zapisz(
            conn,
            operacja="plan_faktury_powiazany",
            encja="plan_faktury",
            encja_id=plan_id,
            dane_po={"faktura_id": wiersz[0], "numer": numer},
        )


#: Statusy faktury, przy których sprzedaż nie jest w obiegu: KSeF jej nie przyjął i nie ma numeru, który
#: byłby w rejestrze. Pozostałe statusy (`wyslana`, `przyjeta`, `offline`) oznaczają fakturę w obiegu.
_STATUSY_NIE_W_OBIEGU: frozenset[str] = frozenset({"odrzucona"})


def _wymagaj_bez_szkicu_po_probie(conn: sqlite3.Connection, plan_id: int) -> None:
    """Plan `czeka` nie niesie `faktura_id` (cofnięcie go czyści), więc powiązanie z fakturą zostaje tylko w dzienniku
    (`plan_faktury_powiazany`). Gdy któraś z tych faktur jest w obiegu (`wyslana`, `przyjeta`, `offline`) albo jest
    szkicem z próbą wysyłki, zatwierdzenie wystawiłoby drugą fakturę tej samej sprzedaży, więc odmowa przed
    rezerwacją numeru. Faktura `odrzucona` przez KSeF nie jest w obiegu, więc plan można zatwierdzić ponownie.

    Szkic `robocza` bez próby nie wyszedł, więc zatwierdzenie podejmuje ten sam numer i nie dubluje sprzedaży."""
    for (faktura_id,) in conn.execute(
        "SELECT DISTINCT json_extract(dane_po, '$.faktura_id') FROM dziennik_zdarzen "
        "WHERE operacja = 'plan_faktury_powiazany' AND encja = 'plan_faktury' AND encja_id = ?",
        (plan_id,),
    ).fetchall():
        if faktura_id is None:
            continue
        wiersz = conn.execute(
            "SELECT numer, status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is None:
            continue
        numer, status = wiersz[0], wiersz[1]
        if status in _STATUSY_NIE_W_OBIEGU:
            continue
        if status == "robocza" and not ksef_proba.ma_probe(conn, int(faktura_id)):
            continue
        if status == "robocza":
            opis = (
                f"szkic {numer} (id={faktura_id}) ma próbę wysyłki bez wyniku. Ponów wysyłkę: "
                f"`python -m eliczydlo faktury ponow-wysylke --id {faktura_id}`"
            )
        else:
            opis = f"faktura {numer} (id={faktura_id}) ma status {status!r} i jest już w obiegu"
        raise FakturyError(
            f"Plan nr {plan_id} ma już fakturę tej sprzedaży: {opis}. Druga faktura z tego planu "
            "zdublowałaby sprzedaż. Plan nie zostanie zatwierdzony; odrzuć go (`faktury plan odrzuc --id "
            f"{plan_id}`) po wyjaśnieniu tej faktury.",
            kod="kartoteka.szkic_po_probie_planu",
        )


def oznacz_wystawiana(conn: sqlite3.Connection, plan_id: int, *, kontekst: Kontekst) -> None:
    """Przejście `czeka` -> `wystawiana` tuż PRZED krokiem, którego nie
    da się cofnąć (rezerwacja numeru i KSeF). Plan już `wystawiana`
    (drugie polecenie w trakcie) albo rozstrzygnięty jest ODMAWIANY —
    nigdy druga taka sama faktura. Zapis idzie warunkowo
    (`WHERE status = 'czeka'`), więc wyścig dwóch poleceń przechodzi
    najwyżej raz."""
    with operacja(conn, kontekst), transakcja(conn):
        plan = _plan_lub_odmowa(conn, plan_id)
        if plan.status == "czeka":
            _wymagaj_bez_szkicu_po_probie(conn, plan_id)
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
                    f"wznów go: `faktury plan wznow --id {plan_id}` (pyta KSeF, nie wysyła "
                    "faktury ponownie).",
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
