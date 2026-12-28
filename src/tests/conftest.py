import dataclasses
import sys
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
import sqlite3
from typing import Any, NamedTuple

# src/ na sys.path, żeby `import eliczydlo` działało bez instalacji —
# w praktyce pakiet jest zainstalowany editable (`pip install -e .`),
# ale to nie zaszkodzi w innych środowiskach uruchomieniowych.
sys.path.insert(0, str(Path(__file__).parent.parent))

REPO_ROOT = Path(__file__).resolve().parents[2]

# Katalog spakowanych schem XSD — dokładnie ten sam sposób
#: wyliczenia, którego produkcyjny kod używa domyślnie (`core.config.
#: SCHEMATY_XSD_DOMYSLNE`), zaimportowany, NIE policzony tu jeszcze raz z
#: osobna. Wcześniej trzydzieści trzy pliki testowe budowały tę samą
#: ścieżkę same (`REPO_ROOT / "src" / "tests" / "xsd"`) — gdy ten katalog
#: się przeniósł (schemy leżą teraz w pakiecie, nie pod `tests/`), wszystkie
#: trzydzieści trzy kopie trzeba było naprawiać naraz. Jedna nazwana stała
#: tutaj ma sprawić, że kolejna przeprowadzka jest jedną linijką, nie
#: trzydziestoma trzema. `core.config` nie zależy od Qt.
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE as XSD_DIR  # noqa: E402

import importlib.util  # noqa: E402
import os  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

from eliczydlo.podatki import rejestr_regul, stawki  # noqa: E402
from eliczydlo.uslugi import inicjacja, rejestr_podmiotow  # noqa: E402
from eliczydlo.uslugi import przeksztalcenie as uslugi_przeksztalcenie  # noqa: E402

# Fikstury i zapadki Qt (pomost sygnałów, zapadka okien, QSettings pod
# katalogiem tymczasowym, krój pisma, domknięcie obiektów Qt) leżą w
# `tests/gui/fikstury_qt.py` i ładują się TYLKO, gdy PySide6 jest
# zainstalowany. Serwer bez extras `gui` zbiera
# wtedy testy bez importu Qt, a każdy plik testów GUI pomija się sam
# (`pytest.importorskip("PySide6")` + marker `gui`, nadane skryptem
# `scripts/oznacz_testy_gui.py`). W venv z PySide6 wtyczka ładuje się
# zawsze, więc autouse działa jak przed rozdziałem.
PYSIDE6_DOSTEPNY = importlib.util.find_spec("PySide6") is not None
pytest_plugins = ["tests.gui.fikstury_qt"] if PYSIDE6_DOSTEPNY else []

