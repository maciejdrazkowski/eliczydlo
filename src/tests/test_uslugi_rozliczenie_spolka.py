"""Proces miesięczny SPÓŁKI w warstwie usług —  

Wcześniej `uslugi.rozliczenie` znało jeden tor: podatkową księgę
przychodów i rozchodów. Skutek nie był pustym szkieletem, tylko liczbą
wziętą z cudzego przepisu: przebieg w piaskownicy na świeżej bazie
spółki (`forma_prawna = "sp_zoo"`) wypisywał kartę **„Składka zdrowotna
— 432,54 zł"**, czyli minimalną składkę zdrowotną przedsiębiorcy z art.
81 ustawy o świadczeniach opieki zdrowotnej — zobowiązanie, którego
spółka z o.o. nie ma w żadnej kwocie. Reguła twarda 5 („program nie
zgaduje") była tam złamana nie wartością domyślną, tylko policzeniem do
końca NIE TEGO podatku.

Ten plik mierzy cztery rzeczy i trzy dodatkowe:

1. Krok 4 spółki nie zna PIT-36L ani składki zdrowotnej.
2. Krok 3 spółki NIE zgłasza `faktura_sprzedazy_niekompletna` dla
   faktury, która ma zatwierdzony dekret.
3. Żaden problem spółki nie odsyła do polecenia `kpir zaksieguj` —
   polecenia, które spółce odmówi (brama `uslugi.kpir.wymagaj_kpir`).
4. Krok 7 mówi o OKRESIE OBROTOWYM, nie o miesiącu KPiR.
5. `stan_miesiaca` daje spółce siedem kroków bez wyjątku, tą samą
   funkcją co jednoosobowej działalności.
6. Miękkie domknięcie zostawia w `dziennik_zdarzen` wiersz
   `rozliczenie_miesiac_domkniety` — i to ten wiersz, a nie napis
   „domknięto", jest dowodem.
7. Dekret roboczy niezatwierdzony BLOKUJE wysyłkę JPK_V7M.

Podmiot jest SYNTETYCZNĄ SPÓŁKĄ założoną procedurą startu
(`uslugi.inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`), nie
ręcznie sklejoną `Konfiguracja` — ten sam powód, co w
`test_uslugi_ksiegi_dokumenty.py`: gałąź `sp_zoo` szablonu `config.toml`
nie ma sekcji `[podatnik]`, więc test na ręcznej konfiguracji
przechodziłby tam, gdzie program się wywraca.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KonfiguracjaError, PodatkiError, RozliczenieError, VatJpkError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rejestr_vat_model
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    potwierdz_stawke_cit_testowo,
    zasiej_zbieg_tytulow,
)
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
# Miesiąc z kryterium odbioru.
_OKRES = "2026-08"
_SPRZEDAZ = date(2026, 8, 10)
_TERMIN = date(2026, 8, 24)
_NIP_ODBIORCY = "1111111111"

class Spolka:
    """Komplet uchwytów jednego podmiotu testowego.

    Ścieżka `config.toml` jest tu razem z `cfg` i `conn`, bo część
    kryteriów odbioru mierzy się przez `main(argv)` — tą samą drogą, którą
    idzie właściciel — a część przez warstwę usług. Dwa osobne fixture'y
    na ten sam podmiot rozjechałyby się przy pierwszej zmianie danych."""

    def __init__(
        self,
        cfg: Konfiguracja,
        conn: sqlite3.Connection,
        plik_config: Path,
        sciezka_bazy: Path,
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.plik_config = plik_config
        self.sciezka_bazy = sciezka_bazy

def _zaloz_spolke(
    tmp_path: Path,
    czestotliwosc_jpk: str,
    czestotliwosc_zaliczek_cit: str = "miesieczna",
    *,
    data_do: date = _KONIEC,
    pierwszy_po_zmianie_roku: bool = False,
):
    """Spółka z o.o. z otwartym okresem obrotowym 2026, zasianym planem
    kont i kartoteką podatkową — czyli podmiot, któremu program ma już
    czym odpowiedzieć.

    Kartoteka CIT nie jest ozdobą fixture'a: bez niej `podatki.cit
    .zaliczka` odmawia (`podatki.profil_cit_nieustalony`), bo nie wiadomo, czy
    stawka to 9% czy 19%. Fixture ustawia ją, żeby testy mierzyły
    ROZGAŁĘZIENIE, a nie brak danych — brak danych ma własny test
    (`test_brak_kartoteki_cit_nie_daje_zera`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=_START,
        data_do=data_do,
        podstawa=None if data_do == _KONIEC else "okres testowy dłuższy niż 12 miesięcy",
        pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku,
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek=czestotliwosc_zaliczek_cit,
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    # Profil VAT czynny, metoda z argumentu od początku roku: kroki 4-6
    # pytają `podatki.profil.jpk_kwartalny` i bez profilu odmawiają
    # (tri-stan), więc testy rozgałęzienia seją go jawnie, zamiast
    # milczeć o miesięcznym założeniu.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=_START,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    yield Spolka(cfg, conn, wynik.plik_config, wynik.sciezka_bazy)
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z JPK VAT miesięcznym (metoda z profilu, jak w `_zaloz_spolke`)."""
    yield from _zaloz_spolke(tmp_path, "miesieczna")


@pytest.fixture
def spolka_kwartalna(tmp_path: Path):
    """Ta sama spółka na JPK VAT kwartalnym: miesiące 1 i 2 kwartału nie mają
    wiersza VAT, a wrzesień niesie jedną wpłatę za cały kwartał. Zaliczki CIT zostają miesięczne."""
    yield from _zaloz_spolke(tmp_path, "kwartalna")


@pytest.fixture
def spolka_13_miesiecy(tmp_path: Path):
    """Spółka z okresem obrotowym 1.01.2026-31.01.2027: trzynaście miesięcy, z miesiącem spoza roku 2026.

    Spółka powstała 1.01.2026, przed drugą połową roku obrotowego, więc taki okres wolno tylko jako pierwszy
    okres po zmianie roku obrotowego (art. 3 ust. 1 pkt 9 UoR): flaga `pierwszy_po_zmianie_roku`."""
    yield from _zaloz_spolke(tmp_path, "miesieczna", data_do=date(2027, 1, 31), pierwszy_po_zmianie_roku=True)


@pytest.fixture
def spolka_kwartalna_cit(tmp_path: Path):
    """Spółka na JPK VAT kwartalnym ORAZ na kwartalnych zaliczkach CIT (art. 25 ust. 1b ustawy o CIT).
    VAT i CIT mają osobne częstotliwości, więc testy kalendarza zaliczek CIT biorą tę fixture."""
    yield from _zaloz_spolke(tmp_path, "kwartalna", czestotliwosc_zaliczek_cit="kwartalna")


@pytest.fixture
def jdg(tmp_path: Path):
    """Jednoosobowa działalność — druga gałąź tej samej funkcji."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa działalność",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    zasiej_zbieg_tytulow(conn)
    # Profil VAT czynny, metoda MIESIĘCZNA — j.w. w fixture `spolka`.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=_START,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    yield Spolka(cfg, conn, wynik.plik_config, wynik.sciezka_bazy)
    conn.close()

def _wstaw_fakture_sprzedazy(
    conn: sqlite3.Connection, *, numer: str = "FV/2026/1"
) -> int:
    """Wystawiona faktura sprzedaży razem z dowodem w kartotece — stan,
    w jakim `faktury.wystaw` zostawia bazę.

    Wstawiona wprost, bo przedmiotem pomiaru jest KROK 3 procesu, a nie
    droga wystawienia; tę mierzy `test_faktury_wystaw.py`."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml, gtu, tp
        ) VALUES (?, 2026, ?, ?, ?, ?, ?, 'Gmina Testowa', 'vat',
                  '1000.00', '230.00', '1230.00', 'przyjeta', 'online', ?, '', 0)
        """,
        (
            numer,
            int(numer.rsplit("/", 1)[1]),
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            NIP_TESTOWY,
            _NIP_ODBIORCY,
            f"20_BIEZACE/2026/sprzedaz/{numer.replace('/', '_')}.xml",
        ),
    )
    faktura_id = int(kursor.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00', '1000.00',
                  '23', '230.00', '1230.00')
        """,
        (faktura_id,),
    )
    conn.execute(
        """
        INSERT INTO dokument (
            rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
            kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
        ) VALUES ('faktura_sprzedazy', ?, ?, ?, '1230.00', ?, 'wystawienie',
                  'faktura_sprzedazy', ?)
        """,
        (
            numer,
            _NIP_ODBIORCY,
            _SPRZEDAZ.isoformat(),
            f"20_BIEZACE/2026/sprzedaz/{numer.replace('/', '_')}.xml",
            faktura_id,
        ),
    )
    conn.commit()
    return faktura_id

def _wstaw_fakture_zakupu_z_ksef(
    conn: sqlite3.Connection, *, numer: str = "FZ/2026/7"
) -> int:
    """Faktura zakupu pobrana z KSeF, jeszcze niezaksięgowana — źródło
    problemu `zakup_niezaksiegowany` w kroku"""
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa)
        VALUES (?, ?, ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy')
        """,
        (
            f"KSEF-{numer}",
            numer,
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
        ),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def _nazwy_pozycji(wyliczenia) -> tuple[str, ...]:
    return tuple(pozycja.nazwa for pozycja in wyliczenia.pozycje)

def _wpisy_dziennika(sciezka_bazy: Path, operacja: str) -> list[dict[str, object]]:
    """Wiersze `dziennik_zdarzen` o danej operacji — odczytane NOWYM
    połączeniem, po zamknięciu tego, które je zapisało.

    To nie jest ostrożność, tylko sedno reguły twardej 3: dowodem jest
    wiersz w bazie, a nie obiekt, który został w pamięci procesu. Odczyt
    tym samym połączeniem, którym szedł zapis, pokazałby również wpis
    niescommitowany."""
    conn = db.polacz(sciezka_bazy)
    try:
        conn.row_factory = sqlite3.Row
        wiersze = conn.execute(
            "SELECT ts, operacja, encja, dane_po FROM dziennik_zdarzen "
            "WHERE operacja = ? ORDER BY id",
            (operacja,),
        ).fetchall()
        return [
            {
                "ts": str(w["ts"]),
                "encja": str(w["encja"]),
                "dane_po": json.loads(str(w["dane_po"])),
            }
            for w in wiersze
        ]
    finally:
        conn.close()

# ---------------------------------------------------------------------
# 1. Krok 4: bez PIT-36L i bez składki zdrowotnej
# ---------------------------------------------------------------------

def test_wyliczenia_spolki_nie_maja_pit_ani_skladki_zdrowotnej(spolka) -> None:
    """Kryterium odbioru nr 1.

    Mutacja, która to czerwieni: przywrócenie gałęzi PIT w
    `uslugi.rozliczenie.wyliczenia_miesiaca` (usunięcie `if
    _prowadzi_ksiegi(cfg): return _wyliczenia_miesiaca_ksiegi`).
    Wcześniej asercja była czerwona — piaskownica pokazywała
    „Składka zdrowotna — 432,54 zł"."""
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(
        spolka.cfg, spolka.conn, _OKRES
    )

    assert _nazwy_pozycji(wyliczenia) == ("Zaliczka CIT", "VAT")
    assert "Składka zdrowotna" not in _nazwy_pozycji(wyliczenia)
    assert "PIT-36L" not in _nazwy_pozycji(wyliczenia)

    # „Nie dotyczy" jest ZDANIEM Z POWODEM, nie pustym miejscem
    #: puste miejsce właściciel przeczytałby jako
    # „program tego jeszcze nie liczy".
    wszystkie = " ".join(wyliczenia.nie_dotyczy)
    assert "Składka zdrowotna" in wszystkie
    assert "PIT-36L" in wszystkie
    assert "art. 66 ust. 1" in wszystkie

    # Źródłami spółki są dekrety, nie wpisy KPiR, więc ekran nie może obiecywać „Pokaż źródła” z KPiR.
    assert wyliczenia.zrodla_kpir is False

def test_brak_kartoteki_cit_nie_daje_zera(tmp_path: Path) -> None:
    """Reguła twarda 5 w miejscu, w którym najłatwiej ją złamać.

    Spółka BEZ kartoteki podatkowej nie ma jak policzyć zaliczki (9% czy
    19% zależy od statusu małego podatnika, którego program nie zna).
    Karta ma wtedy myślnik i powód, NIGDY „0,00 zł": zero jest
    twierdzeniem („nic nie należne"), myślnik jest brakiem wiedzy."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-bez-kartoteki",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres"),
            nazwa="2026",
            data_od=_START,
            data_do=_KONIEC,
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
        wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, _OKRES)
    finally:
        conn.close()

    cit = wyliczenia.pozycje[0]
    assert cit.nazwa == "Zaliczka CIT"
    assert cit.kwota_tekst == "—"
    assert "0,00" not in cit.kwota_tekst
    assert "kartoteki podatkowej" in cit.zastrzezenie
    assert wyliczenia.razem_tekst == "—"

# ---------------------------------------------------------------------
# 2. Krok 3: zatwierdzony dekret zdejmuje blokadę
# ---------------------------------------------------------------------

def test_dekretacja_zdejmuje_fakture_sprzedazy_niekompletna(spolka) -> None:
    """Kryterium odbioru nr 2, mierzone w dwóch stanach tej
    samej bazy — bo sama nieobecność problemu po dekretacji nie dowodzi
    niczego, dopóki nie wiadomo, że przed dekretacją był.

    Mutacja, która to czerwieni: cofnięcie rozgałęzienia w
    `_problemy_kontrola` (wołanie `uslugi_faktury.niezaksiegowane`
    zamiast `ksiegi_dokumenty.niezaksiegowane_w_ksiegach`). KAŻDY
    poprawny dekret spółki wychodziłby wtedy jako
    `faktura_sprzedazy_niekompletna` z `blokuje_wysylke=True`.

    Dekretacja idzie przez `ksiegi_dokumenty.dokoncz_dekretacje`, a nie
    przez samo `zadekretuj_fakture_sprzedazy`: kontrakt uznaje fakturę
    za kompletną dopiero wtedy, gdy ma ORAZ aktywny dekret, ORAZ wiersz
    w rejestrze VAT sprzedaży — i to `dokoncz_dekretacje` robi oba."""
    faktura_id = _wstaw_fakture_sprzedazy(spolka.conn)

    przed = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
    assert [p.kod for p in przed.problemy if p.kod == "faktura_sprzedazy_niekompletna"]

    ksiegi_dokumenty.dokoncz_dekretacje(
        spolka.cfg,
        spolka.conn,
        faktura_id,
        kontekst=kontekst_testowy("dekretacja FV/2026/1"),
        termin=_TERMIN,
    )

    po = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
    assert [
        p.kod for p in po.problemy if p.kod == "faktura_sprzedazy_niekompletna"
    ] == []

# ---------------------------------------------------------------------
# 3. Żadna podpowiedź nie odsyła do polecenia, które odmówi
# ---------------------------------------------------------------------

def test_zaden_problem_spolki_nie_odsyla_do_kpir_zaksieguj(spolka) -> None:
    """Kryterium odbioru nr 3 — jedna asercja pokrywająca OBIE
    podpowiedzi KPiR-owe procesu: krok 1 (`zakup_niezaksiegowany`) i
    krok 3 (`faktura_sprzedazy_niekompletna`).

    Ryzyko: pominięcie tej drugiej daje spółce
    ekran, który po naprawie kroku 1 dalej odsyła do odmowy. Dlatego stan
    bazy zawiera OBA źródła naraz, a test sprawdza, że oba wyszły."""
    _wstaw_fakture_sprzedazy(spolka.conn)
    _wstaw_fakture_zakupu_z_ksef(spolka.conn)

    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
    kody = {p.kod for p in stan.problemy}
    assert "zakup_niezaksiegowany" in kody, "krok 1 nie zgłosił faktury zakupu"
    assert "faktura_sprzedazy_niekompletna" in kody, "krok 3 nie zgłosił sprzedaży"

    winne = [
        (p.kod, p.rozwiazanie)
        for p in stan.problemy
        if "kpir zaksieguj" in p.rozwiazanie
    ]
    assert winne == [], (
        "podpowiedź naprawy odsyła spółkę do polecenia toru KPiR, które "
        f"odmówi jej z `uslugi.kpir.wymagaj_kpir`: {winne}"
    )
    # Druga strona tej samej asercji: podpowiedź MA wskazywać polecenie,
    # które dla spółki działa. Sama nieobecność „kpir zaksieguj"
    # przeszłaby też przy pustym `rozwiazanie`.
    assert any("ksiegi dekret zakup" in p.rozwiazanie for p in stan.problemy)
    assert any("ksiegi dekret sprzedaz" in p.rozwiazanie for p in stan.problemy)

# ---------------------------------------------------------------------
# 4. Krok 7 mówi o okresie obrotowym
# ---------------------------------------------------------------------

def test_podsumowanie_zamkniecia_mowi_o_okresie_obrotowym(spolka) -> None:
    """Kryterium odbioru nr 4.

    Jednostką zamknięcia spółki jest OKRES OBROTOWY (ustawa o
    rachunkowości, art. 12 ust. 2), nie miesiąc — model widoku kroku 7
    musi więc nieść jego identyfikator i nazwę, a kwoty podsumowania
    muszą być kwotami toru CIT."""
    # Deklaracji za lipiec w programie nie ma, więc VAT za sierpień ma kwotę tylko po wpisie człowieka.
    # Bez wpisu nazwa wiersza VAT niesie powód, a ten test mierzy same nazwy.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka.cfg, spolka.conn, _OKRES, "0", kontekst=kontekst_testowy("zamknięcie spółki"))
    podsumowanie = uslugi_rozliczenie.podsumowanie_zamkniecia(
        spolka.cfg, spolka.conn, _OKRES
    )

    okresy = uslugi_ksiegi.okresy(spolka.conn)
    assert podsumowanie.okres_obrotowy_id == okresy[0].id
    assert podsumowanie.okres_obrotowy_nazwa == "2026"
    assert tuple(nazwa for nazwa, _ in podsumowanie.kwoty) == ("Zaliczka CIT", "VAT")

def test_podsumowanie_jdg_zostaje_bez_okresu_obrotowego(jdg) -> None:
    """Druga gałąź tej samej funkcji: jednoosobowa działalność okresów
    obrotowych nie ma i pola mają to mówić pustką, a nie liczbą z
    cudzej tabeli."""
    # Jak w teście spółki: wpis człowieka (zero) za sierpień, żeby VAT miał kwotę, a nie powód braku.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(jdg.cfg, jdg.conn, _OKRES, "0", kontekst=kontekst_testowy("zamknięcie JDG"))
    podsumowanie = uslugi_rozliczenie.podsumowanie_zamkniecia(
        jdg.cfg, jdg.conn, _OKRES
    )

    assert podsumowanie.okres_obrotowy_id is None
    assert podsumowanie.okres_obrotowy_nazwa == ""
    assert tuple(nazwa for nazwa, _ in podsumowanie.kwoty) == (
        "PIT-36L",
        "Składka zdrowotna",
        "VAT",
    )

# ---------------------------------------------------------------------
# 5. Siedem kroków jedną funkcją, także z wiersza poleceń
# ---------------------------------------------------------------------

def test_domkniecie_miesiaca_szuka_po_operacji_przez_indeks(spolka) -> None:
    """Miękkie domknięcie szuka wiersza `rozliczenie_miesiac_domkniety` po kolumnie `operacja`. Plan wykonanego
    zapytania ma wymieniać indeks `idx_dziennik_zdarzen_operacja` (migracja 0505), a nie czytać całej tabeli.
    Zapytanie bierze się z przechwyconego SQL przy publicznym `bramka_miesiaca`, a nie z prywatnej nazwy
    `_domkniecie_miekkie_ts`, więc zmiana nazwy tej funkcji nie łamie testu.
    Ręcznie: dla operacji `rozliczenie_miesiac_domkniety` plan ma postać
    `SEARCH dziennik_zdarzen USING INDEX idx_dziennik_zdarzen_operacja (operacja=?)`. Przed poprawką plan to
    `SCAN dziennik_zdarzen`, więc asercja pada."""
    conn = spolka.conn
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        uslugi_rozliczenie.bramka_miesiaca(spolka.cfg, conn, _OKRES)
    finally:
        conn.set_trace_callback(None)
    # Trace podaje SQL z podstawionymi parametrami, więc nazwa operacji jest w tekście zapytania.
    domkniecia = {z for z in zapytania if "FROM dziennik_zdarzen" in z and "rozliczenie_miesiac_domkniety" in z}
    assert domkniecia, "miękkie domknięcie nie czyta dziennika"
    for zapytanie in domkniecia:
        plan = " ".join(str(w[3]) for w in conn.execute("EXPLAIN QUERY PLAN " + zapytanie).fetchall())
        assert "idx_dziennik_zdarzen_operacja" in plan, plan


def test_stan_miesiaca_spolki_daje_siedem_krokow(spolka) -> None:
    """Wymaganie: `stan_miesiaca` jest JEDNYM wejściem obu form.

    Mutacja, która to czerwieni: przywrócenie `_brama_kpir` przy grupie
    `rozliczenie` albo dołożenie odmowy do samej funkcji."""
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)

    assert len(stan.kroki) == 7
    assert [k.nazwa for k in stan.kroki] == list(uslugi_rozliczenie.NAZWY_KROKOW)
    assert stan.okres == _OKRES

def test_braki_spolki_to_tylko_e_mail_spolki(spolka) -> None:
    """Wysyłkę JPK spółki blokuje tylko to, czego spółka potrzebuje: e-mail spółki, bo szablon
    zostawia `[spolka] email` pusty. Spółka nie ma `[podatnik]`, pracodawców ani kwoty przychodu z PIT, a kod
    urzędu bierze się z profilu w bazie (0202 w fixture), nie z pustego `[jpk]`. Dawniej jedna lista dla obu
    form dawała cztery fałszywe braki i okno nigdy nie wysyłało JPK spółki. Mutacja: wspólna lista pól
    osoby fizycznej dla spółki czerwieni ten test."""
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)

    assert stan.braki_konfiguracji == (
        "E-mail spółki (wymagany w JPK_V7M) — nieuzupełniony w config.toml [spolka] email",
    )


def _zaplac_naleznosci(conn, platnosci, *, data_wplaty: date) -> None:
    """Wpłaca każdą należną kwotę okresu co do grosza. Pozycja z kwotą zero nie ma czego wpłacać."""
    for pozycja in platnosci.pozycje:
        assert pozycja.kwota is not None
        if pozycja.kwota > 0:
            wplaty.zapisz(
                conn,
                rodzaj=pozycja.rodzaj,
                okres=platnosci.okres,
                kwota=pozycja.kwota,
                data_wplaty=data_wplaty,
            )


def test_krok_6_spolki_domyka_sie_po_naleznych_kwotach_toru_cit(spolka) -> None:
    """Krok 6 domyka się po zapłaceniu należnych kwot toru CIT i VAT, a nie po samym rodzaju.

    Dawniej wystarczało, że za okres była jakakolwiek wpłata każdego rodzaju z toru, więc 100,00 zł
    przy należnej kwocie większej niż 100,00 zł już zamykało krok. Pozycje czyta ten sam kod co ekran Płatności."""
    # Sprzedaż sierpniowa: 1000,00 zł netto, VAT 230,00 zł. Bez niej VAT wynosi 0 i nie ma czego domykać.
    faktura_id = _wstaw_fakture_sprzedazy(spolka.conn)
    ksiegi_dokumenty.dokoncz_dekretacje(
        spolka.cfg,
        spolka.conn,
        faktura_id,
        kontekst=kontekst_testowy("sprzedaż sierpniowa do ksiąg"),
        termin=_TERMIN,
    )
    # Sama sprzedaż 1000,00 zł netto to podatek 9 % = 90,00 zł, poniżej progu 1000 zł z art. 25 ust. 18 CIT, więc zaliczki nie ma.
    # Druga sprzedaż sierpnia 20 000,00 zł netto za gotówkę: dochód narastająco 21 000,00 zł, 9 % = 1 890,00 zł (ponad próg).
    uslugi_ksiegi.zaksieguj_dekret(
        spolka.conn,
        kontekst=kontekst_testowy("sprzedaż sierpniowa za gotówkę do ksiąg"),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="FV/2026/8 za gotówkę",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    # Nadwyżka za sierpień wpisana przez człowieka (zero), bo deklaracji za lipiec w programie nie ma.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka.cfg, spolka.conn, _OKRES, "0", kontekst=kontekst_testowy("krok 6 spółki"))
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, _OKRES, dzisiaj=date(2026, 9, 1)
    )
    assert tuple(p.rodzaj for p in platnosci.pozycje) == (
        wplaty.RODZAJ_ZALICZKA_CIT,
        wplaty.RODZAJ_VAT,
    )
    cit, vat = platnosci.pozycje
    assert vat.kwota == Decimal("230.00")
    assert cit.kwota == Decimal("1890.00")

    def krok_6() -> str:
        return uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES).kroki[5].status

    # C320#3: kontrola ujemna. Bez żadnej wpłaty i po samym VAT-cie krok 6 zostaje „Oczekuje”, a rodzaje wpłat
    # są zapisane jawnie, nie przez stałą `RODZAJE_TORU_CIT`, której test nie mógłby zepsuć.
    assert krok_6() == "Oczekuje"
    wplaty.zapisz(
        spolka.conn, rodzaj=wplaty.RODZAJ_VAT, okres=_OKRES, kwota=vat.kwota, data_wplaty=date(2026, 9, 20)
    )
    assert krok_6() == "Oczekuje"
    wplaty.zapisz(
        spolka.conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        okres=_OKRES,
        kwota=cit.kwota,
        data_wplaty=date(2026, 9, 20),
    )
    assert krok_6() == "Zakończone"


def test_wplata_z_nastepnego_roku_zamyka_krok_6_za_poprzedni_okres(spolka_kwartalna) -> None:
    """Wrzesień kwartalnika: VAT 230,00 zł (1000,00 netto + 23%, ta sama faktura co w teście wyżej).
    Wpłata za wrzesień zrobiona 20.01.2027 ma zamknąć krok 6 za wrzesień 2026. Dawniej `lista(rok=...)`
    filtrowała po ROKU WPŁATY, więc wpłata z 2027 nie liczyła się do 2026 i krok został na „Oczekuje”."""
    conn = spolka_kwartalna.conn
    # Nadwyżka za wrzesień wpisana przez człowieka (zero): bez niej VAT za kwartał nie ma kwoty.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka_kwartalna.cfg, conn, "2026-09", "0", kontekst=kontekst_testowy("wpłata z 2027"))
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna.cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )
    assert platnosci.pozycje[1].kwota == Decimal("230.00")

    _zaplac_naleznosci(conn, platnosci, data_wplaty=date(2027, 1, 20))

    stan = uslugi_rozliczenie.stan_miesiaca(spolka_kwartalna.cfg, conn, "2026-09")
    assert stan.kroki[5].status == "Zakończone"


def test_wplata_o_zlotowke_mniejsza_od_naleznej_nie_zamyka_kroku_6(spolka_kwartalna) -> None:
    """Ta sama faktura, VAT za wrzesień należny 230,00 zł. Wpłata 229,00 zł (o złotówkę za mało) nie
    zamyka kroku 6: zostaje „Oczekuje”. Dawniej sama obecność wpłaty rodzaju VAT dawała „Zakończone”."""
    conn = spolka_kwartalna.conn
    # Nadwyżka za wrzesień wpisana przez człowieka (zero): bez niej VAT za kwartał nie ma kwoty.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka_kwartalna.cfg, conn, "2026-09", "0", kontekst=kontekst_testowy("wpłata o złotówkę"))
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)
    # Zaliczka CIT liczy się z księg: sprzedaż 1000,00 zł netto (VAT 230,00 zł) musi być zadekretowana,
    # inaczej dochód wynosi 0. Zapłata gotówką, żeby nie wchodzić w rozrachunki (osobny test).
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż wrześniowa do ksiąg"),
        data_operacji=date(2026, 9, 5),
        data_zaksiegowania=date(2026, 9, 5),
        opis="FV/2026/9 za gotówkę",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("1230.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("230.00")),
        ],
    )
    # Druga sprzedaż wrześniowa za gotówkę na 20 000,00 zł netto: dochód narastająco 21 000,00 zł, zaliczka CIT
    # 9 % = 1 890,00 zł (ponad próg 1000 zł z art. 25 ust. 18). Sama faktura 1000,00 zł dałaby podatek 90,00 zł,
    # poniżej progu, czyli zaliczkę 0. VAT zostaje 230,00 zł.
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż wrześniowa za gotówkę do ksiąg"),
        data_operacji=date(2026, 9, 5),
        data_zaksiegowania=date(2026, 9, 5),
        opis="FV/2026/10 za gotówkę",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna.cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )
    vat = platnosci.pozycje[1]
    assert vat.kwota == Decimal("230.00")
    cit = platnosci.pozycje[0]
    assert cit.kwota == Decimal("1890.00")
    # Zaliczka CIT zapłacona co do grosza, więc jedyną przyczyną „Oczekuje” jest niedobór VAT: 230,00 − 229,00 = 1,00 zł.
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, okres="2026-09", kwota=cit.kwota, data_wplaty=date(2026, 10, 5)
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_VAT, okres="2026-09", kwota=Decimal("229.00"), data_wplaty=date(2026, 10, 5)
    )

    stan = uslugi_rozliczenie.stan_miesiaca(spolka_kwartalna.cfg, conn, "2026-09")
    assert stan.kroki[5].status == "Oczekuje"

def test_platnosci_spolki_to_cit_i_vat(spolka) -> None:
    """Krok 6, model widoku: dwa zobowiązania toru CIT zamiast trzech
    toru PIT. `RODZAJ_ZALICZKA_CIT` (migracja 0037) dostaje tu swojego
    PIERWSZEGO konsumenta."""
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, _OKRES, dzisiaj=date(2026, 9, 1)
    )

    assert tuple(p.rodzaj for p in platnosci.pozycje) == (
        wplaty.RODZAJ_ZALICZKA_CIT,
        wplaty.RODZAJ_VAT,
    )
    assert tuple(p.nazwa for p in platnosci.pozycje) == ("Zaliczka CIT", "VAT")
    # Termin zaliczki CIT: 20. dnia miesiąca NASTĘPUJĄCEGO po okresie
    # (art. 25 ust. 1a ustawy o CIT), przesunięty na dzień roboczy.
    assert platnosci.pozycje[0].termin == "2026-09-21"
    # Tytuł przelewu: symbol `CIT` (w wykazie mikrorachunku `CIT-8` jest
    # zeznaniem rocznym), okres w zapisie formularza i NIP spółki.
    assert platnosci.pozycje[0].tytul_przelewu == f"CIT 26M08 / NIP {spolka.cfg.firma_nip}"
    assert platnosci.pozycje[1].tytul_przelewu == f"JPK-V7M 26M08 / NIP {spolka.cfg.firma_nip}"

def test_kwartalnik_nie_dostaje_zobowiazania_cit_za_sierpien(spolka) -> None:
    """Krok 6 po: miesiąc SPOZA kalendarza zaliczek nie
    dostaje ani zobowiązania, ani terminu.

    Spółka na zaliczkach KWARTALNYCH (art. 25 ust. 1b ustawy o CIT)
    płaci za marzec, czerwiec, wrzesień i grudzień. Sierpień nie jest jej
    miesiącem rozliczeniowym, a do dostawał pełne zobowiązanie z
    terminem 20.09 — datę wymyśloną, przy której krok 6 zostawał
    „Oczekuje" na zawsze, bo wpłaty za sierpień nigdy nie będzie.

    MUTACJA-DOWOD: usunięcie warunku `okres in miesiace_zaliczek`
    w `_platnosci_miesiaca_ksiegi` czerwieni ten test na asercji
    `(wplaty.RODZAJ_VAT,)` — wraca para (CIT, VAT)."""
    # Kartoteka domyka poprzednią, nie nadpisuje jej (`podatki.cit
    # .ustal_profil`), więc nowa musi zaczynać się PO tamtej. Kalendarz
    # zaliczek okresu liczy się z kartoteki obowiązującej w `data_do`,
    # czyli z tej.
    uslugi_cit.ustal_profil(
        spolka.conn,
        kontekst=kontekst_testowy("kartoteka kwartalna"),
        obowiazuje_od=date(2026, 2, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="kwartalna",
        podstawa="uchwała ZW nr 2/2026 — zaliczki kwartalne",
    )

    sierpien = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, "2026-08", dzisiaj=date(2026, 9, 1)
    )
    wrzesien = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )

    assert tuple(p.rodzaj for p in sierpien.pozycje) == (wplaty.RODZAJ_VAT,), [
        p.nazwa for p in sierpien.pozycje
    ]
    # Wrzesień KOŃCZY kwartał — zobowiązanie jest, i to jest para
    # kontrolna: sierpień znika przez kalendarz zaliczek, nie przez to,
    # że gałąź CIT przestała działać.
    assert tuple(p.rodzaj for p in wrzesien.pozycje) == (
        wplaty.RODZAJ_ZALICZKA_CIT,
        wplaty.RODZAJ_VAT,
    ), [p.nazwa for p in wrzesien.pozycje]
    assert wrzesien.pozycje[0].termin == "2026-10-20"

