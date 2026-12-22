"""Usługa dywidendy, zaliczki i odsetek od pożyczki wspólnika: jedyna droga zapisu dla CLI, okna i strony.

Każda odmowa jest sprawdzana PRZED zapisem wiersza (`podatki.dywidenda.sprawdz_wpis`, daty, kartoteka
CIT). Wpis i dziennik idą w jednej transakcji. Podatek liczy się przy wpisie i zapisuje w wierszu,
żeby późniejsza zmiana stawki nie przepisała wypłaty, która już się odbyła.

Bilans spółki (KSH art. 233 § 1) sprawdza się, gdy są księgi za rok obrotowy wypłaty. Gdy ich nie
ma, wynik niesie komunikat, że warunku nie sprawdzono: brak ksiąg nie jest zgodą na wypłatę."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import art233
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.podatki import dywidenda as podatki_dywidenda
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import estonski as uslugi_estonski
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_spolki_wspolnika
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model


@dataclass(frozen=True)
class WynikDywidendy:
    """Zapisana dywidenda albo zaliczka: podatek, terminy i ostrzeżenia dla wpisującego."""

    id: int
    rodzaj: str
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar
    ostrzezenia: tuple[str, ...]
    #: Pomniejszenie PIT z art. 30a ust. 19 przy dywidendzie z zysku ryczałtowego, zł (0 poza ryczałtem).
    pomniejszenie: Decimal = Decimal("0")


@dataclass(frozen=True)
class WynikOdsetek:
    """Zapisane odsetki od pożyczki wspólnika: podatek, termin wpłaty i ostrzeżenia dla wpisującego."""

    id: int
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar
    ostrzezenia: tuple[str, ...] = ()


def _grosze(kwota: Decimal) -> int:
    return int((kwota * 100).quantize(Decimal("1")))


def _wspolnik(tekst: str) -> str:
    wspolnik = tekst.strip()
    if not wspolnik:
        raise NieprawidloweDaneError("Podaj nazwę wspólnika, której program użyje w zapisie.", kod="dywidenda.wspolnik")
    return wspolnik


def _udzial_bps(udzial: Decimal) -> int:
    """Udział wspólnika w procentach na punkty bazowe (10000 = 100 %). Ułamek poza setnymi to odmowa."""
    bps = udzial * 100
    if bps != bps.to_integral_value() or not 0 < bps <= 10000:
        raise NieprawidloweDaneError(
            f"Udział {udzial} % nie jest prawidłowy: podaj procent większy od zera i nie większy niż 100, "
            "z co najwyżej dwoma miejscami po przecinku.",
            kod="dywidenda.udzial",
        )
    return int(bps)


def _wymagaj_poza_likwidacja(conn: sqlite3.Connection, dzien_wyplaty: date) -> None:
    """KSH art. 275 § 2: w okresie likwidacji nie można, nawet częściowo, wypłacać wspólnikom zysków
    ani dokonywać podziału majątku przed spłaceniem wszystkich zobowiązań. Program nie wie, czy zobowiązania
    są spłacone, więc każda wypłata od dnia otwarcia likwidacji jest odmową."""
    otwarta = uslugi_likwidacja.stan(conn)
    if otwarta is not None and otwarta.data_otwarcia <= dzien_wyplaty:
        raise NieprawidloweDaneError(
            f"Spółka jest w likwidacji od {otwarta.data_otwarcia.isoformat()}, a wypłata przypada na "
            f"{dzien_wyplaty.isoformat()}. W okresie likwidacji nie można, nawet częściowo, wypłacać "
            "wspólnikom zysków ani dokonywać podziału majątku przed spłaceniem wszystkich zobowiązań "
            "(KSH art. 275 § 2). Program nie wpisuje takiej dywidendy ani zaliczki.",
            kod="dywidenda.likwidacja",
        )


def _sprawdz_udzialy_w_podziale(conn: sqlite3.Connection, *, podzial_id: int, wspolnik: str, bps: int) -> None:
    """Udziały wspólników w jednym podziale sumują się co najwyżej do 100 %, a wspólnik ma jeden udział we
    wszystkich swoich ratach z tego podziału (art. 30a ust. 19 pkt 1 ustawy o PIT: udział w zysku podzielonym)."""
    wiersze = conn.execute(
        "SELECT wspolnik, MIN(udzial_bps), MAX(udzial_bps) FROM dywidenda WHERE podzial_id = ? GROUP BY wspolnik",
        (podzial_id,),
    ).fetchall()
    for nazwa, najmniej, najwiecej in wiersze:
        if nazwa == wspolnik and (int(najmniej) != bps or int(najwiecej) != bps):
            raise NieprawidloweDaneError(
                f"Wspólnik {wspolnik} ma w podziale nr {podzial_id} inny udział niż {bps / 100:.2f} %. Udział to stała "
                "wspólnika w podziale, więc program go nie zmienia.",
                kod="dywidenda.udzial_wspolnika",
            )
    inne = sum(int(najwiecej) for nazwa, _, najwiecej in wiersze if nazwa != wspolnik)
    if inne + bps > 10000:
        raise NieprawidloweDaneError(
            f"Udziały wspólników w podziale nr {podzial_id} razem przekroczyłyby 100 %. Wpis z udziałem "
            f"{bps / 100:.2f} % nie przejdzie, bo inni wspólnicy mają już {inne / 100:.2f} %.",
            kod="dywidenda.udzial_suma",
        )


def _pomniejszenie_estonskie(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    kwota_grosze: int,
    uchwala: date,
    rok_obrotowy: int,
    data_wyplaty: date,
    podzial_id: int | None,
    udzial: Decimal | None,
    wspolnik: str,
) -> tuple[int, int | None, int | None]:
    """Limit pomniejszenia PIT z art. 30a ust. 19 w groszach, z numerem podziału i udziałem w bps.

    Poza ryczałtem (kartoteka CIT na dzień wypłaty) podział i udział nie mają sensu, więc ich podanie to
    odmowa. W ryczałcie dywidenda musi wskazywać podział z uchwały o tej samej dacie, a łączne wypłaty z tego
    podziału nie mogą przekroczyć jego kwoty. Zaliczka na dywidendę w ryczałcie odmawia: art. 28p ust. 3.

    Limit to należne pomniejszenie wspólnika od całego podziału (90 % albo 70 % iloczynu udziału i ryczałtu)
    minus to, co odjęły wcześniejsze raty tego wspólnika z tego podziału. Suma pomniejszeń wszystkich rat
    nie przekracza więc pomniejszenia od podziału. Przycięcie do PIT tej raty robi wołający."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=data_wyplaty)
    if profil is None or profil.status_podatnika != "ryczalt":
        if podzial_id is not None or udzial is not None:
            raise NieprawidloweDaneError(
                "Podział i udział podaje się tylko przy zysku z ryczałtu od dochodów spółek. Kartoteka CIT na dzień "
                "wypłaty wskazuje inną formę.",
                kod="dywidenda.podzial_bez_ryczaltu",
            )
        return 0, None, None
    if rodzaj != podatki_dywidenda.RODZAJ_DYWIDENDA:
        raise NieprawidloweDaneError(
            "Zaliczka na dywidendę ze spółki na ryczałcie wymaga odliczenia ryczałtu z art. 28p ust. 3 ustawy o CIT, "
            "którego program nie liczy: rozlicza się ją poza programem.",
            kod="dywidenda.zaliczka_ryczalt",
        )
    if podzial_id is None or udzial is None:
        raise NieprawidloweDaneError(
            "Dywidenda z zysku na ryczałcie wymaga podziału (numer pozycji ryczałtu z uchwały, `estonski podstawa dodaj`) "
            "i udziału wspólnika w zysku w procentach. Od nich zależy pomniejszenie PIT z art. 30a ust. 19.",
            kod="dywidenda.ryczalt_brak_podzialu",
        )
    wiersz = conn.execute(
        "SELECT rodzaj, data, kwota_grosze, ryczalt_grosze, rok_zysku FROM estonski_podstawa WHERE id = ?",
        (podzial_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != "podzielony_zysk":
        raise NieprawidloweDaneError(f"Nie ma podziału zysku nr {podzial_id}.", kod="dywidenda.podzial")
    data_uchwaly, kwota_podzialu, ryczalt_podzialu = str(wiersz[1]), int(wiersz[2]), int(wiersz[3])
    if data_uchwaly != uchwala.isoformat():
        raise NieprawidloweDaneError(
            f"Uchwała z {uchwala.isoformat()} nie jest uchwałą podziału nr {podzial_id} z {data_uchwaly}.",
            kod="dywidenda.podzial_uchwala",
        )
    # Dywidenda wypłaca zysk roku obrotowego, z którego uchwalono podział: inny rok to inny zysk i inny limit.
    if int(wiersz[4]) != rok_obrotowy:
        raise NieprawidloweDaneError(
            f"Dywidenda za rok obrotowy {rok_obrotowy} nie może pochodzić z podziału nr {podzial_id}, "
            f"który dzieli zysk roku {wiersz[4]}.",
            kod="dywidenda.podzial_rok",
        )
    wyplacone = int(conn.execute(
        "SELECT COALESCE(SUM(kwota_grosze), 0) FROM dywidenda WHERE podzial_id = ?", (podzial_id,)
    ).fetchone()[0])
    if wyplacone + kwota_grosze > kwota_podzialu:
        raise NieprawidloweDaneError(
            f"Wypłaty z podziału nr {podzial_id} razem z tą kwotą przekroczyłyby kwotę uchwały "
            f"({kwota_podzialu / 100:.2f} zł).",
            kod="dywidenda.podzial_przekroczony",
        )
    zawiadomienie = uslugi_estonski.zawiadomienie_dla_daty(conn, uchwala)
    if zawiadomienie is None:
        raise NieprawidloweDaneError(
            f"Nie ma zawiadomienia ZAW-RD za okres uchwały {uchwala.isoformat()}, więc stawki ryczałtu nie ustalono.",
            kod="dywidenda.brak_zawiadomienia",
        )
    bps = _udzial_bps(udzial)
    _sprawdz_udzialy_w_podziale(conn, podzial_id=podzial_id, wspolnik=wspolnik, bps=bps)
    status = uslugi_estonski.wymagany_status_roku(conn, uchwala.year)
    nalezne = podatki_estonski.pomniejszenie_pit_grosze(ryczalt_podzialu, bps, status, data_wyplaty)
    od_calego_podzialu = podatki_estonski.pomniejszenie_pit_grosze(ryczalt_podzialu, 10000, status, data_wyplaty)
    juz_wspolnika = int(conn.execute(
        "SELECT COALESCE(SUM(pomniejszenie_grosze), 0) FROM dywidenda WHERE podzial_id = ? AND wspolnik = ?",
        (podzial_id, wspolnik),
    ).fetchone()[0])
    juz_podzialu = int(conn.execute(
        "SELECT COALESCE(SUM(pomniejszenie_grosze), 0) FROM dywidenda WHERE podzial_id = ?", (podzial_id,)
    ).fetchone()[0])
    # Drugi limit pilnuje, by zaokrąglenia udziałów w złotych nie dały razem więcej niż pomniejszenie od całego podziału.
    return max(0, min(nalezne - juz_wspolnika, od_calego_podzialu - juz_podzialu)), podzial_id, bps


def _ostrzezenia_art233(conn: sqlite3.Connection, rok_obrotowy: int) -> tuple[str, ...]:
    """Ostrzeżenie z bilansu za rok obrotowy, albo komunikat, że bilansu nie ma i nie sprawdzono."""
    okres = ksiegi_model.okres_dla_daty(conn, date(rok_obrotowy, 12, 31))
    if okres is None:
        return (
            (
                f"Brak ksiąg za rok {rok_obrotowy}: ostrzeżenie z KSH art. 233 § 1 nie zostało "
                "sprawdzone z bilansu."
            ),
        )
    try:
        sprawozdanie = ksiegi_sprawozdanie.sporzadz(conn, okres=okres)
    except KsiegiError as blad:
        # To ostrzeżenie, a nie warunek wypłaty: brak bilansu nie zabiera wpisu, podatku ani terminu.
        return (f"Ostrzeżenie z KSH art. 233 § 1 nie zostało sprawdzone z bilansu: {blad}",)

    tekst = art233.z_pasywow((w.pozycja, w.kwota) for w in sprawozdanie.pasywa)
    return () if tekst is None else (tekst,)


@dataclass(frozen=True)
class StanRyczaltu:
    """Czy wypłata z dnia wypłaty idzie z ryczałtu i, gdy tak, jakie podziały zysku można wskazać."""

    ryczalt: bool
    podzialy: tuple[uslugi_estonski.Podstawa, ...]


def podzialy_zysku_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int
) -> tuple[uslugi_estonski.Podstawa, ...]:
    """Pozycje „podział zysku” z ryczałtu za rok uchwały, chronologicznie. Czysty odczyt; JDG odmawia."""
    wymagaj_spolki_wspolnika(cfg)
    return tuple(
        p for p in uslugi_estonski.pozycje(conn, rok=rok) if p.rodzaj == podatki_estonski.RODZAJ_PODZIELONY_ZYSK
    )


def stan_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date, rok: int) -> StanRyczaltu:
    """Kartoteka CIT na dzień wypłaty. Przy ryczałcie dołącza podziały zysku za `rok`, żeby wpisujący
    wybrał podział i udział. Czysty odczyt: nie odmawia wpisu, odmowę wydaje zapis."""
    wymagaj_spolki_wspolnika(cfg)
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=na_dzien)
    if profil is None or profil.status_podatnika != "ryczalt":
        return StanRyczaltu(ryczalt=False, podzialy=())
    return StanRyczaltu(ryczalt=True, podzialy=podzialy_zysku_ryczaltu(cfg, conn, rok=rok))


