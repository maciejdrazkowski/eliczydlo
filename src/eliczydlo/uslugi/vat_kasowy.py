"""Zapłaty za faktury sprzedaży na metodzie kasowej (art. 21 ust. 1 ustawy o VAT).

Tu wpisuje się zapłatę spoza wyciągu bankowego: za fakturę sprzedaży (`zaplac_fakture`) i za zakup na metodzie
kasowej nabywcy (`zaplac_zakup`). Zapłaty z dopasowanego wyciągu czyta `podatki.vat_kasowy` z `wyciag_pozycja`. Okno, strona i CLI wołają tę funkcję przez
`klienci.polecenia`, więc każdy klient zapisuje to samo i z tą samą walidacją."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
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


def _zaplacone(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    """Suma zapłat brutto już wpisanych za fakturę: z wyciągu (wpływy) i ręcznych."""
    suma = Decimal("0")
    for (kwota,) in conn.execute(
        "SELECT kwota FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ):
        if Decimal(kwota) > 0:
            suma += Decimal(kwota)
    for (kwota,) in conn.execute(
        "SELECT kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ):
        suma += Decimal(kwota)
    return suma


def _sprawdz_brak_wplaty_na_wyciagu(conn: sqlite3.Connection, data_zaplaty: date, kwota: Decimal, *, sprzedaz: bool) -> None:
    """Zapłata ręczna o tej samej kwocie i dniu co niedopasowana pozycja wyciągu policzyłaby się dwa razy, gdy ta
    pozycja potem trafi do faktury. Odmowa wskazuje pozycję: dopasować ją do faktury zamiast wpisywać ręcznie."""
    for pozycja_id, kwota_wyciagu in conn.execute(
        "SELECT id, kwota FROM wyciag_pozycja WHERE data_waluty = ? AND faktura_sprzedazy_id IS NULL "
        "AND faktura_zakupu_id IS NULL AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_bez_dopasowania)",
        (data_zaplaty.isoformat(),),
    ).fetchall():
        if Decimal(kwota_wyciagu) == (kwota if sprzedaz else -kwota):
            raise NieprawidloweDaneError(
                f"Na wyciągu jest niedopasowana pozycja nr {pozycja_id} o kwocie {kwota} zł z dnia "
                f"{data_zaplaty.isoformat()}. To prawdopodobnie ta sama wpłata: dopasuj pozycję do faktury "
                "zamiast wpisywać zapłatę ręcznie, bo JPK liczyłby ją dwa razy.",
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
        zaplacone = _zaplacone(conn, faktura_id)
        if zaplacone + kwota_zl > brutto:
            raise NieprawidloweDaneError(
                f"Faktura {numer}: brutto {brutto} zł, zapłacone już {zaplacone} zł. Zapłata {kwota} zł "
                "przekroczy wartość faktury, a nadpłata nie daje obowiązku podatkowego.",
                kod="podatki.vat_kasowy_nadplata",
            )
        _sprawdz_brak_wplaty_na_wyciagu(conn, data_zaplaty, kwota_zl, sprzedaz=True)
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
    wiersz = conn.execute(
        "SELECT z.kasowa, f.brutto, f.numer_faktury FROM rejestr_vat_zakup z "
        "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id WHERE z.faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != 1:
        raise NieprawidloweDaneError(
            f"Zakup id={faktura_zakupu_id} nie jest na metodzie kasowej nabywcy: zapłatę wpisuje się tylko za "
            "zakup z wierszem kasowym w rejestrze zakupu.",
            kod="podatki.vat_kasowy_zakup_nie_kasowy",
        )
    brutto = Decimal(wiersz[1])
    with operacja(conn, kontekst), transakcja(conn):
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
        _sprawdz_brak_wplaty_na_wyciagu(conn, data_zaplaty, kwota_zl, sprzedaz=False)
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


RodzajZaplaty = Literal["sprzedaz", "zakup"]
_TABELE: dict[RodzajZaplaty, tuple[str, str, str, str]] = {
    "sprzedaz": ("vat_kasowy_zaplata", "faktura_sprzedazy_id", "faktura_sprzedazy", "numer"),
    "zakup": ("vat_kasowy_zaplata_zakup", "faktura_zakupu_id", "faktura_zakupu", "numer_faktury"),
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


def lista_zaplat(conn: sqlite3.Connection) -> tuple[ZaplataReczna, ...]:
    """Zapłaty wpisane ręcznie, sprzedaż i zakup, od najstarszej. Czysty odczyt."""
    wynik: list[ZaplataReczna] = []
    for rodzaj, (tabela, klucz, faktury, numer) in _TABELE.items():
        wynik += [
            ZaplataReczna(rodzaj, int(w[0]), int(w[1]), str(w[2]), str(w[3]), Decimal(str(w[4])))
            for w in conn.execute(
                f"SELECT z.id, z.{klucz}, COALESCE(f.{numer}, 'id ' || f.id), z.data_zaplaty, z.kwota_brutto "
                f"FROM {tabela} AS z JOIN {faktury} AS f ON f.id = z.{klucz}"
            ).fetchall()
        ]
    return tuple(sorted(wynik, key=lambda z: (z.data_zaplaty, z.rodzaj, z.id)))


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
        conn.execute(f"DELETE FROM {_TABELE[rodzaj][0]} WHERE id = ?", (zaplata_id,))
        dziennik.zapisz(
            conn,
            operacja="vat_kasowy_zaplata_cofnieta",
            encja=_TABELE[rodzaj][2],
            encja_id=zaplata.faktura_id,
            dane_przed={"data_zaplaty": zaplata.data_zaplaty, "kwota_brutto": str(zaplata.kwota_brutto)},
        )
    return zaplata