def test_krok_6_kwartalnika_w_sierpniu_domyka_sie_samym_vatem(spolka) -> None:
    """C320#2: sierpień spółki na zaliczkach kwartalnych nie ma zobowiązania CIT (kalendarz zaliczek), więc krok 6
    domyka się wpłatą samego VAT-u. Ręcznie: faktura 1000,00 zł netto + 23% = 230,00 zł VAT za sierpień, VAT
    miesięczny, więc należne 230,00 zł. Przed poprawką krok 6 wymagał też zaliczki CIT i zostawał „Oczekuje”."""
    uslugi_cit.ustal_profil(
        spolka.conn,
        kontekst=kontekst_testowy("kartoteka kwartalna"),
        obowiazuje_od=date(2026, 2, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="kwartalna",
        podstawa="uchwała ZW nr 2/2026 — zaliczki kwartalne",
    )
    faktura_id = _dodaj_fakture_sprzedazy(spolka.conn, numer="FV/2026/8", data="2026-08-05")
    rejestr_vat_model.zasilanie_sprzedaz(spolka.conn, faktura_id)
    # Brak deklaracji za lipiec w programie: P_39 za sierpień wpisuje człowiek (zero), inaczej kwota VAT jest nieznana.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka.cfg, spolka.conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka za sierpień"))
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, "2026-08", dzisiaj=date(2026, 9, 1)
    )
    assert tuple(p.rodzaj for p in platnosci.pozycje) == (wplaty.RODZAJ_VAT,)
    assert platnosci.pozycje[0].kwota == Decimal("230.00")

    def krok_6() -> str:
        return uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-08").kroki[5].status

    assert krok_6() == "Oczekuje"
    wplaty.zapisz(
        spolka.conn, rodzaj=wplaty.RODZAJ_VAT, okres="2026-08", kwota=Decimal("230.00"), data_wplaty=date(2026, 9, 20)
    )
    assert krok_6() == "Zakończone"


