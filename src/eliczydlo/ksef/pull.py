"""`ksef pull`: odbiór faktur zakupowych z KSeF.

Strategia (rozpoznanie z dokumentacji `CIRFMF/ksef-api`,
`limity/limity-api.md`, sekcja "Scenariusze niskiego wolumenu"): dla
jednoosobowej działalności, przy wolumenie rzędu pojedynczych faktur
dziennie, oficjalna dokumentacja MF wprost rekomenduje synchroniczne
`POST /invoices/query/metadata` + `GET /invoices/ksef/{ksefNumber}`
zamiast asynchronicznego eksportu paczek (`/invoices/exports`) z
szyfrowaniem AES/RSA paczki — ten drugi mechanizm jest rekomendowany
dopiero dla "znaczącego" wolumenu. Uproszczenie świadome, nie przeoczenie.

Ciągłość pobierania (zadanie A punkt 3, `pobieranie-faktur/hwm.md`
scenariusz 2 "do Teraz"): każdy pull pyta o zakres
`[ostatni_punkt_ciagosci, teraz]` filtrowany po `PermanentStorage`
(data trwałego zapisu w KSeF — jedyna data odporna na asynchroniczne
opóźnienia zapisu, rekomendowana wprost w
`pobieranie-faktur/przyrostowe-pobieranie-faktur.md`). Punkt ciągłości
na następny pull to `permanentStorageHwmDate` zwrócony przez KSeF, NIE
"teraz" — więc zakres `(HWM, teraz]` jest świadomie sprawdzany ponownie
przy kolejnym pull-u (duplikaty przefiltrowane po `nr_ksef`, klucz
naturalny), co eliminuje ryzyko zgubienia faktury na styku okien
("truncated read" opisany w dokumencie HWM).

Idempotencja: przed pobraniem treści XML faktury
program sprawdza, czy `nr_ksef` jest już w bazie — jeśli tak, pomija
(nie pobiera ponownie, nie nadpisuje).

Kwarantanna: faktura niezgodna z XSD FA(3) jest
mimo to zapisywana (oryginał jest dowodem) i rejestrowana w bazie ze
`status_walidacji_xsd='blad'` — pojedynczy zły dokument nie przerywa
pull-a.

Skrót: faktura, której bajty nie zgadzają się z `x-ms-meta-hash` z KSeF,
NIE trafia do bazy i nie jest kwarantanną XSD. Bajty zostają na dysku jako
dowód w `koszty/skrot-niezgodny/` (nazwa niesie skrót bajtów), faktura jest
w `WynikPull.skrot_niezgodny`, a punkt ciągłości nie przeskakuje za nią, więc
następny pull pobiera ją ponownie. Wiersz już w bazie z
`hash_sha256_zgodny = 0` pull naprawia, gdy KSeF podaje zgodne bajty i wiersz
nie jest zaksięgowany (`_napraw_niezgodne_skroty`).

## Granica transakcji a rozmowa z KSeF 

Pull nie jest jedną transakcją i nie może nią być: między odczytem
metadanych a zapisem wiersza leży wywołanie sieciowe, którego nie da się
wycofać razem z bazą, a trzymanie `BEGIN IMMEDIATE` przez czas rozmowy z
KSeF blokowałoby pisarza na dziesiątki sekund. Układ jest więc taki:

1. transakcja: `ksef_pull_start` w dzienniku — zamiar, zapisany PRZED
   pierwszym zapytaniem o metadane,
2. POZA transakcją: `POST /invoices/query/metadata`, `GET
   /invoices/ksef/{nr}`, odświeżanie tokenu, walidacja XSD,
3. transakcja per faktura: wiersz `faktura_zakupu` + wpis do dziennika
   (`ksef_pull_faktura` albo `ksef_pull_kwarantanna`); plik XML zapisuje
   się przez `po_zatwierdzeniu`, więc wycofanie wiersza nie zostawia
   osieroconego dokumentu na dysku,
4. transakcja per okno: nowy punkt ciągłości (`_zapisz_stan`) — dopiero
   po tym, jak wszystkie faktury z okna są w bazie,
5. transakcja: `ksef_pull_koniec` + eksport CSV przez
   `core.plik_wyniku.zapisz_wpis_z_plikiem`.
"""

from __future__ import annotations

import io
import sqlite3
import time
from base64 import b64encode
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from pathlib import Path, PurePosixPath

import httpx

from eliczydlo.bledy import KsefError, NieprawidloweDaneError

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.core.plik_wyniku import PlikWynikuError, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.odtworz import data_wykonania_z_xml
from eliczydlo.kursy import nbp
from eliczydlo.ksef import auth, ponawianie
from eliczydlo.ksef.auth import SesjaKSeF
from eliczydlo.rejestr_vat import model as rv_model

_HTTP_TIMEOUT_S = 60.0
_STRONA_ROZMIAR = 100
_OKNO_MAX_DNI = 85  # bezpiecznie poniżej limitu 3 miesięcy z API
_RETRY_429_MAX_PROB = 5
_RETRY_429_ODSTEP_DOMYSLNY_S = 5.0

FORMAT_FA3_XSD = "schemat_FA(3)_v1-0E.xsd"


