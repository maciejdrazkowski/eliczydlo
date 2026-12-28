"""Rejestracja dokumentu i wykrywanie duplikatów.

Jedyne wejście do agregatu dokumentu dla CLI, GUI i pobierania z KSeF.
Tu mieszkają trzy rzeczy, których warstwa domenowa nie ma prawa robić:
czytanie pliku z dysku, transakcja i DECYZJA — przyjąć, odmówić czy
przyjąć z ostrzeżeniem.

Rozdział twardej odmowy od ostrzeżenia jest sednem tego modułu:

* te same bajty albo ten sam numer KSeF to duplikat pewny — program
  odmawia i pokazuje, kiedy ten dokument już wszedł,
* ten sam numer faktury od tego samego kontrahenta to duplikat
  PRAWDOPODOBNY — PDF z maila i XML z KSeF mają inne bajty i tylko jeden
  z nich ma numer KSeF. Odmowa kasowałaby dokumenty, które trzeba
  przyjąć (skan załącznika, korekta o tym samym numerze u kontrahenta,
  który numeruje po swojemu), więc program przyjmuje i ostrzega.

## Rozstrzygnięcia możliwych duplikatów (`porownaj_duplikat`/
## `oznacz_duplikat`/`oznacz_nie_duplikat`, migracja 0030)

`mozliwe_duplikaty_okresu` niżej wykrywa PARY dokumentów — kandydatów
do obejrzenia. Blokada zamknięcia miesiąca (`uslugi.rozliczenie`) jest
OBCHODZALNA, ale bez trwałego zapisu werdyktu wracałaby przy każdym
sprawdzeniu, aż użytkownik nauczyłby się klikać przez nią bez czytania —
i przepuściłby duplikat prawdziwy. Trzy funkcje niżej to zamykają:

* `porownaj_duplikat` — czysty odczyt, pokazuje KTÓRE pola dwóch
  dokumentów się zgadzają, a które różnią. Wykrywacz mówi „podobne",
  człowiek potrzebuje wiedzieć w czym.
* `oznacz_duplikat`/`oznacz_nie_duplikat` — zapisują werdykt do NOWEJ
  tabeli `rozstrzygniecie_duplikatu`, kluczowanej PARĄ dokumentów
  (`dokument_a_id`, `dokument_b_id`), nie pojedynczym dokumentem: jeden
  dokument bywa kandydatem w kilku niezależnych parach naraz
  (`itertools.combinations` w `mozliwe_duplikaty_okresu` — trzy
  dokumenty o tym samym numerze i kontrahencie dają TRZY pary), a
  odrzucenie jednej pary jako „nie duplikat" nie ma prawa po cichu
  zamknąć innej. Żadna z nich NIE dotyka wiersza `dokument` — dokument,
  na który powołuje się wpis w KPiR, ma zostać nietknięty (ekran
  Kontrola nie kasuje dokumentu uznanego za duplikat)."""

from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import combinations
from pathlib import Path

from eliczydlo.bledy import DokumentyError, DuplikatDokumentuError, NieprawidloweDaneError

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import sprzataj_po_wycofaniu, transakcja
from eliczydlo.dokumenty import model
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksef.numer import WZOR_NUMERU_KSEF
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikRejestracji:
    dokument_id: int
    #: Zdania do pokazania człowiekowi. Puste nie znaczy „na pewno nie
    #: duplikat" — znaczy „nic podejrzanego nie widać".
    ostrzezenia: tuple[str, ...]


def _opis(dokument: Dokument) -> str:
    czesci = [f"#{dokument.id}", dokument.rodzaj]
    if dokument.numer_dokumentu:
        czesci.append(dokument.numer_dokumentu)
    if dokument.nr_ksef:
        czesci.append(f"KSeF {dokument.nr_ksef}")
    czesci.append(f"dodany {dokument.dodano_ts[:10]}")
    if dokument.zaksiegowany:
        czesci.append(f"zaksięgowany jako {dokument.encja_typ} #{dokument.encja_id}")
    else:
        czesci.append("NIEZAKSIĘGOWANY")
    return ", ".join(czesci)


def _sprawdz_zapis_daty(data: str) -> None:
    """Data dokumentu ma zapis RRRR-MM-DD i istnieje w kalendarzu. Inny zapis
    wypada z dopasowania okresu (`data[:7]`), więc dokument znika z kontroli."""
    if not _ZAPIS_DATY.fullmatch(data):
        raise ValueError(f"Data dokumentu {data!r} nie ma zapisu RRRR-MM-DD.")
    try:
        date.fromisoformat(data)
    except ValueError as blad:
        raise ValueError(f"Data dokumentu {data!r} nie istnieje w kalendarzu.") from blad


def _nip_w_zapisie(nip: str | None) -> str | None:
    """NIP bez spacji, myślników, kropek i przedrostka PL, ta sama postać co klucz konta rozrachunku (`ksiegi.rozrachunki._klucz_kontrahenta`). Ten sam kontrahent z KSeF
    (same cyfry) i z maila (z myślnikami) ma wpaść do jednego porównania duplikatu."""
    if nip is None:
        return None
    czysty = re.sub(r"[^0-9A-Z]", "", nip.upper())
    if czysty.startswith("PL"):
        czysty = czysty[2:]
    return czysty or None


def _numer_w_zapisie(numer: str | None) -> str | None:
    """Numer dokumentu bez białych znaków na brzegach. Spacja na końcu z maila ("FV 12/2026 ") nie może
    odróżniać kopii od oryginału przy wykrywaniu duplikatów."""
    if numer is None:
        return None
    return numer.strip() or None


def zarejestruj_plik(
    conn: sqlite3.Connection,
    sciezka: Path,
    *,
    rodzaj: str,
    kontekst: Kontekst,
    zrodlo: str = "recznie",
    numer_dokumentu: str | None = None,
    nr_ksef: str | None = None,
    kontrahent_nip: str | None = None,
    data_dokumentu: str | None = None,
    kwota_brutto: Decimal | str | None = None,
    poprzednia_wersja_id: int | None = None,
    encja_typ: str | None = None,
    encja_id: int | None = None,
) -> WynikRejestracji:
    """Wpisuje plik do rejestru dokumentów albo odmawia, bo już tam jest.

    Plik NIE jest kopiowany ani przenoszony — rejestr wskazuje na to, co
    leży na dysku. Przenoszenie oryginału przy okazji rejestracji byłoby
    operacją, której nikt nie zamawiał, na jedynym egzemplarzu dowodu
    księgowego."""
    if not sciezka.is_file():
        raise FileNotFoundError(f"Nie ma pliku {sciezka}")
    if data_dokumentu is not None:
        _sprawdz_zapis_daty(data_dokumentu)
    if kwota_brutto is not None and not isinstance(kwota_brutto, Decimal):
        kwota_brutto = parsuj_kwote(kwota_brutto)
    kontrahent_nip = _nip_w_zapisie(kontrahent_nip)
    numer_dokumentu = _numer_w_zapisie(numer_dokumentu)
    # Ręczny numer KSeF trafia do KPiR i do JPK; zły wzorzec odmawia przed zapisem, bez zgadywania.
    if nr_ksef is not None and not WZOR_NUMERU_KSEF.fullmatch(nr_ksef):
        raise DokumentyError(
            f"„{nr_ksef}” nie jest numerem KSeF. Numer ma postać NIP-RRRRMMDD-XXXXXX-XXXXXX-XX; "
            "bez poprawnego numeru zostaw --nr-ksef pusty.",
            kod="dokumenty.nr_ksef",
        )

    bajty = sciezka.read_bytes()
    hash_pliku = model.skrot(bajty)

    with operacja(conn, kontekst):
        istniejacy = model.po_hashu(conn, hash_pliku)
        if istniejacy is not None:
            raise DuplikatDokumentuError(
                "Ten sam plik (co do bajtu) już jest w rejestrze: "
                f"{_opis(istniejacy)}.",
                istniejacy,)
        if nr_ksef:
            po_numerze = model.po_nr_ksef(conn, nr_ksef)
            if po_numerze is not None:
                raise DuplikatDokumentuError(
                    f"Dokument o numerze KSeF {nr_ksef} już jest w rejestrze: "
                    f"{_opis(po_numerze)}.",
                    po_numerze,)

        kandydaci = [
            d
            for d in model.podobne(conn, kontrahent_nip, numer_dokumentu)
            if d.id != poprzednia_wersja_id
        ]
        ostrzezenia = tuple(
            "MOŻLIWY DUPLIKAT: ten sam numer od tego samego kontrahenta — "
            f"{_opis(d)}. Sprawdź, zanim zaksięgujesz drugi raz."
            for d in kandydaci
        )

        wersja = 1
        if poprzednia_wersja_id is not None:
            poprzedni = model.po_id(conn, poprzednia_wersja_id)
            if poprzedni is None:
                raise ValueError(
                    f"Nie ma dokumentu #{poprzednia_wersja_id}, "
                    "który miałby być poprzednią wersją."
                )
            wersja = poprzedni.wersja + 1

        with transakcja(conn):
            dokument_id = model.zapisz_dokument(
                conn,
                rodzaj=rodzaj,
                sciezka=str(sciezka.resolve()),
                zrodlo=zrodlo,
                numer_dokumentu=numer_dokumentu,
                nr_ksef=nr_ksef,
                kontrahent_nip=kontrahent_nip,
                data_dokumentu=data_dokumentu,
                kwota_brutto=None if kwota_brutto is None else str(kwota_brutto),
                hash_sha256=hash_pliku,
                rozmiar_bajtow=len(bajty),
                wersja=wersja,
                poprzednia_wersja_id=poprzednia_wersja_id,
                encja_typ=encja_typ,
                encja_id=encja_id,
            )
            dziennik.zapisz(
                conn,
                operacja="dokument_zarejestrowany",
                encja="dokument",
                dane_po={
                    "dokument_id": dokument_id,
                    "rodzaj": rodzaj,
                    "hash_sha256": hash_pliku,
                    "wersja": wersja,
                    "ostrzezenia": list(ostrzezenia),
                },
            )

    return WynikRejestracji(dokument_id=dokument_id, ostrzezenia=ostrzezenia)