def test_kwartalnik_spolki_w_sierpniu_bez_wiersza_vat_tylko_informacja(spolka_kwartalna) -> None:
    """Krok 6, metoda kwartalna: sierpień (miesiąc 2 kwartału) nie ma wiersza
    VAT ani kwoty, bo wpłata przychodzi raz za kwartał (art. 103 ust. 2 ustawy
    o VAT). Zdanie informacyjne mówi, kiedy i z jakim tytułem. CIT w tej
    fixture jest miesięczny, więc zostaje sam tor CIT."""
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna.cfg, spolka_kwartalna.conn, _OKRES, dzisiaj=date(2026, 9, 1)
    )

    assert tuple(p.rodzaj for p in platnosci.pozycje) == (wplaty.RODZAJ_ZALICZKA_CIT,)
    # Dwa zdania: termin wpłaty za kwartał oraz ostrzeżenie o 12 miesiącach,
    # bo profil czynny zaczyna się mniej niż 12 miesięcy przed pierwszym dniem kwartału.
    assert len(platnosci.informacje) == 2
    assert "26.10.2026" in platnosci.informacje[0]
    assert "JPK-V7K 26K03" in platnosci.informacje[0]
    assert platnosci.informacje[1].startswith("UWAGA: wiersz kartoteki czynnego podatnika")


