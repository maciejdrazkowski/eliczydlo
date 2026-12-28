"""Procedura OSS, warstwa usług. CLI, okno i strona wołają te same funkcje przez `klienci.polecenia`.

* `zarejestruj` zapisuje rejestrację w procedurze unijnej (art. 130b ustawy o VAT); od tego dnia
  każda sprzedaż WSTO/TBE idzie w kraju konsumenta, a do dnia zakończenia.
* `korekta_rejestracji` poprawia datę rejestracji i datę zakończenia, z wpisem w dzienniku.
* `ustaw_kurs_ebc` wpisuje kurs EBC z ostatniego dnia kwartału do przeliczenia kwot VIU-DO.
* `zapisz_kwote_spoza_faktur` i `usun_kwote_spoza_faktur` wpisują i cofają narastającą kwotę sprzedaży spoza faktur dla progu OSS, z dziennikiem.
* `lista_kwot_spoza_faktur` czyta wpisy za rok bieżący i poprzedni.
* `zloz_deklaracje` odnotowuje złożenie VIU-DO w rejestrze złożeń. Program niczego nie wysyła.
* `deklaracja` i `stan` tylko czytają.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError, OssError, VatJpkError
from eliczydlo.core import dziennik, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import KRAJE_UE
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import czy_numer_im, koniec_kwartalu, koniec_miesiaca, miesiac_po_zakonczeniu, zaokr
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

RODZAJ_ZLOZENIA = "VIU-DO"
RODZAJ_ZLOZENIA_IOSS = "VIOSS-DO"

#: Od 1.01.2027 procedury importu nie stosuje się do podatnika zwolnionego z VAT z art. 113 ust. 1 i 9, art. 113a
#: i 113b (art. 138b ust. 1a ustawy o VAT, dodany art. 1 pkt 12 ustawy z 22.10.2026, Dz.U. 2026 poz. 1509;
#: art. 8 tej ustawy). Kartoteka zna ten stan jako status „zwolniony” albo „niezarejestrowany”. Oba oznaczają
#: brak VAT-R przy zwolnieniu z art. 113 i oba tak samo liczy limit zwolnienia (`uslugi.zwolnienie_vat`).
#: Program nie zna innego powodu bycia poza VAT, więc „niezarejestrowany” czyta się jako zwolnienie z art. 113.
OD_KIEDY_ZWOLNIENIE_WYLACZA_IOSS = date(2027, 1, 1)


def _zwolnienie_art_113(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> bool:
    """Status VAT na `dzien`: profil albo kartoteka spółki, a bez nich config. Nieustalony też odmawia,
    bo program nie wie, czy podmiot nie jest zwolniony."""
    return podatki_profil.status_vat_biezacy(cfg, conn, dzien) in ("zwolniony", "niezarejestrowany", "nieustalony")


def zarejestruj(
    conn: sqlite3.Connection, *, kontekst: Kontekst, data_rejestracji: date, potwierdz_zamkniete: bool = False
) -> WynikZmianyDat:
    """Rejestracja w OSS od `data_rejestracji`. Ponowna rejestracja po zakończeniu to osobny okres, od dnia nie
    wcześniej niż zakończenie poprzedniego. Drugi otwarty okres to odmowa. Nowy okres przelicza wiersze rejestru VAT."""
    with operacja(conn, kontekst), transakcja(conn):
        okresy = sprzedaz.okresy(conn)
        if okresy and okresy[-1][1] is None:
            raise OssError(
                f"Podatnik jest już zarejestrowany w OSS od {okresy[-1][0].isoformat()}. Kolejny okres można "
                "zarejestrować dopiero po zakończeniu tego (`oss korekta`).",
                kod="oss.juz_zarejestrowany",
            )
        poprzedni_koniec = okresy[-1][1] if okresy else None
        if poprzedni_koniec is not None and data_rejestracji < poprzedni_koniec:
            raise OssError(
                f"Nowy okres rejestracji nie może zacząć się przed zakończeniem poprzedniego "
                f"({poprzedni_koniec.isoformat()}).",
                kod="oss.rejestracja_przed_zakonczeniem",
            )
        przed_zmiana = _snapshot(conn)
        cursor = conn.execute(
            "INSERT INTO oss_rejestracja (data_rejestracji) VALUES (?)",
            (data_rejestracji.isoformat(),),
        )
        id_okresu = wymagany_lastrowid(cursor)
        dziennik.zapisz(
            conn,
            operacja="oss_rejestracja_zapisana",
            encja="oss_rejestracja",
            encja_id=id_okresu,
            dane_po={"data_rejestracji": data_rejestracji.isoformat()},
        )
        return _przelicz_po_zmianie_dat(conn, przed=przed_zmiana, potwierdzone=potwierdz_zamkniete)


def korekta_rejestracji(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_rejestracji: date | None = None,
    data_zakonczenia: date | None = None,
    usun_zakonczenie: bool = False,
    potwierdz_zamkniete: bool = False,
) -> WynikZmianyDat:
    """Poprawia daty ostatniego okresu rejestracji w OSS: datę rejestracji, datę zakończenia (pierwszy dzień bez
    rejestracji) albo usuwa zakończenie, wtedy identyfikacja znowu trwa. Zmiana idzie do dziennika z wartościami przed
    i po. Zmiana dat przelicza wiersze rejestru VAT; gdy któryś leży w złożonym okresie, korekta jest odmawiana z listą."""
    if data_zakonczenia is not None and usun_zakonczenie:
        raise OssError(
            "Datę zakończenia podaje się albo usuwa, nie jedno i drugie.", kod="oss.korekta_sprzeczna"
        )
    if data_rejestracji is None and data_zakonczenia is None and not usun_zakonczenie:
        raise OssError(
            "Podaj datę rejestracji, datę zakończenia albo usunięcie zakończenia.", kod="oss.korekta_pusta"
        )
    with operacja(conn, kontekst), transakcja(conn):
        okresy = sprzedaz.okresy(conn)
        if not okresy:
            raise OssError(
                "Podatnik nie jest zarejestrowany w OSS, więc nie ma czego poprawiać. Najpierw `oss zarejestruj`.",
                kod="oss.brak_rejestracji",
            )
        poczatek, koniec = okresy[-1]
        id_okresu = conn.execute(
            "SELECT id FROM oss_rejestracja ORDER BY data_rejestracji DESC LIMIT 1"
        ).fetchone()[0]
        nowy_poczatek = data_rejestracji or poczatek
        nowy_koniec = None if usun_zakonczenie else (data_zakonczenia or koniec)
        poprzedni_koniec = okresy[-2][1] if len(okresy) > 1 else None
        if poprzedni_koniec is not None and nowy_poczatek < poprzedni_koniec:
            raise OssError(
                f"Rejestracja nie może zacząć się przed zakończeniem poprzedniego okresu ({poprzedni_koniec.isoformat()}).",
                kod="oss.rejestracja_przed_zakonczeniem",
            )
        if nowy_koniec is not None and nowy_koniec <= nowy_poczatek:
            raise OssError(
                f"Zakończenie identyfikacji ({nowy_koniec.isoformat()}) musi być późniejsze niż rejestracja "
                f"({nowy_poczatek.isoformat()}).",
                kod="oss.zakonczenie_przed_rejestracja",
            )
        przed = {"data_rejestracji": poczatek.isoformat(), "data_zakonczenia": _iso_lub_brak(koniec)}
        po = {"data_rejestracji": nowy_poczatek.isoformat(), "data_zakonczenia": _iso_lub_brak(nowy_koniec)}
        przed_zmiana = _snapshot(conn)
        conn.execute(
            "UPDATE oss_rejestracja SET data_rejestracji = ?, data_zakonczenia = ? WHERE id = ?",
            (po["data_rejestracji"], po["data_zakonczenia"], id_okresu),
        )
        dziennik.zapisz(
            conn,
            operacja="oss_rejestracja_skorygowana",
            encja="oss_rejestracja",
            encja_id=id_okresu,
            dane_przed=przed,
            dane_po=po,
        )
        return _przelicz_po_zmianie_dat(conn, przed=przed_zmiana, potwierdzone=potwierdz_zamkniete)


def _iso_lub_brak(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


@dataclass(frozen=True)
class ZmianaWiersza:
    """Wiersz rejestru VAT sprzedaży, którego zapisany stan nie zgadza się z tym, co zasilenie zapisze dla bieżących dat
    rejestracji (kwoty K_xx, flagi, okres, netto OSS). `zamkniety` to powód, dla którego program go nie rusza (złożony JPK,
    wysyłka bez wyniku, a przy zmianie dat także złożony VIU-DO); `None` znaczy, że przeliczy."""

    faktura_id: int
    numer: str
    okres: str
    oss_procedura_przed: bool
    oss_procedura_po: bool
    zamkniety: str | None


@dataclass(frozen=True)
class WynikZmianyDat:
    """Co zmiana dat rejestracji zrobiła z wierszami rejestru VAT. `przeliczone` zasilono od nowa. `zostawione` leżą
    w zamkniętym okresie i zostały bez zmian (tylko po potwierdzeniu); są też w dzienniku."""

    przeliczone: tuple[ZmianaWiersza, ...] = ()
    zostawione: tuple[ZmianaWiersza, ...] = ()


def _powod_viu_do(conn: sqlite3.Connection, dzien: date) -> str | None:
    """Czy VIU-DO za kwartał, w którym leży dzień sprzedaży wiersza, jest już złożona. VIU-DO liczy się po dacie
    sprzedaży, więc kwartał bierze się z niej, a nie z okresu wiersza."""
    kwartal = (dzien.month - 1) // 3 + 1
    if uslugi_zlozenia.czy_zlozono(
        conn, kanal="inny", rodzaj=RODZAJ_ZLOZENIA, okres=sprzedaz.okres_viu_do(dzien.year, kwartal)
    ):
        return f"za {kwartal}. kwartał {dzien.year} złożono VIU-DO"
    return None


def _powod_zamkniecia(conn: sqlite3.Connection, wiersz: sqlite3.Row, *, z_viu_do: bool) -> str | None:
    """Dlaczego wiersz nie przelicza się sam: złożono JPK, który go niesie, albo wysyłka JPK nie ma wyniku. Przy zmianie
    dat rejestracji dochodzi jeszcze VIU-DO za kwartał sprzedaży: zmiana dat zmienia procedurę, a VIU-DO liczy się z
    faktur, więc zmiana wiersza rejestru zmieniłaby złożoną deklarację. Przeliczenie wiersza VIU-DO nie rusza.
    Daty sprzedaży są w fakturze, nie w wierszu rejestru."""
    powod = rv_model.powod_zamkniecia_okresu(conn, wiersz["okres"])
    if powod is not None or not z_viu_do:
        return powod
    daty = conn.execute(
        "SELECT data_sprzedazy, data_wystawienia FROM faktura_sprzedazy WHERE id = ?", (wiersz["faktura_sprzedazy_id"],)
    ).fetchone()
    dzien = date.fromisoformat(daty[0] or daty[1])
    return _powod_viu_do(conn, dzien)


#: Kolumny rozliczenia wiersza poza K_xx, po których porównuje się zapisany wiersz z zasileniem.
_KOLUMNY_ROZLICZENIA = ("okres", "oss_procedura", "wsto_ee", "oss_netto")


def _porownywane(wiersz: sqlite3.Row) -> dict[str, object]:
    """Kolumny rozliczenia wiersza (K_xx, flagi, okres, netto OSS) do dziennika i do porównania."""
    return {kolumna: wiersz[kolumna] for kolumna in wiersz.keys() if kolumna.startswith("k_") or kolumna in _KOLUMNY_ROZLICZENIA}


def _do_porownania(kolumna: str, wartosc: object) -> object:
    """Kwoty porównuje się jako liczby: `1000.00` i `1000.0` to ta sama kwota. Brak wartości to `None`."""
    if wartosc is None:
        return None
    if kolumna.startswith("k_") or kolumna == "oss_netto":
        return Decimal(str(wartosc))
    return wartosc


def _rozni_sie(wiersz: sqlite3.Row, wynik: dict[str, object]) -> bool:
    """Czy zapisany wiersz różni się od wyniku zasilenia w którejś z kolumn rozliczenia."""
    return any(
        _do_porownania(kolumna, wiersz[kolumna]) != _do_porownania(kolumna, wynik.get(kolumna))
        for kolumna in _porownywane(wiersz)
    )


def _wiersze_oss(conn: sqlite3.Connection, okresy: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    """Zapisane wiersze rejestru VAT faktur z pozycją OSS: tylko one zmienia się regułą dat rejestracji.
    Z `okresy` tylko wiersze tych miesięcy według zapisanej kolumny `okres`, bez nich wszystkie."""
    conn.row_factory = sqlite3.Row
    zapytanie = (
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id IN "
        "(SELECT faktura_id FROM pozycja_faktury_sprzedazy WHERE oss_rodzaj IS NOT NULL) "
    )
    if okresy is None:
        return conn.execute(zapytanie + "ORDER BY faktura_sprzedazy_id").fetchall()
    if not okresy:
        return []
    znaki = ", ".join("?" for _ in okresy)
    return conn.execute(
        zapytanie + f"AND okres IN ({znaki}) ORDER BY faktura_sprzedazy_id", okresy
    ).fetchall()


def _wynik_wiersza(
    conn: sqlite3.Connection, wiersz: sqlite3.Row
) -> tuple[dict[str, object] | None, str | None]:
    """Wiersz, jaki zasilenie zapisze dla faktury tego wiersza przy bieżących datach, albo powód, czemu się nie da.
    GTU i TP biorą się z faktury, a gdy jej brakuje (sprzed migracji 0316), z zapisanego wiersza."""
    gtu, tp = rv_model.gtu_i_tp_wiersza(wiersz)
    faktura_id = wiersz["faktura_sprzedazy_id"]
    try:
        gtu, tp = rv_model.gtu_i_tp_faktury(conn, faktura_id, gtu=gtu, tp=tp)
        return rv_model.wynik_zasilenia_sprzedaz(conn, faktura_id, gtu=gtu, tp=tp), None
    except VatJpkError as blad:
        return None, str(blad)


def _snapshot(conn: sqlite3.Connection) -> dict[int, tuple[sqlite3.Row, dict[str, object] | None, str | None]]:
    """Wynik zasilenia każdego wiersza OSS przy bieżących datach. Wołane przed zmianą dat i po niej: wiersz, którego
    wynik się zmienił, zmiana dotyczy; reszta zostaje jak jest, nawet gdy różni się od zasilenia."""
    return {
        wiersz["faktura_sprzedazy_id"]: (wiersz, *_wynik_wiersza(conn, wiersz)) for wiersz in _wiersze_oss(conn)
    }


def _zmiana(
    conn: sqlite3.Connection, wiersz: sqlite3.Row, wynik: dict[str, object] | None, *, z_viu_do: bool
) -> ZmianaWiersza:
    """Zmiana wiersza: flagi przed i po oraz powód zamknięcia. Gdy zasilenie po zmianie nie wychodzi, flaga po zostaje
    z wiersza, a takiego wiersza nie przelicza się wcale (wołający odmawia)."""
    return ZmianaWiersza(
        faktura_id=wiersz["faktura_sprzedazy_id"],
        numer=_numer_faktury(conn, wiersz["faktura_sprzedazy_id"]),
        okres=wiersz["okres"],
        oss_procedura_przed=bool(wiersz["oss_procedura"]),
        oss_procedura_po=bool(wynik["oss_procedura"]) if wynik is not None else bool(wiersz["oss_procedura"]),
        zamkniety=_powod_zamkniecia(conn, wiersz, z_viu_do=z_viu_do),
    )


def _numer_faktury(conn: sqlite3.Connection, faktura_id: int) -> str:
    return str(conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])


def plan_przeliczenia(
    conn: sqlite3.Connection, *, okresy: tuple[str, ...] | None = None
) -> tuple[ZmianaWiersza, ...]:
    """Wiersze rejestru VAT, których zapisany stan nie zgadza się z wynikiem zasilenia dla bieżących dat rejestracji
    (kwoty K_xx, flagi, okres, netto OSS). Wiersz, którego zasilenie nie przechodzi, też jest na liście, z powodem.
    Z `okresy` liczy tylko wiersze tych miesięcy (JPK pyta o swój plik), bez nich wszystkie. Tylko odczyt."""
    zmiany: list[ZmianaWiersza] = []
    for wiersz in _wiersze_oss(conn, okresy):
        wynik, blad = _wynik_wiersza(conn, wiersz)
        if blad is None and wynik is not None and not _rozni_sie(wiersz, wynik):
            continue
        zmiana = _zmiana(conn, wiersz, wynik, z_viu_do=False)
        zmiany.append(
            zmiana if blad is None else replace(zmiana, zamkniety=f"nie da się przeliczyć: {blad}")
        )
    return tuple(zmiany)


def _przelicz_wiersz(conn: sqlite3.Connection, zmiana: ZmianaWiersza) -> None:
    """Wiersz rejestru VAT zasila się od nowa z faktury (ta sama funkcja co przy wystawieniu), a zastępowany idzie do
    dziennika z kwotami przed i po. GTU i TP zostają z zastępowanego wiersza, gdy faktura ich nie ma."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (zmiana.faktura_id,)
    ).fetchone()
    przed = _porownywane(wiersz)
    gtu, tp = rv_model.gtu_i_tp_wiersza(wiersz)
    gtu, tp = rv_model.gtu_i_tp_faktury(conn, zmiana.faktura_id, gtu=gtu, tp=tp)
    conn.execute("DELETE FROM rejestr_vat_sprzedaz WHERE id = ?", (wiersz["id"],))
    rv_model.zasilanie_sprzedaz(conn, zmiana.faktura_id, gtu=gtu, tp=tp)
    po = _porownywane(
        conn.execute(
            "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (zmiana.faktura_id,)
        ).fetchone()
    )
    dziennik.zapisz(
        conn,
        operacja="rejestr_vat_sprzedaz_przeliczona_oss",
        encja="faktura_sprzedazy",
        encja_id=zmiana.faktura_id,
        dane_przed={"numer": zmiana.numer, **przed},
        dane_po={"numer": zmiana.numer, **po},
    )


