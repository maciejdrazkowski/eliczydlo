"""Podsumowanie miesiąca (`uslugi.podsumowanie`) — tekst dla właściciela.

Liczby w teście zamkniętego miesiąca są POLICZONE RĘCZNIE z zasiewu
(700 + 800 = 1500 przychodu sierpnia, 200 kosztów, różnice i procenty
porównań), nie wyliczone funkcją, którą test sprawdzam. Tekst porównuję
ze złotym wzorcem: pełny tekst czystej funkcji `tekst_podsumowania`
bajt w bajt, a akapity z bazy zdanie po zdaniu. Kwoty PIT i składki
zdrowotnej pochodzą z rejestru reguł na 2026 r., więc ich wartości
test bierze z niezależnego wołania `uslugi.podatki.dane_zaliczki`
(ten sam kontrakt co `test_uslugi_rozliczenie_procesy`) — reszta zdań
wokół nich jest wpisana wprost.

Wysyłka e-mail jedzie na wstrzykniętej atrapie SMTP (zero sieci);
dowodem jest załącznik na liście atrapy i wpisy w `dziennik_zdarzen`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path

import pytest
from reportlab.platypus import Paragraph, SimpleDocTemplate

from eliczydlo.__main__ import main as main_cli
from eliczydlo.bledy import (
    BladProgramuError,
    KonfiguracjaError,
    KpirError,
    NieprawidloweDaneError,
)
from eliczydlo.core import config as core_config, db, dziennik, plik_wyniku
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import mail as uslugi_mail
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import podsumowanie
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.podsumowanie import (
    DanePodsumowania,
    KwotyKsiegi,
    Porownanie,
    SumyZobowiazan,
    tekst_podsumowania,
)
from eliczydlo.uslugi.rozliczenie import ZobowiazanieDoZaplaty
from eliczydlo.web import podsumowania_zadan
from eliczydlo.uslugi.skrzynka import PozycjaSkrzynki
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_zbieg_tytulow,
)
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.web.pomocnicze_miesiaca import (
    PRODUKCJA_ZDANIE,
    podmien_platnosci,
    pozycje_z_produkcji,
)

ROK = 2026
OKRES = "2026-08"
LIPCIE = "2026-07"
MIKRO = podatki_mikrorachunek.numer_z_odstepami(NIP_TESTOWY)

#: Ten sam szkielet configu co `test_uslugi_rozliczenie_procesy`
#: (`[jpk] kod_urzedu_skarbowego = "0202"` = URZĄD SKARBOWY W BOLESŁAWCU,
#: data rozpoczęcia w połowie lipca — miesiąc `2026-06` jest PRZED
#: działalnością i odmawia, co testuje pierwszy miesiąc porównań).
_CONFIG = (
    "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
    f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
    "[podatnik]\n"
    'imie = "Jan"\nnazwisko = "Kowalski"\n'
    'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
    "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\nstatus_vat = 'czynny'\n"
    '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
    'biezace = "biezace"\n'
    '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
)

#: Ten sam config, ale działalność od 2025 r. Przy starcie 14.07.2026 limit roku
#: byłby proporcjonalny (240 000 × 171/365 = 112 438,36 zł, art. 113 ust. 9) i
#: przekroczenie wypadłoby przed miesiącem testu. Testy utraty zwolnienia liczą
#: pełny limit 240 000 zł, a profil „zwolniony” od 1.01.2026 pasuje do tego startu.
_CONFIG_OD_2025 = _CONFIG.replace("data_rozpoczecia = 2026-07-14", "data_rozpoczecia = 2025-01-01")


def _ustaw_config(tmp_path: Path, *, tresc: str = _CONFIG) -> None:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(tresc, encoding="utf-8", newline="\n")


@pytest.fixture
def cfg_conn(tmp_path: Path):
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _wpis(
    conn: sqlite3.Connection, *, okres: str, przychod: str = "0", koszt: str = "0"
) -> None:
    """Wpis KPiR o RĘCZnie policzonych kwotach: przychód idzie w
    `kol11_razem_przychod`, koszt w `kol13` — suma miesiąca to dokładnie
    te napisy, bo `suma_przychodu`/`suma_kosztow_do_dochodu` czytają te
    kolumny wprost."""
    rok = int(okres[:4])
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
        ) VALUES (?, ?, ?, ?, 'TEST/1', 'Klient', 'ul. Testowa 1',
                  'Usługa', 0, ?, ?, 0, ?, 0, 0, 0, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (rok, lp, okres, f"{okres}-15", przychod, przychod, koszt),
    )
    conn.commit()


def _operacje_dziennika(conn: sqlite3.Connection) -> list[str]:
    # `db.polacz` nie ustawia fabryki wierszy — robimy to w miejscu, jak
    # robi to `dziennik.wpisy`.
    conn.row_factory = sqlite3.Row
    return [
        str(w["operacja"])
        for w in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen ORDER BY id"
        ).fetchall()
    ]


# --- złoty wzorzec czystej funkcji ---------------------------------------


def _zobowiazanie(
    rodzaj: str,
    nazwa: str,
    *,
    kwota_tekst: str,
    termin: str,
    odbiorca: str,
    rachunek: str,
    tytul: str,
    zaplacono_tekst: str,
    status: str,
    kwota: str | None,
) -> ZobowiazanieDoZaplaty:
    return ZobowiazanieDoZaplaty(
        rodzaj=rodzaj,
        nazwa=nazwa,
        kwota_tekst=kwota_tekst,
        termin=termin,
        odbiorca=odbiorca,
        rachunek=rachunek,
        tytul_przelewu=tytul,
        zaplacono_tekst=zaplacono_tekst,
        status=status,  # type: ignore[arg-type]
        kwota=Decimal(kwota) if kwota is not None else None,
        zaplacono=Decimal("0.00"),
    )


def test_tekst_podsumowania_zloty_wzorzec_calego_tekstu():
    """Pełny tekst z ręką liczonych danych: przychód urosł z 1000 do 2500
    (o 1500, czyli o 150,00%), koszty stoją w miejscu (300 -> 300), dochód
    urosł o 1200 (o 120,00%), PIT spadł z 300 do 264 (o 36 zł, czyli o 12,00%). Pozycja
    bez kwoty kończy się na nazwie z powodem — bez terminu i przelewu."""
    sprawy = (
        PozycjaSkrzynki(
            identyfikator="termin:2026-09-30:abcd1234",
            kategoria="Terminy",
            waga="Wysoki",
            tytul="VAT-UE za sierpień",
            zdanie="Termin 30.09.2026: VAT-UE za sierpień.",
            termin=date(2026, 9, 30),
            termin_tekst="12 dni",
            zrodlo="Terminarz",
            cel_nawigacji="Podatki i deklaracje",
            naprawa="Przygotuj VAT-UE.",
        ),
        PozycjaSkrzynki(
            identyfikator="bank:abc:abcd1234",
            kategoria="Do decyzji",
            waga="Średni",
            tytul="Wyciąg bez dopasowania",
            zdanie="2 pozycje wyciągu bez faktury czekają na decyzję.",
            termin=None,
            termin_tekst="",
            zrodlo="Bank",
            cel_nawigacji="Bank",
            naprawa="Dopasuj pozycje.",
        ),
    )
    dane = DanePodsumowania(
        okres=OKRES,
        stan_na=date(2026, 9, 2),
        wstepne=False,
        miesiac_zamkniety=True,
        otwarte_wczesniejsze=(),
        ksiega=KwotyKsiegi(
            przychod=Decimal("2500.00"),
            koszty=Decimal("300.00"),
            dochod=Decimal("2200.00"),
            przychod_narastajaco=Decimal("6000.00"),
            koszty_narastajaco=Decimal("500.00"),
            dochod_narastajaco=Decimal("5500.00"),
        ),
        zobowiazania=(
            _zobowiazanie(
                "zaliczka_pit",
                "PIT-36L",
                kwota_tekst="264,00 zł",
                termin="2026-09-21",
                odbiorca="Urząd Skarbowy Bolesławiec",
                rachunek="PL61 1010 0000 1122 3333 4444 5555",
                tytul="PPL 26M08 / NIP 1122003017",
                zaplacono_tekst="0,00 zł",
                status="nieoplacone",
                kwota="264.00",
            ),
            _zobowiazanie(
                "skladka_zdrowotna",
                "Składka zdrowotna",
                kwota_tekst="314,96 zł",
                termin="2026-09-21",
                odbiorca="",
                rachunek="PL84 1010 0000 5566 7777 8888 9999",
                tytul="",
                zaplacono_tekst="100,00 zł",
                status="czesciowo",
                kwota="314.96",
            ),
            _zobowiazanie(
                "vat",
                "VAT na mikrorachunek",
                kwota_tekst="—",
                termin="",
                odbiorca="",
                rachunek="",
                tytul="",
                zaplacono_tekst="0,00 zł",
                status="nieoplacone",
                kwota=None,
            ),
        ),
        sumy=None,
        porownania=(
            Porownanie("Przychód", Decimal("2500.00"), Decimal("1000.00")),
            Porownanie("Koszty", Decimal("300.00"), Decimal("300.00")),
            Porownanie("Dochód z księgi", Decimal("2200.00"), Decimal("1000.00")),
        ),
        porownania_zobowiazan=(
            Porownanie("PIT-36L", Decimal("264.00"), Decimal("300.00")),
        ),
        sprawy=sprawy,
        bledy_zrodel=(("Bank", "nie udało się otworzyć wyciągu"),),
        uwagi=(
            "Składki zdrowotnej na wrzesień nie policzono: brak stawek na 2026 r.",
        ),
        tekst="",
    )

    oczekiwane_akapity = [
        "Podsumowanie miesiąca sierpień 2026. "
        "Przychód, koszty i dochód miesiąca są ostateczne, bo miesiąc jest "
        "zamknięty; kwoty podatków, terminy i wpłaty to stan na dzień 2026-09-02.",
        "Przychód: 2500,00 zł, koszty: 300,00 zł, "
        "dochód z księgi (przychód minus koszty): 2200,00 zł.",
        "Od początku roku do końca miesiąca: przychód 6000,00 zł, "
        "koszty 500,00 zł, dochód z księgi (przychód minus koszty): "
        "5500,00 zł.",
        "Przychód: o 1500,00 zł więcej niż w poprzednim miesiącu "
        "(1000,00 zł -> 2500,00 zł) (o 150,00%).",
        "Koszty: tyle samo co w poprzednim miesiącu (300,00 zł).",
        "Dochód z księgi: o 1200,00 zł więcej niż w poprzednim miesiącu "
        "(1000,00 zł -> 2200,00 zł) (o 120,00%).",
        "PIT-36L: o 36,00 zł mniej niż w poprzednim miesiącu "
        "(300,00 zł -> 264,00 zł) (o 12,00%).",
        "Do zapłaty: należne razem —, zapłacono —, zostaje do zapłaty —.",
        "PIT-36L: 264,00 zł, termin 2026-09-21. Przelew na "
        "PL61 1010 0000 1122 3333 4444 5555 (Urząd Skarbowy Bolesławiec), "
        "tytuł: „PPL 26M08 / NIP 1122003017”. Zapłacono: 0,00 zł.",
        "Składka zdrowotna: 314,96 zł, termin 2026-09-21. Przelew na "
        "PL84 1010 0000 5566 7777 8888 9999. "
        "Zapłacono: 100,00 zł — wpłaty pokrywają część.",
        "VAT na mikrorachunek: kwoty nie policzono, więc nie ma ani "
        "terminu, ani przelewu.",
        "Skrzynka pracy ma 2 otwarte sprawy:",
        "- VAT-UE za sierpień: Termin 30.09.2026: VAT-UE za sierpień. "
        "Termin: 12 dni.",
        "- Wyciąg bez dopasowania: 2 pozycje wyciągu bez faktury czekają "
        "na decyzję.",
        "Skrzynki nie sprawdzono do końca — źródło „Bank” zgłosiło "
        "błąd: nie udało się otworzyć wyciągu",
        "Składki zdrowotnej na wrzesień nie policzono: brak stawek na 2026 r.",
    ]

    assert podsumowanie.tekst_podsumowania(dane) == "\n\n".join(oczekiwane_akapity)
    assert podsumowanie.nazwa_miesiaca(OKRES) == "sierpień 2026"


def test_ujemny_dochod_pisze_sie_strata():
    """Koszty przerosły przychód: kwota idzie bez minusa jako „strata”."""
    dane = DanePodsumowania(
        okres=OKRES,
        stan_na=date(2026, 9, 2),
        wstepne=False,
        miesiac_zamkniety=True,
        otwarte_wczesniejsze=(),
        ksiega=KwotyKsiegi(
            przychod=Decimal("100.00"),
            koszty=Decimal("600.00"),
            dochod=Decimal("-500.00"),
            przychod_narastajaco=Decimal("100.00"),
            koszty_narastajaco=Decimal("600.00"),
            dochod_narastajaco=Decimal("-500.00"),
        ),
        zobowiazania=(),
        sumy=None,
        porownania=(),
        porownania_zobowiazan=(),
        sprawy=(),
        bledy_zrodel=(),
        uwagi=(),
        tekst="",
    )
    akapity = tekst_podsumowania(dane).split("\n\n")
    assert akapity[1] == (
        "Przychód: 100,00 zł, koszty: 600,00 zł, "
        "strata z księgi (przychód minus koszty): 500,00 zł."
    )
    assert akapity[2] == (
        "Od początku roku do końca miesiąca: przychód 100,00 zł, koszty 600,00 zł, "
        "strata z księgi (przychód minus koszty): 500,00 zł."
    )


def test_tekst_podsumowania_miesiac_wstepny_i_pusty():
    """Miesiąc otwarty dostaje dopisek „wstępne”, brak wpisów — zdanie
    o tym, CZEGO nie ma, a pusta skrzynka — swoje własne zdanie."""
    dane = DanePodsumowania(
        okres="2026-09",
        stan_na=date(2026, 9, 2),
        wstepne=True,
        miesiac_zamkniety=False,
        otwarte_wczesniejsze=(),
        ksiega=KwotyKsiegi(
            przychod=None,
            koszty=None,
            dochod=None,
            przychod_narastajaco=None,
            koszty_narastajaco=None,
            dochod_narastajaco=None,
        ),
        zobowiazania=(),
        sumy=None,
        porownania=(),
        porownania_zobowiazan=(),
        sprawy=(),
        bledy_zrodel=(),
        uwagi=(),
        tekst="",
    )
    oczekiwane = "\n\n".join(
        [
            "Podsumowanie miesiąca wrzesień 2026. "
            "Liczby są wstępne — miesiąc nie jest zamknięty i może się "
            "jeszcze zmienić.",
            "Przychodu, kosztów i dochodu tego miesiąca nie podano, bo "
            "księga nie ma żadnego wpisu w tym miesiącu.",
            "Od początku roku księga nie ma żadnych kwot.",
            "Skrzynka pracy: nic nie czeka.",
        ]
    )
    assert tekst_podsumowania(dane) == oczekiwane


# --- pełny przebieg na bazie ---------------------------------------------


def test_zamkniety_miesiac_akapity_z_recznie_policzonymi_kwotami(cfg_conn):
    """Sierpień zamknięty, ale lipiec z wpisem jeszcze otwarty: przychód
    700 + 800 = 1500, koszty 200, dochód 1300; narastająco z lipcem
    (1000) = 2500 / 200 / 2300. Porównania liczone z tych samych liczb:
    +500 (50,00%), +200 (procent nie ma podstawy — poprzedni miesiąc
    miał 0 kosztów), +300 (30,00%). Kwoty miesiąca są ostateczne, ale
    narastająco obejmuje otwarty lipiec, więc liczby są „wstępne”."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    _wpis(conn, okres=OKRES, przychod="800.00", koszt="200.00")
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
    )

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    akapity = dane.tekst.split("\n\n")

    assert dane.wstepne is True
    assert dane.miesiac_zamkniety is True
    assert dane.otwarte_wczesniejsze == (LIPCIE,)
    assert akapity[0] == (
        "Podsumowanie miesiąca sierpień 2026. "
        "Miesiąc jest zamknięty, ale kwoty od początku roku obejmują "
        "jeszcze otwarte wcześniejsze miesiące (2026-07). "
        "Sumy narastające i policzone z nich podatki są wstępne."
    )
    assert akapity[1] == (
        "Przychód: 1500,00 zł, koszty: 200,00 zł, "
        "dochód z księgi (przychód minus koszty): 1300,00 zł."
    )
    assert akapity[2] == (
        "Od początku roku do końca miesiąca: przychód 2500,00 zł, "
        "koszty 200,00 zł, dochód z księgi (przychód minus koszty): 2300,00 zł."
    )
    assert akapity[3] == (
        "Przychód: o 500,00 zł więcej niż w poprzednim miesiącu "
        "(1000,00 zł -> 1500,00 zł) (o 50,00%)."
    )
    assert akapity[4] == (
        "Koszty: o 200,00 zł więcej niż w poprzednim miesiącu "
        "(0,00 zł -> 200,00 zł)."
    )
    assert akapity[5] == (
        "Dochód z księgi: o 300,00 zł więcej niż w poprzednim miesiącu "
        "(1000,00 zł -> 1300,00 zł) (o 30,00%)."
    )
    assert [(p.nazwa, p.teraz, p.wczesniej) for p in dane.porownania] == [
        ("Przychód", Decimal("1500.00"), Decimal("1000.00")),
        ("Koszty", Decimal("200.00"), Decimal("0.00")),
        ("Dochód z księgi", Decimal("1300.00"), Decimal("1000.00")),
    ]


