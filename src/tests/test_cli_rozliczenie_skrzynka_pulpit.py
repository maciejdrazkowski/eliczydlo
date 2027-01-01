"""`rozliczenie skrzynka` i `rozliczenie pulpit` z wiersza poleceń —
kryteria odbioru paczek i.

Oba kryteria brzmiały „`python -m eliczydlo rozliczenie skrzynka
--na-dzien … > plik`, potem `grep -c`", a POLECEŃ NIE BYŁO:
`uslugi.skrzynka.skrzynka_pracy` i `uslugi.pulpit.dane_pulpitu` miały
dwóch wołających — okno i pytest. Test składał napis sam i
sam zapisywał plik, czyli mierzył WYTWÓR TESTU, a nie wyjście programu
.

Tutaj dowodem jest to, co program wypisał na wyjście po przejściu przez
`main(argv)` — tą samą drogą, którą uruchamia właściciel. Każde
kryterium ma PARĘ: spółka i jednoosobowa działalność. Bez pary „spółka
nie widzi PIT-36L" dowodziłoby wyłącznie tego, że coś zniknęło, a nie
tego, że zniknęło właściwej formie prawnej.

Rok i dekret są od PRZYPIĘTEGO dnia (`_DZIS`). Skrzynka i pulpit czytają
zegar tylko przez `_staly_zegar`, więc rok nie zależy od dnia biegu testu:
`dane_pulpitu` liczy miesiące bez wpisów wyłącznie względem dnia i dla innego
roku zwraca pustą krotkę (`uslugi/pulpit.py`).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_DZIS = date(2026, 12, 7)
_TERAZ = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
_ROK = _DZIS.year
_MIESIAC = _DZIS.strftime("%Y-%m")
_START = date(_ROK, 1, 1)
_KONIEC = date(_ROK, 12, 31)


@pytest.fixture(autouse=True)
def _staly_zegar(monkeypatch):
    """Skrzynka i pulpit liczą od przypiętego dnia, nie od zegara biegu."""
    for modul in (uslugi_skrzynka, uslugi_pulpit):
        monkeypatch.setattr(modul, "_dzis", lambda: _DZIS)
        monkeypatch.setattr(modul, "_teraz", lambda: _TERAZ)


def _podmiot(katalog: Path, forma: str) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=_START,
        forma_prawna=forma,
    )
    return wynik.plik_config


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z okresem obrotowym, planem kont, kartoteką CIT i JEDNYM
    dekretem sprzedaży pod dzisiejszą datą — wszystko przez CLI, żeby
    droga polecenia była pełna.

    Kartoteka CIT jest częścią stanu wyjściowego, a nie ozdobą: to ona
    odpowiada na pytanie, za które miesiące spółka płaci zaliczkę
    (`uslugi.cit.miesiace_zaliczek`), więc bez niej „Zaliczka CIT" w
    Skrzynce byłaby datą z kalendarza, nie zobowiązaniem tej spółki."""
    plik = _podmiot(tmp_path / "spolka", "sp_zoo")
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", str(_ROK), "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    assert main(["--config", str(plik), "cit", "profil", "ustal",
                 "--od", _START.isoformat(), "--status", "maly",
                 "--zaliczki", "miesieczna",
                 "--podstawa", "przychód roku poprzedniego poniżej limitu"]) == 0
    konto_stawki = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        potwierdz_stawke_cit_testowo(konto_stawki)
    finally:
        konto_stawki.close()
    assert main(["--config", str(plik), "ksiegi", "dekret", "ksieguj",
                 "--data-operacji", _DZIS.isoformat(),
                 "--data-ksiegowania", _DZIS.isoformat(),
                 "--opis", "Faktura sprzedaży 1",
                 "--pozycja", "200:Wn:1230,00",
                 "--pozycja", "700:Ma:1000,00",
                 "--pozycja", "221:Ma:230,00"]) == 0
    return plik


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    return _podmiot(tmp_path / "jdg", "jdg")


def _wyjscie(
    plik: Path, polecenie: list[str], capsys: pytest.CaptureFixture[str]
) -> str:
    assert main(["--config", str(plik), *polecenie]) == 0
    return capsys.readouterr().out


# ---------------------------------------------------------------------
# — Skrzynka pracy
# ---------------------------------------------------------------------


