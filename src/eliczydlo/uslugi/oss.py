"""Procedura OSS, warstwa usług. CLI, okno i strona wołają te same funkcje przez `klienci.polecenia`.

* `zarejestruj` zapisuje rejestrację w procedurze unijnej (art. 130b ustawy o VAT); od tego dnia
  każda sprzedaż WSTO/TBE idzie w kraju konsumenta, a do dnia zakończenia.
* `korekta_rejestracji` poprawia datę rejestracji i datę zakończenia, z wpisem w dzienniku.
* `ustaw_kurs_ebc` wpisuje kurs EBC z ostatniego dnia kwartału do przeliczenia kwot VIU-DO.
* `zloz_deklaracje` odnotowuje złożenie VIU-DO w rejestrze złożeń. Program niczego nie wysyła.
* `deklaracja` i `stan` tylko czytają.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError, OssError, VatJpkError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import KRAJE_UE
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import czy_numer_im, koniec_kwartalu, koniec_miesiaca, zaokr
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

RODZAJ_ZLOZENIA = "VIU-DO"
RODZAJ_ZLOZENIA_IOSS = "VIOSS-DO"

#: Od 1.01.2027 procedury importu nie stosuje się do podatnika zwolnionego z VAT z art. 113 ust. 1 i 9, art. 113a
#: i 113b (art. 138b ust. 1a ustawy o VAT, dodany art. 1 pkt 12 ustawy z 22.10.2026, Dz.U. 2026 poz. 1509;
#: art. 8 tej ustawy). Program zna z kartoteki tylko status „zwolniony”, czyli art. 113 ust. 1 i 9.
OD_KIEDY_ZWOLNIENIE_WYLACZA_IOSS = date(2027, 1, 1)


def _zwolniony_z_vat(conn: sqlite3.Connection, dzien: date) -> bool:
    okres = podatki_status_vat.na_dzien(conn, dzien)
    return okres is not None and okres.status_vat == "zwolniony"


def zarejestruj(conn: sqlite3.Connection, *, kontekst: Kontekst, data_rejestracji: date) -> None:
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
        if okresy and data_rejestracji < okresy[-1][1]:
            raise OssError(
                f"Nowy okres rejestracji nie może zacząć się przed zakończeniem poprzedniego "
                f"({okresy[-1][1].isoformat()}).",
                kod="oss.rejestracja_przed_zakonczeniem",
            )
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
        _przelicz_po_zmianie_dat(conn)


def korekta_rejestracji(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_rejestracji: date | None = None,
    data_zakonczenia: date | None = None,
    usun_zakonczenie: bool = False,
) -> None:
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
        if len(okresy) > 1 and nowy_poczatek < okresy[-2][1]:
            raise OssError(
                f"Rejestracja nie może zacząć się przed zakończeniem poprzedniego okresu ({okresy[-2][1].isoformat()}).",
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
        _przelicz_po_zmianie_dat(conn)


def _iso_lub_brak(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


@dataclass(frozen=True)
class ZmianaWiersza:
    """Wiersz rejestru VAT sprzedaży, którego flaga OSS nie zgadza się z datami rejestracji. `zamkniety` to powód,
    dla którego program go nie rusza (złożony JPK albo VIU-DO, brak oznaczeń GTU i TP); `None` znaczy, że przeliczy."""

    faktura_id: int
    numer: str
    okres: str
    oss_procedura_przed: bool
    oss_procedura_po: bool
    zamkniety: str | None


def _powod_viu_do(conn: sqlite3.Connection, okres: str) -> str | None:
    """Czy VIU-DO za kwartał, do którego należy `okres` wiersza, jest już złożona. Jej kwoty idą z wierszy."""
    rok, miesiac = (int(czesc) for czesc in okres.split("-"))
    kwartal = (miesiac - 1) // 3 + 1
    if uslugi_zlozenia.czy_zlozono(
        conn, kanal="inny", rodzaj=RODZAJ_ZLOZENIA, okres=sprzedaz.okres_viu_do(rok, kwartal)
    ):
        return f"za {kwartal}. kwartał {rok} złożono VIU-DO"
    return None


def _powod_zamkniecia(conn: sqlite3.Connection, faktura_id: int, okres: str) -> str | None:
    powod = rv_model.powod_zamkniecia_okresu(conn, okres) or _powod_viu_do(conn, okres)
    if powod is not None:
        return powod
    try:
        rv_model.gtu_i_tp_faktury(conn, faktura_id)
    except VatJpkError:
        return "brak zapisanych oznaczeń GTU i TP, których program nie zgaduje"
    return None


def plan_przeliczenia(conn: sqlite3.Connection) -> tuple[ZmianaWiersza, ...]:
    """Wiersze rejestru VAT sprzedaży, których flaga `oss_procedura` nie zgadza się z regułą dla bieżących dat
    rejestracji. Tylko odczyt."""
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    kandydaci = kursor.execute(
        "SELECT r.faktura_sprzedazy_id, r.okres, r.oss_procedura, f.numer, f.data_sprzedazy, f.data_wystawienia "
        "FROM rejestr_vat_sprzedaz AS r JOIN faktura_sprzedazy AS f ON f.id = r.faktura_sprzedazy_id "
        "WHERE r.faktura_sprzedazy_id IN "
        "(SELECT faktura_id FROM pozycja_faktury_sprzedazy WHERE oss_rodzaj IS NOT NULL) "
        "ORDER BY r.faktura_sprzedazy_id"
    ).fetchall()
    zmiany: list[ZmianaWiersza] = []
    for wiersz in kandydaci:
        pozycje = kursor.execute(
            "SELECT stawka_vat, wartosc_netto, kwota_vat, stan_przed, oss_rodzaj, oss_stawka_panstwa "
            "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
            (wiersz["faktura_sprzedazy_id"],),
        ).fetchall()
        procedura = rv_model.czy_oss_procedura(conn, wiersz["data_sprzedazy"], wiersz["data_wystawienia"], pozycje)
        przed = bool(wiersz["oss_procedura"])
        if procedura == przed:
            continue
        faktura_id = wiersz["faktura_sprzedazy_id"]
        zmiany.append(
            ZmianaWiersza(
                faktura_id=faktura_id,
                numer=wiersz["numer"],
                okres=wiersz["okres"],
                oss_procedura_przed=przed,
                oss_procedura_po=procedura,
                zamkniety=_powod_zamkniecia(conn, faktura_id, wiersz["okres"]),
            )
        )
    return tuple(zmiany)


def _przelicz_wiersz(conn: sqlite3.Connection, zmiana: ZmianaWiersza) -> None:
    """Wiersz rejestru VAT zasila się od nowa z faktury (ta sama funkcja co przy wystawieniu), a stary idzie do
    dziennika z flagą przed i po."""
    stary = conn.execute(
        "SELECT id FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (zmiana.faktura_id,)
    ).fetchone()
    conn.execute("DELETE FROM rejestr_vat_sprzedaz WHERE id = ?", (stary[0],))
    gtu, tp = rv_model.gtu_i_tp_faktury(conn, zmiana.faktura_id)
    rv_model.zasilanie_sprzedaz(conn, zmiana.faktura_id, gtu=gtu, tp=tp)
    dziennik.zapisz(
        conn,
        operacja="rejestr_vat_sprzedaz_przeliczona_oss",
        encja="faktura_sprzedazy",
        encja_id=zmiana.faktura_id,
        dane_przed={"oss_procedura": zmiana.oss_procedura_przed},
        dane_po={"oss_procedura": zmiana.oss_procedura_po, "numer": zmiana.numer},
    )


def _przelicz_po_zmianie_dat(conn: sqlite3.Connection) -> None:
    """Po zmianie dat rejestracji: wszystkie wiersze do przeliczenia od razu, albo odmowa z listą, gdy któryś
    leży w złożonym okresie. Sprzedaż nie może zniknąć z obu rozliczeń po cichu."""
    plan = plan_przeliczenia(conn)
    zamkniete = [zmiana for zmiana in plan if zmiana.zamkniety is not None]
    if zamkniete:
        opisy = "; ".join(f"{z.numer} ({z.zamkniety})" for z in zamkniete)
        raise OssError(
            f"Daty nie zmieniono: wiersze rejestru VAT w zamkniętych okresach nie przeliczą się same: {opisy}. "
            "Korekta tych wierszy idzie poza programem.",
            kod="oss.wiersze_w_zamknietym_okresie",
        )
    for zmiana in plan:
        _przelicz_wiersz(conn, zmiana)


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
        if data_zgloszenia >= OD_KIEDY_ZWOLNIENIE_WYLACZA_IOSS and _zwolniony_z_vat(conn, data_zgloszenia):
            raise OssError(
                "Od 1.01.2027 procedura importu IOSS nie przysługuje podatnikowi zwolnionemu z VAT z art. 113 ust. 1 "
                "i 9 ustawy o VAT (art. 138b ust. 1a). Profil VAT ma w tym dniu status „zwolniony”, więc zgłoszenie "
                "odmawiam. Jeśli zwolnienia nie ma, popraw status w profilu zgodnie z faktami.",
                kod="ioss.zwolnienie_art_113",
            )
        conn.execute(
            "INSERT INTO ioss_rejestracja (id, numer_im, data_zgloszenia, posrednik_numer_im) "
            "VALUES (1, ?, ?, ?)",
            (numer, data_zgloszenia.isoformat(), posrednik),
        )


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

    Te same granice czasu co VIU-DO: po końcu miesiąca i nie później niż dziś wg zegara programu."""
    if not 1 <= miesiac <= 12:
        raise OssError(f"Miesiąc to 1-12, nie {miesiac}.", kod="ioss.miesiac")
    okres = f"{rok:04d}-{miesiac:02d}"
    koniec = koniec_miesiaca(rok, miesiac)
    with operacja(conn, kontekst), transakcja(conn):
        if zlozono <= koniec:
            raise OssError(
                f"Złożenie {zlozono.isoformat()} nie jest późniejsze niż koniec miesiąca ({koniec.isoformat()}). "
                "Deklaracja IOSS składa się po zakończeniu miesiąca, którego dotyczy.",
                kod="ioss.zlozenie_przed_koncem_miesiaca",
            )
        _sprawdz_czas_zlozenia(koniec=koniec, zlozono=zlozono, dzisiaj=dzisiaj, prefiks="ioss", okres=okres)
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