def test_zamkniety_miesiac_z_otwartym_wczesniejszym_ma_liczby_wstepne(cfg_conn):
    """Sierpień zamknięty, lipiec z wpisem otwarty: kwoty narastająco
    obejmują otwarty miesiąc, więc liczby są „wstępne”, choć SAM sierpień
    jest zamknięty — pierwsze zdanie mówi o otwartych wcześniejszych,
    nie o sierpniu."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
    )

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))

    assert dane.miesiac_zamkniety is True
    assert dane.wstepne is True
    assert dane.tekst.split("\n\n")[0] == (
        "Podsumowanie miesiąca sierpień 2026. "
        "Miesiąc jest zamknięty, ale kwoty od początku roku obejmują "
        "jeszcze otwarte wcześniejsze miesiące (2026-07). "
        "Sumy narastające i policzone z nich podatki są wstępne."
    )


def test_zamkniety_rok_z_podrzadem_ma_liczby_ostateczne(cfg_conn):
    """Lipiec i sierpień oba zamknięte: kwoty narastających nie obejmują
    żadnego otwartego miesiąca, więc sierpień nie jest „wstępny” — flaga
    nie zapala się od samego zamknięcia miesiąca."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, LIPCIE, kontekst=kontekst_testowy("test podsumowania")
    )
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
    )

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))

    assert dane.miesiac_zamkniety is True
    assert dane.wstepne is False
    assert dane.tekst.split("\n\n")[0] == (
        "Podsumowanie miesiąca sierpień 2026. "
        "Przychód, koszty i dochód miesiąca są ostateczne, bo miesiąc jest "
        "zamknięty; kwoty podatków, terminy i wpłaty to stan na dzień 2026-09-01."
    )


