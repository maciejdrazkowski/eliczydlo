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
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.bledy import BankError
from eliczydlo.faktury import odtworz as faktury_odtworz


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


@dataclass(frozen=True)
class FakturaNieoplacona:
    faktura_id: int
    numer: str
    nabywca_nazwa: str
    brutto: Decimal
    #: Brutto pomniejszone o wpłaty częściowe z wyciągu.
    do_zaplaty: Decimal  # ujemne = nadpłata do zwrotu
    #: Waluta faktury (kod ISO); suma w zł bierze tylko "PLN".
    waluta: str
    data_wystawienia: date
    # Termin z dokumentu faktury; None = brak terminu w XML albo XML
    # nieczytelny — wtedy `powod_bez_terminu` mówi, czego dokładnie brak,
    # a `dni_po_terminie` zostaje None (nie ma od czego liczyć).
    termin_platnosci: date | None
    dni_po_terminie: int | None  # ujemne = jeszcze przed terminem
    powod_bez_terminu: str | None
    #: Ustawione, gdy `do_zaplaty` to pełna należność, bo część wpłat nie daje się przeliczyć na walutę faktury.
    uwaga_pokrycia: str | None = None


@dataclass(frozen=True)
class WplataBezFaktury:
    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    opis: str
    #: Waluta rachunku z kartoteki; `None`, gdy rachunku tam nie ma albo waluta jest nieznana.
    waluta: str | None


@dataclass(frozen=True)
class RaportRozrachunkow:
    dzien_kontrolny: date
    nieoplacone_faktury: tuple[FakturaNieoplacona, ...]
    wplaty_bez_faktury: tuple[WplataBezFaktury, ...]


#: Granica daty, gdy pytanie o resztę nie dotyczy konkretnego dnia: liczy się każda wpłata i korekta.
_BEZ_GRANICY = "9999-12-31"


def reszta_zakupu_do_zaplaty(conn: sqlite3.Connection, faktura_id: int, brutto: Decimal, waluta: str) -> Decimal | None:
    """Ile zostaje do zapłaty za fakturę zakupu w jej walucie, albo `None`, gdy zapłacona. Faktura bez żadnej zapłaty
    ma cały brutto, także ujemny (korekta) i w walucie obcej. Z zapłatą resztę podaje `saldo_zakupu_do_zaplaty`: saldo
    nieznane (`None`) zostawia brutto na liście z uwagą, zero i nadpłata znikają z listy."""
    if not ma_zaplate_zakupu(conn, faktura_id):
        return _dec(brutto)
    saldo = saldo_zakupu_do_zaplaty(conn, faktura_id, brutto, waluta)
    if saldo.saldo is None:
        return _dec(brutto)
    return saldo.saldo if saldo.saldo > 0 else None


class SaldoZakupu(NamedTuple):
    """Saldo faktury zakupu w jej walucie (`saldo`, `None` = brak danych), uwaga z powodem braku danych (`uwaga`)
    i znacznik `zamkniete_w_ksiegach`. Znacznik jest prawdziwy tylko wtedy, gdy zero wynikło z rozliczenia w księgach
    faktury walutowej opłaconej w PLN bez kwoty w walucie faktury."""

    saldo: Decimal | None
    uwaga: str | None
    zamkniete_w_ksiegach: bool