def zarejestruj_kopie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka: Path,
    *,
    rodzaj: str,
    kontekst: Kontekst,
    numer_dokumentu: str | None = None,
    data_dokumentu: str | None = None,
) -> WynikRejestracji:
    """Kopiuje plik do `cfg.katalog_zalacznikow` i rejestruje KOPIĘ przez
    `zarejestruj_plik`.

    Inaczej niż `zarejestruj_plik`, który wskazuje oryginał tam, gdzie
    leży: potwierdzenie przelewu albo skan polisy przychodzi zwykle z
    katalogu pobranych plików, który nie przetrwa porządków ani nie
    wchodzi do kopii zapasowej. Oryginał zostaje nietknięty.

    Nazwa kopii zaczyna się od 16 znaków SHA-256 treści, więc ten sam
    plik przyjęty drugi raz trafia pod tę samą nazwę i kończy się odmową
    duplikatu z `zarejestruj_plik`, a nie drugą kopią. Kopia zrobiona w
    tej operacji znika, gdy transakcja zostanie wycofana (odmowa
    duplikatu, błąd zapisu wiersza, który ją wskazuje) — w `dane/` nie
    zostaje plik, na który nic nie wskazuje.

    Duplikat sprawdza się PRZED kopiowaniem: plik, który już jest w
    rejestrze, nie ląduje na dysku drugi raz nawet na chwilę, a gdy pliku
    wskazanego przez tamten wiersz na dysku brak, odmowa mówi to wprost
    ."""
    if not sciezka.is_file():
        raise FileNotFoundError(f"Nie ma pliku {sciezka}")
    bajty = sciezka.read_bytes()
    katalog = cfg.katalog_zalacznikow
    cel = katalog / f"{hashlib.sha256(bajty).hexdigest()[:16]}-{sciezka.name}"

    with operacja(conn, kontekst), transakcja(conn):
        istniejacy = model.po_hashu(conn, model.skrot(bajty))
        if istniejacy is not None:
            komunikat = (
                "Ten sam plik (co do bajtu) już jest w rejestrze: "
                f"{_opis(istniejacy)}."
            )
            if not Path(istniejacy.sciezka).is_file():
                komunikat += (
                    f" Pliku tego dokumentu nie ma na dysku ({istniejacy.sciezka}) — "
                    f"skopiuj {sciezka} pod tę ścieżkę albo przywróć go z kopii "
                    "zapasowej; nowej kopii nie zrobiono."
                )
            raise DuplikatDokumentuError(komunikat, istniejacy)
        if cel.exists():
            if cel.read_bytes() != bajty:
                raise DokumentyError(
                    f"W {katalog} leży już inny plik pod nazwą {cel.name} — "
                    "kopia wstrzymana, nic nie zapisano.", kod="dokumenty.kolizja_nazwy_kopii")
        else:
            katalog.mkdir(parents=True, exist_ok=True)
            tymczasowy = cel.with_name(cel.name + ".tmp")
            # Sprzątanie zarejestrowane PRZED zapisem: błąd `write_bytes`
            # albo `replace` (pełny dysk, plik zablokowany przez inny
            # program) nie zostawia `.tmp` w `dane/zalaczniki/` (pkt 9).
            def _posprzataj() -> None:
                tymczasowy.unlink(missing_ok=True)
                cel.unlink(missing_ok=True)

            sprzataj_po_wycofaniu(conn, _posprzataj)
            tymczasowy.write_bytes(bajty)
            tymczasowy.replace(cel)
        return zarejestruj_plik(
            conn,
            cel,
            rodzaj=rodzaj,
            kontekst=kontekst,
            numer_dokumentu=numer_dokumentu,
            data_dokumentu=data_dokumentu,
        )


@dataclass(frozen=True)
class WynikKopiiWpisu:
    dokument_id: int
    ostrzezenia: tuple[str, ...]
    #: `True` — plik już był w rejestrze jako dokument niczego niewskazany
    #: i ten wiersz został użyty ponownie, bez nowej kopii.
    ponownie_uzyty: bool


_NAZWY_WSKAZAN = {"wplata": "wpłaty", "umowa": "umowy"}


def kopia_dla_wpisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka: Path,
    *,
    kontekst: Kontekst,
    numer_dokumentu: str | None = None,
    data_dokumentu: str | None = None,
) -> WynikKopiiWpisu:
    """Plik dla wiersza `wplata` albo `umowa` (rodzaj `inny`): nowa kopia
    przez `zarejestruj_kopie` albo — gdy te same bajty już są w rejestrze
    — ponowne użycie tamtego wiersza, ale TYLKO gdy jest to jednoznaczne
:

    * dokument ma rodzaj `inny` i nie jest powiązany z żadną encją,
    * nie wskazuje go żaden istniejący wiersz `wplata` ani `umowa`,
    * jego plik leży na dysku.

    Typowy przypadek: wpłata usunięta i wpisana od nowa z tym samym
    potwierdzeniem. Gdy plik wskazuje inna wpłata albo umowa, odmowa
    podaje jej numer — jedno potwierdzenie nie przypina się po cichu do
    drugiego wpisu. Każdy inny duplikat to odmowa z `zarejestruj_kopie`
    bez zmian. Powiązanie dokumentu z nowym wierszem robi wołający, gdy
    zna jego `id`."""
    try:
        wynik = zarejestruj_kopie(
            cfg,
            conn,
            sciezka,
            rodzaj="inny",
            kontekst=kontekst,
            numer_dokumentu=numer_dokumentu,
            data_dokumentu=data_dokumentu,
        )
    except DuplikatDokumentuError as e:
        istniejacy = e.istniejacy
        wskazania = model.wskazania_wpisow(conn, istniejacy.id)
        if wskazania:
            opisy = ", ".join(f"{_NAZWY_WSKAZAN[t]} nr {i}" for t, i in wskazania)
            raise DuplikatDokumentuError(
                f"Ten plik jest już w rejestrze jako dokument #{istniejacy.id} i "
                f"wskazuje go wpis: {opisy}. Jeden plik przypina się do jednego "
                "wpisu — usuń tamten wpis albo dołącz inny plik.",
                istniejacy,) from e
        if (
            istniejacy.rodzaj != "inny"
            or istniejacy.encja_typ is not None
            or not Path(istniejacy.sciezka).is_file()
        ):
            raise
        ostrzezenie = (
            f"Plik już był w rejestrze jako dokument #{istniejacy.id} "
            f"({istniejacy.sciezka}), niczym niewskazany — użyto tego wpisu, "
            "nowej kopii nie zrobiono."
        )
        # Kopie z `zarejestruj_kopie` też mają źródło `recznie`, ale ich
        # plik nazywa się `<16 znaków SHA-256 (hex) treści>-<nazwa>`;
        # dokument dodany ręcznie (`dokumenty dodaj`) wskazuje plik w
        # miejscu, więc mógł powstać w innym celu niż ten wpis — program go
        # przypina, ale mówi o tym. Rozpoznanie po nazwie, nie po katalogu:
        # kopia zrobiona przed zmianą `katalog_zalacznikow` nie jest
        # „ręczna”, a plik dodany ręcznie z wnętrza katalogu załączników
        # jest.
        plik_dokumentu = Path(istniejacy.sciezka)
        # `hash_sha256` to skrót base64 (jak w KSeF), nazwa kopii niesie 16
        # znaków hex tego samego skrótu — bez ponownego czytania pliku.
        try:
            hex_skrotu = base64.b64decode(istniejacy.hash_sha256 or "").hex()
        except ValueError:
            hex_skrotu = ""
        nazwa_kopii = f"{hex_skrotu[:16]}-"
        # Pusty skrót (nieczytelny base64) nie pozwala rozpoznać kopii po nazwie:
        # ostrzeżenie idzie zawsze, a nie tylko dla pliku bez prefiksu `-`.
        if istniejacy.zrodlo == "recznie" and (
            not hex_skrotu or not plik_dokumentu.name.startswith(nazwa_kopii)
        ):
            ostrzezenie += (
                f" Dokument #{istniejacy.id} dodano wcześniej ręcznie, nie jako "
                "kopię przy tym wpisie — sprawdź, że to właściwy plik."
            )
        return WynikKopiiWpisu(
            dokument_id=istniejacy.id,
            ostrzezenia=(ostrzezenie,),
            ponownie_uzyty=True,
        )
    return WynikKopiiWpisu(
        dokument_id=wynik.dokument_id,
        ostrzezenia=wynik.ostrzezenia,
        ponownie_uzyty=False,
    )


