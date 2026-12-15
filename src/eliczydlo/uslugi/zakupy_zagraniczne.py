"""Faktura zakupu spoza KSeF od zagranicznego usługodawcy (import usług):
dodanie faktury, koszt w KPiR w złotych i wpisy w rejestrze VAT po obu
stronach — JEDNA funkcja dla wiersza poleceń, okna i strony (reguła 4
`AGENTS.md`).

Wszystko dzieje się w jednej transakcji: koszt w księdze, wiersz zakupu
(K_42/K_43) i wiersz sprzedażowej strony importu (K_27/K_28 albo K_29/K_30)
powstają razem albo wcale. Koszt bez wpisu w rejestrze daje deklarację
niezgodną z księgą, a wpis w rejestrze bez kosztu — podatek naliczony bez
pokrycia w księdze. Odmowa walidacji (brak kursu, data zapłaty inna niż
wystawienia, miesiąc zamknięty, brak remanentu) pada przed zapisem albo
wycofuje cały zapis.

Dostępna tylko dla podmiotu prowadzącego KPiR (`wymagaj_kpir`): tor ksiąg
handlowych nie ma jeszcze dekretu importu usług."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.kpir import opis_kosztu_zakupu, wymagaj_kpir, wymagaj_przed_zakonczeniem
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikZakupuZagranicznego:
    faktura_zakupu_id: int
    kpir_wpis_id: int
    #: Wiersz strony sprzedażowej importu (K_27/K_28 albo K_29/K_30).
    rejestr_import_id: int
    #: Wiersz strony zakupowej (K_42/K_43).
    rejestr_zakup_id: int
    #: Miesiąc księgi i okres VAT (ten sam: data wystawienia = data zapłaty).
    okres: str
    #: Pola JPK_V7M, w które trafił import: 'K_29/K_30' albo 'K_27/K_28'.
    pola_jpk: str
    netto_pln: Decimal
    #: Koszt zapisany w KPiR (netto w złotych, plus polski VAT sprzedawcy
    #: tylko przy wyborze użytkownika).
    koszt_pln: Decimal
    #: VAT należny z importu = VAT naliczony (K_30/K_28 = K_43).
    podatek_import_pln: Decimal
    eksport: list[Path]
    #: Jedyny tekst o koszcie dla CLI, okna i strony (ten sam co przy KSeF).
    opis_kosztu: str


def _opcjonalna_kwota(tekst: str | None) -> Decimal | None:
    if tekst is None or not tekst.strip():
        return None
    return parsuj_kwote(tekst)


def dodaj_i_zaksieguj_zakup_zagraniczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None = None,
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    vat_do_kosztow: bool | None = None,
    opis: str | None = None,
    kolumna_kosztu: str = "15",
    srodek_trwaly: bool = False,
) -> WynikZakupuZagranicznego:
    """Dodaje fakturę zakupu spoza KSeF i księguje ją (KPiR + rejestr VAT).

    Kwoty i kurs przychodzą jako napisy z formularza (przecinek albo kropka);
    `core.kwoty.parsuj_kwote` jest jedynym parserem, więc okno, strona i CLI
    czytają je tak samo. `kwota_netto` to netto z faktury w jej walucie,
    `kwota_vat` — polski VAT wykazany przez zagranicznego sprzedawcę (puste
    albo 0, gdy go nie ma), `vat_do_kosztow` — wybór użytkownika co do
    wliczenia tego VAT do kosztów PIT (wymagany, gdy VAT większy od zera).

    Miesiąc księgi i okres VAT wynikają z daty wystawienia (art. 22 ust. 6b
    ustawy o PIT; obowiązek podatkowy z dniem zapłaty równym wystawieniu).
    Odmowy: `rejestr_vat.zakup_poza_ksef` (dane faktury),
    `KpirError` (kody `kpir.miesiac_zamkniety`, `kpir.remanent_wymagany`),
    `NieprawidloweDaneError` (kod `kwoty.nieprawidlowa_kwota`), `KonfiguracjaError`."""
    wymagaj_kpir(cfg)
    netto = parsuj_kwote(kwota_netto)
    vat = _opcjonalna_kwota(kwota_vat) or Decimal("0")
    kurs = _opcjonalna_kwota(kurs_nbp)

    zakup = import_uslug.przygotuj(
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        data_wystawienia=data_wystawienia,
        data_zaplaty=data_zaplaty,
        waluta=waluta,
        kwota_netto=netto,
        kwota_vat_obcego=vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
        vat_obcy_do_kosztow=vat_do_kosztow,
        opis=opis,
    )
    wymagaj_przed_zakonczeniem(cfg, zakup.data_wystawienia)
    okres = zakup.data_wystawienia.strftime("%Y-%m")

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura_id = import_uslug.zapisz_fakture(conn, zakup, nabywca_nip=cfg.firma_nip)
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_id,
                miesiac=okres,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
            )
            if ksiegowanie is None:
                raise RuntimeError(
                    "Księgowanie faktury spoza KSeF zwróciło brak wpisu — to błąd programu, "
                    "nie danych."
                )
            rejestr_import_id, rejestr_zakup_id = import_uslug.zasilanie_import_uslug(
                conn, faktura_id, srodek_trwaly=srodek_trwaly
            )
        eksport = eksportuj_po_zmianie(cfg, conn, zakup.data_wystawienia.year)

    return WynikZakupuZagranicznego(
        faktura_zakupu_id=faktura_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        rejestr_import_id=rejestr_import_id,
        rejestr_zakup_id=rejestr_zakup_id,
        okres=okres,
        pola_jpk="K_29/K_30" if zakup.dostawca.z_ue else "K_27/K_28",
        netto_pln=zakup.netto_pln,
        koszt_pln=zakup.koszt_pln,
        podatek_import_pln=zakup.podatek_import_pln,
        eksport=eksport,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
    )