def _przelicz_po_zmianie_dat(
    conn: sqlite3.Connection,
    *,
    przed: dict[int, tuple[sqlite3.Row, dict[str, object] | None, str | None]],
    potwierdzone: bool,
) -> WynikZmianyDat:
    """Po zmianie dat rejestracji przelicza wiersze, których zmiana dotyka: wynik zasilenia przed zmianą i po niej jest inny.
    Reszta zostaje jak jest. Wiersz w złożonym okresie zmiana zostawia i odmawia, chyba że zmianę potwierdzono: wtedy
    zostaje bez zmian, z powodem w wyniku i w dzienniku. Wiersz, którego zasilenie po zmianie nie przechodzi, odmawia zawsze."""
    po = _snapshot(conn)
    zmienione = [
        (wiersz, wynik, blad)
        for faktura_id, (wiersz, wynik, blad) in po.items()
        if (wynik, blad) != przed.get(faktura_id, (None, None, None))[1:]
    ]
    niezasilalne = [f"{wiersz['okres']} {wiersz['faktura_sprzedazy_id']}: {blad}" for wiersz, _, blad in zmienione if blad]
    if niezasilalne:
        raise OssError(
            "Daty nie zmieniono: po zmianie wiersz rejestru VAT nie daje się zasilić: "
            + "; ".join(niezasilalne),
            kod="oss.wiersz_nie_do_przeliczenia",
        )
    zmiany = [(_zmiana(conn, wiersz, wynik, z_viu_do=True), wiersz) for wiersz, wynik, _ in zmienione]
    zamkniete = [zmiana for zmiana, _ in zmiany if zmiana.zamkniety is not None]
    if zamkniete and not potwierdzone:
        opisy = "; ".join(f"{z.numer} ({z.zamkniety})" for z in zamkniete)
        raise OssError(
            f"Daty nie zmieniono: wiersze rejestru VAT w zamkniętych okresach nie przeliczą się same: {opisy}. "
            "Korekta tych wierszy idzie poza programem. Gdy zmiana ma pójść mimo to, potwierdź ją: wiersze "
            "zostaną bez zmian i wypiszą się w wyniku i w dzienniku.",
            kod="oss.wiersze_w_zamknietym_okresie",
        )
    for zmiana, _ in zmiany:
        if zmiana.zamkniety is not None:
            dziennik.zapisz(
                conn,
                operacja="rejestr_vat_sprzedaz_zostawiona_zamknieta",
                encja="faktura_sprzedazy",
                encja_id=zmiana.faktura_id,
                dane_przed={"numer": zmiana.numer, **_porownywane(_wiersz_faktury(conn, zmiana.faktura_id))},
                dane_po={"numer": zmiana.numer, "powod": zmiana.zamkniety},
            )
    for zmiana, _ in zmiany:
        if zmiana.zamkniety is None:
            _przelicz_wiersz(conn, zmiana)
    return WynikZmianyDat(
        przeliczone=tuple(zmiana for zmiana, _ in zmiany if zmiana.zamkniety is None),
        zostawione=tuple(zmiana for zmiana, _ in zmiany if zmiana.zamkniety is not None),
    )


