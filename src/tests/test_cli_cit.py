"""Tor CIT z wiersza poleceń: brama formy prawnej, kartoteka, ewidencja
różnic, zaliczka i dane do CIT-8.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel — ten sam wzorzec, co `test_cli_ksiegi_zamkniecie.py`.

Dwie rzeczy są tu mierzone i żadnej nie widać z poziomu warstwy usług:

* **Brama odmawia ZANIM powstanie plik bazy.** Przyczyna:
  `db.polacz` tworzy bazę i uruchamia migracje przy samym otwarciu,
  więc odmowa dopiero w funkcji polecenia zostawiłaby po sobie
  zmigrowaną bazę. Brama czyta sam `config.toml`.
* **Odmowa jest ZDANIEM i odsyła do właściwego polecenia.** Podmiot na
  KPiR ma się dowiedzieć nie tylko, że CIT-u nie płaci, ale też czym
  liczy się jego podatek dochodowy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import kr_pd
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z okresem, planem kont, kartoteką CIT i jednym rokiem
    obrotu — wszystko przez CLI, żeby ścieżka polecenia była pełna."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main([
        "--config", str(plik), "ksiegi", "okres", "otworz",
        "--nazwa", "2027", "--od", _START.isoformat(), "--do", _KONIEC.isoformat(),
    ]) == 0
    main([
        "--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main([
        "--config", str(plik), "ksiegi", "konto", "zasiej",
        "--od", _START.isoformat(),
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10", "--data-ksiegowania", "2027-03-10",
        "--opis", "Faktura sprzedaży 1/2027",
        "--pozycja", "200:Wn:12300,00",
        "--pozycja", "700:Ma:10000,00",
        "--pozycja", "221:Ma:2300,00",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-05-12", "--data-ksiegowania", "2027-05-12",
        "--opis", "Reprezentacja",
        "--pozycja", "765:Wn:500,00",
        "--pozycja", "130:Ma:500,00",
    ]) == 0
    assert main([
        "--config", str(plik), "cit", "profil", "ustal",
        "--od", _START.isoformat(),
        "--status", "maly",
        "--zaliczki", "miesieczna",
        "--podstawa", "przychód 2026 poniżej limitu — protokół ZW nr 3/2027",
    ]) == 0
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        potwierdz_stawke_cit_testowo(conn, 1)
    finally:
        conn.close()
    return plik


@pytest.fixture
def jdg(tmp_path: Path) -> tuple[Path, Path]:
    """Podmiot na KPiR — razem ze ścieżką jego bazy, bo jeden z testów
    mierzy właśnie to, że baza NIE POWSTAJE."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa działalność",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    return wynik.plik_config, wynik.sciezka_bazy


def test_cit_odmawia_jednoosobowej_dzialalnosci_zdaniem_i_odsyla_dalej(
    jdg: tuple[Path, Path], capsys
) -> None:
    """Odmowa musi być ZDANIEM, nie śladem stosu, i musi powiedzieć, czym
    ten podmiot liczy swój podatek dochodowy — inaczej właściciel wie
    tylko, że coś nie działa."""
    plik, _ = jdg
    kod = main(["--config", str(plik), "cit", "roznica", "lista", "--okres", "1"])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "CIT-u nie płaci wcale" in wyjscie
    assert "podatki zaliczka" in wyjscie
    assert "Traceback" not in wyjscie


def test_brama_cit_nie_zostawia_po_sobie_zmigrowanej_bazy(
    jdg: tuple[Path, Path],
) -> None:
    """Odmowa dopiero w funkcji polecenia zostawiłaby
    bazę z tabelami CIT-owymi w podmiocie, który CIT-u nie płaci.

    Baza jest tu USUWANA przed pomiarem, bo procedura startu ją zakłada
    — bez tego test przechodziłby zawsze, mierząc plik, który powstał
    wcześniej i z innego powodu."""
    plik, baza = jdg
    if baza.exists():
        baza.unlink()

    assert main(["--config", str(plik), "cit", "zaliczka", "--okres", "1",
                 "--miesiac", "2027-06"]) == 1
    assert not baza.exists(), (
        "brama ma odmówić przed `db.polacz()` — inaczej zostaje plik bazy "
        "zmigrowanej dla podmiotu, który tych tabel nie potrzebuje"
    )


