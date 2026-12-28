"""Sklejka pobrania kursu NBP ze śladem w dzienniku (`uslugi/kursy.py`).

Pobranie kursu to polecenie użytkownika (CLI `kurs nbp`, przycisk w
formularzu importu usług, zadanie kolejki ze strony) i NICZEGO nie
zapisuje do dokumentów: wynik `kursy.nbp.WynikKursu` jest propozycją do
zatwierdzenia. Ślad w dzienniku zdarzeń (operacja `kurs_nbp_pobrano`)
dokumentuje, CO zaproponowano i KIEDY — to jedyne powiązanie między
późniejszym kursem przepisanym do faktury a źródłem, z którego go
przepisano. Kurs niezaakceptowany nie zostawia po sobie niczego poza tym
wpisem.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal

import httpx

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import KursNbp, dzien_kursu_pit, przelicz_na_pln
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.kursy import nbp
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed
from eliczydlo.uslugi.wejscie import operacja


def pobierz_kurs_nbp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    waluta: str,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> nbp.WynikKursu:
    """Kurs średni NBP tabeli A z ostatniego dnia roboczego poprzedzającego
    `na_dzien` (bez podania — dziś; mówią o tym help CLI `kurs nbp` i
    komunikat wyniku), z numerem tabeli i datą publikacji — PROPOZYCJA do
    zatwierdzenia, nigdy zapis do dokumentu. Błąd sieci albo brak tabeli
    wraca w `wynik.blad`, nie wyjątkiem (jak `kontrahenci.bialalista`)."""
    # `cfg` jest tu dla jednolitej sygnatury usług (jak w
    # `uslugi.kontrahenci.sprawdz_i_zapisz_cache`, która też go nie czyta):
    # sieć do NBP nie potrzebuje configu, baza służy dziennikowi.
    with operacja(conn, kontekst):
        dzien = na_dzien or date.today()
        # Sieć przed transakcją: blokada zapisu nie czeka na NBP (jak w `uzupelnij_kurs_zakupu`).
        wynik = nbp.pobierz(waluta, dzien, client=client)
        if wynik.blad is None:
            assert wynik.tabela is not None
            assert wynik.data_publikacji is not None
            assert wynik.kurs is not None
            with transakcja(conn):
                dziennik.zapisz(
                    conn,
                    operacja="kurs_nbp_pobrano",
                    encja="kurs_nbp",
                    dane_po={
                        "waluta": wynik.waluta,
                        "na_dzien": wynik.na_dzien.isoformat(),
                        "tabela": wynik.tabela,
                        "data_publikacji": wynik.data_publikacji.isoformat(),
                        "kurs": str(wynik.kurs),
                        "uwaga": "propozycja do zatwierdzenia; sam nie wchodzi do dokumentów",
                    },
                )
    return wynik


@dataclass(frozen=True)
class WynikUzupelnieniaKursu:
    faktura_zakupu_id: int
    numer_faktury: str
    waluta: str
    #: Kurs PIT faktury (kurs z dnia przed wystawieniem). Gdy był zapisany wcześniej,
    #: `zrodlo` to `zapisany` i wartość pochodzi z bazy.
    kurs: Decimal
    tabela: str
    netto_pln: Decimal
    #: `nbp` gdy kurs pobrano z API NBP na to polecenie, `reczny` gdy człowiek przepisał kurs,
    #: `zapisany` gdy kurs PIT był już w fakturze i tego wywołania nie dotyczył.
    zrodlo: str
    #: Dzień publikacji tabeli. `None` przy wpisie ręcznym albo kursie zapisanym wcześniej.
    data_publikacji: date | None
    #: Kurs VAT (art. 31a ustawy o VAT) zapisany w tym wywołaniu; `None`, gdy dzień tabeli VAT
    #: to dzień tabeli PIT (wtedy rejestr VAT bierze kurs PIT) albo gdy nie był potrzebny.
    kurs_vat: Decimal | None = None
    tabela_vat: str | None = None
    data_publikacji_vat: date | None = None
    #: `True`, gdy wpis zastąpił kurs PIT, który już był w fakturze (poprawka, nie pierwszy wpis).
    poprawiono_pit: bool = False
    #: `True`, gdy wpis zastąpił kurs VAT, który już był w fakturze.
    poprawiono_vat: bool = False

    @property
    def poprawiono(self) -> bool:
        return self.poprawiono_pit or self.poprawiono_vat


def _wymagaj_poprawialnego_kursu(conn: sqlite3.Connection, faktura_id: int, numer: str) -> None:
    """Odmowa, gdy zakup wszedł już do rozliczeń. Sprawdza się przed siecią i ponownie w transakcji zapisu,
    bo między tymi chwilami mogło przyjść księgowanie z innego procesu."""
    if not rv_model.zakup_kurs_mozna_poprawic(conn, faktura_id):
        raise NieprawidloweDaneError(
            f"Faktura {numer} ma już kurs zapisany w rozliczeniach (zaksięgowana, wiersz rejestru VAT albo różnica "
            "kursowa), więc program go nie zmienia.",
            kod="kurs.juz_jest",
        )


def uzupelnij_kurs_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    kurs: Decimal | None = None,
    tabela: str | None = None,
    kurs_vat_reczny: Decimal | None = None,
    tabela_vat_reczna: str | None = None,
    z_nbp: bool = False,
    client: httpx.Client | None = None,
) -> WynikUzupelnieniaKursu:
    """Uzupełnia kurs NBP faktury zakupu w walucie obcej, którego nie zdążył pobrać odbiór
    z KSeF (NBP nie odpowiedział). Dokładnie jeden tryb: `z_nbp` pobiera kursy z NBP, a `kurs`
    z `tabela` to wpis człowieka z tab NBP i dotyczy tylko kursu PIT (art. 11a ust. 2 PIT,
    dzień roboczy przed wystawieniem).

    Kurs VAT (art. 31a ustawy o VAT) pobiera tryb `z_nbp`, gdy jego dzień tabeli różni się od
    dnia kursu PIT. Rejestr VAT przelicza VAT i netto zakupu właśnie tym kursem, więc bez niego
    zakup się nie zaksięguje. Kurs VAT można też wpisać ręcznie (`kurs_vat_reczny`, `tabela_vat_reczna`),
    tak jak kurs PIT, bo tabela A NBP nie ma walut z tabeli B. Brak kursu albo błąd sieci to odmowa bez zapisu.
    Netto w złotych liczy się tak samo jak przy odbiorze, więc KPiR dostaje tę samą kwotę.

    Wpis ręczny poprawia kurs już zapisany (PIT albo VAT), dopóki zakup nie wszedł do rozliczeń (`rejestr_vat.model.zakup_kurs_mozna_poprawic`).
    Poprawka zapisuje poprzedni kurs w dzienniku. Tryb `z_nbp` nie nadpisuje zapisanego kursu."""
    reczny_pit = kurs is not None or tabela is not None
    reczny_vat = kurs_vat_reczny is not None or tabela_vat_reczna is not None
    if z_nbp and (reczny_pit or reczny_vat):
        raise NieprawidloweDaneError(
            "Podaj albo --z-nbp, albo kurs i tabelę z tab NBP (PIT) i kurs i tabelę VAT wpisane ręcznie, "
            "nie jedno i drugie.",
            kod="kurs.tryb",
        )
    if not z_nbp and not reczny_pit and not reczny_vat:
        raise NieprawidloweDaneError(
            "Podaj --z-nbp albo kurs i tabelę z tab NBP (PIT); dla waluty spoza tabeli A także kurs i tabelę VAT.",
            kod="kurs.tryb",
        )
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT id, numer_faktury, waluta, netto, data_wystawienia, data_wykonania, data_zaplaty, "
            "kurs_nbp, tabela_nbp, netto_pln, kurs_vat, tabela_vat, data_obowiazku "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury zakupu o id={faktura_id}.", kod="kurs.brak_faktury")
    if wiersz["waluta"] == "PLN":
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} jest w złotych, kurs jej nie dotyczy.",
            kod="kurs.faktura_pln",
        )
    pit_zapisany = wiersz["kurs_nbp"] is not None

    # Dzień wykonania z tego samego czytnika co rejestr VAT: zakup z KSeF bez daty czyta XML, a brak albo zły XML to odmowa.
    # Sam ręczny kurs PIT zależy od dnia wystawienia, więc pliku nie potrzebuje i nie dopisuje kursu VAT. O kurs VAT
    # upomni się księgowanie, które czyta ten sam plik.
    try:
        wykonanie = rv_model.data_wykonania_zakupu(conn, faktura_id)
        vat_potrzebny = rv_model.kurs_vat_brakuje(conn, wiersz)
    except ZakupXmlError:
        if z_nbp or reczny_vat:
            raise
        wykonanie = date.fromisoformat(wiersz["data_wystawienia"])
        vat_potrzebny = False
    dni = rv_model.dni_kursu_vat_zakupu(
        date.fromisoformat(wiersz["data_wystawienia"]),
        wykonanie,
        date.fromisoformat(wiersz["data_zaplaty"]) if wiersz["data_zaplaty"] else None,
    )
    # Ręczny wpis poprawia kurs już zapisany, gdy dzień tabeli VAT różni się od dnia PIT (jak przy braku kursu VAT).
    # Poprawkę wolno tylko przed wejściem zakupu do rozliczeń; reszta idzie do zwykłej odmowy niżej.
    poprawka_pit = reczny_pit and pit_zapisany
    kurs_vat_zapisany = wiersz["kurs_vat"] is not None
    poprawka_vat = reczny_vat and kurs_vat_zapisany and dni.dzien_tabeli_vat != dni.dzien_tabeli_pit
    # Zapisany kurs VAT z nieaktualnym dniem obowiązku zastępuje też pobranie z NBP, więc idzie przez tę samą blokadę.
    nadpisanie_vat_nbp = z_nbp and vat_potrzebny and kurs_vat_zapisany
    nadpisuje = poprawka_pit or poprawka_vat or nadpisanie_vat_nbp
    if nadpisuje:
        _wymagaj_poprawialnego_kursu(conn, faktura_id, wiersz["numer_faktury"])
    vat_potrzebny = vat_potrzebny or poprawka_vat
    pit_potrzebny = not pit_zapisany or poprawka_pit
    if reczny_vat and not vat_potrzebny:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} nie potrzebuje kursu VAT: "
            "brak VAT do przeliczenia (usługa zwolniona) albo kurs VAT jest już zapisany z dnia obowiązku.",
            kod="kurs.vat_niepotrzebny",
        )
    if pit_potrzebny and not z_nbp and not reczny_pit:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} nie ma kursu PIT: podaj kurs i tabelę z tab NBP albo --z-nbp.",
            kod="kurs.pit_brak",
        )
    if z_nbp and not pit_potrzebny and not vat_potrzebny:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} ma już kurs NBP i kurs VAT, jeśli jest potrzebny; "
            "program nie nadpisuje zapisanych kursów.",
            kod="kurs.juz_jest",
        )

    # Pobranie z sieci przed transakcją: blokada zapisu nie czeka na NBP.
    with operacja(conn, kontekst):
        if pit_potrzebny:
            if z_nbp:
                wynik = nbp.pobierz(wiersz["waluta"], date.fromisoformat(wiersz["data_wystawienia"]), client=client)
                if wynik.blad is not None or wynik.kurs is None or wynik.tabela is None or wynik.data_publikacji is None:
                    raise NieprawidloweDaneError(
                        f"NIE POBRANO kursu {wiersz['waluta']} z NBP: {wynik.blad}. Nic nie zapisano; "
                        "ponów albo wpisz kurs i tabelę z tab NBP.",
                        kod="kurs.nbp_niedostepny",
                    )
                kurs_pit, tabela_pit = wynik.kurs, wynik.tabela
                zrodlo, publikacja = "nbp", wynik.data_publikacji
            else:
                if kurs is None or kurs <= 0:
                    raise NieprawidloweDaneError("Kurs musi być dodatni.", kod="kurs.zle_dane")
                if tabela is None or not tabela.strip():
                    raise NieprawidloweDaneError(
                        "Podaj numer tabeli NBP, np. 173/A/NBP/2026.", kod="kurs.zle_dane"
                    )
                kurs_pit, tabela_pit = kurs, tabela.strip()
                zrodlo, publikacja = "reczny", None
            netto_pln = nbp.przelicz_na_zlote(Decimal(wiersz["netto"]), kurs_pit)
        else:
            kurs_pit = Decimal(str(wiersz["kurs_nbp"]).replace(",", "."))
            tabela_pit = wiersz["tabela_nbp"]
            netto_pln = Decimal(str(wiersz["netto_pln"]))
            zrodlo, publikacja = "zapisany", None

        kurs_vat: Decimal | None = None
        tabela_vat: str | None = None
        publikacja_vat: date | None = None
        if vat_potrzebny and z_nbp:
            wynik_vat = nbp.kurs_dnia(wiersz["waluta"], dni.dzien_tabeli_vat, client=client)
            if wynik_vat.blad is not None or wynik_vat.kurs is None or wynik_vat.tabela is None:
                raise NieprawidloweDaneError(
                    f"NIE POBRANO kursu VAT {wiersz['waluta']} z NBP z dnia {dni.dzien_tabeli_vat.isoformat()}: "
                    f"{wynik_vat.blad}. Nic nie zapisano; ponów polecenie za chwilę.",
                    kod="kurs.nbp_niedostepny",
                )
            kurs_vat, tabela_vat, publikacja_vat = wynik_vat.kurs, wynik_vat.tabela, wynik_vat.data_publikacji
        elif vat_potrzebny and reczny_vat:
            if kurs_vat_reczny is None or kurs_vat_reczny <= 0:
                raise NieprawidloweDaneError("Kurs VAT musi być dodatni.", kod="kurs.zle_dane")
            if tabela_vat_reczna is None or not tabela_vat_reczna.strip():
                raise NieprawidloweDaneError(
                    "Podaj numer tabeli NBP dla kursu VAT, np. 173/A/NBP/2026.", kod="kurs.zle_dane"
                )
            kurs_vat, tabela_vat = kurs_vat_reczny, tabela_vat_reczna.strip()

        with transakcja(conn):
            if nadpisuje:
                _wymagaj_poprawialnego_kursu(conn, faktura_id, wiersz["numer_faktury"])
            if pit_potrzebny:
                kurs_tekst = str(kurs_pit).replace(".", ",")
                zapisano = conn.execute(
                    "UPDATE faktura_zakupu SET kurs_nbp = ?, tabela_nbp = ?, netto_pln = ? "
                    "WHERE id = ? AND kurs_nbp IS ?",
                    (kurs_tekst, tabela_pit, str(netto_pln), faktura_id, wiersz["kurs_nbp"]),
                ).rowcount
                # Sieć trwa poza transakcją, więc drugie uzupełnienie tej faktury mogło zapisać kurs
                # w międzyczasie. Wtedy UPDATE nic nie zmienia: odmowa wycofuje transakcję, a dziennik
                # nie dostaje wpisu o kursie, którego nie ma w bazie.
                if zapisano != 1:
                    raise NieprawidloweDaneError(
                        f"Faktura {wiersz['numer_faktury']} dostała kurs NBP w czasie tego uzupełniania, "
                        "więc nic nie zapisano. Program nie nadpisuje zapisanego kursu.",
                        kod="kurs.juz_jest",
                    )
                dziennik.zapisz(
                    conn,
                    operacja="faktura_zakupu_kurs_uzupelniony",
                    encja="faktura_zakupu",
                    encja_id=faktura_id,
                    dane_przed=(
                        {
                            "kurs_nbp": wiersz["kurs_nbp"],
                            "tabela_nbp": wiersz["tabela_nbp"],
                            "netto_pln": wiersz["netto_pln"],
                        }
                        if poprawka_pit
                        else None
                    ),
                    dane_po={
                        "kurs_nbp": kurs_tekst,
                        "tabela_nbp": tabela_pit,
                        "netto_pln": str(netto_pln),
                        "zrodlo": zrodlo,
                        "data_publikacji": publikacja.isoformat() if publikacja else None,
                    },
                )
            if kurs_vat is not None:
                kurs_vat_tekst = str(kurs_vat).replace(".", ",")
                # Dzień obowiązku zapisany obok kursu: zapłata przesuwająca obowiązek unieważnia kurs.
                conn.execute(
                    "UPDATE faktura_zakupu SET kurs_vat = ?, tabela_vat = ?, data_obowiazku = ? WHERE id = ?",
                    (kurs_vat_tekst, tabela_vat, dni.obowiazek.isoformat(), faktura_id),
                )
                dziennik.zapisz(
                    conn,
                    operacja="faktura_zakupu_kurs_vat_uzupelniony",
                    encja="faktura_zakupu",
                    encja_id=faktura_id,
                    dane_przed=(
                        {
                            "kurs_vat": wiersz["kurs_vat"],
                            "tabela_vat": wiersz["tabela_vat"],
                            "data_obowiazku": wiersz["data_obowiazku"],
                        }
                        if kurs_vat_zapisany
                        else None
                    ),
                    dane_po={
                        "kurs_vat": kurs_vat_tekst,
                        "tabela_vat": tabela_vat,
                        "dzien_tabeli_vat": dni.dzien_tabeli_vat.isoformat(),
                        "data_obowiazku": dni.obowiazek.isoformat(),
                        "data_publikacji": publikacja_vat.isoformat() if publikacja_vat else None,
                    },
                )

    return WynikUzupelnieniaKursu(
        faktura_zakupu_id=faktura_id,
        numer_faktury=wiersz["numer_faktury"],
        waluta=wiersz["waluta"],
        kurs=kurs_pit,
        tabela=tabela_pit,
        netto_pln=netto_pln,
        zrodlo=zrodlo,
        data_publikacji=publikacja,
        kurs_vat=kurs_vat,
        tabela_vat=tabela_vat,
        data_publikacji_vat=publikacja_vat,
        poprawiono_pit=poprawka_pit,
        poprawiono_vat=nadpisanie_vat_nbp or poprawka_vat,
    )


@dataclass(frozen=True)
class WynikUzupelnieniaKursuSprzedazy:
    faktura_id: int
    numer_faktury: str
    waluta: str
    kurs: Decimal
    tabela: str
    data_publikacji: date
    netto_pln_kpir: Decimal


def uzupelnij_kurs_sprzedazy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    z_nbp: bool = False,
    client: httpx.Client | None = None,
) -> WynikUzupelnieniaKursuSprzedazy:
    """Uzupełnia kurs KPiR faktury sprzedaży w walucie obcej, wystawionej bez niego: usługi okresowej wystawionej
    przed końcem okresu (art. 14 ust. 1e PIT). Kurs to średni kurs NBP z dnia przed dniem uzyskania przychodu
    (art. 11a ust. 1 PIT), czyli tabeli, której przed końcem okresu jeszcze nie było. Program bierze ją z NBP
    i sprawdza jej dzień publikacji. Wpis ręczny nie niesie daty publikacji, więc bez `z_nbp` nie ma kursu, który
    program może sprawdzić, i polecenie odmawia.

    Zapisuje kurs, tabelę, datę publikacji i netto w złotych dla KPiR. Wpis do KPiR dopisuje
    `faktury dokoncz-ksiegowanie`. Kurs VAT zapisany przy wystawieniu zostaje bez zmian."""
    if not z_nbp:
        raise NieprawidloweDaneError(
            "Kurs faktury sprzedaży bierze się z tabeli NBP: podaj --z-nbp. Wpis ręczny nie niesie daty publikacji, "
            "a faktura bez niej nie ma kursu, który program sprawdzi.",
            kod="kurs.tryb",
        )
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT numer, waluta, data_wystawienia, data_sprzedazy, usluga_okresowa, kurs_pit_nbp, status "
            "FROM faktura_sprzedazy WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury sprzedaży o id={faktura_id}.", kod="kurs.brak_faktury")
    if wiersz["waluta"] == "PLN":
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer']} jest w złotych, kurs jej nie dotyczy.", kod="kurs.faktura_pln"
        )
    if wiersz["kurs_pit_nbp"] is not None:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer']} ma już kurs KPiR; program nie nadpisuje zapisanego kursu.",
            kod="kurs.juz_jest",
        )
    if not wiersz["usluga_okresowa"]:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer']} nie jest usługą okresową, więc kurs KPiR zapisuje się przy wystawieniu. "
            "Kursu nie uzupełnia się później.",
            kod="kurs.nie_okresowa",
        )
    if wiersz["status"] not in ("wyslana", "przyjeta", "offline"):
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer']} nie jest wysłana do KSeF (status {wiersz['status']!r}), więc nie ma "
            "czego księgować.",
            kod="kurs.zla_faktura",
        )
    data_wystawienia = date.fromisoformat(wiersz["data_wystawienia"])
    data_sprzedazy = date.fromisoformat(wiersz["data_sprzedazy"])
    # Tabela ma dzień z przepisu (ostatni dzień roboczy przed dniem uzyskania przychodu, art. 11a ust. 1 PIT).
    # `kurs_dnia` nie schodzi wstecz, więc brak tej tabeli to odmowa, a nie kurs z innego dnia.
    oczekiwana_tabela = dzien_kursu_pit(data_sprzedazy, data_wystawienia, okresowa=True)

    # Sieć przed transakcją: blokada zapisu nie czeka na NBP (jak w `uzupelnij_kurs_zakupu`).
    with operacja(conn, kontekst):
        wynik = nbp.kurs_dnia(wiersz["waluta"], oczekiwana_tabela, client=client)
        if wynik.blad is not None or wynik.kurs is None or wynik.tabela is None or wynik.data_publikacji is None:
            raise NieprawidloweDaneError(
                f"NIE POBRANO kursu {wiersz['waluta']} z NBP: {wynik.blad}. Nic nie zapisano; ponów polecenie.",
                kod="kurs.nbp_niedostepny",
            )
        if wynik.data_publikacji != oczekiwana_tabela:
            raise NieprawidloweDaneError(
                f"NBP dał tabelę z dnia {wynik.data_publikacji.isoformat()}, a kurs KPiR tej faktury pochodzi z tabeli z "
                f"dnia {oczekiwana_tabela.isoformat()} (ostatni dzień roboczy przed uzyskaniem przychodu, art. 11a ust. 1 "
                "ustawy o PIT). Nic nie zapisano: tabela z właściwego dnia nie jest jeszcze opublikowana.",
                kod="kurs.zla_tabela",
            )
        try:
            kurs = KursNbp(
                waluta=wiersz["waluta"],
                kurs=wynik.kurs,
                tabela=wynik.tabela,
                data_publikacji=wynik.data_publikacji,
            )
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="kurs.zle_dane") from blad

        # Netto w złotych liczy się jak w `DaneFaktury._netto_w_zlotych`: per stawka, z zaokrągleniem do grosza.
        per_stawka: dict[str, Decimal] = {}
        for stawka, netto in conn.execute(
            "SELECT stawka_vat, wartosc_netto FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (faktura_id,)
        ).fetchall():
            per_stawka[stawka] = per_stawka.get(stawka, Decimal("0.00")) + Decimal(str(netto))
        netto_pln = sum((przelicz_na_pln(suma, kurs.kurs) for suma in per_stawka.values()), Decimal("0.00"))

        with transakcja(conn):
            zapisano = conn.execute(
                "UPDATE faktura_sprzedazy SET kurs_pit_nbp = ?, tabela_pit_nbp = ?, data_publikacji_pit_kursu = ?, "
                "netto_pln_kpir = ? WHERE id = ? AND kurs_pit_nbp IS NULL",
                (str(kurs.kurs), kurs.tabela, kurs.data_publikacji.isoformat(), str(netto_pln), faktura_id),
            ).rowcount
            # Sieć trwa poza transakcją, więc drugie uzupełnienie mogło zapisać kurs w międzyczasie.
            if zapisano != 1:
                raise NieprawidloweDaneError(
                    f"Faktura {wiersz['numer']} dostała kurs KPiR w czasie tego uzupełniania, więc nic nie zapisano. "
                    "Program nie nadpisuje zapisanego kursu.",
                    kod="kurs.juz_jest",
                )
            dziennik.zapisz(
                conn,
                operacja="faktura_sprzedazy_kurs_pit_uzupelniony",
                encja="faktura_sprzedazy",
                encja_id=faktura_id,
                dane_po={
                    "kurs_pit_nbp": str(kurs.kurs),
                    "tabela_pit_nbp": kurs.tabela,
                    "data_publikacji_pit_kursu": kurs.data_publikacji.isoformat(),
                    "netto_pln_kpir": str(netto_pln),
                },
            )

    return WynikUzupelnieniaKursuSprzedazy(
        faktura_id=faktura_id,
        numer_faktury=wiersz["numer"],
        waluta=wiersz["waluta"],
        kurs=kurs.kurs,
        tabela=kurs.tabela,
        data_publikacji=kurs.data_publikacji,
        netto_pln_kpir=netto_pln,
    )


@dataclass(frozen=True)
class WynikKursuOryginalu:
    """Nowy wpis kursu faktury pierwotnej i poprzedni (`None`, gdy wpisu jeszcze nie było)."""

    wpis: rv_model.KursOryginaluWpisany
    poprzedni: rv_model.KursOryginaluWpisany | None

    @property
    def zdanie_o_zastapieniu(self) -> str | None:
        """Zdanie o zastąpieniu poprzedniego wpisu, `None` przy pierwszym wpisie. CLI, okno i strona biorą je stąd,
        więc tekst jest jeden."""
        if self.poprzedni is None:
            return None
        return (
            f"Zastąpiono poprzedni wpis: PIT {self.poprzedni.kurs_pit}, VAT {self.poprzedni.kurs_vat} "
            f"(tabela {self.poprzedni.tabela_vat}). Nowy wpis: PIT {self.wpis.kurs_pit}, VAT {self.wpis.kurs_vat}."
        )


#: Kod odmów kursu faktury pierwotnej spoza programu. Wspólny dla wszystkich powodów odmowy tej usługi.
_KOD_KURS_ORYGINALU = "kurs.oryginal_korekty"


def zapisz_kurs_oryginalu_korekty(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    kurs_pit: Decimal,
    tabela_pit: str,
    kurs_vat: Decimal,
    tabela_vat: str,
    data_kursu: date,
) -> WynikKursuOryginalu:
    """Zapisuje kurs NBP faktury pierwotnej, której program nie zna, i odnotowuje go w dzienniku.

    Wynik niesie nowy wpis i poprzedni wpis (`None`, gdy to pierwszy); zdanie o zastąpieniu daje `zdanie_o_zastapieniu`.

    Kurs wpisany wcześniej można zastąpić, dopóki korekta nie jest zaksięgowana (wpis KPiR, wiersz rejestru VAT albo
    żywy dekret). Poprzedni wpis idzie do dziennika w `dane_przed`. Odmowa (kod `kurs.oryginal_korekty`), gdy faktura
    nie jest korektą KOR albo KOR_ROZ w walucie obcej z jedną fakturą pierwotną, gdy korekta jest już zaksięgowana, gdy
    oryginał jest w programie, gdy kurs jest niedodatni albo nie przechodzi walidacji. Nic wtedy nie zapisuje. Zapis i
    wpis w dzienniku idą w jednej transakcji."""
    with operacja(conn, kontekst), transakcja(conn):
        numer = _numer_faktury_zakupu(conn, faktura_id)
        _wymagaj_niezaksiegowanej_korekty(conn, faktura_id, numer)
        _wymagaj_oryginalu_spoza_programu(conn, faktura_id, numer)
        wystawienie = date.fromisoformat(
            str(conn.execute("SELECT data_wystawienia FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0])
        )
        _wymagaj_poprawnych_kursow(
            kurs_pit=kurs_pit,
            tabela_pit=tabela_pit,
            kurs_vat=kurs_vat,
            tabela_vat=tabela_vat,
            data_kursu=data_kursu,
            data_wystawienia_korekty=wystawienie,
        )
        # Korekta niezaksięgowana, więc kurs wpisany wcześniej przez człowieka może być zastąpiony (pomyłka w
        # tabeli). Poprzednia wartość idzie do dziennika w `dane_przed`. Kolumn zapisanych przez program tu nie ma: wpis
        # programu odmawia wcześniej, bo oryginal jest wtedy w programie.
        poprzedni = rv_model.wpisany_kurs_oryginalu(conn, faktura_id)
        wpis = rv_model.KursOryginaluWpisany(
            kurs_pit=str(kurs_pit),
            tabela_pit=tabela_pit.strip(),
            kurs_vat=str(kurs_vat),
            tabela_vat=tabela_vat.strip(),
            data_kursu=data_kursu.isoformat(),
        )
        ustaw = (
            "UPDATE faktura_zakupu SET oryginal_kurs_pit = ?, oryginal_tabela_pit = ?, oryginal_kurs_vat = ?, "
            "oryginal_tabela_vat = ?, oryginal_data_kursu = ? WHERE id = ? AND "
        )
        parametry = (wpis.kurs_pit, wpis.tabela_pit, wpis.kurs_vat, wpis.tabela_vat, wpis.data_kursu, faktura_id)
        # Pierwszy wpis ma pięć pustych kolumn; kolejny zastępuje poprzedni, więc warunek sprawdza, że wpis jest.
        if poprzedni is None:
            zapisano = conn.execute(ustaw + "oryginal_kurs_vat IS NULL", parametry).rowcount
        else:
            zapisano = conn.execute(ustaw + "oryginal_kurs_vat IS NOT NULL", parametry).rowcount
        if zapisano != 1:
            raise NieprawidloweDaneError(
                f"Korekta {numer} zmieniła się w trakcie zapisu kursu. Nic nie zostało zapisane.",
                kod=_KOD_KURS_ORYGINALU,
            )
        dziennik.zapisz(
            conn,
            operacja="kurs_oryginalu_korekty_zapisany",
            encja="faktura_zakupu",
            encja_id=faktura_id,
            dane_przed=None if poprzedni is None else asdict(poprzedni),
            dane_po={"numer": numer, **asdict(wpis)},
        )
    return WynikKursuOryginalu(wpis=wpis, poprzedni=poprzedni)


def _numer_faktury_zakupu(conn: sqlite3.Connection, faktura_id: int) -> str:
    wiersz = conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_id}.", kod="kurs.faktura_nieznana")
    return str(wiersz[0])


def _zaksiegowana(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Wpis KPiR, wiersz rejestru VAT albo dekret żywy (roboczy lub zatwierdzony) znaczy, że korekta weszła już do
    ksiąg. Dekret stornowany się nie liczy. Rejestr VAT dokłada się tu, bo po nim program liczy kurs korekty (`utrwal`)."""
    wiersz = conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ? "
        "UNION ALL SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT 1 FROM dekret AS d JOIN dokument AS k ON k.id = d.dokument_id "
        "WHERE k.encja_typ = 'faktura_zakupu' AND k.encja_id = ? AND d.storno_do_dekretu_id IS NULL "
        "AND d.status IN ('roboczy', 'zatwierdzony') LIMIT 1",
        (faktura_id, faktura_id, faktura_id),
    ).fetchone()
    return wiersz is not None