def _wiersz_faktury(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()
    return wiersz


def przelicz_wiersze(
    conn: sqlite3.Connection, *, kontekst: Kontekst
) -> tuple[tuple[ZmianaWiersza, ...], tuple[ZmianaWiersza, ...]]:
    """Przelicza wiersze rejestru VAT, których flaga OSS nie zgadza się z datami rejestracji (stare wiersze sprzed
    migracji 0343 i wiersze po zmianie dat). Wiersze w okresach złożonych zostają: zwraca (przeliczone, pominięte)."""
    with operacja(conn, kontekst), transakcja(conn):
        plan = plan_przeliczenia(conn)
        przeliczone = tuple(zmiana for zmiana in plan if zmiana.zamkniety is None)
        pominiete = tuple(zmiana for zmiana in plan if zmiana.zamkniety is not None)
        for zmiana in przeliczone:
            _przelicz_wiersz(conn, zmiana)
        return przeliczone, pominiete


def ustaw_kurs_ebc(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzien: date,
    kurs_pln: Decimal | str,
    zrodlo: str,
) -> None:
    """Kurs EUR z EBC (złote za euro) z dnia `dzien`. Zapis zastępuje wcześniejszy wpis tego dnia.
    Kurs z formularza przychodzi napisem (`"4,25"` albo `"4.25"`)."""
    try:
        kurs_pln = Decimal(str(kurs_pln).strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError("kurs: kurs EBC to liczba złotych za euro.") from blad
    if kurs_pln <= 0:
        raise OssError("Kurs EBC to dodatnia liczba złotych za euro.", kod="oss.kurs_ebc")
    if not zrodlo.strip():
        raise OssError("Kurs EBC wymaga źródła (np. adres publikacji EBC).", kod="oss.kurs_ebc_zrodlo")
    with operacja(conn, kontekst), transakcja(conn):
        stary = conn.execute(
            "SELECT kurs_pln, zrodlo FROM oss_kurs_ebc WHERE dzien = ?", (dzien.isoformat(),)
        ).fetchone()
        conn.execute(
            "INSERT INTO oss_kurs_ebc (dzien, kurs_pln, zrodlo) VALUES (?, ?, ?) "
            "ON CONFLICT(dzien) DO UPDATE SET kurs_pln = excluded.kurs_pln, zrodlo = excluded.zrodlo",
            (dzien.isoformat(), str(kurs_pln), zrodlo.strip()),
        )
        # Kurs z dnia wchodzi do złożonej VIU-DO, więc każda zmiana zostaje w dzienniku z wartością przed i po.
        dziennik.zapisz(
            conn,
            operacja="oss_kurs_ebc_zapisany" if stary is None else "oss_kurs_ebc_skorygowany",
            encja="oss_kurs_ebc",
            dane_przed=None if stary is None else {
                "dzien": dzien.isoformat(), "kurs_pln": stary[0], "zrodlo": stary[1],
            },
            dane_po={"dzien": dzien.isoformat(), "kurs_pln": str(kurs_pln), "zrodlo": zrodlo.strip()},
        )


def _sprawdz_czas_zlozenia(*, koniec: date, zlozono: date, dzisiaj: date, prefiks: str, okres: str) -> None:
    """Złożenie odnotowuje się dopiero po końcu okresu i nie później niż dziś wg zegara programu. Data z formularza
    nie jest dowodem: złożenie z przyszłości wygasza pozycję „nie złożony” w skrzynce, a złożenie przed końcem okresu nie ma
    czego potwierdzać."""
    if dzisiaj <= koniec:
        raise OssError(
            f"Okres {okres} kończy się {koniec.isoformat()}, a dziś jest {dzisiaj.isoformat()}. "
            "Złożenia nie odnotowuje się, zanim okres się skończy.",
            kod=f"{prefiks}.okres_nieskonczony",
        )
    if zlozono > dzisiaj:
        raise OssError(
            f"Złożenie {zlozono.isoformat()} jest późniejsze niż dziś ({dzisiaj.isoformat()}). "
            "Data złożenia nie może być z przyszłości.",
            kod=f"{prefiks}.zlozenie_z_przyszlosci",
        )


def _opis_okresow(okresy: tuple[tuple[date, date | None], ...]) -> str:
    """Okresy rejestracji do komunikatu odmowy, np. „od 01.01.2026, zakończenie 01.02.2026; od 01.07.2026, trwa”."""
    return "; ".join(
        f"od {poczatek:%d.%m.%Y}, zakończenie {zakonczenie:%d.%m.%Y}"
        if zakonczenie is not None
        else f"od {poczatek:%d.%m.%Y}, trwa"
        for poczatek, zakonczenie in okresy
    )


def _sprawdz_zlozenie_viu_do(
    conn: sqlite3.Connection, *, koniec: date, zlozono: date, dzisiaj: date
) -> None:
    """VIU-DO odnotowuje się tylko po rejestracji, za kwartał, który nie kończy się przed nią, i po końcu tego
    kwartału (art. 130c ustawy o VAT). Program nie zgaduje, za który kwartał i kiedy składa się deklarację."""
    okresy = sprzedaz.okresy(conn)
    if not okresy:
        raise OssError(
            "Podatnik nie jest zarejestrowany w OSS, więc nie ma VIU-DO do odnotowania. Najpierw `oss zarejestruj`.",
            kod="oss.brak_rejestracji",
        )
    if koniec < okresy[0][0]:
        raise OssError(
            f"Kwartał kończy się {koniec.isoformat()}, przed rejestracją w OSS od {okresy[0][0].isoformat()}. "
            "Za taki kwartał nie ma VIU-DO.",
            kod="oss.kwartal_przed_rejestracja",
        )
    # Kwartał musi zacząć się przed końcem okresu rejestracji: pierwszy dzień kwartału równy zakończeniu to już
    # dzień bez rejestracji, więc VIU-DO za taki kwartał nie istnieje.
    pierwszy_dzien = date(koniec.year, koniec.month - 2, 1)
    if not any(
        poczatek <= koniec and (zakonczenie is None or pierwszy_dzien < zakonczenie) for poczatek, zakonczenie in okresy
    ):
        raise OssError(
            f"Kwartał od {pierwszy_dzien.isoformat()} nie leży w żadnym okresie rejestracji w OSS "
            f"({_opis_okresow(okresy)}). Za taki kwartał nie ma VIU-DO.",
            kod="oss.kwartal_po_zakonczeniu",
        )
    if zlozono <= koniec:
        raise OssError(
            f"Złożenie {zlozono.isoformat()} nie jest późniejsze niż koniec kwartału ({koniec.isoformat()}). "
            "VIU-DO składa się po zakończeniu kwartału, którego dotyczy.",
            kod="oss.zlozenie_przed_koncem_kwartalu",
        )
    _sprawdz_czas_zlozenia(koniec=koniec, zlozono=zlozono, dzisiaj=dzisiaj, prefiks="oss", okres="kwartału")


def zapisz_kwote_spoza_faktur(
    conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int, kwota: str, do_dnia: date
) -> None:
    """Kwota sprzedaży WSTO i TBE spoza faktur programu, narastająco od 1 stycznia `rok` do `do_dnia` włącznie.
    Wpisuje ją człowiek (paragony, poprzedni program). Próg dolicza wpis od swojego dnia; dla dnia między wpisami
    bierze wpis wcześniejszy. Wpis za ten sam dzień nadpisuje poprzedni, a poprzednia kwota zostaje w dzienniku.
    Kwota nie maleje w czasie i dzień nie jest późniejszy niż dziś. Zero jest wpisem: znaczy, że takiej sprzedaży nie było."""
    if not 2000 <= rok <= 2999:
        raise OssError(f"Rok to RRRR z przedziału 2000-2999, nie {rok}.", kod="oss.kwota_spoza_faktur_rok")
    wartosc = _dziesietna(kwota, "kwota")
    if wartosc < 0 or wartosc != zaokr(wartosc):
        raise OssError(
            "Kwota spoza faktur to zero albo kwota w złotych z co najwyżej dwoma miejscami po przecinku.",
            kod="oss.kwota_spoza_faktur",
        )
    if do_dnia.year != rok:
        raise OssError(
            f"Dzień {do_dnia.isoformat()} nie leży w roku {rok}: kwota obejmuje sprzedaż tego roku.",
            kod="oss.kwota_spoza_faktur_data",
        )
    dzis = _dzis()
    if do_dnia > dzis:
        raise OssError(
            f"Dzień {do_dnia.isoformat()} jest po dzisiejszym dniu ({dzis.isoformat()}): kwota obejmuje sprzedaż "
            "do dnia, który już minął.",
            kod="oss.kwota_spoza_faktur_przyszla",
        )
    with operacja(conn, kontekst), transakcja(conn):
        poprzednia = conn.execute(
            "SELECT kwota FROM oss_kwota_spoza_faktur WHERE rok = ? AND do_dnia = ?", (rok, do_dnia.isoformat())
        ).fetchone()
        wczesniejsza = conn.execute(
            "SELECT kwota, do_dnia FROM oss_kwota_spoza_faktur WHERE rok = ? AND do_dnia < ? "
            "ORDER BY do_dnia DESC LIMIT 1",
            (rok, do_dnia.isoformat()),
        ).fetchone()
        pozniejsza = conn.execute(
            "SELECT kwota, do_dnia FROM oss_kwota_spoza_faktur WHERE rok = ? AND do_dnia > ? "
            "ORDER BY do_dnia LIMIT 1",
            (rok, do_dnia.isoformat()),
        ).fetchone()
        if wczesniejsza is not None and Decimal(wczesniejsza[0]) > wartosc:
            raise OssError(
                f"Kwota spoza faktur nie maleje w czasie: za {wczesniejsza[1]} wpisano {wczesniejsza[0]} zł, "
                f"a na {do_dnia.isoformat()} wpisujesz {wartosc} zł. Wpis musi być co najmniej tej wysokości.",
                kod="oss.kwota_spoza_faktur_narasta",
            )
        if pozniejsza is not None and Decimal(pozniejsza[0]) < wartosc:
            raise OssError(
                f"Kwota spoza faktur nie maleje w czasie: za {pozniejsza[1]} wpisano {pozniejsza[0]} zł, "
                f"a na {do_dnia.isoformat()} wpisujesz {wartosc} zł. Wpis nie może przekraczać późniejszego.",
                kod="oss.kwota_spoza_faktur_narasta",
            )
        conn.execute(
            "INSERT INTO oss_kwota_spoza_faktur (rok, do_dnia, kwota) VALUES (?, ?, ?) "
            "ON CONFLICT(rok, do_dnia) DO UPDATE SET kwota = excluded.kwota, zapisano_ts = excluded.zapisano_ts",
            (rok, do_dnia.isoformat(), str(wartosc)),
        )
        dziennik.zapisz(
            conn,
            operacja="oss_kwota_spoza_faktur_zapisana",
            encja="oss_kwota_spoza_faktur",
            encja_id=rok,
            dane_przed=None if poprzednia is None else {"do_dnia": do_dnia.isoformat(), "kwota": poprzednia[0]},
            dane_po={"do_dnia": do_dnia.isoformat(), "kwota": str(wartosc)},
        )


def usun_kwote_spoza_faktur(conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int, do_dnia: date) -> None:
    """Cofa wpis kwoty spoza faktur za `do_dnia` (omyłkowy wpis). Poprzednia kwota zostaje w dzienniku."""
    with operacja(conn, kontekst), transakcja(conn):
        wpis = conn.execute(
            "SELECT kwota FROM oss_kwota_spoza_faktur WHERE rok = ? AND do_dnia = ?", (rok, do_dnia.isoformat())
        ).fetchone()
        if wpis is None:
            raise OssError(
                f"Za {do_dnia.isoformat()} nie ma wpisu kwoty spoza faktur do cofnięcia.",
                kod="oss.kwota_spoza_faktur_brak",
            )
        conn.execute(
            "DELETE FROM oss_kwota_spoza_faktur WHERE rok = ? AND do_dnia = ?", (rok, do_dnia.isoformat())
        )
        dziennik.zapisz(
            conn,
            operacja="oss_kwota_spoza_faktur_usunieta",
            encja="oss_kwota_spoza_faktur",
            encja_id=rok,
            dane_przed={"do_dnia": do_dnia.isoformat(), "kwota": wpis[0]},
        )


def lista_kwot_spoza_faktur(conn: sqlite3.Connection, *, rok: int) -> tuple[sprzedaz.KwotaSpozaFaktur, ...]:
    """Wpisy kwoty spoza faktur za `rok` i za rok poprzedni. Tylko odczyt."""
    return sprzedaz.kwoty_spoza_faktur(conn, rok)


def _dzis() -> date:
    return zegar.teraz().date()


def zloz_deklaracje(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    kwartal: int,
    zlozono: date,
    dzisiaj: date,
    identyfikator: str | None = None,
) -> int:
    """Odnotowuje złożenie VIU-DO za kwartał (wpis w rejestrze złożeń, kanał `inny`). Zwraca id wpisu.

    `dzisiaj` to dzień z zegara programu, a nie data wpisana w formularzu (patrz `_sprawdz_czas_zlozenia`)."""
    okres = sprzedaz.okres_viu_do(rok, kwartal)
    koniec = koniec_kwartalu(rok, kwartal)
    with operacja(conn, kontekst), transakcja(conn):
        _sprawdz_zlozenie_viu_do(conn, koniec=koniec, zlozono=zlozono, dzisiaj=dzisiaj)
        if uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj=RODZAJ_ZLOZENIA, okres=okres):
            raise OssError(
                f"VIU-DO za {kwartal}. kwartał {rok} jest już odnotowana jako złożona: drugi wpis za ten kwartał "
                "nie wchodzi do rejestru. Gdy pierwsze złożenie jest pomyłką albo urząd je odrzucił, oznacz je "
                "`zlozenia status --id <id> --status odrzucone` albo zmień status na ekranie Wysyłki miesiąca, "
                "i odnotuj złożenie ponownie.",
                kod="oss.viu_do_zlozona",
            )
        return uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="inny",
            rodzaj=RODZAJ_ZLOZENIA,
            zlozono=zlozono.isoformat(),
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
        )


