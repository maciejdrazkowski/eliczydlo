"""Skrzynka pracy SPÓŁKI —  

Na świeżej bazie spółki, `dzisiaj =
2026-08-15`, Skrzynka dawała w Skrzynce trzy terminy i wszystkie trzy były CUDZE:

    cel=Podatki i deklaracje  tytul=Składka ZUS i zaliczka PIT-36L za poprzedni miesiąc
    cel=Podatki i deklaracje  tytul=JPK_V7 i wpłata VAT za poprzedni miesiąc
    cel=Podatki i deklaracje  tytul=JPK_PKPiR za 2026 r. — wysyłka do urzędu skarbowego

Spółka z o.o. nie płaci składki ZUS przedsiębiorcy, nie składa PIT-36L i
nie prowadzi podatkowej księgi przychodów i rozchodów, więc dwa z tych
trzech wierszy były zwykłą nieprawdą — a własnych terminów (zaliczka CIT,
CIT-8, sprawozdanie finansowe) nie dostawała żadnych. To jest.
Do tego naprawa przy miesiącu gotowym do zamknięcia brzmiała
`python -m eliczydlo kpir zamknij --okres …`, czyli wskazywała
polecenie, które spółce ODMÓWI, a siódme źródło liczyło jej
kartę rozliczenia rocznego osoby fizycznej.

Ten plik mierzy pięć rzeczy zamówionych i dwie
dodatkowe:

1. Skrzynka spółki nie zawiera napisu „PIT-36L", „ZUS" ani „JPK_PKPiR".
2. Zawiera pozycję „Zaliczka CIT".
3. Żadna pozycja spółki nie niesie w `naprawa` napisu „kpir zamknij".
4. Baza BEZ otwartego okresu obrotowego daje DOKŁADNIE JEDNĄ pozycję
   ostrzegawczą o niepoliczalnych terminach CIT — nie pustą listę i nie
   datę wziętą z kalendarza.
5. `terminarz/model.py` nie zawiera napisu `rodzaj_ksiegi` ani
   `forma_prawna`.
6. KAŻDA podpowiedź naprawy w Skrzynce spółki jest poleceniem, które
   parser `__main__.py` zna — sprawdzane przez `main([..., "--help"])`,
   czyli przez ten sam parser, na który trafi właściciel.
7. Kryterium odbioru z założeń, liczone na TREŚCI PLIKU wyjścia: zero
   trafień „PIT-36L|ZUS|JPK_PKPiR", co najmniej jedno „Zaliczka CIT",
   co najmniej dwa „zlozenia dodaj" — i liczby odwrotne na bazie
   jednoosobowej działalności.

Podmiot jest SYNTETYCZNĄ SPÓŁKĄ założoną procedurą startu
(`uslugi.inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`), nie
ręcznie sklejoną `Konfiguracja` — ten sam powód co w
`test_uslugi_rozliczenie_spolka.py`: gałąź `sp_zoo` szablonu
`config.toml` nie ma sekcji `[podatnik]`, więc test na ręcznej
konfiguracji przechodziłby tam, gdzie program się wywraca.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import (
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    PESEL_WLASCICIELA_TESTOWY,
    kontekst_testowy,
    potwierdz_stawke_cit_testowo,
)

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
# Dzień pomiaru — ten sam, którym zmierzono lukę.
_DZISIAJ = date(2026, 8, 15)
_OKRES = "2026-08"

#: Napisy z toru osoby fizycznej. Ani jeden nie ma prawa pojawić się na
#: ekranie spółki — patrz docstring modułu.
_NAPISY_CUDZE = ("PIT-36L", "ZUS", "JPK_PKPiR")


class Podmiot:
    def __init__(
        self,
        cfg: Konfiguracja,
        conn: sqlite3.Connection,
        plik_config: Path,
        nip: str,
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.plik_config = plik_config
        self.nip = nip


def _zaloz(
    tmp_path: Path, forma_prawna: str, nazwa_katalogu: str, nip: str
) -> Podmiot:
    """Każdy podmiot z WŁASNYM NIP-em: rejestr podmiotów odmawia drugiej
    bazy na tym samym numerze, a jeden test porównuje spółkę z jednoosobową
    działalnością w tej samej piaskownicy."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / nazwa_katalogu,
        kontekst=kontekst_testowy("założenie podmiotu", nip=nip),
        nip=nip,
        nazwa=f"Testowy podmiot {forma_prawna}",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    return Podmiot(cfg, db.polacz(wynik.sciezka_bazy), wynik.plik_config, nip)


def _ustal_kartoteke(
    podmiot: Podmiot, czestotliwosc: str, *, obowiazuje_od: date = _START, status_podatnika: str = "maly"
) -> None:
    """Kartoteka podatkowa spółki — od warunek konieczny
    tego, żeby program w ogóle znał termin zaliczki CIT."""
    uslugi_cit.ustal_profil(
        podmiot.conn,
        kontekst=kontekst_testowy("kartoteka CIT", nip=podmiot.nip),
        obowiazuje_od=obowiazuje_od,
        status_podatnika=status_podatnika,  # type: ignore[arg-type]
        czestotliwosc_zaliczek=czestotliwosc,  # type: ignore[arg-type]
        podstawa="przychód roku poprzedniego poniżej limitu — uchwała nr 1",
    )
    potwierdz_stawke_cit_testowo(podmiot.conn)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z OTWARTYM okresem obrotowym 2026, zasianym planem kont i
    kartoteką podatkową na zaliczkach MIESIĘCZNYCH — podmiot, któremu
    program ma już czym odpowiedzieć."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        podmiot.conn, kontekst=kontekst, obowiazuje_od=_START
    )
    _ustal_kartoteke(podmiot, "miesieczna")
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def spolka_bez_okresu(tmp_path: Path):
    """Spółka BEZ okresu obrotowego — stan bazy tuż po `podmiot zaloz`."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka-bez-okresu", NIP_TESTOWY_SPOLKA)
    # Program nie zgaduje statusu VAT (config startu zostawia go pusty), więc profil mówi wprost: niezarejestrowana.
    _profil_vat_spolki(podmiot, "miesieczna", status_vat="niezarejestrowany")
    yield podmiot
    podmiot.conn.close()


def _spolka_po_pierwszym_roku(tmp_path: Path, nazwa: str, status_podatnika: str):
    """Spółka w LUTYM 2026 z ZAKOŃCZONYM i ZAPIECZĘTOWANYM okresem 2025
    oraz otwartym 2026 — stan, w którym obowiązek złożenia CIT-8 i
    sporządzenia sprawozdania jest realny.

    Ten podmiot istnieje przez: do terminy roczne
    liczyły się wyłącznie z okresu OTWARTEGO zawierającego dziś, więc
    znikały z ekranu dokładnie wtedy, gdy stawały się prawdziwe."""
    podmiot = _zaloz(tmp_path, "sp_zoo", nazwa, NIP_TESTOWY_SPOLKA)
    _profil_vat_spolki(
        podmiot, "miesieczna", status_vat="niezarejestrowany", obowiazuje_od=date(2025, 1, 1)
    )
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.zasiej_plan_kont(
        podmiot.conn, kontekst=kontekst, obowiazuje_od=date(2025, 1, 1)
    )
    okres_2025 = uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn,
        kontekst=kontekst,
        nazwa="2025",
        data_od=date(2025, 1, 1),
        data_do=date(2025, 12, 31),
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=date(2025, 1, 1))
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        podmiot.conn,
        kontekst=kontekst,
        obowiazuje_od=date(2025, 1, 1),
        uchwala_data=date(2024, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2024 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.zamknij_okres(podmiot.conn, kontekst=kontekst, okres_id=okres_2025)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=_START)
    _ustal_kartoteke(podmiot, "miesieczna", obowiazuje_od=date(2025, 1, 1), status_podatnika=status_podatnika)
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def spolka_po_pierwszym_roku(tmp_path: Path):
    yield from _spolka_po_pierwszym_roku(tmp_path, "spolka-po-roku", "maly")


@pytest.fixture
def spolka_ryczalt_po_roku(tmp_path: Path):
    yield from _spolka_po_pierwszym_roku(tmp_path, "spolka-ryczalt-po-roku", "ryczalt")


@pytest.fixture
def spolka_kwartalna(tmp_path: Path):
    """Ta sama spółka, INNA kartoteka: zaliczki KWARTALNE (art. 25 ust.
    1b ustawy o CIT) — para kontrolna dla."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka-kwartalna", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        podmiot.conn, kontekst=kontekst, obowiazuje_od=_START
    )
    _ustal_kartoteke(podmiot, "kwartalna")
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def spolka_bez_kartoteki(tmp_path: Path):
    """Spółka z okresem obrotowym, ale BEZ kartoteki podatkowej — stan,
    w którym program nie wie, czy zaliczki są miesięczne, czy
    kwartalne."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka-bez-kartoteki", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        podmiot.conn, kontekst=kontekst, obowiazuje_od=_START
    )
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    """Jednoosobowa działalność — druga gałąź tej samej funkcji."""
    podmiot = _zaloz(tmp_path, "jdg", "jdg", NIP_TESTOWY)
    yield podmiot
    podmiot.conn.close()


def _skrzynka(podmiot: Podmiot) -> uslugi_skrzynka.Skrzynka:
    return _skrzynka_w_dniu(podmiot, _DZISIAJ)


def test_ryczalt_nie_ma_cit8_ani_zaliczek_cit_w_skrzynce(spolka_ryczalt_po_roku: Podmiot) -> None:
    """Spółka na ryczałcie od dochodów spółek (art. 28h ust. 1 ustawy o CIT) nie ma CIT-8 ani zaliczek CIT. Zamiast CIT-8
    ma CIT-8E za 2025 (art. 28r ust. 1), termin 31.03.2026. Brak zaliczek to fakt, który program zna, więc nie jest
    pozycją „Zablokowane" i nie zostaje w Skrzynce na stałe."""
    pozycje = _skrzynka_w_dniu(spolka_ryczalt_po_roku, date(2026, 2, 10)).pozycje
    tytuly = [p.tytul for p in pozycje]

    assert not [t for t in tytuly if t.startswith("CIT-8 za okres obrotowy")], tytuly
    assert not [t for t in tytuly if t.startswith("Brak kolejnej zaliczki CIT")], tytuly
    assert not [p for p in pozycje if p.kategoria == "Zablokowane" and "ryczałt" in p.tytul.lower()], tytuly
    cit8e = [p for p in pozycje if p.tytul.startswith("CIT-8E za 2025 r.")]
    assert len(cit8e) == 1
    assert cit8e[0].termin == date(2026, 3, 31)