@dataclass(frozen=True)
class FormularzKursuOryginalu:
    """Formularz kursu faktury pierwotnej korekty: bieżący wpis, który nowy zastąpi (`None`, gdy wpisu jeszcze nie ma)."""

    biezacy: rv_model.KursOryginaluWpisany | None


def formularz_kursu_oryginalu(conn: sqlite3.Connection, faktura_id: int) -> FormularzKursuOryginalu | None:
    """Formularz kursu dla każdej niezaksięgowanej korekty w walucie z oryginałem spoza programu, także gdy wpis już jest:
    wtedy formularz pokazuje bieżący wpis i pozwala go zastąpić. `None`, gdy formularza nie ma. Tylko odczyt."""
    # Najpierw reguła, bez kolumn `oryginal_*`: szczegóły każdej faktury zakupu przechodzą tędy, a większość to nie korekty.
    try:
        rv_model.oryginal_korekty_waluty(conn, faktura_id)
    except KsiegiError as blad:
        if blad.kod != rv_model.KOD_KOREKTA_BEZ_ORYGINALU:
            return None
    else:
        return None
    if _zaksiegowana(conn, faktura_id):
        return None
    return FormularzKursuOryginalu(biezacy=rv_model.wpisany_kurs_oryginalu(conn, faktura_id))


