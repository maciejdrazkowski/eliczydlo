"""Procedura OSS na bazie: odmowa przed wystawieniem faktury, próg sprzedaży i deklaracja VIU-DO.

Czyta `faktura_sprzedazy`, `pozycja_faktury_sprzedazy`, `oss_rejestracja` i `oss_kurs_ebc`.
Nic nie zapisuje; zapis (rejestracja, kurs, złożenie) jest w `eliczydlo.uslugi.oss`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import OssError
from eliczydlo.faktury.model import KRAJE_UE, DaneFaktury, PozycjaFaktury
from eliczydlo.oss.model import (
    RODZAJ_IOSS,
    RODZAJ_IOSS_AKCYZA,
    RODZAJ_POZA_OSS,
    RODZAJE_IOSS,
    RODZAJE_PROGOWE,
    OssPozycja,
    PROG_IOSS_EUR,
    STAWKA_VAT_POZA_KRAJEM,
    cel_zagraniczny,
    czy_konsument_z_ue,
    dzien_publikacji_ebc,
    koniec_kwartalu,
    koniec_miesiaca,
    pierwszy_dzien_publikacji_ebc_po,
    prog_ioss_pln,
    prog_pln_na_dzien,
    w_euro,
    wartosc_pln,
    zaokr,
)
from eliczydlo.terminarz.swieta import dzien_roboczy_numer

#: Statusy faktury, które już wyszły z programu albo czekają na wysyłkę. Szkic i odrzucona
#: nie są sprzedażą (odrzucona nie dotarła do KSeF, a szkic nie ma numeru).
STATUSY_WYSTAWIONE: tuple[str, ...] = ("wyslana", "przyjeta", "offline")

#: Kurs EBC z ostatniego dnia okresu, a gdy go wtedy nie publikowano, z pierwszego dnia publikacji po nim
#: (art. 130c ust. 7 i art. 138g ust. 7 ustawy o VAT). Dni publikacji liczy `oss.model` (kalendarz TARGET).


@dataclass(frozen=True)
class WierszDeklaracji:
    kraj: str
    stawka: Decimal
    netto_eur: Decimal
    vat_eur: Decimal


@dataclass(frozen=True)
class Deklaracja:
    """Deklaracja VIU-DO za kwartał (art. 130c ust. 4 ustawy o VAT). Kwoty w euro."""

    rok: int
    kwartal: int
    koniec: date
    kurs_ebc_pln: Decimal | None
    kurs_ebc_dzien: date | None
    wiersze: tuple[WierszDeklaracji, ...]
    vat_ogolem: Decimal


@dataclass(frozen=True)
class Stan:
    rejestracja: date | None
    prog_pln: Decimal
    suma_poprzedni_rok: Decimal
    suma_biezacy_rok: Decimal
    #: Pierwszy dzień bez rejestracji (`None`, gdy identyfikacja trwa).
    zakonczenie: date | None = None

    @property
    def przekroczony(self) -> bool:
        return self.suma_poprzedni_rok > self.prog_pln or self.suma_biezacy_rok > self.prog_pln


def okresy(conn: sqlite3.Connection) -> tuple[tuple[date, date | None], ...]:
    """Okresy rejestracji w OSS od najstarszego: (rejestracja, zakończenie). Zakończenie `None` znaczy, że trwa.
    Zakończenie to pierwszy dzień bez rejestracji: sprzedaż tego dnia i później nie idzie w procedurze."""
    return tuple(
        (date.fromisoformat(poczatek), None if koniec is None else date.fromisoformat(koniec))
        for poczatek, koniec in conn.execute(
            "SELECT data_rejestracji, data_zakonczenia FROM oss_rejestracja ORDER BY data_rejestracji"
        ).fetchall()
    )


def rejestracja(conn: sqlite3.Connection) -> date | None:
    """Początek ostatniego okresu rejestracji (trwającego albo zakończonego); `None`, gdy nigdy nie było."""
    wszystkie = okresy(conn)
    return wszystkie[-1][0] if wszystkie else None


def zakonczenie(conn: sqlite3.Connection) -> date | None:
    """Zakończenie ostatniego okresu; `None`, gdy identyfikacja trwa albo nigdy nie było rejestracji."""
    wszystkie = okresy(conn)
    return wszystkie[-1][1] if wszystkie else None


def rejestracja_na(conn: sqlite3.Connection, dzien: date) -> date | None:
    """Początek okresu rejestracji, w którym podatnik jest zarejestrowany w OSS w `dzien` (od rejestracji, przed
    zakończeniem). `None` znaczy: poza procedurą na ten dzień, więc próg decyduje sam."""
    for poczatek, koniec in okresy(conn):
        if poczatek <= dzien and (koniec is None or dzien < koniec):
            return poczatek
    return None


def _pierwsza_dostawa_w_procedurze(conn: sqlite3.Connection) -> date | None:
    """Dzień pierwszej dostawy, którą procedura przeniosła do kraju konsumenta. Od niej wybór miejsca wiąże
    (art. 22a ust. 5 i art. 28k ust. 5 ustawy o VAT). Liczy się tylko dostawa z dnia w rejestracji OSS."""
    wiersze = conn.execute(
        "SELECT f.data_sprzedazy FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({','.join('?' * len(RODZAJE_PROGOWE))}) AND p.oss_stawka_panstwa IS NOT NULL "
        f"AND f.status IN ({','.join('?' * len(STATUSY_WYSTAWIONE))}) AND f.data_sprzedazy IS NOT NULL "
        "ORDER BY f.data_sprzedazy",
        [*RODZAJE_PROGOWE, *STATUSY_WYSTAWIONE],
    ).fetchall()
    for (data,) in wiersze:
        dzien = date.fromisoformat(data)
        if rejestracja_na(conn, dzien) is not None:
            return dzien
    return None


def _koniec_wiazania(poczatek: date) -> date:
    """Pierwszy dzień bez wiązania: następny po upływie dwóch lat od pierwszej dostawy (art. 22a ust. 5 ustawy o VAT).
    Termin w latach kończy się z upływem dnia, który odpowiada dniowi początkowemu, a gdy takiego dnia nie ma,
    z upływem dnia poprzedniego (art. 12 § 4 Ordynacji podatkowej): 29 lutego przechodzi na 28 lutego."""
    try:
        ostatni = poczatek.replace(year=poczatek.year + 2)
    except ValueError:
        ostatni = date(poczatek.year + 2, 2, 28)
    return ostatni + timedelta(days=1)


def _wybor_wiazacy(conn: sqlite3.Connection, dzien: date) -> date | None:
    """Początek wyboru miejsca w kraju konsumenta, który w `dzien` jeszcze wiąże, gdy sprzedaż nie jest już
    w rejestracji. Zakończenie rejestracji nie kasuje wyboru: przez dwa lata od pierwszej dostawy miejsca nie
    zmienia się (art. 22a ust. 5, art. 28k ust. 5), więc sprzedaż w tym czasie idzie w kraju konsumenta, także
    poniżej progu."""
    poczatek = _pierwsza_dostawa_w_procedurze(conn)
    if poczatek is None or not poczatek <= dzien < _koniec_wiazania(poczatek):
        return None
    return poczatek


def _poczatek_procedury(conn: sqlite3.Connection, dzien: date) -> date | None:
    """Początek rejestracji albo wiążącego wyboru, który w `dzien` każe liczyć miejsce w kraju konsumenta.
    `None` znaczy: decyduje próg."""
    return rejestracja_na(conn, dzien) or _wybor_wiazacy(conn, dzien)


def _kurs_ebc_z_dnia(conn: sqlite3.Connection, dzien: date) -> Decimal | None:
    wiersz = conn.execute(
        "SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = ?", (dzien.isoformat(),)
    ).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


def kurs_ebc_na_koniec(conn: sqlite3.Connection, koniec: date) -> tuple[date, Decimal]:
    """Kurs EBC z ostatniego dnia okresu (kwartału dla VIU-DO, miesiąca dla IOSS), a gdy wtedy nie
    publikowano, z pierwszego dnia publikacji po nim, także po weekendzie i dniu wolnym TARGET
    (art. 130c ust. 7 i art. 138g ust. 7 ustawy o VAT). Zwraca dzień kursu i kurs.

    Jedynym kandydatem jest ostatni dzień okresu, gdy EBC wtedy publikuje kurs. Kurs z następnego dnia
    zastępuje go tylko wtedy, gdy ostatniego dnia publikacji nie było. Brak kursu to odmowa: program nie zgaduje."""
    if dzien_publikacji_ebc(koniec):
        dzien = koniec
        opis = f"EBC publikuje kurs {koniec.isoformat()}, a wpis z późniejszego dnia go nie zastępuje"
    else:
        dzien = pierwszy_dzien_publikacji_ebc_po(koniec)
        opis = f"{koniec.isoformat()} nie jest dniem publikacji EBC, więc liczy się pierwszy dzień publikacji po nim"
    kurs = _kurs_ebc_z_dnia(conn, dzien)
    if kurs is None:
        raise OssError(
            f"Brak kursu EBC z {dzien.isoformat()}: {opis} (art. 130c ust. 7 ustawy o VAT). Wpisz kurs "
            "poleceniem `oss kurs-ebc --dzien RRRR-MM-DD --kurs K --zrodlo Z`.",
            kod="oss.brak_kursu_ebc",
        )
    return dzien, kurs


def _suma_progowa_pln(conn: sqlite3.Connection, rok: int, *, do: date | None = None) -> Decimal:
    """Suma netto w złotych sprzedaży WSTO i TBE wystawionej w `rok` (do dnia `do`, jeśli podany)."""
    znaki = ",".join("?" * len(RODZAJE_PROGOWE))
    zapytanie = (
        "SELECT f.data_sprzedazy, f.waluta, f.kurs_nbp, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({znaki}) "
        f"AND f.status IN ({','.join('?' * len(STATUSY_WYSTAWIONE))}) "
        "AND substr(f.data_sprzedazy, 1, 4) = ?"
    )
    parametry: list[object] = [*RODZAJE_PROGOWE, *STATUSY_WYSTAWIONE, f"{rok:04d}"]
    if do is not None:
        zapytanie += " AND f.data_sprzedazy <= ?"
        parametry.append(do.isoformat())
    suma = Decimal("0")
    for _data, waluta, kurs, netto in conn.execute(zapytanie, parametry).fetchall():
        suma += wartosc_pln(
            Decimal(netto), waluta, None if kurs is None else Decimal(kurs)
        )
    return suma


def okres_viu_do(rok: int, kwartal: int) -> str:
    """Okres wpisu w rejestrze złożeń w postaci RRRR-MM: ostatni miesiąc kwartału."""
    return koniec_kwartalu(rok, kwartal).strftime("%Y-%m")


def stan(conn: sqlite3.Connection, na_dzien: date) -> Stan:
    """Próg i sumy na dzień: podstawa komunikatu w skrzynce i w `oss stan`."""
    return Stan(
        rejestracja=rejestracja(conn),
        prog_pln=prog_pln_na_dzien(na_dzien),
        suma_poprzedni_rok=_suma_progowa_pln(conn, na_dzien.year - 1),
        suma_biezacy_rok=_suma_progowa_pln(conn, na_dzien.year, do=na_dzien),
        zakonczenie=zakonczenie(conn),
    )


def sprawdz_sprzedaz(conn: sqlite3.Connection, dane: DaneFaktury) -> None:
    """Odmowa przed rezerwacją numeru, zanim faktura wyjdzie do KSeF (AGENTS, reguła 8).

    Przepisy: art. 22a i 28k (próg i wybór), art. 130a-130b (procedura, rejestracja).
    Zwykła sprzedaż krajowa i sprzedaż poniżej progu bez rejestracji przechodzą bez zmian."""
    oznaczone = [p for p in dane.pozycje if p.oss is not None]
    nabywca = dane.nabywca
    if dane.korekta is not None and oznaczone:
        raise OssError(
            "Korekta sprzedaży w procedurze OSS nie jest obsługiwana: korektę wystaw poza "
            "programem albo wpisz zmianę w VIU-DO.",
            kod="oss.korekta",
        )
    if czy_konsument_z_ue(nabywca.kod_kraju, nabywca.rodzaj_id, KRAJE_UE):
        for numer, pozycja in enumerate(dane.pozycje, start=1):
            if pozycja.oss is None:
                raise OssError(
                    f"Pozycja {numer}: brak oznaczenia OSS (wsto, tbe albo poza_oss) dla konsumenta "
                    f"z {nabywca.kod_kraju}. Program nie zgaduje rodzaju sprzedaży.",
                    kod="oss.pozycja_bez_oznaczenia",
                )
    elif oznaczone:
        if nabywca.kod_kraju == "PL" and any(p.oss is not None and p.oss.rodzaj in RODZAJE_IOSS for p in oznaczone):
            # Procedura importu obejmuje też konsumenta w Polsce (art. 22 ust. 1 pkt 1c, art. 138b ust. 2
            # ustawy o VAT). Faktury IOSS program nie wystawia, więc odmowa wskazuje drogę: wpis w zestawieniu.
            raise OssError(
                "Faktura IOSS dla nabywcy z Polski nie wychodzi z programu. Sprzedaż importowaną do konsumenta "
                "w Polsce wpisz w zestawieniu IOSS (`oss ioss-zestawienie-dodaj`, kraj PL), a nie na fakturze "
                "krajowej 23 %.",
                kod="ioss.konsument_pl",
            )
        raise OssError(
            "Oznaczenie OSS dotyczy wyłącznie konsumenta z innego państwa UE bez numeru identyfikacyjnego.",
            kod="oss.nabywca_nie_konsument",
        )
    if not oznaczone:
        return
    if (dane.zaliczka is not None or dane.rozliczone_zaliczki) and any(
        p.oss is not None and p.oss.stawka_panstwa is not None for p in oznaczone
    ):
        # Wzór na zaliczkę (art. 106f ust. 1 pkt 3) liczy polski VAT, a tu podatek należy się za granicą.
        raise OssError(
            "Zaliczki i rozliczenia sprzedaży w kraju konsumenta program nie wystawia: wzór na podatek z zaliczki "
            "dotyczy polskiego VAT. Wystaw zwykłą fakturę po dostawie albo zaliczkę poza programem.",
            kod="oss.zaliczka",
        )
    for numer, pozycja in enumerate(dane.pozycje, start=1):
        if pozycja.oss is not None and pozycja.oss.rodzaj == RODZAJ_POZA_OSS and (
            pozycja.oss.stawka_panstwa is not None or pozycja.oss.zrodlo is not None
        ):
            raise OssError(
                f"Pozycja {numer}: stawka państwa i źródło są tylko przy WSTO albo TBE, nie przy poza_oss.",
                kod="oss.stawka_przy_poza_oss",
            )
    ioss = [
        (numer, pozycja, pozycja.oss)
        for numer, pozycja in enumerate(dane.pozycje, start=1)
        if pozycja.oss is not None and pozycja.oss.rodzaj in RODZAJE_IOSS
    ]
    if ioss:
        _sprawdz_ioss(conn, dane, ioss)
        return
    progowe: list[tuple[int, PozycjaFaktury, OssPozycja]] = []
    for numer, pozycja in enumerate(dane.pozycje, start=1):
        if pozycja.oss is not None and pozycja.oss.rodzaj in RODZAJE_PROGOWE:
            progowe.append((numer, pozycja, pozycja.oss))
    if not progowe:
        return
    kurs = dane.kurs.kurs if dane.kurs is not None else None
    try:
        wartosc = sum(
            (wartosc_pln(p.wartosc_netto, dane.waluta, kurs) for _n, p, _o in progowe),
            Decimal("0"),
        )
    except ValueError as blad:
        raise OssError(str(blad), kod="oss.waluta") from blad
    dzien = dane.data_sprzedazy
    # `rejestracja` niesie też początek wiążesego wyboru po zakończeniu rejestracji (art. 22a ust. 5 ustawy o VAT).
    zagraniczna = cel_zagraniczny(
        prog_pln=prog_pln_na_dzien(dzien),
        suma_poprzedni_rok=_suma_progowa_pln(conn, dzien.year - 1),
        suma_biezacy_do_dostawy=_suma_progowa_pln(conn, dzien.year, do=dzien) + zaokr(wartosc),
        rejestracja=_poczatek_procedury(conn, dzien),
        data_sprzedazy=dzien,
    )
    if not zagraniczna:
        for numer, pozycja, oss in progowe:
            if oss.stawka_panstwa is not None or oss.zrodlo is not None:
                raise OssError(
                    f"Pozycja {numer}: stawka państwa przy sprzedaży opodatkowanej w Polsce. "
                    "Próg nie przekroczony i brak zgłoszenia OSS, więc sprzedaż idzie wg stawki krajowej; "
                    "stawki państwa nie wpisuje się przy takiej sprzedaży.",
                    kod="oss.stawka_przy_sprzedazy_krajowej",
                )
        return
    # Brak zgłoszenia OSS nie blokuje faktury: po przekroczeniu progu sprzedaż i tak idzie w kraju
    # konsumenta (art. 22a ust. 2 ustawy o VAT), a rozliczyć ją można też poza OSS. Odmowa dotyczy
    # tylko tego, czego program nie może policzyć: stawki państwa i jej źródła.
    for numer, pozycja, oss in progowe:
        if oss.stawka_panstwa is None:
            raise OssError(
                f"Pozycja {numer}: brak stawki VAT państwa konsumenta ({nabywca.kod_kraju}). "
                "Wpisz stawkę ze źródłem przy pozycji; program nie przyjmuje wartości domyślnej.",
                kod="oss.brak_stawki_panstwa",
            )
        if oss.zrodlo is None:
            raise OssError(
                f"Pozycja {numer}: stawka {oss.stawka_panstwa}% bez źródła. Wpisz, skąd ją wzięto.",
                kod="oss.brak_zrodla_stawki",
            )
        if pozycja.stawka_vat != STAWKA_VAT_POZA_KRAJEM:
            raise OssError(
                f"Pozycja {numer}: w sprzedaży w kraju konsumenta stawka VAT PL to "
                f"{STAWKA_VAT_POZA_KRAJEM!r} (podatek należy się za granicą), nie {pozycja.stawka_vat!r}.",
                kod="oss.stawka_vat_pl",
            )


def deklaracja(conn: sqlite3.Connection, rok: int, kwartal: int) -> Deklaracja:
    """Zestawienie VIU-DO za kwartał: per państwo konsumenta i stawka, netto i VAT w euro.

    Liczą się pozycje WSTO/TBE z kodem `np I` i wpisaną stawką państwa, czyli sprzedaż
    opodatkowana za granicą. Kwoty w złotych przelicza się kursem EBC z ostatniego dnia kwartału
    (art. 130c ust. 7). Zaokrąglenie raz na grupę (art. 130c ust. 4 pkt 2), nie na pozycję."""
    koniec = koniec_kwartalu(rok, kwartal)
    poczatek = date(rok, koniec.month - 2, 1)
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    # Deklaracja to sprzedaż z dnia w rejestracji OSS (art. 130c ust. 1), ta sama reguła co w rejestrze VAT.
    # Sprzedaż przed rejestracją, po jej zakończeniu i bez niej nie jest w VIU-DO, choć ma stawkę państwa.
    wiersze_bazy = [
        (waluta, kurs_nbp, kraj, stawka_txt, netto_txt)
        for data, waluta, kurs_nbp, kraj, stawka_txt, netto_txt in conn.execute(
            "SELECT f.data_sprzedazy, f.waluta, f.kurs_nbp, f.nabywca_kod_kraju, p.oss_stawka_panstwa, "
            "p.wartosc_netto "
            "FROM pozycja_faktury_sprzedazy AS p "
            "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
            f"WHERE p.oss_rodzaj IN ({','.join('?' * len(RODZAJE_PROGOWE))}) "
            "AND p.stawka_vat = ? AND p.oss_stawka_panstwa IS NOT NULL "
            f"AND f.status IN ({znaki}) AND f.data_sprzedazy BETWEEN ? AND ?",
            [*RODZAJE_PROGOWE, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE,
             poczatek.isoformat(), koniec.isoformat()],
        ).fetchall()
        if rejestracja_na(conn, date.fromisoformat(data)) is not None
    ]
    kurs_ebc_dzien: date | None = None
    kurs_ebc: Decimal | None = None
    if any(waluta == "PLN" for waluta, *_ in wiersze_bazy):
        kurs_ebc_dzien, kurs_ebc = kurs_ebc_na_koniec(conn, koniec)
    wiersze = _wiersze_z_bazy(
        [(waluta, kraj, stawka_txt, netto_txt) for waluta, _kurs_nbp, kraj, stawka_txt, netto_txt in wiersze_bazy],
        kurs_ebc,
    )
    return Deklaracja(
        rok=rok,
        kwartal=kwartal,
        koniec=koniec,
        kurs_ebc_pln=kurs_ebc,
        kurs_ebc_dzien=kurs_ebc_dzien,
        wiersze=wiersze,
        vat_ogolem=sum((w.vat_eur for w in wiersze), Decimal("0")),
    )


def _wiersze_z_bazy(
    pozycje: list[tuple[str, str, str, str]], kurs_ebc: Decimal | None
) -> tuple[WierszDeklaracji, ...]:
    """VIU-DO: pozycje (waluta, kraj, stawka, netto) przeliczone jednym kursem EBC z końca kwartału."""
    return _wiersze_w_euro(
        [(waluta, kraj, stawka, netto, kurs_ebc) for waluta, kraj, stawka, netto in pozycje]
    )


def _wiersze_w_euro(
    pozycje: list[tuple[str, str, str, str, Decimal | None]],
) -> tuple[WierszDeklaracji, ...]:
    """Pozycje (waluta, kraj, stawka, netto, kurs) zgrupowane per państwo i stawka; netto i VAT w euro,
    zaokrąglone raz na grupę (art. 130c ust. 4 pkt 2 i art. 138g ust. 4 ustawy o VAT). Kurs liczy się
    tylko dla złotych; w euro jest pomijany."""
    grupy: dict[tuple[str, Decimal], list[Decimal]] = {}
    for waluta, kraj, stawka_txt, netto_txt, kurs in pozycje:
        stawka = Decimal(stawka_txt)
        netto_eur = w_euro(Decimal(netto_txt), waluta, kurs)
        grupa = grupy.setdefault((kraj, stawka), [Decimal("0"), Decimal("0")])
        grupa[0] += netto_eur
        grupa[1] += netto_eur * stawka / Decimal("100")
    return tuple(
        WierszDeklaracji(kraj=kraj, stawka=stawka, netto_eur=zaokr(netto), vat_eur=zaokr(vat))
        for (kraj, stawka), (netto, vat) in sorted(grupy.items())
    )


@dataclass(frozen=True)
class ZgloszenieIoss:
    numer_im: str
    data_zgloszenia: date
    posrednik_numer_im: str | None


@dataclass(frozen=True)
class DeklaracjaIoss:
    """Deklaracja IOSS za miesiąc (art. 138g ust. 1-4 ustawy o VAT). Kwoty w euro."""

    rok: int
    miesiac: int
    koniec: date
    kurs_pln: Decimal | None
    kurs_ebc_dzien: date | None
    wiersze: tuple[WierszDeklaracji, ...]
    vat_ogolem: Decimal


@dataclass(frozen=True)
class WpisEwidencjiIoss:
    """Jedna transakcja w ewidencji IOSS (art. 138h ust. 1 ustawy o VAT), netto w walucie faktury."""

    numer_faktury: str
    data_sprzedazy: date
    kraj: str
    stawka_panstwa: str
    netto: Decimal
    waluta: str


@dataclass(frozen=True)
class ZestawienieIoss:
    """Wpis zestawienia miesięcznego IOSS: sprzedaż z miesiąca w jednym państwie i stawce. Netto w walucie
    wpisu; kurs złotego do euro tylko dla PLN."""

    id: int
    rok: int
    miesiac: int
    kraj: str
    stawka_panstwa: Decimal
    netto: Decimal
    waluta: str
    kurs_pln: Decimal | None


_KOLUMNY_ZESTAWIENIA = "id, rok, miesiac, kraj, stawka_panstwa, netto, waluta, kurs_pln"


def _zestawienie_z_wiersza(
    wiersz: tuple[int, int, int, str, str, str, str, str | None],
) -> ZestawienieIoss:
    id_wpisu, rok, miesiac, kraj, stawka, netto, waluta, kurs = wiersz
    return ZestawienieIoss(
        id=id_wpisu,
        rok=rok,
        miesiac=miesiac,
        kraj=kraj,
        stawka_panstwa=Decimal(stawka),
        netto=Decimal(netto),
        waluta=waluta,
        kurs_pln=None if kurs is None else Decimal(kurs),
    )


def zestawienia_ioss(conn: sqlite3.Connection, rok: int, miesiac: int | None = None) -> tuple[ZestawienieIoss, ...]:
    """Wpisy zestawienia za rok albo za jeden miesiąc, w kolejności wprowadzenia."""
    zapytanie = f"SELECT {_KOLUMNY_ZESTAWIENIA} FROM ioss_zestawienie WHERE rok = ?"
    parametry: list[object] = [rok]
    if miesiac is not None:
        zapytanie += " AND miesiac = ?"
        parametry.append(miesiac)
    zapytanie += " ORDER BY miesiac, id"
    return tuple(_zestawienie_z_wiersza(w) for w in conn.execute(zapytanie, parametry).fetchall())


def wpis_zestawienia_ioss(conn: sqlite3.Connection, id_wpisu: int) -> ZestawienieIoss | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY_ZESTAWIENIA} FROM ioss_zestawienie WHERE id = ?", (id_wpisu,)
    ).fetchone()
    return None if wiersz is None else _zestawienie_z_wiersza(wiersz)


def brak_sprzedazy_ioss(conn: sqlite3.Connection, rok: int, miesiac: int) -> date | None:
    """Dzień, w którym użytkownik potwierdził, że w miesiącu nie było sprzedaży IOSS; `None`, gdy nie potwierdzono."""
    wiersz = conn.execute(
        "SELECT potwierdzono FROM ioss_brak_sprzedazy WHERE rok = ? AND miesiac = ?", (rok, miesiac)
    ).fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def sprzedaz_ioss_na_fakturach(conn: sqlite3.Connection, rok: int, miesiac: int) -> bool:
    """Czy w miesiącu jest choć jedna faktura IOSS (ta sama reguła co w `deklaracja_ioss`)."""
    koniec = koniec_miesiaca(rok, miesiac)
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    wiersz = conn.execute(
        "SELECT 1 FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        "WHERE p.oss_rodzaj = ? AND p.stawka_vat = ? AND p.oss_stawka_panstwa IS NOT NULL "
        f"AND f.status IN ({znaki}) AND f.data_sprzedazy BETWEEN ? AND ? LIMIT 1",
        [RODZAJ_IOSS, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE, date(rok, miesiac, 1).isoformat(), koniec.isoformat()],
    ).fetchone()
    return wiersz is not None


def zgloszenie_ioss(conn: sqlite3.Connection) -> ZgloszenieIoss | None:
    wiersz = conn.execute(
        "SELECT numer_im, data_zgloszenia, posrednik_numer_im FROM ioss_rejestracja WHERE id = 1"
    ).fetchone()
    if wiersz is None:
        return None
    return ZgloszenieIoss(
        numer_im=wiersz[0],
        data_zgloszenia=date.fromisoformat(wiersz[1]),
        posrednik_numer_im=wiersz[2],
    )


def prog_ioss(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Próg IOSS w złotych dla sprzedaży w `rok`: kurs EBC z pierwszego dnia roboczego października
    roku poprzedniego (art. 31a ust. 5 ustawy o VAT). Ten dzień nie ma zapasowego: brak kursu to
    odmowa, bo wartość progu zależy od niego, a program nie zgaduje."""
    pierwszy = dzien_roboczy_numer(date(rok - 1, 9, 30), 1)
    kurs = _kurs_ebc_z_dnia(conn, pierwszy)
    if kurs is None:
        raise OssError(
            f"Brak kursu EBC z {pierwszy.isoformat()} (pierwszy dzień roboczy października {rok - 1}): "
            "próg procedury importu IOSS nie ma wartości bez niego. Wpisz go poleceniem "
            "`oss kurs-ebc --dzien RRRR-MM-DD --kurs K --zrodlo Z`.",
            kod="ioss.brak_kursu_progu",
        )
    return prog_ioss_pln(kurs)