def _blad_pull(_odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    return KsefError(komunikat, kod="ksef.pull")


@dataclass
class WynikPull:
    srodowisko: str
    okno_od: datetime
    okno_do: datetime
    nowe: list[str] = field(default_factory=list)
    kwarantanna: list[str] = field(default_factory=list)
    #: Faktury, których bajty nie zgadzają się z `x-ms-meta-hash`. Nowa nie trafia do bazy i zostaje
    #: na następny pull. Wiersz już w bazie zostaje bez zmian, gdy jest zaksięgowany albo gdy KSeF
    #: nadal podaje inne bajty; opis mówi, które.
    skrot_niezgodny: list[str] = field(default_factory=list)
    #: Wiersze z niezgodnym skrótem, które ponowne pobranie naprawiło (zgodne bajty, nie zaksięgowane).
    naprawione: list[str] = field(default_factory=list)
    #: Wiersze, których naprawa skrótu padła na błędzie (sieć, odpowiedź KSeF, plik). Każdy wpis mówi które i dlaczego.
    #: Nie przerywają pobierania nowych faktur; wiersz zostaje bez zmian do następnego pobrania.
    naprawa_bledy: list[str] = field(default_factory=list)
    juz_znane_pominiete: int = 0
    #: Faktury, których bajty już są w rejestrze dokumentów powiązane z inną encją niż ta
    #: faktura zakupu. Nie są wstawiane (druga kopia w księgach byłaby duplikatem), nie przerywają
    #: pobierania, a punkt ciągłości nie przeskakuje za nie, więc następny pull je znowu zgłosi.
    konflikty_rejestru: list[str] = field(default_factory=list)
    #: Faktury z rodzajem spoza `_RODZAJ_Z_KSEF`: program jest za stary na tę fakturę. Nie wstawiają się i nie pobiera się
    #: ich XML, a punkt ciągłości stoi przed ich datą utrwalenia, więc następne pobranie zgłosi je znowu. Osobno od
    #: konfliktów, bo to nie kolizja w rejestrze dokumentów.
    nieznany_rodzaj: list[str] = field(default_factory=list)
    #: Ostrzeżenia o stanie sekretu KSeF użytego przy TYM pobraniu 
    #: — np. hasło do `.p12` jawnym tekstem. Puste, gdy `start >= teraz`
    #: (funkcja wraca wcześniej, bez uwierzytelnienia) i w normalnym
    #: przebiegu (DPAPI/self-signed testowy).
    ostrzezenia_bezpieczenstwa: list[str] = field(default_factory=list)

    @property
    def bez_zmian(self) -> bool:
        return (
            not self.nowe and not self.kwarantanna and not self.konflikty_rejestru and not self.nieznany_rodzaj
            and not self.skrot_niezgodny and not self.naprawione and not self.naprawa_bledy
        )


def _z_retry_429(wywolaj, max_prob: int = _RETRY_429_MAX_PROB) -> httpx.Response:
    r = wywolaj()
    proba = 0
    while r.status_code == 429 and proba < max_prob:
        try:
            odstep = float(r.headers.get("Retry-After", _RETRY_429_ODSTEP_DOMYSLNY_S))
        except ValueError:
            odstep = _RETRY_429_ODSTEP_DOMYSLNY_S
        time.sleep(odstep)
        r = wywolaj()
        proba += 1
    return r


def _oknuj(od: datetime, do: datetime, max_dni: int = _OKNO_MAX_DNI):
    """Dzieli [od, do] na przylegające okna <= max_dni — potrzebne
    tylko, gdy między pull-ami minęło > ~3 miesiące (limit API)."""
    biezacy_od = od
    krok = timedelta(days=max_dni)
    while biezacy_od < do:
        biezacy_do = min(biezacy_od + krok, do)
        yield biezacy_od, biezacy_do
        biezacy_od = biezacy_do


def _pobierz_stan(conn: sqlite3.Connection, srodowisko: str) -> datetime | None:
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT ostatnia_data_do FROM ksef_stan_pobierania WHERE srodowisko = ?",
        (srodowisko,),
    ).fetchone()
    if row is None:
        return None
    return datetime.fromisoformat(row["ostatnia_data_do"])


def _zapisz_stan(conn: sqlite3.Connection, srodowisko: str, data_do: datetime) -> None:
    with transakcja(conn):
        conn.execute(
            """
            INSERT INTO ksef_stan_pobierania (srodowisko, ostatnia_data_do, aktualizowano_ts)
            VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            ON CONFLICT(srodowisko) DO UPDATE SET
                ostatnia_data_do = excluded.ostatnia_data_do,
                aktualizowano_ts = excluded.aktualizowano_ts
            """,
            (srodowisko, data_do.isoformat()),
        )


def _punkt_ciaglosci(cfg: Konfiguracja, conn: sqlite3.Connection, srodowisko: str) -> datetime:
    """Zapisany punkt ciągłości, a przed pierwszym pobraniem początek działalności."""
    zapisany = _pobierz_stan(conn, srodowisko)
    if zapisany is not None:
        return zapisany
    start_dzialalnosci: date = cfg.dane_surowe["dzialalnosc"]["data_rozpoczecia"]
    return datetime.combine(start_dzialalnosci, datetime.min.time(), tzinfo=timezone.utc)


def _punkt_startowy(cfg: Konfiguracja, conn: sqlite3.Connection, srodowisko: str, od_daty: date | None) -> datetime:
    if od_daty is not None:
        return datetime.combine(od_daty, datetime.min.time(), tzinfo=timezone.utc)
    return _punkt_ciaglosci(cfg, conn, srodowisko)


def _data_trwalego_zapisu(meta: dict) -> datetime:
    wartosc = datetime.fromisoformat(meta["permanentStorageDate"])
    return wartosc if wartosc.tzinfo is not None else wartosc.replace(tzinfo=timezone.utc)


def _juz_pobrana(conn: sqlite3.Connection, nr_ksef: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)
        ).fetchone()
        is not None
    )


def _zapytaj_metadane(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    okno_od: datetime,
    okno_do: datetime,
    page_offset: int,
    conn: sqlite3.Connection | None = None,
) -> dict:
    r = ponawianie.wywolaj_z_ponowieniem(
        lambda: http.post(
            f"{base_url}/invoices/query/metadata",
            params={"pageOffset": page_offset, "pageSize": _STRONA_ROZMIAR, "sortOrder": "Asc"},
            json={
                "subjectType": "Subject2",  # Podmiot 2 = nabywca — to wyłącznie zakupy
                "dateRange": {
                    "dateType": "PermanentStorage",
                    "from": okno_od.isoformat(),
                    "to": okno_do.isoformat(),
                },
            },
            headers=sesja.naglowek_autoryzacji,
        ),
        metoda="POST",
        sciezka="/invoices/query/metadata",
        wyjatek=_blad_pull,
        conn=conn,
    )
    if r.status_code >= 400:
        raise KsefError(
            f"POST /invoices/query/metadata nieudane ({r.status_code}): {r.text}", kod="ksef.pull")
    return r.json()


