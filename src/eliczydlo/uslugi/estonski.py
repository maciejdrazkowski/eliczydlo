"""Usługa estońskiego CIT: jedyna droga zapisu dla CLI, okna i strony.

Wejście w ryczałt to trzy kroki, każdy z odmową przed zapisem: oświadczenia człowieka o warunkach
(`zapisz_oswiadczenia`), zawiadomienie ZAW-RD z terminem i wyborem kartoteki (`zloz_zawiadomienie`),
i dopiero potem podstawa, czyli podział zysku, ukryte zyski i wydatki (`dodaj_podstawe`). Każda
pozycja zapisuje w tej samej transakcji podatek i termin wpłaty, żeby późniejsza zmiana stawki nie
przepisała podatku, który już powstał (wzorzec `uslugi.dywidenda`).

Deklaracja CIT-8E (`cit8e`) zbiera pozycje roku, waliduje XML schematem MF i zapisuje go w
`20_BIEZACE/<rok>/cit/`. Wpłaty zapisuje człowiek przez `zaplac` po fakcie, w pełnych złotych,
bo pola deklaracji są w złotych.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast, get_args

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.podatki import cit8e_xml
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi.wejscie import operacja

ENCJA_ZAWIADOMIENIA = "estonski_zawiadomienie"
ENCJA_OSWIADCZENIA = "estonski_oswiadczenie"
ENCJA_PODSTAWY = "estonski_podstawa"
ENCJA_CIT8E = "estonski_cit8e"
ENCJA_STATUS_ROKU = "estonski_status_roku"
#: Pierwszy rok podatkowy, za który obowiązuje wzór CIT-8E(5) (`wyroznik.xml` wzoru 2026/10/22/14411).
ROK_PIERWSZEGO_WZORU_CIT8E = 2027
#: Pozycja A.VI bilansu pasywów to zysk (strata) netto roku (`ksiegi.sprawozdanie`).


@dataclass(frozen=True)
class Zawiadomienie:
    id: int
    okres_od: date
    data_zlozenia: date


@dataclass(frozen=True)
class StatusRoku:
    """Stawka ryczałtu potwierdzona za rok podatkowy (art. 28o ust. 1)."""

    rok: int
    status_stawki: str


@dataclass(frozen=True)
class Podstawa:
    id: int
    rodzaj: str
    data: date
    rok_zysku: int | None
    kwota_grosze: int
    ryczalt_grosze: int
    termin_wplaty: date
    zaplacono_grosze: int
    opis: str


@dataclass(frozen=True)
class WynikPodstawy:
    podstawa: Podstawa
    ostrzezenia: tuple[str, ...]


@dataclass(frozen=True)
class Zestawienie:
    rok: int
    zawiadomienia: tuple[Zawiadomienie, ...]
    oswiadczenia: dict[str, dict[str, bool]]
    #: Status stawki za rok, `None` gdy go nie potwierdzono.
    status_stawki: str | None
    podstawy: tuple[Podstawa, ...]


@dataclass(frozen=True)
class WynikCit8E:
    rok: int
    sciezka: Path
    xml_bytes: bytes
    nadpisano: bool


def _data_iso(dzien: date) -> str:
    return dzien.isoformat()


def _zawiadomienie_z_wiersza(w: sqlite3.Row) -> Zawiadomienie:
    return Zawiadomienie(
        id=int(w["id"]),
        okres_od=date.fromisoformat(str(w["okres_od"])),
        data_zlozenia=date.fromisoformat(str(w["data_zlozenia"])),
    )


def _podstawa_z_wiersza(w: sqlite3.Row) -> Podstawa:
    return Podstawa(
        id=int(w["id"]),
        rodzaj=str(w["rodzaj"]),
        data=date.fromisoformat(str(w["data"])),
        rok_zysku=None if w["rok_zysku"] is None else int(w["rok_zysku"]),
        kwota_grosze=int(w["kwota_grosze"]),
        ryczalt_grosze=int(w["ryczalt_grosze"]),
        termin_wplaty=date.fromisoformat(str(w["termin_wplaty"])),
        zaplacono_grosze=int(w["zaplacono_grosze"]),
        opis=str(w["opis"]),
    )


_KOLUMNY_PODSTAWY = (
    "id, rodzaj, data, rok_zysku, kwota_grosze, ryczalt_grosze, termin_wplaty, zaplacono_grosze, opis"
)


def zawiadomienie_dla_daty(conn: sqlite3.Connection, dzien: date) -> Zawiadomienie | None:
    """Zawiadomienie, którego pierwszy rok ryczałtu zaczął się najpóźniej przed `dzien` albo `None`."""
    conn.row_factory = sqlite3.Row
    w = conn.execute(
        "SELECT id, okres_od, data_zlozenia FROM estonski_zawiadomienie "
        "WHERE okres_od <= ? ORDER BY okres_od DESC LIMIT 1",
        (_data_iso(dzien),),
    ).fetchone()
    return None if w is None else _zawiadomienie_z_wiersza(w)


def _wymagaj_ryczalt_opcjonalnie(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy na `dzien` kartoteka CIT wskazuje ryczałt. Brak kartoteki to `False`, nie wyjątek."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=dzien)
    return profil is not None and profil.status_podatnika == "ryczalt"


def _wymagaj_ryczalt(conn: sqlite3.Connection, dzien: date) -> Zawiadomienie:
    """Dzień musi leżeć w okresie ryczałtu, a ten okres musi mieć zawiadomienie ZAW-RD."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=dzien)
    if profil is None or profil.status_podatnika != "ryczalt":
        raise PodatkiError(
            f"Dzień {dzien.isoformat()} nie leży w okresie ryczałtu od dochodów spółek według kartoteki CIT. "
            "Pozycję ryczałtu wpisuje się tylko w roku, w którym spółka wybrała ryczałt (ZAW-RD).",
            kod="podatki.estonski_poza_ryczaltem",
        )
    zaw = zawiadomienie_dla_daty(conn, dzien)
    if zaw is None:
        raise PodatkiError(
            f"Kartoteka CIT ma formę ryczałtu na {dzien.isoformat()}, ale nie ma zawiadomienia ZAW-RD za ten okres. "
            "Stawki nie zgaduje się z kartoteki: najpierw zapisz zawiadomienie (`estonski zawiadomienie`).",
            kod="podatki.estonski_brak_zawiadomienia",
        )
    return zaw


def status_roku(conn: sqlite3.Connection, rok: int) -> str | None:
    """Status stawki za rok podatkowy albo `None`, gdy go nie potwierdzono. Czysty odczyt."""
    w = conn.execute("SELECT status_stawki FROM estonski_status_roku WHERE rok = ?", (rok,)).fetchone()
    return None if w is None else str(w[0])


def wymagany_status_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Status stawki za rok, a gdy go nie ma, odmowa. Stawki nie przenosi się z poprzedniego roku."""
    status = status_roku(conn, rok)
    if status is None:
        raise PodatkiError(
            f"Nie ma statusu stawki ryczałtu za {rok} rok. Program nie przenosi stawki z poprzedniego roku: "
            f"potwierdź status za {rok} rok w polu „Status stawki za rok” w oknie albo na stronie, "
            "albo poleceniem `estonski status`.",
            kod="podatki.estonski_brak_statusu_roku",
        )
    return status


def _cit8e_wygenerowany(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy w dzienniku jest CIT-8E za ten rok. Plik powstał z pozycji tego roku, więc każda zmiana pozycji
    po nim wymaga ostrzeżenia."""
    return bool(
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = ? AND encja_id = ?", (ENCJA_CIT8E, rok)
        ).fetchone()[0]
    )