#: `encja_typ` (`dokumenty.model.EncjaDokumentu`) -> tabela, w której
#: `encja_id` jest kluczem głównym. Sześć wpisów, w tej samej kolejności
#: co CHECK migracji 0047; okno i strona proponują do ręcznego powiązania
#: tylko pierwsze cztery (`_TYPY_WIAZANE_PRZEZ_WPIS` niżej).
#:
#: `'wyciag_bankowy'` NIE ma tabeli o tej nazwie — pozycja wyciągu
#: mieszka w `wyciag_pozycja` (migracja 0007); nazwa `encja_typ` opisuje
#: KATEGORIĘ rzeczy, do której dokument się odnosi, nie nazwę tabeli, i
#: tylko dla tego jednego wpisu to się rozjeżdża.
#:
#: ## Dlaczego to nie jest `FOREIGN KEY` w schemacie 
#:
#: `dokument.encja_typ`/`encja_id` to wskazanie POLIMORFICZNE — jeden i
#: ten sam `encja_id` znaczy inny wiersz zależnie od `encja_typ`
#: obok. SQL (nie tylko SQLite) nie ma składni, która wyrazi JEDEN
#: `FOREIGN KEY` warunkowo wskazujący na różne tabele — `FOREIGN KEY`
#: zawsze wiąże kolumnę z JEDNĄ, z góry ustaloną tabelą. Jedyne dwa
#: sposoby, żeby to jednak dostać na poziomie schematu: (a) cztery
#: osobne, nullowalne kolumny FK (`encja_faktura_sprzedazy_id`, …) z
#: CHECK-iem „dokładnie jedna niepusta" — dokładny wzorzec, którego
#: `wyciag_pozycja.faktura_sprzedazy_id`/`faktura_zakupu_id` już używa
#: dla tego samego problemu w drugą stronę — albo (b) cztery TRIGGER-y
#: RAISE-ujące przy niezgodności, po jednym na `encja_typ`. Oba są
#: migracją schematu, nie sprawdzeniem; w tym repo TRIGGER-y (0019,
#: 0030, …) domykają wyłącznie auto-wypełnienie `entity_id`, nigdy
#: walidację referencyjną — dodanie tu pierwszego złamałoby ten wzorzec
#: bez potrzeby, skoro `powiaz_z_encja` jest JEDYNĄ produkcyjną drogą
#: zapisu do `encja_typ`/`encja_id` (CLI `dokumenty powiaz`,) i
#: sprawdzenie niżej broni jej w całości. Zostaje więc świadomie
#: sprawdzeniem w warstwie usług, jak odmowy `dokumenty.dokument_zaksiegowany`/
#: `dokumenty.data_w_zamknietym_miesiacu` wyżej — nie brakiem decyzji.
_TABELA_ENCJI: dict[str, str] = {
    "faktura_sprzedazy": "faktura_sprzedazy",
    "faktura_zakupu": "faktura_zakupu",
    "wyciag_bankowy": "wyciag_pozycja",
    "srodek_trwaly": "srodek_trwaly",
    # Migracja 0047: kopia potwierdzenia przelewu i skan umowy.
    "wplata": "wplata",
    "umowa": "umowa",
}


#: Typy encji, które wiąże wyłącznie wpis (`zapisz_wplate`, `dodaj_umowe`).
_TYPY_WIAZANE_PRZEZ_WPIS = frozenset({"wplata", "umowa"})

#: Ręczne wiązanie dozwolone tylko z encją tego samego rodzaju dokumentu. Faktura sprzedaży
#: nie zamyka zakupu i odwrotnie: inaczej dokument znika z listy leżących, a blokada
#: zamknięcia miesiąca przestaje go widzieć. Środek trwały nie jest tu ograniczony.
_RODZAJ_DOKUMENTU_DLA_ENCJI: dict[str, str] = {
    "faktura_sprzedazy": "faktura_sprzedazy",
    "faktura_zakupu": "faktura_zakupu",
    "wyciag_bankowy": "wyciag_bankowy",
}


def _encja_istnieje(conn: sqlite3.Connection, *, encja_typ: str, encja_id: int) -> bool:
    tabela = _TABELA_ENCJI.get(encja_typ)
    if tabela is None:
        raise ValueError(
            f"Nieznany encja_typ {encja_typ!r} — dopuszczalne: "
            f"{sorted(_TABELA_ENCJI)}."
        )
    wiersz = conn.execute(f"SELECT 1 FROM {tabela} WHERE id = ?", (encja_id,)).fetchone()
    return wiersz is not None


@dataclass(frozen=True)
class EncjaDoPowiazania:
    """Jedna encja do wyboru w oknie „Powiąż…": id i pola z jej własnej tabeli (numer, kontrahent, data, kwota)."""

    encja_id: int
    numer: str
    kontrahent: str
    data: str
    kwota: Decimal | None
    #: Kod waluty, w jakiej jest `kwota` (ISO, `PLN` dla złotych). `None`, gdy zapytanie waluty nie zna,
    #: np. dla pozycji wyciągu, bo waluta leży na rachunku; wtedy okno i strona pokazują samą liczbę.
    waluta: str | None = None


#: Zapytania listy encji: id, numer, kontrahent, data, kwota, waluta — w tej kolejności, jak `EncjaDoPowiazania`.
_ZAPYTANIA_ENCJI: dict[str, str] = {
    "faktura_sprzedazy": (
        "SELECT id, numer, COALESCE(nabywca_nazwa, ''), COALESCE(data_wystawienia, ''), brutto, waluta "
        "FROM faktura_sprzedazy ORDER BY COALESCE(data_wystawienia, '') DESC, id DESC"
    ),
    "faktura_zakupu": (
        "SELECT id, COALESCE(numer_faktury, 'id ' || id), COALESCE(sprzedawca_nazwa, ''), "
        "data_wystawienia, brutto, waluta FROM faktura_zakupu ORDER BY data_wystawienia DESC, id DESC"
    ),
    "wyciag_bankowy": (
        "SELECT id, 'poz. ' || id, COALESCE(opis, ''), data_waluty, kwota, NULL "
        "FROM wyciag_pozycja ORDER BY data_waluty DESC, id DESC"
    ),
    # Środek trwały nie ma waluty w schemacie: jego wartość początkowa to kwota w złotych (ewidencja KPiR).
    "srodek_trwaly": (
        "SELECT id, nazwa, '', data_przyjecia, wartosc_poczatkowa, 'PLN' "
        "FROM srodek_trwaly ORDER BY data_przyjecia DESC, id DESC"
    ),
}

_LIMIT_ENCJI_DO_POWIAZANIA = 500


@dataclass(frozen=True)
class ListaEncjiDoPowiazania:
    """Odpowiedź na listę encji do wyboru. Niesie rodzaj i typ zapytania, żeby okno mogło odrzucić
    wynik, który wrócił po zmianie rodzaju. `razem` to liczba wszystkich encji tego typu, a `ucieta`
    mówi, że `pozycje` to tylko pierwsze `_LIMIT_ENCJI_DO_POWIAZANIA` z nich."""

    encja_typ: str
    rodzaj_dokumentu: str
    pozycje: tuple[EncjaDoPowiazania, ...]
    razem: int

    @property
    def ucieta(self) -> bool:
        return self.razem > len(self.pozycje)


def encje_do_powiazania(
    conn: sqlite3.Connection, *, rodzaj_dokumentu: str, encja_typ: str
) -> ListaEncjiDoPowiazania:
    """Encje danego typu, które wolno wskazać dla dokumentu rodzaju `rodzaj_dokumentu`: ten sam warunek co
    `powiaz_z_encja`. Typ spoza rodzaju dokumentu daje pustą listę, a nie błąd, bo okno ma wtedy tylko
    wyjaśnić, że nic nie pasuje. Najnowsze najpierw, najwyżej 500 pozycji; `razem` podaje wszystkie."""
    zapytanie = _ZAPYTANIA_ENCJI.get(encja_typ)
    if zapytanie is None:
        raise ValueError(f"Nie wiąże się dokumentu z encją {encja_typ!r} z listy wyboru.")
    rodzaj_encji = _RODZAJ_DOKUMENTU_DLA_ENCJI.get(encja_typ)
    if rodzaj_encji is not None and rodzaj_encji != rodzaj_dokumentu:
        return ListaEncjiDoPowiazania(encja_typ, rodzaj_dokumentu, (), 0)
    razem = int(conn.execute(f"SELECT COUNT(*) FROM ({zapytanie})").fetchone()[0])
    wiersze = conn.execute(f"{zapytanie} LIMIT {_LIMIT_ENCJI_DO_POWIAZANIA}").fetchall()
    pozycje = tuple(
        EncjaDoPowiazania(
            encja_id=int(w[0]),
            numer=str(w[1]),
            kontrahent=str(w[2]),
            data=str(w[3] or ""),
            kwota=None if w[4] is None else Decimal(str(w[4])),
            waluta=None if w[5] is None else str(w[5]),
        )
        for w in wiersze
    )
    return ListaEncjiDoPowiazania(encja_typ, rodzaj_dokumentu, pozycje, razem)