def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Testy z markerem `windows` (prawdziwe DPAPI, `schtasks`) poza
    Windows są POMIJANE z jawnym powodem, a nie cicho odznaczane: licznik
    „skipped” w raporcie serwera ma pokazać, ile dowodu zostało na
    laptopie."""
    if sys.platform == "win32":
        return
    powod = pytest.mark.skip(
        reason=f"wymaga Windows (DPAPI/schtasks), a system to {sys.platform}"
    )
    for item in items:
        if "windows" in item.keywords:
            item.add_marker(powod)

#: NIP używany w testach jako podmiot bazy. Ten sam co w `config.toml`
#: właściciela — testy budują konfigurację z tą wartością, więc koperta i
#: wiersz `podmiot` muszą się zgadzać, inaczej `uslugi.wejscie.operacja`
#: słusznie odmówi.
NIP_TESTOWY = "1122003017"

def oznacz_profil_vat(
    conn,
    *,
    status_vat: str = "czynny",
    czestotliwosc_jpk: str = "miesieczna",
    kod_urzedu_skarbowego: str = "1471",
    nazwa_urzedu: str = "Urząd Skarbowy Testowy",
    adres_urzedu: str = "ul. Testowa 1, 00-001 Warszawa",
    obowiazuje_od: date = date(2026, 1, 1),
    obowiazuje_do: date | None = None,
) -> None:
    """Zapisuje profil podatkowy obowiązujący od `obowiazuje_od` (domyślnie 1.01.2026) do `obowiazuje_do`.

    Firma bez wiersza profilu ma metodę JPK "nieznana" (reguła 5), więc testy
    okna, które zakładają konkretną metodę, muszą ten wiersz zasiać jawnie.
    Domyślnie firma czynna i miesięczna, jak w `_zaloz_podmiot`."""
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.podatki import profil as podatki_profil

    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            forma_opodatkowania="liniowy",
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            metoda_kasowa=False,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
        )


def oznacz_podmiot(conn, nip: str = NIP_TESTOWY, nazwa: str = "Testowa") -> None:
    """Zapisuje właściciela bazy w świeżo zmigrowanej bazie testowej.

    Każdy test mutujący tego potrzebuje, bo warstwa usług odmawia pracy
    na bazie bez zapisanego podmiotu. Osobna funkcja zamiast
    fixture, bo połowa testów buduje bazę własnym `db.polacz` + `db.
    migruj` w miejscu, a nie przez wspólny fixture."""
    from eliczydlo.core import podmiot as core_podmiot
    from eliczydlo.core.transakcja import transakcja

    if core_podmiot.wczytaj(conn) is not None:
        return
    with transakcja(conn):
        core_podmiot.zapisz_podmiot(conn, nip, nazwa)

def wstaw_rachunek_wlasny_domyslny(
    conn,
    *,
    iban: str = "PL61109010140000071219812874",
    nazwa_banku: str | None = "Bank Testowy",
    wlasciciel_nazwa: str = "Testowa",
) -> None:
    """Zapisuje domyślny, aktywny rachunek bankowy WŁASNY (kartoteka
    `rachunek_bankowy`, migracja 0026) w świeżo zmigrowanej bazie
    testowej.

    Każdy test wystawiający fakturę sprzedaży (`faktury.wystaw.wystaw`)
    tego potrzebuje od migracji 0027 — bez domyślnego rachunku funkcja
    odmawia `FakturyError` (kod `faktury.brak_domyslnego_rachunku`) (faktura bez
    numeru rachunku nie jest wezwaniem do zapłaty). Osobna funkcja
    zamiast fixture, z tego samego powodu co `oznacz_podmiot` obok: duża
    część testów buduje bazę własnym `db.polacz` + `db.migruj` w
    miejscu, nie przez wspólny fixture."""
    conn.execute(
        "INSERT INTO rachunek_bankowy "
        "(wlasciciel_typ, wlasciciel_nazwa, iban, nazwa_banku, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', ?, ?, ?, 'recznie', 1, 1)",
        (wlasciciel_nazwa, iban, nazwa_banku),
    )
    conn.commit()

class _MetaZegarFa3(type):
    """`isinstance(x, datetime)` w `buduj_fa3` ma działać także dla prawdziwych dat z dziennika."""

    def __instancecheck__(cls, obj: object) -> bool:
        return isinstance(obj, datetime)


def zegar_fa3(chwila: datetime) -> type:
    """Atrapa `datetime` dla `faktury.fa3`: `now()` zwraca `chwila`, reszta to prawdziwe `datetime`.

    Podklasa prawdziwej klasy, a nie `type`: `buduj_fa3` woła na nim `combine` i `isinstance`. Atrapa typu
    rzuca AttributeError przy odtwarzaniu XML po zatwierdzeniu, a ten błąd ląduje w `nie_dokonczono`,
    więc test widzi tylko skutek bez PDF-u."""

    class _Zegar(datetime, metaclass=_MetaZegarFa3):
        @classmethod
        def now(cls, tz=None):
            return chwila

    return _Zegar


#: Fikcyjny PESEL właściciela z `zasiej_zbieg_tytulow` (urodzony 1990-01-01,
#: jak `data_urodzenia` w konfiguracjach testowych; cyfra kontrolna poprawna).
PESEL_ZBIEGU_TYTULOW = "90010100016"

def zasiej_zbieg_tytulow(
    conn, *, od: date = date(2020, 1, 1), kod_tytulu: str = "05 10 00"
) -> int:
    """Zapisuje właściciela i jego otwarty okres ubezpieczenia z kodem
    05 10 od `od`; zwraca `id` okresu.

    Zaliczka PIT, DRA i składki odmawiają bez okresu ubezpieczenia
    obejmującego liczone miesiące (`podatki.skladki_spoleczne
    .tryb_skladek_w_miesiacu`), więc
    każda baza testowa licząca zaliczkę albo składkę zdrowotną potrzebuje
    tego wiersza. Osobna funkcja zamiast fixture, z tego samego powodu co
    `oznacz_podmiot`: duża część testów buduje bazę w miejscu."""
    from eliczydlo.podatki import ubezpieczenie

    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_ZBIEGU_TYTULOW, rola="wlasciciel"
    )
    okres_id = ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod_tytulu,
        obowiazuje_od=od,
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    ubezpieczenie.zapisz_podstawe_etatu(
        conn,
        ubezpieczony_id=uid,
        miesiac_od=od.strftime("%Y-%m"),
        miesiac_do=None,
        kwota=Decimal("5000.00"),
    )
    return okres_id


def zasiej_koszt_kpir(conn, miesiac: str, kwota) -> None:
    """Koszt w KPiR (kol. 15, pozostałe wydatki) bez faktury zakupu: tak powstaje
    strata w miesiącu. `kwota` to dodatnia liczba (int albo Decimal). Wołać przed
    zamknięciem miesiąca, bo zamknięty miesiąc nie przyjmuje wpisów."""
    rok = int(miesiac[:4])
    lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1', 'koszt',
                  0, 0, 0, 0, 0, 0, ?, ?, 0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (rok, lp, miesiac, f"{miesiac}-15", str(kwota), str(kwota)),
    )
    conn.commit()


def zasiej_ksiege_2025_z_nadplata(conn) -> None:
    """Księga roku 2025 jednoosobowej działalności, na której liczy się roczne rozliczenie składki
    zdrowotnej za rok składkowy 2025/2026 (`uslugi.podatki.rozliczenie_roczne_skladki`), bez atrapy.

    Liniowy od 1.01.2025; przychód 5000,00 w każdym z dwunastu miesięcy, zero kosztów, remanenty zerowe,
    wszystkie miesiące zamknięte. Ręcznie: dochód roczny 60000,00. Składki miesięczne, każda za miesiąc
    poprzedni (art. 81 ust. 2c): 4,9 % × 5000,00 = 245,00 < minimum 314,96, więc 12 × 314,96 = 3779,52.
    Składka roczna = max(4,9 % × 60000,00 = 2940,00; 9 % × (3499,50 × 11 miesięcy 2025 = 38494,50)
    = 3464,505 → 3464,51) = 3464,51. Nadpłata 3779,52 − 3464,51 = 315,01."""
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.kpir import zamkniecie, zamkniecie_roku
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("0")
    )
    for m in range(1, 13):
        miesiac = f"2025-{m:02d}"
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2025,
            miesiac=miesiac,
            data_zdarzenia=date(2025, m, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa programistyczna",
            kwota_netto=Decimal("5000.00"),
            nip_pracodawcow=[],
        )
        zamkniecie.zamknij_miesiac(conn, miesiac)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2025, data_spisu=date(2025, 12, 31), wartosc=Decimal("0")
    )


def zasiej_zbieg_tytulow_w_pliku(sciezka_bazy) -> None:
    """`zasiej_zbieg_tytulow` dla testu CLI, który dostaje sam plik bazy:
    zakłada schemat, zapisuje okres i zamyka połączenie."""
    from eliczydlo.core import db

    conn = db.polacz(sciezka_bazy)
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        conn.commit()
    finally:
        conn.close()


def zasiej_pit11_bez_wyplat(conn, *, rok: int) -> int:
    """Wpis PIT-11 z umowy o pracę z samymi zerami, dla testów PIT-36, w których
    zbieg tytułów z `zasiej_zbieg_tytulow` wymaga składnika skali
    (`podatki.pit37.skladnik_skali`), a sam przypadek dotyczy działalności.
    Zero to pracownik bez wypłat w roku: dokument w BAZIE TESTOWEJ, nie wartość
    domyślna programu. Zwraca `id` wpisu."""
    from eliczydlo.podatki import pit37

    return pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal("0"),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal("0"),
        zaliczka=Decimal("0"),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2030, 1, 1),
    )


#: Składka społeczna właściciela za pełny miesiąc przy podstawie 5 652,00 zł: 1 788,29 zł
#: (ręcznie w `test_podatki_skladki_wlasciciela.py`). Fikcyjny PESEL z poprawną sumą kontrolną.
SKLADKA_SPOLECZNA_MIESIECZNA = Decimal("1788.29")
PESEL_WLASCICIELA_TESTOWY = "90010100016"


def zasiej_zus_wlasciciela(conn, *, rok: int, pominiete_miesiace: tuple[int, ...] = ()) -> None:
    """Pełny ZUS właściciela (05 10 00, podstawa 5 652,00 zł) od 1 stycznia `rok` i wpłata składki
    społecznej za każdy miesiąc roku poza `pominiete_miesiace`. Bez kartoteki i wpłat PIT-28 i PIT-36L
    odmawiają, więc testy zeznań zakładają kompletne opłacenie, a odmowę zasiewa się brakiem miesiąca."""
    from eliczydlo.podatki import ubezpieczenie, wplaty

    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
    )
    ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )
    for miesiac in range(1, 13):
        if miesiac in pominiete_miesiace:
            continue
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(rok, miesiac, 10),
            okres=f"{rok}-{miesiac:02d}",
            kwota=SKLADKA_SPOLECZNA_MIESIECZNA,
        )


def kontekst_testowy(reason: str = "test", nip: str = NIP_TESTOWY):
    """Koperta kontekstu do wywołań warstwy usług w testach."""
    from eliczydlo.core.kontekst import Kontekst

    return Kontekst.nowy(entity_id=nip, source="test", reason=reason)

@pytest.fixture
def kontekst():
    return kontekst_testowy()


@pytest.fixture
def rejestr_do_konca_2027(monkeypatch: pytest.MonkeyPatch):
    """Rejestr reguł, który zna wartości tylko do końca 2027 r.

    Testy kalendarza publikacji liczą braki względem tego, czego rejestr nie
    zna. Prawdziwy rejestr dostanie kiedyś wartości na 2028 r., a wtedy testy
    oparte na dacie 2027-09-16 zmieniłyby wynik bez zmiany kodu, więc granica
    jest tu ustalona. `minimalne_do` skraca regułę minimalnego wynagrodzenia na
    2027 r., żeby odmowy kluczy wypadły w różne dni. Funkcja wraca do
    wołającego, bo ponowne ustawienie nadpisuje wcześniejsze; `monkeypatch`
    cofa wszystko po teście."""

    def ustaw(minimalne_do: date | None = None) -> None:
        reguly = []
        for regula in rejestr_regul.REGULY:
            if regula.obowiazuje_od >= date(2028, 1, 1):
                continue
            if (
                minimalne_do is not None
                and regula.klucz == rejestr_regul.MINIMALNE_WYNAGRODZENIE
                and regula.obowiazuje_od == date(2027, 1, 1)
            ):
                regula = dataclasses.replace(regula, obowiazuje_do=minimalne_do)
            reguly.append(regula)
        monkeypatch.setattr(rejestr_regul, "REGULY", tuple(reguly))

    ustaw()
    return ustaw


@pytest.fixture
def przecietne_iv_kw(monkeypatch: pytest.MonkeyPatch):
    """Ustawia przeciętne wynagrodzenie IV kw. za rok w rejestrze reguł.

    Kwota z obwieszczenia GUS ma okno roczne, więc podmiana to kopia reguły z tym oknem
    i nową wartością; reguła tego roku z rejestru znika. `wartosc=None` tylko zdejmuje regułę
    roku, więc test odmowy nie zależy od tego, czy rejestr ma już kwotę na ten rok.
    `monkeypatch` cofa zmianę po teście."""

    def ustaw(rok: int, wartosc: Decimal | None) -> None:
        klucz = rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW
        reguly = tuple(r for r in rejestr_regul.REGULY if r.klucz != klucz or r.obowiazuje_od.year != rok)
        if wartosc is not None:
            wzor = next(r for r in rejestr_regul.REGULY if r.klucz == klucz)
            reguly += (
                dataclasses.replace(
                    wzor, wartosc=wartosc, obowiazuje_od=date(rok, 1, 1), obowiazuje_do=date(rok, 12, 31)
                ),
            )
        monkeypatch.setattr(rejestr_regul, "REGULY", reguly)

    return ustaw


class SiecZablokowanaError(httpx.ConnectError):
    """Test w domyślnym biegu spróbował wyjść na prawdziwą sieć przez
    `httpx`. Patrz komunikat wyjątku — mówi, co z tym zrobić.

    Dziedziczy PO `httpx.ConnectError` (czyli po `httpx.HTTPError`)
    CELOWO, nie przez przypadek: pierwsza wersja tej blokady dziedziczyła
    po zwykłym `RuntimeError` i wieszała test GUI
    (`test_pelne_wystawienie_z_mockiem_ksef_przez_kreator`) zamiast go
    ładnie wywalić. Powód: `kontrahenci.bialalista.sprawdz` produkcyjnie
    łapie `except (httpx.HTTPError, ValueError)` i przy awarii sieci
    ZWRACA wynik z ustawionym `blad` zamiast rzucać — to jest świadoma
    zasada „weryfikacja ostrzega, nigdy nie blokuje". `RuntimeError` tej
    klauzuli nie trafiał, więc leciał NIEOBSŁUŻONY przez `faktury.wystaw`
    w wątku roboczym GUI, którego pętla zdarzeń nie miała co z nim zrobić.
    Jako `httpx.ConnectError` blokada wygląda dla takiego kodu DOKŁADNIE
    jak prawdziwa awaria sieci — czyli tak, jak zachowywał się ten kod
    zawsze wcześniej, zanim ktoś w teście zapomniał podstawić klienta."""

def _komunikat_blokady_sieci(url: object) -> str:
    return (
        f"SIEĆ ZABLOKOWANA W TEŚCIE: próba połączenia z {url}.\n"
        "Domyślny bieg pytest ma być offline i deterministyczny (patrz "
        "`src/tests/POMINIETE.md`). Rozstrzygnij, co ten test naprawdę "
        "sprawdza:\n"
        "  * logikę programu -> podstaw odpowiedź, np. "
        "`httpx.Client(transport=httpx.MockTransport(handler))` albo "
        "wstrzyknięcie `client=` (wzorzec: "
        "`tests/test_biala_lista_rachunek.py`);\n"
        "  * realną integrację z zewnętrznym serwerem -> oznacz test "
        "właściwym markerem (`ksef_test` / `siec_test` / `rclone_test`) "
        "i dopisz go do tabeli w `src/tests/POMINIETE.md`."
    )

@pytest.fixture(autouse=True)
def _zablokuj_siec_httpx(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Blokuje realne wyjście w sieć przez `httpx` w KAŻDYM teście, żeby
    domyślny bieg bramki nie chodził po sieci do cudzych serwerów (m.in.
    `wykazpodatnikowvat.mf.gov.pl`) — patrz `src/tests/POMINIETE.md`.

    Testy oznaczone markerem `ksef_test`/`siec_test`/`rclone_test` mają
    sieć wychodzić ŚWIADOMIE (i tak nie startują w domyślnym biegu, bo
    `addopts` je wyklucza — patrz `pyproject.toml`), więc blokady dla
    nich nie zakładamy.

    Patchowany jest transport niskiego poziomu (`HTTPTransport` /
    `AsyncHTTPTransport` z `httpx`) — dokładnie ten, którego `httpx.
    Client`/`AsyncClient` używa domyślnie, gdy nikt nie poda własnego
    `transport=`. Test, który jawnie podstawia `httpx.MockTransport`
    (tak jak większość testów tego repo), tej blokady w ogóle nie mija —
    nie dotyka jej."""
    if request.node.get_closest_marker("ksef_test"):
        return
    if request.node.get_closest_marker("siec_test"):
        return
    if request.node.get_closest_marker("rclone_test"):
        return

    def zablokowany_sync(self, req: httpx.Request) -> httpx.Response:
        raise SiecZablokowanaError(_komunikat_blokady_sieci(req.url), request=req)

    async def zablokowany_async(self, req: httpx.Request) -> httpx.Response:
        raise SiecZablokowanaError(_komunikat_blokady_sieci(req.url), request=req)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", zablokowany_sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", zablokowany_async)

