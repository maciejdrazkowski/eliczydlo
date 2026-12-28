"""Zapłaty za faktury sprzedaży na metodzie kasowej (art. 21 ust. 1 ustawy o VAT).

Tu wpisuje się zapłatę spoza wyciągu bankowego: za fakturę sprzedaży (`zaplac_fakture`) i za zakup na metodzie
kasowej nabywcy (`zaplac_zakup`). Zapłaty z dopasowanego wyciągu czyta `podatki.vat_kasowy` z `wyciag_pozycja`. Okno, strona i CLI wołają tę funkcję przez
`klienci.polecenia`, więc każdy klient zapisuje to samo i z tą samą walidacją."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.bank.przelew_mpp import kwoty_pln_zakupu
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import zamkniecie_okresu as uslugi_zamkniecie_okresu
from eliczydlo.uslugi.prawo_odliczenia import data_zaplaty_nie_z_przyszlosci
from eliczydlo.uslugi.wejscie import operacja


def _kwota(tekst: str) -> Decimal:
    """Kwota z pola formularza: `4000`, `4000,00`, `4 000.00`. Zły zapis to odmowa, nie zero."""
    try:
        return parsuj_kwote(tekst)
    except NieprawidloweDaneError:
        raise NieprawidloweDaneError(
            f"Nie czytam kwoty {tekst!r}: podaj kwotę brutto liczbą, np. 4000,00.",
            kod="podatki.vat_kasowy_kwota",
        ) from None


def _sprawdz_brak_wplaty_na_wyciagu(
    conn: sqlite3.Connection, faktura_id: int, data_zaplaty: date, kwota: Decimal, *, sprzedaz: bool
) -> None:
    """Zapłata ręczna o tej samej kwocie i dniu co pozycja wyciągu policzyłaby się dwa razy. Dotyczy to dwóch
    przypadków: pozycja jeszcze niedopasowana, która potem trafi do faktury, i pozycja już przypisana do tej samej faktury
    (FK w wierszu wyciągu albo przydział). Odmowa wskazuje pozycję: dopasować ją zamiast wpisywać ręcznie."""
    for pozycja_id, kwota_wyciagu in conn.execute(
        "SELECT id, kwota FROM wyciag_pozycja WHERE data_waluty = ? AND faktura_sprzedazy_id IS NULL "
        "AND faktura_zakupu_id IS NULL AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_bez_dopasowania) "
        "AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie) "
        "AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup) "
        "AND id NOT IN (SELECT pozycja_id FROM bank_propozycja_decyzja)",
        (data_zaplaty.isoformat(),),
    ).fetchall():
        if Decimal(kwota_wyciagu) == (kwota if sprzedaz else -kwota):
            raise NieprawidloweDaneError(
                f"Na wyciągu jest niedopasowana pozycja nr {pozycja_id} o kwocie {kwota} zł z dnia "
                f"{data_zaplaty.isoformat()}. To prawdopodobnie ta sama wpłata: dopasuj pozycję do faktury "
                "zamiast wpisywać zapłatę ręcznie, bo JPK liczyłby ją dwa razy.",
                kod="podatki.vat_kasowy_wplata_na_wyciagu",
            )
    # Pozycja już przypisana do tej faktury: FK w wierszu wyciągu albo przydział (`wyciag_pozycja_przypisanie` dla
    # sprzedaży, `..._zakup` dla zakupu). Jej kwota złożona do faktury jest już zapłatą, więc ręczna ta sama wpłata
    # liczyłaby ją drugi raz. Przydział znaczy kwotę w groszach, więc porównujemy ją z kwotą zapłaty w groszach."""
    # `zatwierdz_dopasowanie` ustawia pojedynczą fakturę w `wyciag_pozycja.faktura_*_id`, a rozdział wpłaty zapisuje
    # przydziały w tabelach `wyciag_pozycja_przypisanie*`. Sprawdzamy oba miejsca.
    # Przydział to kwota w groszach (`kwota_grosze`) z części wpłaty, więc porównanie idzie kwotą przydziału, nie
    # całego przelewu: przelew 1500 zł rozdzielony na 500 zł i 1000 zł daje przydział 500 zł dla pierwszej faktury.
    # Obie kwoty idą w groszach jako liczby całkowite, żeby porównanie nie zależało od zaokrągleń typu REAL.
    grosze = int(kwota.scaleb(2))
    if sprzedaz:
        przypisane = conn.execute(
            "SELECT id, CAST(ROUND(ABS(CAST(kwota AS REAL)) * 100) AS INTEGER) FROM wyciag_pozycja "
            "WHERE faktura_sprzedazy_id = ? AND data_waluty = ? "
            "UNION ALL "
            "SELECT p.pozycja_id, p.kwota_grosze FROM wyciag_pozycja_przypisanie p "
            "JOIN wyciag_pozycja w ON w.id = p.pozycja_id "
            "WHERE p.faktura_sprzedazy_id = ? AND w.data_waluty = ?",
            (faktura_id, data_zaplaty.isoformat(), faktura_id, data_zaplaty.isoformat()),
        ).fetchall()
    else:
        przypisane = conn.execute(
            "SELECT id, CAST(ROUND(ABS(CAST(kwota AS REAL)) * 100) AS INTEGER) FROM wyciag_pozycja "
            "WHERE faktura_zakupu_id = ? AND data_waluty = ? "
            "UNION ALL "
            "SELECT p.pozycja_id, p.kwota_grosze FROM wyciag_pozycja_przypisanie_zakup p "
            "JOIN wyciag_pozycja w ON w.id = p.pozycja_id "
            "WHERE p.faktura_zakupu_id = ? AND w.data_waluty = ?",
            (faktura_id, data_zaplaty.isoformat(), faktura_id, data_zaplaty.isoformat()),
        ).fetchall()
    for pozycja_id, kwota_wpisu_grosze in przypisane:
        if kwota_wpisu_grosze == grosze:
            raise NieprawidloweDaneError(
                f"Pozycja wyciągu nr {pozycja_id} o kwocie {kwota} zł z dnia {data_zaplaty.isoformat()} jest już "
                "przypisana do tej faktury. To ta sama wpłata: nie wpisuj jej ręcznie, bo JPK liczyłby ją dwa razy.",
                kod="podatki.vat_kasowy_wplata_na_wyciagu",
            )