def _ostrzezenia_cit8e(conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Zdanie dla zmiany pozycji roku `rok`, gdy CIT-8E za ten rok już został wygenerowany."""
    if not _cit8e_wygenerowany(conn, rok):
        return ()
    return (f"CIT-8E za {rok} powstał przed tą zmianą, wygeneruj go ponownie z --nadpisz.",)


def _wymagaj_nieuzytego_statusu(conn: sqlite3.Connection, rok: int) -> None:
    """Zapisany status za rok zmienia się tylko, dopóki nic z niego nie policzono. Pozycja ryczałtu za ten rok
    i CIT-8E za ten rok liczą się z tego statusu, więc zmiana po nich przepisałaby podatek, który już powstał."""
    if pozycje(conn, rok=rok):
        raise PodatkiError(
            f"Status stawki za {rok} rok nie zmieni się: są za ten rok pozycje ryczałtu policzone z tego statusu, "
            "a zmiana przepisałaby podatek, który już powstał.",
            kod="podatki.estonski_status_uzyty",
        )
    if _cit8e_wygenerowany(conn, rok):
        raise PodatkiError(
            f"Status stawki za {rok} rok nie zmieni się: CIT-8E za ten rok już został wygenerowany z tego statusu.",
            kod="podatki.estonski_status_uzyty",
        )


def _wpisz_status_roku(conn: sqlite3.Connection, rok: int, status_stawki: str) -> str | None:
    """Wiersz statusu za rok: nowy albo zmiana zapisanego, który nic jeszcze nie użył. Zwraca poprzedni status
    (`None` przy pierwszym zapisie), żeby dziennik pokazał, co się zmieniło."""
    poprzedni = status_roku(conn, rok)
    if poprzedni is None:
        conn.execute("INSERT INTO estonski_status_roku (rok, status_stawki) VALUES (?, ?)", (rok, status_stawki))
    else:
        conn.execute("UPDATE estonski_status_roku SET status_stawki = ? WHERE rok = ?", (status_stawki, rok))
    return poprzedni


def _wymagaj_zgodnego_ryczaltu(conn: sqlite3.Connection, rok: int, status_stawki: str) -> None:
    """Pozycje ryczałtu roku policzono wcześniej, np. stawką z ZAW-RD przed migracją 0254. Potwierdzenie
    innego statusu nie może im przeczyć: program ich nie przelicza, bo wpłata od nich mogła już pójść."""
    niezgodne = []
    okresy: dict[tuple[int, ...], list[Podstawa]] = {}
    for p in pozycje(conn, rok=rok):
        okresy.setdefault(_klucz_okresu(p.rodzaj, p.data), []).append(p)
    for grupa in okresy.values():
        pierwsza = grupa[0]
        wyliczony = podatki_estonski.podatek_okresu_grosze(
            sum(p.kwota_grosze for p in grupa), status_stawki, pierwsza.data
        )
        zapisany = sum(p.ryczalt_grosze for p in grupa)
        if wyliczony != zapisany:
            niezgodne.append(
                f"nr {pierwsza.id} z {pierwsza.data.isoformat()}: zapisany ryczałt okresu {zapisany / 100:.2f} zł, "
                f"przy tym statusie {wyliczony / 100:.2f} zł"
            )
    if niezgodne:
        raise PodatkiError(
            f"Status „{podatki_estonski.ETYKIETY_STATUSU[status_stawki]}” za {rok} rok nie zgadza się z "
            f"zapisanymi pozycjami ryczałtu: {'; '.join(niezgodne)}. Pozycje mogły powstać z błędnej stawki, "
            "więc zgodność z nimi nie dowodzi, że status jest prawdziwy. Nie potwierdzaj statusu, dopóki nie "
            "ustalisz stawki z danych spółki (art. 28o ust. 1 ustawy o CIT). Program nie przelicza ani nie usuwa "
            "zapisanych pozycji, bo od nich mogły pójść wpłaty: jeśli pozycje są błędne, ich korekta jest poza programem.",
            kod="podatki.estonski_status_niezgodny_z_pozycjami",
        )


def zapisz_status_roku(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    status_stawki: str | None,
    data_rozpoczecia: date | None,
) -> StatusRoku:
    """Potwierdza stawkę ryczałtu za rok podatkowy, w którym spółka jest w ryczałcie.

    Brak wyboru (`None` albo puste pole) to odmowa z nazwą pola: stawki nie zgaduje się. Odmowa też, gdy
    rok nie leży w ryczałcie (kartoteka CIT i ZAW-RD), status nie pasuje do roku ("rozpoczynający" tylko w roku
    rozpoczęcia), albo status za ten rok już został użyty. Zapisany, a nieużyty status wolno zmienić: wpis
    w dzienniku ma poprzedni i nowy status."""
    if status_stawki is None or not status_stawki.strip():
        raise NieprawidloweDaneError(
            f"Nie wybrano stawki za {rok} rok. Wybierz pole „Status stawki za rok”: mały podatnik albo "
            "rozpoczynający 10 %, pozostały 20 %. Program nie zgaduje stawki.",
            kod="estonski.status_brak_stawki",
        )
    status = status_stawki.strip()
    podatki_estonski.sprawdz_status_roku(status, rok, data_rozpoczecia)
    _wymagaj_ryczalt(conn, date(rok, 12, 31))
    if status_roku(conn, rok) is not None:
        _wymagaj_nieuzytego_statusu(conn, rok)
    _wymagaj_zgodnego_ryczaltu(conn, rok, status)
    with operacja(conn, kontekst), transakcja(conn):
        poprzedni = _wpisz_status_roku(conn, rok, status)
        dziennik.zapisz(
            conn,
            "estonski.status_roku" if poprzedni is None else "estonski.status_roku_zmiana",
            ENCJA_STATUS_ROKU,
            dane_przed=None if poprzedni is None else {"rok": rok, "status_stawki": poprzedni},
            dane_po={"rok": rok, "status_stawki": status},
            encja_id=rok,
        )
    return StatusRoku(rok=rok, status_stawki=status)


def zapisz_oswiadczenia(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_od: date,
    odpowiedzi: Mapping[str, bool],
) -> None:
    """Zapisuje odpowiedzi człowieka na warunki wejścia w ryczałt za okres zaczynający się `okres_od`.

    Nieznany kod to odmowa, nie cicha akceptacja. Zmiana odpowiedzi nadpisuje wiersz, a poprzednia
    wartość zostaje w dzienniku. Brak odpowiedzi nie jest błędem tutaj: pełny komplet sprawdza
    dopiero `zloz_zawiadomienie`."""
    if not odpowiedzi:
        raise NieprawidloweDaneError("Nie podano żadnego oświadczenia.", kod="podatki.estonski_brak_oswiadczen")
    for kod in odpowiedzi:
        podatki_estonski.oswiadczenie(kod)
    with operacja(conn, kontekst), transakcja(conn):
        for kod, spelnia in sorted(odpowiedzi.items()):
            poprzednia = conn.execute(
                "SELECT spelnia FROM estonski_oswiadczenie WHERE okres_od = ? AND kod = ?",
                (_data_iso(okres_od), kod),
            ).fetchone()
            conn.execute(
                "INSERT INTO estonski_oswiadczenie (okres_od, kod, spelnia) VALUES (?, ?, ?) "
                "ON CONFLICT (okres_od, kod) DO UPDATE SET spelnia = excluded.spelnia",
                (_data_iso(okres_od), kod, 1 if spelnia else 0),
            )
            dziennik.zapisz(
                conn,
                "estonski.oswiadczenie",
                ENCJA_OSWIADCZENIA,
                dane_po={
                    "okres_od": _data_iso(okres_od),
                    "kod": kod,
                    "spelnia": bool(spelnia),
                    "poprzednio": None if poprzednia is None else bool(poprzednia[0]),
                },
            )


def oswiadczenia(conn: sqlite3.Connection, *, okres_od: date) -> dict[str, bool]:
    """Odpowiedzi zapisane za okres. Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    return {
        str(w["kod"]): bool(w["spelnia"])
        for w in conn.execute(
            "SELECT kod, spelnia FROM estonski_oswiadczenie WHERE okres_od = ?", (_data_iso(okres_od),)
        ).fetchall()
    }


def ostatni_okres_oswiadczen(conn: sqlite3.Connection, *, rok: int) -> date | None:
    """Najpóźniejszy początek okresu z zapisanymi odpowiedziami w roku, a bez takiego zapisu `None`. Czysty odczyt.

    Strona podstawia ten okres w pole „od”, żeby zapisane odpowiedzi wróciły na ekran."""
    wiersz = conn.execute(
        "SELECT MAX(okres_od) FROM estonski_oswiadczenie WHERE okres_od BETWEEN ? AND ?",
        (f"{rok}-01-01", f"{rok}-12-31"),
    ).fetchone()
    return None if wiersz[0] is None else date.fromisoformat(wiersz[0])


def _czestotliwosc_zawiadomienia(
    poprzednia: uslugi_cit.ProfilCit | None, podana: str | None, poprzedni_dzien: date
) -> uslugi_cit.CzestotliwoscZaliczek:
    """Częstotliwość zaliczek ryczałtu. Gdy kartoteka przed ryczałtem istnieje, jest z niej. Spółka zaczynająca
    działalność nie ma takiej kartoteki, więc wybór podaje człowiek. Brak wyboru to odmowa, nie wartość domyślna."""
    wybor = None if podana is None or not podana.strip() else podana.strip()
    if wybor is not None and wybor not in get_args(uslugi_cit.CzestotliwoscZaliczek):
        raise NieprawidloweDaneError(
            f"Częstotliwość zaliczek {wybor!r} nie jest znana. Dozwolone: miesieczna, kwartalna.",
            kod="estonski.zaliczki_nieznana",
        )
    if poprzednia is None:
        if wybor is None:
            raise NieprawidloweDaneError(
                "Spółka zaczyna działalność, więc nie ma kartoteki CIT przed ryczałtem. Wybierz częstotliwość zaliczek "
                "(miesięczna albo kwartalna). Program nie zgaduje.",
                kod="estonski.zaliczki_brak",
            )
        return cast(uslugi_cit.CzestotliwoscZaliczek, wybor)
    if wybor is not None and wybor != poprzednia.czestotliwosc_zaliczek:
        raise NieprawidloweDaneError(
            f"Kartoteka CIT na {poprzedni_dzien.isoformat()} ma zaliczki {poprzednia.czestotliwosc_zaliczek}, a podano "
            f"{wybor}. Zmień kartotekę (`cit profil ustal`) albo podaj zgodną częstotliwość.",
            kod="estonski.zaliczki_niezgodne",
        )
    return poprzednia.czestotliwosc_zaliczek


def zloz_zawiadomienie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_od: date,
    data_zlozenia: date,
    status_stawki: str,
    data_rozpoczecia: date,
    dzisiaj: date,
    czestotliwosc_zaliczek: str | None = None,
) -> Zawiadomienie:
    """Zapisuje zawiadomienie ZAW-RD i wybór ryczałtu w kartotece CIT.

    Odmowa, gdy: data złożenia jest w przyszłości albo po terminie (koniec pierwszego miesiąca roku,
    art. 28j ust. 1 pkt 7), brakuje któregokolwiek oświadczenia albo jest „nie”, wybór jest w trakcie roku
    (od 2027 niedozwolony), status stawki nie pasuje do dnia rozpoczęcia, albo nie ma kartoteki CIT
    przed ryczałtem, a spółka zaczyna działalność bez podanej częstotliwości zaliczek. Kartoteka zmienia się
    w tej samej transakcji co zawiadomienie."""
    podatki_estonski.sprawdz_status_stawki(status_stawki, okres_od, data_rozpoczecia)
    podatki_estonski.sprawdz_wybor_w_roku(okres_od, data_rozpoczecia)
    if data_zlozenia > dzisiaj:
        raise NieprawidloweDaneError(
            f"Data złożenia ZAW-RD {data_zlozenia.isoformat()} jest późniejsza niż dziś ({dzisiaj.isoformat()}).",
            kod="podatki.estonski_zaw_przyszlosc",
        )
    podatki_estonski.sprawdz_termin_zawiadomienia(okres_od, data_zlozenia)

    odpowiedzi = oswiadczenia(conn, okres_od=okres_od)
    brak = [
        o.kod
        for o in podatki_estonski.oswiadczenia_dla_okresu(okres_od, data_rozpoczecia)
        if o.kod not in odpowiedzi
    ]
    if brak:
        raise PodatkiError(
            "Brak oświadczenia o warunkach wejścia: " + ", ".join(brak) + ". Program nie zgaduje warunku: "
            "wpisz odpowiedź (`estonski oswiadczenia`).",
            kod="podatki.estonski_brak_oswiadczenia",
        )
    nie = podatki_estonski.niespelnione(odpowiedzi, okres_od=okres_od, data_rozpoczecia=data_rozpoczecia)
    if nie:
        opisy = "; ".join(f"{o.kod} ({o.podstawa})" for o in nie)
        raise PodatkiError(
            f"Warunek wejścia w ryczałt nie jest spełniony: {opisy}. Spółka nie może wybrać ryczałtu. "
            "Zawiadomienie się nie zapisuje.",
            kod="podatki.estonski_warunek",
        )

    if conn.execute("SELECT 1 FROM estonski_zawiadomienie WHERE okres_od = ?", (_data_iso(okres_od),)).fetchone():
        raise PodatkiError(
            f"Zawiadomienie za okres od {okres_od.isoformat()} już jest zapisane.",
            kod="podatki.estonski_zaw_istnieje",
        )
    poprzedni_dzien = okres_od - timedelta(days=1)
    poprzednia = uslugi_cit.profil_lub_brak(conn, na_dzien=poprzedni_dzien)
    if poprzednia is None and okres_od != data_rozpoczecia:
        raise PodatkiError(
            f"Brak kartoteki CIT na {poprzedni_dzien.isoformat()}: forma przed ryczałtem jest w kartotece "
            "(`cit kartoteka`). Bez niej program nie wie, od czego przejść i nie zapisuje wyboru.",
            kod="podatki.estonski_brak_kartoteki",
        )
    if poprzednia is not None and poprzednia.status_podatnika == "ryczalt":
        raise PodatkiError(
            f"Spółka już jest w ryczałcie na {poprzedni_dzien.isoformat()}. Nie ma czego wybierać.",
            kod="podatki.estonski_juz_ryczalt",
        )
    czestotliwosc = _czestotliwosc_zawiadomienia(poprzednia, czestotliwosc_zaliczek, poprzedni_dzien)

    with operacja(conn, kontekst), transakcja(conn):
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst,
            obowiazuje_od=okres_od,
            status_podatnika="ryczalt",
            czestotliwosc_zaliczek=czestotliwosc,
            podstawa=f"ZAW-RD z {data_zlozenia.isoformat()}: art. 28j ust. 1 pkt 7 ustawy o CIT",
        )
        cur = conn.execute(
            "INSERT INTO estonski_zawiadomienie (okres_od, data_zlozenia) VALUES (?, ?)",
            (_data_iso(okres_od), _data_iso(data_zlozenia)),
        )
        id_zaw = db.wymagany_lastrowid(cur)
        _wpisz_status_roku(conn, okres_od.year, status_stawki)
        dziennik.zapisz(
            conn,
            "estonski.zawiadomienie",
            ENCJA_ZAWIADOMIENIA,
            dane_po={
                "okres_od": _data_iso(okres_od),
                "data_zlozenia": _data_iso(data_zlozenia),
                "status_stawki": status_stawki,
                "termin": _data_iso(podatki_estonski.termin_zawiadomienia(okres_od)),
            },
            encja_id=id_zaw,
        )
    return Zawiadomienie(id=id_zaw, okres_od=okres_od, data_zlozenia=data_zlozenia)