def exec_bez_petli(przygotuj: Callable[[Any], None] | None = None) -> Callable[[Any], Any]:
    """Zamiennik `exec` dla dialogu potwierdzenia: wypełnia pola, woła `accept` (zapisuje odpowiedzi) i zwraca `Accepted`.

    Bez pętli zdarzeń Qt, bo prawdziwy `exec` w tym środowisku testowym zwraca Rejected, zanim ruszy pętla (zmierzone
    biegiem 52240955450). Testy sprawdzają więc to, co robi `accept`. Nie ma testu, który pokrywałby usuwanie okna przez
    prawdziwy `exec`; ta ścieżka jest w raporcie jako niepokryta."""
    from PySide6.QtWidgets import QDialog

    def _exec(self: Any) -> Any:
        if przygotuj is not None:
            przygotuj(self)
        self.accept()
        return QDialog.DialogCode.Accepted

    return _exec


@pytest.fixture(autouse=True)
def _zatwierdzenie_sprawozdania_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Data zatwierdzenia sprawozdania nie może być późniejsza niż dziś. Testy zamknięcia okresu podają daty 2027 r.,
    więc zegar CI nie może tego odmawiać. Podmieniana jest tylko górna granica zatwierdzenia (`_dzis_do_zatwierdzenia`),
    nie zegar miesiąca (`_dzis`): ten steruje `_miesiac_trwa` i rokiem przychodu. Odmowę przyszłości sprawdzają testy,
    które podmieniają zegar same."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date.max)