def zaplac_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    data_zaplaty: date,
    kwota: str,
) -> None:
    """Zapisuje zapłatę brutto `kwota` (tekst z formularza) za fakturę sprzedaży `faktura_id` z dnia `data_zaplaty`.

    Odmowa, gdy faktura nie jest na metodzie kasowej, gdy zapłata przekroczy brutto faktury
    (nadpłata nie daje obowiązku), albo gdy nabywca niebędący czynnym podatnikiem zapłacił po
    180. dniu: obowiązek już powstał tego dnia, więc taka zapłata nie zmienia rozliczenia."""
    kwota_zl = _kwota(kwota)
    if kwota_zl <= 0:
        raise NieprawidloweDaneError(
            "Zapłata musi być dodatnia.", kod="podatki.vat_kasowy_kwota"
        )
    data_zaplaty_nie_z_przyszlosci(data_zaplaty)
    wiersz = conn.execute(
        "SELECT w.kasowa, w.nabywca_czynny, f.brutto, f.data_sprzedazy, f.data_wystawienia, f.numer "
        "FROM rejestr_vat_sprzedaz w JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != 1:
        raise NieprawidloweDaneError(
            f"Faktura nr {faktura_id} nie jest na metodzie kasowej: zapłatę wpisuje się tylko za "
            "fakturę z wierszem kasowym w rejestrze sprzedaży.",
            kod="podatki.vat_kasowy_nie_kasowa",
        )
    nabywca_czynny, brutto, sprzedaz, wystawienie, numer = wiersz[1], Decimal(wiersz[2]), wiersz[3], wiersz[4], wiersz[5]
    if not nabywca_czynny:
        dzien_180 = podatki_vat_kasowy.dzien_180(date.fromisoformat(sprzedaz or wystawienie))
        if data_zaplaty > dzien_180:
            raise NieprawidloweDaneError(
                f"Faktura {numer}: nabywca nie jest czynnym podatnikiem VAT, a zapłata przypada po "
                f"180. dniu ({dzien_180.isoformat()}). Obowiązek powstał tego dnia w całej kwocie, "
                "więc ta zapłata nie zmienia rozliczenia; wpisz ją tylko wtedy, gdy przyszła wcześniej.",
                kod="podatki.vat_kasowy_po_180_dniu",
            )
    with operacja(conn, kontekst), transakcja(conn):
        # Suma i jej sprawdzenie idą w tej samej transakcji co INSERT (BEGIN IMMEDIATE): dwie zapłaty naraz
        # nie mogą obie przejść na stanie sprzed zapisu, bo wtedy JPK liczy nadpłatę.
        zaplacone = sum((kwota for _, kwota in podatki_vat_kasowy.zaplaty_sprzedazy(conn, faktura_id)), Decimal("0"))
        if zaplacone + kwota_zl > brutto:
            raise NieprawidloweDaneError(
                f"Faktura {numer}: brutto {brutto} zł, zapłacone już {zaplacone} zł. Zapłata {kwota} zł "
                "przekroczy wartość faktury, a nadpłata nie daje obowiązku podatkowego.",
                kod="podatki.vat_kasowy_nadplata",
            )
        _sprawdz_brak_wplaty_na_wyciagu(conn, faktura_id, data_zaplaty, kwota_zl, sprzedaz=True)
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
            "VALUES (?, ?, ?)",
            (faktura_id, data_zaplaty.isoformat(), str(kwota_zl)),
        )
        dziennik.zapisz(
            conn,
            operacja="vat_kasowy_zaplata",
            encja="faktura_sprzedazy",
            encja_id=faktura_id,
            dane_po={"data_zaplaty": data_zaplaty.isoformat(), "kwota_brutto": str(kwota_zl)},
        )


