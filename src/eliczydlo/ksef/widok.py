"""Widok listy faktur zakupu pobranych z KSeF — ekran Faktury zakupu GUI
(lista pobranych z KSeF, pobranie na żądanie, zaksięgowanie).

Ten moduł NIE zapisuje niczego (funkcja czysto odczytowa) — ten sam wzorzec
co `faktury.widok` i `kpir.widok`: GUI odbiera gotowe
struktury z gotowym `Decimal` i gotowym opisem statusu, nigdy nie
interpretuje kodu statusu ani nie liczy sum samo."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

#: (status_walidacji_xsd, status_ksiegowania) -> opis dla użytkownika.
#: Kwarantanna (błąd XSD) ma pierwszeństwo w opisie — faktura zapisana z
#: `status_walidacji_xsd='blad'` wymaga uwagi niezależnie od stanu
#: księgowania. `status_ksiegowania` jest ustawiane na 'zaksiegowana'
#: przez `kpir.model.zaksieguj_fakture_zakupu`:
#: kolumna istniała w schemacie od migracji 0002, ale żadna funkcja
#: jej dotąd nie ustawiała, patrz odmowa `kpir.faktura_zakupu_juz_zaksiegowana`.
#: Jedyne miejsce tłumaczące statusy na tekst — GUI wyświetla wyłącznie
#: `status_opis`, nigdy nie interpretuje kodów samo.
_OPIS_KSIEGOWANIA: dict[str, str] = {
    "niezaksiegowana": "niezaksięgowana",
    "zaksiegowana": "zaksięgowana",
}


def _opis_statusu(
    status_walidacji_xsd: str,
    status_ksiegowania: str,
    powod_pominiecia: str = "",
    zrodlo: str = "ksef",
) -> str:
    """Kolejność gałęzi jest regułą, nie przypadkiem: kwarantanna XSD
    WYGRYWA z pominięciem. Faktura, której XML nie przeszedł walidacji,
    wymaga uwagi niezależnie od tego, co właściciel postanowił z jej
    księgowaniem — pokazanie „pominięta" zamiast „kwarantanna" ukryłoby
    wadę dowodu za decyzją o dowodzie. Pominięcie wygrywa dopiero
    z „niezaksięgowana", bo tam zastępuje stan, który przestał być
    prawdą o oczekiwaniu."""
    if zrodlo == "poza_ksef":
        # Faktura spoza KSeF nie ma XML, więc nie ma czego walidować; jest
        # księgowana razem z dodaniem (`uslugi.zakupy_zagraniczne`).
        return f"{_OPIS_KSIEGOWANIA.get(status_ksiegowania, status_ksiegowania)} (poza KSeF)"
    if status_walidacji_xsd == "blad":
        return "kwarantanna — błąd walidacji XSD"
    if status_walidacji_xsd == "nieznany":
        return "status walidacji XSD nieznany"
    if powod_pominiecia:
        return f"pominięta — {powod_pominiecia}"
    return _OPIS_KSIEGOWANIA.get(status_ksiegowania, status_ksiegowania)


@dataclass(frozen=True)
class WierszFakturyZakupu:
    id: int
    nr_ksef: str
    numer_faktury: str
    sprzedawca_nip: str | None
    sprzedawca_nazwa: str | None
    data_wystawienia: str
    data_trwalego_zapisu: str
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    status_walidacji_xsd: str
    status_ksiegowania: str
    status_opis: str
    sciezka_xml: str
    #: `True` wyłącznie, gdy faktura przeszła XSD, nie jest jeszcze
    #: zaksięgowana I nie jest pominięta — jedyny stan, w którym przycisk
    #: "Zaksięguj" ekranu ma sens kliknąć (kwarantanna wymaga decyzji
    #: człowieka poza tym ekranem, już zaksięgowana nie może być
    #: zaksięgowana drugi raz, pominięta czeka na `ksef cofnij-pominiecie`).
    mozna_zaksiegowac: bool
    # „nie księguję tej faktury" (migracja 0039,
    #: tabela `pominiecie_faktury_zakupu`). Wartości DOMYŚLNE są tu
    #: świadome: dataklasa jest konstruowana jawnie także poza tym
    #: modułem (`src/tests/test_gui_faktury_zakup.py:138`), a dwa pola
    #: bez domyślnych wywróciłyby tamtą konstrukcję na `TypeError`.
    pominieta: bool = False
    #: Powód pominięcia, pusty gdy `pominieta` jest fałszem. Idzie do
    #: `status_opis` i do eksportu `dane/eksport/faktury-zakup.csv` —
    #: odpowiedź dla urzędu ma istnieć poza plikiem `.db`.
    powod_pominiecia: str = ""
    #: 'ksef' albo 'poza_ksef' (import usług, migracja 0050): druga nie ma
    #: pliku XML, więc ekran nie pokazuje „Pobierz XML".
    zrodlo: str = "ksef"
    #: Faktura KSeF w walucie obcej bez kursu NBP (NBP nie odpowiedział przy odbiorze),
    #: niezaksięgowana i nie pominięta: ekran pokazuje uzupełnienie kursu. Usługa i tak odmówi innym.
    mozna_uzupelnic_kurs: bool = False


def faktury_zakupu_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszFakturyZakupu, ...]:
    """Wszystkie faktury zakupu wystawione w `rok` (wg `data_wystawienia`
    — `faktura_zakupu` nie ma kolumny `rok`, w przeciwieństwie do
    `faktura_sprzedazy`, bo numeracja dostawcy nie jest naszą numeracją),
    najnowsza data trwałego zapisu pierwsza — świeżo pobrane na górze,
    tak jak `faktury.widok.faktury_roku` dla sprzedaży.

    Faktura POMINIĘTA (migracja 0039) zostaje na tej liście — z widocznym
    statusem i powodem, ale bez `mozna_zaksiegowac`. Zniknięcie jej
    z ekranu byłoby ukryciem dowodu, który w KSeF istnieje dalej.

    JAWNA LISTA KOLUMN, nie `SELECT *`: obie złączane tabele mają
    kolumny `id` i `entity_id`, a `sqlite3.Row` odczytany po nazwie ich
    nie rozróżnia — `w["id"]` przy `SELECT *` z `LEFT JOIN` brałby
    którąkolwiek, milcząco."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.id AS id, f.nr_ksef, f.numer_faktury, f.sprzedawca_nip,
               f.sprzedawca_nazwa, f.data_wystawienia, f.data_trwalego_zapisu,
               f.netto, f.vat, f.brutto, f.status_walidacji_xsd,
               f.status_ksiegowania, f.sciezka_xml, f.waluta, f.kurs_nbp,
               f.zrodlo, p.powod AS powod_pominiecia
          FROM faktura_zakupu AS f
          LEFT JOIN pominiecie_faktury_zakupu AS p
                 ON p.faktura_zakupu_id = f.id
         WHERE substr(f.data_wystawienia, 1, 4) = ?
         ORDER BY f.data_trwalego_zapisu DESC, f.id DESC
        """,
        (str(rok),),
    ).fetchall()
    return tuple(
        WierszFakturyZakupu(
            id=w["id"],
            nr_ksef=w["nr_ksef"],
            numer_faktury=w["numer_faktury"],
            sprzedawca_nip=w["sprzedawca_nip"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"],
            data_wystawienia=w["data_wystawienia"],
            data_trwalego_zapisu=w["data_trwalego_zapisu"],
            netto=Decimal(w["netto"]),
            vat=Decimal(w["vat"]),
            brutto=Decimal(w["brutto"]),
            status_walidacji_xsd=w["status_walidacji_xsd"],
            status_ksiegowania=w["status_ksiegowania"],
            status_opis=_opis_statusu(
                w["status_walidacji_xsd"],
                w["status_ksiegowania"],
                w["powod_pominiecia"] or "",
                w["zrodlo"],
            ),
            sciezka_xml=w["sciezka_xml"],
            mozna_zaksiegowac=(
                w["status_walidacji_xsd"] == "ok"
                and w["status_ksiegowania"] == "niezaksiegowana"
                and not w["powod_pominiecia"]
            ),
            pominieta=bool(w["powod_pominiecia"]),
            powod_pominiecia=w["powod_pominiecia"] or "",
            zrodlo=w["zrodlo"],
            mozna_uzupelnic_kurs=(
                w["zrodlo"] == "ksef"
                and w["waluta"] != "PLN"
                and w["kurs_nbp"] is None
                and w["status_ksiegowania"] != "zaksiegowana"
                and not w["powod_pominiecia"]
            ),
        )
        for w in wiersze
    )