def test_zamkniety_miesiac_z_pustym_otwartym_wczesniejszym_ma_liczby_wstepne(cfg_conn):
    """Lipiec bez wpisów i niezamknięty, sierpień z wpisem zamknięty: lipiec
    może dostać wpis po wytworzeniu podsumowania i zmienić kwoty narastające
    oraz zaliczkę, więc liczby są wstępne, choć sierpień jest zamknięty."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=OKRES, przychod="700.00")
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
    )

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))

    assert dane.miesiac_zamkniety is True
    assert dane.wstepne is True
    assert dane.tekst.split("\n\n")[0] == (
        "Podsumowanie miesiąca sierpień 2026. "
        "Miesiąc jest zamknięty, ale kwoty od początku roku obejmują "
        "jeszcze otwarte wcześniejsze miesiące (2026-07). "
        "Sumy narastające i policzone z nich podatki są wstępne."
    )


def test_zamkniety_miesiac_zobowiazania_z_terminami_i_rachunkami(cfg_conn):
    """Krok 6: kwoty PIT i składki biorę z NIEZALEŻNEGO wołania
    `dane_zaliczki` (stawki 2026 z rejestru reguł), VAT = 0,00 zł z
    pustego rejestru — prawdziwe zero, nie brak danych. Terminy, rachunki,
    tytuły i odbiorcy są wpisane wprost: 20.09.2026 to niedziela, więc PIT
    i składka idą 21.09, VAT 25.09 (piątek); rachunek PIT i VAT to
    mikrorachunek podatkowy z NIP-u, składka nie ma go w zasiewie."""
    cfg, conn = cfg_conn
    # Metoda VAT z profilu (art. 99 ust. 2 i 3): bez wiersza krok 6 nie rozstrzyga VAT.
    # Urząd z profilu to ten sam, co w oczekiwanym przelewie PIT (kod 0202, Bolesławiec).
    oznacz_profil_vat(conn, kod_urzedu_skarbowego="0202", nazwa_urzedu="Urząd Skarbowy w Bolesławcu")
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    _wpis(conn, okres=OKRES, przychod="800.00", koszt="200.00")
    # Nadwyżka P_39 z lipca nie jest znana bez deklaracji, więc zero wpisuje scena jawnie: VAT to prawdziwe 0,00 zł.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("nadwyzka"))
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
    )

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    akapity = dane.tekst.split("\n\n")
    wynik = uslugi_podatki.dane_zaliczki(cfg, conn, OKRES).wynik
    razem = wynik.zaliczka_biezaca + wynik.skladka_zdrowotna + Decimal("0")

    assert len(dane.zobowiazania) == 3
    assert [p.nazwa for p in dane.zobowiazania] == [
        "PIT-36L",
        "Składka zdrowotna",
        "VAT",
    ]
    assert (
        f"Do zapłaty: należne razem {formatuj_kwote(razem)} zł, zapłacono 0,00 zł, "
        f"zostaje do zapłaty {formatuj_kwote(razem)} zł."
    ) in akapity
    assert (
        f"PIT-36L: {formatuj_kwote(wynik.zaliczka_biezaca)} zł, "
        "termin 2026-09-21. "
        f"Przelew na {MIKRO} (Urząd Skarbowy w Bolesławcu, ul. Testowa 1, "
        "00-001 Warszawa), "
        f"tytuł: „PPL 26M08 / NIP {NIP_TESTOWY}”. Zapłacono: 0,00 zł."
    ) in akapity
    assert (
        f"Składka zdrowotna: {formatuj_kwote(wynik.skladka_zdrowotna)} zł, "
        "termin 2026-09-21. Zapłacono: 0,00 zł. Rachunek składkowy przydziela "
        "ZUS indywidualnie, więc program nie podaje numeru rachunku ani tytułu "
        "przelewu."
    ) in akapity
    assert (
        "VAT: 0,00 zł, termin 2026-09-25. "
        f"Przelew na {MIKRO} (Urząd Skarbowy w Bolesławcu, ul. Testowa 1, "
        "00-001 Warszawa), "
        f"tytuł: „JPK-V7M 26M08 / NIP {NIP_TESTOWY}”. Zapłacono: 0,00 zł — wpłaty pokrywają całość."
    ) in akapity
    assert dane.sumy == SumyZobowiazan(
        nalezne=razem, zaplacono=Decimal("0"), zostaje=razem, nadplata=Decimal("0")
    )
    assert dane.uwagi == ()


@pytest.mark.parametrize("status", ["niezarejestrowany", "zwolniony"])
def test_firma_bez_vat_nie_dostaje_pozycji_vat(tmp_path: Path, status: str):
    """Status VAT bez odliczenia (art. 113: `niezarejestrowany` albo `zwolniony`)
    bez utraty w tym okresie: podsumowanie nie podaje pozycji VAT, jej terminu ani
    tytułu JPK_V7M, tylko
    zdanie z powodem ze statusu, a „razem” to suma PIT i składki. `zwolniony`
    config.toml nie umie wyrazić, więc status idzie z profilu podatkowego."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat=status,
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres=LIPCIE, przychod="1000.00")
        _wpis(conn, okres=OKRES, przychod="800.00", koszt="200.00")
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
        wynik = uslugi_podatki.dane_zaliczki(cfg, conn, OKRES).wynik
    finally:
        conn.close()

    assert [p.nazwa for p in dane.zobowiazania] == ["PIT-36L", "Składka zdrowotna"]
    assert "VAT" not in [p.nazwa for p in dane.porownania_zobowiazan]
    zdanie = {
        "niezarejestrowany": (
            "VAT nie dotyczy: firma nie jest czynnym podatnikiem VAT "
            "(status VAT: niezarejestrowany)."
        ),
        "zwolniony": (
            "Pozycji VAT nie podano z powodu statusu zwolnionego z VAT: art. 99 "
            "ust. 7 ustawy o VAT zna wyjątki, których program nie sprawdza."
        ),
    }[status]
    assert zdanie in dane.uwagi
    assert "JPK-V7M" not in dane.tekst
    assert "termin 2026-09-25" not in dane.tekst
    assert "VAT: 0,00 zł" not in dane.tekst
    razem = wynik.zaliczka_biezaca + wynik.skladka_zdrowotna
    assert dane.sumy == SumyZobowiazan(
        nalezne=razem, zaplacono=Decimal("0"), zostaje=razem, nadplata=Decimal("0")
    )
    assert (
        f"Do zapłaty: należne razem {formatuj_kwote(razem)} zł, zapłacono 0,00 zł, "
        f"zostaje do zapłaty {formatuj_kwote(razem)} zł."
    ) in dane.tekst.split("\n\n")


def test_status_vat_bierze_sie_z_konca_okresu(tmp_path: Path):
    """Firma czynna do końca września, od października zwolniona. Sierpień
    rozliczony jako czynny zachowuje pozycję VAT i termin JPK_V7M także dziś,
    po zmianie statusu. Listopad, już po zmianie, pozycji nie ma. Status z dnia
    wytworzenia zgubiłby pozycję sierpnia."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 10, 1),
            forma_opodatkowania="liniowy",
            status_vat="zwolniony",
            wylaczenia_art113=(),
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres=LIPCIE, przychod="1000.00")
        _wpis(conn, okres=OKRES, przychod="800.00", koszt="200.00")
        _wpis(conn, okres="2026-11", przychod="500.00")
        # Nadwyżka P_39 z lipca nie jest znana bez deklaracji, więc zero wpisuje scena jawnie.
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("nadwyzka"))
        dzisiaj = date(2026, 12, 7)
        sierpien = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=dzisiaj)
        listopad = podsumowanie.dane_podsumowania(cfg, conn, "2026-11", dzisiaj=dzisiaj)
    finally:
        conn.close()

    assert "VAT" in [p.nazwa for p in sierpien.zobowiazania]
    assert "termin 2026-09-25" in sierpien.tekst
    assert "JPK-V7M" in sierpien.tekst
    assert not any(u.startswith(("VAT nie dotyczy", "Pozycji VAT")) for u in sierpien.uwagi)
    assert "VAT" not in [p.nazwa for p in listopad.zobowiazania]
    assert any(u.startswith("Pozycji VAT nie podano") for u in listopad.uwagi)


def test_wyrejestrowanie_w_srodku_miesiaca_zachowuje_vat_tego_miesiaca(tmp_path: Path):
    """Firma czynna do 14 października, od 15 października niezarejestrowana.
    Październik ma pozycję VAT, bo był w nim czynny podatnik. Listopad, już bez
    statusu czynnego, pozycji nie ma. Status z końca października zgubiłby pozycję."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 10, 15),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-10", przychod="1000.00")
        _wpis(conn, okres="2026-11", przychod="500.00")
        dzisiaj = date(2026, 12, 7)
        pazdziernik = podsumowanie.dane_podsumowania(cfg, conn, "2026-10", dzisiaj=dzisiaj)
        listopad = podsumowanie.dane_podsumowania(cfg, conn, "2026-11", dzisiaj=dzisiaj)
    finally:
        conn.close()

    assert "VAT" in [p.nazwa for p in pazdziernik.zobowiazania]
    assert not any(u.startswith(("VAT nie dotyczy", "Pozycji VAT")) for u in pazdziernik.uwagi)
    assert "VAT" not in [p.nazwa for p in listopad.zobowiazania]
    assert any(u.startswith("VAT nie dotyczy") for u in listopad.uwagi)