def encje_dla_dokumentu(conn: sqlite3.Connection, dokument_id: int, *, encja_typ: str) -> ListaEncjiDoPowiazania:
    """`encje_do_powiazania` z rodzajem dokumentu odczytanym z rejestru: CLI `dokumenty encje` i strona nie znają
    rodzaju dokumentu, a dokument bez wpisu w rejestrze to odmowa, nie pusta lista."""
    dokument = model.po_id(conn, dokument_id)
    if dokument is None:
        raise ValueError(f"Nie ma dokumentu #{dokument_id} w rejestrze.")
    return encje_do_powiazania(conn, rodzaj_dokumentu=dokument.rodzaj, encja_typ=encja_typ)


@dataclass(frozen=True)
class DokumentPowiazany:
    """Dokument już powiązany z encją: wiersz listy „Powiązane” w oknie i w CLI `dokumenty powiazane`.
    `encja_nazwa` to numer albo nazwa z tabeli encji (pusty, gdy encji już nie ma)."""

    dokument_id: int
    rodzaj: str
    numer: str
    data: str
    encja_typ: str
    encja_id: int
    encja_nazwa: str


#: Wszystkie dokumenty z `encja_typ` ustawionym, z nazwą encji z jej tabeli: jedno zapytanie zamiast osobnego
#: odczytu na każdy typ. Wpłata i umowa są tu też, bo ich odwiązanie ma być odmową, a nie cichym pominięciem.
_ZAPYTANIE_POWIAZANYCH = """
    SELECT d.id, d.rodzaj, COALESCE(d.numer_dokumentu, ''), COALESCE(d.data_dokumentu, ''),
           d.encja_typ, d.encja_id,
           CASE d.encja_typ
               WHEN 'faktura_sprzedazy' THEN
                   (SELECT COALESCE(f.numer, '') FROM faktura_sprzedazy f WHERE f.id = d.encja_id)
               WHEN 'faktura_zakupu' THEN
                   (SELECT COALESCE(f.numer_faktury, '') FROM faktura_zakupu f WHERE f.id = d.encja_id)
               WHEN 'wyciag_bankowy' THEN
                   (SELECT 'poz. ' || p.id FROM wyciag_pozycja p WHERE p.id = d.encja_id)
               WHEN 'srodek_trwaly' THEN
                   (SELECT COALESCE(s.nazwa, '') FROM srodek_trwaly s WHERE s.id = d.encja_id)
               WHEN 'wplata' THEN
                   (SELECT 'z dnia ' || w.data_wplaty FROM wplata w WHERE w.id = d.encja_id)
               WHEN 'umowa' THEN
                   (SELECT COALESCE(u.nazwa, '') FROM umowa u WHERE u.id = d.encja_id)
           END
      FROM dokument d
     WHERE d.encja_typ IS NOT NULL
     ORDER BY COALESCE(d.data_dokumentu, '') DESC, d.id DESC
"""


def powiazane(conn: sqlite3.Connection) -> tuple[DokumentPowiazany, ...]:
    """Dokumenty powiązane z encją, najnowsze pierwsze. Czysty odczyt: lista do odwiązania w oknie i w CLI."""
    return tuple(
        DokumentPowiazany(
            dokument_id=int(w[0]),
            rodzaj=str(w[1]),
            numer=str(w[2]),
            data=str(w[3]),
            encja_typ=str(w[4]),
            encja_id=int(w[5]),
            encja_nazwa=str(w[6] or ""),
        )
        for w in conn.execute(_ZAPYTANIE_POWIAZANYCH).fetchall()
    )


def powiaz_z_encja(
    conn: sqlite3.Connection,
    dokument_id: int,
    *,
    encja_typ: str,
    encja_id: int,
    kontekst: Kontekst,
    wiazanie_wpisu: bool = False,
) -> None:
    """Odnotowuje, na co dokument został zaksięgowany.

    `wplata` i `umowa` wiąże tylko `zapisz_wplate`/`dodaj_umowe`
    (`wiazanie_wpisu=True`), w tej samej transakcji, w której ustawiają
    `dokument_id` wiersza. Ręczne powiązanie (CLI, okno, strona) tych dwóch
    typów jest odmową: nie ustawiłoby `wplata.dokument_id` ani odpowiednika
    w `umowa`, więc wpłata albo umowa nie pokazałaby swojego dokumentu
.

    Do CLI `dokumenty powiaz` ta funkcja miała zero wywołań
    produkcyjnych — tylko testy. Bez sprawdzenia istnienia dokumentu
    literówka w `--id` kończyła się cichym `UPDATE` zerem wierszy i
    fałszywym komunikatem sukcesu w CLI; ten sam problem `ustaw_date`
    niżej rozwiązuje od dawna, tym samym sprawdzeniem.

    Sprawdzenie istnienia ENCJI dołączyło — symetryczna druga
    połowa: bez niego literówka w `--encja-id` wiązała dokument po
    cichu z niewłaściwym albo nieistniejącym wierszem (patrz
    `DokumentyError` z kodem `dokumenty.encja_nie_istnieje` i `_TABELA_ENCJI` wyżej)."""
    if encja_typ in _TYPY_WIAZANE_PRZEZ_WPIS and not wiazanie_wpisu:
        raise ValueError(
            f"Dokumentu nie wiąże się ręcznie z typem „{encja_typ}”. "
            "Potwierdzenie przelewu dołącza się przez `podatki wplata dodaj --plik`, "
            "skan umowy przez `umowy dodaj --plik` — wtedy wpis i dokument "
            "wskazują się nawzajem."
        )
    with operacja(conn, kontekst), transakcja(conn):
        dokument = model.po_id(conn, dokument_id)
        if dokument is None:
            raise ValueError(f"Nie ma dokumentu #{dokument_id} w rejestrze.")
        if not wiazanie_wpisu:
            # Dokument przypięty do wpłaty albo umowy ma wskazanie w obie
            # strony (`wplata.dokument_id`/`umowa.dokument_id` i
            # `dokument.encja_*`); ręczne przepięcie zostawiłoby wpis ze
            # wskazaniem na dokument, którego powiązanie wskazuje gdzie indziej.
            wskazania = model.wskazania_wpisow(conn, dokument_id)
            if wskazania or dokument.encja_typ in _TYPY_WIAZANE_PRZEZ_WPIS:
                opis = (
                    ", ".join(f"{_NAZWY_WSKAZAN[t]} nr {i}" for t, i in wskazania)
                    or f"{_NAZWY_WSKAZAN[str(dokument.encja_typ)]} nr {dokument.encja_id}"
                )
                tylko_umowy = (
                    all(t == "umowa" for t, _ in wskazania)
                    if wskazania
                    else dokument.encja_typ == "umowa"
                )
                # Umowa nie ma usuwania (`uslugi/umowy.py`), więc „usuń tamten
                # wpis” byłoby wskazaniem nieistniejącej operacji.
                reszta = (
                    "Nie przepina się go ręcznie na inną encję; wpis umowy nie ma "
                    "usuwania w programie."
                    if tylko_umowy
                    else "Nie przepina się go ręcznie na inną encję — usuń tamten "
                    "wpis albo dołącz inny plik."
                )
                raise ValueError(
                    f"Dokument #{dokument_id} jest przypięty do wpisu: {opis}. {reszta}"
                )
        # Dokument już powiązany z inną encją nie przepina się po cichu: literówka w `--id` przepięaby
        # dowód na obcy wiersz, a `ustaw_nr_ksef` (UPDATE po encji) nie trafiłby już w ten dokument.
        if dokument.encja_typ is not None and (dokument.encja_typ, dokument.encja_id) != (
            encja_typ,
            encja_id,
        ):
            raise DokumentyError(
                f"Dokument #{dokument_id} jest już powiązany z „{dokument.encja_typ}” nr "
                f"{dokument.encja_id}; nie przepina się go na „{encja_typ}” nr {encja_id}. "
                "Pierwsze powiązanie zostaje.",
                kod="dokumenty.juz_powiazany",
            )
        # Przypięty dokument odmawia przepięcia z głównym komunikatem o wpisie, zanim sprawdzi typ.
        rodzaj_encji = _RODZAJ_DOKUMENTU_DLA_ENCJI.get(encja_typ)
        if rodzaj_encji is not None and dokument.rodzaj != rodzaj_encji:
            raise DokumentyError(
                f"Dokument #{dokument_id} jest typu „{dokument.rodzaj}”, a z encją „{encja_typ}” "
                f"wiąże się tylko dokument typu „{rodzaj_encji}”. Wskaż encję tego samego rodzaju.",
                kod="dokumenty.rodzaj_nie_pasuje",
            )
        if not _encja_istnieje(conn, encja_typ=encja_typ, encja_id=encja_id):
            raise DokumentyError(
                f"Nie ma {encja_typ} #{encja_id} — nie można powiązać dokumentu "
                f"#{dokument_id} z encją, której nie ma.", kod="dokumenty.encja_nie_istnieje")
        model.powiaz_z_encja(
            conn, dokument_id, encja_typ=encja_typ, encja_id=encja_id
        )
        dziennik.zapisz(
            conn,
            operacja="dokument_powiazany",
            encja="dokument",
            dane_przed={
                "encja_typ": dokument.encja_typ,
                "encja_id": dokument.encja_id,
            },
            dane_po={
                "dokument_id": dokument_id,
                "encja_typ": encja_typ,
                "encja_id": encja_id,
            },
        )