def _okres_roku_zysku(conn: sqlite3.Connection, rok_zysku: int) -> ksiegi_model.OkresObrotowy | None:
    """Okres obrotowy, który kończy się w roku `rok_zysku` (najpóźniejszy, gdy takich jest kilka). `None`, gdy
    ksiąg za ten rok nie ma. Rok obrotowy inny niż kalendarzowy (np. kończący się 31.03) zna się tylko z ksiąg."""
    konce = [o for o in ksiegi_model.okresy(conn) if o.data_do.year == rok_zysku]
    return max(konce, key=lambda o: o.data_do, default=None)


def _koniec_roku_zysku(conn: sqlite3.Connection, rok_zysku: int) -> date:
    """Koniec roku obrotowego, którego zysk dzieli uchwała (art. 28m ust. 1 pkt 1). Koniec bierze się z ksiąg.
    Bez ksiąg program przyjmuje 31.12 roku zysku, bo innego końca nie zna."""
    okres = _okres_roku_zysku(conn, rok_zysku)
    return date(rok_zysku, 12, 31) if okres is None else okres.data_do


def _wymagaj_roku_uchwaly_kalendarzowego(conn: sqlite3.Connection, zaw: Zawiadomienie, data: date) -> None:
    """Termin podziału liczy się od końca roku podatkowego uchwały (art. 28t ust. 1 pkt 1), a `termin_podzialu`
    zna tylko 31 grudnia. Koniec roku bierze się z okresu ksiąg obejmującego dzień uchwały, a nie z dnia startu
    ryczałtu: spółka rozpoczynająca w połowie roku ma pierwszy rok do 31 grudnia, a późniejsze lata są kalendarzowe.
    Okres kończący się w innym dniu to rok niekalendarzowy: odmowa. Bez okresu program zna koniec roku tylko, gdy
    ryczałt zaczyna się 1 stycznia (art. 8 ust. 1 CIT); w pozostałych przypadkach nie zgaduje."""
    okres = ksiegi_model.okres_dla_daty(conn, data)
    if okres is not None:
        if okres.data_do == date(data.year, 12, 31):
            return
        raise PodatkiError(
            f"Okres ksiąg „{okres.nazwa}” kończy się {okres.data_do.isoformat()}, a nie 31 grudnia {data.year}: rok "
            "podatkowy uchwały jest niekalendarzowy. Termin podziału nie jest liczony przez program, więc pozycja "
            "nie jest zapisywana (art. 28t ust. 1 pkt 1 ustawy o CIT). Ukryte zyski i wydatki zapisuje się bez zmian.",
            kod="podatki.estonski_rok_niekalendarzowy",
        )
    if (zaw.okres_od.month, zaw.okres_od.day) == (1, 1):
        return
    raise PodatkiError(
        f"Nie ma okresu ksiąg za {data.isoformat()}, więc koniec roku podatkowego uchwały nie jest znany, a ryczałt "
        f"zaczyna się {zaw.okres_od.isoformat()}. Wpisz okres ksiąg za ten rok (`ksiegi okres`), a potem zapisz podział.",
        kod="podatki.estonski_rok_niekalendarzowy",
    )