def _termin_pit8ar(rok_wyplaty: int) -> date:
    """Termin PIT-8AR za rok wypłaty po przesunięciu na dzień roboczy: 31 stycznia przypadający w sobotę
    albo niedzielę przechodzi na najbliższy dzień roboczy (art. 12 § 5 Ordynacji podatkowej), tak jak w
    terminarzu. Datę ustawową podaje `terminarz_model.pit8ar_roczny`."""
    ustawowa, _opis = terminarz_model.pit8ar_roczny([rok_wyplaty])[0]
    return terminarz_model.przesun_na_dzien_roboczy(ustawowa)


def zapisz_dywidende(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    wspolnik: str,
    rok_obrotowy: int,
    uchwala: date,
    dzien_dywidendy: date | None,
    kwota: Decimal,
    data_wyplaty: date | None,
    podstawa_zaliczki: Decimal | None = None,
    podzial_id: int | None = None,
    udzial: Decimal | None = None,
) -> WynikDywidendy:
    """Wpis dywidendy albo zaliczki wspólnikowi: podatek 19 % przy wypłacie, termin wpłaty i
    wiersz PIT-8AR. Odmowa, gdy podmiot nie jest spółką z o.o., gdy brakuje daty wypłaty, gdy wypłata
    przypada w likwidacji (KSH art. 275 § 2) albo gdy wpis łamie KSH art. 193-195. Na ryczałcie od dochodów spółek dywidenda pomniejsza PIT o ryczałt od swojego
    podziału (art. 30a ust. 19)."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    kwota_g = _grosze(kwota)
    podstawa_g = None if podstawa_zaliczki is None else _grosze(podstawa_zaliczki)
    dzien_wyplaty = podatki_dywidenda.sprawdz_wpis(
        rodzaj=rodzaj,
        uchwala=uchwala,
        dzien_dywidendy=dzien_dywidendy,
        podstawa_zaliczki_grosze=podstawa_g,
        kwota_grosze=kwota_g,
        data_wyplaty=data_wyplaty,
    )
    _wymagaj_poza_likwidacja(conn, dzien_wyplaty)
    limit_g, podzial_n, udzial_bps = _pomniejszenie_estonskie(
        conn,
        rodzaj=rodzaj,
        kwota_grosze=kwota_g,
        uchwala=uchwala,
        rok_obrotowy=rok_obrotowy,
        data_wyplaty=dzien_wyplaty,
        podzial_id=podzial_id,
        udzial=udzial,
        wspolnik=wspolnik_n,
    )
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, dzien_wyplaty)
    wiersz_przed = pit8ar.wiersz_pit8ar(przychod=kwota, stawka=stawka)
    # Pomniejszenie nie zejdzie PIT poniżej zera: zapisuje się kwotę faktycznie odjętą.
    pomniejszenie_g = min(limit_g, int(wiersz_przed.podatek * 100))
    wiersz = pit8ar.WierszPit8ar(
        przychod=kwota,
        stawka=stawka,
        podatek=wiersz_przed.podatek - Decimal(pomniejszenie_g) / 100,
    )
    termin = terminarz_model.termin_zryczaltowanego_podatku(dzien_wyplaty).data
    termin_8ar = _termin_pit8ar(dzien_wyplaty.year)
    ostrzezenia = _ostrzezenia_art233(conn, rok_obrotowy)
    rezydencja = uslugi_rezydencja.dla_odbiorcy(conn, wspolnik_n)
    if rezydencja is not None:
        tekst = uslugi_rezydencja.ostrzezenie_certyfikatu(rezydencja, dzien_wyplaty)
        if tekst is not None:
            ostrzezenia = ostrzezenia + (tekst,)

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO dywidenda (
                rodzaj, rok_obrotowy, wspolnik, uchwala_data, dzien_dywidendy,
                podstawa_zaliczki_grosze, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty,
                podzial_id, udzial_bps, pomniejszenie_grosze,
                rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rodzaj,
                rok_obrotowy,
                wspolnik_n,
                uchwala.isoformat(),
                None if dzien_dywidendy is None else dzien_dywidendy.isoformat(),
                podstawa_g,
                kwota_g,
                dzien_wyplaty.isoformat(),
                _grosze(wiersz.podatek),
                termin.isoformat(),
                podzial_n,
                udzial_bps,
                pomniejszenie_g,
                *uslugi_rezydencja.migawka(rezydencja),
            ),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="dywidenda_wpis",
            encja="dywidenda",
            encja_id=id_wpisu,
            dane_po={
                "rodzaj": rodzaj,
                "rok_obrotowy": rok_obrotowy,
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "pomniejszenie": str(Decimal(pomniejszenie_g) / 100),
                "data_wyplaty": dzien_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikDywidendy(
        id=id_wpisu,
        rodzaj=rodzaj,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
        ostrzezenia=ostrzezenia,
        pomniejszenie=Decimal(pomniejszenie_g) / 100,
    )


def cofnij_dywidende(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dywidenda_id: int
) -> None:
    """Cofa błędnie wpisaną dywidendę albo zaliczkę (zły wspólnik, kwota albo dzień): kasuje wiersz, a z nim jej
    podatek, pomniejszenie i udział w PIT-8AR i IFT-1R. Pełny stan wiersza zostaje w dzienniku.

    Odmowa, gdy wypłata weszła do złożonego PIT-8AR albo IFT-1R za rok wypłaty: program nie koryguje złożonej
    deklaracji, a zmiana wiersza przepisałaby ją po fakcie. Złożenie za inny rok tej wypłaty nie dotyczy.

    Odmowa, gdy z tego samego podziału są późniejsze wpisy: ich pomniejszenie liczy się z tego wpisu (limit
    od całego podziału sumuje wszystkich wspólników), więc cofnięcie zostawiłoby je obcięte. Najpierw cofa się
    późniejsze, od ostatniego."""
    wymagaj_spolki_wspolnika(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT rodzaj, rok_obrotowy, wspolnik, uchwala_data, dzien_dywidendy, podstawa_zaliczki_grosze, "
            "kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty, podzial_id, udzial_bps, pomniejszenie_grosze "
            "FROM dywidenda WHERE id = ?",
            (dywidenda_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak dywidendy nr {dywidenda_id}.", kod="dywidenda.brak")
        rok_wyplaty = str(wiersz[7])[:4]
        for warunek, nazwa in (
            (zlozenia_model.WARUNEK_PIT8AR, "PIT-8AR"),
            (zlozenia_model.WARUNEK_IFT1R, "IFT-1R"),
        ):
            if zlozenia_model.zlozono_warunkiem(conn, warunek, rok_wyplaty):
                raise PodatkiError(
                    f"Dywidenda nr {dywidenda_id} weszła do złożonego {nazwa} za {rok_wyplaty} r. "
                    "Program nie koryguje złożonej deklaracji, więc wpisu nie cofa.",
                    kod="dywidenda.zlozona_deklaracja",
                )
        podzial_id = wiersz[10]
        if podzial_id is not None:
            pozniejsze = [
                int(r[0])
                for r in conn.execute(
                    "SELECT id FROM dywidenda WHERE podzial_id = ? AND id > ? ORDER BY id DESC",
                    (podzial_id, dywidenda_id),
                ).fetchall()
            ]
            if pozniejsze:
                numery = ", ".join(str(n) for n in pozniejsze)
                raise NieprawidloweDaneError(
                    f"Dywidenda nr {dywidenda_id} z podziału nr {podzial_id} ma późniejsze wpisy z tego podziału: "
                    f"nr {numery}. Ich pomniejszenie PIT liczy się od tego wpisu, więc cofnięcie zostawiłoby je "
                    f"obcięte. Najpierw cofnij wpisy nr {numery}, od ostatniego, a potem nr {dywidenda_id}.",
                    kod="dywidenda.pozniejsza_rata",
                )
        conn.execute("DELETE FROM dywidenda WHERE id = ?", (dywidenda_id,))
        dziennik.zapisz(
            conn,
            operacja="dywidenda_cofniecie",
            encja="dywidenda",
            encja_id=dywidenda_id,
            dane_przed={
                "rodzaj": wiersz[0],
                "rok_obrotowy": wiersz[1],
                "wspolnik": wiersz[2],
                "uchwala_data": wiersz[3],
                "dzien_dywidendy": wiersz[4],
                "podstawa_zaliczki_grosze": wiersz[5],
                "kwota_grosze": wiersz[6],
                "data_wyplaty": wiersz[7],
                "pit_grosze": wiersz[8],
                "termin_wplaty": wiersz[9],
                "podzial_id": wiersz[10],
                "udzial_bps": wiersz[11],
                "pomniejszenie_grosze": wiersz[12],
            },
            dane_po=None,
        )


@dataclass(frozen=True)
class WpisDywidendy:
    """Wpis dywidendy albo zaliczki, o który pyta okno przed cofnięciem: kto, ile i kiedy."""

    id: int
    rodzaj: str
    wspolnik: str
    kwota: Decimal
    data_wyplaty: date


def wpis_dywidendy(cfg: Konfiguracja, conn: sqlite3.Connection, dywidenda_id: int) -> WpisDywidendy:
    """Czysty odczyt wpisu o numerze z zapisu, żeby okno pokazało, co cofa. Brak wpisu to odmowa."""
    wymagaj_spolki_wspolnika(cfg)
    wiersz = conn.execute(
        "SELECT rodzaj, wspolnik, kwota_grosze, data_wyplaty FROM dywidenda WHERE id = ?",
        (dywidenda_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak dywidendy nr {dywidenda_id}.", kod="dywidenda.brak")
    return WpisDywidendy(
        id=dywidenda_id,
        rodzaj=str(wiersz[0]),
        wspolnik=str(wiersz[1]),
        kwota=Decimal(int(wiersz[2])) / 100,
        data_wyplaty=date.fromisoformat(str(wiersz[3])),
    )


def zapisz_odsetki_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik: str,
    kwota: Decimal,
    data_wyplaty: date | None,
) -> WynikOdsetek:
    """Wpis odsetek, które spółka wypłaca wspólnikowi od jego pożyczki: 19 % przy wypłacie
    (PIT art. 30a ust. 1 pkt 1). Odmowa, gdy podmiot nie jest spółką z o.o., gdy odbiorca jest osobą prawną
    (jego odsetki idą z CIT, nie z PIT) i bez daty wypłaty, bo od niej liczy się termin wpłaty."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    kwota_g = _grosze(kwota)
    if kwota_g <= 0:
        raise NieprawidloweDaneError("Kwota odsetek musi być dodatnia.", kod="dywidenda.kwota")
    if data_wyplaty is None:
        raise NieprawidloweDaneError(
            "Brak daty wypłaty odsetek: bez niej nie ma podatku ani terminu wpłaty.",
            kod="dywidenda.brak_daty_wyplaty",
        )

    rezydencja = uslugi_rezydencja.dla_odbiorcy(conn, wspolnik_n)
    if rezydencja is not None and rezydencja.osoba == "prawna":
        raise NieprawidloweDaneError(
            "Odsetki od pożyczki wspólnika będącego osobą prawną nie podlegają stawce 19 % z PIT: ta stawka "
            "dotyczy osób fizycznych (art. 30a ust. 1 pkt 1 PIT). Dla odbiorcy zagranicznego ustawowa stawka to "
            "20 % z CIT (art. 21 ust. 1 pkt 1 CIT), a stawkę z umowy ustala człowiek. Program tego nie liczy: "
            "rozlicz odsetki poza programem.",
            kod="dywidenda.odsetki_osoba_prawna",
        )
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, data_wyplaty)
    wiersz = pit8ar.wiersz_pit8ar_grosze(przychod=kwota, stawka=stawka)
    termin = terminarz_model.termin_zryczaltowanego_podatku(data_wyplaty).data
    termin_8ar = _termin_pit8ar(data_wyplaty.year)
    ostrzezenia: tuple[str, ...] = ()
    if rezydencja is not None:
        tekst = uslugi_rezydencja.ostrzezenie_certyfikatu(rezydencja, data_wyplaty)
        if tekst is not None:
            ostrzezenia = (tekst,)

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO odsetki_wspolnika (
                wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty,
                rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                wspolnik_n, kwota_g, data_wyplaty.isoformat(), _grosze(wiersz.podatek), termin.isoformat(),
                *uslugi_rezydencja.migawka(rezydencja),
            ),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="odsetki_wspolnika_wpis",
            encja="odsetki_wspolnika",
            encja_id=id_wpisu,
            dane_po={
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "data_wyplaty": data_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikOdsetek(
        id=id_wpisu,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
        ostrzezenia=ostrzezenia,
    )


@dataclass(frozen=True)
class WyplataWspolnika:
    """Jedna wypłata dla wspólnika w roku: dywidenda, zaliczka na dywidendę albo odsetki od pożyczki.
    `rezydencja` to `None`, gdy wypłata zapisana bez rezydencji (zestawienie pyta o nią)."""

    rodzaj: str
    wspolnik: str
    data_wyplaty: date
    kwota: Decimal
    pit: Decimal
    rezydencja: uslugi_rezydencja.Rezydencja | None = None
    #: Numer osoby z kartoteki płacowej, gdy wypłata idzie z umowy zlecenia albo dzieła (`None` dla wspólnika).
    ubezpieczony_id: int | None = None
    #: Podstawa zaliczki zapisana na pozycji listy (`rezydent` albo `ryczalt_20`); `None` dla dywidendy i odsetek,
    #: których podatek liczy się od bieżącej rezydencji.
    podstawa_zaliczki: str | None = None


def wyplaty_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[WyplataWspolnika, ...]:
    """Wypłaty wspólników z datą w roku kalendarzowym `rok`, po dacie (dla PIT-u i IFT-1R)."""
    return wyplaty_wspolnikow_miedzy(cfg, conn, date(rok, 1, 1), date(rok, 12, 31))


def wyplaty_wspolnikow_miedzy(
    cfg: Konfiguracja, conn: sqlite3.Connection, od: date, do: date
) -> tuple[WyplataWspolnika, ...]:
    """Wypłaty dochodów wspólników z datą od `od` do `do` włącznie, po dacie. Rezydencja to ta zapisana na wypłacie
    w dniu wypłaty, a nie bieżąca z kartoteki: zmiana kraju po wypłacie nie przenosi jej do innego roku ani formularza."""
    wymagaj_spolki_wspolnika(cfg)
    wiersze = conn.execute(
        "SELECT rodzaj, wspolnik, data_wyplaty, kwota_grosze, pit_grosze, "
        "rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do FROM dywidenda "
        "WHERE data_wyplaty BETWEEN ? AND ? "
        "UNION ALL "
        "SELECT 'odsetki', wspolnik, data_wyplaty, kwota_grosze, pit_grosze, "
        "rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do "
        "FROM odsetki_wspolnika WHERE data_wyplaty BETWEEN ? AND ? "
        "ORDER BY data_wyplaty, wspolnik",
        (od.isoformat(), do.isoformat(), od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(
        WyplataWspolnika(
            rodzaj=str(w[0]),
            wspolnik=str(w[1]),
            data_wyplaty=date.fromisoformat(str(w[2])),
            kwota=Decimal(int(w[3])) / 100,
            pit=Decimal(int(w[4])) / 100,
            rezydencja=uslugi_rezydencja.z_migawki(str(w[1]), w[5], w[6], w[7], w[8]),
        )
        for w in wiersze
    )