def saldo_zakupu_do_zaplaty(conn: sqlite3.Connection, faktura_id: int, brutto: Decimal, waluta: str) -> SaldoZakupu:
    """Saldo faktury zakupu ze znakiem, w walucie faktury (dla faktury PLN w złotych). Dodatnie: jeszcze do zapłaty.
    Zero: nic nie zostało (gotówką, korektą, wpłatą z wyciągu, przydziałem albo zamknięciem w księgach). Ujemne:
    nadpłata, czyli zapłaty ponad brutto. `None` z uwagą znaczy brak danych: zapłata, której program nie przelicza
    na walutę faktury. Sam `reszta_zakupu_do_zaplaty` zwraca `None` także dla zera i nadpłaty, więc tu zapłaty liczy się ponownie."""
    if (waluta or "").strip().upper() != "PLN":
        return _saldo_zakupu_w_walucie_obcej(conn, faktura_id, brutto, waluta)
    wplacone = [abs(_dec(w[0])) for w in conn.execute(
        "SELECT kwota FROM wyciag_pozycja WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    rozdzielone = [_dec(w[0]).scaleb(-2) for w in conn.execute(
        "SELECT kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    )]
    reczne = _reczne_zaplaty_zakupu(conn, faktura_id)
    rozliczone = _rozliczone_spoza_przydzialow(conn, "faktura_zakupu", faktura_id, _BEZ_GRANICY)
    return SaldoZakupu(_dec(brutto) - sum(wplacone + rozdzielone + reczne, Decimal("0")) - rozliczone, None, False)


def _saldo_zakupu_w_walucie_obcej(conn: sqlite3.Connection, faktura_id: int, brutto: Decimal, waluta: str) -> SaldoZakupu:
    """Saldo faktury zakupu w walucie obcej, w jej walucie. Pokrycie liczy się z pozycji, których kwotę da się przenieść
    na walutę faktury: z rachunku w tej walucie wprost, z rachunku w złotych przez `roznica_kursowa.kwota_waluty`.
    Zapłata w złotych bez tej kwoty (rachunek PLN, gotówka, ręczna zapłata kasowa, przydział) pokrywa fakturę, gdy
    jej suma dochodzi do brutto faktury w złotych po kursie VAT (reguła „Do zapłaty”): wtedy saldo zero. Gdy księgi
    zamknęły rozrachunek kwotą pozycji z rachunku w złotych, saldo zero i znacznik zamknięcia. W pozostałych
    przypadkach saldo nieznane z uwagą: program nie przelicza zapłat kursem własnym."""
    uwaga = "zapłata zakupu w walucie obcej: program nie przelicza, ile pokryła"
    if not ma_zaplate_zakupu(conn, faktura_id):
        return SaldoZakupu(_dec(brutto), None, False)
    pokryte = Decimal("0")
    zlote = Decimal("0")
    for pozycja_id, kwota, rachunek in conn.execute(
        "SELECT id, kwota, rachunek_wlasny FROM wyciag_pozycja WHERE faktura_zakupu_id = ?", (faktura_id,)
    ).fetchall():
        waluta_rachunku = waluta_wyciagu(conn, rachunek) or waluta
        if waluta_rachunku == waluta:
            pokryte += abs(_dec(kwota))
            continue
        roznica = conn.execute(
            "SELECT kwota_waluty FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
        if waluta_rachunku == "PLN" and roznica is not None:
            pokryte += abs(_dec(roznica[0]))
            continue
        if waluta_rachunku != "PLN":
            return SaldoZakupu(None, uwaga, False)
        if _rozliczona_w_ksiegach(conn, faktura_id, pozycja_id, _BEZ_GRANICY, encja_typ="faktura_zakupu"):
            return SaldoZakupu(Decimal("0"), None, True)
        zlote += abs(_dec(kwota))
    zlote += sum(
        (_dec(w[0]).scaleb(-2) for w in conn.execute(
            "SELECT kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
        )),
        Decimal("0"),
    )
    zlote += sum(_reczne_zaplaty_zakupu(conn, faktura_id), Decimal("0"))
    if zlote == 0:
        return SaldoZakupu(_dec(brutto) - pokryte, None, False)
    if pokryte == 0:
        brutto_pln = _brutto_pln_zakupu(conn, faktura_id)
        # Próg w złotych dotyczy brutto faktury pierwotnej. Należność powiększona korektą (większa niż ta faktura)
        # nie ma kwoty w złotych, więc zapłata w złotych jej nie zamyka: saldo nieznane.
        brutto_faktury = _dec(conn.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0])
        if brutto_pln is not None and zlote >= brutto_pln and _dec(brutto) <= brutto_faktury:
            return SaldoZakupu(Decimal("0"), None, False)
    return SaldoZakupu(None, uwaga, False)


#: Pola faktury w `wyciag_pozycja` i tabele przydziałów, osobno dla zakupu i sprzedaży.
_POLA_FAKTURY = {
    "faktura_zakupu": ("faktura_zakupu_id", "wyciag_pozycja_przypisanie_zakup"),
    "faktura_sprzedazy": ("faktura_sprzedazy_id", "wyciag_pozycja_przypisanie"),
}


def rozliczone_spoza_przydzialow_zbiorczo(
    conn: sqlite3.Connection, encja_typ: str, faktura_ids: Sequence[int], granica: str = _BEZ_GRANICY
) -> dict[int, Decimal]:
    """Dla każdej faktury z `faktura_ids`: suma rozliczeń jej rozrachunku z pozycji wyciągu, których ta faktura nie ma
    ani w polu faktury, ani w przydziale. Pozycja przypisana do faktury liczy się już w jej wpłatach, więc tu jej nie ma:
    liczy się raz. Pozycje późniejsze niż `granica` się nie liczą. Kwota w złotych (grosze zapisu przeliczone na złote).
    Jedno zapytanie na całą listę; faktury bez takich rozliczeń nie występują w wyniku."""
    if not faktura_ids:
        return {}
    kolumna, przydzial = _POLA_FAKTURY[encja_typ]
    znaki = ", ".join("?" for _ in faktura_ids)
    wynik: dict[int, Decimal] = {}
    for faktura_id, grosze in conn.execute(
        "SELECT dok.encja_id, COALESCE(SUM(rr.kwota_grosze), 0) FROM rozliczenie_rozrachunku AS rr "
        "JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id "
        "JOIN zapis AS z ON z.id = r.zapis_id "
        "JOIN dekret AS d ON d.id = z.dekret_id "
        "JOIN dokument AS dok ON dok.id = d.dokument_id "
        "JOIN wyciag_pozycja AS p ON p.id = rr.wyciag_pozycja_id "
        f"WHERE dok.encja_typ = ? AND dok.encja_id IN ({znaki}) AND p.data_waluty <= ? "
        f"AND (p.{kolumna} IS NULL OR p.{kolumna} <> dok.encja_id) "
        f"AND NOT EXISTS (SELECT 1 FROM {przydzial} AS a WHERE a.pozycja_id = p.id AND a.{kolumna} = dok.encja_id) "
        "GROUP BY dok.encja_id",
        (encja_typ, *faktura_ids, granica),
    ).fetchall():
        wynik[int(faktura_id)] = _dec(grosze).scaleb(-2)
    return wynik


def _rozliczone_spoza_przydzialow(conn: sqlite3.Connection, encja_typ: str, faktura_id: int, granica: str) -> Decimal:
    """Pojedyncza faktura: ta sama funkcja zbiorcza, bez drugiej drogi do tej samej sumy."""
    return rozliczone_spoza_przydzialow_zbiorczo(conn, encja_typ, [faktura_id], granica).get(faktura_id, Decimal("0"))


def _brutto_pln_zakupu(conn: sqlite3.Connection, faktura_id: int) -> Decimal | None:
    """Brutto faktury zakupu w złotych po kursie VAT, tak jak liczy je reguła „Do zapłaty”. `None`, gdy kursu brak."""
    from eliczydlo.bank import przelew_mpp as bank_przelew_mpp  # import tu: przelew_mpp czyta jpk, a jpk czyta ten moduł

    try:
        return bank_przelew_mpp.kwoty_pln_zakupu(conn, faktura_id)[1]
    except BankError:
        return None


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


def ma_zaplate_zakupu(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura zakupu ma jakąkolwiek zapłatę z tych, które liczy `reszta_zakupu_do_zaplaty`."""
    z_wyciagu = conn.execute(
        "SELECT 1 FROM wyciag_pozycja WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ? LIMIT 1",
        (faktura_id, faktura_id),
    ).fetchone()
    if z_wyciagu is not None or _reczne_zaplaty_zakupu(conn, faktura_id):
        return True
    # Rozliczenie rozrachunku z pozycji bez przypisania też jest zapłatą tej faktury, więc liczy się tą samą funkcją co saldo.
    return _rozliczone_spoza_przydzialow(conn, "faktura_zakupu", faktura_id, _BEZ_GRANICY) != 0


class KandydatZakupu(NamedTuple):
    """Faktura zakupu, z której liczy się grupowanie korekt: id, numer KSeF (do wskazania przez XML) i waluta."""

    id: int
    nr_ksef: str | None
    waluta: str


def korekty_zakupu(conn: sqlite3.Connection, kandydaci: Sequence[KandydatZakupu]) -> dict[int, list[int]]:
    """Korekty zakupu wskazujące jedną z kandydujących faktur: id pierwotnej -> id korekt. Wskazanie to
    `NrKSeFFaKorygowanej` z XML korekty. Gdy XML podaje więcej niż jedno wskazanie, numer nie trafia w dokładnie
    jedną kandydującą fakturę tej samej waluty, albo XML nie czyta się, korekta zostaje samodzielna: program nie
    zgaduje, którą fakturę koryguje. Korekta korekty nie składa się w łańcuch."""
    po_nr_ksef: dict[str, list[int]] = {}
    for k in kandydaci:
        if k.nr_ksef:
            po_nr_ksef.setdefault(k.nr_ksef, []).append(k.id)
    waluty = {k.id: k.waluta for k in kandydaci}
    zakupy = faktury_odtworz.zakupy_xml(conn, [k.id for k in kandydaci])
    wskazania: dict[int, int] = {}
    for k in kandydaci:
        zakup = zakupy.get(k.id)
        # Plik XML czyta się tylko u korekt i u wierszy bez zapisanego rodzaju (dane spoza KSeF). Faktura z innym rodzajem
        # z KSeF nie jest korektą, więc jej plik nie wskazuje innej faktury i nie trzeba go otwierać.
        if zakup is None or (
            zakup.rodzaj_faktury is not None and zakup.rodzaj_faktury not in faktury_odtworz.RODZAJE_KOREKTY_W_BAZIE
        ):
            continue
        try:
            numery = faktury_odtworz.korygowane_z_zakupu(zakup)
        except (ValueError, OSError):
            continue
        if len(numery) != 1 or numery[0] is None:
            continue
        kandydaci_wskazania = po_nr_ksef.get(numery[0], [])
        if len(kandydaci_wskazania) != 1 or kandydaci_wskazania[0] == k.id or waluty[kandydaci_wskazania[0]] != k.waluta:
            continue
        wskazania[k.id] = kandydaci_wskazania[0]
    grupy: dict[int, list[int]] = {}
    for korekta_id, pierwotna_id in wskazania.items():
        if pierwotna_id not in wskazania:
            grupy.setdefault(pierwotna_id, []).append(korekta_id)
    return grupy


def reszta_do_zaplaty(
    conn: sqlite3.Connection,
    faktura: sqlite3.Row,
    dzien: date | None = None,
    *,
    korekty_do: date | None = None,
) -> tuple[Decimal | None, str | None]:
    """Kwota, której na fakturę jeszcze nie wpłacono, w walucie faktury, i uwaga. `None` zamiast kwoty znaczy,
    że nie ma czego płacić (faktura opłacona, skorygowana do zera albo nadpłacona). `dzien=None` liczy wszystkie
    wpłaty i korekty, bez granicy daty. `korekty_do` ogranicza tylko korekty do daty wystawienia, zostawiając wpłaty
    bez granicy: limit nadpłaty przy nowej wpłacie liczy korekty wystawione do jej daty waluty, a nie późniejsze."""
    reszta, _, _, uwaga = _naleznosc_faktury(conn, faktura, dzien, korekty_do)
    return reszta, uwaga


def saldo_faktury_sprzedazy(
    conn: sqlite3.Connection, faktura: sqlite3.Row, *, korekty_do: date | None = None
) -> tuple[Decimal | None, str | None]:
    """Saldo faktury sprzedaży ze znakiem, w jej walucie, liczone jak `reszta_do_zaplaty` (wszystkie wpłaty, korekty do
    `korekty_do`). Dodatnie: jeszcze do zapłaty. Zero: nic nie zostało. Ujemne: nadpłata. `None` z uwagą znaczy, że program
    nie wie, ile pokryła wcześniejsza zapłata, więc nie ma z czym porównać nowej."""
    reszta, _, nadplata, uwaga = _naleznosc_faktury(conn, faktura, None, korekty_do)
    if uwaga is not None:
        return None, uwaga
    if nadplata is not None:
        return -nadplata, None
    return (Decimal("0") if reszta is None else reszta), None


def _naleznosc_faktury(
    conn: sqlite3.Connection,
    faktura: sqlite3.Row,
    dzien: date | None,
    korekty_do: date | None = None,
) -> tuple[Decimal | None, bool, Decimal | None, str | None]:
    """Cztery wyniki: kwota z `reszta_do_zaplaty`, czy korekty bez własnej płatności są już w tej należności,
    kwota nadpłaty do zwrotu (albo `None`) i uwaga z `reszta_do_zaplaty`.

    Należność to brutto faktury z jej korektami bez własnej płatności, bo jedna wpłata zamyka je razem,
    a przed wpłatą korekta wchodzi w tę kwotę zamiast dodawać się drugi raz jako osobna pozycja. Każda wpłata
    liczy się w walucie faktury: z rachunku w tej samej walucie kwotą wyciągu, z rachunku w złotych za fakturę
    w walucie obcej częścią zapisaną przy różnicy kursowej (`roznica_kursowa.kwota_waluty`). Gdy takiej części
    nie ma w bazie albo rachunek jest w innej walucie, program nie wie, ile wpłata pokryła: wtedy faktura
    zostaje na liście w swojej kwocie z uwagą, a korekty są osobnymi pozycjami. Gdy taką zapłatę zamknęły
    księgi handlowe, faktura znika z listy, a korekty zostają osobnymi pozycjami.

    Nadpłata to wpłaty (z przydziałami rozdzielonej wpłaty) ponad należność po korektach zmniejszających.
    Korekty wchodzą w nią, więc nie są osobnymi pozycjami, a na liście pojawia się kwota do zwrotu."""
    brutto = _dec(faktura["brutto"])
    # Stan na `dzien`: wpłata z późniejszej daty waluty jeszcze nie zapłaciła, a korekta
    # wystawiona później jeszcze nie należy do tej należności.
    granica = _BEZ_GRANICY if dzien is None else dzien.isoformat()
    granica_korekt = granica if korekty_do is None else korekty_do.isoformat()
    wplaty = conn.execute(
        "SELECT id, kwota, rachunek_wlasny FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id = ? AND data_waluty <= ?",
        (faktura["id"], granica),
    ).fetchall()
    waluta = faktura["waluta"]
    korekty = conn.execute(
        "SELECT brutto FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? "
        "AND status IN ('przyjeta', 'wyslana', 'offline') AND data_wystawienia <= ? "
        "AND id NOT IN (SELECT faktura_sprzedazy_id FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id IS NOT NULL AND data_waluty <= ?) "
        "AND id NOT IN (SELECT a.faktura_sprzedazy_id FROM wyciag_pozycja_przypisanie a "
        "JOIN wyciag_pozycja p ON p.id = a.pozycja_id WHERE p.data_waluty <= ?) "
        "AND id NOT IN (SELECT faktura_sprzedazy_id FROM vat_kasowy_zaplata WHERE data_zaplaty <= ?)",
        (faktura["id"], granica_korekt, granica, granica, granica),
    ).fetchall()
    naleznosc = brutto + sum((_dec(k["brutto"]) for k in korekty), Decimal("0"))
    pokryte = Decimal("0")
    # Przydziały rozdzielonej wpłaty (`bank.dopasowanie.rozdziel_wplate`) są w złotych jak faktura, więc liczą się wprost.
    przydzialy = 0
    for przydzial in conn.execute(
        "SELECT a.kwota_grosze FROM wyciag_pozycja_przypisanie a JOIN wyciag_pozycja p ON p.id = a.pozycja_id "
        "WHERE a.faktura_sprzedazy_id = ? AND p.data_waluty <= ?",
        (faktura["id"], granica),
    ):
        pokryte += Decimal(przydzial[0]).scaleb(-2)
        przydzialy += 1
    # Ręczne zapłaty (ewidencja VAT kasowego) pokrywają fakturę jak wpłaty, ze znakiem brutto faktury.
    kierunek = Decimal("1") if brutto > 0 else Decimal("-1")
    reczne = 0
    for reczna in conn.execute(
        "SELECT kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ? AND data_zaplaty <= ?",
        (faktura["id"], granica),
    ):
        pokryte += kierunek * _dec(reczna[0])
        reczne += 1
    # Rozliczenia rozrachunku z pozycji wyciągu bez przypisania do tej faktury. Tylko PLN: rozliczenie jest w złotych.
    rozliczone = Decimal("0")
    if (waluta or "").strip().upper() == "PLN":
        rozliczone = _rozliczone_spoza_przydzialow(conn, "faktura_sprzedazy", faktura["id"], granica)
    pokryte += rozliczone
    for w in wplaty:
        waluta_rachunku = waluta_wyciagu(conn, w["rachunek_wlasny"]) or waluta
        if waluta_rachunku == waluta:
            pokryte += _dec(w["kwota"])
            continue
        wiersz = conn.execute("SELECT kwota_waluty FROM roznica_kursowa WHERE pozycja_id = ?", (w["id"],)).fetchone()
        if waluta_rachunku == "PLN" and wiersz is not None:
            pokryte += _dec(wiersz["kwota_waluty"])
            continue
        if waluta_rachunku == "PLN" and _rozliczona_w_ksiegach(conn, faktura["id"], w["id"], granica):
            # Księgi handlowe zamykają rozrachunek kwotą w złotych, a różnicę kursową liczą przy domknięciu.
            # Rozrachunek zamknięty w całości to dowód zapłaty tej faktury, nie kwota, której bank nie zna.
            # Korekty nie są częścią tego rozrachunku, więc zostają osobnymi pozycjami.
            return None, False, None, None
        if waluta_rachunku == "PLN":
            uwaga = (
                f"zapłata z rachunku w złotych (pozycja {w['id']}) bez kwoty w walucie faktury: "
                "nie wiadomo, ile pokryła; należność nie została pomniejszona"
            )
        else:
            uwaga = (
                f"zapłata z rachunku w walucie {waluta_rachunku} (pozycja {w['id']}), a faktura w {waluta}: "
                "program nie przelicza między walutami, więc nie wie, ile pokryła"
            )
        return naleznosc, False, None, uwaga
    reszta = naleznosc - pokryte
    if reszta == 0:
        return None, True, None, None
    if (wplaty or przydzialy or reczne or rozliczone) and (reszta > 0) != (brutto > 0):
        # Nadpłata: korekty wchodzą w nią, więc nie są osobnymi pozycjami, a na liście stoi kwota do zwrotu.
        if brutto > 0 and reszta < 0:
            return None, True, -reszta, None
        return None, False, None, None
    return reszta, True, None, None


def _rozliczona_w_ksiegach(
    conn: sqlite3.Connection, faktura_id: int, pozycja_id: int, granica: str, *, encja_typ: str = "faktura_sprzedazy"
) -> bool:
    """Czy pozycja wyciągu zamknęła w księgach CAŁY rozrachunek tej faktury na dzień `granica`. Rozliczenie w księgach
    ma kwotę w złotych (kwota zapisu), więc bank nie zna jej w walucie faktury. Rozrachunek zamknięty w pełni dowodzi
    zapłaty; rozrachunek zamknięty częściowo to nadal należność z resztą. Rozliczenia z późniejszych pozycji
    wyciągu się nie liczą, tak jak wpłaty w reszcie: rozliczenie ręczne bez pozycji liczy się zawsze.

    Przykład: faktura EUR, rozrachunek 4 000,00 zł (zapis), rozliczenie 4 000,00 zł tą pozycją => True.
    Rozliczenie 1 500,00 zł => False. Też 1 500,00 zł tą pozycją i 2 500,00 zł późniejszą pozycją, przy dniu kontrolnym
    przed tą późniejszą => False."""
    return conn.execute(
        "SELECT 1 FROM rozliczenie_rozrachunku AS rr "
        "JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id "
        "JOIN zapis AS z ON z.id = r.zapis_id "
        "JOIN dekret AS d ON d.id = z.dekret_id "
        "JOIN dokument AS dok ON dok.id = d.dokument_id "
        "WHERE rr.wyciag_pozycja_id = ? AND dok.encja_typ = ? AND dok.encja_id = ? "
        "AND (SELECT COALESCE(SUM(x.kwota_grosze), 0) FROM rozliczenie_rozrachunku AS x "
        "     LEFT JOIN wyciag_pozycja AS xp ON xp.id = x.wyciag_pozycja_id "
        "     WHERE x.rozrachunek_id = r.id AND (xp.id IS NULL OR xp.data_waluty <= ?)) = ABS(z.kwota_grosze)",
        (pozycja_id, encja_typ, faktura_id, granica),
    ).fetchone() is not None


def _korekta_w_naleznosci(
    conn: sqlite3.Connection,
    korekta: sqlite3.Row,
    naleznosci: dict[int, tuple[Decimal | None, bool, Decimal | None, str | None]],
    dzien: date,
) -> bool:
    """Czy korekta bez własnej płatności na `dzien` jest już wliczona w należność faktury, którą koryguje.
    Wtedy nie ma osobnej pozycji: liczy się ją raz, w należności faktury."""
    korygowana = korekta["koryguje_fakture_id"]
    if korygowana is None or int(korygowana) not in naleznosci:
        return False
    if conn.execute(
        "SELECT 1 FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ? AND data_waluty <= ? "
        "UNION ALL SELECT 1 FROM wyciag_pozycja_przypisanie a JOIN wyciag_pozycja p ON p.id = a.pozycja_id "
        "WHERE a.faktura_sprzedazy_id = ? AND p.data_waluty <= ? "
        "UNION ALL SELECT 1 FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ? AND data_zaplaty <= ?",
        (korekta["id"], dzien.isoformat(), korekta["id"], dzien.isoformat(), korekta["id"], dzien.isoformat()),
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
        "SELECT id, numer, nabywca_nazwa, brutto, waluta, data_wystawienia, koryguje_fakture_id, termin_platnosci "
        "FROM faktura_sprzedazy "
        "WHERE status IN ('przyjeta', 'wyslana', 'offline') AND data_wystawienia <= ? "
        "ORDER BY data_wystawienia, numer",
        (dzien_kontrolny.isoformat(),),
    ).fetchall()

    naleznosci = {int(f["id"]): _naleznosc_faktury(conn, f, dzien_kontrolny) for f in faktury}
    nieoplacone: list[FakturaNieoplacona] = []
    for f in faktury:
        reszta, _, nadplata, uwaga = naleznosci[int(f["id"])]
        if _korekta_w_naleznosci(conn, f, naleznosci, dzien_kontrolny):
            continue
        # Zapłata o nieznanym pokryciu: faktura stoi w swojej kwocie, a jej korekty są osobnymi pozycjami.
        if uwaga is not None:
            kwota_pozycji: Decimal | None = _dec(f["brutto"])
        else:
            kwota_pozycji = reszta if nadplata is None else -nadplata
        if kwota_pozycji is None:
            continue
        data_wyst = date.fromisoformat(f["data_wystawienia"])
        termin: date | None
        powod_bez_terminu: str | None
        try:
            # Termin z kolumny zapisanej przy wystawieniu; XML tylko dla faktur bez niej (starsze, bez terminu).
            if f["termin_platnosci"] is not None:
                termin = date.fromisoformat(f["termin_platnosci"])
            else:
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
                faktura_id=int(f["id"]),
                numer=f["numer"],
                nabywca_nazwa=f["nabywca_nazwa"] or "",
                brutto=_dec(f["brutto"]),
                do_zaplaty=kwota_pozycji,
                waluta=str(f["waluta"]),
                data_wystawienia=data_wyst,
                termin_platnosci=termin,
                dni_po_terminie=(
                    (dzien_kontrolny - termin).days if termin is not None else None
                ),
                powod_bez_terminu=powod_bez_terminu,
                uwaga_pokrycia=uwaga,
            )
        )

    wplaty = conn.execute(
        "SELECT id, data_waluty, kwota, opis, rachunek_wlasny FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id IS NULL AND CAST(kwota AS REAL) > 0 AND data_waluty <= ? "
        "AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie) "
        "AND faktura_zakupu_id IS NULL AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup) "
        # Ruch zaliczki zajmuje wpłatę od dnia, w którym jego dekret jest czynny, a storno zwalnia ją od dnia storna.
        # Dzień kontrolny decyduje więc o tym, co było na liście w tym dniu, a nie stan dzisiejszy.
        "AND id NOT IN (SELECT z.pozycja_id FROM zaliczka_ruch_wyciagu AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE d.status IN ('zatwierdzony', 'stornowany') AND d.storno_do_dekretu_id IS NULL "
        "AND d.data_zaksiegowania <= ? "
        "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.storno_do_dekretu_id = d.id AND s.data_zaksiegowania <= ?)) "
        "ORDER BY data_waluty, id",
        (dzien_kontrolny.isoformat(), dzien_kontrolny.isoformat(), dzien_kontrolny.isoformat()),
    ).fetchall()
    wplaty_bez_faktury = tuple(
        WplataBezFaktury(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
            waluta=waluta_wyciagu(conn, w["rachunek_wlasny"]),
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
        if f.do_zaplaty < 0:
            kwota = f"{-f.do_zaplaty:>12} {waluta} do zwrotu"
        else:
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
            if f.uwaga_pokrycia is not None:
                linie.append(f"      UWAGA: {f.uwaga_pokrycia}")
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
        if f.uwaga_pokrycia is not None:
            linie.append(f"      UWAGA: {f.uwaga_pokrycia}")

    linie.append("")
    linie.append(f"Wpłaty bez przypisanej faktury ({len(raport.wplaty_bez_faktury)}):")
    if not raport.wplaty_bez_faktury:
        linie.append("  (brak)")
    for w in raport.wplaty_bez_faktury:
        etykieta = "waluta nieznana" if w.waluta is None else ("zł" if w.waluta == "PLN" else w.waluta)
        linie.append(f"  #{w.pozycja_id:<6} {w.data_waluty.isoformat()}  {w.kwota:>12} {etykieta}  {w.opis}")

    return "\n".join(linie)