def test_rejestracja_w_srodku_miesiaca_daje_vat_od_tego_miesiaca(tmp_path: Path):
    """Firma niezarejestrowana do 14 października, od 15 października czynna.
    Październik ma pozycję VAT, bo był w nim czynny podatnik. Wrzesień, cały
    przed rejestracją, pozycji nie ma."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 10, 15),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-09", przychod="900.00")
        _wpis(conn, okres="2026-10", przychod="1000.00")
        dzisiaj = date(2026, 12, 7)
        wrzesien = podsumowanie.dane_podsumowania(cfg, conn, "2026-09", dzisiaj=dzisiaj)
        pazdziernik = podsumowanie.dane_podsumowania(cfg, conn, "2026-10", dzisiaj=dzisiaj)
    finally:
        conn.close()

    assert "VAT" not in [p.nazwa for p in wrzesien.zobowiazania]
    assert any(u.startswith("VAT nie dotyczy") for u in wrzesien.uwagi)
    assert "VAT" in [p.nazwa for p in pazdziernik.zobowiazania]


def test_rejestracja_ostatniego_dnia_miesiaca_daje_vat_tego_miesiaca(tmp_path: Path):
    """Rejestracja w ostatnim dniu października: październik był czynny w swój
    ostatni dzień, więc ma pozycję VAT. Pominięcie ostatniego dnia okresu
    zgubiłoby ją."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 10, 31),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-10", przychod="1000.00")
        pazdziernik = podsumowanie.dane_podsumowania(cfg, conn, "2026-10", dzisiaj=date(2026, 12, 7))
    finally:
        conn.close()

    assert "VAT" in [p.nazwa for p in pazdziernik.zobowiazania]
    assert not any(u.startswith(("VAT nie dotyczy", "Pozycji VAT")) for u in pazdziernik.uwagi)


def test_okres_ktory_trwa_liczy_status_do_dzisiaj(tmp_path: Path):
    """Dziś 10 października, rejestracja od 15 października. Październik trwa,
    więc sprawdza się tylko do dziś: do tej pory był niezarejestrowany i nie ma
    pozycji VAT. Liczenie do końca miesiąca zobaczyłoby 15 października i dało VAT."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 10, 15),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-10", przychod="1000.00")
        pazdziernik = podsumowanie.dane_podsumowania(cfg, conn, "2026-10", dzisiaj=date(2026, 10, 10))
    finally:
        conn.close()

    assert "VAT" not in [p.nazwa for p in pazdziernik.zobowiazania]
    assert any(u.startswith("VAT nie dotyczy") for u in pazdziernik.uwagi)


def _faktura_vat(
    conn: sqlite3.Connection, *, numer: str, data: str, netto: str
) -> None:
    """Faktura sprzedaży z rejestrem VAT: `status_vat_na_dzien` czyta te
    wiersze przez `uslugi.zwolnienie_vat`, więc limit liczy się z nich sam."""
    vat = str((Decimal(netto) * Decimal("0.23")).quantize(Decimal("0.01")))
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=(("23", netto, vat),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


def test_utrata_zwolnienia_w_roku_zostawia_pozycje_vat(tmp_path: Path):
    """Profil zwolniony obejmuje cały sierpień, a sprzedaż rejestru przekroczyła
    limit 5 sierpnia (239 000 + 2 000 = 241 000 > 240 000): status na koniec
    okresu to `utrata`, więc sprzedaż okresu podlega VAT — pozycja VAT zostaje,
    a zdania o braku VAT nie ma. Przepis (Dz.U. 2026 poz. 1263, art. 113
    ust. 5): „Jeżeli wartość sprzedaży zwolnionej od podatku na podstawie
    ust. 1 przekroczy kwotę, o której mowa w ust. 1, zwolnienie traci moc
    począwszy od czynności, którą przekroczono tę kwotę." — od tego dnia
    sprzedaż podlega VAT, więc krok 6 nie może pisać „nie dotyczy".

    Pozycja VAT okresu = 2 000 × 23 % = 460 zł (sprzedaż 20.07 jest w lipcu)."""
    _ustaw_config(tmp_path, tresc=_CONFIG_OD_2025)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="zwolniony",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _faktura_vat(conn, numer="FV/2026/1", data="2026-07-20", netto="239000.00")
        _faktura_vat(conn, numer="FV/2026/2", data="2026-08-05", netto="2000.00")
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    finally:
        conn.close()

    assert "VAT" in [p.nazwa for p in dane.zobowiazania]
    assert not any(
        u.startswith(("VAT nie dotyczy", "Pozycji VAT nie podano", "Zwolnienie z VAT straciło moc"))
        for u in dane.uwagi
    )
    pozycje = [p for p in dane.zobowiazania if p.nazwa == "VAT"]
    assert [p.kwota for p in pozycje] == [Decimal("460")]


def _faktura_pozycja(
    conn: sqlite3.Connection, *, numer: str, data: str, stawka: str, netto: str, vat: str
) -> None:
    """Faktura sprzedaży z jedną pozycją o podanej stawce i kwocie VAT, zasilona
    do rejestru. Kwoty wpisuje test, nie liczy ich helper."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=((stawka, netto, vat),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


def _podsumuj_utrate_sierpnia(tmp_path: Path, faktury: tuple[tuple[str, str, str, str, str], ...]):
    """Profil zwolniony od 1.01.2026 (limit 240 000 zł), faktury sierpnia z rejestru,
    zwraca pozycję VAT okresu (`ZobowiazanieDoZaplaty` z nazwą „VAT”)."""
    _ustaw_config(tmp_path, tresc=_CONFIG_OD_2025)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="zwolniony",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        for numer, data, stawka, netto, vat in faktury:
            _faktura_pozycja(conn, numer=numer, data=data, stawka=stawka, netto=netto, vat=vat)
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    finally:
        conn.close()
    pozycje = [p for p in dane.zobowiazania if p.nazwa == "VAT"]
    assert len(pozycje) == 1
    return pozycje[0]


def test_utrata_w_miesiacu_zw_przed_przekroczeniem_daje_zero_vat(tmp_path: Path):
    """Skutek art. 113 ust. 5 (Dz.U. 2026 poz. 1263): „Jeżeli wartość sprzedaży
    zwolnionej od podatku na podstawie ust. 1 przekroczy kwotę, o której mowa w
    ust. 1, zwolnienie traci moc począwszy od czynności, którą przekroczono tę
    kwotę.” Sprzedaż przed tą czynnością jest zwolniona, więc w rejestrze ma
    stawkę „zw” (tylko podstawa, VAT 0) i nie wnosi nic do pozycji VAT.

    Liczby ręcznie: 01.08 zw 200 000,00 zł netto (suma 200 000 ≤ 240 000, zwolnione);
    05.08 23% netto 50 000,00 zł, VAT 11 500,00 zł (suma 250 000 > 240 000, to
    dokument przekraczający). Pozycja VAT = 11 500 zł: VAT tylko z dokumentu
    przekraczającego, zero z zw."""
    pozycja = _podsumuj_utrate_sierpnia(
        tmp_path,
        (
            ("FV/2026/1", "2026-08-01", "zw", "200000.00", "0.00"),
            ("FV/2026/2", "2026-08-05", "23", "50000.00", "11500.00"),
        ),
    )
    assert pozycja.kwota == Decimal("11500")


def test_utrata_w_miesiacu_wykazany_vat_przed_przekroczeniem_zostaje(tmp_path: Path):
    """Skutek art. 108 ust. 1 (Dz.U. 2026 poz. 1263): „W przypadku gdy osoba
    prawna, jednostka organizacyjna niemająca osobowości prawnej lub osoba
    fizyczna wystawi fakturę, w której wykaże kwotę podatku, jest obowiązana do
    jego zapłaty.” Faktura sprzedaży z wykazanym VAT wystawiona PRZED
    przekroczeniem w tym samym miesiącu zostaje w pozycji VAT w pełnej kwocie:
    art. 113 ust. 5 zwalnia z VAT, nie zabiera już wykazanego podatku.

    Liczby ręcznie: 01.08 23% netto 50 000,00 zł, VAT 11 500,00 zł (suma 50 000);
    03.08 zw 100 000,00 zł (suma 150 000, zwolnione); 05.08 23% netto 100 000,00 zł,
    VAT 23 000,00 zł (suma 250 000 > 240 000, dokument przekraczający).
    Pozycja VAT = 11 500 + 23 000 = 34 500 zł."""
    pozycja = _podsumuj_utrate_sierpnia(
        tmp_path,
        (
            ("FV/2026/1", "2026-08-01", "23", "50000.00", "11500.00"),
            ("FV/2026/2", "2026-08-03", "zw", "100000.00", "0.00"),
            ("FV/2026/3", "2026-08-05", "23", "100000.00", "23000.00"),
        ),
    )
    assert pozycja.kwota == Decimal("34500")


def test_nieustalony_status_konca_okresu_daje_zdanie_niepewnosci_i_zostawia_vat(tmp_path: Path):
    """Config mówi „czynny", profilów brak, a sprzedaż rejestru przekroczyła
    limit 5 sierpnia: program nie wie, czym firma była 31 sierpnia, więc
    dostaje zdanie niepewności, a pozycja VAT zostaje (dejmowanie jej byłoby
    zgadywaniem, że VAT nie obowiązuje)."""
    _ustaw_config(tmp_path, tresc=_CONFIG_OD_2025)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        _faktura_vat(conn, numer="FV/2026/1", data="2026-07-20", netto="239000.00")
        _faktura_vat(conn, numer="FV/2026/2", data="2026-08-05", netto="2000.00")
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    finally:
        conn.close()

    zdanie = (
        "Nie wiadomo, czy firma była czynnym podatnikiem VAT: profil podatkowy nie obejmuje "
        "dnia końca okresu. Pozycja VAT zostaje, a status trzeba ustalić w profilu."
    )
    assert zdanie in dane.uwagi
    assert "VAT" in [p.nazwa for p in dane.zobowiazania]


