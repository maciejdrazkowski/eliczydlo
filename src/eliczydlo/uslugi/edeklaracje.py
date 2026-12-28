"""Wysyłka dokumentu do bramki e-Deklaracji i zapis wyniku (
ścieżka C). Wołają ją `edeklaracje wyslij` i `edeklaracje status`; okno i
strona (ścieżka F) mają wołać te same funkcje.

Wejście to bajty/plik XML zeznania (generator PIT-36L to osobna ścieżka):
ten moduł niczego nie generuje i nie liczy.

## Wysyłka testowa nie jest złożeniem

Tabela `zlozenie` i widok `v_zlozenie` nie mają kolumny środowiska, więc
każdy wiersz oznacza złożenie w urzędzie (migracja 0042: dowodem złożenia
jest tylko wysyłka produkcyjna). Dlatego wysyłka na bramkę TESTOWĄ zostawia
ślad wyłącznie w dzienniku zdarzeń i w pliku UPO obok XML-a
(`<nazwa>-UPO-test-<numer>.xml`), a wiersz `zlozenie` powstaje tylko dla
środowiska produkcyjnego (`_odnotuj_zlozenie`). O środowisku decyduje
`WynikBramki.srodowisko`, czyli to, dokąd żądanie naprawdę poszło, a nie
argument wołającego. Produkcja jest dziś odmawiana w `edeklaracje.bramka`,
więc ta gałąź jest nieosiągalna z CLI; jest gotowa i przetestowana na
atrapie.

Hash pliku (ścieżka D, migracja 0049): wiersz rejestru niesie SHA-256
bajtów, które `wyslij_zeznanie` wczytał i wysłał (ten sam skrót idzie do
dziennika), a nie skrót pliku czytanego z dysku po odpytywaniu o UPO:
w tym czasie plik mógłby zostać nadpisany albo przemianowany. Hash
dotyczy pliku bez `DaneAutoryzujace`, które bramka dostaje dołożone w
pamięci.

## Dane autoryzujące

NIP, imię, nazwisko i data urodzenia pochodzą z konfiguracji. Kwota
przychodu też, z `[jpk] kwota_przychodu_{rok kwoty}` (ta sama kwota co dla
JPK_V7M; rok kwoty to rok składania minus 2). Wołający może ją podać zamiast
configu, bez wartości domyślnej. Nic z tego nie trafia do dziennika, UPO ani
komunikatów."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

from eliczydlo.bledy import DeklaracjeError, NieprawidloweDaneError, OdpytywanieUPOError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.pliki import zapisz_atomowo
from eliczydlo.core.transakcja import transakcja
from eliczydlo.edeklaracje import bramka
from eliczydlo.edeklaracje.bramka import DaneAutoryzujace, WynikBramki
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "DeklaracjeError",
    "NieprawidloweDaneError",
    "OdpytywanieUPOError",
    "WynikWyslania",
    "dane_autoryzujace_z_konfiguracji",
    "sciezka_upo",
    "sprawdz_status_zeznania",
    "wyslij_zeznanie",
]

KANAL = "edeklaracje"

# Numer referencyjny trafia do nazwy pliku UPO, a przychodzi też z CLI
# (`--numer`): tylko litery i cyfry, żeby nie dało się wyjść z katalogu.
_WZORZEC_REF = re.compile(r"^[0-9A-Za-z]{1,64}$")

#: Odmowa wysyłki, gdy plik na dysku nie ma skrótu z wydruku kontrolnego,
#: który widział właściciel (`oczekiwany_sha256`). To samo zdanie pokazuje
#: strona (409 przed kolejką), worker i okno.
PLIK_ZEZNANIA_ZMIENIONY = (
    "Plik zeznania zmienił się od wygenerowania (inny SHA-256) — nic nie wysłano. "
    "Wygeneruj plik jeszcze raz, sprawdź wydruk kontrolny i wyślij go ponownie."
)


@dataclass(frozen=True)
class WynikWyslania:
    srodowisko: str
    ref_id: str
    status: int
    status_opis: str
    przyjete: bool
    odrzucone: bool
    sciezka_upo: Path | None
    odnotowano_zlozenie: bool
    w_trakcie: bool = False
    upo_niedostepne: bool = False
    blad_zadania: bool = False
    #: Przyczyna, gdy bramka wydała UPO, ale pliku nie udało się zapisać.
    blad_zapisu_upo: str | None = None

    @property
    def stan(self) -> str:
        """Stan wyniku dla CLI, okna i strony, sprawdzany w tej kolejności: `przyjete`,
        `blad_zapisu_upo` (bramka przyjęła, plik UPO nie zapisany), `odrzucone`,
        `blad_zadania` (kod 1xx, nie odrzucenie), `upo_niedostepne` (200 bez UPO),
        `w_trakcie`, a dla reszty kodów (np. 300, 5xx) `nieobslugiwany`. Worker
        wysyła tę właściwość razem z polami, więc strona czyta ją z tego samego słownika."""
        if self.przyjete:
            return "blad_zapisu_upo" if self.blad_zapisu_upo is not None else "przyjete"
        if self.odrzucone:
            return "odrzucone"
        if self.blad_zadania:
            return "blad_zadania"
        if self.upo_niedostepne:
            return "upo_niedostepne"
        if self.w_trakcie:
            return "w_trakcie"
        return "nieobslugiwany"


def dane_autoryzujace_z_konfiguracji(
    cfg: Konfiguracja, kwota_przychodu: str | None, *, rok_skladania: int
) -> DaneAutoryzujace:
    """NIP firmy (zeznanie PIT-36L ma w `Podmiot1` NIP), imię, nazwisko i
    data urodzenia z `[podatnik]`. Kwota od wołającego, a gdy jej nie poda
    (`None`), z `[jpk] kwota_przychodu_{rok kwoty}` (rok kwoty to rok składania
    minus 2). Brak klucza albo pustej wartości to `KonfiguracjaError` z nazwą
    tego klucza, nigdy wartość domyślna."""
    if kwota_przychodu is None:
        kwota_przychodu = cfg.kwota_przychodu_za_rok(bramka.rok_kwoty_autoryzujacej(rok_skladania))
    try:
        kwota = Decimal(kwota_przychodu.strip().replace(",", "."))
    except InvalidOperation:
        raise NieprawidloweDaneError(
            "Pole Kwota musi być liczbą (np. 0 albo 123.50).", kod="edeklaracje.dane_autoryzujace"
        ) from None
    # Parser TOML daje `date` dla daty niecytowanej i `str` dla zacytowanej
    # (ten sam wzorzec co w `jpk/st.py`); obie formy są w użyciu.
    urodzony: object = cfg.podatnik_data_urodzenia
    if isinstance(urodzony, str):
        try:
            urodzony = date.fromisoformat(urodzony)
        except ValueError:
            raise NieprawidloweDaneError(
                "Pole DataUrodzenia w config.toml [podatnik] musi mieć postać RRRR-MM-DD.", kod="edeklaracje.dane_autoryzujace"
            ) from None
    if not isinstance(urodzony, date):
        raise NieprawidloweDaneError("Pole DataUrodzenia w config.toml [podatnik] jest niepoprawne.", kod="edeklaracje.dane_autoryzujace")
    return DaneAutoryzujace(
        typ_identyfikatora="NIP",
        identyfikator=cfg.firma_nip,
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=urodzony,
        kwota=kwota,
    )


def sciezka_upo(sciezka_xml: Path, srodowisko: str, ref_id: str) -> Path:
    """UPO leży obok XML-a. Środowisko jest w nazwie, żeby UPO testowe nigdy
    nie wyglądało na produkcyjne, a numer referencyjny, żeby UPO kolejnej
    wysyłki tego samego pliku nie nadpisało poprzedniego."""
    if not _WZORZEC_REF.match(ref_id):
        raise DeklaracjeError(
            "Numer referencyjny może mieć tylko litery i cyfry (do 64 znaków).", kod="edeklaracje.bramka"
        )
    return sciezka_xml.with_name(f"{sciezka_xml.stem}-UPO-{srodowisko}-{ref_id}.xml")


def _wczytaj(sciezka_xml: Path) -> bytes:
    try:
        return sciezka_xml.read_bytes()
    except OSError:
        raise DeklaracjeError(
            f"Nie można odczytać pliku zeznania: {sciezka_xml}.", kod="edeklaracje.bramka"
        ) from None


def _dziennik(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    nazwa: str,
    dane: dict[str, object],
) -> None:
    """Jedno zdarzenie w osobnej transakcji (numer referencyjny ma przeżyć
    awarię w trakcie pollingu). `dane` nie zawiera danych autoryzujących."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(conn, nazwa, "edeklaracje_wysylka", dane_po=dane)