def deklaracja(conn: sqlite3.Connection, rok: int, kwartal: int) -> sprzedaz.Deklaracja:
    return sprzedaz.deklaracja(conn, rok, kwartal)


def stan(conn: sqlite3.Connection, na_dzien: date) -> sprzedaz.Stan:
    return sprzedaz.stan(conn, na_dzien)


def wydruk_deklaracji(dekl: sprzedaz.Deklaracja, nip: str, termin: date) -> str:
    """Kwoty do przepisania do e-formularza VIU-DO (schemat XML nie jest w programie, patrz README).
    Kwoty w euro, dwa miejsca po przecinku; termin z terminarza."""
    linie = [
        f"VIU-DO za {dekl.kwartal}. kwartał {dekl.rok} (NIP {nip}), kwoty w euro.",
        f"Termin złożenia: {termin.isoformat()} (koniec miesiąca po kwartale, art. 130c ust. 2 ustawy o VAT).",
    ]
    if dekl.kurs_ebc_pln is not None and dekl.kurs_ebc_dzien is not None:
        linie.append(
            f"Kurs EBC z {dekl.kurs_ebc_dzien.isoformat()}: {dekl.kurs_ebc_pln} zł za euro "
            "(art. 130c ust. 7 ustawy o VAT)."
        )
    if not dekl.wiersze:
        linie.append("Brak sprzedaży w procedurze OSS w tym kwartale: deklaracja zerowa.")
    for wiersz in dekl.wiersze:
        linie.append(
            f"  {wiersz.kraj}, stawka {wiersz.stawka}%: netto {wiersz.netto_eur} EUR, "
            f"VAT {wiersz.vat_eur} EUR"
        )
    linie.append(f"Kwota podatku należnego ogółem: {zaokr(dekl.vat_ogolem)} EUR.")
    linie.append("Program niczego nie wysyła. Składa podatnik w e-Urzędzie Skarbowym.")
    return "\n".join(linie)