def test_okres_przed_pierwszym_profilem_bierze_status_z_configu(tmp_path: Path):
    """Pierwszy profil zaczyna się 1 października, a sierpień nie ma żadnego.
    Dni bez profilu liczą się z `config.toml` (tu `czynny`), więc sierpień ma
    pozycję VAT w podsumowaniu, a nie tylko w predykacie."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 10, 1),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-08", przychod="800.00")
        sierpien = podsumowanie.dane_podsumowania(cfg, conn, "2026-08", dzisiaj=date(2026, 12, 7))
    finally:
        conn.close()

    assert "VAT" in [p.nazwa for p in sierpien.zobowiazania]
    assert not any(u.startswith(("VAT nie dotyczy", "Pozycji VAT")) for u in sierpien.uwagi)


def test_okres_czesciowo_bez_profilu_daje_zdanie_o_nieustalonym_vat(tmp_path: Path):
    """Config „czynny", profil niezarejestrowany od 15.08: sierpień jest
    częściowo bez profilu, więc `czynny_w_okresie` daje `None` — podsumowanie
    dopisuje zdanie `TEKST_VAT_NIEUSTALONY` i nie dotyka zobowiązań: nie
    zdejmuje pozycji VAT (kwota nieznana), ani jej nie wymyśla."""
    _ustaw_config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 8, 15),
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
            adres_urzedu="ul. Testowa 1",
        )
        _wpis(conn, okres="2026-08", przychod="800.00")
        sierpien = podsumowanie.dane_podsumowania(cfg, conn, "2026-08", dzisiaj=date(2026, 12, 7))
    finally:
        conn.close()

    assert any(u.startswith("Stan VAT w tym okresie") for u in sierpien.uwagi)
    # Wyjątek w wyliczeniu płatności zabiera całą listę, więc bez tej asercji błąd byłby niewidoczny.
    assert not any(u.startswith("Podatków i składek do zapłaty nie wypisano") for u in sierpien.uwagi)
    assert "VAT" in [p.nazwa for p in sierpien.zobowiazania]


def test_otwarte_wczesniejsze_miesiace_rosnaco_w_polu_i_w_zdaniu(tmp_path: Path):
    """Działalność od 1 czerwca, czerwiec i lipiec otwarte, sierpień zamknięty.
    Lista otwartych wcześniejszych idzie rosnąco, tak samo w polu i w zdaniu;
    odwrócona kolejność nie przechodzi."""
    _ustaw_config(
        tmp_path,
        tresc=_CONFIG.replace("data_rozpoczecia = 2026-07-14", "data_rozpoczecia = 2026-06-01"),
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        _wpis(conn, okres="2026-06", przychod="100.00")
        _wpis(conn, okres=LIPCIE, przychod="200.00")
        _wpis(conn, okres=OKRES, przychod="300.00")
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg, conn, OKRES, kontekst=kontekst_testowy("test podsumowania")
        )
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 12, 7))
    finally:
        conn.close()

    assert dane.otwarte_wczesniejsze == ("2026-06", "2026-07")
    assert "(2026-06, 2026-07)" in dane.tekst


def test_porownania_zobowiazan_liczone_tymi_samymi_wywolaniami(cfg_conn):
    """Porównanie „do zapłaty” sierpnia z lipcem: pary (teraz, wcześniej)
    z dwóch niezależnych wołań `dane_zaliczki` — podsumowanie nie może
    dorabiać różnicy z połowy danych."""
    cfg, conn = cfg_conn
    oznacz_profil_vat(conn)
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    _wpis(conn, okres=OKRES, przychod="800.00", koszt="200.00")
    # Firma działa od 14.07.2026, więc sierpień nie ma poprzedniej deklaracji w całości przed startem:
    # P_39 sierpnia wpisuje człowiek (zero). Lipiec ma zerową nadwyżkę sam (czerwiec był przed startem).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    lipiec = uslugi_podatki.dane_zaliczki(cfg, conn, LIPCIE).wynik
    sierpien = uslugi_podatki.dane_zaliczki(cfg, conn, OKRES).wynik

    oczekiwane = {
        "PIT-36L": (sierpien.zaliczka_biezaca, lipiec.zaliczka_biezaca),
        "Składka zdrowotna": (sierpien.skladka_zdrowotna, lipiec.skladka_zdrowotna),
        "VAT": (Decimal("0"), Decimal("0")),
    }
    zebrane = {p.nazwa: (p.teraz, p.wczesniej) for p in dane.porownania_zobowiazan}
    assert zebrane == oczekiwane


def test_otwarty_miesiac_jest_wstepny_i_pierwszy_miesiac_bez_porownania(cfg_conn):
    """Lipiec (otwarty, pierwszy miesiąc działalności) jest „wstępny”,
    a porównania z czerwcem 2026-06 nie ma — działalność jeszcze nie istniała.
    Wyliczenia tamtego miesiąca odmawiają, a podsumowanie nie próbuje ich
    liczyć: porównania nie ma i żadne zdanie nie mówi o awarii."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")

    dane = podsumowanie.dane_podsumowania(cfg, conn, LIPCIE, dzisiaj=date(2026, 9, 1))
    akapity = dane.tekst.split("\n\n")

    assert dane.wstepne is True
    assert akapity[0] == (
        "Podsumowanie miesiąca lipiec 2026. "
        "Liczby są wstępne — miesiąc nie jest zamknięty i może się "
        "jeszcze zmienić."
    )
    assert akapity[1] == (
        "Przychód: 1000,00 zł, koszty: 0,00 zł, "
        "dochód z księgi (przychód minus koszty): 1000,00 zł."
    )
    assert dane.porownania == ()
    assert (
        "Porównania z poprzednim miesiącem nie ma — to pierwszy miesiąc "
        "działalności."
    ) in dane.uwagi
    assert not any("nie powiodły" in uwaga for uwaga in dane.uwagi)


@pytest.mark.parametrize(
    ("wstepne", "miesiac_zamkniety", "oczekiwany"),
    [
        (
            False,
            True,
            "Podsumowanie za 2026-08 — miesiąc zamknięty.",
        ),
        (
            True,
            False,
            "Podsumowanie za 2026-08 jest WSTĘPNE — miesiąc nie jest zamknięty, "
            "liczby mogą się jeszcze zmienić.",
        ),
        (
            True,
            True,
            "Podsumowanie za 2026-08 jest WSTĘPNE — miesiąc zamknięty, "
            "ale kwoty od początku roku obejmują otwarte wcześniejsze miesiące.",
        ),
    ],
)
def test_baner_mowi_prawdziwa_przyczyne_wstepnosci(wstepne, miesiac_zamkniety, oczekiwany):
    """Zamknięty sierpień przy otwartym wcześniejszym miesiącu NIE jest „nie
    zamknięty”: baner i tekst mówią tę samą przyczynę. Baner czyta wyłącznie
    flagi, więc okno i strona nie liczą tego same."""
    dane = DanePodsumowania(
        okres=OKRES,
        stan_na=date(2026, 9, 2),
        wstepne=wstepne,
        miesiac_zamkniety=miesiac_zamkniety,
        otwarte_wczesniejsze=(LIPCIE,) if wstepne and miesiac_zamkniety else (),
        ksiega=KwotyKsiegi(
            przychod=None,
            koszty=None,
            dochod=None,
            przychod_narastajaco=None,
            koszty_narastajaco=None,
            dochod_narastajaco=None,
        ),
        zobowiazania=(),
        sumy=None,
        porownania=(),
        porownania_zobowiazan=(),
        sprawy=(),
        bledy_zrodel=(),
        uwagi=(),
        tekst="",
    )
    assert dane.baner == oczekiwany


def test_miesiac_bez_wpisow_mowi_co_jest_nieznane(cfg_conn):
    """Wrzesień bez wpisów: miesiąc otwarty („wstępne”), kwoty miesiąca
    nie istnieją (nie są zerem), narastająco liczy się z sierpnia, a każde
    zdanie o braku mówi DLACZEGO."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=OKRES, przychod="400.00")

    dane = podsumowanie.dane_podsumowania(
        cfg, conn, "2026-09", dzisiaj=date(2026, 9, 30)
    )

    assert dane.wstepne is True
    assert dane.ksiega.przychod is None
    assert dane.ksiega.dochod is None
    assert dane.ksiega.przychod_narastajaco == Decimal("400.00")
    assert dane.ksiega.dochod_narastajaco == Decimal("400.00")
    akapity = dane.tekst.split("\n\n")
    assert akapity[0] == (
        "Podsumowanie miesiąca wrzesień 2026. "
        "Liczby są wstępne — miesiąc nie jest zamknięty i może się "
        "jeszcze zmienić."
    )
    assert (
        "Przychodu, kosztów i dochodu tego miesiąca nie podano, bo księga "
        "nie ma żadnego wpisu w tym miesiącu." in akapity
    )
    assert (
        "Od początku roku do końca miesiąca: przychód 400,00 zł, "
        "koszty 0,00 zł, dochód z księgi (przychód minus koszty): 400,00 zł." in akapity
    )
    assert (
        "Księga nie ma żadnego wpisu w tym miesiącu — przychodu, kosztów "
        "i dochodu tego miesiąca nie ma czego podać." in dane.uwagi
    )
    assert (
        "Porównania z poprzednim miesiącem nie ma, bo księga nie ma "
        "wpisów w 2026-09." in dane.uwagi
    )
    assert dane.porownania == ()


def test_skrzynka_pracy_wchodzi_do_tekstu_i_nie_przerabiana(cfg_conn):
    """Otwarte sprawy w podsumowaniu to DOKŁADNIE pozycje
    `skrzynka_pracy` (ta sama kolejność, te same zdania) — puste skrzynka
    dostaje zdanie „nic nie czeka”, nie ciszę."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")

    dane = podsumowanie.dane_podsumowania(cfg, conn, LIPCIE, dzisiaj=date(2026, 9, 1))
    skrzynka = uslugi_skrzynka.skrzynka_pracy(
        cfg, conn, okres=LIPCIE, rok=ROK, dzisiaj=date(2026, 9, 1)
    )

    assert dane.sprawy == skrzynka.pozycje
    akapity = dane.tekst.split("\n\n")
    if dane.sprawy:
        assert any(a.startswith("Skrzynka pracy ma ") for a in akapity)
        for sprawa in dane.sprawy:
            # Wiersz skrzynki może mieć dopisek terminu — treść i tytuł
            # wchodzą w początek akapitu bez przeróbki.
            assert any(
                a.startswith(f"- {sprawa.tytul}: {sprawa.zdanie}") for a in akapity
            )
    else:
        assert "Skrzynka pracy: nic nie czeka." in akapity