def _zapisz_wynik(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wynik: WynikBramki,
    ref_id: str,
    sciezka_xml: Path,
) -> WynikWyslania:
    """Plik UPO jest zapisywany PRZED zdarzeniem w dzienniku, żeby dziennik
    podawał ścieżkę tylko pliku, który istnieje. Błąd zapisu (`OSError`) nie
    gubi wyniku: zdarzenie i wiersz `zlozenie` (prod) powstają bez ścieżki,
    z przyczyną w `blad_zapisu_upo`; UPO można pobrać ponownie `status`.

    Zdarzenie `edeklaracje_wynik` i rejestr złożeń idą w jednej transakcji:
    przerwanie między nimi nie zostawia jednego bez drugiego."""
    srodowisko = wynik.srodowisko
    docelowa: Path | None = None
    blad_zapisu: str | None = None
    if wynik.przyjete and wynik.upo_xml is not None:
        docelowa = sciezka_upo(sciezka_xml, srodowisko, ref_id)
        try:
            docelowa.parent.mkdir(parents=True, exist_ok=True)
            zapisz_atomowo(docelowa, wynik.upo_xml)
        except OSError as blad:
            blad_zapisu = f"{type(blad).__name__}: {blad.strerror or blad}"
            docelowa = None

    odnotowano = False
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            "edeklaracje_wynik",
            "edeklaracje_wysylka",
            dane_po={
                "srodowisko": srodowisko,
                "adres": wynik.adres,
                "ref_id": ref_id,
                "status": wynik.status,
                "status_opis": wynik.status_opis,
                "przyjete": wynik.przyjete,
                "sciezka_upo": str(docelowa) if docelowa else None,
                "blad_zapisu_upo": blad_zapisu,
            },
        )
        if srodowisko == "prod":
            odnotowano = _rejestr_zlozenia(
                conn, kontekst, wynik=wynik, ref_id=ref_id, sciezka_upo=docelowa
            )

    return WynikWyslania(
        srodowisko=srodowisko,
        ref_id=ref_id,
        status=wynik.status,
        status_opis=wynik.status_opis,
        przyjete=wynik.przyjete,
        odrzucone=wynik.odrzucone,
        sciezka_upo=docelowa,
        odnotowano_zlozenie=odnotowano,
        w_trakcie=wynik.w_trakcie,
        upo_niedostepne=wynik.upo_niedostepne,
        blad_zadania=wynik.blad_zadania,
        blad_zapisu_upo=blad_zapisu,
    )