def zarejestruj_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_im: str,
    data_zgloszenia: date,
    posrednik_numer_im: str | None,
) -> None:
    """Zgłoszenie IOSS (art. 138e ustawy o VAT): numer IM i dzień zgłoszenia. Pośrednik odmawia przed zapisem.
    Jedno zgłoszenie na podmiot: drugie to odmowa, zmiana numeru nie wchodzi w tej wersji."""
    numer = numer_im.strip().upper()
    if not czy_numer_im(numer):
        raise OssError(
            "Numer IM ma postać IM, trzech cyfr, sześciu cyfr i znaku kontrolnego (12 znaków).",
            kod="ioss.numer_im",
        )
    posrednik = (posrednik_numer_im or "").strip().upper() or None
    if posrednik is not None:
        # Przy pośredniku deklarację IOSS składa pośrednik (art. 138g ust. 1 ustawy o VAT). Program nie
        # prowadzi pośrednika (art. 138c-138d), więc zgłoszenie z pośrednikiem zapisywałoby deklarację
        # dla podatnika, który jej nie składa. Odmowa przed zapisem.
        raise OssError(
            "Zgłoszenie IOSS z pośrednikiem nie jest obsługiwane: deklarację VIOSS-DO składa pośrednik "
            "(art. 138g ust. 1 ustawy o VAT), a program go nie prowadzi. Rozlicz tę sprzedaż poza programem.",
            kod="ioss.posrednik",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if sprzedaz.zgloszenie_ioss(conn) is not None:
            raise OssError(
                "Podatnik jest już zgłoszony do IOSS. Zmiana numeru IM nie wchodzi w tej wersji programu.",
                kod="ioss.juz_zgloszony",
            )
        if data_zgloszenia >= OD_KIEDY_ZWOLNIENIE_WYLACZA_IOSS and _zwolnienie_art_113(cfg, conn, data_zgloszenia):
            status = podatki_profil.status_vat_biezacy(cfg, conn, data_zgloszenia)
            if status == "nieustalony":
                raise OssError(
                    f"Od 1.01.2027 procedura importu IOSS wymaga ustalonego statusu VAT, a na {data_zgloszenia.isoformat()} "
                    "status nie jest zapisany. Uzupełnij profil, kartotekę statusu VAT spółki albo [dzialalnosc] status_vat "
                    "w config.toml i powtórz zgłoszenie.",
                    kod="ioss.zwolnienie_art_113",
                )
            raise OssError(
                "Od 1.01.2027 procedura importu IOSS nie przysługuje podatnikowi zwolnionemu z VAT z art. 113 ust. 1 "
                "i 9 ustawy o VAT (art. 138b ust. 1a). Zapisany status VAT to w tym dniu „zwolniony” albo „niezarejestrowany” "
                "(brak VAT-R przy zwolnieniu), więc zgłoszenie odmawiam. Jeśli podatnik jest czynnym podatnikiem VAT, złóż VAT-R "
                "i ustaw status „czynny” (firma w profilu, spółka w kartotece statusu VAT). W innym przypadku popraw status zgodnie z faktami.",
                kod="ioss.zwolnienie_art_113",
            )
        conn.execute(
            "INSERT INTO ioss_rejestracja (id, numer_im, data_zgloszenia, posrednik_numer_im) "
            "VALUES (1, ?, ?, ?)",
            (numer, data_zgloszenia.isoformat(), posrednik),
        )


def zapisz_date_zakonczenia_ioss(
    conn: sqlite3.Connection, *, kontekst: Kontekst, data_zakonczenia: date
) -> None:
    """Koniec identyfikacji IOSS (`oss ioss-koniec`, okno, strona). Od następnego miesiąca nie ma deklaracji VIOSS-DO.
    Odmawia dnia przed zgłoszeniem i dnia, po którym są już wpisy sprzedaży albo potwierdzenia braku sprzedaży
    (`ioss.koniec_po_sprzedazy`): zapis nie może zmienić deklaracji, która już została wypełniona. Zapis idzie do dziennika."""
    with operacja(conn, kontekst), transakcja(conn):
        zgloszenie = sprzedaz.zgloszenie_ioss(conn)
        if zgloszenie is None:
            raise OssError(
                "Brak zgłoszenia IOSS: nie ma czego zakończyć. Zgłoś IOSS poleceniem `oss ioss-zgloszenie`.",
                kod="ioss.brak_zgloszenia",
            )
        if data_zakonczenia < zgloszenie.data_zgloszenia:
            raise OssError(
                f"Koniec identyfikacji {data_zakonczenia.isoformat()} jest przed zgłoszeniem IOSS od "
                f"{zgloszenie.data_zgloszenia.isoformat()}.",
                kod="ioss.koniec_przed_zgloszeniem",
            )
        ostatni = _ostatni_miesiac_sprzedazy_ioss(conn)
        if ostatni is not None and miesiac_po_zakonczeniu(*ostatni, data_zakonczenia):
            raise OssError(
                f"Są wpisy sprzedaży IOSS za {ostatni[1]:02d}.{ostatni[0]}, a koniec identyfikacji wypada "
                f"{data_zakonczenia.isoformat()}: miesiąc po zakończeniu nie może mieć wpisów w deklaracji.",
                kod="ioss.koniec_po_sprzedazy",
            )
        poprzednio = zgloszenie.data_zakonczenia
        conn.execute(
            "UPDATE ioss_rejestracja SET data_zakonczenia = ? WHERE id = 1",
            (data_zakonczenia.isoformat(),),
        )
        dziennik.zapisz(
            conn,
            operacja="ioss_koniec_zapisany",
            encja="ioss_rejestracja",
            encja_id=1,
            dane_przed={"data_zakonczenia": poprzednio.isoformat() if poprzednio else None},
            dane_po={"data_zakonczenia": data_zakonczenia.isoformat()},
        )


def cofnij_date_zakonczenia_ioss(conn: sqlite3.Connection, *, kontekst: Kontekst) -> None:
    """Cofa koniec identyfikacji IOSS: identyfikacja znów trwa (`oss ioss-koniec --cofnij`). Wpis w dzienniku niesie
    poprzednią datę."""
    with operacja(conn, kontekst), transakcja(conn):
        zgloszenie = sprzedaz.zgloszenie_ioss(conn)
        if zgloszenie is None or zgloszenie.data_zakonczenia is None:
            raise OssError(
                "Identyfikacja IOSS nie ma daty zakończenia, więc nie ma czego cofnąć.",
                kod="ioss.koniec_nie_ma",
            )
        conn.execute("UPDATE ioss_rejestracja SET data_zakonczenia = NULL WHERE id = 1")
        dziennik.zapisz(
            conn,
            operacja="ioss_koniec_cofniety",
            encja="ioss_rejestracja",
            encja_id=1,
            dane_przed={"data_zakonczenia": zgloszenie.data_zakonczenia.isoformat()},
            dane_po={"data_zakonczenia": None},
        )


def _ostatni_miesiac_sprzedazy_ioss(conn: sqlite3.Connection) -> tuple[int, int] | None:
    """Najpóźniejszy (rok, miesiąc) z wpisów zestawienia albo potwierdzonego braku sprzedaży; `None`, gdy żadnego nie ma."""
    wiersze = conn.execute(
        "SELECT rok, miesiac FROM ioss_zestawienie UNION ALL SELECT rok, miesiac FROM ioss_brak_sprzedazy"
    ).fetchall()
    return max((int(r[0]), int(r[1])) for r in wiersze) if wiersze else None


def zloz_deklaracje_ioss(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: int,
    zlozono: date,
    dzisiaj: date,
    identyfikator: str | None = None,
) -> int:
    """Odnotowuje złożenie deklaracji IOSS za miesiąc (wpis w rejestrze złożeń, kanał `inny`). Zwraca id wpisu.

    Odmawia, gdy miesiąc jeszcze się nie skończył według zegara programu (`dzisiaj`), gdy data złożenia nie
    leży po końcu miesiąca i nie jest z przyszłości, gdy nie ma zgłoszenia IOSS, gdy za miesiąc nie ma ani wpisów
    zestawienia, ani potwierdzonego braku sprzedaży (wtedy deklaracja zerowa nie ma podstawy), oraz gdy VIOSS-DO za
    ten miesiąc jest już odnotowana. Odmowa przed wpisem: w rejestrze złożeń nie powstaje wiersz."""
    _sprawdz_miesiac(rok, miesiac)
    koniec = koniec_miesiaca(rok, miesiac)
    if dzisiaj <= koniec:
        raise OssError(
            f"Deklarację za {miesiac:02d}.{rok} można odnotować dopiero po jej końcu ({koniec.isoformat()}), "
            f"a dziś jest {dzisiaj.isoformat()}.",
            kod="ioss.za_wczesnie",
        )
    if not koniec < zlozono <= dzisiaj:
        raise OssError(
            f"Data złożenia to dzień po końcu miesiąca ({koniec.isoformat()}) i nie później niż dziś "
            f"({dzisiaj.isoformat()}), a podano {zlozono.isoformat()}.",
            kod="ioss.data_zlozenia",
        )
    okres = f"{rok:04d}-{miesiac:02d}"
    with operacja(conn, kontekst), transakcja(conn):
        _sprawdz_okres_zapisu(conn, rok, miesiac)
        if not sprzedaz.zestawienia_ioss(conn, rok, miesiac) and sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac) is None:
            raise OssError(
                f"Za {miesiac:02d}.{rok} nie ma ani wpisów IOSS, ani potwierdzenia braku sprzedaży: deklaracji "
                "nie odnotowuję bez jednego z nich (`oss ioss-zestawienie-dodaj` albo `oss ioss-brak-sprzedazy`).",
                kod="ioss.brak_zestawienia",
            )
        # Deklarację liczy się przed wpisem: brak kursu EBC albo zły kurs odmawia tu, a nie po zapisie.
        sprzedaz.deklaracja_ioss(conn, rok, miesiac)
        return uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="inny",
            rodzaj=RODZAJ_ZLOZENIA_IOSS,
            zlozono=zlozono.isoformat(),
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
        )