def _wymagaj_okresow_roku_kalendarzowego(
    conn: sqlite3.Connection, rok: int, zaw: Zawiadomienie, okres_od: date, rok_koniec: date
) -> None:
    """Rok ryczałtu w CIT-8E musi kończyć się 31 grudnia. Dotyczy spółki z o.o. na ryczałcie od dochodów spółek,
    a nie JDG na KPiR. Program ustala koniec roku z okresów ksiąg: każdy okres, który dotyczy roku, musi zaczynać
    się w tym roku i kończyć 31.12 (art. 8 ust. 1 CIT). Pierwszy rok od połowy roku przechodzi, bo kończy się 31.12.
    Bez okresu za rok program nie zna końca roku: ryczałt zaczynający się inaczej niż 1 stycznia to odmowa, nie domysł."""
    okresy = [o for o in ksiegi_model.okresy(conn) if o.data_do >= okres_od and o.data_od <= rok_koniec]
    if not okresy:
        if (zaw.okres_od.month, zaw.okres_od.day) == (1, 1):
            return
        raise PodatkiError(
            f"Nie ma okresu ksiąg za {rok} rok, a ryczałt zaczyna się {zaw.okres_od.isoformat()}, więc koniec roku "
            "podatkowego nie jest znany. Wpisz okres ksiąg za ten rok (`ksiegi okres`), a potem zapisz CIT-8E.",
            kod="podatki.estonski_rok_niekalendarzowy",
        )
    for okres in okresy:
        if okres.data_od.year != rok or okres.data_do != rok_koniec:
            raise PodatkiError(
                f"Okres ksiąg „{okres.nazwa}” ({okres.data_od.isoformat()} – {okres.data_do.isoformat()}) nie kończy "
                f"się 31 grudnia {rok}: rok podatkowy jest niekalendarzowy. CIT-8E za {rok} nie powstaje, bo program "
                "nie liczy takiego roku (art. 8 ust. 1 CIT).",
                kod="podatki.estonski_rok_niekalendarzowy",
            )