def _skrzynka_w_dniu(podmiot: Podmiot, dzisiaj: date) -> uslugi_skrzynka.Skrzynka:
    """Skrzynka policzona na wskazany dzień — terminy roczne zależą od
    tego, czy okres obrotowy zdążył się skończyć, więc dzień
    pomiaru jest tu treścią testu, nie ozdobą."""
    okres = f"{dzisiaj.year:04d}-{dzisiaj.month:02d}"
    return uslugi_skrzynka.skrzynka_pracy(
        podmiot.cfg, podmiot.conn, dzisiaj=dzisiaj, okres=okres, rok=dzisiaj.year
    )


def _zrzut(skrzynka: uslugi_skrzynka.Skrzynka) -> str:
    """Treść Skrzynki jako PLIK — dowodem kryterium odbioru jest tekst
    wyjścia porównywalny bajt po bajcie, nie wygląd ekranu."""
    linie: list[str] = []
    for pozycja in skrzynka.pozycje:
        linie.append(f"cel={pozycja.cel_nawigacji}  tytul={pozycja.tytul}")
        linie.append(f"zdanie={pozycja.zdanie}")
        linie.append(f"naprawa={pozycja.naprawa}")
    for nazwa, blad in skrzynka.bledy_zrodel:
        linie.append(f"blad-zrodla={nazwa}: {blad}")
    return "\n".join(linie) + "\n"


# ---------------------------------------------------------------------
# 1–2. Terminy: cudzych nie ma, własne są
# ---------------------------------------------------------------------


def test_skrzynka_spolki_bez_terminow_osoby_fizycznej(spolka: Podmiot) -> None:
    """Wcześniej ta asercja była CZERWONA:
    piaskownica zwracała dokładnie te trzy napisy."""
    zrzut = _zrzut(_skrzynka(spolka))
    trafienia = [napis for napis in _NAPISY_CUDZE if napis in zrzut]
    assert trafienia == [], (
        "Skrzynka spółki niesie terminy toru osoby fizycznej: "
        f"{trafienia}\n---\n{zrzut}"
    )


def test_skrzynka_spolki_ma_zaliczke_cit(spolka: Podmiot) -> None:
    """Art. 25 ust. 1a ustawy o CIT."""
    tytuly = [p.tytul for p in _skrzynka(spolka).pozycje]
    assert any("Zaliczka CIT" in t for t in tytuly), tytuly


def test_skrzynka_spolki_ma_termin_cit8_z_zakonczonego_okresu(
    spolka_po_pierwszym_roku: Podmiot,
) -> None:
    """Wymaganie po poprawce data CIT-8 liczy się z `data_do`
    ostatniego ZAKOŃCZONEGO okresu (31.12.2025 → koniec trzeciego
    miesiąca, 31.03.2026), a nie z kalendarzowego 30 kwietnia toru KPiR
    i nie z okresu, który dopiero trwa.

    Okres 2025 jest tu ZAPIECZĘTOWANY — i to jest sedno:
    stan „zamknięty" nie unieważnia terminu, tylko go uprawdopodabnia.

    MUTACJA-DOWOD: powrót do `okres if okres.status == "otwarty"`
    liczonego z `okres_dla_daty(conn, dzisiaj)` czerwieni ten test na
    asercji `len(pozycje) == 1` (0 zamiast 1): 10.02.2026 należy do
    okresu 2026, którego CIT-8 przypada dopiero 31.03.2027, więc stary
    kod pokazywał termin ZA ROK BIEŻĄCY albo nic."""
    pozycje = [
        p
        for p in _skrzynka_w_dniu(spolka_po_pierwszym_roku, date(2026, 2, 10)).pozycje
        if "CIT-8" in p.tytul
    ]
    assert len(pozycje) == 1, [
        p.tytul
        for p in _skrzynka_w_dniu(spolka_po_pierwszym_roku, date(2026, 2, 10)).pozycje
    ]
    assert pozycje[0].termin == date(2026, 3, 31), pozycje[0]
    assert "2025" in pozycje[0].tytul, pozycje[0].tytul


def test_termin_sprawozdania_liczy_sie_inna_regula_niz_cit8() -> None:
    """ i dwie podstawy prawne, dwie daty, jedna bez
    przesunięcia.

    Rok obrotowy kończący się 30.09: CIT-8 do końca TRZECIEGO MIESIĄCA
    (art. 27 ust. 1 ustawy o CIT) = 31.12; sprawozdanie „w ciągu 3
    miesięcy od dnia bilansowego" (art. 52 ust. 1 ustawy o
    rachunkowości) = 30.12. Jedna data na oba obowiązki była tu do 
    i była błędem o jeden dzień w stronę „jeszcze masz czas".

    MUTACJA-DOWOD: zastąpienie `_termin_sprawozdania` wywołaniem
    `_termin_cit8` czerwieni ten test na asercji `!= termin_cit8`."""
    dzien_bilansowy = date(2026, 9, 30)

    assert uslugi_skrzynka._termin_cit8(dzien_bilansowy) == date(2026, 12, 31)
    assert uslugi_skrzynka._termin_sprawozdania(dzien_bilansowy) == date(2026, 12, 30)