@pytest.fixture(autouse=True)
def _zamkniecie_okresu_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Okresy obrotowe w testach leżą w latach, które dla zegara CI jeszcze trwają, a `uslugi.ksiegi.zamknij_okres`
    odmawia przed końcem okresu. Odmowę sprawdza `test_zamkniecie_okresu_przed_jego_koncem_odmawia`."""
    from eliczydlo.uslugi import ksiegi

    monkeypatch.setattr(ksiegi, "_dzis", lambda: date.max)


@pytest.fixture(autouse=True)
def _remanent_koncowy_i_zamkniecie_roku_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remanent końcowy na 31.12 roku z testu to spis z przyszłości dla zegara CI, który jeszcze nie minął, a bramka
    roku (`uslugi.kpir.powod_trwania_roku`) odmawia zamknięcia roku przed 31.12. Zegar `uslugi.kpir` stoi po końcu
    roku. Odmowy sprawdzają `test_zapisz_remanent_koncowy_odmawia_daty_przyszlej` w test_kpir_zamkniecie_roku,
    `test_rok_trwa_do_31_12_chyba_ze_dzialalnosc_sie_skonczyla` i `test_zamkniecie_roku_w_trakcie_roku_odmawia_i_nie_zapisuje`."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date.max)


@pytest.fixture(autouse=True)
def _zapis_zaplaty_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapisy zapłat bez rachunku w testach idą z datami 2027 r., a zegar CI stoi w 2026 r. Odmowę daty z przyszłości
    sprawdza `test_zaplata_gotowka_z_przyszlosci_odmowa`, który podmienia zegar sam."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    monkeypatch.setattr(uslugi_kontrahenci, "_dzis", lambda: date.max)


@pytest.fixture(autouse=True)
def _miesiac_zaliczek_zamkniety_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zaliczki wspólników liczą się po końcu miesiąca, a testy liczą miesiące 2027 r., które dla zegara CI
    jeszcze trwają. Odmowę za trwający miesiąc sprawdza `test_miesiac_jeszcze_trwajacy_nie_dostaje_zaliczki`."""
    from eliczydlo.uslugi import spolka_cywilna

    monkeypatch.setattr(spolka_cywilna, "_dzis", lambda: date.max)