def _ostrzezenie_zysku(conn: sqlite3.Connection, rok_zysku: int, kwota_grosze: int) -> tuple[str, ...]:
    """Zysk netto podziału z bilansu roku zysku (art. 28m ust. 1 pkt 1). Brak ksiąg to ostrzeżenie, nie zgoda."""
    okres = _okres_roku_zysku(conn, rok_zysku) or ksiegi_model.okres_dla_daty(conn, date(rok_zysku, 12, 31))
    if okres is None:
        return (
            f"Brak ksiąg za rok {rok_zysku}: zysku netto nie sprawdzono z bilansu. Kwota przyjęta z uchwały.",
        )
    wynik = ksiegi_sprawozdanie.sporzadz(conn, okres=okres).wynik_netto
    wynik_grosze = int(wynik * 100)
    # Limit dotyczy SUMY podziałów i pokryć straty roku zysku, nie pojedynczej uchwały: każda kolejna
    # uchwała z tego samego zysku liczy się razem z wcześniejszymi (art. 28m ust. 1 pkt 1 lit. a i b ustawy o CIT).
    podzielone_grosze = int(
        conn.execute(
            "SELECT COALESCE(SUM(kwota_grosze), 0) FROM estonski_podstawa "
            "WHERE rodzaj IN (?, ?) AND rok_zysku = ?",
            (*podatki_estonski.RODZAJE_Z_UCHWALA, rok_zysku),
        ).fetchone()[0]
    )
    razem_grosze = podzielone_grosze + kwota_grosze
    if razem_grosze > wynik_grosze:
        raise PodatkiError(
            f"Podziały zysku roku {rok_zysku} po tej pozycji wyniosłyby {razem_grosze / 100:.2f} zł "
            f"(już wpisane: {podzielone_grosze / 100:.2f} zł), a zysk netto roku z księg to "
            f"{wynik:.2f} zł. Podział zysku wypracowanego w okresie ryczałtu jest ograniczony tym zyskiem "
            "(art. 28m ust. 1 pkt 1 ustawy o CIT). Odpowiedni wpis usuń poleceniem `estonski podstawa usun`.",
            kod="podatki.estonski_ponad_zysk",
        )
    return ()


def _klucz_okresu(rodzaj: str, dzien: date) -> tuple[int, ...]:
    """Okres, z którego ryczałt liczy się razem (art. 28n ust. 1 pkt 2): rok uchwały dla podziału i pokrycia
    straty, miesiąc zdarzenia dla ukrytych zysków i wydatków."""
    if rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA:
        return (dzien.year,)
    return (dzien.year, dzien.month)


def _pozycje_okresu(conn: sqlite3.Connection, rodzaj: str, dzien: date) -> tuple[Podstawa, ...]:
    """Zapisane pozycje roku `dzien`, które leżą w tym samym okresie ryczałtu co `rodzaj` i `dzien`."""
    klucz = _klucz_okresu(rodzaj, dzien)
    return tuple(p for p in pozycje(conn, rok=dzien.year) if _klucz_okresu(p.rodzaj, p.data) == klucz)


def _udzialy_okresu(podstawy_grosze: list[int], status: str, dzien: date) -> list[int]:
    """Udział każdej pozycji w ryczałcie okresu, w podanej kolejności. Udziałem jest przyrost podatku od sumy
    narastającej, więc udziały sumują się dokładnie do podatku od sumy całego okresu."""
    udzialy: list[int] = []
    suma = 0
    poprzedni = 0
    for grosze in podstawy_grosze:
        suma += grosze
        podatek = podatki_estonski.podatek_okresu_grosze(suma, status, dzien)
        udzialy.append(podatek - poprzedni)
        poprzedni = podatek
    return udzialy


def dodaj_podstawe(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data: date,
    kwota: Decimal,
    rok_zysku: int | None,
    opis: str,
) -> WynikPodstawy:
    """Zapisuje pozycję podstawy ryczałtu i liczy od niej należny ryczałt oraz termin wpłaty.

    Podział i pokrycie straty wymagają roku zysku i uchwały w okresie ryczałtu. Ukryte zyski i wydatki
    są według daty zdarzenia i nie mają roku zysku. Stawka pochodzi z zawiadomienia za okres, w którym
    leży `data`. Odmowa przed zapisem, gdy brak tego zawiadomienia."""
    conn.row_factory = sqlite3.Row
    if rodzaj not in podatki_estonski.RODZAJE_PODSTAWY:
        raise NieprawidloweDaneError(
            f"Rodzaj {rodzaj!r} nie jest podstawą ryczałtu. Dozwolone: "
            + ", ".join(podatki_estonski.RODZAJE_PODSTAWY) + ".",
            kod="podatki.estonski_rodzaj",
        )
    grosze = kwota * 100
    if grosze <= 0 or grosze != grosze.to_integral_value():
        raise NieprawidloweDaneError(
            "Kwota podstawy musi być dodatnia i podana z najwyżej dwoma miejscami po przecinku.",
            kod="podatki.estonski_kwota",
        )
    kwota_grosze = int(grosze)
    opis_czysty = opis.strip()
    if not opis_czysty:
        raise NieprawidloweDaneError(
            "Podaj opis pozycji (uchwała, dokument wypłaty albo wydatku), którego program nie zgaduje.",
            kod="podatki.estonski_opis",
        )
    zaw = _wymagaj_ryczalt(conn, data)
    if rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA:
        _wymagaj_roku_uchwaly_kalendarzowego(conn, zaw, data)
    ostrzezenia: tuple[str, ...] = ()
    if rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA:
        if rok_zysku is None:
            raise NieprawidloweDaneError(
                f"Rodzaj {rodzaj} wymaga roku zysku (art. 28m ust. 1 pkt 1 ustawy o CIT).",
                kod="podatki.estonski_brak_roku_zysku",
            )
        koniec = _koniec_roku_zysku(conn, rok_zysku)
        if data < koniec:
            # Uchwała przed końcem roku obrotowego dzieli zysk, którego jeszcze nie ma w bilansie, więc limitu
            # z ksiąg nie da się sprawdzić. Porównanie idzie z datą końca, a nie z rokiem: rok od 1.04 do 31.03
            # zamknięty w czerwcu tego samego roku kalendarzowego to uchwała po końcu roku obrotowego.
            raise NieprawidloweDaneError(
                f"Uchwała z {data.isoformat()} nie może dzielić zysku roku {rok_zysku}: zysk tego roku obrotowego "
                f"jest w bilansie dopiero od {koniec.isoformat()}, a uchwała jest wcześniej. Podaj rok zysku z bilansu.",
                kod="podatki.estonski_rok_zysku_nie_wczesniejszy",
            )
        if not _wymagaj_ryczalt_opcjonalnie(conn, date(rok_zysku, 12, 31)):
            raise PodatkiError(
                f"Zysk roku {rok_zysku} nie został wypracowany w okresie ryczałtu. Podział takiego zysku nie jest "
                "podstawą ryczałtu (art. 28m ust. 1 pkt 1). Zysk z okresu przed ryczałtem rozlicza się osobno.",
                kod="podatki.estonski_zysk_przed_ryczaltem",
            )
    else:
        if rok_zysku is not None:
            raise NieprawidloweDaneError(
                f"Rodzaj {rodzaj} nie ma roku zysku: dochód z tytułu wydatku lub ukrytego zysku wynika z daty zdarzenia.",
                kod="podatki.estonski_rok_zysku_zbedny",
            )
    status = wymagany_status_roku(conn, data.year)
    if rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA:
        termin = podatki_estonski.termin_podzialu(data.year)
    else:
        termin = podatki_estonski.termin_ukrytych_zyskow(data)

    with operacja(conn, kontekst), transakcja(conn):
        # Suma roku zysku czytana w tej samej transakcji, która zapisuje pozycję: równoległy zapis nie
        # przejdzie między sprawdzeniem limitu a wpisem (BEGIN IMMEDIATE w `transakcja`).
        if rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA and rok_zysku is not None:
            ostrzezenia = _ostrzezenie_zysku(conn, rok_zysku, kwota_grosze)
        # Ta sama uchwała wpisana drugi raz to podwójna podstawa, a nie druga pozycja (ryczałt liczy się podwójnie).
        # Ukryte zyski i wydatki nie mają uchwały: dwa różne zdarzenia tego samego dnia i w tej samej kwocie
        # rozróżnia opis, więc o duplikacie decyduje też opis.
        z_uchwala = rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA
        warunek_opisu, parametry_opisu = ("", ()) if z_uchwala else (" AND opis = ?", (opis_czysty,))
        duplikat = conn.execute(
            "SELECT id FROM estonski_podstawa WHERE rodzaj = ? AND data = ? AND rok_zysku IS ? AND kwota_grosze = ?"
            + warunek_opisu,
            (rodzaj, _data_iso(data), rok_zysku, kwota_grosze, *parametry_opisu),
        ).fetchone()
        if duplikat is not None:
            raise PodatkiError(
                f"Pozycja {rodzaj} z datą {_data_iso(data)} i tą kwotą{'' if z_uchwala else ' i tym opisem'} już jest w ryczałcie (nr {duplikat[0]}). "
                "Drugi taki wpis podwoiłby podstawę; jeśli to błąd, usuń pozycję poleceniem `estonski podstawa usun`.",
                kod="podatki.estonski_duplikat",
            )
        # Ryczałt pozycji to przyrost podatku od sumy okresu: podatek całego okresu zaokrąglony do złotych minus to,
        # co okres już ma zapisane. Brak ujemnego wyniku, bo ryczałt okresu rośnie wraz z podstawą.
        okres = _pozycje_okresu(conn, rodzaj, data)
        podatek_okresu = podatki_estonski.podatek_okresu_grosze(
            sum(p.kwota_grosze for p in okres) + kwota_grosze, status, data
        )
        ryczalt = podatek_okresu - sum(p.ryczalt_grosze for p in okres)
        if ryczalt < 0:
            raise PodatkiError(
                f"Ryczałt zapisany wcześniej za ten okres ({sum(p.ryczalt_grosze for p in okres) / 100:.2f} zł) "
                f"przekracza podatek od sumy z nową pozycją ({podatek_okresu / 100:.2f} zł). Pozycje tego okresu "
                "nie są zgodne z ryczałtem od sumy; popraw je poleceniem `estonski podstawa usun` przed dodaniem nowej.",
                kod="podatki.estonski_okres_niezgodny",
            )
        cur = conn.execute(
            "INSERT INTO estonski_podstawa (rodzaj, data, rok_zysku, kwota_grosze, ryczalt_grosze, "
            "termin_wplaty, opis) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rodzaj, _data_iso(data), rok_zysku, kwota_grosze, ryczalt, _data_iso(termin), opis_czysty),
        )
        id_pozycji = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            "estonski.podstawa",
            ENCJA_PODSTAWY,
            dane_po={
                "rodzaj": rodzaj,
                "data": _data_iso(data),
                "rok_zysku": rok_zysku,
                "kwota": str(Decimal(kwota_grosze) / 100),
                "ryczalt": str(Decimal(ryczalt) / 100),
                "termin_wplaty": _data_iso(termin),
                "status_stawki": status,
            },
            encja_id=id_pozycji,
        )
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (id_pozycji,)
        ).fetchone()
    return WynikPodstawy(
        podstawa=_podstawa_z_wiersza(wiersz),
        ostrzezenia=ostrzezenia + _ostrzezenia_cit8e(conn, data.year),
    )