def test_odmowy_przed_liczeniem(cfg_conn):
    """Zły napis, miesiąc przyszły i miesiąc sprzed działalności odmawiają
    z kodem PRZED jakimkolwiek liczeniem."""
    cfg, conn = cfg_conn
    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM"):
        podsumowanie.dane_podsumowania(cfg, conn, "sierpień")
    with pytest.raises(KpirError, match="jeszcze się nie zaczął"):
        podsumowanie.dane_podsumowania(cfg, conn, "2027-01", dzisiaj=date(2026, 9, 1))
    with pytest.raises(KonfiguracjaError, match="nie istniała"):
        podsumowanie.dane_podsumowania(cfg, conn, "2026-06", dzisiaj=date(2026, 9, 1))


def test_spolka_dostaje_odmowe_bez_polowy_podsumowania(tmp_path: Path):
    """Spółka nie ma KPiR — brama `wymagaj_kpir` odmawia, zanim cokolwiek
    policzy się albo otworzy."""
    _ustaw_config(
        tmp_path,
        tresc=_CONFIG.replace('forma_prawna = "jdg"', 'forma_prawna = "sp_zoo"'),
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        with pytest.raises(KonfiguracjaError, match="forma_prawna"):
            podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=date(2026, 9, 1))
    finally:
        conn.close()


# --- PDF -----------------------------------------------------------------


def test_pdf_ten_sam_mechanizm_wpis_dziennika_sha256(cfg_conn):
    """PDF w `20_BIEZACE/<rok>/podsumowania/`, wpis
    `podsumowanie_pdf_zapisane` z sha256 zawartości — plik jest dowodem,
    wpis mówi kiedy i po co."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="1000.00")

    sciezka = podsumowanie.zapisz_pdf(
        cfg,
        conn,
        LIPCIE,
        kontekst=kontekst_testowy("test PDF podsumowania"),
        dzisiaj=date(2026, 9, 1),
    )

    assert sciezka == (
        cfg.sciezka("biezace") / "2026" / "podsumowania" / "2026-07-podsumowanie.pdf"
    )
    zawartosc = sciezka.read_bytes()
    assert zawartosc.startswith(b"%PDF")
    (wpis,) = dziennik.wpisy(conn, encja="podsumowanie")
    assert wpis["operacja"] == "podsumowanie_pdf_zapisane"
    dane_po = json.loads(str(wpis["dane_po"]))
    assert dane_po["okres"] == LIPCIE
    assert dane_po["wstepne"] is True
    assert dane_po["sha256"] == hashlib.sha256(zawartosc).hexdigest()


# --- e-mail --------------------------------------------------------------


class AtrapaSMTP:
    """Transport wstrzyknięty (test) — zero sieci, wzorem `test_mail`."""

    def __init__(self) -> None:
        self.zalogowano: tuple[str, str] | None = None
        self.wyslane: list[EmailMessage] = []

    def login(self, user: str, password: str) -> None:
        self.zalogowano = (user, password)

    def send_message(self, msg: EmailMessage) -> dict[str, object]:
        self.wyslane.append(msg)
        return {}

    def quit(self) -> tuple[int, bytes]:
        return (221, b"bye")


@pytest.fixture
def cfg_mail(tmp_path: Path, cfg_conn, monkeypatch: pytest.MonkeyPatch):
    """Sekcja [mail] + hasło z poświadczenia systemd — ścieżka sekretów
    czytelna bez Windows, wzorem `test_mail`."""
    cfg, conn = cfg_conn
    kredy = tmp_path / "creds"
    kredy.mkdir()
    (kredy / f"{NIP_TESTOWY}.haslo_smtp").write_bytes(b"SEKRET-SMTP-123")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(kredy))
    with_dane = dict(cfg.dane_surowe)
    with_dane["sekrety"] = {"zrodlo": "systemd-credentials"}
    with_dane["mail"] = {
        "host": "smtp.test.example",
        "port": 587,
        "nadawca": "firma@test.example",
        "uzytkownik": "firma@test.example",
        "bezpieczenstwo": "starttls",
    }
    from eliczydlo.core.config import Konfiguracja

    cfg_mail = Konfiguracja(katalog_glowny=cfg.katalog_glowny, dane_surowe=with_dane)
    yield cfg_mail, conn


def test_email_pdf_w_zalaczniku_i_wpisy_dziennika(cfg_mail):
    """List niesie PDF w załączniku i tekst podsumowania w treści; dowody:
    załącznik na liście atrapy, plik w dokumentach bieżącego roku, wpis
    `podsumowanie_email_wyslane` w dzienniku zdarzen."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    atrapa = AtrapaSMTP()

    wynik = podsumowanie.wyslij_email(
        cfg,
        conn,
        LIPCIE,
        odbiorcy=("wlasciciel@example.test",),
        kontekst=kontekst_testowy("test wysyłki podsumowania"),
        tresc="Proszę o rzut oka.",
        klient=atrapa,
        dzisiaj=date(2026, 9, 1),
    )

    (list_,) = atrapa.wyslane
    assert list_["Subject"] == "Podsumowanie miesiąca lipiec 2026 (wstępne)"
    assert list_["To"] == "wlasciciel@example.test"
    zalaczniki = {
        czesc.get_filename(): czesc.get_payload(decode=True)
        for czesc in list_.walk()
        if czesc.get_content_disposition() == "attachment"
    }
    sciezka = cfg.sciezka("biezace") / "2026" / "podsumowania" / "2026-07-podsumowanie.pdf"
    assert zalaczniki == {"2026-07-podsumowanie.pdf": sciezka.read_bytes()}
    tresc_listu = next(
        czesc.get_content()
        for czesc in list_.walk()
        if czesc.get_content_type() == "text/plain"
    )
    assert tresc_listu.startswith("Proszę o rzut oka.")
    assert "Przychód: 1000,00 zł" in tresc_listu

    assert wynik.temat == "Podsumowanie miesiąca lipiec 2026 (wstępne)"
    assert wynik.odbiorcy == ("wlasciciel@example.test",)
    assert wynik.zalaczniki == ("2026-07-podsumowanie.pdf",)

    operacje = _operacje_dziennika(conn)
    assert operacje.count("podsumowanie_pdf_zapisane") == 1
    assert operacje.count("podsumowanie_email_wyslane") == 1

    opis = podsumowanie.opis_wysylki(wynik)
    assert "Wysłano: Podsumowanie miesiąca lipiec 2026 (wstępne)" in opis
    assert "podsumowanie_email_wyslane" in opis


def test_email_przy_zablokowanym_pliku_wysyla_list_i_zostawia_plik_do_ponowienia(cfg_mail, monkeypatch):
    """PDF nie daje się zapisać na dysku (np. otwarty w innym programie), a jego bajty czekają w `plik_oczekujacy`.
    List z tym PDF-em wychodzi mimo to, a wynik niesie uwagę o ponowieniu. Przed poprawką `PlikWynikuError`
    wychodził przed wysyłką: atrapa dostała zero listów i wyjątek zamiast wyniku."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    atrapa = AtrapaSMTP()

    def plik_zablokowany(sciezka, bajty, **_):
        raise OSError("plik otwarty w innym programie")

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", plik_zablokowany)

    wynik = podsumowanie.wyslij_email(
        cfg,
        conn,
        LIPCIE,
        odbiorcy=("wlasciciel@example.test",),
        kontekst=kontekst_testowy("test wysyłki przy zablokowanym pliku"),
        klient=atrapa,
        dzisiaj=date(2026, 9, 1),
    )

    (list_,) = atrapa.wyslane
    zalaczniki = [
        czesc.get_filename() for czesc in list_.walk() if czesc.get_content_disposition() == "attachment"
    ]
    assert zalaczniki == ["2026-07-podsumowanie.pdf"]
    assert "plik ponow" in wynik.uwaga
    assert "plik ponow" in podsumowanie.opis_wysylki(wynik)
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0] == 1


class _SerwerNieodpowiada(AtrapaSMTP):
    """Serwer przerywa połączenie w chwili wysyłki (po logowaniu)."""

    def send_message(self, msg: EmailMessage) -> dict[str, object]:
        raise OSError("połączenie przerwane")


def test_email_zly_adres_nie_zostawia_pdf_ani_wpisu(cfg_mail):
    """Zły adres odmawia PRZED zapisem PDF-u i wpisu o załączniku: nie ma
    pliku, wpisu `podsumowanie_pdf_zapisane` ani śladu próby wysyłki."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        podsumowanie.wyslij_email(
            cfg,
            conn,
            LIPCIE,
            odbiorcy=("to-nie-adres",),
            kontekst=kontekst_testowy("test wysyłki podsumowania"),
            klient=AtrapaSMTP(),
            dzisiaj=date(2026, 9, 1),
        )
    assert blad.value.kod == "faktury.email_zly_adres"
    assert not podsumowanie.sciezka_pdf(cfg, LIPCIE).exists()
    assert _operacje_dziennika(conn).count("podsumowanie_pdf_zapisane") == 0
    assert _operacje_dziennika(conn).count("podsumowanie_email_wyslane") == 0