def _pobierz_fakture_xml(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    nr_ksef: str,
    conn: sqlite3.Connection | None = None,
) -> tuple[bytes, str | None]:
    r = ponawianie.wywolaj_z_ponowieniem(
        lambda: http.get(
            f"{base_url}/invoices/ksef/{nr_ksef}", headers=sesja.naglowek_autoryzacji
        ),
        metoda="GET",
        sciezka="/invoices/ksef/{ksefNumber}",
        wyjatek=_blad_pull,
        conn=conn,
    )
    if r.status_code >= 400:
        raise KsefError(
            f"GET /invoices/ksef/{nr_ksef} nieudane ({r.status_code}): {r.text}", kod="ksef.pull")
    return r.content, r.headers.get("x-ms-meta-hash")


def _sciezka_xml(cfg: Konfiguracja, meta: dict) -> Path:
    """Docelowa ścieżka pliku XML — samo wyliczenie nazwy, bez dotykania
    dysku. Ścieżka wchodzi do kolumny `faktura_zakupu.sciezka_xml`, więc
    musi być znana PRZED zapisem wiersza; sam zapis pliku idzie przez
    `core.plik_wyniku.zapisz_wpis_z_plikiem`: po commicie wiersza, a przy
    awarii zapisu wpis i bajty zostają do ponowienia."""
    rok = meta["issueDate"][:4]
    return cfg.sciezka("biezace") / rok / "koszty" / f"{meta['ksefNumber']}.xml"


_GROSZ = Decimal("0.01")

#: Rodzaj faktury z KSeF (`invoiceType` z metadanych) w pisowni, którą czyta program. Pierwsze siedem ma odpowiednik
#: w `TRodzajFaktury` schematu FA(3). PEF i RR mają inny schemat, więc nie przechodzą walidacji FA(3) i zostają
#: w kwarantannie, a księgowania odmawia `wymagaj_xsd_zakupu`.
_RODZAJ_Z_KSEF: dict[str, str] = {
    "Vat": "VAT",
    "Kor": "KOR",
    "Zal": "ZAL",
    "Roz": "ROZ",
    "Upr": "UPR",
    "KorZal": "KOR_ZAL",
    "KorRoz": "KOR_ROZ",
    "VatPef": "VatPef",
    "VatPefSp": "VatPefSp",
    "KorPef": "KorPef",
    "VatRr": "VatRr",
    "KorVatRr": "KorVatRr",
}


def _kwota_z_json(wartosc: float) -> str:
    """Zamienia kwotę zwróconą przez API KSeF (JSON -> `float` w
    `httpx.Response.json`) na reprezentację `Decimal` do grosza, zapisaną
    jako TEXT — zero float w kolumnach pieniężnych `faktura_zakupu`
    Konwersja przez
    `str(float)` (reprezentacja "shortest round-trip" Pythona) zanim wejdzie
    do `Decimal`, żeby nie przenosić binarnych artefaktów IEEE-754 wprost
    do bazy — spójnie z `core.kwoty.formatuj_kwote` (ta sama reguła
    `ROUND_HALF_UP`)."""
    return str(Decimal(str(wartosc)).quantize(_GROSZ, rounding=ROUND_HALF_UP))


def _kurs_dla_faktury(meta: dict, kursy_client: httpx.Client | None) -> nbp.WynikKursu | None:
    """Kurs średni NBP z art. 11a ust. 2 PIT: z ostatniego dnia roboczego przed
    wystawieniem faktury, a dzień wybiera `nbp.pobierz`. Dla PLN kursu nie ma.
    Błąd NBP wraca jako `blad` w wyniku, a faktura zapisuje się bez kursu, więc
    KPiR ją odmówi, dopóki kurs nie będzie w fakturze."""
    waluta = meta["currency"]
    if waluta == "PLN":
        return None
    try:
        return nbp.pobierz(waluta, date.fromisoformat(meta["issueDate"]), client=kursy_client)
    except NieprawidloweDaneError:
        return None


def _netto_pln(meta: dict, kurs: nbp.WynikKursu | None) -> str | None:
    """Netto w złotych, do grosza. PLN bez przeliczenia. Dla obcej waluty bez
    kursu wynik to None, a KPiR tę fakturę odmawia."""
    netto = _kwota_z_json(meta["netAmount"])
    if meta["currency"] == "PLN":
        return netto
    if kurs is None or kurs.kurs is None:
        return None
    return str(nbp.przelicz_na_zlote(Decimal(netto), kurs.kurs))


def _waliduj_xsd(walidator: WalidatorXSD, xml_bytes: bytes) -> tuple[str, list[str]]:
    try:
        wynik = walidator.waliduj(xml_bytes)
    except Exception as exc:  # dokument tak zepsuty, że xmlschema się na nim wywala
        return "blad", [f"wyjątek walidatora: {exc}"]
    return ("ok", []) if wynik.ok else ("blad", wynik.bledy)


def _skrot_b64(xml_bytes: bytes) -> str:
    return b64encode(sha256(xml_bytes).digest()).decode("ascii")


def _sciezka_dowodu_skrotu(cfg: Konfiguracja, rok: str, nr_ksef: str, bajty: bytes) -> Path:
    """Dowód bajtów, których skrót nie zgadza się z KSeF. Leży obok `koszty/`, bo nie jest fakturą
    w bazie. Nazwa niesie skrót tych bajtów, więc kolejna próba z innymi bajtami zapisuje nowy plik
    i nie nadpisuje poprzedniego dowodu."""
    skrot_bajtow = sha256(bajty).hexdigest()[:16]
    return cfg.sciezka("biezace") / rok / "koszty" / "skrot-niezgodny" / f"{nr_ksef}-{skrot_bajtow}.xml"