def zaplac(conn: sqlite3.Connection, *, kontekst: Kontekst, podstawa_id: int, kwota_zl: int) -> WynikPodstawy:
    """Zapisuje wpłatę ryczałtu od pozycji, w pełnych złotych (pola CIT-8E są w złotych).

    Nadpłata ponad należny ryczałt pozycji to odmowa: nadpłata wraca przez CIT-8E, nie przez zapis wpłaty."""
    if kwota_zl <= 0:
        raise NieprawidloweDaneError("Wpłata musi być dodatnia.", kod="podatki.estonski_wplata_kwota")
    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (podstawa_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma pozycji ryczałtu nr {podstawa_id}.", kod="podatki.estonski_brak_pozycji"
            )
        pozycja = _podstawa_z_wiersza(wiersz)
        nowe = pozycja.zaplacono_grosze + kwota_zl * 100
        if nowe > pozycja.ryczalt_grosze:
            raise PodatkiError(
                f"Wpłaty {nowe / 100:.2f} zł przekroczyłyby należny ryczałt pozycji "
                f"({pozycja.ryczalt_grosze / 100:.2f} zł). Nadpłatę rozlicza CIT-8E.",
                kod="podatki.estonski_nadplata_pozycji",
            )
        conn.execute("UPDATE estonski_podstawa SET zaplacono_grosze = ? WHERE id = ?", (nowe, podstawa_id))
        dziennik.zapisz(
            conn,
            "estonski.zaplata",
            ENCJA_PODSTAWY,
            dane_po={"zaplacono": str(Decimal(nowe) / 100), "wplata": str(kwota_zl)},
            encja_id=podstawa_id,
        )
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (podstawa_id,)
        ).fetchone()
    return WynikPodstawy(
        podstawa=_podstawa_z_wiersza(wiersz), ostrzezenia=_ostrzezenia_cit8e(conn, pozycja.data.year)
    )


def cofnij_wplate(conn: sqlite3.Connection, *, kontekst: Kontekst, podstawa_id: int, kwota_zl: int) -> WynikPodstawy:
    """Cofa błędnie zapisaną wpłatę ryczałtu od pozycji, w pełnych złotych.

    Wpłata wpisana na złą pozycję albo w złej kwocie blokuje usunięcie pozycji, a bez tej drogi zostaje
    tylko nadpłata w CIT-8E. Odmowa, gdy kwota nie jest dodatnia albo przekracza wpłacone. Dywidenda z tej pozycji
    liczy pomniejszenie z ryczałtu pozycji (`ryczalt_grosze`), a nie z wpłat, więc cofnięcie wpłaty jej nie zmienia."""
    if kwota_zl <= 0:
        raise NieprawidloweDaneError("Cofnięcie wpłaty musi być dodatnie.", kod="podatki.estonski_cofniecie_kwota")
    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (podstawa_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma pozycji ryczałtu nr {podstawa_id}.", kod="podatki.estonski_brak_pozycji"
            )
        pozycja = _podstawa_z_wiersza(wiersz)

        cofniecie = kwota_zl * 100
        if cofniecie > pozycja.zaplacono_grosze:
            raise PodatkiError(
                f"Od pozycji nr {podstawa_id} wpłacono {pozycja.zaplacono_grosze / 100:.2f} zł, a cofnięcie to "
                f"{kwota_zl:.2f} zł. Nie cofa się więcej, niż wpłacono.",
                kod="podatki.estonski_cofniecie_ponad_wplate",
            )
        nowe = pozycja.zaplacono_grosze - cofniecie
        conn.execute("UPDATE estonski_podstawa SET zaplacono_grosze = ? WHERE id = ?", (nowe, podstawa_id))
        dziennik.zapisz(
            conn,
            "estonski.wplata_cofnieta",
            ENCJA_PODSTAWY,
            dane_przed={"zaplacono": str(Decimal(pozycja.zaplacono_grosze) / 100)},
            dane_po={"zaplacono": str(Decimal(nowe) / 100), "cofnieta": str(kwota_zl)},
            encja_id=podstawa_id,
        )
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (podstawa_id,)
        ).fetchone()
    return WynikPodstawy(
        podstawa=_podstawa_z_wiersza(wiersz), ostrzezenia=_ostrzezenia_cit8e(conn, pozycja.data.year)
    )