def _wymagaj_niezaksiegowanej_korekty(conn: sqlite3.Connection, faktura_id: int, numer: str) -> None:
    """Kurs zapisany po księgowaniu zmieniłby kwoty, których program nie przelicza na nowo, więc odmowa."""
    if _zaksiegowana(conn, faktura_id):
        raise NieprawidloweDaneError(
            f"Korekta {numer} jest już zaksięgowana. Kurs faktury pierwotnej wpisuje się przed księgowaniem. "
            "Nic nie zostało zapisane.",
            kod=_KOD_KURS_ORYGINALU,
        )


def _wymagaj_oryginalu_spoza_programu(conn: sqlite3.Connection, faktura_id: int, numer: str) -> None:
    """Kurs wpisuje się tylko wtedy, gdy program nie zna faktury pierwotnej. Gdy ją zna, kurs bierze się z niej.
    Gdy reguła w ogóle nie dotyczy tej faktury (PLN, inny rodzaj, korekta zbiorcza), wpis nic by nie zmienił."""
    try:
        oryginal = rv_model.oryginal_korekty_waluty(conn, faktura_id)
    except KsiegiError as blad:
        if blad.kod != rv_model.KOD_KOREKTA_BEZ_ORYGINALU:
            raise
        return
    if oryginal is not None:
        raise NieprawidloweDaneError(
            f"Faktura pierwotna korekty {numer} jest w programie (id {oryginal}), więc korekta przelicza się po jej "
            "kursie. Wpis ręczny dotyczy tylko faktury spoza programu. Nic nie zostało zapisane.",
            kod=_KOD_KURS_ORYGINALU,
        )
    raise NieprawidloweDaneError(
        f"Korekta {numer} nie przelicza się po kursie jednej faktury pierwotnej (nie jest KOR ani KOR_ROZ w walucie "
        "obcej albo ma kilka faktur pierwotnych), więc kurs oryginału tu nie dotyczy. Nic nie zostało zapisane.",
        kod=_KOD_KURS_ORYGINALU,
    )