def _sprawdz_ioss(
    conn: sqlite3.Connection,
    dane: DaneFaktury,
    pozycje: list[tuple[int, PozycjaFaktury, OssPozycja]],
) -> None:
    """Procedura importu IOSS: wszystkie odmowy przed rezerwacją numeru (AGENTS, reguła 8).
    Przepisy: art. 138a pkt 2 (próg 150 euro, bez wyrobów akcyzowych), art. 138b-138e (zgłoszenie),
    art. 138f (obowiązek przy akceptacji płatności; w programie data sprzedaży)."""
    if any(
        pozycja.oss is not None and pozycja.oss.rodzaj not in RODZAJE_IOSS
        for pozycja in dane.pozycje
    ):
        raise OssError(
            "Pozycje IOSS nie łączą się w jednej fakturze z WSTO, TBE ani poza OSS.",
            kod="ioss.mieszanie",
        )
    for numer, _pozycja, oss in pozycje:
        if oss.rodzaj == RODZAJ_IOSS_AKCYZA:
            raise OssError(
                f"Pozycja {numer}: wyrób akcyzowy nie wchodzi do procedury importu IOSS (art. 138a pkt 2 "
                "ustawy o VAT). Rozlicz tę sprzedaż poza procedurą.",
                kod="ioss.akcyza",
            )
    zgloszenie = zgloszenie_ioss(conn)
    if zgloszenie is None:
        raise OssError(
            "Brak zgłoszenia IOSS: sprzedaży w procedurze importu nie wystawia się bez numeru IM "
            "(art. 138e ustawy o VAT). Zgłoś IOSS poleceniem `oss ioss-zgloszenie`.",
            kod="ioss.brak_zgloszenia",
        )
    if dane.data_sprzedazy < zgloszenie.data_zgloszenia:
        # Numer IM obowiązuje od dnia zgłoszenia; wcześniejsza sprzedaż nie ma podstawy w procedurze.
        raise OssError(
            f"Sprzedaż z {dane.data_sprzedazy.isoformat()} jest przed zgłoszeniem IOSS od "
            f"{zgloszenie.data_zgloszenia.isoformat()}: numer IM wtedy nie obowiązywał. "
            "Rozlicz tę sprzedaż poza procedurą importu.",
            kod="ioss.przed_zgloszeniem",
        )
    if dane.waluta == "EUR":
        # Próg 150 euro jest w euro (art. 138a pkt 2): netto porównuje się z nim wprost, bez kursu.
        netto_eur = sum((pozycja.wartosc_netto for _n, pozycja, _o in pozycje), Decimal("0"))
        if netto_eur > PROG_IOSS_EUR:
            raise OssError(
                f"Przesyłka {netto_eur} EUR przekracza próg {PROG_IOSS_EUR} euro (art. 138a pkt 2 "
                "ustawy o VAT). Sprzedaż nie wchodzi do procedury importu: odmowa przed numerem.",
                kod="ioss.prog",
            )
    else:
        # Faktura w złotych: próg w złotych z kursu EBC z 1 października roku poprzedniego.
        kurs = dane.kurs.kurs if dane.kurs is not None else None
        try:
            wartosc = sum(
                (wartosc_pln(pozycja.wartosc_netto, dane.waluta, kurs) for _n, pozycja, _o in pozycje),
                Decimal("0"),
            )
        except ValueError as blad:
            raise OssError(str(blad), kod="oss.waluta") from blad
        prog = prog_ioss(conn, dane.data_sprzedazy.year)
        if zaokr(wartosc) > prog:
            raise OssError(
                f"Przesyłka {zaokr(wartosc)} zł przekracza próg {prog} zł (150 euro, art. 138a pkt 2 "
                "ustawy o VAT). Sprzedaż nie wchodzi do procedury importu: odmowa przed numerem.",
                kod="ioss.prog",
            )
    for numer, pozycja, oss in pozycje:
        if oss.stawka_panstwa is None:
            raise OssError(
                f"Pozycja {numer}: brak stawki VAT państwa konsumenta ({dane.nabywca.kod_kraju}). "
                "Wpisz stawkę ze źródłem przy pozycji; program nie przyjmuje wartości domyślnej.",
                kod="ioss.brak_stawki_panstwa",
            )
        if oss.zrodlo is None:
            raise OssError(
                f"Pozycja {numer}: stawka {oss.stawka_panstwa}% bez źródła. Wpisz, skąd ją wzięto.",
                kod="ioss.brak_zrodla_stawki",
            )
        if pozycja.stawka_vat != STAWKA_VAT_POZA_KRAJEM:
            raise OssError(
                f"Pozycja {numer}: w procedurze importu stawka VAT PL to "
                f"{STAWKA_VAT_POZA_KRAJEM!r} (podatek rozlicza się w procedurze), nie {pozycja.stawka_vat!r}.",
                kod="ioss.stawka_vat_pl",
            )
    # Ostatnia kontrola: program nie ma drogi wystawienia faktury IOSS. Pozycja `np I` bez stawki
    # i kwoty VAT państwa konsumenta trafiłaby do KSeF jako sprzedaż bez podatku (art. 106e ust. 1
    # pkt 12, 14 i 15 ustawy o VAT), a program wystawia tylko faktury w KSeF. Odmowa przed numerem.
    raise OssError(
        "Faktura IOSS nie wychodzi z programu: pozycja `np I` nie niesie stawki ani kwoty VAT państwa "
        "konsumenta, a program wystawia tylko faktury w KSeF. Rozlicz tę sprzedaż poza programem.",
        kod="ioss.faktura_poza_programem",
    )