@pytest.fixture(autouse=True)
def _dzisiaj_czynnosci_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Czynności cywilnoprawne z datami 2027 r. nie są z przyszłości dla zegara CI, który stoi w 2026 r.
    Adaptery biorą dzień z `uslugi_czynnosci.dzisiaj()`, więc testy zamrażają go na koniec 2027 r.
    Odmowę daty z przyszłości sprawdzają testy usługi i adaptera przez jawne `dzisiaj`."""
    from eliczydlo.uslugi import czynnosci_cywilnoprawne

    monkeypatch.setattr(czynnosci_cywilnoprawne, "dzisiaj", lambda: date(2027, 12, 31))


@pytest.fixture(autouse=True)
def _dzisiaj_zlozen_bez_zegara(monkeypatch: pytest.MonkeyPatch) -> None:
    """Odnotowania złożeń z datami 2027 r. nie są z przyszłości dla zegara CI, który stoi w 2026 r.
    Usługa odnotowania bierze dzień z `uslugi_zlozenia.dzisiaj()`, więc testy zamrażają go na koniec 2028 r.
    Odmowę daty z przyszłości sprawdza `test_odmawia_zlozenia_z_data_z_przyszlosci` przez własne `dzisiaj`."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    monkeypatch.setattr(uslugi_zlozenia, "dzisiaj", lambda: date(2028, 12, 31))