def usun_podstawe(conn: sqlite3.Connection, *, kontekst: Kontekst, podstawa_id: int) -> WynikPodstawy:
    """Usuwa pozycję podstawy wpisaną błędnie (literówka w kwocie, podwójny wpis).

    Odmowa, gdy od pozycji wpłacono ryczałt (najpierw cofnięcie wpłaty, `cofnij_wplate`) albo gdy pozycja
    jest źródłem dywidendy: dywidenda wskazuje podział kwotą uchwały, więc
    usunięcie zmieniłoby limit już wypłaconej dywidendy. Każda usunięta pozycja zostaje w dzienniku z
    pełnym stanem sprzed usunięcia."""
    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE id = ?", (podstawa_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma pozycji ryczałtu nr {podstawa_id}.", kod="podatki.estonski_brak_pozycji"
            )
        pozycja = _podstawa_z_wiersza(wiersz)
        if pozycja.zaplacono_grosze > 0:
            raise PodatkiError(
                f"Od pozycji nr {podstawa_id} wpłacono już {pozycja.zaplacono_grosze / 100:.2f} zł ryczałtu. "
                "Najpierw cofnij wpłatę poleceniem `estonski podstawa cofnij-wplate`, potem usuń pozycję.",
                kod="podatki.estonski_podstawa_zaplacona",
            )
        dywidendy = conn.execute(
            "SELECT id FROM dywidenda WHERE podzial_id = ?", (podstawa_id,)
        ).fetchall()
        if dywidendy:
            numery = ", ".join(str(w[0]) for w in dywidendy)
            raise PodatkiError(
                f"Pozycja nr {podstawa_id} jest podstawą wypłaconej dywidendy (nr {numery}). "
                "Usunięcie zmieniłoby limit podziału. Najpierw cofnij każdą dywidendę poleceniem "
                "`place cofnij-dywidende --nr N` (N z listy), a potem pozycję. Po złożonym PIT-8AR albo IFT-1R za rok "
                "wypłaty i gdy miesiąc wypłaty jest zamknięty, cofnięcie dywidendy odmawia i wtedy pozycja też zostaje.",
                kod="podatki.estonski_podstawa_dywidenda",
            )
        # Usunięcie zmienia podatek od sumy okresu, więc udziały pozostałych pozycji przelicza się od nowa.
        # Najpierw sprawdzenie: pozycja, od której wpłacono więcej niż jej nowy udział, blokuje usunięcie.
        status = wymagany_status_roku(conn, pozycja.data.year)
        pozostale = tuple(
            p for p in _pozycje_okresu(conn, pozycja.rodzaj, pozycja.data) if p.id != podstawa_id
        )
        udzialy = _udzialy_okresu([p.kwota_grosze for p in pozostale], status, pozycja.data)
        for p, nowy in zip(pozostale, udzialy):
            if p.zaplacono_grosze > nowy:
                raise PodatkiError(
                    f"Usunięcie pozycji nr {podstawa_id} zmieniłoby ryczałt pozycji nr {p.id}: od niej wpłacono "
                    f"{p.zaplacono_grosze / 100:.2f} zł, a jej nowy ryczałt to {nowy / 100:.2f} zł. "
                    "Najpierw cofnij wpłatę tej pozycji poleceniem `estonski podstawa cofnij-wplate`.",
                    kod="podatki.estonski_usuniecie_zmienia_wplate",
                )
        conn.execute("DELETE FROM estonski_podstawa WHERE id = ?", (podstawa_id,))
        for p, nowy in zip(pozostale, udzialy):
            if nowy != p.ryczalt_grosze:
                conn.execute("UPDATE estonski_podstawa SET ryczalt_grosze = ? WHERE id = ?", (nowy, p.id))
                dziennik.zapisz(
                    conn,
                    "estonski.ryczalt_przeliczony",
                    ENCJA_PODSTAWY,
                    dane_przed={"ryczalt": str(Decimal(p.ryczalt_grosze) / 100)},
                    dane_po={"ryczalt": str(Decimal(nowy) / 100), "przyczyna_usuniecie": str(podstawa_id)},
                    encja_id=p.id,
                )
        dziennik.zapisz(
            conn,
            "estonski.podstawa_usunieta",
            ENCJA_PODSTAWY,
            dane_przed={
                "rodzaj": pozycja.rodzaj,
                "data": _data_iso(pozycja.data),
                "rok_zysku": pozycja.rok_zysku,
                "kwota": str(Decimal(pozycja.kwota_grosze) / 100),
                "ryczalt": str(Decimal(pozycja.ryczalt_grosze) / 100),
                "opis": pozycja.opis,
            },
            encja_id=podstawa_id,
        )
    return WynikPodstawy(podstawa=pozycja, ostrzezenia=_ostrzezenia_cit8e(conn, pozycja.data.year))


def pozycje(conn: sqlite3.Connection, *, rok: int) -> tuple[Podstawa, ...]:
    """Pozycje podstawy z datą w danym roku, chronologicznie. Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE substr(data, 1, 4) = ? ORDER BY data, id",
        (f"{rok:04d}",),
    ).fetchall()
    return tuple(_podstawa_z_wiersza(w) for w in wiersze)


def niezaplacone(conn: sqlite3.Connection) -> tuple[Podstawa, ...]:
    """Pozycje podstawy, od których wpłacono mniej niż należny ryczałt, według terminu wpłaty. Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_PODSTAWY} FROM estonski_podstawa WHERE zaplacono_grosze < ryczalt_grosze "
        "ORDER BY termin_wplaty, id",
    ).fetchall()
    return tuple(_podstawa_z_wiersza(w) for w in wiersze)


def zestawienie(conn: sqlite3.Connection, *, rok: int) -> Zestawienie:
    """Stan ryczałtu za rok: zawiadomienia, oświadczenia i pozycje. Czysty odczyt.

    Zawiadomienie obowiązuje w roku swojego okresu i w latach późniejszych: ryczałt trwa 4 lata i przedłuża
    się na kolejne (art. 28f ust. 1–2 ustawy o CIT). Rezygnacji z ryczałtu program nie zapisuje."""
    conn.row_factory = sqlite3.Row
    zawiadomienia = tuple(
        _zawiadomienie_z_wiersza(w)
        for w in conn.execute(
            "SELECT id, okres_od, data_zlozenia FROM estonski_zawiadomienie "
            "WHERE substr(okres_od, 1, 4) <= ? ORDER BY okres_od",
            (f"{rok:04d}",),
        ).fetchall()
    )
    oswiadczenia_roku = {z.okres_od.isoformat(): oswiadczenia(conn, okres_od=z.okres_od) for z in zawiadomienia}
    return Zestawienie(
        rok=rok,
        zawiadomienia=zawiadomienia,
        oswiadczenia=oswiadczenia_roku,
        status_stawki=status_roku(conn, rok),
        podstawy=pozycje(conn, rok=rok),
    )