def test_termin_sprawozdania_nie_przesuwa_sie_na_dzien_roboczy() -> None:
    """ art. 12 Ordynacji podatkowej dotyczy terminów
    PODATKOWYCH. Sprawozdanie finansowe jest obowiązkiem z ustawy o
    rachunkowości, więc termin przypadający w sobotę zostaje w sobocie —
    przesunięcie na poniedziałek byłoby błędem w stronę „jeszcze masz
    czas".

    Rok obrotowy 01.03.2025–28.02.2026: sprawozdanie 28.05.2026
    (czwartek), a dla roku kończącego się 30.11.2025 — 28.02.2026, czyli
    SOBOTA. Bierzemy ten drugi.

    Ten test pilnuje samej reguły `najblizsze`: sprawozdanie bez przesunięcia zostaje w sobocie. Pozycję
    w `_terminy_spolki` pilnuje `test_sprawozdanie_spolki_nie_przesuwa_sie_w_terminach_podmiotu` na końcu pliku."""
    ustawowa = uslugi_skrzynka._termin_sprawozdania(date(2025, 11, 30))
    assert ustawowa == date(2026, 2, 28)
    assert ustawowa.weekday() == 5, "pomiar stracił sens — to już nie sobota"

    terminy = terminarz_model.najblizsze(
        date(2026, 1, 1),
        reguly_cykliczne=(),
        terminy_jednorazowe=(),
        terminy_jednorazowe_nieprzesuwane=((ustawowa, "Sprawozdanie finansowe"),),
    )

    assert [t.data for t in terminy] == [date(2026, 2, 28)], terminy
    assert terminy[0].data_ustawowa == date(2026, 2, 28)


def test_skrzynka_spolki_ma_termin_sprawozdania_bez_pozycji_jpk_kr_bez_daty(
    spolka_po_pierwszym_roku: Podmiot,
) -> None:
    """Sprawozdanie ma termin i zdanie, że program go nie wytwarza. JPK_KR_PD
    nie wisi już jako pozycja bez daty: spółka z profilem VAT niezarejestrowana
    nie ma obowiązku za 2026, a termin liczy `_terminy_jpk_kr_pd`."""
    pozycje = _skrzynka_w_dniu(spolka_po_pierwszym_roku, date(2026, 2, 10)).pozycje
    sprawozdanie = [p for p in pozycje if "Sprawozdanie finansowe" in p.tytul]
    assert len(sprawozdanie) == 1, [p.tytul for p in pozycje]
    assert sprawozdanie[0].termin == date(2026, 3, 31), sprawozdanie[0]
    assert "zlozenia dodaj" in sprawozdanie[0].zdanie, sprawozdanie[0]
    assert [p.tytul for p in pozycje if "JPK_KR_PD" in p.tytul] == []


# ---------------------------------------------------------------------
# 2a. Zaliczka CIT wedle KARTOTEKI, nie wedle kalendarza 
# ---------------------------------------------------------------------


def test_kwartalnik_nie_dostaje_terminu_zaliczki_za_sierpien(
    spolka_kwartalna: Podmiot,
) -> None:
    """ reguła twarda 5. Spółka na zaliczkach KWARTALNYCH płaci za
    marzec, czerwiec, wrzesień i grudzień — a nie co miesiąc.

    15.08.2026 najbliższą zaliczką jest ta za WRZESIEŃ (termin
    20.10.2026), a nie za lipiec z terminem 20.08.2026. Do 
    zaliczka szła przez `najblizsze` jako reguła cykliczna co miesiąc i
    kwartalnik dostawał termin 20. dnia KAŻDEGO miesiąca — datę wymyśloną.

    MUTACJA-DOWOD: podanie `REGULA_ZALICZKA_CIT` z powrotem jako
    reguły cyklicznej w `_terminy_spolki` czerwieni ten test na asercji
    `terminy[0].data == date(2026, 10, 20)` (dostaje 2026-08-20)."""
    terminy = [
        t
        for t in uslugi_skrzynka.terminy_podmiotu(
            spolka_kwartalna.cfg, spolka_kwartalna.conn, _DZISIAJ
        )
        if "Zaliczka CIT" in t.opis
    ]

    assert len(terminy) == 1, [t.opis for t in terminy]
    assert terminy[0].data == date(2026, 10, 20), terminy[0]
    assert "2026-09" in terminy[0].opis, terminy[0].opis


def test_miesiecznik_dostaje_termin_zaliczki_za_lipiec(spolka: Podmiot) -> None:
    """Para kontrolna testu wyżej: ta sama data, ta sama baza, INNA
    kartoteka — i termin jest. Bez tej pary poprzedni test dowodziłby
    tylko, że zaliczka zniknęła."""
    terminy = [
        t
        for t in uslugi_skrzynka.terminy_podmiotu(spolka.cfg, spolka.conn, _DZISIAJ)
        if "Zaliczka CIT" in t.opis
    ]

    assert len(terminy) == 1, [t.opis for t in terminy]
    assert terminy[0].data == date(2026, 8, 20), terminy[0]
    assert "2026-07" in terminy[0].opis, terminy[0].opis


def test_spolka_bez_statusu_vat_nie_ma_zgadnietego_terminu_jpk_v7_jest_brak(
    spolka_bez_kartoteki: Podmiot,
) -> None:
    """Status VAT w configu pusty, kartoteki brak: JPK_V7 nie dostaje zgadniętego terminu, tylko jeden
    brak z naprawą kartoteki spółki. Najbliższy termin JPK_V7 to 25.08.2026, więc okres to lipiec 2026."""
    assert not any("JPK_V7" in t.opis for t in _terminy(spolka_bez_kartoteki, _DZISIAJ))
    pozycje = _skrzynka(spolka_bez_kartoteki).pozycje
    assert [p for p in pozycje if p.termin is not None and "JPK_V7" in p.tytul] == []
    braki = [p for p in pozycje if p.identyfikator == "termin:jpk-vat-nieustalony:2026-07"]
    assert len(braki) == 1, [p.identyfikator for p in pozycje]
    assert braki[0].kategoria == "Zablokowane"
    assert braki[0].termin is None
    assert "vat-spolki ustal" in braki[0].naprawa, braki[0].naprawa
    assert "podatki profil" not in braki[0].naprawa
    assert braki[0].zdanie.startswith("Kartoteka statusu VAT spółki nie mówi")