@pytest.fixture(autouse=True)
def _rejestr_podmiotow_pod_tmp(tmp_path_factory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Rejestr podmiotow wskazany na katalog tymczasowy w KAZDYM tescie.

    Bez tego `uslugi.rejestr_podmiotow.sciezka_rejestru` wraca do
    `%APPDATA%/eliczydlo/podmioty.toml`, czyli do PRAWDZIWEGO rejestru
    wlasciciela: test okna karmilby przelacznik podmiotu jego firmami, a
    zielony wynik zalezalby od tego, co ma na dysku ten, kto uruchamia
    testy. `rejestr_podmiotow._bezpieczna_pod_pytest` broni tylko ZAPISU
    — odczyt trzeba odciac tutaj.

    Fixture jest autouse i zwraca sciezke, wiec test, ktory rejestru
    potrzebuje (przelacznik, `+ Dodaj podmiot`), bierze go argumentem i
    dopisuje wpisy, zamiast ustawiac zmienna samemu."""
    plik = tmp_path_factory.mktemp("rejestr") / "podmioty.toml"
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(plik))
    return plik

# ---------------------------------------------------------------------------
# Dwa podmioty obok siebie — JDG i spolka (odbiór)
# ---------------------------------------------------------------------------

#: NIP drugiego podmiotu. Rozny od `NIP_TESTOWY` na kazdej pozycji poza
#: dwiema — porownanie sciezek, ktore myli sie o jedna cyfre, ma tu
#: czerwieniec, a nie przechodzic „na oko".
NIP_TESTOWY_SPOLKA = "1132988888"

#: Data rozpoczecia obu podmiotow fixture'a. Ta sama dla obu CELOWO: gdyby
#: roznily sie data, czesc rozdzielen (nazwa zrzutu niesie znacznik czasu,
#: nie date rozpoczecia) mogloby wyjsc zielono z powodu, ktorego test nie
#: mierzy.
DATA_ROZPOCZECIA_TESTOWA = date(2026, 1, 1)

#: Czym testy wypelniaja pola „DO UZUPELNIENIA" swiezego `config.toml`.
#: Klucz to nazwa pola w pliku, wartosc to napis, ktory ma tam stanac.
#:
#: Wypelnienie idzie przez podmiane `klucz = ""` w TEKSCIE pliku, a nie
#: przez zbudowanie wlasnego configu obok szablonu: podmiot fixture'a ma
#: byc tym samym plikiem, ktory dostaje wlasciciel po `podmiot zaloz`, z
#: uzupelnionymi polami — a nie jego rownolegla wersja, ktora rozjedzie
#: sie z szablonem przy pierwszej jego zmianie.
_UZUPELNIENIA_KONFIGURACJI: dict[str, str] = {
    "adres": "ul. Testowa 1, 00-001 Testowo",
    "kod_urzedu_skarbowego": "0202",
    # siedziba w AdresPol (JPK_KR_PD) i osoba odpowiedzialna za zapisy (D_9)
    "siedziba_wojewodztwo": "pomorskie",
    "siedziba_powiat": "gdanski",
    "siedziba_gmina": "Gdansk",
    "siedziba_miejscowosc": "Gdansk",
    "siedziba_kod_pocztowy": "80-000",
    "siedziba_nr_domu": "1",
    "osoba_odpowiedzialna": "Jan Testowy",
    # galaz JDG
    "imie": "Jan",
    "nazwisko": "Testowy",
    "data_urodzenia": "1990-01-01",
    # klucz kwoty zależy od roku składania; dopełnia go `uzupelnij_braki_konfiguracji`
    "status_vat": "niezarejestrowany",
    # galaz spolki
    "krs": "0000123456",
    "kapital_zakladowy": "5000.00",
    "koniec": "2026-12-31",
    # obie galezie maja `email`, w roznych sekcjach
    "email": "eliczydlo@example.test",
}

def uzupelnij_braki_konfiguracji(plik_config: Path, *, koniec_roku_obrotowego: str | None = None) -> None:
    """Wypelnia w `config.toml` pola, ktore procedura startu zostawia
    puste jako „DO UZUPELNIENIA".

    Bez tego kroku podmiot fixture'a nie jest podmiotem gotowym do pracy,
    tylko podmiotem sprzed pierwszej czynnosci wlasciciela — a test
    izolacji ma mierzyc dwie firmy, ktore program obsluguje, nie dwie
    firmy, ktorym odmawia z tego samego powodu.

    Na koncu pyta `inicjacja.braki_konfiguracji` i ODMAWIA, gdy cos
    zostalo. Pole dopisane kiedys do listy wymaganych ma zatrzymac
    fixture tutaj, z nazwa tego pola — a nie wyjsc pol biegu pozniej jako
    `KonfiguracjaError` w tescie, ktory o konfiguracji nie mowi nic."""
    from eliczydlo.core import config as core_config

    tekst = plik_config.read_text(encoding="utf-8")
    wypelnienia = {
        **_UZUPELNIENIA_KONFIGURACJI,
        f"kwota_przychodu_{inicjacja._rok_skladania_biezacy() - 2}": "12345.67",
    }
    if koniec_roku_obrotowego is not None:
        # Okres otwarty przez test ma inną datę końca niż domyślna z szablonu; koniec pierwszego roku
        # musi być tą samą datą, którą dostaje `ksiegi okres otworz --do`.
        wypelnienia["koniec"] = koniec_roku_obrotowego
    for klucz, wartosc in wypelnienia.items():
        tekst = tekst.replace(f'{klucz} = ""', f'{klucz} = "{wartosc}"')
    plik_config.write_text(tekst, encoding="utf-8")

    cfg = core_config.wczytaj(sciezka_config=plik_config)
    braki = inicjacja.braki_konfiguracji(cfg)
    if braki:
        raise AssertionError(
            f"Fixture nie umie wypelnic pol {', '.join(braki)} w {plik_config}. "
            "Dopisz je do `_UZUPELNIENIA_KONFIGURACJI` w conftest — inaczej "
            "podmiot testowy jest podmiotem, ktoremu program odmawia pracy."
        )

class DwaPodmioty(NamedTuple):
    """Dwie firmy zalozone PROCEDURA, obok siebie.

    `jdg` prowadzi KPiR, `spolka` pelne ksiegi rachunkowe — to nie jest
    ozdoba, tylko scenariusz: JDG obok spolki z o.o. Dwa podmioty tej samej formy
    dowiodlyby izolacji dwoch kopii tego samego, a nie izolacji dwoch
    roznych firm.

    `sekrety_wspolne` jest WSPOLNYM, BEZWZGLEDNYM katalogiem sekretow obu
    — tak wyglada instalacja wlasciciela i tak wyglada `config.toml`
    skopiowany z jednej firmy do drugiej. To jest uklad, w ktorym przeciek
    sekretow jest realny; osobne katalogi sekretow
    rozdzielilyby je bez udzialu kodu, ktory ma to rozdzielac."""

    jdg: inicjacja.WynikZalozenia
    spolka: inicjacja.WynikZalozenia
    rejestr: Path
    sekrety_wspolne: Path

@pytest.fixture(autouse=True)
def _podmiot_zakladany_jak_na_laptopie(monkeypatch: pytest.MonkeyPatch) -> None:
    """Podmioty zakładane w testach dostają układ laptopa: `schtasks` i DPAPI,
    tak jak dotąd.

    Bez tego runner Linuksa dawałby każdemu podmiotowi układ systemd, a testy
    sekretów i harmonogramu, pisane pod DPAPI, czytałyby poświadczenia, których
    proces testowy nie ma. Układ Linuksa sprawdza test szablonu wprost, z
    `zbuduj_config(platforma="linux")`."""
    monkeypatch.setattr(inicjacja, "_platforma_biezaca", lambda: "win32")


@pytest.fixture(autouse=True)
def _zegar_przeksztalcenia(monkeypatch: pytest.MonkeyPatch) -> None:
    """Data wpisu przekształcenia nie może być późniejsza niż dziś. Testy pisane na daty 2027 dostają
    dzisiaj z 2030 roku, żeby nie zależeć od zegara maszyny; test odmowy podmienia zegar sam."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2030, 1, 1))


@pytest.fixture
def dwa_podmioty_jdg_i_spolka(tmp_path, _rejestr_podmiotow_pod_tmp) -> DwaPodmioty:
    """JDG i spolka z o.o. obok siebie: dwa katalogi, dwa `config.toml`,
    dwie bazy, jeden rejestr, jeden wspolny katalog sekretow.

    Oba podmioty powstaja przez `uslugi.inicjacja.zaloz_podmiot`, czyli
    procedure PRODUKCYJNA, a nie przez recznie napisany `Konfiguracja`.
    Fixture zbudowany recznie sprawdzalby, czy kod zgadza sie z ta
    fikstura; ten sprawdza, co dostaje wlasciciel po `podmiot zaloz`."""
    rejestr = _rejestr_podmiotow_pod_tmp
    sekrety_wspolne = tmp_path / "sekrety-wspolne"
    sekrety_wspolne.mkdir()

    def _zaloz(katalog: str, nip: str, nazwa: str, forma: str):
        wynik = inicjacja.zaloz_podmiot(
            tmp_path / katalog,
            kontekst=kontekst_testowy(reason="odbior", nip=nip),
            nip=nip,
            nazwa=nazwa,
            data_rozpoczecia=DATA_ROZPOCZECIA_TESTOWA,
            sekrety_katalog=sekrety_wspolne.as_posix(),
            rejestr=rejestr,
            forma_prawna=forma,
        )
        uzupelnij_braki_konfiguracji(wynik.plik_config)
        return wynik

    jdg = _zaloz("firma-jdg", NIP_TESTOWY, "Firma JDG", "jdg")
    spolka = _zaloz("firma-spolka", NIP_TESTOWY_SPOLKA, "Firma Spolka", "sp_zoo")
    wskaz_osobe_odpowiedzialna(spolka.plik_config)
    return DwaPodmioty(
        jdg=jdg,
        spolka=spolka,
        rejestr=rejestr,
        sekrety_wspolne=sekrety_wspolne,
    )


def wskaz_osobe_odpowiedzialna(plik_config: Path) -> None:
    """Spolka z o.o. prowadzi ksiegi handlowe, wiec przed pierwszym zapisem wskazuje osobe
    odpowiedzialna za ksiegi (UoR art. 14 ust. 4). Bez niej kazdy dekret jest odmawiany."""
    from eliczydlo.core import config as core_config
    from eliczydlo.core import db
    from eliczydlo.ksiegi import osoba

    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(1990, 1, 1))
    finally:
        conn.close()