def ewidencja_ioss(conn: sqlite3.Connection, rok: int) -> tuple[sprzedaz.WpisEwidencjiIoss, ...]:
    return sprzedaz.ewidencja_ioss(conn, rok)


def wydruk_ewidencji_ioss(
    wpisy: tuple[sprzedaz.WpisEwidencjiIoss, ...],
    zestawienia: tuple[sprzedaz.ZestawienieIoss, ...],
    rok: int,
) -> str:
    """Zestawienie IOSS za rok, tekstem: jedna linia na fakture i jedna na wpis zestawienia miesięcznego.
    To nie jest ewidencja z art. 138h ust. 1 ustawy o VAT: ta wymaga pól z art. 63c ust. 2 rozporządzenia
    282/2011, których program nie prowadzi."""
    linie = [
        f"Zestawienie IOSS za {rok} (pomocnicze, nie ewidencja z art. 138h; kwoty w walucie wpisu, netto)."
    ]
    if not wpisy and not zestawienia:
        linie.append("Brak transakcji IOSS w tym roku.")
    for wpis in wpisy:
        linie.append(
            f"{wpis.data_sprzedazy.isoformat()} {wpis.numer_faktury} {wpis.kraj}, "
            f"stawka {wpis.stawka_panstwa}%: netto {wpis.netto} {wpis.waluta}"
        )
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
            "miesiąca wymaga korekty poza programem.",
            kod="ioss.okres_zlozony",
        )