def deklaracja_ioss(conn: sqlite3.Connection, rok: int, miesiac: int) -> DeklaracjaIoss:
    """Deklaracja IOSS za miesiąc (art. 138g ust. 1-4): per państwo konsumpcji i stawka, netto i VAT
    w euro. Liczy się sprzedaż z faktur IOSS (kod `np I` i wpisana stawka państwa) i zestawienie
    miesięczne. Miesiąc bez wpisów i bez potwierdzenia braku sprzedaży to odmowa: brak wpisów nie jest
    dowodem zera. Kurs złotego do euro jest jeden za miesiąc (art. 138g ust. 7), z ostatniego dnia
    miesiąca albo z pierwszego dnia publikacji po nim, gdy wtedy nie publikowano."""
    koniec = koniec_miesiaca(rok, miesiac)
    poczatek = date(rok, miesiac, 1)
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    faktury = conn.execute(
        "SELECT f.waluta, f.nabywca_kod_kraju, p.oss_stawka_panstwa, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        "WHERE p.oss_rodzaj = ? AND p.stawka_vat = ? AND p.oss_stawka_panstwa IS NOT NULL "
        f"AND f.status IN ({znaki}) AND f.data_sprzedazy BETWEEN ? AND ?",
        [RODZAJ_IOSS, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE,
         poczatek.isoformat(), koniec.isoformat()],
    ).fetchall()
    zestawienie = zestawienia_ioss(conn, rok, miesiac)
    if not faktury and not zestawienie and brak_sprzedazy_ioss(conn, rok, miesiac) is None:
        raise OssError(
            f"Brak wpisów IOSS za {miesiac:02d}.{rok}: wpisz sprzedaż zestawieniem "
            "(`oss ioss-zestawienie-dodaj`), a gdy sprzedaży nie było, potwierdź to "
            "(`oss ioss-brak-sprzedazy`). Program nie składa deklaracji zerowej bez jednego z nich.",
            kod="ioss.brak_zestawienia",
        )
    # Faktura w złotych nie niesie kursu wpisu: jej kurs to kurs EBC z `_kurs_miesiaca`. Ten kurs trafia do
    # każdej pozycji przed przeliczeniem, bo `w_euro` dla złotych wymaga kursu.
    pozycje: list[tuple[str, str, str, str, Decimal | None]] = [
        (waluta, kraj, stawka, netto, None) for waluta, kraj, stawka, netto in faktury
    ]
    pozycje += [
        (wpis.waluta, wpis.kraj, str(wpis.stawka_panstwa), str(wpis.netto), wpis.kurs_pln)
        for wpis in zestawienie
    ]
    kurs_ebc = _kurs_miesiaca(conn, koniec, pozycje)
    kurs = None if kurs_ebc is None else kurs_ebc[1]
    pozycje = [(waluta, kraj, stawka, netto, kurs) for waluta, kraj, stawka, netto, _ in pozycje]
    wiersze = _wiersze_w_euro(pozycje)
    return DeklaracjaIoss(
        rok=rok,
        miesiac=miesiac,
        koniec=koniec,
        kurs_pln=kurs,
        kurs_ebc_dzien=None if kurs_ebc is None else kurs_ebc[0],
        wiersze=wiersze,
        vat_ogolem=sum((w.vat_eur for w in wiersze), Decimal("0")),
    )