def _zapisz_dowod_skrotu(
    conn: sqlite3.Connection,
    *,
    sciezka: Path,
    nr_ksef: str,
    bajty: bytes,
    skrot_ksef: str,
    powod: str,
) -> None:
    """Bajty idą na dysk tak jak każdy plik pobrania: wpis w dzienniku, a plik po commicie."""
    with transakcja(conn):
        zapisz_wpis_z_plikiem(
            conn, operacja="ksef_pull_skrot_niezgodny", encja="ksef_pull",
            sciezka=sciezka, bajty=bajty,
            dane_po={
                "nr_ksef": nr_ksef,
                "skrot_ksef": skrot_ksef,
                "skrot_lokalny": _skrot_b64(bajty),
                "powod": powod,
            },
        )


def _skrot_zaksiegowanej(nr_ksef: str) -> str:
    return f"{nr_ksef}: skrót nie zgadza się z KSeF; faktura jest zaksięgowana, wiersz zostaje bez zmian"


def _napraw_niezgodne_skroty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    http: httpx.Client,
    base_url: str,
    srodowisko: str,
    sesja: SesjaKSeF,
    walidator: WalidatorXSD,
    wynik: WynikPull,
) -> SesjaKSeF:
    """Ponowne pobranie wierszy z `hash_sha256_zgodny = 0` (wpisanych przez niezgodne pobranie).
    Bajty w wierszu podmienia się tylko wtedy, gdy KSeF podaje zgodny skrót i wiersz nie jest
    zaksięgowany. Poprzednie bajty trafiają do dowodu, nie giną. Pobranie po numerze KSeF nie
    wymaga listy metadanych, więc działa też dla faktur spoza okna punktu ciągłości."""
    wiersze = conn.execute(
        "SELECT id, nr_ksef, data_wystawienia, sciezka_xml, hash_sha256_ksef, status_walidacji_xsd, data_wykonania "
        "FROM faktura_zakupu WHERE hash_sha256_zgodny = 0 ORDER BY id"
    ).fetchall()
    for wiersz in wiersze:
        # Błąd jednego wiersza (sieć, odpowiedź KSeF, odczyt pliku) nie przerywa naprawy ani pobierania nowych
        # faktur: powód trafia do wyniku i do dziennika, a wiersz zostaje jak był.
        try:
            sesja = _napraw_wiersz(
                cfg, conn, http=http, base_url=base_url, srodowisko=srodowisko,
                sesja=sesja, walidator=walidator, wynik=wynik, wiersz=wiersz,
            )
        except PlikWynikuError as blad:
            # Wiersz i wpis dziennika są już zatwierdzone; zostaje tylko plik w `plik_oczekujacy`.
            wynik.naprawa_bledy.append(
                f"{wiersz[1]}: skrót naprawiony w bazie, ale plik XML nie został zapisany ({blad.przyczyna}); "
                "plik czeka w kolejce i zapisze się przy następnym otwarciu programu albo po `eliczydlo plik ponow`"
            )
        except (KsefError, httpx.HTTPError, OSError) as blad:
            nr_ksef = wiersz[1]
            opis = (
                f"{nr_ksef}: naprawa skrótu nie powiodła się ({blad}); "
                "wiersz zostaje bez zmian, następne pobranie spróbuje ponownie"
            )
            wynik.naprawa_bledy.append(opis)
            with transakcja(conn):
                dziennik.zapisz(
                    conn, operacja="ksef_pull_naprawa_blad", encja="faktura_zakupu", encja_id=wiersz[0],
                    dane_po={"nr_ksef": nr_ksef, "powod": str(blad)},
                )
    return sesja