def _rejestr_zlozenia(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wynik: WynikBramki,
    ref_id: str,
    sciezka_upo: Path | None,
) -> bool:
    """Wiersz `zlozenie` dla produkcji. Brakujący dopisuje z danych wysyłki w dzienniku
    (rodzaj, okres, skrót i chwila złożenia z wysyłki, nie z tej chwili); istniejący zmienia
    status, ale tylko na `przyjete` albo `odrzucone`. Zwraca, czy wiersz powstał albo zmienił stan."""
    wiersz = conn.execute(
        "SELECT id, status, sciezka_potwierdzenia FROM zlozenie WHERE kanal = ? AND identyfikator = ?",
        (KANAL, ref_id),
    ).fetchone()
    if wiersz is None:
        wysylka = _dane_wysylki(conn, ref_id)
        if wysylka is None:
            return False
        _odnotuj_zlozenie(
            conn,
            kontekst,
            wynik=wynik,
            ref_id=ref_id,
            sciezka_upo=sciezka_upo,
            sha256_pliku=wysylka["sha256_pliku"],
            rodzaj=wysylka["rodzaj"],
            okres=wysylka["okres"],
            teraz=datetime.strptime(wysylka["zlozono"], "%Y-%m-%d %H:%M"),
        )
        return True
    zmieniono = False
    nowy = "przyjete" if wynik.przyjete else "odrzucone" if wynik.odrzucone else None
    if nowy is not None and nowy != wiersz[1]:
        uslugi_zlozenia.zmien_status(conn, kontekst=kontekst, id_wpisu=wiersz[0], status=nowy)
        zmieniono = True
    # Pusta ścieżka potwierdzenia dostaje UPO z tego wyniku; istniejącej ścieżki nie rusza.
    if sciezka_upo is not None and not wiersz[2]:
        uslugi_zlozenia.uzupelnij_sciezke_potwierdzenia(
            conn, kontekst=kontekst, id_wpisu=wiersz[0], sciezka=str(sciezka_upo)
        )
        zmieniono = True
    return zmieniono