def test_spolka_z_przyczyna_w_opisie_dostaje_usun_przyczyne_a_nie_rade_kartoteki(
    spolka_bez_kartoteki: Podmiot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Brak JPK_V7 z przyczyną w opisie (`powod` z `jpk_dotyczy_okresu_z_powodem`, tu podstawiony): przyczyna
    siedzi w danych korekt, więc naprawa każe ją usunąć, a nie wpisywać kartotekę przez `vat-spolki ustal`.
    Rada kartoteki zostaje tam, gdzie przyczyny nie ma (test wyżej)."""
    przyczyna = "test: korekta bez daty wpisu"
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu_z_powodem", lambda *_a, **_k: (None, przyczyna))

    pozycje = _skrzynka(spolka_bez_kartoteki).pozycje

    braki = [p for p in pozycje if p.identyfikator == "termin:jpk-vat-nieustalony:2026-07"]
    assert len(braki) == 1, [p.identyfikator for p in pozycje]
    assert braki[0].naprawa == "Usuń przyczynę podaną w opisie i sprawdź ponownie."
    assert przyczyna in braki[0].zdanie


def test_bez_kartoteki_zaden_termin_zaliczki_tylko_powod(
    spolka_bez_kartoteki: Podmiot,
) -> None:
    """ od strony braku: bez kartoteki program NIE WIE, czy spółka
    płaci miesięcznie, czy kwartalnie — więc nie wpisuje żadnej daty i
    mówi, czego mu brakuje (reguła twarda 5).

    MUTACJA-DOWOD: zastąpienie gałęzi `podatki.profil_cit_nieustalony`
    zwrotem terminu 20. dnia następnego miesiąca czerwieni ten test na
    asercji `terminy == []`."""
    terminy = [
        t
        for t in uslugi_skrzynka.terminy_podmiotu(
            spolka_bez_kartoteki.cfg, spolka_bez_kartoteki.conn, _DZISIAJ
        )
        if "Zaliczka CIT" in t.opis
    ]
    assert terminy == [], terminy

    uwaga = uslugi_skrzynka.uwaga_terminow(
        spolka_bez_kartoteki.cfg, spolka_bez_kartoteki.conn, _DZISIAJ
    )
    assert "kwartalnie" in uwaga, uwaga

    pozycje = _skrzynka(spolka_bez_kartoteki).pozycje
    braki = [p for p in pozycje if p.identyfikator == "termin:brak-kartoteki-cit"]
    assert len(braki) == 1, [p.identyfikator for p in pozycje]
    assert braki[0].termin is None, braki[0]
    assert "cit profil ustal" in braki[0].naprawa, braki[0].naprawa
    # Ręcznie: brak kartoteki CIT prowadzi na ekran Podatek CIT (klucz `cit`), nie na VAT i JPK.
    assert braki[0].cel_nawigacji == "Podatek CIT", braki[0].cel_nawigacji


def test_zadne_zrodlo_skrzynki_nie_odmawia_spolce(spolka: Podmiot) -> None:
    """Luka od strony skutku. Siódme źródło liczy rozliczenie roczne
    OSOBY FIZYCZNEJ i od odmawia spółce — a odmowa źródła nie
    jest tu drobiazgiem: ląduje w `bledy_zrodel`, czyli w zdaniu „nie
    udało się sprawdzić" na ekranie, przy pozycji, której spółka i tak nie
    miała prawa zobaczyć. Warunek ma stać PRZED wywołaniem."""
    skrzynka = _skrzynka(spolka)
    assert skrzynka.bledy_zrodel == (), skrzynka.bledy_zrodel
    assert [p for p in skrzynka.pozycje if p.zrodlo == "Rozliczenie roczne"] == []


def test_skrzynka_jdg_zachowuje_swoje_terminy(jdg: Podmiot) -> None:
    """Druga gałąź tego samego warunku: jednoosobowa działalność ma
    dostać DOKŁADNIE to, co dostawała dotąd."""
    zrzut = _zrzut(_skrzynka(jdg))
    for napis in _NAPISY_CUDZE:
        assert napis in zrzut, (napis, zrzut)
    assert "Zaliczka CIT" not in zrzut, zrzut


# ---------------------------------------------------------------------
# 3 + 6. Podpowiedź naprawy wskazuje polecenie, które ISTNIEJE
# ---------------------------------------------------------------------


def test_zadna_naprawa_spolki_nie_wola_kpir_zamknij(spolka: Podmiot) -> None:
    """Żadna naprawa spółki nie woła `kpir zamknij`."""
    winne = [p for p in _skrzynka(spolka).pozycje if "kpir zamknij" in p.naprawa]
    assert winne == [], winne


def _profil_vat_spolki(
    podmiot: Podmiot, czestotliwosc: str, *, status_vat: str = "czynny", obowiazuje_od: date = _START
) -> None:
    podatki_profil.zapisz(
        podmiot.conn,
        obowiazuje_od=obowiazuje_od,
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _terminy_jpk_kr_pd(podmiot: Podmiot) -> list[tuple[date, str]]:
    return [
        (t.data, t.opis.split(":")[0])
        for t in uslugi_skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, _DZISIAJ_GRUDZIEN)
        if t.opis.startswith("JPK_KR_PD")
    ]


_DZISIAJ_GRUDZIEN = date(2026, 12, 15)


def test_jpk_kr_pd_v7m_2026_termin_przesuniety_na_poniedzialek(spolka: Podmiot) -> None:
    # Ręcznie: okres 2026 kończy się 31.12.2026, koniec 7. miesiąca to 31.07.2027
    # (sobota), więc przesunięcie na poniedziałek 2.08.2027 (art. 12 Ordynacji podatkowej).
    _profil_vat_spolki(spolka, "miesieczna")
    assert _terminy_jpk_kr_pd(spolka) == [(date(2027, 8, 2), "JPK_KR_PD za okres obrotowy „2026”")]


def test_jpk_kr_pd_kwartalna_2026_bez_terminu_a_2027_do_31_07_2028(spolka: Podmiot) -> None:
    # Spółka na JPK_V7K nie ma obowiązku za 2026 (art. 66 ust. 2 pkt 2 ustawy z 29.10.2021).
    # Okres 2027 dotyczy każdej spółki (pkt 3). 31.07.2028 to poniedziałek, bez przesunięcia.
    _profil_vat_spolki(spolka, "kwartalna")
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("okres 2027", nip=NIP_TESTOWY_SPOLKA),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    assert _terminy_jpk_kr_pd(spolka) == [(date(2028, 7, 31), "JPK_KR_PD za okres obrotowy „2027”")]


def test_jpk_kr_pd_za_2026_zostaje_z_dopiskiem_o_zwolnieniu_z_ewidencji_st(spolka: Podmiot) -> None:
    # Zwolnienie z DU/2026/1444 § 1 dotyczy części ksiąg, a plik JPK_KR_PD obejmuje całość, więc
    # termin 2.08.2027 (ręcznie: 31.07.2027 to sobota, przesunięcie na poniedziałek) zostaje.
    # Dopisek mówi o możliwym zwolnieniu, bo program nie zna warunku z art. 9 ust. 1d.
    _profil_vat_spolki(spolka, "miesieczna")
    terminy = [
        t
        for t in uslugi_skrzynka.terminy_podmiotu(spolka.cfg, spolka.conn, _DZISIAJ_GRUDZIEN)
        if t.opis.startswith("JPK_KR_PD")
    ]

    assert [t.data for t in terminy] == [date(2027, 8, 2)]
    assert "Możliwe zwolnienie z części ksiąg" in terminy[0].opis, terminy[0].opis
    assert "Dz.U. 2026 poz. 1444" in terminy[0].opis
    assert "art. 9 ust. 1d" in terminy[0].opis


def test_jpk_kr_pd_profil_zmieniajacy_sie_w_grudniu_daje_brak_zamiast_terminu(spolka: Podmiot) -> None:
    # VAT czynny od 15.12.2026: grudzień ma dni z profilem i bez profilu, więc metody JPK
    # nie da się rozstrzygnąć dla okresu 2026. Program nie wpisuje terminu.
    podatki_profil.zapisz(
        spolka.conn,
        obowiazuje_od=date(2026, 12, 15),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    assert _terminy_jpk_kr_pd(spolka) == []
    assert "JPK_V7M" in uslugi_skrzynka.uwaga_terminow(spolka.cfg, spolka.conn, _DZISIAJ_GRUDZIEN)


def _sciezka_polecenia(naprawa: str) -> list[str]:
    """Człony polecenia przed pierwszym przełącznikiem, np.
    `python -m eliczydlo zlozenia dodaj --kanal inny` → `['zlozenia',
    'dodaj']`. Pusta lista, gdy `naprawa` nie jest poleceniem, tylko
    zdaniem po polsku."""
    slowa = naprawa.split()
    if slowa[:3] != ["python", "-m", "eliczydlo"]:
        return []
    sciezka: list[str] = []
    for slowo in slowa[3:]:
        if slowo.startswith("-"):
            break
        sciezka.append(slowo)
    return sciezka


def test_kazda_naprawa_spolki_jest_istniejacym_poleceniem(spolka: Podmiot) -> None:
    """Sedno: Skrzynka nie ma prawa odesłać właściciela do
    polecenia, którego program nie zna. Sprawdzane PARSEREM `__main__`,
    nie listą napisów w teście — lista rozjechałaby się z dyspozytorem
    przy pierwszej zmianie nazwy polecenia."""
    sciezki = {
        tuple(_sciezka_polecenia(p.naprawa))
        for p in _skrzynka(spolka).pozycje
        if _sciezka_polecenia(p.naprawa)
    }
    assert sciezki, "żadna pozycja spółki nie podaje polecenia — sprawdź pomiar"
    for sciezka in sorted(sciezki):
        with pytest.raises(SystemExit) as wyjscie:
            main([*sciezka, "--help"])
        assert wyjscie.value.code == 0, (
            f"`python -m eliczydlo {' '.join(sciezka)}` nie jest poleceniem, "
            "które zna parser"
        )


def test_miesiac_spolki_z_dekretem_odsyla_do_rozliczenie_domknij(
    spolka: Podmiot,
) -> None:
    """Gałąź `_pozycje_domkniec_spolki`: miesiąc z dekretem, gotowy i
    jeszcze niedomknięty, staje w kategorii `Do zatwierdzenia` z
    poleceniem `rozliczenie domknij` — i ZNIKA po domknięciu, bo pozycja
    ma żyć dokładnie tak długo, jak stan, który ją powołał."""
    _zaksieguj_dekret(spolka, date(2026, 7, 10))
    skrzynka = uslugi_skrzynka.skrzynka_pracy(
        spolka.cfg, spolka.conn, dzisiaj=_DZISIAJ, okres=_OKRES, rok=2026
    )
    domkniecia = [
        p for p in skrzynka.pozycje if p.identyfikator.startswith("domkniecie:")
    ]
    assert [p.identyfikator for p in domkniecia] == ["domkniecie:2026-07"], (
        [p.identyfikator for p in skrzynka.pozycje],
        skrzynka.bledy_zrodel,
    )
    assert domkniecia[0].naprawa == (
        "python -m eliczydlo rozliczenie domknij --okres 2026-07"
    )

    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg,
        spolka.conn,
        "2026-07",
        kontekst=kontekst_testowy("domknięcie lipca", nip=spolka.nip),
    )
    po = uslugi_skrzynka.skrzynka_pracy(
        spolka.cfg, spolka.conn, dzisiaj=_DZISIAJ, okres=_OKRES, rok=2026
    )
    assert [p for p in po.pozycje if p.identyfikator.startswith("domkniecie:")] == []


def test_domkniecie_miesiaca_poprzedniego_okresu_zostaje_po_zmianie_roku(
    spolka: Podmiot,
) -> None:
    """Dekret z lipca 2026 w okresie obrotowym 2026, a skrzynka z 10.01.2027 bez jawnego okresu. Lipiec
    jest gotowy i niedomknięty, więc ma stać w „Do zatwierdzenia”, mimo że bieżący miesiąc nie leży
    już w tym okresie. Bez poprawki gałąź brała tylko okres z 1. dniem bieżącego miesiąca i lipiec znikał."""
    _zaksieguj_dekret(spolka, date(2026, 7, 10))
    skrzynka = uslugi_skrzynka.skrzynka_pracy(spolka.cfg, spolka.conn, dzisiaj=date(2027, 1, 10))
    assert "domkniecie:2026-07" in [p.identyfikator for p in skrzynka.pozycje], (
        [p.identyfikator for p in skrzynka.pozycje],
        skrzynka.bledy_zrodel,
    )


def _zaksieguj_dekret(podmiot: Podmiot, dzien: date) -> None:
    """Jeden zatwierdzony dekret — najkrótszy stan, w którym miesiąc
    ksiąg rachunkowych ma co domykać."""
    uslugi_ksiegi.zaksieguj_dekret(
        podmiot.conn,
        kontekst=kontekst_testowy("dekret testowy", nip=podmiot.nip),
        data_operacji=dzien,
        data_zaksiegowania=dzien,
        opis="Operacja testowa",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
        ],
    )


# ---------------------------------------------------------------------
# 4. Brak okresu obrotowego — ostrzeżenie, nie kalendarz i nie pustka
# ---------------------------------------------------------------------


def test_bez_okresu_obrotowego_jedna_pozycja_ostrzegawcza(
    spolka_bez_okresu: Podmiot,
) -> None:
    """Pusta lista wygląda tu
    dokładnie jak „nic nie czeka", a data z kalendarza byłaby cudzą
    datą — zostaje ostrzeżenie z powodem.

    Po zaliczka CIT jest tu wymieniona po stronie BRAKÓW, a
    nie terminów: liczy się narastająco w okresie obrotowym, więc bez
    okresu nie ma za co jej policzyć. Do pokazywał się dla niej
    termin 20. dnia następnego miesiąca — data z kalendarza przy braku
    okresu, dokładnie to, czego zakazuje reguła twarda 5."""
    pozycje = _skrzynka(spolka_bez_okresu).pozycje
    ostrzezenia = [
        p for p in pozycje if p.identyfikator == "termin:brak-okresu-obrotowego"
    ]
    assert len(ostrzezenia) == 1, [p.identyfikator for p in pozycje]
    assert "niepoliczalne" in ostrzezenia[0].tytul, ostrzezenia[0].tytul
    # Żadnego TERMINU CIT-8 — samo słowo pada w zdaniu ostrzeżenia, i to
    # jest cała różnica między brakiem widocznym a datą zmyśloną.
    assert [p for p in pozycje if p.termin is not None and "CIT-8" in p.tytul] == []
    # Żadnej DATY zaliczki CIT — ani jednej pozycji z terminem.
    assert [p for p in pozycje if "Zaliczka CIT" in p.tytul and p.termin is not None] == []
    # Żadnego terminu JPK_V7: profil VAT od startu mówi „niezarejestrowany”, więc
    # VAT nie dotyczy i reguły z kalendarza nie ma (`_reguly_jpk`).
    assert not any("JPK_V7" in p.tytul for p in pozycje), [p.tytul for p in pozycje]


# ---------------------------------------------------------------------
# 5. Moduł terminarza zostaje neutralny
# ---------------------------------------------------------------------


def test_terminarz_neutralny_wobec_formy_prawnej() -> None:
    """Wzorem `test_moduly_domenowe_nie_pytaja_o_forme_prawna`: granicę
    architektury łamie się dopisaniem jednej linii, więc pilnuje jej
    asercja na TEKŚCIE pliku, a nie na zachowaniu."""
    korzen = Path(terminarz_model.__file__).parent
    winne = []
    for plik in korzen.rglob("*.py"):
        # Jeden odczyt na plik i BINARNY: `read_text` czytał tu każdy plik
        # dwa razy i trybem tekstowym, czyli z konwersją końców linii —
        # a to repo ma oba style zastane.
        tresc = plik.read_bytes().decode("utf-8")
        if "rodzaj_ksiegi" in tresc or "forma_prawna" in tresc:
            winne.append(str(plik))
    assert winne == [], (
        "terminarz jest KATALOGIEM dat; o rodzaj księgi pyta warstwa usług "
        f"(`uslugi.skrzynka._pozycje_terminow`), te pliki pytają same: {winne}"
    )


# ---------------------------------------------------------------------
# 7. Kryterium odbioru z założeń — liczone na treści pliku wyjścia
# ---------------------------------------------------------------------


def _zasiej_wlasciciela_jdg(conn) -> None:
    """Właściciel JDG z okresem 05 10 00 od 1.01.2026 i bez wpłat: sama kartoteka ubezpieczonego, bez składek."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )


def test_kryterium_odbioru_na_pliku_wyjscia(
    spolka: Podmiot, jdg: Podmiot, tmp_path: Path
) -> None:
    """Trzy liczby z sekcji „Kryterium odbioru" i ich odwrotność na
    bazie jednoosobowej działalności.

    Zapis i odczyt idą BINARNIE, żeby liczby dotyczyły bajtów pliku, a
    nie napisu w pamięci testu."""
    # Dla JDG „zlozenia dodaj” niosą teraz zaległe ZUS DRA za 2026-01..06
    # (termin DRA to 20. następnego miesiąca; na 2026-08-15 minęło sześć) —
    # pozycje „Po terminie” należą do wzorca.
    # Właściciel z okresem ubezpieczenia od 1.01.2026 musi być w bazie: bez niego DRA niesie powód odmowy,
    # a nie polecenie `zlozenia dodaj`.
    _zasiej_wlasciciela_jdg(jdg.conn)
    # Spółka bez zaległego obowiązku nie ma pozycji „zlozenia dodaj”: JPK_KR_PD ma
    # termin z okresu (liczy go `_terminy_jpk_kr_pd`), a plik wytwarza program.
    for nazwa, podmiot, cudze, wlasne, zlozenia in (
        ("skrz-spolka.txt", spolka, 0, 1, 0),
        ("skrz-jdg.txt", jdg, 1, 0, 6),
    ):
        plik = tmp_path / nazwa
        plik.write_bytes(_zrzut(_skrzynka(podmiot)).encode("utf-8"))
        tekst = plik.read_bytes().decode("utf-8")
        linie = tekst.splitlines()

        trafienia_cudze = sum(
            1 for w in linie if any(napis in w for napis in _NAPISY_CUDZE)
        )
        trafienia_wlasne = sum(1 for w in linie if "Zaliczka CIT" in w)
        trafienia_zlozen = sum(1 for w in linie if "zlozenia dodaj" in w)

        if cudze == 0:
            assert trafienia_cudze == 0, (nazwa, tekst)
        else:
            assert trafienia_cudze >= 1, (nazwa, tekst)
        if wlasne:
            assert trafienia_wlasne >= 1, (nazwa, tekst)
        else:
            assert trafienia_wlasne == 0, (nazwa, tekst)
        assert trafienia_zlozen >= zlozenia if zlozenia else trafienia_zlozen == 0, (
            nazwa,
            tekst,
        )
        if zlozenia:
            for okres in ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"):
                assert f"--kanal zus_dra --rodzaj 'ZUS DRA' --okres {okres} " in tekst, (nazwa, tekst)


def test_kalendarz_publikacji_w_skrzynce_spolki_tylko_dla_plac(
    spolka: Podmiot, jdg: Podmiot, rejestr_do_konca_2027
) -> None:
    """Lista płac spółki czyta minimalne wynagrodzenie, więc jego pozycja trafia do skrzynki
    spółki tak samo jak do JDG. Obwieszczenie o kwocie zdrowotnej dotyczy osoby fizycznej, więc
    spółka go nie dostaje. Dzień 16.09.2027 jest po oknie rozporządzenia na 2027 r., a rejestr
    fixtura nie zna 2028 r., więc każdy tor ma dokładnie jedną taką pozycję."""
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    u_jdg = _skrzynka_w_dniu(jdg, dzien)
    u_spolki = _skrzynka_w_dniu(spolka, dzien)

    assert [p.identyfikator for p in u_jdg.pozycje if p.zrodlo == "Kalendarz publikacji"] == [
        "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"
    ], u_jdg.bledy_zrodel
    assert [p.identyfikator for p in u_spolki.pozycje if p.zrodlo == "Kalendarz publikacji"] == [
        "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"
    ], u_spolki.bledy_zrodel
    assert all(nazwa != "Kalendarz publikacji" for nazwa, _ in u_spolki.bledy_zrodel)


# --- wykreślenie spółki z KRS: okresy po tym dniu nie rodzą pozycji ----------

_WYKRESLENIE = date(2028, 3, 20)


def _spolka_z_okresami(tmp_path: Path, czestotliwosc: str = "miesieczna") -> Podmiot:
    """Spółka z VAT miesięcznym i dwoma okresami obrotowymi: 2027 pełnym i 2028,
    który wykreślenie 20.03.2028 przycina do dnia wykreślenia."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka-wykreslona", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.zasiej_plan_kont(podmiot.conn, kontekst=kontekst, obowiazuje_od=_START)
    for nazwa, od, do in (
        ("2027", date(2027, 1, 1), date(2027, 12, 31)),
        ("2028", date(2028, 1, 1), date(2028, 12, 31)),
    ):
        uslugi_ksiegi.otworz_okres_obrotowy(
            podmiot.conn, kontekst=kontekst, nazwa=nazwa, data_od=od, data_do=do
        )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=_START)
    _ustal_kartoteke(podmiot, czestotliwosc)
    _profil_vat_spolki(podmiot, "miesieczna")
    return podmiot


def _wykresl(podmiot: Podmiot, data: date) -> None:
    uslugi_zdarzenia.zapisz_zdarzenie(
        podmiot.conn,
        rodzaj="wykreslenie",
        data=data,
        kontekst=kontekst_testowy("wykreślenie z KRS", nip=podmiot.nip),
    )


def _terminy(podmiot: Podmiot, dzisiaj: date) -> list[terminarz_model.Termin]:
    return uslugi_skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, dzisiaj)


def test_wykreslona_spolka_zostawia_jpk_za_miesiac_wykreslenia_a_nastepnego_nie_rodzi(
    tmp_path: Path,
) -> None:
    """Wykreślenie 20.03.2028: JPK_V7 za marzec (termin 25.04.2028) zostaje, a JPK
    za kwiecień (termin 25.05.2028), który przed wykreśleniem był w zestawie, znika."""
    podmiot = _spolka_z_okresami(tmp_path)
    assert any("JPK_V7" in t.opis for t in _terminy(podmiot, date(2028, 4, 26)))

    _wykresl(podmiot, _WYKRESLENIE)

    # Zestaw pokazuje najbliższy termin cykliczny. 25.03.2028 to sobota, więc JPK za luty
    # idzie na 27.03; marcowy (25.04) jest następny dopiero od 28.03.
    assert any(
        t.data == date(2028, 4, 25) and "JPK_V7" in t.opis
        for t in _terminy(podmiot, date(2028, 3, 28))
    )
    assert not any("JPK_V7" in t.opis for t in _terminy(podmiot, date(2028, 4, 26)))


def test_kwartalna_zaliczka_z_pierwszym_miesiacem_przed_wykresleniem_zostaje(tmp_path: Path) -> None:
    """Zaliczka CIT za I kwartał 2028 (miesiąc rozliczeniowy marzec, termin 20.04.2028) zostaje,
    gdy spółka istniała od 1.01 do 15.02.2028: pierwszy miesiąc kwartału jest przed wykreśleniem."""
    podmiot = _spolka_z_okresami(tmp_path, czestotliwosc="kwartalna")
    _wykresl(podmiot, date(2028, 2, 15))

    terminy = _terminy(podmiot, date(2028, 2, 16))
    assert any(
        t.data == date(2028, 4, 20) and t.opis.startswith("Zaliczka CIT za 2028-03") for t in terminy
    ), [t.opis for t in terminy]


def test_wykreslona_spolka_ma_cit8_za_okres_do_dnia_wykreslenia(tmp_path: Path) -> None:
    """Okres 2028 kończy się dniem wykreślenia, więc CIT-8 za niego to koniec trzeciego
    miesiąca po 20.03.2028 (30.06.2028). CIT-8 za 2027 (termin 31.03.2028) zostaje, bo
    jeszcze nie minął. Bez wykreślenia okres 2028 nie jest zakończony i CIT-8 za niego nie ma."""
    podmiot = _spolka_z_okresami(tmp_path)
    assert not any(
        t.data == date(2028, 6, 30) and "CIT-8" in t.opis for t in _terminy(podmiot, date(2028, 3, 21))
    )

    _wykresl(podmiot, _WYKRESLENIE)

    terminy = _terminy(podmiot, date(2028, 3, 21))
    assert any(t.data == date(2028, 6, 30) and "CIT-8" in t.opis and "2028" in t.opis for t in terminy)
    assert any(t.data == date(2028, 3, 31) and "CIT-8" in t.opis and "2027" in t.opis for t in terminy)


def test_po_wykresleniu_miesiac_po_nim_nie_rodzi_rozliczenia(tmp_path: Path) -> None:
    """Dekret w kwietniu 2028 daje pozycje rozliczenia miesiąca; po wykreśleniu 20.03.2028
    kwiecień jest poza istnieniem spółki i źródło milczy."""
    podmiot = _spolka_z_okresami(tmp_path)
    _zaksieguj_dekret(podmiot, date(2028, 4, 10))
    assert uslugi_skrzynka._pozycje_rozliczenia(podmiot.cfg, podmiot.conn, "2028-04")

    _wykresl(podmiot, _WYKRESLENIE)

    assert uslugi_skrzynka._pozycje_rozliczenia(podmiot.cfg, podmiot.conn, "2028-04") == ()


@pytest.mark.parametrize("czestotliwosc", ["miesieczna", "kwartalna"])
def test_zaliczka_za_grudzien_ma_termin_w_styczniu_nastepnego_roku(tmp_path: Path, czestotliwosc: str) -> None:
    """5.01.2028 trwa już okres 2028, a zaliczkę za ostatni miesiąc 2027 płaci się do 20.01.2028."""
    podmiot = _spolka_z_okresami(tmp_path, czestotliwosc=czestotliwosc)

    zaliczki = [t for t in _terminy(podmiot, date(2028, 1, 5)) if t.opis.startswith("Zaliczka CIT")]

    assert [(t.data, "2027-12" in t.opis) for t in zaliczki] == [(date(2028, 1, 20), True)]
    # Po terminie zostaje pierwsza zaliczka nowego roku.
    nastepne = [t for t in _terminy(podmiot, date(2028, 1, 21)) if t.opis.startswith("Zaliczka CIT")]
    assert "2027-12" not in nastepne[0].opis


def _pozycje_z_tytulem(podmiot: Podmiot, dzisiaj: date, poczatek: str) -> list[uslugi_skrzynka.PozycjaSkrzynki]:
    return [p for p in _skrzynka_w_dniu(podmiot, dzisiaj).pozycje if p.tytul.startswith(poczatek)]


def _sprzedaz_z_tp(conn: sqlite3.Connection, okres: str) -> None:
    """Sprzedaż z nabywcą powiązanym (`rejestr_vat_sprzedaz.tp = 1`) w okresie `RRRR-MM`, tak jak
    `test_terminarz_tpr._wstaw`: najpierw faktura, potem wiersz rejestru."""
    rok = int(okres[:4])
    numer = f"FV/{rok}/1"
    fid = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, koryguje_fakture_id, typ_korekty) "
        "VALUES (?, ?, 1, 'FV', NULL, NULL)",
        (numer, rok),
    ).lastrowid
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, tp) VALUES (?, ?, '1111111111', 'Nabywca', ?, ?, 1)",
        (okres, fid, numer, f"{okres}-15"),
    )


def test_cit8_naprawa_nosi_rodzaj_i_okres_wprost(spolka_po_pierwszym_roku: Podmiot) -> None:
    """Termin CIT-8 za 2025 (31.03.2026) podpowiada odnotowanie z rodzajem `CIT-8` i okresem `2025`.

    Przed poprawką rodzajem był TYTUŁ terminu („CIT-8 za okres obrotowy 2025 — złożenie…”), a okresu nie było,
    więc rejestr nie rozpoznawał złożenia CIT-8 (`WARUNEK_CIT8` wymaga rodzaju `CIT8` i okresu `2025`).
    Ręcznie: 31.03.2026 jest wtorkiem, bez przesunięcia."""
    pozycje = _pozycje_z_tytulem(spolka_po_pierwszym_roku, date(2026, 2, 10), "CIT-8 za okres obrotowy „2025”")

    assert [p.termin for p in pozycje] == [date(2026, 3, 31)]
    assert pozycje[0].naprawa == (
        "python -m eliczydlo zlozenia dodaj --kanal inny --rodzaj CIT-8 --okres 2025 --zlozono <data z potwierdzenia>"
    )


def test_zlozony_cit8_znika_z_skrzynki(spolka_po_pierwszym_roku: Podmiot) -> None:
    """Odnotowane złożenie CIT-8 za 2025 zdejmuje termin 31.03.2026 ze Skrzynki, zanim ten dzień minie.
    Przed poprawką termin wisiał do 31.03 mimo złożenia."""
    uslugi_zlozenia.odnotuj(
        spolka_po_pierwszym_roku.conn,
        kontekst=kontekst_testowy("odnotowanie CIT-8", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="CIT-8",
        okres="2025",
        zlozono="2026-03-20",
    )

    assert _pozycje_z_tytulem(spolka_po_pierwszym_roku, date(2026, 3, 25), "CIT-8 za okres obrotowy „2025”") == []


def test_sprawozdanie_naprawa_nosi_rodzaj_i_okres(spolka_po_pierwszym_roku: Podmiot) -> None:
    """Termin sprawozdania za 2025 (31.03.2026) podaje rodzaj `Sprawozdanie finansowe` i okres `2025`.
    Przed poprawką rodzajem był tytuł terminu z dopiskiem „— sporządzenie i podpisanie”."""
    pozycje = _pozycje_z_tytulem(
        spolka_po_pierwszym_roku, date(2026, 2, 10), "Sprawozdanie finansowe za okres obrotowy „2025”"
    )

    assert [p.termin for p in pozycje] == [date(2026, 3, 31)]
    assert pozycje[0].naprawa == (
        "python -m eliczydlo zlozenia dodaj --kanal inny --rodzaj 'Sprawozdanie finansowe' --okres 2025 "
        "--zlozono <data z potwierdzenia>"
    )


def test_cit8_i_sprawozdanie_za_2025_podaja_polecenie_eksportu(spolka_po_pierwszym_roku: Podmiot) -> None:
    """CIT-8 i e-Sprawozdanie za okres 1.01-31.12.2025 program wytwarza (`cit cit8 eksport --rok 2025`,
    `ksiegi sprawozdanie xml --rok 2025`), więc zdanie pozycji podaje to polecenie, a nie to, że programu brak.
    Przed poprawką oba zdania mówiły „Program nie wytwarza tego pliku”."""
    cit8 = _pozycje_z_tytulem(spolka_po_pierwszym_roku, date(2026, 2, 10), "CIT-8 za okres obrotowy „2025”")
    sprawozdanie = _pozycje_z_tytulem(
        spolka_po_pierwszym_roku, date(2026, 2, 10), "Sprawozdanie finansowe za okres obrotowy „2025”"
    )

    assert len(cit8) == 1 and len(sprawozdanie) == 1
    assert "`python -m eliczydlo cit cit8 eksport --rok 2025`" in cit8[0].zdanie
    assert "Program nie wytwarza" not in cit8[0].zdanie
    assert "`python -m eliczydlo ksiegi sprawozdanie xml --rok 2025`" in sprawozdanie[0].zdanie
    assert "Program nie wytwarza" not in sprawozdanie[0].zdanie


@pytest.mark.parametrize("rodzaj", ["Sprawozdanie finansowe", "e-Sprawozdanie KSH za 2025"])
def test_zlozone_sprawozdanie_znika_z_skrzynki(spolka_po_pierwszym_roku: Podmiot, rodzaj: str) -> None:
    """Złożenie sprawozdania za 2025 zdejmuje termin 31.03.2026. Ręczny rodzaj i e-Sprawozdanie z eksportu
    ksiąg liczą się tak samo (`WARUNEK_SPRAWOZDANIE`)."""
    uslugi_zlozenia.odnotuj(
        spolka_po_pierwszym_roku.conn,
        kontekst=kontekst_testowy("odnotowanie sprawozdania", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj=rodzaj,
        okres="2025",
        zlozono="2026-03-20",
    )

    assert _pozycje_z_tytulem(
        spolka_po_pierwszym_roku, date(2026, 3, 25), "Sprawozdanie finansowe za okres obrotowy „2025”"
    ) == []


def test_tpr_naprawa_nosi_rodzaj_i_okres_i_znika_po_zlozeniu(spolka_po_pierwszym_roku: Podmiot) -> None:
    """Sprzedaż z TP w 2026 daje informację TPR z terminem 30.11.2027 (koniec 11. miesiąca po 31.12.2026,
    wtorek, bez przesunięcia). Podpowiedź ma rodzaj `TPR` i okres `2026`. Odnotowane złożenie ją zdejmuje."""
    _sprzedaz_z_tp(spolka_po_pierwszym_roku.conn, "2026-03")
    pozycje = _pozycje_z_tytulem(spolka_po_pierwszym_roku, date(2026, 3, 25), "Informacja TPR za okres obrotowy „2026”")

    assert [p.termin for p in pozycje] == [date(2027, 11, 30)]
    assert pozycje[0].naprawa == (
        "python -m eliczydlo zlozenia dodaj --kanal inny --rodzaj TPR --okres 2026 --zlozono <data z potwierdzenia>"
    )

    uslugi_zlozenia.odnotuj(
        spolka_po_pierwszym_roku.conn,
        kontekst=kontekst_testowy("odnotowanie TPR", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="TPR",
        okres="2026",
        zlozono="2026-03-20",
    )
    assert _pozycje_z_tytulem(
        spolka_po_pierwszym_roku, date(2026, 3, 25), "Informacja TPR za okres obrotowy „2026”"
    ) == []


def test_spolka_dostaje_vat_r_i_zawiadomienie_kwartalne(spolka: Podmiot) -> None:
    """Spółka zwolniona z VAT do 31.12.2026 wchodzi od 1.01.2027 na VAT czynny i kwartalne deklaracje bez metody kasowej.
    Ręcznie: VAT-R przed 1.01.2027 wypada 31.12.2026 (czwartek, bez przesunięcia, art. 96 ust. 5 ustawy o VAT);
    zawiadomienie za I kwartał 2027 wypada 25.02.2027 (czwartek, art. 99 ust. 3 pkt 1). Gałąź spółki nie wołała
    żadnego z nich, bo oba terminy były tylko w gałęzi JDG.

    MUTACJA-DOWOD: usunięcie `_terminy_vat_r` albo `_terminy_zawiadomienia_kwartalnego` z gałęzi spółki gubi tę datę."""
    # Pierwszy profil domyka się 31.12.2026: profil bez końca nachodziłby na drugi i baza by go odrzuciła.
    for od, do, status, czestotliwosc in (
        (date(2026, 6, 1), date(2026, 12, 31), "zwolniony", "miesieczna"),
        (date(2027, 1, 1), None, "czynny", "kwartalna"),
    ):
        podatki_profil.zapisz(
            spolka.conn,
            obowiazuje_od=od,
            obowiazuje_do=do,
            forma_opodatkowania="liniowy",
            status_vat=status,
            czestotliwosc_jpk=czestotliwosc,
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
            metoda_kasowa=False,
        )
    daty = [t.data for t in uslugi_skrzynka.terminy_podmiotu(spolka.cfg, spolka.conn, date(2026, 12, 22))]
    assert date(2026, 12, 31) in daty
    assert date(2027, 2, 25) in daty


def test_jdg_od_dziesieciu_ubezpieczonych_dostaje_zawiadomienie_o_stopie(jdg: Podmiot, monkeypatch) -> None:
    """Płatnik JDG z ZUS-IWA za 2026 dostaje zawiadomienie o stopie wypadkowej na 2027 r. jak spółka.
    Ręcznie: data ustawowa 20.04.2027 (art. 32 ust. 1 ustawy o ubezpieczeniach wypadkowych), nieprzesuwalna.
    Bez niej stara stopa z pustym `obowiazuje_do` obowiązuje po cichu.

    MUTACJA-DOWOD: usunięcie `_terminy_zawiadomienia_stopy` z gałęzi JDG gubi tę datę."""
    monkeypatch.setattr(uslugi_skrzynka.place_kartoteka, "lata_z_informacja_iwa", lambda *_a, **_k: [2026])
    terminy = uslugi_skrzynka.terminy_podmiotu(jdg.cfg, jdg.conn, date(2026, 12, 22))
    assert date(2027, 4, 20) in [t.data for t in terminy]


def test_drugi_identyczny_wpis_zdarzenia_odmawia_bez_zapisu(spolka: Podmiot) -> None:
    """Drugie „wykreslenie” z tą samą datą i polami podwoiłoby terminy z dziennika, a z okna nie da się go cofnąć
    bez wycofania. Usługa odmawia kodem `podmiot.zdarzenie_istnieje` i zostawia jeden wpis. Inna data to inne zdarzenie.

    MUTACJA-DOWOD: usunięcie sprawdzenia `zdarzenie in odczytaj(conn)` daje dwa wpisy."""
    from eliczydlo.bledy import NieprawidloweDaneError

    kontekst = kontekst_testowy("wykreślenie", nip=NIP_TESTOWY_SPOLKA)
    uslugi_zdarzenia.zapisz_zdarzenie(spolka.conn, rodzaj="wykreslenie", data=date(2028, 3, 20), kontekst=kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            spolka.conn, rodzaj="wykreslenie", data=date(2028, 3, 20), kontekst=kontekst
        )
    assert blad.value.kod == "podmiot.zdarzenie_istnieje"
    assert len(uslugi_zdarzenia.odczytaj(spolka.conn, "wykreslenie")) == 1

    uslugi_zdarzenia.zapisz_zdarzenie(spolka.conn, rodzaj="wykreslenie", data=date(2028, 3, 21), kontekst=kontekst)
    assert len(uslugi_zdarzenia.odczytaj(spolka.conn, "wykreslenie")) == 2


@pytest.fixture
def spolka_z_okresem_do_listopada(tmp_path: Path):
    """Spółka z zakończonym okresem 01.12.2024–30.11.2025, bez kartoteki i bez zamknięcia okresu. Sprawozdanie
    za ten okres ma ustawowy termin 28.02.2026, czyli sobotę."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "spolka-listopadowa", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn, kontekst=kontekst, nazwa="2025", data_od=date(2024, 12, 1), data_do=date(2025, 11, 30)
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=date(2024, 12, 1))
    uslugi_ksiegi.zasiej_plan_kont(podmiot.conn, kontekst=kontekst, obowiazuje_od=date(2024, 12, 1))
    yield podmiot
    podmiot.conn.close()