def _powod_zapisu_na_dokumencie(conn: sqlite3.Connection, dokument: Dokument) -> str | None:
    """Dlaczego zapis w księgach encji dokumentu stoi na TYM dokumencie, albo `None`, gdy stoi na innym.

    Trzy drogi: czynny dekret zadekretowany z tego dokumentu, dokument źródłowy faktury (`zrodlo` ksef albo
    wystawienie, albo numer KSeF), jedyny dokument encji. Skan dopięty później do zaksięgowanej faktury żadnej
    z nich nie spełnia: zapis stoi na dokumencie źródłowym, więc skan wraca do leżących."""
    if dokument.encja_typ is None or dokument.encja_id is None:
        return None
    if ksiegi_dekretacja.dekret_dokumentu(conn, dokument.id) is not None:
        return "jego czynny dekret księguje tę encję"
    if dokument.zrodlo in ("ksef", "wystawienie") or dokument.nr_ksef is not None:
        return "jest dokumentem źródłowym faktury"
    if len(model.po_encji(conn, encja_typ=dokument.encja_typ, encja_id=dokument.encja_id)) == 1:
        return "jest jedynym dokumentem tej encji"
    return None


def _kroki_storna(cfg: Konfiguracja, conn: sqlite3.Connection, dokument: Dokument) -> str:
    """Dosłowne polecenia zdjęcia zapisu przed odwiązaniem, wyprowadzone z tego, co faktycznie stoi w bazie.

    Storno jest krokiem tylko wtedy, gdy został czynny dekret. Wycofanie wiersza VAT zakupu jest krokiem, gdy wiersz
    został po stornie (JPK mógł już pójść), bo sam storno go nie zdejmuje. Zapis w KPiR albo na środku
    trwałym nie jest dekretem ani wierszem rejestru, więc program nie podaje dla niego polecenia, tylko mówi,
    gdzie go zdjąć. W JDG (tor KPiR) dekretów nie ma, więc polecenie dekretowe nie da się wykonać: program mówi
    tylko, gdzie zapis stoi i że go nie zdejmuje."""
    if not prowadzi_ksiegi_handlowe(cfg):
        return "Zapis stoi w KPiR i w rejestrze VAT, a program go nie zdejmuje."
    if dokument.encja_typ != "faktura_zakupu" or dokument.encja_id is None:
        return (
            "najpierw storno dekretu: `python -m eliczydlo ksiegi dekret storno --dekret <id dekretu> "
            "--data-ksiegowania RRRR-MM-DD --opis \"...\"`, i dopiero potem odwiązanie. "
            "Id dekretu: `python -m eliczydlo ksiegi dekret lista --okres <id okresu>`."
        )
    faktura_id = int(dokument.encja_id)
    ma_dekret = ksiegi_dekretacja.faktura_zakupu_ma_dekret(conn, faktura_id)
    ma_wiersz = (
        conn.execute("SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()
        is not None
    )
    kroki = []
    if ma_dekret:
        kroki.append(
            "najpierw storno dekretu: `python -m eliczydlo ksiegi dekret storno --dekret <id dekretu> "
            "--data-ksiegowania RRRR-MM-DD --opis \"...\"`"
        )
    if ma_wiersz:
        kroki.append(
            ("potem" if ma_dekret else "najpierw")
            + " wycofanie wiersza rejestru VAT zakupu: "
            "`python -m eliczydlo ksiegi dekret wycofaj-vat --dekret <id dekretu>`"
        )
    if not kroki:
        return (
            "Zapis stoi na wpisie, który nie jest dekretem ani wierszem rejestru VAT (KPiR albo środek trwały), "
            "więc program go nie zdejmuje. Zdejmij go w ekranie, który go zapisał, i dopiero potem odwiąż dokument."
        )
    return (
        f"{', '.join(kroki)}, i dopiero potem odwiązanie. "
        "Id dekretu: `python -m eliczydlo ksiegi dekret lista --okres <id okresu>`."
    )


def odwiaz(cfg: Konfiguracja, conn: sqlite3.Connection, dokument_id: int, *, kontekst: Kontekst) -> None:
    """Zdejmuje błędne powiązanie dokumentu z encją (ten sam wpis, którego `powiaz_z_encja` nie może przepiąć).

    Gdy encja ma zapis w księgach, odmowa tylko wtedy, gdy zapis stoi na TYM dokumencie (`_powod_zapisu_na_dokumencie`):
    czynny dekret z niego, dokument źródłowy faktury albo jedyny dokument encji. Skan dopięty do zaksięgowanej
    faktury odpina się i wraca do leżących. Odmowa mówi, jakie dosłowne polecenia zdejmą zapis w spółce, a w JDG,
    gdzie program nie ma dekretów, tylko gdzie zapis stoi i że go nie zdejmuje.
    Odmowa też, gdy dokument jest przypięty do wpłaty lub umowy, bo wtedy wpis zna dokument i zdjęcie zostawiłoby
    wpis bez dowodu. Dziennik zapisuje wartości przed i po, żeby dało się odtworzyć, co było powiązane."""
    with operacja(conn, kontekst), transakcja(conn):
        dokument = model.po_id(conn, dokument_id)
        if dokument is None:
            raise ValueError(f"Nie ma dokumentu #{dokument_id} w rejestrze.")
        if dokument.encja_typ is None or dokument.encja_id is None:
            raise DokumentyError(
                f"Dokument #{dokument_id} nie jest powiązany z żadną encją — nie ma czego odwiązać.",
                kod="dokumenty.nie_powiazany",
            )
        if dokument.encja_typ in _TYPY_WIAZANE_PRZEZ_WPIS or model.wskazania_wpisow(conn, dokument_id):
            raise DokumentyError(
                f"Dokument #{dokument_id} jest przypięty do wpisu ({dokument.encja_typ} nr {dokument.encja_id}). "
                "Odwiązanie zostawiłoby wpis bez dowodu; usuń wpis albo dołącz inny plik.",
                kod="dokumenty.przypiety_do_wpisu",
            )
        if zapisany_w_ksiegach(conn, dokument) and (powod := _powod_zapisu_na_dokumencie(conn, dokument)):
            raise DokumentyError(
                f"{dokument.encja_typ} nr {dokument.encja_id} ma zapis w księgach oparty na dokumencie "
                f"#{dokument_id} ({powod}). {_kroki_storna(cfg, conn, dokument)}",
                kod="dokumenty.zapis_w_ksiegach",
            )
        model.odwiaz(conn, dokument_id)
        dziennik.zapisz(
            conn,
            operacja="dokument_odwiazany",
            encja="dokument",
            dane_przed={"encja_typ": dokument.encja_typ, "encja_id": dokument.encja_id},
            dane_po={"dokument_id": dokument_id, "encja_typ": None, "encja_id": None},
        )


_ZAPIS_DATY = re.compile(r"\d{4}-\d{2}-\d{2}")


def ustaw_date(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    *,
    data_dokumentu: str,
    kontekst: Kontekst,
) -> None:
    """Poprawia (albo uzupełnia) `data_dokumentu` dokumentu leżącego bez
    księgowania.

    ## Dlaczego to w ogóle istnieje

    `uslugi.rozliczenie._problemy_dokumenty` od dawna podpowiada
    „uzupełnij datę" jako drogę zdjęcia blokady zamknięcia miesiąca dla
    dokumentu bez daty albo z datą błędną — ale w CLI nie było ŻADNEGO
    polecenia, które by to robiło. Jedyne wyjścia właściciela były:
    zaksięgować dokument (nie zawsze prawda — bywa, że dokument ma po
    prostu literówkę w dacie) albo ręczny `UPDATE` w SQLite. Odmowa z
    instrukcją, której nie da się wykonać, jest gorsza niż brak
    podpowiedzi.

    ## Dlaczego TYLKO dla dokumentu niezaksięgowanego

    Zaksięgowany dokument ma datę, która jest już częścią zapisu w
    księdze — odmowa `dokumenty.dokument_zaksiegowany` niżej. Rozszerzanie tego
    polecenia na dokumenty zaksięgowane byłoby cichą zmianą treści
    zamkniętego (albo choćby tylko zapisanego) wpisu z pominięciem
    korekty/storna.

    ## Dlaczego SQL siedzi tutaj, nie w `dokumenty.model`

    Każda inna mutacja wiersza `dokument` (patrz `powiaz_z_encja` wyżej)
    ma odpowiednik w `dokumenty.model`; ta jedna jest zapisana wprost w
    warstwie usług. Reguły 1 testu architektury to nie narusza — mutacja
    dzieje się w `uslugi/`, wewnątrz `operacja`/`transakcja`, ze śladem w
    dzienniku. Przeniesienie zapytania do `dokumenty.model` nie zmieni
    zachowania."""
    # Zły zapis daty to odmowa u źródła (reguła 5), nie zapis dowolnego
    # napisu: okno daje datę z `QDateEdit`, ale strona i wiersz poleceń
    # przekazują tekst, a `date.fromisoformat` przyjmuje też zapisy
    # skrócone („20261009”), których reszta programu nie rozumie.
    if not _ZAPIS_DATY.fullmatch(data_dokumentu):
        raise ValueError(
            f"Data dokumentu {data_dokumentu!r} nie ma zapisu RRRR-MM-DD."
        )
    try:
        date.fromisoformat(data_dokumentu)
    except ValueError:
        raise ValueError(
            f"Data dokumentu {data_dokumentu!r} nie jest prawdziwą datą kalendarzową."
        ) from None
    with operacja(conn, kontekst), transakcja(conn):
        dokument = model.po_id(conn, dokument_id)
        if dokument is None:
            raise ValueError(f"Nie ma dokumentu #{dokument_id} w rejestrze.")
        if dokument.zaksiegowany:
            raise DokumentyError(
                f"Dokument #{dokument_id} jest już zaksięgowany jako "
                f"{dokument.encja_typ} #{dokument.encja_id} — jego data jest "
                "częścią zapisu w księdze i nie zmienia się tym poleceniem.", kod="dokumenty.dokument_zaksiegowany")

        for etykieta, wartosc in (
            ("Obecna", dokument.data_dokumentu),
            ("Nowa", data_dokumentu),
        ):
            if wartosc and czy_miesiac_zamkniety(cfg, conn, wartosc[:7]):
                raise DokumentyError(
                    f"{etykieta} data dokumentu #{dokument_id} ({wartosc}) należy "
                    f"do miesiąca {wartosc[:7]}, a ten jest już zamknięty. "
                    "Zamknięcie miesiąca jest nieodwracalne — zmiana daty nie "
                    "może go obejść w żadną stronę.", kod="dokumenty.data_w_zamknietym_miesiacu")

        stara_data = dokument.data_dokumentu
        conn.execute(
            "UPDATE dokument SET data_dokumentu = ? WHERE id = ?",
            (data_dokumentu, dokument_id),
        )
        dziennik.zapisz(
            conn,
            operacja="dokument_data_zmieniona",
            encja="dokument",
            dane_po={
                "dokument_id": dokument_id,
                "data_przed": stara_data,
                "data_po": data_dokumentu,
            },
        )


def uzupelnij_numer(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    dokument_id: int,
    numer_dokumentu: str,
    *,
    kontekst: Kontekst,
) -> None:
    """Uzupełnia pusty `numer_dokumentu` dokumentu i zostawia ślad w dzienniku.

    Numer nie zmienia kwot ani dat, więc polecenie działa też dla dokumentu zaksięgowanego i z zamkniętego miesiąca:
    brakuje numeru, a nie zapisu w księdze. Nie nadpisuje numeru, który już jest, bo zmiana wpisanego to osobna
    decyzja. Dekret z dokumentem bez numeru program odmawia (`ksiegi.dokument_bez_numeru`), więc ta funkcja jest drogą
    do jego naprawy."""
    numer = numer_dokumentu.strip()
    if not numer:
        raise DokumentyError("Numer dokumentu nie może być pusty.", kod="dokumenty.numer_pusty")
    with operacja(conn, kontekst), transakcja(conn):
        dokument = model.po_id(conn, dokument_id)
        if dokument is None:
            raise ValueError(f"Nie ma dokumentu #{dokument_id} w rejestrze.")
        if dokument.numer_dokumentu:
            raise DokumentyError(
                f"Dokument #{dokument_id} ma już numer {dokument.numer_dokumentu!r}. "
                "Polecenie uzupełnia tylko pusty numer i nie zmienia wpisanego.",
                kod="dokumenty.numer_juz_jest",
            )
        conn.execute("UPDATE dokument SET numer_dokumentu = ? WHERE id = ?", (numer, dokument_id))
        dziennik.zapisz(
            conn,
            operacja="dokument_numer_uzupelniony",
            encja="dokument",
            dane_po={"dokument_id": dokument_id, "numer_dokumentu": numer},
        )


#: Rodzaje, które bez wpisu w księdze są brakiem zamknięcia miesiąca i roku. Zestawienie, wyciąg
#: i UPO są dowodami w rejestrze; księga ich nie zapisuje, więc nie mogą być brakiem.
RODZAJE_WYMAGAJACE_KSIEGOWANIA = frozenset({"faktura_sprzedazy", "faktura_zakupu"})


def lezace_bez_ksiegowania(conn: sqlite3.Connection) -> list[Dokument]:
    """Dokumenty zarejestrowane, ale nigdzie niezaksięgowane.

    To jest pytanie, na które przed program nie umiał odpowiedzieć:
    nie miał gdzie trzymać dokumentu, który przyszedł, a nie stał się
    wpisem."""
    return model.niezaksiegowane(conn)


def historia_wersji(conn: sqlite3.Connection, dokument_id: int) -> list[Dokument]:
    return model.wersje(conn, dokument_id)


#: Okres rozliczenia to miesiąc `RRRR-MM` z miesiącem 01-12: ten sam zapis, co `data_dokumentu[:7]`.
_OKRES_MIESIACA = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def sprawdz_okres_miesiaca(okres: str) -> None:
    """Okres musi mieć zapis RRRR-MM z miesiącem 01-12. Inny zapis (`2026-9`, `2026/09`, `2026-13`)
    nie trafia w żaden dokument, więc wynik byłby pusty i wyglądał jak „nic nie znaleziono”,
    a nie jak odmowa."""
    if not _OKRES_MIESIACA.fullmatch(okres):
        raise NieprawidloweDaneError(
            f"Okres {okres!r} nie jest zapisem RRRR-MM (miesiąc 01-12).",
            kod="dokumenty.okres_niepoprawny",
        )


#: Kandydaci do sparowania: dokumenty okresu, które w ogóle mogą być
#: miękkim duplikatem. Warunki po kolei, bo każdy z nich niesie decyzję:
#:
#: 1. `data_dokumentu LIKE 'RRRR-MM-%'` **albo BRAK DATY** — dokument bez
#:    daty należy do każdego okresu, tak samo jak w
#:    `uslugi.rozliczenie._nalezy_do_okresu`. Samo `LIKE` odsiewałoby go
#:    ze wszystkich miesięcy naraz, czyli warunek NIEPOTWIERDZONY zostałby
#:    policzony jako spełniony.
#: 2. Numer i NIP muszą być znane — bez nich nie ma czego z czym zestawić;
#:    „dwa dokumenty bez numeru" nie jest sygnałem duplikatu.
#: 3. **Powiązane wersje są wyłączone** i to jest tu najważniejsze:
#:    dokument, po którym przyszła korekta (ktoś wskazuje na niego przez
#:    `poprzednia_wersja_id`), oraz dokument, który sam jest korektą,
#:    tworzą JEDEN łańcuch — jedno zdarzenie w dwóch wersjach, nie dwa
#:    dowody tego samego zdarzenia. Bez tego wykluczenia KAŻDA korekta o
#:    tym samym numerze blokowałaby zamknięcie miesiąca. Ta sama zasada,
#:    z tego samego powodu, rządzi `dokumenty.model.niezaksiegowane`.
_KANDYDACI_NA_DUPLIKAT_OKRESU = """
    SELECT d.id, d.kontrahent_nip, TRIM(d.numer_dokumentu)
      FROM dokument d
     WHERE (d.data_dokumentu LIKE ?
            OR d.data_dokumentu IS NULL
            OR d.data_dokumentu = '')
       AND d.kontrahent_nip IS NOT NULL AND d.kontrahent_nip <> ''
       AND TRIM(d.numer_dokumentu) <> ''
       AND d.poprzednia_wersja_id IS NULL
       AND NOT EXISTS (
           SELECT 1 FROM dokument n WHERE n.poprzednia_wersja_id = d.id
       )
     ORDER BY d.kontrahent_nip, d.numer_dokumentu, d.id
"""


def mozliwe_duplikaty_okresu(
    conn: sqlite3.Connection, *, okres: str
) -> list[tuple[Dokument, Dokument]]:
    """Pary dokumentów okresu ('RRRR-MM'), które MOGĄ być jednym
    zdarzeniem policzonym dwa razy: ten sam numer od tego samego
    kontrahenta.

    Przymiotnik „możliwe" jest częścią nazwy celowo: to ten sam miękki sygnał
    co `dokumenty.model.podobne`, tylko zadany o cały okres zamiast o
    jeden dokument. PDF z maila i XML z KSeF to ta sama faktura o różnych
    bajtach, a kontrahent numerujący po swojemu wystawia korektę o tym
    samym numerze — dlatego wynik jest listą KANDYDATÓW DO OBEJRZENIA,
    nie listą wyroków, a bramka zamknięcia traktuje go jako blokadę
    OBCHODZALNĄ (`uslugi.rozliczenie.Problem.obchodzalna`).

    Czysty odczyt: nic nie mutuje i nie zostawia śladu w dzienniku.

    Zapytanie jest tu, a nie w `uslugi.kpir`: druga bramka przed tym samym
    zamknięciem miesiąca byłaby drugim źródłem prawdy."""
    sprawdz_okres_miesiaca(okres)
    wiersze = conn.execute(_KANDYDACI_NA_DUPLIKAT_OKRESU, (f"{okres}-%",)).fetchall()

    grupy: dict[tuple[str, str], list[int]] = {}
    for wiersz in wiersze:
        grupy.setdefault((str(wiersz[1]), str(wiersz[2])), []).append(int(wiersz[0]))

    pary: list[tuple[Dokument, Dokument]] = []
    for identyfikatory in grupy.values():
        if len(identyfikatory) < 2:
            continue
        dokumenty = [
            dokument
            for dokument in (model.po_id(conn, i) for i in identyfikatory)
            if dokument is not None
        ]
        pary.extend(combinations(dokumenty, 2))
    return pary


#: Pola faktycznie porównywane przy rozstrzyganiu duplikatu — WŁASNOŚCI
#: DOKUMENTU jako zdarzenia gospodarczego (co, od kogo, na ile), nie
#: metadane wiersza (`id`, `sciezka`, `wersja`, `poprzednia_wersja_id`,
#: `encja_typ`/`encja_id`, `dodano_ts`, `entity_id`). Dwa różne pliki tej
#: samej faktury mają różne `sciezka`/`hash_sha256` z definicji — to nie
#: jest różnica, o którą pyta właściciel, kiedy klika „Porównaj”.
_POLA_POROWNANIA_DUPLIKATU: tuple[str, ...] = (
    "rodzaj",
    "numer_dokumentu",
    "nr_ksef",
    "kontrahent_nip",
    "data_dokumentu",
    "kwota_brutto",
    "zrodlo",
)


@dataclass(frozen=True)
class PorownanieDuplikatu:
    """Wynik `porownaj_duplikat` — panel „Porównaj” ekranu Kontrola.
    `zgodne_pola`/`roznice` niosą NAZWY pól
    z `_POLA_POROWNANIA_DUPLIKATU`, nie ich wartości — wartości i tak są
    w `dokument_a`/`dokument_b`, GUI czyta je stamtąd."""

    dokument_a: Dokument
    dokument_b: Dokument
    zgodne_pola: tuple[str, ...]
    roznice: tuple[str, ...]


def porownaj_duplikat(
    conn: sqlite3.Connection, dokument_a_id: int, dokument_b_id: int
) -> PorownanieDuplikatu:
    """Pokazuje, W CZYM dokładnie różnią się dwa dokumenty — wykrywacz
    (`mozliwe_duplikaty_okresu`) mówi „podobne”, człowiek podejmujący
    decyzję potrzebuje wiedzieć w czym, zanim rozstrzygnie
    (`oznacz_duplikat`/`oznacz_nie_duplikat` niżej).

    Czysty odczyt — nic nie mutuje, nie wymaga `Kontekst`u."""
    dokument_a = model.po_id(conn, dokument_a_id)
    if dokument_a is None:
        raise ValueError(f"Nie ma dokumentu #{dokument_a_id} w rejestrze.")
    dokument_b = model.po_id(conn, dokument_b_id)
    if dokument_b is None:
        raise ValueError(f"Nie ma dokumentu #{dokument_b_id} w rejestrze.")

    zgodne = []
    rozne = []
    for pole in _POLA_POROWNANIA_DUPLIKATU:
        if getattr(dokument_a, pole) == getattr(dokument_b, pole):
            zgodne.append(pole)
        else:
            rozne.append(pole)

    return PorownanieDuplikatu(
        dokument_a=dokument_a,
        dokument_b=dokument_b,
        zgodne_pola=tuple(zgodne),
        roznice=tuple(rozne),
    )


def _para_znormalizowana(dokument_a_id: int, dokument_b_id: int) -> tuple[int, int]:
    """Ta sama para niezależnie od kolejności argumentów — `oznacz_
    duplikat(conn, 5, 3, ...)` i `oznacz_duplikat(conn, 3, 5, ...)` mają
    trafić w JEDEN wiersz `rozstrzygniecie_duplikatu`, tak jak wymaga
    `CHECK (dokument_a_id < dokument_b_id)` z migracji 0030."""
    if dokument_a_id == dokument_b_id:
        raise ValueError(
            f"Dokument #{dokument_a_id} nie może być porównywany/rozstrzygany "
            "sam ze sobą."
        )
    return (
        (dokument_a_id, dokument_b_id)
        if dokument_a_id < dokument_b_id
        else (dokument_b_id, dokument_a_id)
    )


def _zapisz_rozstrzygniecie(
    conn: sqlite3.Connection,
    dokument_id: int,
    inny_dokument_id: int,
    *,
    rozstrzygniecie: str,
    operacja_dziennika: str,
    kontekst: Kontekst,
) -> None:
    """Mechanika wspólna `oznacz_duplikat`/`oznacz_nie_duplikat`: oba
    tylko INSERT-ują/nadpisują wiersz `rozstrzygniecie_duplikatu` (jedno
    AKTUALNE rozstrzygnięcie na parę — migracja 0030) i zostawiają ślad
    w dzienniku. Żadne z nich NIE dotyka tabeli `dokument`."""
    para = _para_znormalizowana(dokument_id, inny_dokument_id)
    for identyfikator in para:
        if model.po_id(conn, identyfikator) is None:
            raise ValueError(f"Nie ma dokumentu #{identyfikator} w rejestrze.")

    with operacja(conn, kontekst), transakcja(conn):
        kursor = conn.execute(
            """
            INSERT INTO rozstrzygniecie_duplikatu
                (dokument_a_id, dokument_b_id, rozstrzygniecie)
            VALUES (?, ?, ?)
            ON CONFLICT (dokument_a_id, dokument_b_id)
            DO UPDATE SET
                rozstrzygniecie = excluded.rozstrzygniecie,
                rozstrzygnieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (para[0], para[1], rozstrzygniecie),
        )
        wiersz_id = kursor.lastrowid or conn.execute(
            "SELECT id FROM rozstrzygniecie_duplikatu "
            "WHERE dokument_a_id = ? AND dokument_b_id = ?",
            para,
        ).fetchone()[0]
        dziennik.zapisz(
            conn,
            operacja=operacja_dziennika,
            encja="rozstrzygniecie_duplikatu",
            encja_id=int(wiersz_id),
            dane_po={
                "dokument_a_id": para[0],
                "dokument_b_id": para[1],
                "rozstrzygniecie": rozstrzygniecie,
            },
        )


def oznacz_duplikat(
    conn: sqlite3.Connection,
    dokument_id: int,
    duplikat_z_id: int,
    *,
    kontekst: Kontekst,
) -> None:
    """Rozstrzygnięcie: dokument `dokument_id` i `duplikat_z_id` to
    FAKTYCZNIE to samo zdarzenie policzone dwa razy (ekran Kontrola,
    przycisk „To duplikat”).

    NIE KASUJE ani nie zmienia żadnego z dwóch wierszy `dokument` —
    dowód księgowy, na który powołuje się wpis w KPiR, zostaje w
    całości. Rozstrzygnięcie jest osobnym faktem o RELACJI między
    dwoma wierszami (tabela `rozstrzygniecie_duplikatu`, migracja
    0030), nie właściwością jednego z nich — konsekwencja księgowa
    podwójnego wpisu (storno, jeśli oba trafiły do KPiR) NIE jest tego
    polecenia zakresem, tak samo jak `ustaw_date` nie księguje.

    Mutacja: ślad w `dziennik_zdarzen`, operacja
    `duplikat_dokumentu_oznaczony`."""
    _zapisz_rozstrzygniecie(
        conn,
        dokument_id,
        duplikat_z_id,
        rozstrzygniecie="duplikat",
        operacja_dziennika="duplikat_dokumentu_oznaczony",
        kontekst=kontekst,
    )


def oznacz_nie_duplikat(
    conn: sqlite3.Connection,
    dokument_id: int,
    porownany_z_id: int,
    *,
    kontekst: Kontekst,
) -> None:
    """Rozstrzygnięcie PRZECIWNE: `dokument_id` i `porownany_z_id` to
    dwa RÓŻNE dokumenty mimo zbieżnego numeru i kontrahenta (ekran
    Kontrola, przycisk „To różne dokumenty”).

    Rozstrzygnięcie jest TRWAŁE i dotyczy WYŁĄCZNIE tej JEDNEJ pary —
    nie całego dokumentu `dokument_id`. Dokument bywa kandydatem w kilku
    niezależnych parach naraz (ten sam numer i kontrahent, trzeci
    dokument w grupie): odrzucenie pary A-B jako fałszywy trop nie ma
    prawa po cichu zamknąć pary A-C, która może być duplikatem
    prawdziwym. Bez trwałości ten sam fałszywy trop wracałby przy
    KAŻDYM sprawdzeniu i KAŻDEJ próbie zamknięcia miesiąca — blokada,
    którą trzeba odrzucać co miesiąc, przestaje być czytana i przepuści
    ten jeden raz, kiedy duplikat będzie prawdziwy.

    Mutacja: ślad w `dziennik_zdarzen`, operacja
    `duplikat_dokumentu_odrzucony`."""
    _zapisz_rozstrzygniecie(
        conn,
        dokument_id,
        porownany_z_id,
        rozstrzygniecie="nie_duplikat",
        operacja_dziennika="duplikat_dokumentu_odrzucony",
        kontekst=kontekst,
    )


def rozstrzygniecie_pary(
    conn: sqlite3.Connection, dokument_a_id: int, dokument_b_id: int
) -> str | None:
    """Aktualny werdykt dla PARY (`'duplikat'`/`'nie_duplikat'`), albo
    `None`, gdy nikt jeszcze nie rozstrzygnął. Czysty odczyt — dla
    panelu „Porównaj” (żeby pokazać, co już postanowiono) i dla
    `nierozstrzygniete_duplikaty_okresu` niżej."""
    para = _para_znormalizowana(dokument_a_id, dokument_b_id)
    wiersz = conn.execute(
        "SELECT rozstrzygniecie FROM rozstrzygniecie_duplikatu "
        "WHERE dokument_a_id = ? AND dokument_b_id = ?",
        para,
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def zapisany_w_ksiegach(conn: sqlite3.Connection, dokument: Dokument) -> bool:
    """Czy dokument ma FAKTYCZNY zapis w księgach (`dokumenty.model.zapisany_w_ksiegach`). `encja_typ` na samym
    dokumencie tego nie rozstrzyga: dokument powiązany z fakturą, której nie zaksięgowano, nie jest kosztem."""
    if dokument.encja_typ is None or dokument.encja_id is None:
        return False
    return model.zapisany_w_ksiegach(conn, encja_typ=dokument.encja_typ, encja_id=dokument.encja_id)


def kopia_zaksiegowanego_duplikatu(conn: sqlite3.Connection, dokument_id: int) -> bool:
    """Czy dokument jest kopią, którą właściciel rozstrzygnął jako `'duplikat'` względem dokumentu już
    zaksięgowanego (`encja_typ` ustawione). Taka kopia nie blokuje zamknięcia miesiąca: jej odpowiednik
    jest w księdze, a sama kopia nie ma wpisu. Krok 1 pomija ją w `uslugi.rozliczenie._problemy_dokumenty`.
    Czysty odczyt."""
    wiersze = conn.execute(
        """
        SELECT CASE WHEN r.dokument_a_id = :id THEN r.dokument_b_id ELSE r.dokument_a_id END
          FROM rozstrzygniecie_duplikatu r
         WHERE (r.dokument_a_id = :id OR r.dokument_b_id = :id)
           AND r.rozstrzygniecie = 'duplikat'
        """,
        {"id": dokument_id},
    ).fetchall()
    for wiersz in wiersze:
        odpowiednik = model.po_id(conn, int(wiersz[0]))
        if odpowiednik is not None and zapisany_w_ksiegach(conn, odpowiednik):
            return True
    return False


def nierozstrzygniete_duplikaty_okresu(
    conn: sqlite3.Connection, *, okres: str
) -> list[tuple[Dokument, Dokument]]:
    """To samo co `mozliwe_duplikaty_okresu`, ale bez par, które
    właściciel już rozstrzygnął — w KTÓRĄKOLWIEK stronę
    (`'duplikat'` albo `'nie_duplikat'`). Obie strony rozstrzygnięcia
    zamykają sprawę tej pary: `'duplikat'` bo już wiadomo, co to jest;
    `'nie_duplikat'` bo to świadome odrzucenie fałszywego tropu, a nie
    brak decyzji. Wyjątek: `'duplikat'` zostaje na liście tylko wtedy, gdy OBA dokumenty mają faktyczny zapis
    w księgach (`zapisany_w_ksiegach`). Podwójny wpis już tam jest i sam werdykt go nie cofa, więc blokada zostaje
    do storna jednego z nich. Samo powiązanie bez zapisu nie jest kosztem, więc werdykt je zdejmuje.

    Ta funkcja, nie `mozliwe_duplikaty_okresu`, jest tym, co ma czytać
    bramka zamknięcia miesiąca (`uslugi.rozliczenie`) — inaczej
    rozstrzygnięcie duplikatu nigdy nie zdejmie blokady, którą miało
    zdjąć. Sama `mozliwe_duplikaty_okresu` zostaje bez zmian: istniejący
    kod (i ekran „Kontrola”, kafel „Duplikaty”) może celowo chcieć
    zobaczyć WSZYSTKICH kandydatów, także już obejrzanych."""
    wynik: list[tuple[Dokument, Dokument]] = []
    for dokument_a, dokument_b in mozliwe_duplikaty_okresu(conn, okres=okres):
        if dokument_a.encja_typ is not None and (dokument_a.encja_typ, dokument_a.encja_id) == (
            dokument_b.encja_typ,
            dokument_b.encja_id,
        ):
            # Dwa dokumenty tej samej encji (XML i PDF jednej faktury) to jeden koszt, nie ma czego rozstrzygać.
            continue
        werdykt = rozstrzygniecie_pary(conn, dokument_a.id, dokument_b.id)
        if werdykt is None:
            wynik.append((dokument_a, dokument_b))
        elif (
            werdykt == "duplikat"
            and zapisany_w_ksiegach(conn, dokument_a)
            and zapisany_w_ksiegach(conn, dokument_b)
        ):
            wynik.append((dokument_a, dokument_b))
    return wynik


def zalaczniki_roku(
    conn: sqlite3.Connection, rok: int, *, rodzaj: str | None = None
) -> list[Dokument]:
    """Dokumenty, których `data_dokumentu` wypada w roku `rok` — panel
    „Załączniki roczne” ekranu `Podatki i deklaracje > Rozliczenie
    roczne`.

    Czysty ODCZYT: nie mutuje bazy, nie zostawia wpisu w dzienniku i
    dlatego — tak samo jak `lezace_bez_ksiegowania` i `historia_wersji`
    wyżej — nie przyjmuje `Kontekst`.

    Filtr `rodzaj` (`dokumenty.model.RodzajDokumentu`) jest opcjonalny i
    NIE ma wartości domyślnej: panel roczny pokazuje wszystko, co za ten
    rok przyszło (remanent, ewidencja środków trwałych, zestawienia), a
    zawężenie do `'inny'` — rodzaju, którym `gui.polecenia
    .zarejestruj_zalacznik_roczny` zapisuje ręcznie dorzucony plik —
    ukryłoby faktury i wyciągi tego samego roku bez żadnego powodu.

    ## Dokument BEZ `data_dokumentu` NIE wchodzi do tej listy

    To jest rozstrzygnięcie, nie przeoczenie. `data_dokumentu` jest
    jedyną daną, która mówi, ZA JAKI okres dokument jest dowodem;
    `dodano_ts` mówi wyłącznie, kiedy plik trafił do rejestru. Skan
    zestawienia za 2026 wczytany w marcu 2027 ma `dodano_ts` z 2027 —
    przypisanie go do roku po tej kolumnie byłoby zgadywaniem
    przebranym za dane, a lista „Załączniki roczne {rok}” jest
    TWIERDZENIEM („te dokumenty należą do roku {rok}”), nie zaproszeniem
    do obejrzenia.

    Kierunek jest tu odwrotny niż w `_KANDYDACI_NA_DUPLIKAT_OKRESU`
    wyżej i to celowo: tamten zbiór świadomie DOPUSZCZA dokument bez
    daty (`OR d.data_dokumentu IS NULL`), bo jest listą KANDYDATÓW do
    obejrzenia — odsianie go znaczyłoby tam „na pewno nie duplikat”,
    czyli policzenie warunku niepotwierdzonego jako spełnionego. Tutaj
    dopuszczenie go znaczyłoby „na pewno dokument tego roku”, czyli
    dokładnie ten sam błąd, tylko z drugiej strony.

    Załącznik roczny dorzucony przyciskiem `⊕ Dodaj załącznik` dostaje
    `data_dokumentu` z wybranego roku, podaną przez człowieka (`klienci.polecenia
    .zarejestruj_zalacznik_roczny_z_bajtow`), więc tę listę zasila. Dokument
    dodany bez daty ląduje w rejestrze z `data_dokumentu IS NULL` i tej listy
    nie zasila. Patrz `DECYZJA PROJEKTOWA` w docstringu
    `gui/screens/rozliczenie_roczne.py`.

    Sortowanie po `data_dokumentu`, rozstrzygane `id` — ta sama
    kolejność co `dokumenty.model.niezaksiegowane` i `po_encji`,
    stabilna między biegami."""
    warunki = ["data_dokumentu LIKE ?"]
    parametry: list[object] = [f"{rok:04d}-%"]
    if rodzaj is not None:
        warunki.append("rodzaj = ?")
        parametry.append(rodzaj)

    # `SELECT id` + `model.po_id`, nie własny `SELECT` po wszystkich
    # kolumnach: kształt wiersza `Dokument` zna WYŁĄCZNIE `dokumenty
    # .model._KOLUMNY`, a druga, niezależna lista kolumn w tym module
    # rozjechałaby się przy pierwszej migracji dokładającej pole. Ten
    # sam wzorzec, co `mozliwe_duplikaty_okresu` niżej w tym pliku.
    wiersze = conn.execute(
        "SELECT id FROM dokument WHERE "
        + " AND ".join(warunki)
        + " ORDER BY data_dokumentu, id",
        parametry,
    ).fetchall()
    znalezione = [model.po_id(conn, int(w[0])) for w in wiersze]
    return [dokument for dokument in znalezione if dokument is not None]