def zaplac_zakup(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    data_zaplaty: date,
    kwota: str,
) -> None:
    """Zapisuje zapłatę brutto `kwota` (tekst z formularza) za zakup `faktura_zakupu_id` z dnia `data_zaplaty`,
    gdy nabywca rozlicza zakup na metodzie kasowej (art. 86 ust. 10e ustawy o VAT). Odmowa, gdy zakup nie ma
    wiersza kasowego w rejestrze zakupu albo gdy zapłaty przekroczą brutto faktury."""
    kwota_zl = _kwota(kwota)
    if kwota_zl <= 0:
        raise NieprawidloweDaneError("Zapłata musi być dodatnia.", kod="podatki.vat_kasowy_kwota")
    data_zaplaty_nie_z_przyszlosci(data_zaplaty)
    wiersz = conn.execute(
        "SELECT z.kasowa, f.brutto, f.numer_faktury, f.anulowany_powod FROM rejestr_vat_zakup z "
        "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id WHERE z.faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is not None and wiersz[3] is not None:
        raise NieprawidloweDaneError(
            f"Zakup id={faktura_zakupu_id} jest wycofany ({wiersz[3]}), więc nie ma czego opłacić. Nic nie zapisano.",
            kod="bank.faktura_wycofana",
        )
    if wiersz is None or wiersz[0] != 1:
        raise NieprawidloweDaneError(
            f"Zakup id={faktura_zakupu_id} nie jest na metodzie kasowej nabywcy: zapłatę wpisuje się tylko za "
            "zakup z wierszem kasowym w rejestrze zakupu.",
            kod="podatki.vat_kasowy_zakup_nie_kasowy",
        )
    brutto = Decimal(wiersz[1])
    with operacja(conn, kontekst), transakcja(conn):
        # Ta sama zapłata zapisana już gotówką liczy się w `zaplaty_zakupu` drugi raz, więc odmowa stoi przed wierszem,
        # w tej samej transakcji co INSERT (BEGIN IMMEDIATE). Sprawdza tylko drugą tabelę; powtórka we własnej tabeli zostaje bez zmian.
        gotowka = _gotowka_ta_sama(conn, faktura_zakupu_id, data_zaplaty, kwota_zl)
        if gotowka is not None:
            raise NieprawidloweDaneError(
                f"Zapłata {kwota_zl} zł z {data_zaplaty.isoformat()} za zakup {wiersz[2]} jest już zapisana gotówką bez "
                f"rachunku, wpis nr {gotowka}. Liczy się raz, więc nic nie zapisano. Jeśli wpis nr {gotowka} jest błędny, "
                f"usuń go: `podatki vat-kasowy cofnij --rodzaj bez_rachunku --id {gotowka}`. Jeśli to naprawdę druga "
                f"taka sama rata, cofnij wpis nr {gotowka} tym samym poleceniem i wpisz obie jedną kwotą łączną.",
                kod="podatki.vat_kasowy_juz_zapisana_gotowka",
            )
        # Suma i jej sprawdzenie idą w tej samej transakcji co INSERT (BEGIN IMMEDIATE), jak przy sprzedaży.
        zaplacone = sum(
            (kwota for _, kwota in podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_zakupu_id)), Decimal("0")
        )
        if zaplacone + kwota_zl > brutto:
            raise NieprawidloweDaneError(
                f"Zakup {wiersz[2]}: brutto {brutto} zł, zapłacone już {zaplacone} zł. Zapłata {kwota} zł "
                "przekroczy wartość faktury, a nadpłata nie daje odliczenia.",
                kod="podatki.vat_kasowy_zakup_nadplata",
            )
        _sprawdz_brak_wplaty_na_wyciagu(conn, faktura_zakupu_id, data_zaplaty, kwota_zl, sprzedaz=False)
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
            "VALUES (?, ?, ?)",
            (faktura_zakupu_id, data_zaplaty.isoformat(), str(kwota_zl)),
        )
        dziennik.zapisz(
            conn,
            operacja="vat_kasowy_zaplata_zakup",
            encja="faktura_zakupu",
            encja_id=faktura_zakupu_id,
            dane_po={"data_zaplaty": data_zaplaty.isoformat(), "kwota_brutto": str(kwota_zl)},
        )