def _numer_miesiaca_roku(dzien: date, okres_od: date) -> int:
    """Numer miesiąca w CIT-8E: 1 to miesiąc, od którego zaczyna się rok podatkowy (`okres_od`).

    Ryczałt od 1.07 numeruje lipiec jako I miesiąc (P_40 do P_44), a nie jako VII. Pozycja przed `okres_od`
    nie należy do ryczałtu: odmowa, a nie wpisanie jej w cudzy blok."""
    if dzien < okres_od:
        raise PodatkiError(
            f"Pozycja z {dzien.isoformat()} jest przed początkiem ryczałtu ({okres_od.isoformat()}). "
            "CIT-8E nie ma dla niej miesiąca; usuń pozycję albo popraw datę.",
            kod="podatki.cit8e_pozycja_przed_okresem",
        )
    return (dzien.month - okres_od.month) % 12 + 1


def cit8e(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    imie: str,
    nazwisko: str,
    data_wypelnienia: date,
    nadpisz: bool = False,
) -> WynikCit8E:
    """Deklaracja CIT-8E za rok: zbiera pozycje, buduje XML i waliduje schematem przed zapisem.

    Odmowa, gdy spółka nie jest na ryczałcie w tym roku, nie ma zawiadomienia, brakuje imienia i nazwiska
    osoby do kontaktu (P_224, P_225), albo w roku była zaliczka na dywidendę (art. 28p ust. 3, którego
    program nie liczy). Pola sum liczy się z zapisanych pozycji, nie z wejścia."""
    uslugi_cit.wymagaj_cit(cfg)
    if rok < ROK_PIERWSZEGO_WZORU_CIT8E:
        raise PodatkiError(
            f"Wzór CIT-8E(5) dotyczy dochodów z roku podatkowego rozpoczętego po 31.12.2026 r. Za {rok} rok "
            "deklaracja ma inny wzór, którego program nie ma.",
            kod="podatki.cit8e_rok_wzoru",
        )
    if data_wypelnienia < date(rok + 1, 1, 1):
        raise PodatkiError(
            f"Deklaracji CIT-8E za {rok} nie wypełnia się przed 1.01.{rok + 1}: rok podatkowy musi się zakończyć. "
            f"Podana data {data_wypelnienia.isoformat()} jest za wcześnie.",
            kod="podatki.cit8e_data_wypelnienia",
        )
    imie_c = imie.strip()
    nazwisko_c = nazwisko.strip()
    if not imie_c or not nazwisko_c:
        raise NieprawidloweDaneError(
            "CIT-8E wymaga imienia i nazwiska osoby do kontaktu (P_224, P_225). Program nie wpisuje ich sam.",
            kod="podatki.cit8e_kontakt",
        )
    rok_koniec = date(rok, 12, 31)
    if not _wymagaj_ryczalt_opcjonalnie(conn, rok_koniec):
        raise PodatkiError(
            f"Kartoteka CIT nie wskazuje ryczałtu na {rok_koniec.isoformat()}. CIT-8E dotyczy roku w ryczałcie.",
            kod="podatki.cit8e_poza_ryczaltem",
        )
    zaw = zawiadomienie_dla_daty(conn, rok_koniec)
    if zaw is None:
        raise PodatkiError(
            f"Nie ma zawiadomienia ZAW-RD za rok {rok}. CIT-8E wymaga stawki z zawiadomienia.",
            kod="podatki.estonski_brak_zawiadomienia",
        )
    okres_od = max(date(rok, 1, 1), zaw.okres_od)
    _wymagaj_okresow_roku_kalendarzowego(conn, rok, zaw, okres_od, rok_koniec)
    zaliczki = conn.execute(
        "SELECT COUNT(*) FROM dywidenda WHERE rodzaj = 'zaliczka' AND substr(data_wyplaty, 1, 4) = ?",
        (f"{rok:04d}",),
    ).fetchone()[0]
    if zaliczki:
        raise PodatkiError(
            f"W {rok} roku była zaliczka na dywidendę. Rozliczenie zaliczki z ryczałtem (art. 28p ust. 3) "
            "program nie liczy, więc CIT-8E nie powstanie.",
            kod="podatki.cit8e_zaliczka",
        )

    status = wymagany_status_roku(conn, rok)
    poz = pozycje(conn, rok=rok)
    podzial = [p for p in poz if p.rodzaj in podatki_estonski.RODZAJE_Z_UCHWALA]
    miesieczne = [p for p in poz if p.rodzaj not in podatki_estonski.RODZAJE_Z_UCHWALA]
    sumy: dict[int, list[int]] = {}
    for p in miesieczne:
        s = sumy.setdefault(_numer_miesiaca_roku(p.data, okres_od), [0, 0])
        s[0] += p.kwota_grosze
        s[1] += p.zaplacono_grosze
    podzial_grosze = sum(p.kwota_grosze for p in podzial)
    # Należny ryczałt formularza liczy się z sumy dochodu pola (XSD: stawka do dochodu z poz. 30 i do dochodu
    # miesiąca), tą samą funkcją co udziały pozycji okresu. Pozycje zapisane z zaokrągleniem każdej osobno mogą
    # się sumować inaczej; formularz bierze kwotę od sumy.
    dane = cit8e_xml.DaneCit8E(
        rok=rok,
        status_stawki=status,
        podmiot=uslugi_jpk_kr_pd.podmiot_firmy(cfg),
        kod_urzedu=cfg.kod_urzedu_skarbowego,
        imie=imie_c,
        nazwisko=nazwisko_c,
        data_wypelnienia=data_wypelnienia,
        podzial_grosze=podzial_grosze,
        podzial_ryczalt_grosze=podatki_estonski.podatek_okresu_grosze(podzial_grosze, status, rok_koniec),
        podzial_zaplacono_grosze=sum(p.zaplacono_grosze for p in podzial),
        miesiace=tuple(
            cit8e_xml.MiesiacCit8E(
                numer=m,
                dochod_grosze=s[0],
                ryczalt_grosze=podatki_estonski.podatek_okresu_grosze(s[0], status, rok_koniec),
                zaplacono_grosze=s[1],
            )
            for m, s in sorted(sumy.items())
        ),
    )
    xml_bytes = cit8e_xml.buduj_xml(
        dane,
        data_od=okres_od,
        data_do=rok_koniec,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    sciezka = cfg.sciezka("biezace") / str(rok) / "cit" / f"CIT-8E_{rok}.xml"
    istnieje = sciezka.exists()
    if istnieje and not nadpisz:
        raise NieprawidloweDaneError(
            f"Plik {sciezka.name} już istnieje. Nie nadpisuję go po cichu: podaj --nadpisz "
            "w CLI albo zaznacz „nadpisz” na stronie.",
            kod="podatki.cit8e_plik_istnieje",
        )
    sha256 = hashlib.sha256(xml_bytes).hexdigest()
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            "estonski.cit8e.nadpisanie" if istnieje else "estonski.cit8e.generuj",
            ENCJA_CIT8E,
            dane_po={
                "rok": rok,
                "sciezka": str(sciezka),
                "sha256": sha256,
                "podzial_grosze": dane.podzial_grosze,
                "ryczalt_grosze": dane.podzial_ryczalt_grosze
                + sum(m.ryczalt_grosze for m in dane.miesiace),
                "pozycje": len(poz),
            },
            encja_id=rok,
        )

        def zapisz_plik() -> None:
            sciezka.parent.mkdir(parents=True, exist_ok=True)
            tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
            tymczasowy.write_bytes(xml_bytes)
            tymczasowy.replace(sciezka)

        po_zatwierdzeniu(conn, zapisz_plik)
    return WynikCit8E(rok=rok, sciezka=sciezka, xml_bytes=xml_bytes, nadpisano=istnieje)