def deklaracja_ioss(conn: sqlite3.Connection, rok: int, miesiac: int) -> sprzedaz.DeklaracjaIoss:
    if not 1 <= miesiac <= 12:
        raise OssError(f"Miesiąc to 1-12, nie {miesiac}.", kod="ioss.miesiac")
    return sprzedaz.deklaracja_ioss(conn, rok, miesiac)


def wydruk_deklaracji_ioss(dekl: sprzedaz.DeklaracjaIoss, nip: str, termin: date) -> str:
    """Kwoty IOSS za miesiąc do przepisania do e-formularza VIOSS-DO, tekstem (art. 138g ust. 4)."""
    linie = [
        f"Deklaracja IOSS (VIOSS-DO) za {dekl.miesiac:02d}.{dekl.rok} (NIP {nip}), kwoty w euro.",
        f"Termin złożenia: {termin.isoformat()} (koniec miesiąca następującego po miesiącu, "
        "art. 138g ust. 2 ustawy o VAT).",
    ]
    if dekl.kurs_pln is not None and dekl.kurs_ebc_dzien is not None:
        linie.append(
            f"Kurs złotego do euro: {dekl.kurs_pln} zł za euro, EBC z {dekl.kurs_ebc_dzien.isoformat()} "
            "(art. 138g ust. 7 ustawy o VAT)."
        )
    if not dekl.wiersze:
        linie.append(
            "Brak sprzedaży w procedurze importu IOSS w tym miesiącu, potwierdzony przez podatnika: "
            "deklaracja zerowa."
        )
    for wiersz in dekl.wiersze:
        linie.append(
            f"  {wiersz.kraj}, stawka {wiersz.stawka}%: netto {wiersz.netto_eur} EUR, "
            f"VAT {wiersz.vat_eur} EUR"
        )
    linie.append(f"Kwota podatku należnego ogółem: {zaokr(dekl.vat_ogolem)} EUR.")
    linie.append("Program niczego nie wysyła. Składa podatnik w e-Urzędzie Skarbowym.")
    return "\n".join(linie)


def dzien_kursu_progu_ioss(rok: int) -> date:
    """Dzień kursu EBC progu IOSS na `rok`, do komunikatu o brakującym kursie (ten sam dzień, co `prog_ioss`)."""
    return sprzedaz.pierwszy_dzien_kursu_progu_ioss(rok)


def stan_ioss(conn: sqlite3.Connection, na_dzien: date) -> tuple[sprzedaz.ZgloszenieIoss | None, Decimal | None]:
    """Zgłoszenie IOSS i próg przesyłki na rok dnia. Brak kursu EBC z pazdziernika daje `None`, a nie błąd:
    to odczyt, który ma pokazać brakujący kurs, a nie przerywać ekran."""
    zgloszenie = sprzedaz.zgloszenie_ioss(conn)
    try:
        prog = sprzedaz.prog_ioss(conn, na_dzien.year)
    except OssError as blad:
        if blad.kod != "ioss.brak_kursu_progu":
            raise
        prog = None
    return zgloszenie, prog


def wydruk_ewidencji_ioss(zestawienia: tuple[sprzedaz.ZestawienieIoss, ...], rok: int) -> str:
    """Zestawienie IOSS za rok, tekstem: jedna linia na wpis zestawienia miesięcznego.
    To nie jest ewidencja z art. 138h ust. 1 ustawy o VAT: ta wymaga pól z art. 63c ust. 2 rozporządzenia
    282/2011, których program nie prowadzi, a zestawienie ich nie niesie. Faktur IOSS program nie wystawia."""
    linie = [
        f"Zestawienie IOSS za {rok} (pomocnicze, nie ewidencja z art. 138h; kwoty w walucie wpisu, netto)."
    ]
    if not zestawienia:
        linie.append("Brak transakcji IOSS w tym roku.")
    for zapis in zestawienia:
        kurs = "" if zapis.kurs_pln is None else f", kurs {zapis.kurs_pln} zł za euro"
        linie.append(
            f"zestawienie {zapis.miesiac:02d}.{rok}, {zapis.kraj}, stawka {zapis.stawka_panstwa}%: "
            f"netto {zapis.netto} {zapis.waluta}{kurs}"
        )
    linie.append(
        "Do ewidencji z art. 138h brakuje w tym zestawieniu: opisu, ilości towaru i kwoty VAT w walucie, "
        "dat i kwot płatności oraz numeru zamówienia (art. 63c ust. 2 rozporządzenia 282/2011). "
        "Ewidencję prowadzi się poza programem."
    )
    return "\n".join(linie)