def _kurs_miesiaca(
    conn: sqlite3.Connection,
    koniec: date,
    pozycje: list[tuple[str, str, str, str, Decimal | None]],
) -> tuple[date, Decimal] | None:
    """Jeden kurs złotego do euro za miesiąc (art. 138g ust. 7 ustawy o VAT), z dniem, z którego pochodzi.
    Różne kursy w jednej deklaracji to odmowa. Gdy w miesiącu są pozycje w złotych, kurs musi zgadzać się
    z kursem EBC z ostatniego dnia miesiąca albo z pierwszego dnia publikacji po nim; brak kursu EBC w tabeli to
    odmowa `oss.brak_kursu_ebc`, nie pominięcie porównania."""
    kursy = {kurs for waluta, _kraj, _stawka, _netto, kurs in pozycje if waluta == "PLN" and kurs is not None}
    if len(kursy) > 1:
        raise OssError(
            f"Wpisy IOSS za {koniec.month:02d}.{koniec.year} mają różne kursy złotego: "
            f"{', '.join(sorted(str(k) for k in kursy))}. Kurs do deklaracji jest jeden, z ostatniego dnia "
            "miesiąca (art. 138g ust. 7): popraw wpisy.",
            kod="ioss.kurs_niespojny",
        )
    if not any(waluta == "PLN" for waluta, *_ in pozycje):
        return None
    dzien_ebc, ebc = kurs_ebc_na_koniec(conn, koniec)
    if kursy and kursy != {ebc}:
        raise OssError(
            f"Kurs {', '.join(sorted(str(k) for k in kursy))} zł za euro we wpisach IOSS nie zgadza się "
            f"z kursem EBC {ebc} z {dzien_ebc.isoformat()}. Popraw wpis albo tabelę kursów.",
            kod="ioss.kurs_nie_zgadza_sie_z_ebc",
        )
    return dzien_ebc, ebc


def ewidencja_ioss(conn: sqlite3.Connection, rok: int) -> tuple[WpisEwidencjiIoss, ...]:
    """Transakcje IOSS w roku, każda z numerem faktury (art. 138h ust. 1 ustawy o VAT). To zestawienie
    z bazy; przechowywanie przez 10 lat od końca roku (art. 138h ust. 3) to obowiązek podatnika."""
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    wiersze = conn.execute(
        "SELECT f.numer, f.data_sprzedazy, f.nabywca_kod_kraju, p.oss_stawka_panstwa, "
        "p.wartosc_netto, f.waluta "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj = ? AND f.status IN ({znaki}) AND substr(f.data_sprzedazy, 1, 4) = ? "
        "ORDER BY f.data_sprzedazy, f.numer, p.lp",
        [RODZAJ_IOSS, *STATUSY_WYSTAWIONE, f"{rok:04d}"],
    ).fetchall()
    return tuple(
        WpisEwidencjiIoss(
            numer_faktury=numer,
            data_sprzedazy=date.fromisoformat(data),
            kraj=kraj,
            stawka_panstwa=stawka,
            netto=Decimal(netto),
            waluta=waluta,
        )
        for numer, data, kraj, stawka, netto, waluta in wiersze
    )