def _napraw_wiersz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    http: httpx.Client,
    base_url: str,
    srodowisko: str,
    sesja: SesjaKSeF,
    walidator: WalidatorXSD,
    wynik: WynikPull,
    wiersz: tuple,
) -> SesjaKSeF:
    """Naprawa jednego wiersza z `hash_sha256_zgodny = 0`. Zwraca sesję (token mógł się odświeżyć)."""
    faktura_id, nr_ksef, data_wystawienia, sciezka_txt, skrot_zapisany, status_przed, data_wykonania_przed = wiersz
    if dokumenty_model.zapisany_w_ksiegach(conn, encja_typ="faktura_zakupu", encja_id=faktura_id):
        wynik.skrot_niezgodny.append(_skrot_zaksiegowanej(nr_ksef))
        return sesja
    sesja = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko=srodowisko, client=http, conn=conn)
    xml_bytes, hash_naglowek = _pobierz_fakture_xml(http, base_url, sesja, nr_ksef, conn)
    skrot_ksef = hash_naglowek or skrot_zapisany or ""
    skrot_lokalny = _skrot_b64(xml_bytes)
    rok = data_wystawienia[:4]
    if skrot_lokalny != skrot_ksef:
        _zapisz_dowod_skrotu(
            conn, sciezka=_sciezka_dowodu_skrotu(cfg, rok, nr_ksef, xml_bytes), nr_ksef=nr_ksef,
            bajty=xml_bytes, skrot_ksef=skrot_ksef, powod="ponowne pobranie nadal niezgodne",
        )
        wynik.skrot_niezgodny.append(
            f"{nr_ksef}: skrót nie zgadza się z KSeF; wiersz w bazie zostaje bez zmian, "
            "następne pobranie spróbuje ponownie"
        )
        return sesja
    istniejacy = dokumenty_model.po_hashu(conn, skrot_lokalny)
    if istniejacy is not None and (istniejacy.encja_typ, istniejacy.encja_id) != ("faktura_zakupu", faktura_id):
        wynik.konflikty_rejestru.append(
            f"{nr_ksef}: zgodne bajty są już w rejestrze jako dokument #{istniejacy.id}, "
            "wiersz zostaje bez zmian"
        )
        return sesja
    sciezka = Path(sciezka_txt)
    stare_bajty = sciezka.read_bytes() if sciezka.is_file() else None
    status_xsd, bledy_xsd = _waliduj_xsd(walidator, xml_bytes)
    # Bajty się zmieniają, więc data wykonania z FA(3) idzie z nowego XML, nie ze starego wiersza.
    data_wykonania = data_wykonania_z_xml(xml_bytes)
    try:
        with transakcja(conn):
            # Faktura mogła zaksięgować się w trakcie pobierania XML, więc straż z początku funkcji nie wystarcza.
            if dokumenty_model.zapisany_w_ksiegach(conn, encja_typ="faktura_zakupu", encja_id=faktura_id):
                wynik.skrot_niezgodny.append(_skrot_zaksiegowanej(nr_ksef))
                return sesja
            if stare_bajty is not None and stare_bajty != xml_bytes:
                _zapisz_dowod_skrotu(
                    conn, sciezka=_sciezka_dowodu_skrotu(cfg, rok, nr_ksef, stare_bajty), nr_ksef=nr_ksef,
                    bajty=stare_bajty, skrot_ksef=skrot_zapisany or "", powod="zastąpiony zgodnymi bajtami z KSeF",
                )
            conn.execute(
                "UPDATE faktura_zakupu SET hash_sha256_ksef = ?, hash_sha256_zgodny = 1, "
                "status_walidacji_xsd = ?, bledy_walidacji_xsd = ?, data_wykonania = ? WHERE id = ?",
                (skrot_ksef, status_xsd, "; ".join(bledy_xsd) if bledy_xsd else None, data_wykonania, faktura_id),
            )
            for dokument in dokumenty_model.po_encji(conn, encja_typ="faktura_zakupu", encja_id=faktura_id):
                dokumenty_model.wymien_bajty(conn, dokument.id, hash_sha256=skrot_lokalny, rozmiar_bajtow=len(xml_bytes))
            zapisz_wpis_z_plikiem(
                conn, operacja="ksef_pull_naprawa_skrotu", encja="faktura_zakupu", encja_id=faktura_id,
                sciezka=sciezka, bajty=xml_bytes,
                dane_przed={
                    "status_walidacji_xsd": status_przed,
                    "hash_sha256_ksef": skrot_zapisany,
                    "hash_sha256_zgodny": 0,
                    "data_wykonania": data_wykonania_przed,
                },
                dane_po={
                    "nr_ksef": nr_ksef,
                    "status_walidacji_xsd": status_xsd,
                    "hash_sha256_ksef": skrot_ksef,
                    "hash_sha256_zgodny": 1,
                    "data_wykonania": data_wykonania,
                },
            )
    except PlikWynikuError:
        # Wiersz i wpis dziennika są już zatwierdzone. Wynik księguje się jak przy udanej naprawie, a błąd pliku idzie wyżej.
        _ksieguj_naprawe(wynik, nr_ksef, status_xsd)
        raise
    _ksieguj_naprawe(wynik, nr_ksef, status_xsd)
    return sesja


def _ksieguj_naprawe(wynik: WynikPull, nr_ksef: str, status_xsd: str) -> None:
    if status_xsd == "ok":
        wynik.naprawione.append(nr_ksef)
    else:
        wynik.kwarantanna.append(nr_ksef)


def _wstaw_fakture(
    conn: sqlite3.Connection,
    meta: dict,
    nabywca_nip: str,
    sciezka_xml: Path,
    xml_bytes: bytes,
    hash_naglowek: str | None,
    status_xsd: str,
    bledy_xsd: list[str],
    data_wykonania: str | None,
    kurs: nbp.WynikKursu | None,
    istniejacy_dokument_id: int | None,
) -> None:
    hash_lokalny = _skrot_b64(xml_bytes)
    hash_zgodny = None if hash_naglowek is None else int(hash_lokalny == hash_naglowek)

    seller = meta.get("seller", {})
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, tryb_wystawienia, rodzaj_faktury,
            sciezka_xml, hash_sha256_ksef, hash_sha256_zgodny,
            status_walidacji_xsd, bledy_walidacji_xsd,
            data_wykonania, kurs_nbp, tabela_nbp, netto_pln
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            meta["ksefNumber"],
            meta["invoiceNumber"],
            seller.get("nip"),
            seller.get("name"),
            nabywca_nip,
            meta["issueDate"],
            meta["invoicingDate"],
            meta["acquisitionDate"],
            meta["permanentStorageDate"],
            _kwota_z_json(meta["netAmount"]),
            _kwota_z_json(meta["vatAmount"]),
            _kwota_z_json(meta["grossAmount"]),
            meta["currency"],
            meta.get("invoicingMode"),
            _RODZAJ_Z_KSEF[meta["invoiceType"]],
            str(sciezka_xml),
            hash_naglowek,
            hash_zgodny,
            status_xsd,
            "; ".join(bledy_xsd) if bledy_xsd else None,
            data_wykonania,
            kurs.kurs_do_wpisania if kurs is not None and kurs.kurs is not None else None,
            kurs.tabela if kurs is not None and kurs.kurs is not None else None,
            _netto_pln(meta, kurs),
        ),
    )

    # Ten sam dokument trafia RÓWNOLEGLE do rejestru dokumentów.
    # Bez tego agregat byłby pusty dokładnie tam, gdzie jest najbardziej
    # potrzebny: faktura kosztowa z KSeF to ta, która najczęściej
    # przychodzi drugą drogą (PDF-em na maila) i bywa księgowana dwa
    # razy. Skrót zapisywany jest LOKALNY, nie z nagłówka — rejestr ma
    # opisywać plik, który naprawdę leży na dysku.
    encja_id = wymagany_lastrowid(kursor)
    if istniejacy_dokument_id is not None:
        # Ten sam plik był już w rejestrze, zarejestrowany ręcznie i niezaksięgowany. Wiążemy go
        # z tą fakturą zamiast wstawiać drugi wiersz z tym samym skrótem (unikalny indeks).
        dokumenty_model.powiaz_z_encja(
            conn, istniejacy_dokument_id, encja_typ="faktura_zakupu", encja_id=encja_id
        )
        dokumenty_model.ustaw_nr_ksef(
            conn, encja_typ="faktura_zakupu", encja_id=encja_id, nr_ksef=meta["ksefNumber"]
        )
        return
    dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="faktura_zakupu",
        sciezka=str(sciezka_xml),
        zrodlo="ksef",
        numer_dokumentu=meta["invoiceNumber"],
        nr_ksef=meta["ksefNumber"],
        kontrahent_nip=seller.get("nip"),
        data_dokumentu=meta["issueDate"],
        kwota_brutto=str(_kwota_z_json(meta["grossAmount"])),
        hash_sha256=hash_lokalny,
        rozmiar_bajtow=len(xml_bytes),
        encja_typ="faktura_zakupu",
        encja_id=encja_id,
    )