_NUMER_TABELI_NBP = re.compile(r"^\d{1,3}/[ABC]/NBP/\d{4}$")
_MAKS_MIEJSC_KURSU = 8


def _wymagaj_poprawnych_kursow(
    *,
    kurs_pit: Decimal,
    tabela_pit: str,
    kurs_vat: Decimal,
    tabela_vat: str,
    data_kursu: date,
    data_wystawienia_korekty: date,
) -> None:
    """Odmowa zanim cokolwiek zostanie zapisane. Liczba musi być skończona i dodatnia, bez zapisu wykładniczego i z nie
    więcej niż osiem miejscami po przecinku (kurs NBP ma cztery). Numer tabeli ma postać NNN/A|B|C/NBP/RRRR. Data tabeli VAT
    to dzień roboczy, nie późniejszy niż wystawienie korekty: tabela z późniejszego dnia nie mogła być znana."""
    for nazwa, kurs in (("PIT", kurs_pit), ("VAT", kurs_vat)):
        if not kurs.is_finite() or kurs <= 0:
            raise NieprawidloweDaneError(
                f"Kurs {nazwa} musi być dodatni i skończony. Program nie zgaduje kursu. Nic nie zostało zapisane.",
                kod=_KOD_KURS_ORYGINALU,
            )
        wykladnik = kurs.as_tuple().exponent
        if not isinstance(wykladnik, int) or -wykladnik > _MAKS_MIEJSC_KURSU or wykladnik > 0:
            raise NieprawidloweDaneError(
                f"Kurs {nazwa} ma zapis, którego program nie przyjmuje (wykładnik albo więcej niż {_MAKS_MIEJSC_KURSU} "
                "miejsc po przecinku). Wpisz kurs jak w tabeli NBP, np. 4,3100. Nic nie zostało zapisane.",
                kod=_KOD_KURS_ORYGINALU,
            )
    for nazwa, tabela in (("PIT", tabela_pit), ("VAT", tabela_vat)):
        if not _NUMER_TABELI_NBP.match(tabela.strip()):
            raise NieprawidloweDaneError(
                f"Tabela kursu {nazwa} ma postać inną niż NNN/A|B|C/NBP/RRRR, np. 173/A/NBP/2026. Nic nie zostało zapisane.",
                kod=_KOD_KURS_ORYGINALU,
            )
    # Dzień roboczy to ten, który jest ostatnim dniem roboczym przed następnym dniem (ten sam predykat co w terminarzu).
    if ostatni_dzien_roboczy_przed(data_kursu + timedelta(days=1)) != data_kursu:
        raise NieprawidloweDaneError(
            f"Data tabeli kursu VAT {data_kursu.isoformat()} nie jest dniem roboczym, a NBP w takim dniu nie publikuje "
            "tabeli. Nic nie zostało zapisane.",
            kod=_KOD_KURS_ORYGINALU,
        )
    if data_kursu >= data_wystawienia_korekty:
        raise NieprawidloweDaneError(
            f"Data tabeli kursu VAT {data_kursu.isoformat()} musi być wcześniejsza niż wystawienie korekty "
            f"{data_wystawienia_korekty.isoformat()}. Nic nie zostało zapisane.",
            kod=_KOD_KURS_ORYGINALU,
        )