def test_profil_pokaz_wypisuje_stawke_i_jej_zrodlo(spolka: Path, capsys) -> None:
    """Kartoteka bez podanej stawki byłaby połową odpowiedzi: właściciel
    ma zobaczyć, jaka liczba z niej wynika i z jakiego przepisu."""
    assert main(["--config", str(spolka), "cit", "profil", "pokaz",
                 "--na-dzien", "2027-06-30"]) == 0
    wyjscie = capsys.readouterr().out

    assert "Status podatnika: maly" in wyjscie
    assert "Stawka: 0.09" in wyjscie
    assert "art. 19 ust. 1 pkt 2" in wyjscie
    assert "protokół ZW nr 3/2027" in wyjscie


@pytest.mark.parametrize("dodatkowe, komunikat", [
    (["--dra", "2026-12"], "Brak zatwierdzonej listy z wypłatą w 2026-12"),
    (["--dra", "2026-13"], "ma postać RRRR-MM"),
])
def test_nkup_reczny_odmawia_bez_wiersza_gdy_dra_nieprawidlowa(
    spolka: Path, capsys, dodatkowe: list[str], komunikat: str
) -> None:
    """Nkup składek płatnika z okresem bez zatwierdzonej listy albo z błędnym okresem nie ma z czym
    się związać: program odmawia, a ewidencja zostaje pusta (pusta lista to twierdzenie, że nic nie
    ujęto). Nkup bez DRA to zwykła korekta, patrz `test_nkup_bez_dra_z_mandatu_daje_dochod_25000_i_k4_5000`."""
    kod = main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2027-05-12", "--rodzaj", "nkup",
        "--kwota", "500,00", "--opis", "Reprezentacja",
        "--podstawa-prawna", "art. 15 ust. 4h ustawy o CIT",
        *dodatkowe,
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "ODMOWA" in wyjscie and komunikat in wyjscie
    assert "Traceback" not in wyjscie

    assert main(["--config", str(spolka), "cit", "roznica", "lista", "--okres", "1"]) == 0
    assert "dochód podatkowy równa się wynikowi rachunkowemu" in capsys.readouterr().out


def _zapytaj_baze(plik: Path, sql: str) -> list[tuple]:
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def test_nkup_bez_dra_z_mandatu_daje_dochod_25000_i_k4_5000(spolka: Path, capsys) -> None:
    """Scenariusz z werdyktu: wynik rachunkowy 20 000 zł po zaksięgowaniu mandatu 5 000 zł w koszty.
    `cit roznica dodaj --rodzaj nkup --kwota 5000` bez `--dra`: kod 0, dochód podatkowy 25 000 zł,
    w RPD K_4 = 5 000 zł i K_7 = 0. Nkup bez DRA nie tworzy wiązania `nkup_dra`."""
    # Fixture ma przychód 10 000 zł i koszt 500 zł, czyli wynik 9 500 zł. Przychód 15 500 zł daje 25 000 zł,
    # a mandat 5 000 zł w koszty obniża wynik do 20 000 zł.
    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-06-10", "--data-ksiegowania", "2027-06-10",
        "--opis", "Sprzedaż usług",
        "--pozycja", "200:Wn:15500,00",
        "--pozycja", "700:Ma:15500,00",
    ]) == 0
    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-06-20", "--data-ksiegowania", "2027-06-20",
        "--opis", "Mandat zaksięgowany w kosztach",
        "--pozycja", "765:Wn:5000,00",
        "--pozycja", "130:Ma:5000,00",
    ]) == 0

    kod = main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2027-06-20", "--rodzaj", "nkup",
        "--kwota", "5000,00", "--opis", "Mandat zaksięgowany w kosztach",
        "--podstawa-prawna", "art. 16 ust. 1 pkt 18 ustawy o CIT",
    ])

    assert kod == 0
    assert _zapytaj_baze(
        spolka, "SELECT rodzaj, kwota_grosze, data_ujecia FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
    ) == [("nkup", 500000, "2027-06-20")]
    assert _zapytaj_baze(spolka, "SELECT COUNT(*) FROM nkup_dra") == [(0,)]

    cfg = core_config.wczytaj(sciezka_config=spolka)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        okres = ksiegi_model.okres_po_id(conn, 1)
        dochod = podatki_cit.dochod_podatkowy(conn, okres=okres, na_dzien=okres.data_do)
        assert dochod.dochod == Decimal("25000.00")
        rpd = kr_pd.stan_rpd(conn, okres)
        assert rpd["K_4"] == 500000
        assert rpd["K_7"] == 0
    finally:
        conn.close()