def test_sprawozdanie_spolki_nie_przesuwa_sie_w_terminach_podmiotu(spolka_z_okresem_do_listopada: Podmiot) -> None:
    """Termin sprawozdania za okres 2025 (dzień bilansowy 30.11.2025) podaje `terminy_podmiotu`, czyli
    `_terminy_spolki`, a nie sam `terminarz.najblizsze`. 28.02.2026 to sobota i zostaje na tym dniu: sprawozdanie
    to obowiązek z ustawy o rachunkowości, a nie termin podatkowy z art. 12 Ordynacji podatkowej.

    MUTACJA-DOWOD: przeniesienie sprawozdania z `terminy_jednorazowe_nieprzesuwane` do `terminy_jednorazowe`
    w `_terminy_spolki` czerwieni ten test, bo data wskoczy na poniedziałek 02.03.2026."""
    sprawozdanie = [
        t
        for t in _terminy(spolka_z_okresem_do_listopada, date(2026, 1, 10))
        if t.opis.startswith("Sprawozdanie finansowe za okres obrotowy „2025”")
    ]

    assert [t.data for t in sprawozdanie] == [date(2026, 2, 28)], sprawozdanie
    assert sprawozdanie[0].data.weekday() == 5, "pomiar stracił sens: termin nie wypada w sobotę"