def test_blad_wysylki_po_zablokowanym_pliku_niesie_uwage_o_ponowieniu(cfg_mail, monkeypatch):
    """PDF nie zapisał się na dysku i poczta też zawiodła. Komunikat o błędzie wysyłki ma uwagę o pliku czekającym
    na `plik ponow`, bo to jedyna informacja, że PDF jest w bazie. Przed poprawką komunikat miał tylko błąd poczty."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")

    def plik_zablokowany(sciezka, bajty, **_):
        raise OSError("plik otwarty w innym programie")

    def poczta_pada(*_a, **_k):
        raise BladProgramuError("Serwer poczty nie odpowiedział.")

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", plik_zablokowany)
    monkeypatch.setattr(uslugi_mail, "wyslij_wiadomosc", poczta_pada)

    with pytest.raises(BladProgramuError) as blad:
        podsumowanie.wyslij_email(
            cfg,
            conn,
            LIPCIE,
            odbiorcy=("wlasciciel@example.test",),
            kontekst=kontekst_testowy("test wysyłki: błąd poczty przy zablokowanym pliku"),
            klient=AtrapaSMTP(),
            dzisiaj=date(2026, 9, 1),
        )

    assert "Serwer poczty nie odpowiedział." in str(blad.value)
    assert "plik ponow" in str(blad.value)


def test_podsumowanie_email_na_stronie_ma_zdania_jak_okno():
    """Strona układa wynik wysyłki z kolejki w te same zdania co `opis_wysylki` (okno i CLI). Gdy plik PDF nie
    zapisał się, dochodzi wiersz „Uwaga: …”. Przed poprawką rodzaj `podsumowanie_email` nie miał funkcji i lista była pusta."""
    wynik = {
        "temat": "Podsumowanie miesiąca lipiec 2026",
        "odbiorcy": ["wlasciciel@example.test"],
        "zalaczniki": ["2026-07-podsumowanie.pdf"],
        "uwaga": "",
    }
    bez_uwagi = podsumowania_zadan.podsumuj("podsumowanie_email", {"wynik": wynik})
    z_uwaga = podsumowania_zadan.podsumuj(
        "podsumowanie_email", {"wynik": {**wynik, "uwaga": "Plik nie zapisany: uruchom plik ponow."}}
    )

    assert bez_uwagi == [
        "Wysłano: Podsumowanie miesiąca lipiec 2026",
        "Odbiorcy: wlasciciel@example.test",
        "Załącznik: 2026-07-podsumowanie.pdf",
        "Dowód: wpis podsumowanie_email_wyslane w dziennik_zdarzen.",
    ]
    assert z_uwaga == bez_uwagi + ["Uwaga: Plik nie zapisany: uruchom plik ponow."]


def test_email_bez_hasla_nie_zostawia_pdf_ani_wpisu(cfg_mail, tmp_path, monkeypatch):
    """Brak hasła SMTP odmawia PRZED zapisem PDF-u, tak jak zły adres, i przed
    logowaniem: atrapa nie dostaje ani loginu."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    pusty = tmp_path / "pusty"
    pusty.mkdir()
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(pusty))
    atrapa = AtrapaSMTP()
    with pytest.raises(KonfiguracjaError) as blad:
        podsumowanie.wyslij_email(
            cfg,
            conn,
            LIPCIE,
            odbiorcy=("odbiorca@example.test",),
            kontekst=kontekst_testowy("test wysyłki podsumowania"),
            klient=atrapa,
            dzisiaj=date(2026, 9, 1),
        )
    assert blad.value.kod == "konfiguracja.mail_brak_hasla"
    assert atrapa.zalogowano is None
    assert not podsumowanie.sciezka_pdf(cfg, LIPCIE).exists()
    assert _operacje_dziennika(conn).count("podsumowanie_pdf_zapisane") == 0