def test_nkup_bez_dra_z_data_spoza_okresu_odmawia_bez_wiersza(spolka: Path, capsys) -> None:
    kod = main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2028-01-15", "--rodzaj", "nkup",
        "--kwota", "5000,00", "--opis", "Mandat z innego roku",
        "--podstawa-prawna", "art. 16 ust. 1 pkt 18 ustawy o CIT",
    ])

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie and "nie leży w okresie obrotowym" in wyjscie
    assert _zapytaj_baze(
        spolka, "SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
    ) == [(0,)]


def test_dra_przy_rodzaju_innym_niz_nkup_odmawia(spolka: Path, capsys) -> None:
    """`--dra` wiąże się wyłącznie z nkup: przy innym rodzaju program odmawia zamiast
    po cichu zignorować okres."""
    kod = main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2027-05-12", "--rodzaj", "przychod_niepodatkowy",
        "--kwota", "500,00", "--opis", "Dywidenda", "--dra", "2026-12",
        "--podstawa-prawna", "art. 12 ust. 1 ustawy o CIT",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "Okres DRA dotyczy wyłącznie rodzaju nkup" in wyjscie
    assert main(["--config", str(spolka), "cit", "roznica", "lista", "--okres", "1"]) == 0
    assert "dochód podatkowy równa się wynikowi rachunkowemu" in capsys.readouterr().out


def test_pusta_ewidencja_roznic_mowi_wprost_co_to_znaczy(
    spolka: Path, capsys
) -> None:
    """Pusta lista jest TWIERDZENIEM („dochód podatkowy równa się
    wynikowi rachunkowemu"), nie brakiem danych — i ma być tak
    wypowiedziana."""
    assert main(["--config", str(spolka), "cit", "roznica", "lista",
                 "--okres", "1"]) == 0
    wyjscie = capsys.readouterr().out
    assert "dochód podatkowy równa się wynikowi rachunkowemu" in wyjscie


def test_zaliczka_wypisuje_caly_rachunek_a_nie_sama_kwote(
    spolka: Path, capsys
) -> None:
    """Kwota bez rachunku jest liczbą, której nie da się sprawdzić — a
    sprawdzenie przejścia od wyniku ksiąg do dochodu podatkowego jest
    całą treścią pracy przy CIT.

    Scenariusz: przychód 10 000, korekta zwiększająca 500. Wynik rachunkowy 9 500,
    dochód podatkowy 10 000, podatek 9% = 900 zł."""
    assert main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2027-05-12", "--rodzaj", "przychod_podatkowy_spoza_ksiag",
        "--kwota", "500,00", "--opis", "Przychód spoza ksiąg",
        "--podstawa-prawna", "art. 12 ust. 1 ustawy o CIT",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "cit", "zaliczka", "--okres", "1",
                 "--miesiac", "2027-12"]) == 0
    wyjscie = capsys.readouterr().out

    assert "Wynik rachunkowy: 9500,00" in wyjscie
    assert "Razem korekty: 500,00" in wyjscie
    assert "Dochód podatkowy: 10000,00" in wyjscie
    assert "Podatek narastająco: 900,00" in wyjscie
    # Podatek 900 zł nie przekracza 1000 zł z art. 25 ust. 18 CIT (różnica narastająco
    # od początku roku), więc za ten miesiąc nic nie jest do wpłaty.
    assert "DO ZAPŁATY: 0,00" in wyjscie
    assert "nie zapłacono" in wyjscie