def test_kwartalnik_spolki_we_wrzesniu_wplata_za_kwartal_z_kwota_terminem_i_tytulem(
    spolka_kwartalna,
) -> None:
    """Wrzesień kończy kwartał: jedna wpłata VAT za cały kwartał. Kwota to P_51
    kwartalny z ręcznie liczonej faktury: 1000,00 netto + 23% = 230,00 zł VAT.
    Termin 26.10.2026 (25.10 to niedziela, art. 103 ust. 2 ustawy o VAT), tytuł
    JPK-V7K za III kwartał (26K03). W miesiącu 3 zostaje tylko ostrzeżenie o 12
    miesiącach, bo wpłata jest już zobowiązaniem tego miesiąca."""
    conn = spolka_kwartalna.conn
    # Nadwyżka za wrzesień wpisana przez człowieka (zero): bez niej VAT za kwartał nie ma kwoty.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka_kwartalna.cfg, conn, "2026-09", "0", kontekst=kontekst_testowy("wpłata za kwartał"))
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna.cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )

    assert tuple(p.rodzaj for p in platnosci.pozycje) == (
        wplaty.RODZAJ_ZALICZKA_CIT,
        wplaty.RODZAJ_VAT,
    )
    vat = platnosci.pozycje[1]
    assert vat.kwota == Decimal("230.00")
    assert vat.termin == "2026-10-26"
    assert vat.tytul_przelewu == f"JPK-V7K 26K03 / NIP {spolka_kwartalna.cfg.firma_nip}"
    assert len(platnosci.informacje) == 1
    assert platnosci.informacje[0].startswith("UWAGA: wiersz kartoteki czynnego podatnika")


def test_status_kroku_4_nie_klamie_wobec_karty_zaliczki(spolka) -> None:
    """ krok 4 i karta „Zaliczka CIT" mają mówić to samo, bo obie
    pytają teraz `_zaliczka_cit_lub_powod` — status z DOWODU, nie z
    istnienia przesłanek.

    Niezmiennik sprawdzany na czterech stanach bazy: „Zakończone" wolno
    postawić WYŁĄCZNIE wtedy, gdy karta pokazuje kwotę. Odwrotnie:
    kwota na karcie wyklucza „Zablokowane".

    Uwaga do dowodu mutacyjnego: cofnięcie samego (powrót do
    `profil_lub_brak` jako przesłanki) NIE czerwieni tego testu i nie
    powinno — obie drogi pytają dziś o kartotekę tego samego dnia
    (`min(koniec miesiąca, okres.data_do)`), a odmowa `podatki.cit_dzien_poza_okresem`
    jest z `_okres_obrotowy_miesiaca` nieosiągalny. Ten test jest więc
    ZAPADKĄ na przyszłość, nie dowodem zmiany zachowania; zmianą jest
    to, że rozjazd przestał być możliwy z konstrukcji."""
    stany = []
    for opis, przygotuj in (
        (
            "pełny stan",
            lambda: uslugi_ksiegi.zaksieguj_dekret(
                spolka.conn,
                kontekst=kontekst_testowy("dekret sierpnia"),
                data_operacji=date(2026, 8, 10),
                data_zaksiegowania=date(2026, 8, 10),
                opis="Sprzedaż usługi testowej",
                pozycje=[
                    PozycjaDekretu("130", "Wn", Decimal("500.00")),
                    PozycjaDekretu("700", "Ma", Decimal("500.00")),
                ],
            ),
        ),
        ("bez kartoteki", lambda: spolka.conn.execute("DELETE FROM profil_cit")),
    ):
        przygotuj()
        spolka.conn.commit()
        stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
        wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(
            spolka.cfg, spolka.conn, _OKRES
        )
        cit = [p for p in wyliczenia.pozycje if p.nazwa == "Zaliczka CIT"][0]
        stany.append((opis, stan.kroki[3].status, cit.kwota_tekst))

    for opis, status, kwota in stany:
        if status == "Zakończone":
            assert kwota != "—", (opis, status, kwota)
        if status == "Zablokowane":
            assert kwota == "—", (opis, status, kwota)
    assert [s for _, s, _ in stany] == ["Zakończone", "Zablokowane"], stany

def test_bez_kartoteki_zobowiazanie_cit_bez_terminu_i_z_powodem(spolka) -> None:
    """ od strony braku i reguła twarda 5: bez kartoteki podatkowej
    program nie zna ani kwoty, ani kalendarza zaliczek — więc nie wpisuje
    terminu i nie składa tytułu przelewu, tylko mówi, czego brakuje.

    MUTACJA-DOWOD: przywrócenie `termin=termin_cit` (20. dnia
    następnego miesiąca) w gałęzi `powod_kalendarza` czerwieni ten test
    na asercji `cit.termin == ""`."""
    spolka.conn.execute("DELETE FROM profil_cit")
    spolka.conn.commit()

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, _OKRES, dzisiaj=date(2026, 9, 1)
    )

    cit = platnosci.pozycje[0]
    assert cit.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT
    assert cit.termin == "", cit
    assert cit.tytul_przelewu == "", cit
    assert cit.kwota_tekst == "—", cit
    assert "cit profil ustal" in cit.nazwa, cit.nazwa

def test_cli_rozliczenie_status_spolki_konczy_sie_zerem(spolka, capsys) -> None:
    """Mierzone przez `main` —
    tą samą drogą, którą idzie właściciel.

    Rozróżnienie w asercjach jest istotne: napisy „PIT-36L" i „Składka
    zdrowotna" MAJĄ paść w wydruku, ale wyłącznie w zdaniach „nie
    dotyczy". Test pyta więc o WIERSZ KARTY (`  Nazwa: kwota`), a nie o
    samo wystąpienie napisu — inaczej przeszedłby też wydruk, który
    ukrywa te pozycje zamiast je wyjaśniać."""
    # Spółka istnieje od początku roku, a program nie ma deklaracji za lipiec, więc nadwyżka do
    # przeniesienia (P_39) za sierpień jest znana tylko z wpisu człowieka. Zero jest kwotą.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka.cfg, spolka.conn, _OKRES, "0", kontekst=kontekst_testowy("status spółki"))
    spolka.conn.close()
    kod = main(
        ["--config", str(spolka.plik_config), "rozliczenie", "status",
         "--okres", _OKRES]
    )
    wydruk = capsys.readouterr().out

    assert kod == 0, wydruk
    assert "Traceback" not in wydruk
    for numer, nazwa in enumerate(uslugi_rozliczenie.NAZWY_KROKOW, start=1):
        assert f"  {numer}. {nazwa}: " in wydruk
    assert "  Zaliczka CIT: " in wydruk
    assert "  PIT-36L: " not in wydruk
    assert "  Składka zdrowotna: " not in wydruk
    assert "nie dotyczy spółki z o.o." in wydruk
    # Spółka miesiąca nie ZAMYKA — domyka go miękko. Napis „można
    # zamknąć miesiąc" obiecywałby jej czynność, której w jej torze nie ma.
    assert "Można domknąć miesiąc: TAK" in wydruk
    assert "Można zamknąć miesiąc" not in wydruk

# ---------------------------------------------------------------------
# 6. Miękkie domknięcie zostawia ślad
# ---------------------------------------------------------------------

def test_domkniecie_zapisuje_wiersz_w_dzienniku_zdarzen(spolka) -> None:
    """Wymaganie i reguła twarda 3 naraz: dowodem domknięcia jest
    WIERSZ W BAZIE, nie napis „domknięto".

    Sprawdzane są wszystkie trzy pola, których wymaga: okres, wersja
    reguł użytych do sprawdzenia i lista spełnionych warunków. Wersja
    reguł idzie ze stempla CIT (`rejestr_regul.wersja_regul_cit`), nie
    PIT-owego — stempel PIT-owy przy kwocie CIT-owej byłby napisem
    poprawnym i fałszywym."""
    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg,
        spolka.conn,
        _OKRES,
        kontekst=kontekst_testowy("domknięcie sierpnia"),
    )
    spolka.conn.close()

    wpisy = _wpisy_dziennika(
        spolka.sciezka_bazy, uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA
    )
    assert len(wpisy) == 1
    dane_po = wpisy[0]["dane_po"]
    assert isinstance(dane_po, dict)
    assert dane_po["okres"] == _OKRES
    assert dane_po["wersja_regul"]
    assert len(dane_po["warunki_spelnione"]) == 6
    assert dane_po["warunki_spelnione"][0].startswith("krok 1 Dokumenty: ")
    # Domknięcie bez obejścia niczego nie ma „wbrew czemu" — pusta lista,
    # nie brak klucza: odbiorca ma odróżnić „nic nie obeszliśmy" od
    # „starszy wpis nie miał jeszcze tego pola".
    assert dane_po["wbrew_czemu"] == []

def test_domkniecie_wbrew_ostrzezeniom_zapisuje_wbrew_czemu(spolka) -> None:
    """Furtka jest ta sama, co przy zamknięciu miesiąca KPiR — razem z
    wymogiem uzasadnienia. Ślad ma powiedzieć, WBREW CZEMU miesiąc
    uznano za domknięty; bez tego wpis mówi tylko „domknięto" i nie da
    się z niego odtworzyć, co właściciel wtedy sprawdził.

    Blokada obchodzalna programu to miękki duplikat dokumentu — jedyna,
    o której program „coś podejrzewa" i nie ma gdzie zapisać
    „obejrzałem, w porządku"."""
    for numer in ("FV/2026/1", "FV/2026/2"):
        faktura_id = _wstaw_fakture_sprzedazy(spolka.conn, numer=numer)
        ksiegi_dokumenty.dokoncz_dekretacje(
            spolka.cfg,
            spolka.conn,
            faktura_id,
            kontekst=kontekst_testowy(f"dekretacja {numer}"),
            termin=_TERMIN,
        )
    # Dwa dokumenty o tym samym numerze u tego samego kontrahenta —
    # miękki duplikat, blokada OBCHODZALNA.
    spolka.conn.execute(
        "UPDATE dokument SET numer_dokumentu = 'FV/2026/1' WHERE numer_dokumentu = 'FV/2026/2'"
    )
    spolka.conn.commit()

    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
    assert any(p.kod == "duplikat_dokumentu" and p.obchodzalna for p in stan.problemy)

    # Bez uzasadnienia furtka jest zamknięta.
    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_rozliczenie.domknij_miesiac(
            spolka.cfg,
            spolka.conn,
            _OKRES,
            kontekst=kontekst_testowy("próba bez uzasadnienia"),
            mimo_ostrzezen=True,
        )

    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg,
        spolka.conn,
        _OKRES,
        kontekst=kontekst_testowy("domknięcie wbrew ostrzeżeniom"),
        mimo_ostrzezen=True,
        uzasadnienie="porównałem oba dokumenty — to ta sama faktura w dwóch kopiach",
    )
    spolka.conn.close()

    wpisy = _wpisy_dziennika(
        spolka.sciezka_bazy, uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA
    )
    assert len(wpisy) == 1, "nieudana próba NIE MA zostawiać wpisu"
    dane_po = wpisy[0]["dane_po"]
    assert isinstance(dane_po, dict)
    assert [w["kod"] for w in dane_po["wbrew_czemu"]] == ["duplikat_dokumentu"]
    assert "ta sama faktura" in dane_po["uzasadnienie"]