def _gotowka_ta_sama(conn: sqlite3.Connection, faktura_zakupu_id: int, data: date, kwota: Decimal) -> int | None:
    """Id wpisu `zaplata_bez_rachunku` z tą samą fakturą, dniem i kwotą, albo `None`. Kwota jest zapisana napisem,
    więc porównanie idzie liczbowo, a znak wchodzi do porównania: ręczny zwrot z kwotą ujemną nie jest
    powtórką dodatniej zapłaty."""
    for zapis_id, kwota_gotowki in conn.execute(
        "SELECT id, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? AND data = ? ORDER BY id",
        (faktura_zakupu_id, data.isoformat()),
    ).fetchall():
        if Decimal(str(kwota_gotowki)) == kwota:
            return int(zapis_id)
    return None


def _czesci_z_tekstu(tekst: str) -> dict[int, Decimal]:
    """Części podziału z tekstu `ID=KWOTA;ID=KWOTA` (id faktury pierwotnej, kwota brutto z groszami). Zły zapis to odmowa."""
    czesci: dict[int, Decimal] = {}
    for para in tekst.split(";"):
        if not para.strip():
            continue
        id_tekst, znak, kwota_tekst = para.partition("=")
        if not znak or not id_tekst.strip().isdigit():
            raise NieprawidloweDaneError(
                f"Część {para.strip()!r} nie ma postaci ID=KWOTA, np. 12=615,00.", kod="podatki.vat_kasowy_podzial"
            )
        id_ = int(id_tekst)
        if id_ in czesci:
            raise NieprawidloweDaneError(
                f"Faktura id={id_} jest w podziale dwa razy.", kod="podatki.vat_kasowy_podzial"
            )
        czesci[id_] = _kwota(kwota_tekst)
    if not czesci:
        raise NieprawidloweDaneError(
            "Podział jest pusty: podaj ID=KWOTA dla każdej faktury pierwotnej.", kod="podatki.vat_kasowy_podzial"
        )
    return czesci