def test_roczne_drukuje_do_20_biezace_i_mowi_ze_nie_jest_deklaracja(
    spolka: Path, capsys
) -> None:
    """Zestawienie ma powiedzieć wprost, czym NIE JEST — bo dokument
    wyglądający jak deklaracja, a nią niebędący, jest gorszy niż jego
    brak."""
    assert main([
        "--config", str(spolka), "cit", "roznica", "dodaj",
        "--okres", "1", "--data", "2027-05-12", "--rodzaj", "przychod_podatkowy_spoza_ksiag",
        "--kwota", "500,00", "--opis", "Przychód spoza ksiąg",
        "--podstawa-prawna", "art. 12 ust. 1 ustawy o CIT",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "cit", "roczne", "--okres", "1",
                 "--wydruk"]) == 0
    wyjscie = capsys.readouterr().out

    assert "NIE jest deklaracją CIT-8" in wyjscie
    assert "Miesiące zaliczek (miesieczna): 2027-01" in wyjscie
    sciezka = next(
        linia.split("Zapisano ", 1)[1].strip()
        for linia in wyjscie.splitlines()
        if "Zapisano " in linia
    )
    plik = Path(sciezka)
    assert plik.exists()
    assert plik.parent.name == "cit" and plik.parent.parent.name == "2027"
    assert "10000.00" in plik.read_text(encoding="utf-8")


def test_wplata_zaliczki_cit_przechodzi_poza_bramka_formy_prawnej(
    spolka: Path, capsys
) -> None:
    """`podatki wplata` stoi POZA bramą KPiR (`_PODATKI_POZA_BRAMA`), bo
    ewidencja wpłat jest jedna dla obu form prawnych — i od migracji
    0037 przyjmuje też `zaliczka_cit`."""
    assert main([
        "--config", str(spolka), "podatki", "wplata", "dodaj",
        "--rodzaj", "zaliczka_cit", "--data", "2027-08-20",
        "--okres", "2027-07", "--kwota", "400,00",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "podatki", "wplata", "lista",
                 "--rodzaj", "zaliczka_cit"]) == 0
    wyjscie = capsys.readouterr().out
    assert "zaliczka CIT (mikrorachunek)" in wyjscie


def test_stawka_potwierdz_zapisuje_kurs_i_odpowiedzi_a_pokaz_je_czyta(spolka: Path, capsys, monkeypatch) -> None:
    """`cit stawka potwierdz` zapisuje kurs NBP z pierwszego dnia roboczego roku i odpowiedzi
    człowieka; `cit stawka pokaz` wypisuje je z dziennika. Sieci nie ma: kurs podstawiony."""
    from eliczydlo.kursy import nbp

    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=nbp.Decimal("4.3000"),
            tabela="001/A/NBP/2027",
            data_publikacji=dzien,
        ),
    )
    assert main([
        "--config", str(spolka), "cit", "stawka", "potwierdz", "--okres", "1",
        "--wylaczenie-1a", "tak", "--wylaczenie-1c", "nie", "--zyski-kapitalowe", "nie",
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "Kurs EUR z dnia 2027-01-04: 4,3" in wyjscie
    assert "wyłączenie z ust. 1a tak" in wyjscie

    assert main(["--config", str(spolka), "cit", "stawka", "pokaz", "--okres", "1"]) == 0
    assert "wyłączenie z ust. 1a tak" in capsys.readouterr().out


def test_stawka_cit_w_komunikatach_pochodzi_z_rejestru(spolka: Path, capsys, monkeypatch) -> None:
    """Stawka 9% w komunikatach `cit stawka` ma być z rejestru: po podmianie reguły zmienia się tekst."""
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.kursy import nbp
    from eliczydlo.podatki import rejestr_regul
    from eliczydlo.uslugi import cit as uslugi_cit

    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=Decimal("4.3000"),
            tabela="001/A/NBP/2027",
            data_publikacji=dzien,
        ),
    )
    nowe = tuple(
        replace(r, wartosc=Decimal("0.07")) if r.klucz == rejestr_regul.CIT_STAWKA_OBNIZONA else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)

    assert main([
        "--config", str(spolka), "cit", "stawka", "potwierdz", "--okres", "1",
        "--wylaczenie-1a", "nie", "--wylaczenie-1c", "nie", "--zyski-kapitalowe", "nie",
    ]) == 0
    assert "Potwierdzono warunki stawki 7% okresu 1" in capsys.readouterr().out

    # Okres bez potwierdzenia: fixture zakłada okres 1 już potwierdzony, więc odczyt zwraca brak.
    monkeypatch.setattr(uslugi_cit, "potwierdzenie_stawki", lambda conn, okres_id: None)
    assert main(["--config", str(spolka), "cit", "stawka", "pokaz", "--okres", "1"]) == 1
    assert "stawki 7%, więc stawka 7% nie przysługuje" in capsys.readouterr().out