def test_krok7_spolki_daje_furtke_tylko_przy_blokadach_obchodzalnych(spolka) -> None:
    """Krok 7 ma pokazać furtkę „Domknij mimo ostrzeżeń”, gdy spółka ma WYŁĄCZNIE blokady obchodzalne
    (miękki duplikat). Bez flagi ekran okna i strony nie ma skąd jej wziąć, a `mozna_zamknac` zostaje
    `False`, więc miesiąca nie domknie się poza wierszem poleceń.

    Dwa dokumenty z tym samym numerem po dekretacji to jedna obchodzalna blokada, więc furtka jest.
    Faktura bez dekretu to blokada NIEobchodzalna (`obchodzalna=False`), więc furtki nie ma.

    Bez poprawki `PodsumowanieZamkniecia` nie ma pola `furtka` (AttributeError), test jest czerwony."""
    for numer in ("FV/2026/1", "FV/2026/2"):
        faktura_id = _wstaw_fakture_sprzedazy(spolka.conn, numer=numer)
        ksiegi_dokumenty.dokoncz_dekretacje(
            spolka.cfg,
            spolka.conn,
            faktura_id,
            kontekst=kontekst_testowy(f"dekretacja {numer}"),
            termin=_TERMIN,
        )
    spolka.conn.execute(
        "UPDATE dokument SET numer_dokumentu = 'FV/2026/1' WHERE numer_dokumentu = 'FV/2026/2'"
    )
    spolka.conn.commit()

    podsumowanie = uslugi_rozliczenie.podsumowanie_zamkniecia(spolka.cfg, spolka.conn, _OKRES)
    assert podsumowanie.mozna_zamknac is False
    assert podsumowanie.furtka is True
    assert [p.kod for p in podsumowanie.problemy_obchodzalne] == ["duplikat_dokumentu"]

    _wstaw_fakture_sprzedazy(spolka.conn, numer="FV/2026/3")
    nieobchodzalne = [
        p
        for p in uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES).problemy
        if p.blokuje_zamkniecie and not p.obchodzalna
    ]
    assert nieobchodzalne, "warunek wstępny: faktura bez dekretu ma dać blokadę nieobchodzalną"
    podsumowanie = uslugi_rozliczenie.podsumowanie_zamkniecia(spolka.cfg, spolka.conn, _OKRES)
    assert podsumowanie.furtka is False
    assert podsumowanie.problemy_obchodzalne == ()


def test_domkniecie_nie_dotyczy_toru_kpir(jdg) -> None:
    """Jednoosobowa działalność ma zamknięcie miesiąca PRAWDZIWE — z
    pieczęcią i sumą kontrolną. Druga, słabsza droga o tej samej nazwie
    dałaby dwie czynności o różnej mocy, czyli dokładnie ten rozjazd,
    którego pilnuje reguła twarda 4."""
    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_rozliczenie.domknij_miesiac(
            jdg.cfg,
            jdg.conn,
            _OKRES,
            kontekst=kontekst_testowy("próba na JDG"),
        )
    assert "kpir zamknij" in str(blad.value)


def test_miesiac_w_toku_nie_da_sie_zamknac_ani_mimo_ostrzezen(jdg, monkeypatch) -> None:
    """Miesiąc, który jeszcze trwa, nie zamyka się ani przyciskiem, ani CLI, ani furtką `--mimo-ostrzezen`.

    Zamknięcie KPiR pieczętuje księgę na stałe, więc odmowa musi zapaść przed pieczęcią. Dziś
    15.08.2026, więc 2026-08 trwa. Po 31.08.2026 ta sama odmowa znika.
    """
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis", lambda: date(2026, 8, 15))

    stan = uslugi_rozliczenie.stan_miesiaca(jdg.cfg, jdg.conn, "2026-08")
    assert stan.mozna_zamknac is False
    assert "jeszcze trwa" in stan.powod_odmowy_zamkniecia
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_rozliczenie.waliduj_gotowosc_miesiaca(
            jdg.cfg, jdg.conn, "2026-08", mimo_ostrzezen=True, uzasadnienie="sprawdziłem"
        )
    assert blad.value.kod == "rozliczenie.miesiac_trwa"

    monkeypatch.setattr(uslugi_rozliczenie, "_dzis", lambda: date(2026, 9, 1))
    po_koncu = uslugi_rozliczenie.stan_miesiaca(jdg.cfg, jdg.conn, "2026-08")
    assert "jeszcze trwa" not in po_koncu.powod_odmowy_zamkniecia

# ---------------------------------------------------------------------
# 7. Dekret roboczy blokuje wysyłkę JPK_V7M
# ---------------------------------------------------------------------

def test_dekret_roboczy_blokuje_wysylke_jpk_v7m(spolka) -> None:
    """Wymaganie, mierzone SELECT-em i bramą naraz.

    Niezatwierdzony dekret znaczy, że księgi jeszcze nie widzą operacji,
    którą deklaracja mogłaby wykazać. Tor KPiR blokuje wysyłkę przy
    niekompletnej fakturze; tor ksiąg zachowuje tę samą regułę. Blokada
    jest ODWRACALNA — zatwierdzenie dekretu ją zdejmuje — i test mierzy
    obie strony tej odwracalności.

    Mutacja, która to czerwieni: `blokuje_wysylke=False` przy problemie
    `dekret_roboczy` w `uslugi.rozliczenie._problemy_ksiag`."""
    dekret_id = uslugi_ksiegi.zapisz_dekret_roboczy(
        spolka.conn,
        kontekst=kontekst_testowy("dekret roboczy sierpnia"),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Polecenie księgowania — do sprawdzenia",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
        ],
    )

    # Dowód z bazy, nie z obiektu: wiersz `dekret` ma status 'roboczy'.
    status = spolka.conn.execute(
        "SELECT status FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone()[0]
    assert status == "roboczy"

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_rozliczenie.waliduj_gotowosc_wysylki(spolka.cfg, spolka.conn, _OKRES)
    assert "roboczy" in str(blad.value).lower()

    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES)
    roboczy = [p for p in stan.problemy if p.kod == "dekret_roboczy"]
    assert len(roboczy) == 1
    assert roboczy[0].blokuje_wysylke is True
    assert roboczy[0].blokuje_zamkniecie is True
    assert roboczy[0].obchodzalna is False

    # Odwracalność: zatwierdzenie zdejmuje blokadę.
    uslugi_ksiegi.zatwierdz_dekret(
        spolka.cfg,
        spolka.conn,
        kontekst=kontekst_testowy("zatwierdzenie dekretu"),
        dekret_id=dekret_id,
    )
    uslugi_rozliczenie.waliduj_gotowosc_wysylki(spolka.cfg, spolka.conn, _OKRES)


def test_stan_i_pulpit_nie_licza_numerow_dziennika(spolka) -> None:
    """`stan_miesiaca` i pulpit nie wykonują zapytania z podzapytaniem `nr_k` (numer z dziennika liczony
    po całym okresie dla każdego wiersza). Miesiąc z dwoma dekretami, jednym roboczym: dokładnie jeden problem
    `dekret_roboczy`, z numerem i opisem jak dziś. Dziś oba odczyty wykonują SELECT z tym podzapytaniem."""
    from eliczydlo.uslugi import pulpit as uslugi_pulpit

    conn = spolka.conn
    zatwierdzany = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("dekret zatwierdzony"),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Zatwierdzony dekret sierpnia",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100.00")),
        ],
    )
    uslugi_ksiegi.zatwierdz_dekret(
        spolka.cfg, conn, kontekst=kontekst_testowy("zatwierdzenie dekretu"), dekret_id=zatwierdzany
    )
    roboczy_id = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("dekret roboczy sierpnia"),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Polecenie księgowania — do sprawdzenia",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
        ],
    )
    numer_roboczego = conn.execute("SELECT numer FROM dekret WHERE id = ?", (roboczy_id,)).fetchone()[0]

    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, conn, _OKRES)
        uslugi_pulpit.dane_pulpitu(conn=conn, cfg=spolka.cfg, rok=2026, dzisiaj=_SPRZEDAZ)
    finally:
        conn.set_trace_callback(None)

    # Samo "nr_k" trafia też w kolumnę nr_ksef listy faktur zakupu; szukamy aliasu podzapytania numeru.
    assert not [z for z in zapytania if re.search(r"\bnr_k\b", z)]
    roboczy = [p for p in stan.problemy if p.kod == "dekret_roboczy"]
    assert len(roboczy) == 1
    assert roboczy[0].numer_dokumentu == f"dekret {numer_roboczego}"
    assert "Polecenie księgowania" in roboczy[0].opis