def _sciezka_wzgledna(cfg: Konfiguracja, wartosc: str) -> str:
    """`sciezka_xml` do CSV — względem katalogu głównego, nie bezwzględna.

    W bazie ta kolumna trzyma ścieżkę BEZWZGLĘDNĄ i tak ma zostać:
    `faktury.odtworz` czyta po niej plik z dysku, a `gui.screens.
    faktury_zakup` otwiera go przez `QDesktopServices`. Ale CSV idzie do
    gita, a docstring `csv_faktur_zakupu` obiecuje zrzut DETERMINISTYCZNY —
    i tej obietnicy ścieżka bezwzględna nie dotrzymuje: zapisuje w
    historii układ dysku jednej maszyny (`<dysk>:\\eliczydlo
    \\...`), więc ten sam stan bazy dawałby na innym komputerze inny
    plik. Cztery pozostałe eksporty w `dane/eksport/` nie mają ani jednej
    ścieżki bezwzględnej; ten był jedynym odstępstwem.

    Ścieżka spoza katalogu głównego zostaje bez zmian, a nie wywraca
    eksportu: `relative_to` rzuca wtedy `ValueError`, a faktura leżąca
    poza drzewem projektu to sytuacja do zobaczenia w pliku, nie do
    przemilczenia ani do wysadzenia całego zrzutu.

    Bez gałęzi na `None`, bo `faktura_zakupu.sciezka_xml` jest `NOT NULL`.
    Pusty napis to faktura spoza KSeF (`zrodlo = 'poza_ksef'`, brak XML)
    i zostaje pusty — `Path('')` rozwiązałby się do bieżącego katalogu.

    Obie strony przechodzą przez `resolve`, bo `katalog_glowny` bywa
    WZGLĘDNY: `config.wczytaj(Path(".."))` zapisuje tam dosłownie `..`.
    Bez tego `relative_to` nie dopasowuje absolutnej ścieżki z bazy do
    względnego korzenia, wpada w `ValueError` i cicho zwraca ścieżkę
    dyskową — czyli dokładnie to, czemu ta funkcja ma zapobiegać. Wyszło
    dopiero na prawdziwym uruchomieniu; test na `tmp_path` tego nie
    widzi, bo pytest daje korzeń absolutny."""
    if not wartosc:
        return wartosc
    try:
        wzgledna = Path(wartosc).resolve().relative_to(cfg.katalog_glowny.resolve())
    except ValueError:
        return wartosc
    return PurePosixPath(wzgledna).as_posix()


def sciezka_csv(cfg: Konfiguracja) -> Path:
    """Plik indeksu faktur zakupu w `dane/eksport/`."""
    return cfg.sciezka("eksport") / "faktury-zakup.csv"


def csv_faktur_zakupu(cfg: Konfiguracja, conn: sqlite3.Connection) -> bytes:
    """Bajty indeksu odebranych
    faktur, zadanie A punkt 3) — deterministyczny, pełny zrzut tabeli,
    posortowany po dacie trwałego zapisu i nr KSeF, żeby diff w gicie
    pokazywał wyłącznie realne zmiany. `sciezka_xml` wychodzi względna
    wobec katalogu głównego (`_sciezka_wzgledna`) — inaczej „deterministyczny"
    byłoby nieprawdą na każdej innej maszynie.

    Trzy ostatnie kolumny (`pominieta`, `powod_pominiecia`,
    `data_pominiecia`, migracja 0039) niosą „nie
    księguję tej faktury" POZA plik `.db`. Bez nich ten eksport — jedyny
    ślad faktur zakupu idący do gita — pokazywałby fakturę pominiętą jako
    zwykłą `niezaksiegowana`, bez powodu i bez daty, a `git diff
    dane/eksport/` nie pokazałby po decyzji niczego. Odpowiedź dla urzędu
    istniałaby wtedy wyłącznie w bazie, która do gita nie wchodzi.

    Regenerację po zmianie decyzji wołają `uslugi.ksef.pomin_fakture_zakupu`
    i `uslugi.ksef.cofnij_pominiecie` — samo pobranie z KSeF już nie jest
    jedynym zdarzeniem zmieniającym treść tego pliku."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.nr_ksef, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa,
               f.data_wystawienia, f.data_nadania_numeru, f.data_trwalego_zapisu,
               f.id AS faktura_id, f.netto, f.vat, f.brutto, f.waluta, f.status_walidacji_xsd,
               f.status_ksiegowania, f.sciezka_xml,
               CASE WHEN p.id IS NULL THEN 'nie' ELSE 'tak' END AS pominieta,
               COALESCE(p.powod, '') AS powod_pominiecia,
               COALESCE(p.pominieto_ts, '') AS data_pominiecia, f.anulowany_powod
        FROM faktura_zakupu AS f
        LEFT JOIN pominiecie_faktury_zakupu AS p
               ON p.faktura_zakupu_id = f.id
        ORDER BY f.data_trwalego_zapisu, f.nr_ksef
        """
    ).fetchall()

    with io.StringIO(newline="") as f:
        pisarz = pisarz_csv(f)
        pisarz.writerow(
            [
                "nr_ksef", "numer_faktury", "sprzedawca_nip", "sprzedawca_nazwa",
                "data_wystawienia", "data_nadania_numeru", "data_trwalego_zapisu",
                "netto", "vat", "brutto", "waluta", "status_walidacji_xsd",
                "status_ksiegowania", "sciezka_xml",
                "pominieta", "powod_pominiecia", "data_pominiecia",
            ]
        )
        for w in wiersze:
            wiersz = dict(w)
            faktura_id = wiersz.pop("faktura_id")
            # Wycofana dostawa (art. 17) ma znacznik w polu stanu księgowania, bez nowej kolumny; ten sam stan co lista.
            if wiersz.pop("anulowany_powod") is not None:
                wiersz["status_ksiegowania"] = "wycofana"
            wiersz["sciezka_xml"] = _sciezka_wzgledna(cfg, wiersz["sciezka_xml"])
            # Ta sama reguła co lista zakupów: wiersz VAT RR po korektach, bez korekt z własnym wierszem VATRRK.
            stan = rv_model.stan_rr_zakupu(conn, faktura_id)
            if stan is not None:
                wiersz.update(netto=str(stan.netto), vat=str(stan.zwrot), brutto=str(stan.brutto))
            pisarz.writerow([wiersz[k] for k in wiersz])
        return f.getvalue().encode("utf-8")