def _sprawdz_miesiac(rok: int, miesiac: int) -> None:
    if not 1 <= miesiac <= 12:
        raise OssError(f"Miesiąc to 1-12, nie {miesiac}.", kod="ioss.miesiac")
    if not 2000 <= rok <= 2999:
        raise OssError(f"Rok to liczba z zakresu 2000-2999, nie {rok}.", kod="ioss.rok")


def _dziesietna(napis: str, pole: str) -> Decimal:
    """Liczba z formularza, z przecinkiem albo kropką. Zły zapis to odmowa z nazwą pola, bez wartości domyślnej."""
    try:
        wartosc = Decimal(napis.strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(f"{pole}: podaj liczbę, np. 19 albo 120,50.") from blad
    if not wartosc.is_finite():
        raise NieprawidloweDaneError(f"{pole}: podaj liczbę skończoną.")
    return wartosc


def _sprawdz_okres_zapisu(conn: sqlite3.Connection, rok: int, miesiac: int) -> None:
    """Wpis zestawienia i potwierdzenie braku sprzedaży wymagają zgłoszenia IOSS, miesiąca nie przed
    zgłoszeniem i VIOSS-DO za ten miesiąc niezłożonej."""
    zgloszenie = sprzedaz.zgloszenie_ioss(conn)
    if zgloszenie is None:
        raise OssError(
            "Brak zgłoszenia IOSS: sprzedaż w procedurze importu nie wchodzi bez numeru IM "
            "(art. 138e ustawy o VAT). Zgłoś IOSS poleceniem `oss ioss-zgloszenie`.",
            kod="ioss.brak_zgloszenia",
        )
    if zgloszenie.data_zakonczenia is not None and miesiac_po_zakonczeniu(rok, miesiac, zgloszenie.data_zakonczenia):
        raise OssError(
            f"Miesiąc {miesiac:02d}.{rok} jest po zakończeniu identyfikacji IOSS ({zgloszenie.data_zakonczenia.isoformat()}): "
            "deklaracji za ten miesiąc nie ma.",
            kod="ioss.miesiac_po_zakonczeniu",
        )
    if koniec_miesiaca(rok, miesiac) < zgloszenie.data_zgloszenia:
        raise OssError(
            f"Miesiąc {miesiac:02d}.{rok} kończy się przed zgłoszeniem IOSS od "
            f"{zgloszenie.data_zgloszenia.isoformat()}: numer IM wtedy nie obowiązywał.",
            kod="ioss.przed_zgloszeniem",
        )
    if uslugi_zlozenia.czy_zlozono(
        conn, kanal="inny", rodzaj=RODZAJ_ZLOZENIA_IOSS, okres=f"{rok:04d}-{miesiac:02d}"
    ):
        raise OssError(
            f"VIOSS-DO za {miesiac:02d}.{rok} jest już odnotowana jako złożona: zmiana wpisów tego "
            "miesiąca wymaga korekty poza programem. Jeśli wpis o złożeniu jest pomyłką albo urząd odrzucił "
            "deklarację, oznacz go `zlozenia status --id <id> --status odrzucone` albo zmień status na ekranie "
            "Wysyłki miesiąca.",
            kod="ioss.okres_zlozony",
        )


def zapisz_zestawienie_ioss(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: int,
    kraj: str,
    stawka_panstwa: str,
    netto: str,
    waluta: str,
    kurs_pln: str | None,
) -> int:
    """Wpis zestawienia miesięcznego IOSS: państwo konsumpcji, stawka tego państwa, netto w walucie
    i kurs złotego do euro (tylko dla PLN, art. 138g ust. 7 ustawy o VAT). Zwraca id wpisu. Każde pole
    jest wymagane albo odrzucane; program nie przyjmuje wartości domyślnych."""
    _sprawdz_miesiac(rok, miesiac)
    kraj_nr = kraj.strip().upper()
    if kraj_nr not in KRAJE_UE:
        # Procedura importu obejmuje też konsumenta w Polsce (art. 138b ust. 2 ustawy o VAT), więc PL to zwykłe
        # państwo zestawienia, jak każde inne państwo UE. Wpisy zestawienia nie idą do JPK, nie ma podwójnego ujmowania.
        raise OssError("Państwo konsumpcji to państwo UE, np. DE albo PL.", kod="ioss.kraj")
    stawka = _dziesietna(stawka_panstwa, "stawka_panstwa")
    if not Decimal("0") < stawka <= Decimal("100"):
        raise OssError("Stawka państwa to procent większy od zera i nie większy od 100.", kod="ioss.stawka")
    kwota = _dziesietna(netto, "netto")
    if kwota <= 0 or kwota != zaokr(kwota):
        raise OssError(
            "Netto to kwota większa od zera, z co najwyżej dwoma miejscami po przecinku.",
            kod="ioss.netto",
        )
    waluta_nr = waluta.strip().upper()
    if waluta_nr not in ("EUR", "PLN"):
        raise OssError(f"Zestawienie IOSS przyjmuje euro albo złote, nie {waluta_nr!r}.", kod="ioss.waluta")
    kurs: Decimal | None = None
    if waluta_nr == "PLN":
        if not (kurs_pln or "").strip():
            raise OssError(
                "Sprzedaż w złotych wymaga kursu złotego do euro (art. 138g ust. 7 ustawy o VAT).",
                kod="ioss.kurs",
            )
        kurs = _dziesietna(kurs_pln or "", "kurs_pln")
        if kurs <= 0:
            raise OssError("Kurs złotego do euro to liczba dodatnia.", kod="ioss.kurs")
    elif (kurs_pln or "").strip():
        raise OssError(
            "Przy sprzedaży w euro kursu się nie podaje: kwota jest już w euro.", kod="ioss.kurs_zbedny"
        )
    with operacja(conn, kontekst), transakcja(conn):
        _sprawdz_okres_zapisu(conn, rok, miesiac)
        if sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac) is not None:
            raise OssError(
                f"Za {miesiac:02d}.{rok} potwierdzono brak sprzedaży IOSS, więc wpis sprzedaży się z tym nie zgadza.",
                kod="ioss.potwierdzony_brak",
            )
        poczatek = date(rok, miesiac, 1)
        # Zwolnienie z początku albo z końca miesiąca odmawia wpisu: zmiana statusu w połowie miesiąca nie jest
        # tu obsługiwana, więc program nie zgaduje, którą część miesiąca dotyczy.
        if poczatek >= OD_KIEDY_ZWOLNIENIE_WYLACZA_IOSS and (
            _zwolnienie_art_113(cfg, conn, poczatek) or _zwolnienie_art_113(cfg, conn, koniec_miesiaca(rok, miesiac))
        ):
            if "nieustalony" in (
                podatki_profil.status_vat_biezacy(cfg, conn, poczatek),
                podatki_profil.status_vat_biezacy(cfg, conn, koniec_miesiaca(rok, miesiac)),
            ):
                raise OssError(
                    f"Za {miesiac:02d}.{rok} status VAT nie jest zapisany, a od 1.01.2027 procedura importu IOSS wymaga "
                    "ustalonego statusu. Uzupełnij profil, kartotekę statusu VAT spółki albo [dzialalnosc] status_vat "
                    "w config.toml i powtórz wpis.",
                    kod="ioss.zwolnienie_art_113",
                )
            raise OssError(
                f"Za {miesiac:02d}.{rok} zapisany status VAT to „zwolniony” albo „niezarejestrowany”: od 1.01.2027 procedura importu IOSS nie "
                "przysługuje takiemu podatnikowi (art. 138b ust. 1a ustawy o VAT), więc wpisu sprzedaży nie zapisuję.",
                kod="ioss.zwolnienie_art_113",
            )
        cursor = conn.execute(
            "INSERT INTO ioss_zestawienie (rok, miesiac, kraj, stawka_panstwa, netto, waluta, kurs_pln) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rok, miesiac, kraj_nr, str(stawka), str(kwota), waluta_nr, None if kurs is None else str(kurs)),
        )
        id_wpisu = cursor.lastrowid
        if id_wpisu is None:
            raise RuntimeError("Baza nie zwróciła numeru wpisu zestawienia IOSS.")
        return id_wpisu