def test_brak_okresu_obrotowego_jest_zdaniem_a_nie_pusta_lista(
    tmp_path: Path,
) -> None:
    """Spółka bez okresu obrotowego nie ma czego domykać — i ma się tego
    dowiedzieć zdaniem z poleceniem naprawczym.

    Pusta lista problemów wyglądałaby jak „nic do zrobienia", czyli
    dokładnie odwrotnie niż stan faktyczny."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-bez-okresu",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, _OKRES)
    finally:
        conn.close()

    braki = [p for p in stan.problemy if p.kod == "brak_okresu_obrotowego"]
    assert len(braki) == 1
    assert braki[0].blokuje_zamkniecie is True
    assert braki[0].blokuje_wysylke is True
    assert "ksiegi okres otworz" in braki[0].rozwiazanie
    assert stan.kroki[3].status == "Zablokowane"

def test_waliduj_gotowosc_roku_spolki_liczy_okresem_obrotowym(spolka) -> None:
    """Wymaganie: rokiem spółki jest okres obrotowy, nie kalendarz.

    Rok bez okresu obrotowego jest ODMOWĄ z nazwanym brakiem, nie cichym
    powrotem do dwunastu miesięcy kalendarzowych — te pytałyby o
    miesiące, których księgi nie obejmują."""
    # Rok pokryty okresem 2026 przechodzi bez wyjątku.
    uslugi_rozliczenie.waliduj_gotowosc_roku(spolka.cfg, spolka.conn, 2026)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_rozliczenie.waliduj_gotowosc_roku(spolka.cfg, spolka.conn, 2030)
    assert "okresu obrotowego" in str(blad.value)
    assert "CO ZROBIĆ" in str(blad.value)

    # Blokada w miesiącu okresu odmawia roku. Próba KSeF z 6.08.2026 leży w miesiącu 2026-08,
    # więc rok 2026 ma się nie zamknąć (ręcznie: 1 blokada, jeden miesiąc, kod rozliczenie.rok_niegotowy).
    _wstaw_wyslana_fakture_z_proba(
        spolka.conn, numer="FV/2026/8/2", nr_w_roku=82, data=date(2026, 8, 6)
    )
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.waliduj_gotowosc_roku(spolka.cfg, spolka.conn, 2026)
    assert odmowa.value.kod == "rozliczenie.rok_niegotowy"
    assert "2026-08" in str(odmowa.value)


def _wstaw_wyslana_fakture_z_proba(
    conn: sqlite3.Connection, *, numer: str, nr_w_roku: int, data: date
) -> int:
    """Faktura sprzedaży wysłana do KSeF bez zakończonej próby (`proba_wysylki_ksef`), jak w teście bramki okresu."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES (?, ?, ?, ?, ?, ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230', 'wyslana')
        """,
        (numer, data.year, nr_w_roku, data.isoformat(), data.isoformat(), NIP_TESTOWY),
    )
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = ?", (numer,)).fetchone()[0]
    conn.execute("INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')", (faktura_id,))
    conn.commit()
    return faktura_id


def test_roku_spolki_pyta_o_trzynasty_miesiac_okresu(spolka_13_miesiecy) -> None:
    """Okres 1.01.2026-31.01.2027 ma trzynaście miesięcy. Bramka roku pyta o cały okres obrotowy,
    nie o dwanaście miesięcy kalendarza: otwarta próba KSeF ze stycznia 2027 zamyka rok 2026.
    Bez tego miesiąca w zbiorze bramka przepuściłaby rok z wiszącą wysyłką."""
    cfg, conn = spolka_13_miesiecy.cfg, spolka_13_miesiecy.conn
    uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, 2026)

    _wstaw_wyslana_fakture_z_proba(conn, numer="FV/2027/1/1", nr_w_roku=11, data=date(2027, 1, 15))
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, 2026)
    assert odmowa.value.kod == "rozliczenie.rok_niegotowy"
    assert "2027-01" in str(odmowa.value)


def test_zamkniecie_okresu_dluzszego_niz_rok_odmawia_przed_pieczecia(spolka_13_miesiecy) -> None:
    """Pieczęć okresu 13-miesięcznego nie może zapaść przy wiszącej próbie KSeF ze stycznia 2027.

    Odmowa idzie z usługi `zamknij_okres_obrotowy`, więc CLI, okno i strona (wszystkie przez
    `polecenia.zamknij_okres`) dostają ten sam kod, a w bazie nie ma ani zamknięcia, ani zmiany statusu.

    MUTACJA-DOWOD: usunięcie bramki z `zamknij_okres_obrotowy` przepuszcza zamknięcie: test czerwony."""
    from eliczydlo.klienci import polecenia

    cfg, conn = spolka_13_miesiecy.cfg, spolka_13_miesiecy.conn
    _wstaw_wyslana_fakture_z_proba(conn, numer="FV/2027/1/1", nr_w_roku=11, data=date(2027, 1, 15))
    okres_id = uslugi_ksiegi.okresy(conn)[0].id

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            cfg, conn, okres_id, data_zatwierdzenia=date(2027, 2, 1), kontekst=kontekst_testowy("zamknięcie okresu usługi")
        )
    assert blad.value.kod == "rozliczenie.rok_niegotowy"
    assert "2027-01" in str(blad.value)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad_klienta:
        polecenia.zamknij_okres(
            cfg, conn, okres_id, data_zatwierdzenia=date(2027, 2, 1), kontekst=kontekst_testowy("zamknięcie okresu klienta")
        )
    assert blad_klienta.value.kod == "rozliczenie.rok_niegotowy"

    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_okresu").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM okres_obrotowy WHERE id = ?", (okres_id,)).fetchone()[0] == "otwarty"


def _zaliczka_cit_testowa(*, podatek_narastajaco: str, zaplacono: str):
    """Zaliczka CIT kwietnia z ręcznie zadanymi kwotami; dochód i stawka nie wchodzą do należności."""
    from eliczydlo.ksiegi.model import OkresObrotowy
    from eliczydlo.podatki import cit as podatki_cit

    return podatki_cit.Zaliczka(
        miesiac="2026-04",
        dochod=podatki_cit.DochodPodatkowy(
            okres=OkresObrotowy(
                id=1, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31), status="otwarty"
            ),
            na_dzien=date(2026, 4, 30),
            wynik_rachunkowy=Decimal("50000"),
            korekty=(),
        ),
        stawka=Decimal("0.19"),
        status_podatnika="pozostaly",
        podatek_narastajaco=Decimal(podatek_narastajaco),
        zaplacono=Decimal(zaplacono),
        wersja_regul="test",
        prog_nie_wplacania=None,
    )


def test_wplata_czesciowa_zaliczki_cit_nie_odejmuje_sie_dwa_razy(spolka) -> None:
    """Krok 6: zaliczka CIT za kwiecień, podatek narastająco 10 000,00 zł, wcześniej nic nie
    wpłacono, za kwiecień wpłacono 6 000,00 zł. Należność za kwiecień to 10 000,00 zł (przed
    wpłatą), zostaje 4 000,00 zł, status „częściowo”.

    Dawniej kwota pozycji była już pomniejszona o wpłatę tego miesiąca (10 000 − 6 000 = 4 000),
    a status porównywał wpłatę 6 000 z tą resztą i dawał „opłacone”, więc niedopłata znikała.

    MUTACJA-DOWOD: powrót do `kwota=zaliczka_cit.do_zaplaty` w `_zobowiazanie_cit` daje kwotę
    4 000,00 i status „oplacone”: test czerwony."""
    zobowiazanie = uslugi_rozliczenie._zobowiazanie_cit(
        _zaliczka_cit_testowa(podatek_narastajaco="10000", zaplacono="6000"),
        tytul=uslugi_rozliczenie.tytul_zaliczki_cit(spolka.cfg, spolka.conn, "2026-04"),
        termin="2026-05-21",
        odbiorca="Urząd",
        rachunek="0",
        wplacono=Decimal("6000"),
        powod="",
        kwartalna=False,
        podatek_poprzedni=Decimal("0"),
    )

    assert zobowiazanie.kwota == Decimal("10000")
    assert zobowiazanie.status == "czesciowo"
    assert zobowiazanie.zaplacono == Decimal("6000")
    assert zobowiazanie.pozostalo == Decimal("4000")


def test_wplata_zaliczki_cit_liczy_naleznosc_po_wplatach_za_wczesniejsze_miesiace(spolka) -> None:
    """Krok 6: podatek narastająco 10 000,00 zł, za luty wpłacono 2 000,00 zł, za kwiecień 6 000,00 zł.
    Należność za kwiecień przed jego wpłatą to 10 000 − 2 000 = 8 000,00 zł; wpłata 6 000,00 zł
    zostawia 2 000,00 zł do zapłaty, status „częściowo”.

    MUTACJA-DOWOD: pominięcie wpłat za wcześniejsze miesiące (`zaplacono - wplacono`) daje
    należność 10 000,00 i test jest czerwony."""
    zobowiazanie = uslugi_rozliczenie._zobowiazanie_cit(
        _zaliczka_cit_testowa(podatek_narastajaco="10000", zaplacono="8000"),
        tytul=uslugi_rozliczenie.tytul_zaliczki_cit(spolka.cfg, spolka.conn, "2026-04"),
        termin="2026-05-21",
        odbiorca="Urząd",
        rachunek="0",
        wplacono=Decimal("6000"),
        powod="",
        kwartalna=False,
        podatek_poprzedni=Decimal("0"),
    )

    assert zobowiazanie.kwota == Decimal("8000")
    assert zobowiazanie.status == "czesciowo"


def test_zaliczka_cit_kod_qr_niesie_reszte_po_wplatach(spolka, monkeypatch) -> None:
    """Krok 6 i kod QR zaliczki CIT za kwiecień, przez `platnosci_miesiaca`: podatek narastająco 10 000,00 zł,
    bez wpłat za wcześniejsze miesiące (należność 10 000,00 zł). Wpłata częściowa 6 000,00 zł zostawia
    4 000,00 zł, więc kod QR ma 4 000,00 zł, a nie należność. Po wpłacie reszty kod QR nie powstaje.

    Dane ręczne: podatek narastająco 10 000,00 zł, zaplacono (wszystkie wpłaty do kwietnia) 6 000,00 zł,
    potem 10 000,00 zł. Zaliczka dochodu jest zastąpiona tą daną, bo test bada krok 6, nie wyliczenie CIT.

    MUTACJA-DOWOD: powrót do `reszta_po_wplatach=True` w `_zobowiazanie_cit` daje w kodzie QR 10 000,00 zł
    i test jest czerwony."""
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr

    monkeypatch.setattr(
        uslugi_rozliczenie,
        "_zaliczka_cit_lub_powod",
        lambda *_args: (_zaliczka_cit_testowa(podatek_narastajaco="10000", zaplacono="6000"), ""),
    )
    wplaty.zapisz(
        spolka.conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        okres="2026-04",
        kwota=Decimal("6000"),
        data_wplaty=date(2026, 5, 10),
    )
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, "2026-04", dzisiaj=date(2026, 5, 11)
    )
    cit = next(p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT)
    assert cit.kwota == Decimal("10000")
    assert cit.pozostalo == Decimal("4000")
    assert cit.status == "czesciowo"

    kod = uslugi_przelew_qr.generuj(
        spolka.cfg,
        spolka.conn,
        "2026-04",
        wplaty.RODZAJ_ZALICZKA_CIT,
        kontekst=kontekst_testowy("kod QR zaliczki CIT"),
        dzisiaj=date(2026, 5, 11),
    )
    assert kod.kwota == Decimal("4000.00")

    wplaty.zapisz(
        spolka.conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        okres="2026-04",
        kwota=Decimal("4000"),
        data_wplaty=date(2026, 5, 12),
    )
    monkeypatch.setattr(
        uslugi_rozliczenie,
        "_zaliczka_cit_lub_powod",
        lambda *_args: (_zaliczka_cit_testowa(podatek_narastajaco="10000", zaplacono="10000"), ""),
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_przelew_qr.generuj(
            spolka.cfg,
            spolka.conn,
            "2026-04",
            wplaty.RODZAJ_ZALICZKA_CIT,
            kontekst=kontekst_testowy("kod QR zaliczki CIT"),
            dzisiaj=date(2026, 5, 13),
        )
    assert blad.value.kod == "przelew_qr.nic_do_zaplaty"


def test_kwartalnik_spolki_w_sierpniu_krok_4_bez_karty_cit(spolka_kwartalna_cit) -> None:
    """Krok 4, spółka na zaliczkach kwartalnych, sierpień (miesiąc 2 kwartału): zaliczki CIT tego miesiąca
    nie ma, więc karta „Zaliczka CIT” nie pokazuje kwoty i nie wchodzi do „Razem”. Zostaje karta VAT,
    której kwota w miesiącu 2 kwartału wynosi 0,00 zł (wpłata VAT przychodzi za cały kwartał).
    Zdanie o zaliczce kwartalnej stoi w „nie dotyczy”.

    MUTACJA-DOWOD: usunięcie gałęzi `kwartalny_poza_zaliczka` daje dwie karty i test jest czerwony."""
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(
        spolka_kwartalna_cit.cfg, spolka_kwartalna_cit.conn, "2026-08"
    )

    assert tuple(p.nazwa for p in wyliczenia.pozycje) == ("VAT",)
    assert wyliczenia.razem == Decimal("0")
    assert any("Zaliczka CIT" in zdanie for zdanie in wyliczenia.nie_dotyczy)


def test_ryczalt_spolki_w_sierpniu_mowi_o_ryczalcie_a_nie_o_kwartale(spolka_kwartalna_cit) -> None:
    """Spółka na ryczałcie od dochodów spółek (art. 28f i nast. ustawy o CIT) nie płaci zaliczek z art. 25,
    więc zdanie „na zaliczkach kwartalnych płaci je za marzec, czerwiec…” byłoby nieprawdą także w sierpniu.
    Zamiast niego stoi zdanie o ryczałcie z art. 28r ust. 1 (roczna deklaracja). Ten sam miesiąc na kwartalnej
    spółce z zaliczkami zostaje przy zdaniu o kwartale.

    Ryczałt przez UPDATE kartoteki, jak w teście ulgi na złe długi: ten test pilnuje tylko treści zdań.
    MUTACJA-DOWOD: powrót do bezwarunkowego `ZDANIE_CIT_KWARTALNY_POZA_ZALICZKA` daje zdanie o kwartale i test jest czerwony."""
    conn = spolka_kwartalna_cit.conn
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(spolka_kwartalna_cit.cfg, conn, "2026-08")
    assert any("na zaliczkach kwartalnych" in zdanie for zdanie in wyliczenia.nie_dotyczy)

    conn.execute("UPDATE profil_cit SET status_podatnika = 'ryczalt' WHERE obowiazuje_do IS NULL")
    conn.commit()
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(spolka_kwartalna_cit.cfg, conn, "2026-08")
    zdania = [z for z in wyliczenia.nie_dotyczy if z.startswith("Zaliczka CIT")]
    assert zdania == [uslugi_rozliczenie.ZDANIE_CIT_RYCZALT]
    assert "art. 28r ust. 1" in zdania[0]
    assert "kwartalnych" not in zdania[0]


def test_utrata_zwolnienia_z_vat_nie_jest_vat_nie_dotyczy(spolka, monkeypatch) -> None:
    """Profil VAT mówi „zwolniony”, ale zwolnienie straciło moc w sierpniu (art. 113 ust. 5 ustawy o VAT).
    VAT jest wtedy należny i deklaracją jest JPK_V7M, więc ani zdanie informacyjne Płatności, ani wiersz
    JPK kroku 5 nie mogą mówić „VAT nie dotyczy”: wpłaty i deklaracji by wtedy nie było.

    Status z rejestru sprzedaży i profil zwolniony są tu podstawione monkeypatchem; test sprawdza tylko
    treść zdań, kwotę należną liczy `_zobowiazanie_vat` i pilnuje ją inny test.

    MUTACJA-DOWOD: powrót do bezwarunkowego `return (TEKST_VAT_NIE_DOTYCZY,)` w `_informacja_vat` daje
    zdanie „nie dotyczy” i test jest czerwony."""
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *a, **k: False)
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "utrata")

    # Spółka nie ma profilu: tekst o utracie wskazuje kartotekę statusu VAT spółki, a nie profil.
    tekst = uslugi_rozliczenie.tekst_vat_utrata(spolka.cfg)
    assert "kartotekę statusu VAT spółki" in tekst
    assert "profil" not in tekst.lower()

    zdania = uslugi_rozliczenie._informacja_vat(spolka.conn, spolka.cfg, "2026-08")
    assert zdania == (tekst,)
    assert "VAT należny" in zdania[0]
    assert "nie dotyczy" not in zdania[0]

    jpk = uslugi_rozliczenie._pozycja_jpk(spolka.conn, spolka.cfg, "2026-08")
    assert jpk.podpis == "VAT należny: utrata zwolnienia"
    assert jpk.powod_odmowy == tekst


def test_vat_nie_dotyczy_spolki_wskazuje_kartoteke_a_nie_profil(spolka, monkeypatch) -> None:
    """Spółka zwolniona z VAT: Płatności, wiersz JPK, przelew i obie odmowy JPK wskazują kartotekę statusu VAT spółki.
    Profilu podatkowego spółka nie ma, więc zdanie o nim odsyłałoby do miejsca, którego nie zobaczy.

    MUTACJA-DOWOD: `TEKST_VAT_NIE_DOTYCZY` w dowolnym z tych miejsc daje zdanie o profilu i test jest czerwony."""
    from eliczydlo.uslugi import przelew_qr
    from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *a, **k: False)
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu_z_powodem", lambda *a, **k: (False, None))
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "zwolniony")
    tekst = podatki_profil.TEKST_VAT_NIE_DOTYCZY_SPOLKI
    assert "kartoteka statusu VAT spółki" in tekst
    assert "profil" not in tekst.lower()

    assert uslugi_rozliczenie._informacja_vat(spolka.conn, spolka.cfg, "2026-08") == (tekst,)
    assert uslugi_rozliczenie._pozycja_jpk(spolka.conn, spolka.cfg, "2026-08").powod_odmowy == tekst
    with pytest.raises(PodatkiError) as przelew:
        przelew_qr.generuj(spolka.cfg, spolka.conn, "2026-08", wplaty.RODZAJ_VAT, kontekst=kontekst_testowy())
    assert str(przelew.value).startswith(tekst)
    for wymagaj in (uslugi_jpk._wymagaj_metody_miesiecznej, uslugi_jpk._wymagaj_metody_kwartalnej):
        with pytest.raises(VatJpkError) as odmowa:
            wymagaj(spolka.conn, spolka.cfg, "2026-08")
        assert str(odmowa.value).startswith(tekst)


def test_rok_spolki_czyta_zakupy_i_niezaksiegowane_raz(spolka, monkeypatch) -> None:
    """Bramka roku spółki przechodzi dwanaście miesięcy okresu obrotowego, a listy zakupów i niezaksięgowanych
    czyta raz na przejście: zakupy roku 2026 i 2027 (rok następny dla daty księgowej zakupu), niezaksięgowane jeden raz.
    Treść odmowy zostaje ta sama co bez pamięci. Dziś: 36 odczytów zakupów i 12 niezaksięgowanych."""
    from eliczydlo.core import odczyt
    from eliczydlo.ksef import widok as ksef_widok

    wywolania: dict[str, list[int]] = {"roku": [], "niezaksiegowane": []}
    oryginal_roku = ksef_widok.faktury_zakupu_roku
    oryginal_niezaksiegowane = ksiegi_dokumenty.niezaksiegowane_w_ksiegach

    def roku(conn_, rok: int):
        wywolania["roku"].append(rok)
        return oryginal_roku(conn_, rok)

    def niezaksiegowane(conn_):
        wywolania["niezaksiegowane"].append(1)
        return oryginal_niezaksiegowane(conn_)

    monkeypatch.setattr(ksef_widok, "faktury_zakupu_roku", roku)
    monkeypatch.setattr(ksiegi_dokumenty, "niezaksiegowane_w_ksiegach", niezaksiegowane)

    def odmowa() -> str:
        try:
            uslugi_rozliczenie.waliduj_gotowosc_roku(spolka.cfg, spolka.conn, 2026)
        except RozliczenieError as blad:
            return str(blad)
        return ""

    z_pamiecia = odmowa()
    assert sorted(wywolania["roku"]) == [2026, 2027]
    assert len(wywolania["niezaksiegowane"]) == 1

    for lista in wywolania.values():
        lista.clear()
    monkeypatch.setattr(odczyt, "raz", lambda _klucz, licz: licz())
    bez_pamieci = odmowa()
    assert z_pamiecia == bez_pamieci
    assert len(wywolania["roku"]) > 2
    assert len(wywolania["niezaksiegowane"]) > 1


def test_podsumowanie_spolki_liczy_zaliczke_cit_raz(spolka, monkeypatch) -> None:
    """Krok 4, krok 6, karta i suma wyliczeń czytają zaliczkę CIT z jednego odczytu, więc `uslugi.cit.zaliczka`
    idzie raz."""
    wywolania: list[int] = []
    oryginal = uslugi_cit.zaliczka

    def licznik(*args, **kwargs):
        wywolania.append(1)
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(uslugi_cit, "zaliczka", licznik)

    uslugi_rozliczenie.podsumowanie_zamkniecia(spolka.cfg, spolka.conn, "2026-08")

    assert len(wywolania) == 1


def test_domkniecie_miesiaca_czyta_dokumenty_raz(spolka, monkeypatch) -> None:
    """`domknij_miesiac` liczy problemy dokumentów jeden raz. Bramka miesiąca i stan z tego samego
    wyniku, więc drugie liczenie (dziś: bramka i stan osobno) nie wchodzi."""
    wywolania: list[int] = []
    oryginal = uslugi_rozliczenie._problemy_dokumenty

    def licznik(*args, **kwargs):
        wywolania.append(1)
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(uslugi_rozliczenie, "_problemy_dokumenty", licznik)

    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg, spolka.conn, "2026-08", kontekst=kontekst_testowy("domkniecie spolki, licznik")
    )

    assert len(wywolania) == 1


def test_zamkniecie_okresu_odmawia_przy_otwartej_probie_ksef(spolka) -> None:
    """Spółka ma w sierpniu 2026 fakturę wysłaną do KSeF, bez zakończonej próby (`proba_wysylki_ksef`).
    `ksiegi zamknij`, okno i strona idą jedną drogą (`polecenia.zamknij_okres`), więc odmowa bramki
    okresu obrotowego musi zapaść przed pieczecią: kod `rozliczenie.rok_niegotowy`, a w komunikacie
    miesiąc 2026-08.

    Dawniej `uslugi.ksiegi.zamknij_okres` pytał tylko o faktury bez dekretu i raty, więc próba KSeF
    nie blokowała zamknięcia. Okres 2026 nie jest jeszcze zakończony według daty testu, więc bez bramki
    odmowa byłaby `ksiegi.okres_trwa`, nie `rozliczenie.rok_niegotowy`.

    MUTACJA-DOWOD: usunięcie wywołania `waliduj_gotowosc_okresu_obrotowego` z `zamknij_okres_obrotowy`
    daje `KsiegiError` zamiast `RozliczenieError`: test czerwony."""
    from eliczydlo.klienci import polecenia
    from tests.conftest import NIP_TESTOWY, kontekst_testowy

    conn = spolka.conn
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES ('FV/2026/8/1', 2026, 81, '2026-08-05', '2026-08-05', ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230', 'wyslana')
        """,
        (NIP_TESTOWY,),
    )
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/8/1'").fetchone()[0]
    conn.execute("INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')", (faktura_id,))
    conn.commit()
    okres_id = uslugi_ksiegi.okresy(conn)[0].id

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        polecenia.zamknij_okres(
            spolka.cfg,
            conn,
            okres_id,
            data_zatwierdzenia=date(2027, 2, 1),
            kontekst=kontekst_testowy("zamknięcie okresu"),
        )
    assert blad.value.kod == "rozliczenie.rok_niegotowy"
    assert "2026-08" in str(blad.value)