def pull(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    srodowisko: str | None = None,
    od_daty: date | None = None,
    client: httpx.Client | None = None,
    kursy_client: httpx.Client | None = None,
) -> WynikPull:
    """Pobiera faktury zakupowe (Subject2) od punktu ciągłości (albo
    `od_daty`, jeśli podane) do teraz, zapisuje XML, rejestruje w bazie,
    aktualizuje eksport CSV i dziennik zdarzeń. Idempotentne — patrz
    docstring modułu.

    Faktura w walucie obcej dostaje kurs NBP z art. 11a ust. 2 PIT od razu
    przy odbiorze (`kursy_client` to atrapa dla testów; produkcja zostawia `None`).
    Brak kursu nie wycofuje odbioru: faktura z KSeF zostaje w bazie, a KPiR ją odmówi.

    `conn` otwiera i zamyka WOŁAJĄCY: do tej pory
    `pull` otwierał i migrował bazę sam, z pominięciem
    `klienci.sesja.otworz_baze` — więc zadanie w tle migrowało bazę mimo
    `[baza] migracja_przy_starcie = false` i zakładało pustą bazę w
    miejscu zarchiwizowanej po przeniesieniu na serwer. Straże /
    i `[tryb] przeniesiono_na` sprawdza teraz `otworz_baze`, zanim
    połączenie w ogóle tu trafi."""
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    base_url = cfg.ksef_base_url(srodowisko)

    start = _punkt_startowy(cfg, conn, srodowisko, od_daty)
    # Punkt ciągłości idzie w górę tylko wtedy, gdy okno nie zostawia luki. Ręczny start późniejszy
    # niż zapisany punkt pomija faktury między nimi; przesunięty punkt nie pozwoliłby kolejnym
    # zwykłym pobraniom ich zobaczyć.
    przesuwa_punkt = start <= _punkt_ciaglosci(cfg, conn, srodowisko)
    teraz = datetime.now(timezone.utc)
    wynik = WynikPull(srodowisko=srodowisko, okno_od=start, okno_do=teraz)

    if start >= teraz:
        return wynik

    walidator = WalidatorXSD(cfg.sciezka("xsd") / FORMAT_FA3_XSD)

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=http, conn=conn)
        wynik.ostrzezenia_bezpieczenstwa = list(sesja.ostrzezenia_bezpieczenstwa)
        # Zamiar zapisany przed pierwszym zapytaniem o metadane — od tej
        # chwili wiadomo, że rozmowa z KSeF się zaczęła, nawet gdyby proces
        # padł w jej trakcie.
        with transakcja(conn):
            dziennik.zapisz(
                conn, operacja="ksef_pull_start", encja="ksef_pull",
                dane_po={"srodowisko": srodowisko, "od": start.isoformat(), "do": teraz.isoformat()},
            )

        sesja = _napraw_niezgodne_skroty(
            cfg, conn, http=http, base_url=base_url, srodowisko=srodowisko,
            sesja=sesja, walidator=walidator, wynik=wynik,
        )

        najwczesniejsza_wstrzymana: datetime | None = None
        for okno_od, okno_do in _oknuj(start, teraz):
            sesja = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko=srodowisko, client=http, conn=conn)
            hwm_okna: str | None = None
            page = 0
            while True:
                strona = _zapytaj_metadane(http, base_url, sesja, okno_od, okno_do, page, conn)
                hwm_okna = strona.get("permanentStorageHwmDate") or hwm_okna

                for meta in strona.get("invoices", []):
                    nr_ksef = meta["ksefNumber"]
                    if _juz_pobrana(conn, nr_ksef):
                        wynik.juz_znane_pominiete += 1
                        continue
                    if meta.get("invoiceType") not in _RODZAJ_Z_KSEF:
                        # Rodzaju spoza słownika nie da się zapisać w pisowni programu, więc faktura nie wchodzi do bazy
                        # i nie idzie do kwarantanny. XML się nie pobiera, a punkt ciągłości stoi przed jej datą utrwalenia.
                        wynik.nieznany_rodzaj.append(
                            f"{nr_ksef}: KSeF podał nieznany rodzaj faktury {meta.get('invoiceType')!r}; "
                            "faktura nie trafiła do bazy. Zaktualizuj program i pobierz ponownie."
                        )
                        wstrzymana = _data_trwalego_zapisu(meta)
                        if najwczesniejsza_wstrzymana is None or wstrzymana < najwczesniejsza_wstrzymana:
                            najwczesniejsza_wstrzymana = wstrzymana
                        continue

                    # Pobranie i walidacja POZA transakcją — trzymanie
                    # blokady pisarza przez czas rozmowy z KSeF wstrzymałoby
                    # każdy inny zapis na dziesiątki sekund, a samego GET-a
                    # i tak nie da się wycofać razem z bazą.
                    sesja = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko=srodowisko, client=http, conn=conn)
                    xml_bytes, hash_naglowek = _pobierz_fakture_xml(http, base_url, sesja, nr_ksef, conn)
                    istniejacy = dokumenty_model.po_hashu(conn, dokumenty_model.skrot(xml_bytes))
                    wstrzymana_od: datetime | None = None
                    if istniejacy is not None and istniejacy.encja_typ is not None:
                        wynik.konflikty_rejestru.append(
                            f"{nr_ksef}: ten plik jest w rejestrze jako dokument #{istniejacy.id}, "
                            f"powiązany z {istniejacy.encja_typ} #{istniejacy.encja_id}"
                        )
                        wstrzymana_od = _data_trwalego_zapisu(meta)
                    elif hash_naglowek is not None and hash_naglowek != _skrot_b64(xml_bytes):
                        # Bajty nie zgadzają się z własnym skrótem KSeF, więc nie wiadomo, czy to to, co przyjęto.
                        # Nie wchodzą do bazy: dowód leży na dysku, faktura jest na liście, a punkt ciągłości stoi.
                        _zapisz_dowod_skrotu(
                            conn, sciezka=_sciezka_dowodu_skrotu(cfg, meta["issueDate"][:4], nr_ksef, xml_bytes),
                            nr_ksef=nr_ksef, bajty=xml_bytes, skrot_ksef=hash_naglowek,
                            powod="nowa faktura, nie wstawiono do bazy",
                        )
                        wynik.skrot_niezgodny.append(
                            f"{nr_ksef}: skrót nie zgadza się z KSeF; faktura nie trafiła do bazy, "
                            "następne pobranie spróbuje ponownie"
                        )
                        wstrzymana_od = _data_trwalego_zapisu(meta)
                    if wstrzymana_od is not None:
                        if najwczesniejsza_wstrzymana is None or wstrzymana_od < najwczesniejsza_wstrzymana:
                            najwczesniejsza_wstrzymana = wstrzymana_od
                        continue
                    sciezka_xml = _sciezka_xml(cfg, meta)
                    status_xsd, bledy_xsd = _waliduj_xsd(walidator, xml_bytes)
                    kurs = _kurs_dla_faktury(meta, kursy_client)

                    with transakcja(conn):
                        _wstaw_fakture(
                            conn, meta, cfg.firma_nip, sciezka_xml, xml_bytes,
                            hash_naglowek, status_xsd, bledy_xsd,
                            data_wykonania_z_xml(xml_bytes), kurs,
                            None if istniejacy is None else istniejacy.id,
                        )
                        if status_xsd == "ok":
                            zapisz_wpis_z_plikiem(
                                conn, operacja="ksef_pull_faktura", encja="faktura_zakupu",
                                sciezka=sciezka_xml, bajty=xml_bytes,
                                dane_po={"nr_ksef": nr_ksef, "sciezka_xml": str(sciezka_xml)},
                            )
                        else:
                            zapisz_wpis_z_plikiem(
                                conn, operacja="ksef_pull_kwarantanna", encja="faktura_zakupu",
                                sciezka=sciezka_xml, bajty=xml_bytes,
                                dane_po={"nr_ksef": nr_ksef, "sciezka_xml": str(sciezka_xml), "bledy": bledy_xsd},
                            )

                    if status_xsd == "ok":
                        wynik.nowe.append(nr_ksef)
                    else:
                        wynik.kwarantanna.append(nr_ksef)

                if not strona.get("hasMore"):
                    break
                page += 1

            # HWM z KSeF opisuje stan całego systemu, nie ten jeden przedział. Punkt
            # ciągłości nie może wybiegać poza okno, którego faktury naprawdę przeszły:
            # gdy kolejne okno padnie, następny pull startuje od tego punktu i nie może
            # pominąć faktur z przerwy.
            nowy_punkt = okno_do
            if hwm_okna:
                hwm = datetime.fromisoformat(hwm_okna)
                if hwm.tzinfo is None:
                    hwm = hwm.replace(tzinfo=timezone.utc)
                nowy_punkt = min(hwm, okno_do)
            if najwczesniejsza_wstrzymana is not None:
                nowy_punkt = min(nowy_punkt, najwczesniejsza_wstrzymana)
            if przesuwa_punkt:
                _zapisz_stan(conn, srodowisko, nowy_punkt)

        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn, operacja="ksef_pull_koniec", encja="ksef_pull",
                sciezka=sciezka_csv(cfg), bajty=csv_faktur_zakupu(cfg, conn),
                dane_po={
                    "srodowisko": srodowisko,
                    "nowe": len(wynik.nowe),
                    "kwarantanna": len(wynik.kwarantanna),
                    "juz_znane_pominiete": wynik.juz_znane_pominiete,
                    "nieznany_rodzaj": len(wynik.nieznany_rodzaj),
                    "skrot_niezgodny": len(wynik.skrot_niezgodny),
                    "naprawione": len(wynik.naprawione),
                    "naprawa_bledy": len(wynik.naprawa_bledy),
                },
            )
    finally:
        if wlasny_klient:
            http.close()

    return wynik