def usun_zestawienie_ioss(
    conn: sqlite3.Connection, *, kontekst: Kontekst, id_wpisu: int, pokazany_opis: str
) -> None:
    """Usuwa wpis zestawienia IOSS. Za miesiąc ze złożonym VIOSS-DO wpisy się nie usuwa.

    `pokazany_opis` to opis, który użytkownik widział przed zgodą (`opis_wpisu_zestawienia_ioss`). Gdy bieżący wpis ma
    inny opis, na przykład numer wskazuje inny wpis po ponownym użyciu, usunięcie odmawia przed zmianą czegokolwiek.

    Wpis znika z zestawienia, więc dziennik zapisuje jego pełne dane (kraj, stawka, netto, waluta, kurs), żeby
    ślad po sprzedaży został po usunięciu. Korektę w deklaracji za bieżący miesiąc wpisuje się ręcznie
    (art. 138g ust. 5 ustawy o VAT); program jej nie wysyła."""
    with operacja(conn, kontekst), transakcja(conn):
        wpis = sprzedaz.wpis_zestawienia_ioss(conn, id_wpisu)
        if wpis is None:
            raise OssError(f"Brak wpisu zestawienia IOSS o numerze {id_wpisu}.", kod="ioss.brak_wpisu")
        if _opis_wpisu(wpis, id_wpisu) != pokazany_opis:
            raise OssError(
                f"Wpis zestawienia IOSS nr {id_wpisu} nie jest tym, który pokazano. Otwórz podgląd jeszcze raz.",
                kod="ioss.opis_sie_zmienil",
            )
        _sprawdz_okres_zapisu(conn, wpis.rok, wpis.miesiac)
        conn.execute("DELETE FROM ioss_zestawienie WHERE id = ?", (id_wpisu,))
        dziennik.zapisz(
            conn,
            operacja="ioss_zestawienie_usuniete",
            encja="ioss_zestawienie",
            encja_id=id_wpisu,
            dane_przed={
                "rok": wpis.rok,
                "miesiac": wpis.miesiac,
                "kraj": wpis.kraj,
                "stawka_panstwa": str(wpis.stawka_panstwa),
                "netto": str(wpis.netto),
                "waluta": wpis.waluta,
                "kurs_pln": None if wpis.kurs_pln is None else str(wpis.kurs_pln),
            },
        )


def opis_wpisu_zestawienia_ioss(conn: sqlite3.Connection, *, id_wpisu: int) -> str:
    """Opis wpisu zestawienia IOSS pokazywany przed jego usunięciem: numer, miesiąc, kraj, stawka i netto z walutą.

    Tylko odczyt. Brak wpisu to odmowa, a nie pusty opis, bo potwierdzenie z pustym opisem nie mówiłoby, co znika."""
    wpis = sprzedaz.wpis_zestawienia_ioss(conn, id_wpisu)
    if wpis is None:
        raise OssError(f"Brak wpisu zestawienia IOSS o numerze {id_wpisu}.", kod="ioss.brak_wpisu")
    return _opis_wpisu(wpis, id_wpisu)


def _opis_wpisu(wpis: sprzedaz.ZestawienieIoss, id_wpisu: int) -> str:
    return (
        f"wpis nr {id_wpisu}: {wpis.miesiac:02d}.{wpis.rok}, {wpis.kraj}, stawka {wpis.stawka_panstwa}, "
        f"netto {wpis.netto} {wpis.waluta}"
    )


def potwierdz_brak_sprzedazy_ioss(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: int,
    potwierdzono: date,
    dzisiaj: date,
) -> None:
    """Potwierdza, że w miesiącu nie było sprzedaży IOSS. Dopiero po końcu miesiąca i tylko bez wpisów
    zestawienia. Tylko wtedy program składa deklarację zerową.

    `dzisiaj` to dzień z zegara programu, a nie data wpisana w formularzu: sprzedaż w ostatnim dniu miesiąca
    nadal należy do tego miesiąca (art. 138f ustawy o VAT), więc potwierdzenie może pochodzić dopiero z dnia
    następnego. Data potwierdzenia nie może być z przyszłości."""
    _sprawdz_miesiac(rok, miesiac)
    koniec = koniec_miesiaca(rok, miesiac)
    if dzisiaj <= koniec:
        raise OssError(
            f"Brak sprzedaży można potwierdzić dopiero po końcu miesiąca ({koniec.isoformat()}), "
            f"a dziś jest {dzisiaj.isoformat()}.",
            kod="ioss.za_wczesnie",
        )
    if not koniec < potwierdzono <= dzisiaj:
        raise OssError(
            f"Data potwierdzenia to dzień po końcu miesiąca ({koniec.isoformat()}) i nie później niż dziś "
            f"({dzisiaj.isoformat()}), a podano {potwierdzono.isoformat()}.",
            kod="ioss.data_potwierdzenia",
        )
    with operacja(conn, kontekst), transakcja(conn):
        _sprawdz_okres_zapisu(conn, rok, miesiac)
        if sprzedaz.zestawienia_ioss(conn, rok, miesiac):
            raise OssError(
                f"Za {miesiac:02d}.{rok} są wpisy zestawienia IOSS, więc sprzedaż była. "
                "Brak sprzedaży nie da się potwierdzić.",
                kod="ioss.sa_wpisy",
            )
        if sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac) is not None:
            raise OssError(
                f"Brak sprzedaży za {miesiac:02d}.{rok} jest już potwierdzony.", kod="ioss.juz_potwierdzony"
            )
        conn.execute(
            "INSERT INTO ioss_brak_sprzedazy (rok, miesiac, potwierdzono) VALUES (?, ?, ?)",
            (rok, miesiac, potwierdzono.isoformat()),
        )


def cofnij_brak_sprzedazy_ioss(conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int, miesiac: int) -> None:
    """Cofa potwierdzenie braku sprzedaży za miesiąc, żeby dało się wpisać sprzedaż z tego miesiąca.
    Działa tylko, dopóki VIOSS-DO za miesiąc nie jest odnotowana; po złożeniu to odmowa, a zmiana wymaga
    korekty poza programem. Każde cofnięcie zostaje w dzienniku z datą cofniętego potwierdzenia."""
    _sprawdz_miesiac(rok, miesiac)
    with operacja(conn, kontekst), transakcja(conn):
        potwierdzono = sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac)
        if potwierdzono is None:
            raise OssError(
                f"Za {miesiac:02d}.{rok} nie ma potwierdzenia braku sprzedaży do cofnięcia.",
                kod="ioss.brak_potwierdzenia",
            )
        _sprawdz_okres_zapisu(conn, rok, miesiac)
        conn.execute("DELETE FROM ioss_brak_sprzedazy WHERE rok = ? AND miesiac = ?", (rok, miesiac))
        dziennik.zapisz(
            conn,
            operacja="ioss_brak_sprzedazy_cofnij",
            encja="ioss_brak_sprzedazy",
            dane_przed={"rok": rok, "miesiac": miesiac, "potwierdzono": potwierdzono.isoformat()},
        )


def zestawienia_ioss(
    conn: sqlite3.Connection, rok: int, miesiac: int | None = None
) -> tuple[sprzedaz.ZestawienieIoss, ...]:
    return sprzedaz.zestawienia_ioss(conn, rok, miesiac)


def brak_sprzedazy_ioss(conn: sqlite3.Connection, rok: int, miesiac: int) -> date | None:
    return sprzedaz.brak_sprzedazy_ioss(conn, rok, miesiac)


def wydruk_zestawienia_ioss(
    wpisy: tuple[sprzedaz.ZestawienieIoss, ...],
    rok: int,
    miesiac: int,
    potwierdzono: date | None,
) -> str:
    """Wpisy zestawienia miesięcznego IOSS, tekstem, z numerami do usunięcia. Kwoty netto w walucie wpisu."""
    linie = [
        f"Zestawienie miesięczne IOSS za {miesiac:02d}.{rok}, kwoty netto w walucie wpisu.",
        "Korektę sprzedaży już zgłoszonej wpisuje się ręcznie w deklaracji za bieżący miesiąc (art. 138g ust. 5 ustawy o VAT).",
    ]
    if not wpisy:
        if potwierdzono is None:
            linie.append(
                "Brak wpisów i brak potwierdzenia braku sprzedaży: deklaracji za ten miesiąc program nie składa."
            )
        else:
            linie.append(f"Brak sprzedaży IOSS potwierdzony {potwierdzono.isoformat()}.")
    for wpis in wpisy:
        kurs = "" if wpis.kurs_pln is None else f", kurs {wpis.kurs_pln} zł za euro"
        linie.append(
            f"  nr {wpis.id}: {wpis.kraj}, stawka {wpis.stawka_panstwa}%: netto {wpis.netto} {wpis.waluta}{kurs}"
        )
    return "\n".join(linie)
