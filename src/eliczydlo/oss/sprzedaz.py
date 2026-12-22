"""Procedura OSS na bazie: odmowa przed wystawieniem faktury, próg sprzedaży i deklaracja VIU-DO.

Czyta `faktura_sprzedazy`, `pozycja_faktury_sprzedazy`, `oss_rejestracja` i `oss_kurs_ebc`.
Nic nie zapisuje; zapis (rejestracja, kurs, złożenie) jest w `eliczydlo.uslugi.oss`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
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

    @property
    def przekroczony(self) -> bool:
        return self.suma_poprzedni_rok > self.prog_pln or self.suma_biezacy_rok > self.prog_pln


def rejestracja(conn: sqlite3.Connection) -> date | None:
    wiersz = conn.execute("SELECT data_rejestracji FROM oss_rejestracja WHERE id = 1").fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def _kurs_ebc_z_dnia(conn: sqlite3.Connection, dzien: date) -> Decimal | None:
    wiersz = conn.execute(
        "SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = ?", (dzien.isoformat(),)
    ).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


def kurs_ebc_na_koniec(conn: sqlite3.Connection, koniec: date) -> tuple[date, Decimal]:
    """Kurs EBC z ostatniego dnia okresu (kwartału dla VIU-DO, miesiąca dla IOSS), a gdy wtedy nie
    publikowano, z pierwszego dnia publikacji po nim, także po weekendzie i dniu wolnym TARGET
    (art. 130c ust. 7 i art. 138g ust. 7 ustawy o VAT). Dzień publikacji wyznacza kalendarz, więc
    jest tylko jeden kandydat: gdy EBC publikował w ostatnim dniu, kurs z następnego dnia nie zastępuje
    brakującego kursu z tego dnia. Zwraca dzień kursu i kurs. Brak kursu to odmowa: program nie zgaduje."""
    dzien = koniec if dzien_publikacji_ebc(koniec) else pierwszy_dzien_publikacji_ebc_po(koniec)
    kurs = _kurs_ebc_z_dnia(conn, dzien)
    if kurs is None:
        raise OssError(
            f"Brak kursu EBC z {dzien.isoformat()}: ostatni dzień okresu to {koniec.isoformat()}, a kurs za "
            f"ten okres to kurs z dnia publikacji {dzien.isoformat()}. Wpisz kurs poleceniem "
            "`oss kurs-ebc --dzien RRRR-MM-DD --kurs K --zrodlo Z`.",
            kod="oss.brak_kursu_ebc",
        )
    return dzien, kurs


def _netto_progowe_zaliczki(netto: Decimal, pozycje: list[tuple[Decimal, bool]]) -> Decimal:
    """Netto zaliczki albo rozliczenia (ZAL, ROZ) przypadające na pozycje progowe (WSTO, TBE).

    Pozycje tych faktur opisują zamówienie i nie niosą kwot (art. 106f ust. 1 pkt 4), więc kwota faktury
    dzieli się w udziale wartości pozycji progowych w wartości całego zamówienia. Przy zamówieniu, którego
    pozycje sumują się do zera, udziału nie ma: wynik to zero, a `sprawdz_sprzedaz` takiej faktury nie przyjmuje.
    Pozycje: (netto pozycji, czy progowa)."""
    wszystkie = sum((wartosc for wartosc, _progowa in pozycje), Decimal("0"))
    if wszystkie == 0:
        return Decimal("0")
    progowe = sum((wartosc for wartosc, progowa in pozycje if progowa), Decimal("0"))
    return zaokr(netto * progowe / wszystkie)


def _suma_progowa_pln(conn: sqlite3.Connection, rok: int, *, do: date | None = None) -> Decimal:
    """Suma netto w złotych sprzedaży WSTO i TBE wystawionej w `rok` (do dnia `do`, jeśli podany).

    Na fakturze zaliczkowej i rozliczeniowej pozycje zamówienia to tylko opis (art. 106f ust. 1 pkt 4), więc
    liczy się z nich udział pozycji progowych, a kwotę niesie netto faktury (`_netto_progowe_zaliczki`).
    Sumowanie pozycji obu faktur policzyłoby tę samą dostawę dwa razy."""
    znaki = ",".join("?" * len(RODZAJE_PROGOWE))
    statusy = ",".join("?" * len(STATUSY_WYSTAWIONE))
    warunki = f"f.status IN ({statusy}) AND substr(f.data_sprzedazy, 1, 4) = ?"
    parametry: list[object] = [*STATUSY_WYSTAWIONE, f"{rok:04d}"]
    if do is not None:
        warunki += " AND f.data_sprzedazy <= ?"
        parametry.append(do.isoformat())
    fv = conn.execute(
        "SELECT f.data_sprzedazy, f.waluta, f.kurs_nbp, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({znaki}) AND f.seria NOT IN ('ZAL', 'ROZ') AND {warunki}",
        [*RODZAJE_PROGOWE, *parametry],
    ).fetchall()
    zal_roz = conn.execute(
        "SELECT f.id, f.waluta, f.kurs_nbp, f.netto "
        "FROM faktura_sprzedazy AS f "
        "WHERE f.seria IN ('ZAL', 'ROZ') AND EXISTS ("
        "SELECT 1 FROM pozycja_faktury_sprzedazy AS p "
        f"WHERE p.faktura_id = f.id AND p.oss_rodzaj IN ({znaki})) AND {warunki}",
        [*RODZAJE_PROGOWE, *parametry],
    ).fetchall()
    suma = Decimal("0")
    for _data, waluta, kurs, netto in fv:
        suma += wartosc_pln(Decimal(netto), waluta, None if kurs is None else Decimal(kurs))
    for faktura_id, waluta, kurs, netto in zal_roz:
        pozycje = conn.execute(
            "SELECT p.wartosc_netto, p.oss_rodzaj IN "
            f"({znaki}) FROM pozycja_faktury_sprzedazy AS p WHERE p.faktura_id = ?",
            [*RODZAJE_PROGOWE, faktura_id],
        ).fetchall()
        udzial = _netto_progowe_zaliczki(
            Decimal(netto), [(Decimal(wartosc), bool(progowa)) for wartosc, progowa in pozycje]
        )
        suma += wartosc_pln(udzial, waluta, None if kurs is None else Decimal(kurs))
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
    )


def _suma_progowa_z_nowa(
    conn: sqlite3.Connection, rok: int, *, do: date | None, nowa: tuple[date, Decimal]
) -> Decimal:
    """Suma progowa roku (do dnia `do`, a gdy None to cały rok) z dostawą `nowa` (dzień, kwota w złotych),
    której jeszcze nie ma w bazie."""
    suma = _suma_progowa_pln(conn, rok, do=do)
    dzien, kwota = nowa
    if dzien.year == rok and (do is None or dzien <= do):
        suma += kwota
    return suma


def _sprawdz_przesuniecie_progu(
    conn: sqlite3.Connection, dzien: date, wartosc: Decimal, *, potwierdzono: bool
) -> None:
    """Nowa dostawa z `dzien` może przesunąć próg na już wystawione późniejsze faktury krajowe (art. 22a ust. 2
    ustawy o VAT): sprzedaż zapisana jako krajowa, a po wcześniejszym wpisie dostawy o wcześniejszej dacie
    suma przekracza próg. Program nie zmienia wystawionych faktur (KSeF), więc bez potwierdzenia użytkownika
    odmawia i wymienia wszystkie takie faktury; po potwierdzeniu zapisuje dostawę, a korektę wystawia się poza programem.
    Odmowa tylko gdy nowa dostawa zmienia wynik; próg przekroczony wcześniej nie blokuje."""
    nowa = (dzien, zaokr(wartosc))
    znaki = ",".join("?" * len(RODZAJE_PROGOWE))
    kandydaci = conn.execute(
        "SELECT DISTINCT f.numer, f.data_sprzedazy FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({znaki}) AND p.stawka_vat != ? "
        f"AND f.status IN ({','.join('?' * len(STATUSY_WYSTAWIONE))}) AND f.data_sprzedazy > ? "
        "ORDER BY f.data_sprzedazy, f.numer",
        [*RODZAJE_PROGOWE, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE, dzien.isoformat()],
    ).fetchall()
    reg = rejestracja(conn)
    przesuniete: list[str] = []
    for numer, data_txt in kandydaci:
        data = date.fromisoformat(data_txt)
        prog = prog_pln_na_dzien(data)
        przed = cel_zagraniczny(
            prog_pln=prog,
            suma_poprzedni_rok=_suma_progowa_pln(conn, data.year - 1),
            suma_biezacy_do_dostawy=_suma_progowa_pln(conn, data.year, do=data),
            rejestracja=reg,
            data_sprzedazy=data,
        )
        po = cel_zagraniczny(
            prog_pln=prog,
            suma_poprzedni_rok=_suma_progowa_z_nowa(conn, data.year - 1, do=None, nowa=nowa),
            suma_biezacy_do_dostawy=_suma_progowa_z_nowa(conn, data.year, do=data, nowa=nowa),
            rejestracja=reg,
            data_sprzedazy=data,
        )
        if po and not przed:
            przesuniete.append(f"{numer} z {data.isoformat()}")
    if przesuniete and not potwierdzono:
        raise OssError(
            f"Dostawa z {dzien.isoformat()} przesuwa próg na wystawione wcześniej faktury: {'; '.join(przesuniete)}. "
            "Po przekroczeniu progu ich sprzedaż idzie w kraju konsumenta (art. 22a ust. 2 ustawy o VAT), a wystawiono "
            "je krajowo, więc po przekroczeniu wymagają korekty. Program nie zmienia wystawionych faktur (KSeF). "
            "Aby zapisać tę dostawę mimo to, potwierdź wystawienie (`--potwierdzam-przesuniecie-progu-oss` w CLI, "
            "zaznaczenie potwierdzenia w oknie i na stronie); korektę wystaw poza programem.",
            kod="oss.prog_przesuniety",
        )


def sprawdz_sprzedaz(conn: sqlite3.Connection, dane: DaneFaktury, *, potwierdzono_przesuniecie: bool = False) -> None:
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
    zaliczkowa = dane.zaliczka is not None or dane.rozliczone_zaliczki
    if zaliczkowa:
        # Jak w `_suma_progowa_pln`: udział pozycji progowych w zamówieniu z netto faktury.
        zamowienie = [(p.wartosc_netto, p.oss is not None and p.oss.rodzaj in RODZAJE_PROGOWE) for p in dane.pozycje]
        if sum((wartosc for wartosc, _progowa in zamowienie), Decimal("0")) == 0:
            raise OssError(
                "Zaliczka albo rozliczenie z pozycjami WSTO/TBE, których zamówienie ma wartość zero: udziału "
                "w progu nie da się policzyć. Wpisz kwoty pozycji zamówienia.",
                kod="oss.zal_bez_wartosci_pozycji",
            )
        udzial = _netto_progowe_zaliczki(dane.netto, zamowienie)
    try:
        if zaliczkowa:
            wartosc = wartosc_pln(udzial, dane.waluta, kurs)
        else:
            wartosc = sum(
                (wartosc_pln(p.wartosc_netto, dane.waluta, kurs) for _n, p, _o in progowe),
                Decimal("0"),
            )
    except ValueError as blad:
        raise OssError(str(blad), kod="oss.waluta") from blad
    dzien = dane.data_sprzedazy
    _sprawdz_przesuniecie_progu(conn, dzien, wartosc, potwierdzono=potwierdzono_przesuniecie)
    zagraniczna = cel_zagraniczny(
        prog_pln=prog_pln_na_dzien(dzien),
        suma_poprzedni_rok=_suma_progowa_pln(conn, dzien.year - 1),
        suma_biezacy_do_dostawy=_suma_progowa_pln(conn, dzien.year, do=dzien) + zaokr(wartosc),
        rejestracja=rejestracja(conn),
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
    (art. 130c ust. 7). Zaokrąglenie raz na grupę (art. 130c ust. 4 pkt 2), nie na pozycję.
    Sprzedaż sprzed zgłoszenia OSS jest rozliczana poza procedurą (art. 130c ust. 1), więc do VIU-DO nie
    wchodzi. Bez zgłoszenia i ze sprzedażsą OSS w kwartale program odmawia: nie ma czego składać."""
    koniec = koniec_kwartalu(rok, kwartal)
    poczatek = date(rok, koniec.month - 2, 1)
    reg = rejestracja(conn)
    od = poczatek if reg is None or reg <= poczatek else reg
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    wiersze_bazy = conn.execute(
        "SELECT f.waluta, f.kurs_nbp, f.nabywca_kod_kraju, p.oss_stawka_panstwa, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({','.join('?' * len(RODZAJE_PROGOWE))}) "
        "AND p.stawka_vat = ? AND p.oss_stawka_panstwa IS NOT NULL "
        f"AND f.status IN ({znaki}) AND f.data_sprzedazy BETWEEN ? AND ?",
        [*RODZAJE_PROGOWE, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE,
         od.isoformat(), koniec.isoformat()],
    ).fetchall()
    if reg is None and wiersze_bazy:
        raise OssError(
            f"Sprzedaż OSS w kwartale {rok} Q{kwartal} jest, a zgłoszenia OSS nie ma. VIU-DO składa się po "
            "zarejestrowaniu (`oss zarejestruj`), a sprzedaż przed zgłoszeniem rozlicza się poza procedurą.",
            kod="oss.brak_rejestracji",
        )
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