def zapisz_zestawienie_ioss(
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
            _zwolniony_z_vat(conn, poczatek) or _zwolniony_z_vat(conn, koniec_miesiaca(rok, miesiac))
        ):
            raise OssError(
                f"Za {miesiac:02d}.{rok} profil VAT ma status „zwolniony”: od 1.01.2027 procedura importu IOSS nie "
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


def usun_zestawienie_ioss(conn: sqlite3.Connection, *, kontekst: Kontekst, id_wpisu: int) -> None:
    """Usuwa wpis zestawienia IOSS. Za miesiąc ze złożonym VIOSS-DO wpisy się nie usuwa."""
    with operacja(conn, kontekst), transakcja(conn):
        wpis = sprzedaz.wpis_zestawienia_ioss(conn, id_wpisu)
        if wpis is None:
            raise OssError(f"Brak wpisu zestawienia IOSS o numerze {id_wpisu}.", kod="ioss.brak_wpisu")
        _sprawdz_okres_zapisu(conn, wpis.rok, wpis.miesiac)
        conn.execute("DELETE FROM ioss_zestawienie WHERE id = ?", (id_wpisu,))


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
        if sprzedaz.zestawienia_ioss(conn, rok, miesiac) or sprzedaz.sprzedaz_ioss_na_fakturach(conn, rok, miesiac):
            raise OssError(
                f"Za {miesiac:02d}.{rok} są wpisy IOSS (zestawienie albo faktury), więc sprzedaż była. "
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
    linie = [f"Zestawienie miesięczne IOSS za {miesiac:02d}.{rok}, kwoty netto w walucie wpisu."]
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