def podziel_korekte_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    korekta_id: int,
    czesci: str,
) -> None:
    """Wpisuje, jaka część kwoty zbiorczej korekty zakupu przypada na każdą fakturę pierwotną, gdy XML korekty nie
    dzieli kwoty (`czesci`: `ID=KWOTA;ID=KWOTA`). Każda część to faktura pierwotna tej korekty, kwota dodatnia z
    groszami, nie większa niż brutto tej faktury, a wszystkie razem równe kwocie korekty. Nowy podział zastępuje
    poprzedni. Okno, strona i CLI `podatki vat-kasowy podziel-korekte` wołają tę samą funkcję."""
    parsowane = _czesci_z_tekstu(czesci)
    wiersz = conn.execute("SELECT brutto, numer_faktury FROM faktura_zakupu WHERE id = ?", (korekta_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury zakupu id={korekta_id}.", kod="podatki.vat_kasowy_zakup_brak")
    kwota_korekty = -Decimal(wiersz[0])
    if kwota_korekty <= 0:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz[1]} nie jest korektą z ujemnym brutto, więc nie ma czego dzielić.",
            kod="podatki.vat_kasowy_podzial",
        )
    pierwotne = {
        id_: brutto for id_, brutto, _ in podatki_vat_kasowy.pierwotne_korekty_zakupu(conn, korekta_id)
    }
    if len(pierwotne) < 2:
        raise NieprawidloweDaneError(
            f"Korekta {wiersz[1]} koryguje jedną fakturę, więc cała jej kwota przypada na nią. Podział nie jest potrzebny.",
            kod="podatki.vat_kasowy_podzial",
        )
    for id_, kwota in parsowane.items():
        if id_ not in pierwotne:
            raise NieprawidloweDaneError(
                f"Faktura id={id_} nie jest fakturą pierwotną korekty {wiersz[1]}.", kod="podatki.vat_kasowy_podzial"
            )
        if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01")):
            raise NieprawidloweDaneError(
                f"Część dla faktury id={id_} musi być dodatnia i podana z groszami.", kod="podatki.vat_kasowy_podzial"
            )
        if kwota > pierwotne[id_]:
            raise NieprawidloweDaneError(
                f"Część {kwota} zł dla faktury id={id_} przekracza jej brutto {pierwotne[id_]} zł.",
                kod="podatki.vat_kasowy_podzial",
            )
    suma = sum(parsowane.values(), Decimal("0"))
    if suma != kwota_korekty:
        raise NieprawidloweDaneError(
            f"Części dają {suma} zł, a korekta {wiersz[1]} ma {kwota_korekty} zł. Suma ma się zgadzać co do grosza.",
            kod="podatki.vat_kasowy_podzial",
        )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute("DELETE FROM podzial_korekty_zakupu WHERE korekta_faktura_zakupu_id = ?", (korekta_id,))
        for id_, kwota in sorted(parsowane.items()):
            conn.execute(
                "INSERT INTO podzial_korekty_zakupu (korekta_faktura_zakupu_id, faktura_zakupu_id, kwota_brutto) "
                "VALUES (?, ?, ?)",
                (korekta_id, id_, f"{kwota:.2f}"),
            )
        dziennik.zapisz(
            conn,
            operacja="podzial_korekty_zakupu",
            encja="faktura_zakupu",
            encja_id=korekta_id,
            dane_po={str(id_): f"{kwota:.2f}" for id_, kwota in sorted(parsowane.items())},
        )


# `bez_rachunku` to zapłata gotówką za zakup (`kontrahenci zaplata-bez-rachunku`): ta sama lista i to samo cofnięcie,
# bo to też zapłata spoza wyciągu, którą JPK liczy w okresie zapłaty.
RodzajZaplaty = Literal["sprzedaz", "zakup", "bez_rachunku"]
_TABELE: dict[RodzajZaplaty, tuple[str, str, str, str, str, str]] = {
    "sprzedaz": (
        "vat_kasowy_zaplata", "faktura_sprzedazy_id", "faktura_sprzedazy", "numer", "data_zaplaty", "kwota_brutto",
    ),
    "zakup": (
        "vat_kasowy_zaplata_zakup", "faktura_zakupu_id", "faktura_zakupu", "numer_faktury", "data_zaplaty", "kwota_brutto",
    ),
    "bez_rachunku": ("zaplata_bez_rachunku", "faktura_zakupu_id", "faktura_zakupu", "numer_faktury", "data", "kwota"),
}


@dataclass(frozen=True)
class ZaplataReczna:
    """Zapłata spoza wyciągu, wpisana przez użytkownika."""

    rodzaj: RodzajZaplaty
    id: int
    faktura_id: int
    numer_faktury: str
    data_zaplaty: str
    kwota_brutto: Decimal
    #: Po cofnięciu: co człowiek ma jeszcze sprawdzić w KPiR. Pusta, gdy nic.
    uwaga: str = ""