def _wpis_bez_odpowiedzi(conn, rodzaj: str, kwota: str) -> None:
    """Wpis zapisany jak przed migracją 0336: znacznik czekania na odpowiedź, charakter i rok puste."""
    wpis = podatki_cit.zapisz_roznice(
        conn, okres_id=1, data_ujecia=date(2027, 3, 10), rodzaj=rodzaj, kwota=Decimal(kwota),
        opis=f"Wpis bez odpowiedzi: {rodzaj}", podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
        charakter="przejsciowy" if rodzaj == "przychod_niepodatkowy" else None,
    )
    conn.execute(
        "UPDATE roznica_podatkowa SET charakter = NULL, rok_ujecia_w_ksiegach = NULL, wymaga_odpowiedzi = 1 "
        "WHERE id = ?",
        (wpis,),
    )


def test_lista_roznic_nazywa_brakujaca_odpowiedz(spolka: Path, capsys) -> None:
    """Wpis czekający na charakter albo rok ma w liście znacznik „brakuje”. Bez niego lista wygląda jak gotowa,
    a JPK_KR_PD za ten okres i tak się nie wygeneruje. Wpis z odpowiedzią znacznika nie dostaje."""
    cfg = core_config.wczytaj(sciezka_config=spolka)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        _wpis_bez_odpowiedzi(conn, "przychod_niepodatkowy", "500.00")
        _wpis_bez_odpowiedzi(conn, "koszt_podatkowy_spoza_ksiag", "123.00")
        podatki_cit.zapisz_roznice(
            conn, okres_id=1, data_ujecia=date(2027, 4, 1), rodzaj="przychod_niepodatkowy", kwota=Decimal("10.00"),
            opis="Wpis z odpowiedzią", podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
            charakter="trwaly",
        )
        conn.commit()
    finally:
        conn.close()

    assert main(["--config", str(spolka), "cit", "roznica", "lista", "--okres", "1"]) == 0
    wyjscie = capsys.readouterr().out
    linie = wyjscie.splitlines()

    # Znacznik stoi pod podstawą prawną swojego wpisu, czyli dwa wiersze za nagłówkiem wpisu.
    i_przychodu = next(n for n, linia in enumerate(linie) if "[przychod_niepodatkowy]" in linia)
    i_kosztu = next(n for n, linia in enumerate(linie) if "[koszt_podatkowy_spoza_ksiag]" in linia)
    assert linie[i_przychodu + 2].strip() == "brakuje: charakter"
    assert linie[i_kosztu + 2].strip() == "brakuje: rok"
    assert wyjscie.count("brakuje:") == 2, "wpis z odpowiedzią nie ma znacznika"