@pytest.fixture
def atrapa_2027(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """ATRAPA modułu stawek 2027 i reguł rejestru ZUS od 2027-02-01
    (na miejsce prawdziwych, które są w rejestrze). Wartości są
    CELOWO inne niż w `stawki_2026` i w `stawki_2027` (stawka 20%, limit
    odliczenia 250 zł, składki społeczne 100 zł miesięcznie, minimum 450 zł),
    żeby test padał, gdy silnik policzy 2027 modułem 2026 albo modułem 2027
    zamiast atrapy. Nie są danymi podatkowymi. Zwraca moduł atrapy, żeby
    test mógł nadpisać pojedynczą stałą."""
    modul = ModuleType("stawki_2027_atrapa")
    modul.PIT_LINIOWY_STAWKA = Decimal("0.20")  # type: ignore[attr-defined]
    modul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY = Decimal("250.00")  # type: ignore[attr-defined]
    modul.SKLADKI_SPOLECZNE_Z_DZIALALNOSCI = Decimal("100.00")  # type: ignore[attr-defined]
    prawdziwy = stawki.pobierz_modul_stawek

    def pobierz(rok: int) -> ModuleType:
        return modul if rok == 2027 else prawdziwy(rok)

    monkeypatch.setattr(stawki, "pobierz_modul_stawek", pobierz)
    atrapy_regul = tuple(
        rejestr_regul.Regula(
            klucz=klucz,
            wartosc=Decimal(kwota),
            obowiazuje_od=date(2027, 2, 1),
            obowiazuje_do=date(2028, 1, 31),
            zrodlo="ATRAPA TESTOWA, nie jest przepisem ani komunikatem ZUS",
            # Atrapa nie ma prawdziwej podstawy; wskazuje akt płacowy, żeby
            # rejestr dalej spełniał wymóg niepustej podstawy.
            podstawy=(rejestr_regul.Podstawa("DU/2026/1213", "§ 1"),),
        )
        for klucz, kwota in (
            (rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, "450.00"),
            (rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, "5000.00"),
        )
    )
    # Prawdziwe reguły roku składkowego 2027/2028 schodzą: przy dwóch regułach
    # o tym samym początku `obowiazujaca` bierze tę wcześniejszą w rejestrze,
    # czyli prawdziwą, i atrapa nie miałaby wpływu na wynik.
    monkeypatch.setattr(
        rejestr_regul,
        "REGULY",
        tuple(
            r
            for r in rejestr_regul.REGULY
            if not (
                r.klucz
                in {
                    rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
                    rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
                }
                and r.obowiazuje_od >= date(2027, 2, 1)
            )
        )
        + atrapy_regul,
    )
    return modul

if PYSIDE6_DOSTEPNY and os.environ.get("ELICZYDLO_TEST_WATEK") == "zdalny":
    # Na żądanie: istniejące testy ekranów na oknie w trybie zdalnym. Testy
    # importują `WatekBazy` z modułu, a conftest ładuje się przed nimi, więc
    # podmiana nazwy w module wystarcza. Wątek zdalny bierze serwer z bazy
    # testu przez udawane łącze (`tests/udawane_lacze_zdalne.py`).
    from eliczydlo.gui import watek_bazy as _watek_bazy_modul
    from tests.udawane_lacze_zdalne import WatekZdalnyTestowy

    _watek_bazy_modul.WatekBazy = WatekZdalnyTestowy  # type: ignore[misc]
    # Przełączanie podmiotów tworzy nowy wątek fabryką z modułu przełącznika.
    from eliczydlo.gui import przelaczanie as _przelaczanie_modul
    from tests.udawane_lacze_zdalne import utworz_watek_testowy

    _przelaczanie_modul.utworz_watek = utworz_watek_testowy  # type: ignore[assignment]


def czas_pracy_tak(miesiac: str) -> str:
    """Odpowiedź „tak” z uzupełnieniem 0,00 za 12 miesięcy przed `miesiac`, w formacie pola usługi
    (art. 38 ust. 2 pkt 2): wszystkie miesiące wchodzą do średniej."""
    rok, nr = int(miesiac[:4]), int(miesiac[5:7])
    wynik = []
    for wstecz in range(12, 0, -1):
        rok_m, nr_m = divmod(rok * 12 + nr - 1 - wstecz, 12)
        wynik.append(f"{rok_m:04d}-{nr_m + 1:02d}:tak:0,00")
    return ";".join(wynik)


def potwierdz_stawke_cit_testowo(
    conn,
    okres_id: int | None = None,
    *,
    kurs: str = "4.2763",
    ust_1a: bool = False,
    ust_1c: bool = False,
    zyski_kapitalowe: bool = False,
) -> None:
    """Potwierdza warunki stawki 9% bez sieci, dla `okres_id` albo dla każdego
    okresu obrotowego bazy. Atrapa tabeli NBP ogłasza EUR po `kurs` dla każdego
    dnia, o który pyta program, więc kurs trafia w dzień wskazany przez przepis
    (pierwszy dzień roboczy roku okresu). Granica „z przyszłości” w NBP jest
    przesunięta, bo okresy testowe leżą w 2027 r., a zegar CI jest wcześniej."""
    from unittest import mock

    from eliczydlo.kursy import nbp
    from eliczydlo.uslugi import cit as uslugi_cit

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        tresc = (
            '[{"table":"A","no":"001/A/NBP/2027","effectiveDate":"%s",'
            '"rates":[{"currency":"euro","code":"EUR","mid":%s}]}]' % (dzien, kurs)
        )
        return httpx.Response(200, text=tresc)

    klient = httpx.Client(transport=httpx.MockTransport(odpowiedz))
    okresy = (
        [okres_id]
        if okres_id is not None
        else [wiersz[0] for wiersz in conn.execute("SELECT id FROM okres_obrotowy ORDER BY id")]
    )
    wiersz_podmiotu = conn.execute("SELECT entity_id FROM podmiot").fetchone()
    nip = wiersz_podmiotu[0] if wiersz_podmiotu else NIP_TESTOWY
    with mock.patch.object(nbp, "_dzis", lambda: date.max):
        for okres in okresy:
            uslugi_cit.potwierdz_stawke(
                conn,
                kontekst=kontekst_testowy("potwierdzenie warunków stawki 9%", nip=nip),
                okres_id=okres,
                ust_1a=ust_1a,
                ust_1c=ust_1c,
                zyski_kapitalowe=zyski_kapitalowe,
                client=klient,
            )


def wpis_korekty_sprzedazy(conn: sqlite3.Connection, data: str, kwota: str, *, kol5: str = "PL1234567890") -> int:
    """Wpis KPiR korekty sprzedaży, jak zapisuje ją wystawienie: faktura FV i jej korekta FK (typ korekty 1) z
    `kpir_wpis.zrodlo_typ = 'faktura_sprzedazy'`. Kwota ze znakiem, kol. 5 to identyfikator kontrahenta. Numery
    rosną z id w tabeli, więc drugie wywołanie w tej samej bazie nie zderza się z pierwszym."""
    rok = int(data[:4])
    fv = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM faktura_sprzedazy").fetchone()[0]
    fk = fv + 1
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, data_sprzedazy, "
        "usluga_budowlana) VALUES (?, ?, ?, ?, 'FV', ?, ?, 0)",
        (fv, f"FV/{rok}/{fv}", rok, fv, data, data),
    )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, data_sprzedazy, "
        "usluga_budowlana, koryguje_fakture_id, typ_korekty) VALUES (?, ?, ?, ?, 'FK', ?, ?, 0, ?, 1)",
        (fk, f"FK/{rok}/{fk}", rok, fk, data, data, fv),
    )
    kursor = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis, zrodlo_typ, "
        "zrodlo_id, kol11_razem_przychod, kol16_razem_wydatki) "
        "VALUES (?, 1, ?, ?, ?, 'Korekta sprzedaży', 'faktura_sprzedazy', ?, ?, '0')",
        (rok, data[:7], data, kol5, fk, kwota),
    )
    return kursor.lastrowid