def lista_zaplat(conn: sqlite3.Connection) -> tuple[ZaplataReczna, ...]:
    """Zapłaty wpisane ręcznie, sprzedaż i zakup, od najstarszej. Czysty odczyt."""
    wynik: list[ZaplataReczna] = []
    for rodzaj, (tabela, klucz, faktury, numer, kol_data, kol_kwota) in _TABELE.items():
        wynik += [
            ZaplataReczna(rodzaj, int(w[0]), int(w[1]), str(w[2]), str(w[3]), Decimal(str(w[4])))
            for w in conn.execute(
                f"SELECT z.id, z.{klucz}, COALESCE(f.{numer}, 'id ' || f.id), z.{kol_data}, z.{kol_kwota} "
                f"FROM {tabela} AS z JOIN {faktury} AS f ON f.id = z.{klucz}"
            ).fetchall()
        ]
    return tuple(sorted(wynik, key=lambda z: (z.data_zaplaty, z.rodzaj, z.id)))


def _sprawdz_mozna_cofnac_zaplate_bez_rachunku(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, numer_faktury: str, data_zaplaty: str
) -> None:
    """Zapłata gotówką już zasiliła zapisy: miesiąc zamknięty ma pieczęć, a zakup z dekretem w księgach ma zapis,
    którego program nie przepisuje. Wpis KPiR zakupu nie blokuje cofnięcia: zwykły koszt wchodzi w dniu wystawienia
    (art. 22 ust. 6b PIT), a program nie zapisuje w KPiR żadnej zapłaty. Korektę z art. 22p ust. 2 człowiek zapisał
    sam, więc po cofnięciu sprawdza ją w KPiR. Metoda kasowa PIT (art. 22 ust. 4a) przesuwa koszt na zapłatę; program
    tej metody dla działalności nie zna, więc tej odmowy nie ma."""
    if uslugi_zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, data_zaplaty[:7]):
        raise NieprawidloweDaneError(
            f"Zapłata z {data_zaplaty} przypada w zamkniętym miesiącu. Zamkniętego miesiąca nie zmienia się "
            "wstecz: cofnięcie zapłaty gotówką wymagałoby zmiany zamkniętych ksiąg.",
            kod="podatki.vat_kasowy_miesiac_zamkniety",
        )
    # Odmowa z tej samej funkcji co w cofnięciu gotówki w `kontrahenci`: wskazuje `rr cofnij-zaplate`, a zapis RR
    # obejmuje też wystawienie i rozliczenie korekty, nie tylko zapłatę faktury.
    odmowa_rr = uslugi_kontrahenci.komunikat_cofniecia_zaplaty_rr(conn, faktura_id)
    if odmowa_rr is not None:
        raise NieprawidloweDaneError(odmowa_rr, kod="podatki.vat_kasowy_zaplata_rr")
    if ksiegi_dekretacja.faktura_zakupu_ma_dekret(conn, faktura_id):
        raise NieprawidloweDaneError(
            f"Zakup {numer_faktury} ma czynny dekret w księgach. Program nie przepisuje dekretu, więc zapłaty "
            f"z {data_zaplaty} nie cofa; najpierw wystornuj dekret.",
            kod="podatki.vat_kasowy_zaplata_w_ksiegach",
        )


def uwaga_o_korekcie_kosztu(conn: sqlite3.Connection, faktura_id: int, data_zaplaty: str) -> str:
    """Zapłata gotówką za transakcję ponad próg zmniejsza koszt w miesiącu zapłaty (art. 22p ust. 2 ustawy o PIT).
    Tę korektę człowiek wpisuje w KPiR sam, więc po cofnięciu zapłaty sam ją też wycofuje. Zakup bez wpisu KPiR
    nie ma czego korygujeć. Bez kursu nie wiadomo, czy próg przekroczono, więc uwaga zostaje. Wspólna dla cofnięcia z
    `podatki vat-kasowy cofnij` i z `kontrahenci zaplata-bez-rachunku-cofnij`."""
    if not conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ? LIMIT 1", (faktura_id,)
    ).fetchone():
        return ""
    (wystawiona,) = conn.execute("SELECT data_wystawienia FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
    try:
        _, brutto_pln = kwoty_pln_zakupu(conn, faktura_id)
    except BankError:
        pass
    else:
        prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.fromisoformat(wystawiona))
        if brutto_pln <= prog:
            return ""
    return (
        f"Jeśli w KPiR za {data_zaplaty[:7]} jest wpisana korekta kosztu od tej zapłaty (art. 22p ust. 2 ustawy "
        "o PIT), wycofaj ją: program nie zmienia jej sam."
    )