def _dane_wysylki(conn: sqlite3.Connection, ref_id: str) -> dict[str, str | None] | None:
    """Dane wysyłki z dziennika dla numeru referencyjnego: zdarzenie `edeklaracje_numer_referencyjny`
    i `edeklaracje_wysylka_rozpoczeta` z tej samej operacji (ten sam `command_id`). Brak któregokolwiek
    albo któregoś pola (zdarzenia sprzed `zlozono`) oznacza brak danych do rejestru."""
    numer = conn.execute(
        "SELECT command_id FROM dziennik_zdarzen "
        "WHERE operacja = 'edeklaracje_numer_referencyjny' AND json_extract(dane_po, '$.ref_id') = ? "
        "ORDER BY id DESC LIMIT 1",
        (ref_id,),
    ).fetchone()
    if numer is None or numer[0] is None:
        return None
    wysylka = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'edeklaracje_wysylka_rozpoczeta' AND command_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (numer[0],),
    ).fetchone()
    if wysylka is None:
        return None
    dane = json.loads(wysylka[0])
    if not all(klucz in dane for klucz in ("rodzaj", "okres", "sha256_pliku", "zlozono")):
        return None
    return dane


def _odnotuj_zlozenie(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wynik: WynikBramki,
    ref_id: str,
    sciezka_upo: Path | None,
    sha256_pliku: str | None,
    rodzaj: str,
    okres: str | None,
    teraz: datetime,
) -> None:
    """Wiersz `zlozenie` (kanał `edeklaracje`, źródło `program`). Wołana
    wyłącznie dla środowiska produkcyjnego: patrz docstring modułu. Wynik
    z innego środowiska to błąd programu, nie złożenie."""
    if wynik.srodowisko != "prod":
        raise DeklaracjeError(
            f"Wynik ze środowiska '{wynik.srodowisko}' ({wynik.adres}) nie jest "
            "złożeniem; wiersz rejestru złożeń nie powstanie.", kod="edeklaracje.bramka"
        )
    if wynik.przyjete:
        status, uwagi = "przyjete", None
    elif wynik.odrzucone:
        status, uwagi = "odrzucone", f"status {wynik.status}: {wynik.status_opis}"
    else:
        status, uwagi = "wyslane", f"status {wynik.status}: {wynik.status_opis}"
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal=KANAL,
        rodzaj=rodzaj,
        zlozono=teraz.strftime("%Y-%m-%d %H:%M"),
        status=status,
        zrodlo="program",
        okres=okres,
        identyfikator=ref_id,
        sciezka_potwierdzenia=str(sciezka_upo) if sciezka_upo else None,
        uwagi=uwagi,
        sha256_pliku=sha256_pliku,
    )