# ---------------------------------------------------------------------
# Kroki 3 i 5 toru ksiąg: rozjazd na 210, miesiąc sprzedaży, kwartał i złożenie JPK
# ---------------------------------------------------------------------


def test_rozjazd_na_koncie_dostawcow_210_blokuje_zamkniecie(spolka) -> None:
    """C185#5: zgodność rozrachunków była liczona tylko dla konta 200 (`KONTO_ODBIORCY`).

    Ręczny dekret Ma na 210.1111111111 bez rozrachunku: 500,00 zł. Saldo konta 210 to -500,00 zł (Ma),
    suma otwartych rozrachunków 0,00 zł, różnica -500,00 zł. Konto 200 jest puste i zgodne. Bez poprawki
    kontrola sprawdza tylko 200, więc rozjazdu na 210 nie ma i miesiąc się domyka."""
    conn = spolka.conn
    uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn,
        kontekst=kontekst_testowy("konto dostawcy"),
        nip=_NIP_ODBIORCY,
        obowiazuje_od=_START,
        konto_syntetyczne="210",
    )
    dekret_id = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("zobowiazanie bez rozrachunku"),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Ręczny dekret na konto dostawcy",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
            PozycjaDekretu(konto_numer=f"210.{_NIP_ODBIORCY}", strona="Ma", kwota=Decimal("500.00")),
        ],
    )
    uslugi_ksiegi.zatwierdz_dekret(
        spolka.cfg, conn, kontekst=kontekst_testowy("zatwierdzenie dekretu"), dekret_id=dekret_id
    )

    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, conn, _OKRES)
    rozjazdy = [p for p in stan.problemy if p.kod == "rozrachunki_niezgodne_z_ksiega"]
    assert [p.numer_dokumentu for p in rozjazdy] == ["210"]
    assert rozjazdy[0].blokuje_zamkniecie is True
    assert "--konto 210 --z-analityka" in rozjazdy[0].rozwiazanie


def test_faktura_bez_dekretu_blokuje_miesiac_sprzedazy_nie_tylko_wystawienia(spolka) -> None:
    """C186#8: sprzedaż 31.12.2026, wystawienie 04.01.2027, bez dekretu i rejestru VAT.

    Obowiązek VAT i data operacji dekretu to 31.12, więc grudzień nie może się domknąć bez tej faktury
    (netto 1000,00 zł, VAT 230,00 zł, brutto 1230,00 zł). Listopad jest czysty. Bez poprawki faktura
    należy do stycznia (miesiąc wystawienia) i grudzień przechodzi."""
    faktura_id = _wstaw_fakture_sprzedazy(spolka.conn)
    spolka.conn.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-12-31', data_wystawienia = '2027-01-04' WHERE id = ?",
        (faktura_id,),
    )
    spolka.conn.commit()

    grudzien = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    blokady = [p for p in grudzien.problemy if p.kod == "faktura_sprzedazy_niekompletna"]
    assert [p.numer_dokumentu for p in blokady] == ["FV/2026/1"]
    assert blokady[0].blokuje_wysylke is True

    listopad = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-11")
    assert [p for p in listopad.problemy if p.kod == "faktura_sprzedazy_niekompletna"] == []