def cofnij_zaplate(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rodzaj: RodzajZaplaty, zaplata_id: int
) -> ZaplataReczna:
    """Usuwa błędnie wpisaną zapłatę. VAT liczy się z zapłat przy każdym JPK, więc następna generacja (przy
    złożonym pliku: korekta) nie ma już tej kwoty. Ślad z datą i kwotą zostaje w dzienniku."""
    with operacja(conn, kontekst), transakcja(conn):
        zaplata = next((z for z in lista_zaplat(conn) if (z.rodzaj, z.id) == (rodzaj, zaplata_id)), None)
        if zaplata is None:
            raise NieprawidloweDaneError(
                f"Nie ma ręcznej zapłaty nr {zaplata_id} ({rodzaj}). Numery pokazuje `podatki vat-kasowy lista`.",
                kod="podatki.vat_kasowy_nieznana_zaplata",
            )
        if rodzaj == "bez_rachunku":
            _sprawdz_mozna_cofnac_zaplate_bez_rachunku(
                cfg, conn, zaplata.faktura_id, zaplata.numer_faktury, zaplata.data_zaplaty
            )
            zaplata = replace(zaplata, uwaga=uwaga_o_korekcie_kosztu(conn, zaplata.faktura_id, zaplata.data_zaplaty))
        conn.execute(f"DELETE FROM {_TABELE[rodzaj][0]} WHERE id = ?", (zaplata_id,))
        dziennik.zapisz(
            conn,
            operacja="vat_kasowy_zaplata_cofnieta",
            encja=_TABELE[rodzaj][2],
            encja_id=zaplata.faktura_id,
            dane_przed={
                "rodzaj": rodzaj,
                "data_zaplaty": zaplata.data_zaplaty,
                "kwota_brutto": str(zaplata.kwota_brutto),
            },
        )
    return zaplata


@dataclass(frozen=True)
class ZakupBezMk:
    """Zakup od dostawcy na metodzie kasowej (`P_16` = 1 w XML), którego wiersz rejestru nie niesie DokumentZakupu MK.
    `powod`: dlaczego program nie uzupełni go poleceniem; `None`, gdy uzupełni."""

    faktura_zakupu_id: int
    numer: str
    okres: str
    kasowa: bool
    powod: str | None


def zakupy_bez_mk(conn: sqlite3.Connection) -> tuple[ZakupBezMk, ...]:
    """Wiersze zakupu z `P_16` = 1 w XML i bez DokumentZakupu, z powodem, gdy naprawa poleceniem się nie da.
    Czyta XML tylko tych faktur, których wiersz nie ma MK. Odczyt, nic nie zapisuje."""
    wynik: list[ZakupBezMk] = []
    kandydaci = conn.execute(
        "SELECT z.faktura_zakupu_id, z.okres, z.kasowa, f.numer_faktury FROM rejestr_vat_zakup z "
        "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE z.dokument_zakupu IS NULL AND z.prawo_do_odliczenia != 'brak' ORDER BY z.okres, z.faktura_zakupu_id"
    ).fetchall()
    for faktura_id, okres, kasowa, numer in kandydaci:
        if faktury_odtworz.odpowiedz_p16_zakupu(conn, faktura_id) is not True:
            continue
        wynik.append(
            ZakupBezMk(
                faktura_zakupu_id=faktura_id,
                numer=str(numer),
                okres=str(okres),
                kasowa=bool(kasowa),
                powod=rv_model.powod_braku_naprawy_mk(conn, faktura_id, str(okres)),
            )
        )
    return tuple(wynik)


ZDANIE_BRAK_ZAKUPOW_BEZ_MK = "Nie ma zakupów od dostawców na metodzie kasowej bez DokumentZakupu MK."