def test_zalegle_cit8_i_sprawozdanie_po_terminie_znikaja_po_zlozeniu(spolka_po_pierwszym_roku: Podmiot) -> None:
    """Okres 2026 zamknął się 31.12.2026, a CIT-8 i sprawozdanie bez złożeń mają termin 31.03.2027. Dzisiaj jest
    1.04.2027, więc oba terminy minęły i zostają jako „Po terminie” z odnotowaniem w naprawie. Złożony CIT-8 za 2026
    zdejmuje tylko CIT-8; sprawozdanie zostaje.

    Stary kod wkładał te terminy do `najblizsze`, a ta funkcja odrzuca daty przed dzisiaj. Lista miała więc zero
    wpisów „Po terminie” i pierwsza asercja padała."""

    def zalegle() -> list:
        return [
            t
            for t in _terminy(spolka_po_pierwszym_roku, date(2027, 4, 1))
            if t.opis.startswith("Po terminie:") and "za okres obrotowy „2026”" in t.opis
        ]

    assert [t.opis.split(" — ")[0] for t in zalegle()] == [
        "Po terminie: CIT-8 za okres obrotowy „2026”",
        "Po terminie: Sprawozdanie finansowe za okres obrotowy „2026”",
    ]
    assert [t.data for t in zalegle()] == [date(2027, 3, 31), date(2027, 3, 31)]

    uslugi_zlozenia.odnotuj(
        spolka_po_pierwszym_roku.conn,
        kontekst=kontekst_testowy("odnotowanie CIT-8", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="CIT-8",
        okres="2026",
        zlozono="2027-03-20",
    )

    assert [t.opis.split(" — ")[0] for t in zalegle()] == [
        "Po terminie: Sprawozdanie finansowe za okres obrotowy „2026”",
    ]


def test_po_terminie_wylaczone_parametrem(spolka_po_pierwszym_roku: Podmiot) -> None:
    """`po_terminie=False` zdejmuje pozycje „Po terminie” z zestawu podmiotu (kalendarz i prognoza z niego korzystają),
    a reszta zostaje. Dzisiaj 1.04.2027, zaległe są CIT-8 i sprawozdanie za 2026.

    Stary kod nie zna tego parametru: wywołanie pada na `TypeError`, zanim dojdzie do asercji."""
    podmiot = spolka_po_pierwszym_roku
    dzisiaj = date(2027, 4, 1)

    wszystkie = uslugi_skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, dzisiaj)
    bez_zaleglych = uslugi_skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, dzisiaj, po_terminie=False)

    assert [t for t in wszystkie if t.opis.startswith("Po terminie:")]
    assert not [t for t in bez_zaleglych if t.opis.startswith("Po terminie:")]