def test_plik_kwartalny_za_marzec_sprawdza_blokady_calego_kwartalu(spolka_kwartalna) -> None:
    """C186#9: JPK_V7K za marzec niesie sprzedaż wszystkich trzech miesięcy (`zbierz_kwartal`).

    Faktura z 20.02.2026 bez dekretu: netto 1000,00 zł, VAT 230,00 zł, trafia do P_51 kwartalnego pliku za
    marzec. Sam marzec jest czysty, więc bez poprawki bramka przepuszcza plik."""
    conn = spolka_kwartalna.conn
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-02-20', data_wystawienia = '2026-02-20' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()

    marzec = uslugi_rozliczenie.stan_miesiaca(spolka_kwartalna.cfg, conn, "2026-03")
    assert [p for p in marzec.problemy if p.blokuje_wysylke] == []

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_rozliczenie.waliduj_gotowosc_wysylki(spolka_kwartalna.cfg, conn, "2026-03")
    assert blad.value.kod == "rozliczenie.wysylka_zablokowana"
    assert "FV/2026/1" in str(blad.value)


def test_czysty_miesiac_bez_zlozonego_jpk_nie_jest_zakonczony(spolka) -> None:
    """C186#10: październik 2026, bez faktur i bez JPK. Brak nierozstrzygniętych prób nie znaczy złożenia,
    więc krok Wysyłki to „Oczekuje” z powodem o JPK. Złożenie zapisane w rejestrze złożeń (rodzaj JPK_V7M,
    status przyjęte) daje „Zakończone”."""
    conn = spolka.conn
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, conn, "2026-10")
    assert stan.kroki[4].status == "Oczekuje"
    assert "2026-10" in stan.kroki[4].powod_blokady

    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', '2026-10', '2026-11-25', 'przyjete', 'recznie')"
    )
    conn.commit()
    po_zlozeniu = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, conn, "2026-10")
    assert po_zlozeniu.kroki[4].status == "Zakończone"


def test_zaliczka_cit_nieznana_nie_dostaje_terminu_ani_tytulu(spolka, monkeypatch) -> None:
    """C187#8: miesiąc z listy zaliczek, ale zaliczki nie da się policzyć (odmowę symuluje monkeypatch).
    Pozycja ma kwotę nieznaną i NIE dostaje terminu ani tytułu przelewu, bo data i gotowy tytuł zachęcałyby
    do wpłaty zgadniętej kwoty. Termin to 2026-09-21, a tytuł „CIT 26M08 / NIP …”."""
    monkeypatch.setattr(
        uslugi_rozliczenie,
        "_zaliczka_cit_lub_powod",
        lambda cfg, conn, okres: (None, "odmowa testowa"),
    )
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka.cfg, spolka.conn, _OKRES, dzisiaj=date(2026, 9, 1)
    )
    cit = platnosci.pozycje[0]
    assert cit.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT
    assert cit.kwota is None
    assert cit.termin == ""
    assert cit.tytul_przelewu == ""


def test_zaliczka_cit_kwartalna_ma_tytul_z_numerem_kwartalu(spolka_kwartalna_cit) -> None:
    """C187#7: spółka na zaliczkach kwartalnych płaci za wrzesień zaliczkę za III kwartał (art. 25 ust. 1b ustawy o CIT).
    Okres przelewu to `26K03`. Tytuł jest kwartalny, a nie miesięczny (`CIT 26M09 / NIP …` opisywałby zaliczkę jako miesięczną)."""
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna_cit.cfg, spolka_kwartalna_cit.conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )
    cit = platnosci.pozycje[0]
    assert cit.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT
    assert cit.tytul_przelewu == f"CIT 26K03 / NIP {spolka_kwartalna_cit.cfg.firma_nip}"


def test_kod_qr_zaliczki_cit_kwartalnej_niesie_tytul_kwartalny(spolka_kwartalna_cit) -> None:
    """C187#7: kod QR zaliczki CIT bierze tytuł z tego samego miejsca co krok 6, więc za wrzesień kwartalnika to
    `CIT 26K03`, nie miesięczny `CIT 26M09`."""
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr

    tytul = uslugi_przelew_qr._tytul_kodu(
        spolka_kwartalna_cit.cfg, spolka_kwartalna_cit.conn, "2026-09", wplaty.RODZAJ_ZALICZKA_CIT, "CIT"
    )
    assert tytul == f"CIT 26K03 / NIP {spolka_kwartalna_cit.cfg.firma_nip}"


def test_zaliczka_cit_kwartalna_niesie_flage_i_kwote_z_ksiag(spolka_kwartalna_cit) -> None:
    """W49 uwaga 4: zaliczka CIT na kwartalnych zaliczkach niesie `kwartalna=True`, więc prognoza szacuje ją z końca
    kwartału. Sprzedaż września 20 000,00 zł netto zadekretowana na gotówkę (VAT 4 600,00 zł). Ręcznie: dochód
    narastająco 20 000,00 zł, podatek 9 % = 1 800,00 zł, ponad próg 1000 zł. Flaga kwartalnej zaliczki jest `True`."""
    conn = spolka_kwartalna_cit.conn
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż wrześniowa do ksiąg"),
        data_operacji=date(2026, 9, 5),
        data_zaksiegowania=date(2026, 9, 5),
        opis="FV/2026/9 za gotówkę",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("24600.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("20000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("4600.00")),
        ],
    )
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna_cit.cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )
    cit = platnosci.pozycje[0]
    assert cit.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT
    assert cit.kwartalna is True
    assert cit.kwota == Decimal("1800.00")


def test_zaliczka_cit_kwartalna_naleznosc_za_kwartal_a_nie_za_wrzesien(spolka_kwartalna_cit) -> None:
    """W49 uwaga 7: należność kwartalnej zaliczki CIT za III kwartał to podatek narastająco do 30.09 minus podatek
    do 30.06, czyli za cały kwartał, nie za wrzesień. Sprzedaż lipca 10 000,00 zł, sierpnia 5 000,00 zł i września
    5 000,00 zł netto, każda zadekretowana na gotówkę. Ręcznie: dochód narastająco do 30.09 = 20 000,00 zł, podatek 9 % =
    1 800,00 zł; do 30.06 zero. `kwota_za_miesiac` bierze różnicę do 30.09, czyli 1 800,00 zł, a nie do 31.08
    (1 800,00 - 1 350,00 = 450,00 zł)."""
    conn = spolka_kwartalna_cit.conn
    for data, netto, brutto, opis in (
        (date(2026, 7, 10), "10000.00", "12300.00", "FV/2026/7 za gotówkę"),
        (date(2026, 8, 10), "5000.00", "6150.00", "FV/2026/8 za gotówkę"),
        (date(2026, 9, 10), "5000.00", "6150.00", "FV/2026/9 za gotówkę"),
    ):
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst_testowy(f"sprzedaż do ksiąg: {opis}"),
            data_operacji=data,
            data_zaksiegowania=data,
            opis=opis,
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal(brutto)),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal(netto)),
                PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal(brutto) - Decimal(netto)),
            ],
        )
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(
        spolka_kwartalna_cit.cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)
    )
    cit = next(p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_CIT)
    assert cit.kwota == Decimal("1800.00")
    assert cit.kwota_za_miesiac == Decimal("1800.00")


def test_podglad_miesiaca_nie_kieruje_pozycji_w_walucie_obcej_do_domkniecia(spolka) -> None:
    """Krok 2 podglądu (`stan_miesiaca`) dla pozycji wyciągu, którą bank dopasował do faktury sprzedaży, a rozrachunek
    jeszcze nie zdjął. Pozycja z rachunku w EUR (1230,00 EUR) dostaje polecenie ręcznego rozliczenia, bo domknięcie jej
    nie zamknie. Pozycja z rachunku w PLN (1230,00 zł) dalej dostaje polecenie domknięcia. Bez poprawki obie dostają
    to samo polecenie domknięcia, a domknięcie zaksięguje pozycję w EUR jako złotówki."""
    cfg, conn = spolka.cfg, spolka.conn
    faktura_eur = _wstaw_fakture_sprzedazy(conn, numer="FV/2026/1")
    faktura_pln = _wstaw_fakture_sprzedazy(conn, numer="FV/2026/2")
    for faktura_id in (faktura_eur, faktura_pln):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg, conn, kontekst=kontekst_testowy("dekret faktury"), faktura_id=faktura_id, termin=_TERMIN
        )
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'DE89370400440532013000', NULL, 'EUR', 'recznie', 1, 0)"
    )
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL61109010140000071219812874', NULL, 'PLN', 'recznie', 1, 0)"
    )
    pozycje = [
        ("DE89370400440532013000", faktura_eur, "hash-podglad-eur"),
        ("PL61109010140000071219812874", faktura_pln, "hash-podglad-pln"),
    ]
    ids: dict[str, int] = {}
    for iban, faktura_id, hash_pozycji in pozycje:
        cur = conn.execute(
            """
            INSERT INTO wyciag_pozycja (
                rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
                typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
            ) VALUES (?, '2026-08-20', '1230.00', 'Zapłata sierpniowa', 'wyciag.mt940', 'mt940', ?, ?, 'pewne')
            """,
            (iban, hash_pozycji, faktura_id),
        )
        ids[iban] = int(cur.lastrowid or 0)
    conn.commit()

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, _OKRES)
    nierozliczone = {p.numer_dokumentu: p for p in stan.problemy if p.kod == "rozrachunek_nierozliczony"}

    eur = nierozliczone[f"pozycja wyciągu #{ids['DE89370400440532013000']}"]
    assert eur.etykieta_akcji == "Rozlicz ręcznie"
    assert "--pozycja" in eur.rozwiazanie and "EUR" in eur.rozwiazanie
    pln = nierozliczone[f"pozycja wyciągu #{ids['PL61109010140000071219812874']}"]
    assert pln.etykieta_akcji == "Domknij rozrachunki"
    assert len(nierozliczone) == 2


def test_korekta_bez_dekretu_blokada_podaje_dokonczenie_a_nie_reczny_dekret(spolka) -> None:
    """Korekta FK bez dekretu blokuje miesiąc i wysyłkę. Podpowiedź ma być poleceniem dokończenia z `--termin`:
    ręczny `ksiegi dekret sprzedaz` dla FK odmawia (`ksiegi.korekta_bez_storna_w_torze`), więc odesłanie tam
    zapętliłoby użytkownika. Stary kod podawał `ksiegi dekret sprzedaz` dla każdej faktury w spółce, więc asercje
    o poleceniu dokończenia i o braku ręcznego dekretu padają."""
    pierwotna_id = _wstaw_fakture_sprzedazy(spolka.conn)
    korekta_id = _wstaw_fakture_sprzedazy(spolka.conn, numer="FV/2026/2")
    spolka.conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', numer = 'FK/2026/1', nr_w_roku = 1, "
        "koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (pierwotna_id, korekta_id),
    )
    spolka.conn.commit()

    problemy = [
        p
        for p in uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, _OKRES).problemy
        if p.kod == "faktura_sprzedazy_niekompletna" and p.numer_dokumentu == "FK/2026/1"
    ]

    [problem] = problemy
    assert problem.blokuje_zamkniecie
    assert problem.blokuje_wysylke
    assert f"faktury dokoncz-ksiegowanie --faktura {korekta_id} --termin RRRR-MM-DD" in problem.rozwiazanie
    assert "ksiegi dekret sprzedaz" not in problem.rozwiazanie


def test_spolka_z_oo_ma_powod_braku_zrodel_o_dekretach(spolka) -> None:
    """Spółka z o.o. prowadzi księgi handlowe: źródłem są dekrety, nie wpisy KPiR. Zdanie o dekretach zostaje.
    Ręcznie: `zrodla_kpir` jest False, a powód zawiera słowo „dekrety”."""
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(spolka.cfg, spolka.conn, _OKRES)

    assert wyliczenia.zrodla_kpir is False
    assert "dekrety" in wyliczenia.powod_braku_zrodel