def wyslij_zeznanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_xml: Path,
    *,
    kontekst: Kontekst,
    kwota_przychodu: str | None = None,
    srodowisko: str = "test",
    rodzaj: str = "PIT-36L",
    okres: str | None = None,
    teraz: datetime | None = None,
    client: httpx.Client | None = None,
    spij: Callable[[float], None] | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikWyslania:
    """Wysyła plik XML zeznania (`sendUnsignDocument` z danymi
    autoryzującymi) i odbiera UPO. Odmowa środowiska i walidacja danych
    idą PRZED jakimkolwiek zapisem i połączeniem.

    `oczekiwany_sha256` to skrót pliku z wydruku kontrolnego: bajty pliku
    są czytane raz, skrót liczony z nich i wysyłane są te same bajty, więc
    plik nadpisany między sprawdzeniem a wysyłką nie przejdzie. Inny skrót
    to odmowa `edeklaracje.bramka` (stała `PLIK_ZEZNANIA_ZMIENIONY`) przed zapisem
    i połączeniem.

    Wysyłka leży poza transakcją (nie da się jej wycofać): przed nią
    zdarzenie `edeklaracje_wysylka_rozpoczeta`, zaraz po odpowiedzi
    `edeklaracje_numer_referencyjny`, na końcu `edeklaracje_wynik`.
    Nierozstrzygnięte (3xx po wyczerpaniu prób) zostawia numer
    referencyjny w dzienniku; stan sprawdza `sprawdz_status_zeznania`.
    Awaria odpytywania po przyjęciu dokumentu zostawia zdarzenie
    `edeklaracje_odpytywanie_przerwane` z numerem i podnosi
    `OdpytywanieUPOError` (numer w `ref_id`)."""
    bramka.sprawdz_czy_wolno_wyslac(srodowisko)
    if srodowisko == "prod" and okres is None:
        raise DeklaracjeError(
            "Złożenie produkcyjne wymaga okresu (rok zeznania) do rejestru złożeń.", kod="edeklaracje.bramka"
        )
    teraz = teraz or datetime.now()
    xml = _wczytaj(sciezka_xml)
    sha256_pliku = hashlib.sha256(xml).hexdigest()
    if oczekiwany_sha256 is not None and sha256_pliku != oczekiwany_sha256.lower():
        raise DeklaracjeError(PLIK_ZEZNANIA_ZMIENIONY, kod="edeklaracje.bramka")
    dane = dane_autoryzujace_z_konfiguracji(cfg, kwota_przychodu, rok_skladania=teraz.year)
    # Walidacja dokumentu i danych przed zapisem czegokolwiek.
    bramka.dolacz_dane_autoryzujace(xml, dane)

    _dziennik(
        conn,
        kontekst,
        "edeklaracje_wysylka_rozpoczeta",
        {
            "srodowisko": srodowisko,
            "rodzaj": rodzaj,
            "okres": okres,
            "plik": str(sciezka_xml),
            "sha256_pliku": sha256_pliku,
            "zlozono": teraz.strftime("%Y-%m-%d %H:%M"),
        },
    )

    def zapisz_numer(odpowiedz: WynikBramki) -> None:
        _dziennik(
            conn,
            kontekst,
            "edeklaracje_numer_referencyjny",
            {
                "srodowisko": srodowisko,
                "ref_id": odpowiedz.ref_id,
                "status": odpowiedz.status,
            },
        )

    try:
        wynik = bramka.wyslij(
            xml,
            dane,
            srodowisko=srodowisko,
            client=client,
            przy_numerze=zapisz_numer,
            # `time.sleep` brany w chwili wywołania, nie definicji (testy CLI
            # podmieniają go, żeby nie czekać).
            spij=spij or time.sleep,
        )
    except OdpytywanieUPOError as blad:
        _dziennik(
            conn,
            kontekst,
            "edeklaracje_odpytywanie_przerwane",
            {"srodowisko": blad.srodowisko, "ref_id": blad.ref_id, "przyczyna": blad.przyczyna},
        )
        raise
    assert wynik.ref_id is not None
    return _zapisz_wynik(
        conn,
        kontekst,
        wynik=wynik,
        ref_id=wynik.ref_id,
        sciezka_xml=sciezka_xml,
    )


def sprawdz_status_zeznania(
    conn: sqlite3.Connection,
    ref_id: str,
    sciezka_xml: Path,
    *,
    kontekst: Kontekst,
    srodowisko: str = "test",
    rodzaj: str = "PIT-36L",
    okres: str | None = None,
    teraz: datetime | None = None,
    client: httpx.Client | None = None,
) -> WynikWyslania:
    """Jedno `requestUPO` dla numeru z wcześniejszej wysyłki; zapisuje UPO
    obok `sciezka_xml`, gdy bramka je już wydała. Dla produkcji uzupełnia
    brakujący wiersz `zlozenie` z danych wysyłki w dzienniku albo zmienia
    jego status na `przyjete` / `odrzucone`; wiersz z tą samą wartością się
    nie dubluje. `rodzaj` i `teraz` nie wpływają na wiersz."""
    bramka.sprawdz_czy_wolno_wyslac(srodowisko)
    if srodowisko == "prod" and okres is None:
        raise DeklaracjeError(
            "Złożenie produkcyjne wymaga okresu (rok zeznania) do rejestru złożeń.", kod="edeklaracje.bramka"
        )
    sciezka_upo(sciezka_xml, srodowisko, ref_id)  # walidacja numeru przed siecią
    wynik = bramka.sprawdz_status(ref_id, srodowisko=srodowisko, client=client)
    return _zapisz_wynik(
        conn,
        kontekst,
        wynik=wynik,
        ref_id=ref_id,
        sciezka_xml=sciezka_xml,
    )