def test_cit_profil_usun_bez_flagi_pokazuje_kartoteke_i_odmawia(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Bez `--potwierdzam-usuniecie` polecenie wypisuje otwartą kartotekę (rok, status, stawkę), odmawia kodem 1 i nic
    nie kasuje. Stawka to wartość z `rejestr_regul.obowiazujaca` dla klucza kartoteki, czyli tej samej funkcji, której
    użyje `cit profil pokaz`. Dziennik bez wpisu `usuniecie_profilu_cit`, kartoteka zostaje.
    Przed zmianą CLI nie czytało kartoteki przed odmową, więc wypisu nie było (test pada na asercji o treści)."""
    from eliczydlo.core import db as core_db
    from eliczydlo.podatki import rejestr_regul as regul

    assert main(["--config", str(spolka), "cit", "profil", "usun"]) == 1
    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "2027-01-01" in wyjscie
    assert "maly" in wyjscie
    baza = core_config.wczytaj(sciezka_config=spolka).sciezka("baza_danych")
    conn = core_db.polacz(baza)
    try:
        kartoteka = podatki_cit.profil_lub_brak(conn, na_dzien=_START)
        assert kartoteka is not None
        stawka = regul.obowiazujaca(kartoteka.klucz_stawki, _START).wartosc
        assert str(stawka) in wyjscie
        assert conn.execute("SELECT COUNT(*) FROM profil_cit").fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_profilu_cit'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_cit_profil_usun_z_flaga_kasuje_kartoteke_i_zapisuje_dziennik(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Z `--potwierdzam-usuniecie` kartoteka otwarta znika, jeden wpis `usuniecie_profilu_cit` w dzienniku, kod 0.
    Ręcznie: przed usunięciem jedna kartoteka (2027-01-01), po usunięciu zero."""
    from eliczydlo.core import db as core_db

    assert main(["--config", str(spolka), "cit", "profil", "usun", "--potwierdzam-usuniecie"]) == 0
    baza = core_config.wczytaj(sciezka_config=spolka).sciezka("baza_danych")
    conn = core_db.polacz(baza)
    try:
        assert conn.execute("SELECT COUNT(*) FROM profil_cit").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_profilu_cit'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_cit_profil_usun_bez_reguly_na_dzien_nie_blokuje_usuniecia(spolka, capsys, monkeypatch):
    """Brak reguły stawki na dzień kartoteki (np. data sprzed zakodowanych przepisów) nie blokuje usunięcia: stawka
    tylko się wypisuje, a usunięcie idzie dalej z flagą. Przed poprawką wyjątek z rejestru odmawiał nawet z flagą."""
    from eliczydlo.bledy import PodatkiError
    from eliczydlo.podatki import rejestr_regul

    def _brak_reguly(klucz, na_dzien):
        raise PodatkiError("Reguła nie ma zakodowanej wartości na ten dzień.", kod="podatki.regula_brak")

    monkeypatch.setattr(rejestr_regul, "obowiazujaca", _brak_reguly)
    assert main(["--config", str(spolka), "cit", "profil", "usun", "--potwierdzam-usuniecie"]) == 0
    assert "ODMOWA" not in capsys.readouterr().out
    baza = core_config.wczytaj(sciezka_config=spolka).sciezka("baza_danych")
    conn = db.polacz(baza)
    try:
        assert conn.execute("SELECT COUNT(*) FROM profil_cit").fetchone()[0] == 0
    finally:
        conn.close()


def test_cit_profil_usun_ryczaltu_nie_wypisuje_stawki_cit(spolka, capsys):
    """Kartoteka ryczałtu (estoński CIT) nie ma stawki CIT, więc wypis pokazuje status i nie drukuje stawki 9 %.
    Przed poprawką wypisywał 0,09 jako stawkę tej spółki."""
    baza = core_config.wczytaj(sciezka_config=spolka).sciezka("baza_danych")
    conn = db.polacz(baza)
    try:
        conn.execute("UPDATE profil_cit SET status_podatnika = 'ryczalt'")
        conn.commit()
    finally:
        conn.close()

    assert main(["--config", str(spolka), "cit", "profil", "usun"]) == 1
    wyjscie = capsys.readouterr().out
    assert "status ryczalt" in wyjscie
    assert "stawka" not in wyjscie
