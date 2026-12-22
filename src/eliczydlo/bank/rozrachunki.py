"""Raport rozrachunków — nieopłacone faktury sprzedaży z liczbą dni po
terminie oraz wpłaty bez przypisanej faktury. `zbuduj_raport` zwraca
dane jako dataclass; `sformatuj_tekstowo` jest cienkim formaterem
tekstowym (CLI, patrz README modułu), bez żadnej logiki wyliczeniowej.

## "Opłacona" jest wyprowadzone, nigdy zapisane na fakturze

Zgodnie z ograniczeniem krytycznym modułu `bank` (patrz README.md, sekcja
"Ograniczenie krytyczne" i "Zakres" zadania): moduł nigdy nie modyfikuje
`faktura_sprzedazy`/`faktura_zakupu`. "Faktura opłacona" jest tu zawsze
WYNIKIEM JOIN-a z `wyciag_pozycja.faktura_sprzedazy_id` (ustawianym
wyłącznie przez `bank.dopasowanie`), nigdy osobno przechowywanym stanem.

## Termin płatności pochodzi z dokumentu faktury

Dni po terminie liczy się od terminu zapisanego W FAKTURZE: elementu
FA(3) `Platnosc/TerminPlatnosci/Termin` odczytanego z pliku wskazanego
przez `faktura_sprzedazy.sciezka_xml`
(`faktury.odtworz.termin_platnosci_z_xml`). Faktura bez terminu w
dokumencie zostaje na liście jako BEZ TERMINU, z powodem, i nie dostaje
liczby dni po terminie — program nie zgaduje długości kredytu kupieckiego
(reguła twarda 5 `AGENTS.md`). Wcześniejsza wersja raportu podstawiała
jednolite 14 dni od daty wystawienia, więc faktury bez terminu
wyglądały na przeterminowane, a faktury z dłuższym terminem — na
zapłacone w terminie, choć nieopłacone."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.faktury import odtworz as faktury_odtworz


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


@dataclass(frozen=True)
class FakturaNieoplacona:
    numer: str
    nabywca_nazwa: str
    brutto: Decimal
    #: Brutto pomniejszone o wpłaty częściowe z wyciągu.
    do_zaplaty: Decimal
    #: Waluta faktury (kod ISO); suma w zł bierze tylko "PLN".
    waluta: str
    data_wystawienia: date
    # Termin z dokumentu faktury; None = brak terminu w XML albo XML
    # nieczytelny — wtedy `powod_bez_terminu` mówi, czego dokładnie brak,
    # a `dni_po_terminie` zostaje None (nie ma od czego liczyć).
    termin_platnosci: date | None
    dni_po_terminie: int | None  # ujemne = jeszcze przed terminem
    powod_bez_terminu: str | None


@dataclass(frozen=True)
class WplataBezFaktury:
    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    opis: str


@dataclass(frozen=True)
class RaportRozrachunkow:
    dzien_kontrolny: date
    nieoplacone_faktury: tuple[FakturaNieoplacona, ...]
    wplaty_bez_faktury: tuple[WplataBezFaktury, ...]


def reszta_do_zaplaty(conn: sqlite3.Connection, faktura: sqlite3.Row) -> Decimal | None:
    """Kwota, której na fakturę jeszcze nie wpłacono, albo `None` (nic do zapłaty, nadpłata, wpłata w innej
    walucie)."""
    return _naleznosc_faktury(conn, faktura)[0]


def reszta_zakupu_do_zaplaty(conn: sqlite3.Connection, faktura_id: int, brutto: Decimal, waluta: str) -> Decimal | None:
    """Ile zostaje do zapłaty za fakturę zakupu, albo `None`, gdy zapłacona. Odejmuje wszystkie zapłaty tej faktury:
    wpłaty z pozycji wyciągu (`wyciag_pozycja.faktura_zakupu_id`), przydziały rozdziału
    (`wyciag_pozycja_przypisanie_zakup`), gotówkę (`zaplata_bez_rachunku`) i ręczne zapłaty na metodzie kasowej
    (`vat_kasowy_zaplata_zakup`). Ręczne zapłaty liczą się tak samo jak w `podatki.vat_kasowy.zaplaty_zakupu`, więc
    reszta zgadza się z JPK i z odmową przekroczenia brutto. Jedna zapłata zapisana w obu ręcznych tabelach jest
    tu liczona dwa razy: program tego nie rozstrzyga w odczycie, a blokadę duplikatu trzeba dać przy zapisie.
    Faktura bez żadnej zapłaty ma cały brutto, także w walucie obcej. Z zapłatą resztę liczy się tylko w złotych:
    wpłaty z wyciągu są w walucie rachunku, a gotówka i ręczne zapłaty są w złotych, więc w walucie obcej reszty nie
    da się odjąć i faktura jest `None`."""
    wplacone = [abs(_dec(w[0])) for w in conn.execute(
        "SELECT kwota FROM wyciag_pozycja WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    rozdzielone = [_dec(w[0]).scaleb(-2) for w in conn.execute(
        "SELECT kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    reczne = _reczne_zaplaty_zakupu(conn, faktura_id)
    if not wplacone and not rozdzielone and not reczne:
        return _dec(brutto)
    if (waluta or "").strip().upper() != "PLN":
        return None
    reszta = _dec(brutto) - sum(wplacone + rozdzielone + reczne, Decimal("0"))
    return reszta if reszta > 0 else None


def _reczne_zaplaty_zakupu(conn: sqlite3.Connection, faktura_id: int) -> list[Decimal]:
    """Kwoty zapłat spoza wyciągu za fakturę zakupu w złotych: gotówka z `zaplata_bez_rachunku` i ręczne zapłaty
    z `vat_kasowy_zaplata_zakup`. Bez deduplikacji, bo obie tabele zapisuje się bez wzajemnej blokady, a JPK i
    odmowa przekroczenia sumują je tak samo."""
    gotowka = [_dec(w[0]) for w in conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    kasowe = [_dec(w[0]) for w in conn.execute(
        "SELECT kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    return gotowka + kasowe


def _naleznosc_faktury(conn: sqlite3.Connection, faktura: sqlite3.Row) -> tuple[Decimal | None, bool]:
    """Wynik `reszta_do_zaplaty` oraz czy korekty bez własnej płatności są już w tej należności.

    Należność to brutto faktury z jej korektami bez własnej płatności, bo jedna wpłata zamyka je razem,
    a przed wpłatą korekta wchodzi w tę kwotę zamiast dodawać się drugi raz jako osobna pozycja. Wpłata na
    rachunek w innej walucie niż faktura ją zamyka: ile waluty pokryła, zapisano przy różnicy kursowej,
    a nie tutaj."""
    brutto = _dec(faktura["brutto"])
    wplaty = conn.execute(
        "SELECT kwota, rachunek_wlasny FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (faktura["id"],)
    ).fetchall()
    if any((waluta_wyciagu(conn, w["rachunek_wlasny"]) or faktura["waluta"]) != faktura["waluta"] for w in wplaty):
        return None, True
    korekty = conn.execute(
        "SELECT brutto FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? "
        "AND status IN ('przyjeta', 'wyslana', 'offline') "
        "AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL)",
        (faktura["id"],),
    ).fetchall()
    naleznosc = brutto + sum((_dec(k["brutto"]) for k in korekty), Decimal("0"))
    reszta = naleznosc - sum((_dec(w["kwota"]) for w in wplaty), Decimal("0"))
    if reszta == 0:
        return None, True
    if wplaty and (reszta > 0) != (brutto > 0):
        # Nadpłata: korekta zostaje osobno, bo jest zwrotem, a nie częścią należności.
        return None, False
    return reszta, True


def _korekta_w_naleznosci(
    conn: sqlite3.Connection,
    korekta: sqlite3.Row,
    naleznosci: dict[int, tuple[Decimal | None, bool]],
) -> bool:
    """Czy korekta bez własnej płatności jest już wliczona w należność faktury, którą koryguje. Wtedy nie ma
    osobnej pozycji: liczy się ją raz, w należności faktury."""
    korygowana = korekta["koryguje_fakture_id"]
    if korygowana is None or int(korygowana) not in naleznosci:
        return False
    if conn.execute(
        "SELECT 1 FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (korekta["id"],)
    ).fetchone() is not None:
        return False
    return naleznosci[int(korygowana)][1]


def zbuduj_raport(
    conn: sqlite3.Connection,
    dzien_kontrolny: date,
) -> RaportRozrachunkow:
    """Buduje raport rozrachunków na dany dzień — patrz docstring modułu
    dla zasad "opłacona = JOIN" i "termin z dokumentu faktury"."""
    conn.row_factory = sqlite3.Row

    faktury = conn.execute(
        "SELECT id, numer, nabywca_nazwa, brutto, waluta, data_wystawienia, koryguje_fakture_id "
        "FROM faktura_sprzedazy "
        "WHERE status IN ('przyjeta', 'wyslana', 'offline') ORDER BY data_wystawienia, numer"
    ).fetchall()

    naleznosci = {int(f["id"]): _naleznosc_faktury(conn, f) for f in faktury}
    nieoplacone: list[FakturaNieoplacona] = []
    for f in faktury:
        reszta, _ = naleznosci[int(f["id"])]
        if reszta is None or _korekta_w_naleznosci(conn, f, naleznosci):
            continue
        data_wyst = date.fromisoformat(f["data_wystawienia"])
        try:
            termin = faktury_odtworz.termin_platnosci_z_xml(conn, f["id"])
            powod_bez_terminu = None
        except (ValueError, OSError) as blad:
            # Odmowa czytania terminu (brak pliku, pusta ścieżka, zły XML)
            # nie zrzuca całego raportu: ta faktura zostaje BEZ TERMINU
            # z powodem, pozostałe liczą się normalnie.
            termin = None
            powod_bez_terminu = str(blad)
        if termin is None and powod_bez_terminu is None:
            # Czytanie się udało i XML po prostu nie niesie terminu: faktura
            # bez terminu płatności, raport odmawia liczby dni z powodem.
            powod_bez_terminu = "faktura nie ma elementu TerminPlatnosci w XML"
        nieoplacone.append(
            FakturaNieoplacona(
                numer=f["numer"],
                nabywca_nazwa=f["nabywca_nazwa"] or "",
                brutto=_dec(f["brutto"]),
                do_zaplaty=reszta,
                waluta=str(f["waluta"]),
                data_wystawienia=data_wyst,
                termin_platnosci=termin,
                dni_po_terminie=(
                    (dzien_kontrolny - termin).days if termin is not None else None
                ),
                powod_bez_terminu=powod_bez_terminu,
            )
        )

    wplaty = conn.execute(
        "SELECT id, data_waluty, kwota, opis FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id IS NULL AND CAST(kwota AS REAL) > 0 "
        "ORDER BY data_waluty, id"
    ).fetchall()
    wplaty_bez_faktury = tuple(
        WplataBezFaktury(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
        )
        for w in wplaty
    )

    return RaportRozrachunkow(
        dzien_kontrolny=dzien_kontrolny,
        nieoplacone_faktury=tuple(nieoplacone),
        wplaty_bez_faktury=wplaty_bez_faktury,
    )


def sformatuj_tekstowo(raport: RaportRozrachunkow) -> str:
    """Cienki formater tekstowy (CLI `bank rozrachunki`, patrz README) —
    wyłącznie formatowanie gotowych danych z `zbuduj_raport`, zero
    logiki wyliczeniowej."""
    linie = [f"Rozrachunki na dzień {raport.dzien_kontrolny.isoformat()}", ""]

    linie.append(f"Nieopłacone faktury sprzedaży ({len(raport.nieoplacone_faktury)}):")
    if not raport.nieoplacone_faktury:
        linie.append("  (brak)")
    for f in raport.nieoplacone_faktury:
        waluta = "zł" if f.waluta == "PLN" else f.waluta
        kwota = f"{f.do_zaplaty:>12} {waluta}"
        if f.do_zaplaty != f.brutto:
            kwota += f" (reszta z {f.brutto})"
        # Para (termin, dni) jest pełna albo pusta z konstrukcji w
        # `zbuduj_raport`; sprawdzam oba pola, bo to osobne atrybuty.
        if f.termin_platnosci is None or f.dni_po_terminie is None:
            linie.append(
                f"  {f.numer:<16} {f.nabywca_nazwa:<30} {kwota}  "
                f"BEZ TERMINU — dni po terminie nie liczą się: {f.powod_bez_terminu}"
            )
            continue
        etykieta = (
            f"{f.dni_po_terminie} dni po terminie"
            if f.dni_po_terminie > 0
            else f"termin za {-f.dni_po_terminie} dni"
        )
        linie.append(
            f"  {f.numer:<16} {f.nabywca_nazwa:<30} {kwota}  "
            f"termin {f.termin_platnosci.isoformat()}  ({etykieta})"
        )

    linie.append("")
    linie.append(f"Wpłaty bez przypisanej faktury ({len(raport.wplaty_bez_faktury)}):")
    if not raport.wplaty_bez_faktury:
        linie.append("  (brak)")
    for w in raport.wplaty_bez_faktury:
        linie.append(f"  #{w.pozycja_id:<6} {w.data_waluty.isoformat()}  {w.kwota:>12} zł  {w.opis}")

    return "\n".join(linie)