def zdania_zakupow_bez_mk(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Lista zakupów bez MK jako zdania, z poleceniem naprawy albo powodem, dlaczego naprawy nie ma."""
    zakupy = zakupy_bez_mk(conn)
    if not zakupy:
        return (ZDANIE_BRAK_ZAKUPOW_BEZ_MK,)
    zdania: list[str] = []
    for zakup in zakupy:
        opis = (
            f"Zakup {zakup.numer} (faktura #{zakup.faktura_zakupu_id}), okres {zakup.okres}: dostawca na metodzie "
            "kasowej (P_16 = 1), wiersz bez MK."
        )
        if zakup.powod is None:
            zdania.append(f"{opis} Naprawa: `korekty-vat mk uzupelnij --faktura-zakup {zakup.faktura_zakupu_id}`.")
        else:
            zdania.append(f"{opis} Poleceniem się nie naprawi: {zakup.powod}.")
    return tuple(zdania)


def uzupelnij_mk_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
) -> str:
    """Wpisuje `kasowa = 1` i `DokumentZakupu` = MK do wiersza zakupu, którego dostawca jest na metodzie kasowej
    (`P_16` = 1 w XML). Zmienia tylko te dwa pola: kwoty, prawo do odliczenia i wpis KPiR zostają. Bez storna, także
    dla JDG z wpisem KPiR. Odmowa, gdy XML nie mówi P_16 = 1, wiersz ma już inny DokumentZakupu, zakup nie ma
    odliczenia albo `rejestr_vat.powod_braku_naprawy_mk` znajdzie przeszkodę (wycofanie, waluta, okres w JPK)."""
    wiersz = conn.execute(
        "SELECT z.id, z.okres, z.kasowa, z.prawo_do_odliczenia, z.dokument_zakupu, f.numer_faktury "
        "FROM rejestr_vat_zakup z JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE z.faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Zakup id={faktura_zakupu_id} nie ma wiersza rejestru VAT zakupu. Nic nie zapisano.",
            kod="rejestr_vat.brak_wiersza",
        )
    rv_id, okres, kasowa, prawo, dokument, numer = wiersz
    if dokument == "MK" and kasowa == 1:
        return f"Zakup {numer} (#{faktura_zakupu_id}) ma już MK i metodę kasową w wierszu {okres}. Nic nie zmieniono."
    if dokument is not None:
        raise NieprawidloweDaneError(
            f"Zakup {numer} (#{faktura_zakupu_id}) ma w wierszu DokumentZakupu {dokument}. Program nie nadpisuje "
            "cudzego dowodu, więc nic nie zapisano.",
            kod="rejestr_vat.mk_inny_dokument",
        )
    if prawo == "brak":
        raise NieprawidloweDaneError(
            f"Zakup {numer} (#{faktura_zakupu_id}) nie ma prawa do odliczenia, więc nie wchodzi do JPK i nie ma czego "
            "uzupełniać. Nic nie zapisano.",
            kod="rejestr_vat.mk_bez_odliczenia",
        )
    if faktury_odtworz.odpowiedz_p16_zakupu(conn, faktura_zakupu_id) is not True:
        raise NieprawidloweDaneError(
            f"XML zakupu {numer} (#{faktura_zakupu_id}) nie mówi, że dostawca jest na metodzie kasowej (P_16 = 1): "
            "brak pliku, nieczytelny XML albo inna wartość. Program nie zgaduje MK. Nic nie zapisano.",
            kod="rejestr_vat.mk_bez_p16",
        )
    powod = rv_model.powod_braku_naprawy_mk(conn, faktura_zakupu_id, str(okres))
    if powod is not None:
        raise NieprawidloweDaneError(
            f"Zakupu {numer} (#{faktura_zakupu_id}) nie da się uzupełnić: {powod}. Nic nie zapisano.",
            kod="rejestr_vat.mk_nienaprawialne",
        )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "UPDATE rejestr_vat_zakup SET kasowa = 1, dokument_zakupu = 'MK' WHERE id = ?",
            (rv_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_zakup_mk_uzupelnij",
            encja="rejestr_vat_zakup",
            encja_id=rv_id,
            dane_przed={"kasowa": bool(kasowa), "dokument_zakupu": None},
            dane_po={"kasowa": True, "dokument_zakupu": "MK"},
        )
    return (
        f"Zakup {numer} (#{faktura_zakupu_id}) ma DokumentZakupu MK i odliczenie z zapłat w wierszu {okres}. "
        "Kwoty, prawo do odliczenia i wpis KPiR zostają. Bez wpisanej zapłaty ten zakup nie wejdzie do JPK: "
        "zapłaty wpisz `podatki vat-kasowy zaplata-zakup --faktura NR`."
    )