def test_skrzynka_spolki_bez_pit_zus_i_jpk_pkpir(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Kryterium odbioru, pierwsze dwa `grep -c`: zero wystąpień
    `PIT-36L`, `ZUS` i `JPK_PKPiR`, co najmniej jedno `Zaliczka CIT`.

    To są zobowiązania OSOBY FIZYCZNEJ prowadzącej działalność.
    Pokazane spółce nie są drobną pomyłką napisu: właściciel widzi
    wtedy termin zapłaty czegoś, czego ta spółka nie ma prawa zapłacić."""
    wyjscie = _wyjscie(
        spolka, ["rozliczenie", "skrzynka", "--na-dzien", _DZIS.isoformat()], capsys
    )

    assert "PIT-36L" not in wyjscie
    assert "ZUS" not in wyjscie
    assert "JPK_PKPiR" not in wyjscie
    assert "Zaliczka CIT" in wyjscie
    # Spółka bez profilu VAT nie ma obowiązku JPK_KR_PD za 2026, a termin tego pliku
    # ma datę z okresu. Żadna pozycja nie każe więc „zlozenia dodaj” bez daty.
    assert wyjscie.count("zlozenia dodaj") == 0


def test_skrzynka_jednoosobowej_dzialalnosci_bez_zmiany(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Para poprzedniego: liczby odwrotne. Bez niej „spółka nie widzi
    PIT-36L" mogłoby znaczyć, że terminarz przestał liczyć KOMPLETNIE. Forma liniowa
    jest w profilu, bo bez profilu program nie podstawia PIT-36L (`test_skrzynka_jdg_bez_profilu`)."""
    assert main(["--config", str(jdg), "podatki", "profil", "zapisz", "--od", _START.isoformat(),
                 "--forma-opodatkowania", "liniowy", "--status-vat", "niezarejestrowany",
                 "--czestotliwosc-jpk", "miesieczna", "--kod-urzedu-skarbowego", "1471",
                 "--nazwa-urzedu", "Urząd Skarbowy Testowy",
                 "--adres-urzedu", "ul. Testowa 1, 00-001 Warszawa"]) == 0
    capsys.readouterr()
    wyjscie = _wyjscie(
        jdg, ["rozliczenie", "skrzynka", "--na-dzien", _DZIS.isoformat()], capsys
    )

    assert "PIT-36L" in wyjscie
    assert "JPK_PKPiR" in wyjscie
    assert "Zaliczka CIT" not in wyjscie


def test_skrzynka_jdg_bez_profilu_nie_podstawia_pit_36l(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bez profilu nie ma formy, a z nią wzoru: program nie wpisuje PIT-36L za domyślnie. Pozycja
    braku mówi, czego brakuje, i podaje polecenie profilu."""
    wyjscie = _wyjscie(
        jdg, ["rozliczenie", "skrzynka", "--na-dzien", _DZIS.isoformat()], capsys
    )

    # Brak opisuje wszystkie trzy wzory jako możliwość, ale żadnej pozycji zeznania ani zaliczki nie nazywa.
    assert "Zeznanie PIT-36L" not in wyjscie
    assert "Zaliczka PIT-36L" not in wyjscie
    assert "Zeznanie roczne za 2026" in wyjscie
    assert "podatki profil zapisz" in wyjscie


def _zdarzen(plik: Path) -> int:
    """Wierszy w `dziennik_zdarzen` — dowód „czysty odczyt" bierze się
    stąd, a nie ze zdania w docstringu usługi."""
    from eliczydlo.core import db

    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return int(
            conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
        )
    finally:
        conn.close()


def test_skrzynka_wypisuje_liczniki_i_nie_dopisuje_do_dziennika(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Czysty odczyt: po poleceniu w `dziennik_zdarzen` ma być tyle samo
    wierszy, co przed nim.

    Kontrakt `skrzynka_pracy` mówi „NIC nie mutuje" — zdanie w
    docstringu nie jest dowodem (reguła twarda 3), więc dowodem jest tu
    SELECT przed i po."""
    przed = _zdarzen(spolka)

    wyjscie = _wyjscie(
        spolka, ["rozliczenie", "skrzynka", "--na-dzien", _DZIS.isoformat()], capsys
    )

    assert "Skrzynka pracy — okres" in wyjscie
    assert "Liczniki: Wszystkie" in wyjscie
    assert _zdarzen(spolka) == przed


# ---------------------------------------------------------------------
# — Pulpit
# ---------------------------------------------------------------------


def test_pulpit_spolki_nie_wykazuje_miesiaca_z_dekretem_jako_pustego(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Kryterium odbioru: miesiąc, w którym dekret ISTNIEJE, nie może
    być wykazany jako miesiąc bez wpisów.

    Do Pulpit spółki liczył luki po tabeli `kpir_wpis`, której
    spółka nie zapełnia — więc każdy miesiąc roku był tam „pusty",
    także ten z dekretem."""
    wyjscie = _wyjscie(spolka, ["rozliczenie", "pulpit", "--rok", str(_ROK)], capsys)

    assert "Miesiące bez dekretów" in wyjscie
    assert _MIESIAC not in _sekcja_bez_wpisow(wyjscie)
    assert "PIT-36L" not in wyjscie


def test_pulpit_jednoosobowej_dzialalnosci_liczy_wpisy_nie_dekrety(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Para poprzedniego: ten sam Pulpit na torze podatkowej księgi.

    Bez wpisu w KPiR bieżący miesiąc JEST luką — i ma nią zostać, bo
    zmiana dotyczyła spółki, a nie jednoosobowej działalności."""
    wyjscie = _wyjscie(jdg, ["rozliczenie", "pulpit", "--rok", str(_ROK)], capsys)

    assert "Miesiące bez wpisów" in wyjscie
    assert _MIESIAC in _sekcja_bez_wpisow(wyjscie)
    assert "PIT-36L" in wyjscie


def test_pulpit_roku_innego_niz_biezacy_nie_wypisuje_zera_luk(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Rok 2025 przy dzisiejszej dacie 2026: luk nie liczono. Nagłówek „Miesiące bez wpisów (0)” czytałby się
    jak „brak luk”, a to nieprawda. Terminal ma pisać ten sam napis co okno i strona (`NAPIS_LUK_NIE_LICZONYCH`)."""
    wyjscie = _wyjscie(jdg, ["rozliczenie", "pulpit", "--rok", "2025"], capsys)

    assert uslugi_pulpit.NAPIS_LUK_NIE_LICZONYCH in wyjscie
    assert "Miesiące bez" not in wyjscie


def _sekcja_bez_wpisow(wyjscie: str) -> str:
    """Sam blok miesięcy — od nagłówka „Miesiące bez …" do następnego
    nagłówka. Szukanie miesiąca w CAŁYM wydruku trafiałoby też w listę
    terminów, czyli mierzyłoby co innego niż kryterium."""
    linie = wyjscie.splitlines()
    poczatek = next(
        i for i, linia in enumerate(linie) if linia.startswith("Miesiące bez ")
    )
    koniec = next(
        (
            i
            for i in range(poczatek + 1, len(linie))
            if linie[i] and not linie[i].startswith(" ")
        ),
        len(linie),
    )
    return "\n".join(linie[poczatek:koniec])


def test_pulpit_spolki_bez_okresu_wypisuje_powod_niepelnych_terminow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reguła twarda 4: okno pokazuje pod kartą terminów pigułkę z
    `DanePulpitu.terminy_uwaga` (dlaczego lista jest niepełna — brak
    okresu obrotowego, brak kartoteki CIT); terminal ma wypisać to samo
    zdanie, inaczej pusta lista czyta się jak „nic nie czeka".

    Odbiór zmierzył, że `rozliczenie pulpit` tego pola nie drukował
    (`__main__.py::_polecenie_rozliczenie_pulpit`). Mutacja: usunięcie
    `print` uwagi czerwieni ten test."""
    plik = _podmiot(tmp_path / "spolka-bez-okresu", "sp_zoo")

    wyjscie = _wyjscie(plik, ["rozliczenie", "pulpit", "--rok", str(_ROK)], capsys)

    assert "Uwaga:" in wyjscie
    assert "okres" in wyjscie.lower()
    assert "Traceback" not in wyjscie


def test_zdarzenia_dodaj_wykreslenie_z_cli_zapisuje_date_w_dzienniku(spolka: Path) -> None:
    """`zdarzenia dodaj --rodzaj wykreslenie` zapisuje datę wykreślenia w dzienniku, tym
    samym wpisem co okno i strona. Sprawdza skutek w bazie, nie kod wyjścia."""
    assert main([
        "--config", str(spolka), "zdarzenia", "dodaj",
        "--rodzaj", "wykreslenie", "--data", _DZIS.isoformat(),
    ]) == 0
    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        wpisy = uslugi_zdarzenia.odczytaj(conn, "wykreslenie")
    finally:
        conn.close()
    assert [z.data for z in wpisy] == [_DZIS]