def test_awaria_serwera_po_zapisie_pdf_zostawia_plik_i_wpis(cfg_mail):
    """Awaria SMTP przychodzi PO zapisie PDF-u: PDF jest dowodem, a wpis
    `podsumowanie_pdf_zapisane` mówi, po co go zapisano. Serwer przerywa rozmowę w
    `send_message`, więc program nie wie, czy list doszedł: błąd mówi „Nie wiadomo, czy
    list dotarł”, a plik i wpis zostają."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    with pytest.raises(BladProgramuError, match="Nie wiadomo, czy list dotarł"):
        podsumowanie.wyslij_email(
            cfg,
            conn,
            LIPCIE,
            odbiorcy=("odbiorca@example.test",),
            kontekst=kontekst_testowy("test wysyłki podsumowania"),
            klient=_SerwerNieodpowiada(),
            dzisiaj=date(2026, 9, 1),
        )
    assert podsumowanie.sciezka_pdf(cfg, LIPCIE).exists()
    assert _operacje_dziennika(conn).count("podsumowanie_pdf_zapisane") == 1
    # Sukcesu wysyłki w dzienniku nie ma, a ślad nieudanej próby zostaje (po wycofaniu).
    assert _operacje_dziennika(conn).count("podsumowanie_email_wyslane") == 0
    assert _operacje_dziennika(conn).count("podsumowanie_email_wyslane.nieudana") == 1


def test_email_temat_bez_dopisku_gdy_miesiac_ostateczny(cfg_mail):
    """Oba miesiące zamknięte: temat listu nie niesie dopisku „wstępne”."""
    cfg, conn = cfg_mail
    _wpis(conn, okres=LIPCIE, przychod="1000.00")
    _wpis(conn, okres=OKRES, przychod="700.00")
    for okres in (LIPCIE, OKRES):
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg, conn, okres, kontekst=kontekst_testowy("test wysyłki podsumowania")
        )
    atrapa = AtrapaSMTP()

    wynik = podsumowanie.wyslij_email(
        cfg,
        conn,
        OKRES,
        odbiorcy=("wlasciciel@example.test",),
        kontekst=kontekst_testowy("test wysyłki podsumowania"),
        klient=atrapa,
        dzisiaj=date(2026, 9, 1),
    )

    (list_,) = atrapa.wyslane
    assert list_["Subject"] == "Podsumowanie miesiąca sierpień 2026"
    assert wynik.temat == "Podsumowanie miesiąca sierpień 2026"


# --- wiersz poleceń ------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _ustaw_config(tmp_path)
    return tmp_path


#: Dzień testu CLI. CLI nie ma `--na-dzien`, więc usługa czyta zegar sam;
#: test podmienia zegar modułu na ten dzień, a oczekiwany tekst bierze go
#: jawnie. Jeden dzień dla obu stron, niezależnie od zegara CI.
_DZIEN_CLI = date(2026, 9, 1)


class _ZegarTestu(date):
    """`date`, którego `today()` zwraca `_DZIEN_CLI`."""

    @classmethod
    def today(cls) -> date:
        return _DZIEN_CLI


def test_cli_wypisuje_ten_sam_tekst_co_usluga(repo: Path, capsys, monkeypatch):
    """`podsumowanie miesiac` woła tę samą funkcję domenową, co okno i
    strona — wyjście jest dokładnie tekstem `DanePodsumowania.tekst`."""
    monkeypatch.setattr(podsumowanie, "date", _ZegarTestu)
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        _wpis(conn, okres=LIPCIE, przychod="1000.00")
        _wpis(conn, okres=OKRES, przychod="700.00")
        dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=_DZIEN_CLI)
    finally:
        conn.close()

    kod = main_cli(
        ["--config", str(repo / "config.toml"), "podsumowanie", "miesiac", "--okres", OKRES]
    )

    assert kod == 0
    assert capsys.readouterr().out == dane.tekst + "\n"


def test_cli_pdf_zostawia_plik_i_wpis(repo: Path, capsys):
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        _wpis(conn, okres=LIPCIE, przychod="1000.00")
    finally:
        conn.close()

    kod = main_cli(
        ["--config", str(repo / "config.toml"), "podsumowanie", "pdf", "--okres", LIPCIE]
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "Zapisano:" in wydruk
    sciezka = (
        cfg.sciezka("biezace") / "2026" / "podsumowania" / "2026-07-podsumowanie.pdf"
    )
    assert sciezka.is_file()
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _operacje_dziennika(conn).count("podsumowanie_pdf_zapisane") == 1
    finally:
        conn.close()


@pytest.mark.parametrize(
    "polecenie",
    [
        ["podsumowanie", "miesiac", "--okres", OKRES],
        ["podsumowanie", "pdf", "--okres", OKRES],
        ["podsumowanie", "email", "--okres", OKRES, "--do", "wlasciciel@example.test"],
    ],
)
def test_cli_spolka_odmowa_przed_otwarciem_bazy(tmp_path: Path, capsys, polecenie):
    """Brama KPiR czyta sam config: każde polecenie podsumowania dostaje
    ODMOWA i kod 1, a plik bazy w ogóle nie powstaje."""
    _ustaw_config(
        tmp_path,
        tresc=_CONFIG.replace('forma_prawna = "jdg"', 'forma_prawna = "sp_zoo"'),
    )

    kod = main_cli(["--config", str(tmp_path / "config.toml"), *polecenie])

    assert kod == 1
    assert "ODMOWA:" in capsys.readouterr().out
    assert not (tmp_path / "dane" / "k.db").exists()


def test_cli_email_bez_smtp_odmowa_przed_polaczeniem(repo: Path, capsys):
    """Bez sekcji [mail] odmowa pada PRZED połączeniem SMTP (i przed
    wpisem o wysyłce) — zero sieci, zero śladu wysłania."""
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        _wpis(conn, okres=LIPCIE, przychod="1000.00")
    finally:
        conn.close()

    kod = main_cli(
        [
            "--config",
            str(repo / "config.toml"),
            "podsumowanie",
            "email",
            "--okres",
            LIPCIE,
            "--do",
            "wlasciciel@example.test",
        ]
    )

    assert kod == 1
    assert "ODMOWA:" in capsys.readouterr().out
    assert not (
        cfg.sciezka("biezace") / "2026" / "podsumowania" / "2026-07-podsumowanie.pdf"
    ).exists()
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _operacje_dziennika(conn).count("podsumowanie_pdf_zapisane") == 0
        assert _operacje_dziennika(conn).count("podsumowanie_email_wyslane") == 0
    finally:
        conn.close()


# --- strata w porównaniu ------------------------------------------------


def _dane_bez_zobowiazan(**pola) -> DanePodsumowania:
    """Komplet pól z pustymi listami; test podaje tylko to, co sprawdza."""
    baza = {
        "okres": OKRES,
        "stan_na": date(2026, 9, 2),
        "wstepne": False,
        "miesiac_zamkniety": True,
        "otwarte_wczesniejsze": (),
        "ksiega": KwotyKsiegi(
            przychod=None,
            koszty=None,
            dochod=None,
            przychod_narastajaco=None,
            koszty_narastajaco=None,
            dochod_narastajaco=None,
        ),
        "zobowiazania": (),
        "sumy": None,
        "porownania": (),
        "porownania_zobowiazan": (),
        "sprawy": (),
        "bledy_zrodel": (),
        "uwagi": (),
        "tekst": "",
    }
    baza.update(pola)
    return DanePodsumowania(**baza)


def test_strata_w_porownaniu_pisze_sie_bez_minusa():
    """Dochód z księgi poniżej zera w porównaniu z poprzednim miesiącem: słowo
    „strata” zamiast znaku minus, tak jak w zdaniu o wyniku księgi."""
    dane = _dane_bez_zobowiazan(
        porownania=(
            Porownanie("Dochód z księgi", Decimal("-50.00"), Decimal("100.00")),
            Porownanie("Dochód z księgi", Decimal("-12.00"), Decimal("-12.00")),
            Porownanie("Dochód z księgi", Decimal("-12.00"), Decimal("0.00")),
        )
    )
    tekst = tekst_podsumowania(dane)
    akapity = tekst.split("\n\n")

    assert (
        "Dochód z księgi: o 150,00 zł mniej niż w poprzednim miesiącu "
        "(100,00 zł -> strata 50,00 zł) (o 150,00%)."
    ) in akapity
    assert "Dochód z księgi: tyle samo co w poprzednim miesiącu (strata 12,00 zł)." in akapity
    assert (
        "Dochód z księgi: o 12,00 zł mniej niż w poprzednim miesiącu "
        "(0,00 zł -> strata 12,00 zł)."
    ) in akapity
    assert "-50,00" not in tekst
    assert "-12,00" not in tekst


# --- wiersz sum: przypadek z produkcji we wszystkich wyjściach ----------


def test_produkcja_wiersz_sum_w_usludze(cfg_conn, monkeypatch):
    """Przypadek z produkcji 11/2026 (`pozycje_z_produkcji`): należne 1224,54,
    zapłacono 687,00 (VAT w całości), zostaje 537,54. Mutacja „zostaje = należne”
    dałaby 1224,54 i wywala ten test."""
    cfg, conn = cfg_conn
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=_DZIEN_CLI)

    assert dane.sumy == SumyZobowiazan(
        nalezne=Decimal("1224.54"),
        zaplacono=Decimal("687.00"),
        zostaje=Decimal("537.54"),
        nadplata=Decimal("0"),
    )
    assert PRODUKCJA_ZDANIE in dane.tekst.split("\n\n")


def test_nadplata_pozycji_nie_zmniejsza_zostaje_innej(cfg_conn, monkeypatch):
    """PIT-36L zapłacono 120,00 przy należnych 105,00 (nadpłata 15,00). Składka
    432,54 nieopłacona zostaje w „zostaje” w całości. Zdjęcie nadpłaty z cudzej
    pozycji dałoby 1224,54 − 807,00 = 417,54."""
    cfg, conn = cfg_conn
    podmien_platnosci(monkeypatch, pozycje_z_produkcji(zaplacono_pit=Decimal("120.00")))

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=_DZIEN_CLI)

    assert dane.sumy == SumyZobowiazan(
        nalezne=Decimal("1224.54"),
        zaplacono=Decimal("807.00"),
        zostaje=Decimal("432.54"),
        nadplata=Decimal("15.00"),
    )
    assert (
        "Do zapłaty: należne razem 1224,54 zł, zapłacono 807,00 zł, "
        "zostaje do zapłaty 432,54 zł. Nadpłata 15,00 zł nie zmniejsza „zostaje” "
        "innych pozycji."
    ) in dane.tekst.split("\n\n")


def test_produkcja_wiersz_sum_w_cli(repo: Path, capsys, monkeypatch):
    monkeypatch.setattr(podsumowanie, "date", _ZegarTestu)
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
    finally:
        conn.close()

    kod = main_cli(
        ["--config", str(repo / "config.toml"), "podsumowanie", "miesiac", "--okres", OKRES]
    )

    assert kod == 0
    assert PRODUKCJA_ZDANIE in capsys.readouterr().out.split("\n")


def test_produkcja_wiersz_sum_w_pdf(cfg_conn, monkeypatch):
    """PDF składa akapity z `dane.tekst`, więc test czyta akapity, które dostaje
    `SimpleDocTemplate.build` (te same `Paragraph`, które rysuje reportlab), i sprawdza plik
    oraz wpis dziennika. Bez pętli po akapitach zostałby sam tytuł i test pada."""
    cfg, conn = cfg_conn
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())
    akapity: list[list[str]] = []
    oryginal = SimpleDocTemplate.build

    def przechwyc(self, story, *args, **kwargs):
        # reportlab opróżnia `story` w trakcie budowania, więc teksty akapitów czytam PRZED oryginalnym `build`.
        akapity.append([p.getPlainText() for p in story if isinstance(p, Paragraph)])
        return oryginal(self, story, *args, **kwargs)

    monkeypatch.setattr(SimpleDocTemplate, "build", przechwyc)

    sciezka = podsumowanie.zapisz_pdf(
        cfg,
        conn,
        OKRES,
        kontekst=kontekst_testowy("test PDF podsumowania"),
        dzisiaj=_DZIEN_CLI,
    )

    assert sciezka.read_bytes().startswith(b"%PDF")
    assert len(akapity) == 1
    assert PRODUKCJA_ZDANIE in akapity[0]
    assert "podsumowanie_pdf_zapisane" in _operacje_dziennika(conn)


def test_produkcja_wiersz_sum_w_mailu(cfg_mail, monkeypatch):
    cfg, conn = cfg_mail
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())
    atrapa = AtrapaSMTP()

    podsumowanie.wyslij_email(
        cfg,
        conn,
        OKRES,
        odbiorcy=("wlasciciel@example.test",),
        kontekst=kontekst_testowy("test wysyłki podsumowania"),
        klient=atrapa,
        dzisiaj=_DZIEN_CLI,
    )

    (list_,) = atrapa.wyslane
    tresc = list_.get_body(preferencelist=("plain",)).get_content()
    assert PRODUKCJA_ZDANIE in tresc


def _awaria_platnosci(monkeypatch: pytest.MonkeyPatch, *, okres: str) -> None:
    """Krok 6 rzuca wyjątek tylko dla `okres`; pozostałe miesiące liczy prawdziwa funkcja."""
    # Podmiana idzie pod `zobowiazania_miesiaca`, z której liczą się pozycje. Prawdziwa funkcja musi być spoza
    # podmiany, inaczej woła samą siebie.
    prawdziwa = uslugi_rozliczenie.zobowiazania_miesiaca

    def _zobowiazania(cfg, conn, miesiac, *, dzisiaj=None):
        if miesiac == okres:
            raise RuntimeError("awaria wyliczeń testowa")
        return prawdziwa(cfg, conn, miesiac, dzisiaj=dzisiaj)

    monkeypatch.setattr(uslugi_rozliczenie, "zobowiazania_miesiaca", _zobowiazania)


def test_awaria_wyliczen_biezacego_miesiaca_zostawia_ksiege_i_uwage(cfg_conn, monkeypatch):
    """Krok 6 miesiąca bieżącego rzuca wyjątek: kwoty księgi zostają, wiersza sum nie ma,
    a uwaga z przyczyną trafia do `uwagi` i do tekstu. Ręcznie: 1000,00 − 200,00 = 800,00."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=OKRES, przychod="1000.00", koszt="200.00")
    _awaria_platnosci(monkeypatch, okres=OKRES)

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=_DZIEN_CLI)

    assert dane.ksiega.przychod == Decimal("1000.00")
    assert dane.ksiega.koszty == Decimal("200.00")
    assert dane.ksiega.dochod == Decimal("800.00")
    # Awaria jednego miesiąca to jedna uwaga. Drugi miesiąc liczy się normalnie, bez rekurencji.
    assert sum("nie wypisano" in uwaga for uwaga in dane.uwagi) == 1
    assert not any("RecursionError" in uwaga for uwaga in dane.uwagi)
    assert dane.zobowiazania == ()
    assert dane.sumy is None
    assert any(
        "Podatków i składek do zapłaty nie wypisano" in uwaga and "awaria wyliczeń testowa" in uwaga
        for uwaga in dane.uwagi
    )
    assert "awaria wyliczeń testowa" in dane.tekst


def test_awaria_wyliczen_poprzedniego_miesiaca_zostawia_porownanie_ksiegi(cfg_conn, monkeypatch):
    """Krok 6 miesiąca poprzedniego rzuca wyjątek: porównanie kwot księgi zostaje, porównania
    zobowiązań nie ma, z uwagą o przyczynie. Ręcznie: sierpień 1000,00 − 200,00 = 800,00,
    lipiec 500,00 − 100,00 = 400,00, różnica dochodu 400,00."""
    cfg, conn = cfg_conn
    _wpis(conn, okres=LIPCIE, przychod="500.00", koszt="100.00")
    _wpis(conn, okres=OKRES, przychod="1000.00", koszt="200.00")
    _awaria_platnosci(monkeypatch, okres=LIPCIE)

    dane = podsumowanie.dane_podsumowania(cfg, conn, OKRES, dzisiaj=_DZIEN_CLI)

    assert [p.nazwa for p in dane.porownania] == ["Przychód", "Koszty", "Dochód z księgi"]
    assert dane.porownania[2].teraz == Decimal("800.00")
    assert dane.porownania[2].wczesniej == Decimal("400.00")
    assert dane.porownania_zobowiazan == ()
    assert any(
        "Porównania zobowiązań z poprzednim miesiącem nie ma" in uwaga and "awaria wyliczeń testowa" in uwaga
        for uwaga in dane.uwagi
    )
    assert "awaria wyliczeń testowa" in dane.tekst
